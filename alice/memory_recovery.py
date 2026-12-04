"""Read-only diagnostics and guarded recovery for Alice-owned memory datasets."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path
import stat
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import UUID

from sqlalchemy import text

from .memory import validate_memory_scope
from .memory_gateway import (
    MemoryGatewayError,
    _MEMORY_OPERATION_LOCK,
    _authorize_owner,
    _resolve_owned_dataset,
    _verify_active_memory_store,
)
from .memory_identity import (
    AuthorizedMemoryContext,
    authorized_owner_connection,
)


_MAX_LANCEDB_DIAGNOSTIC_BYTES = 512 * 1024 * 1024
_MAX_LANCEDB_DIAGNOSTIC_ROWS = 2_000_000
_MAX_LANCEDB_TABLES = 1000


def _inspect_ladybug_read_only(database_path: Path) -> dict[str, Any]:
    """Open Ladybug directly in strict read-only mode; never use Cognee's adapter."""
    try:
        from importlib.metadata import version

        if version("ladybug") != "0.22.3":
            return {"status": "unsupported_version"}
        from ladybug import Connection, Database

        with Database(
            str(database_path),
            read_only=True,
            buffer_pool_size=64 * 1024 * 1024,
            max_num_threads=1,
            auto_checkpoint=False,
            throw_on_wal_replay_failure=True,
            enable_checksums=True,
        ) as database:
            with Connection(database) as connection:
                result = connection.execute("CALL show_tables() RETURN *")
                try:
                    rows = result.get_all()
                finally:
                    result.close()
        return {
            "status": "readable" if rows else "empty",
            "table_count": len(rows),
        }
    except Exception:
        # Native errors may contain local paths, query text or implementation details.
        return {"status": "error"}


def _inspect_lancedb_read_only(database_path: Path) -> dict[str, Any]:
    """Scan version-pinned Lance tables using read-only table handles."""
    connection = None
    summaries: list[dict[str, Any]] = []
    scanned_rows_total = 0
    scanned_bytes_total = 0
    try:
        from importlib.metadata import version

        if version("lancedb") != "0.39.0" or version("pylance") != "12.0.0":
            return {"status": "unsupported_version"}

        import lancedb

        # The directory must already exist. Never connect to a missing path:
        # LanceDB's local connect helper creates its root directory.
        if not database_path.is_dir():
            return {"status": "missing"}
        connection = lancedb.connect(str(database_path))
        table_names = list(connection.table_names(limit=_MAX_LANCEDB_TABLES + 1))
        if len(table_names) > _MAX_LANCEDB_TABLES:
            return {
                "status": "table_limit_reached",
                "table_count_at_least": len(table_names),
            }
        if not table_names:
            return {"status": "empty", "table_count": 0}

        for table_name in table_names:
            latest = connection.open_table(table_name)
            version_id = latest.version
            # A version-pinned handle is read-only in LanceDB 0.39.0.
            table = connection.open_table(table_name, version=version_id)
            schema = table.schema
            if len(schema) == 0:
                return {
                    "status": "invalid_schema",
                    "table_count": len(table_names),
                    "scanned_tables": len(summaries),
                }
            expected_rows = table.count_rows()
            reader = table.query().to_batches(128)
            scanned_rows = 0
            try:
                for batch in reader:
                    scanned_rows += batch.num_rows
                    scanned_rows_total += batch.num_rows
                    scanned_bytes_total += batch.nbytes
                    if (
                        scanned_bytes_total >= _MAX_LANCEDB_DIAGNOSTIC_BYTES
                        or scanned_rows_total >= _MAX_LANCEDB_DIAGNOSTIC_ROWS
                    ):
                        summaries.append({
                            "name": table_name,
                            "version": version_id,
                            "rows": expected_rows,
                            "scanned_rows": scanned_rows,
                        })
                        return {
                            "status": "scan_limit_reached",
                            "table_count": len(table_names),
                            "scanned_tables": len(summaries),
                            "scanned_rows": scanned_rows_total,
                            "scanned_bytes": scanned_bytes_total,
                            "tables": summaries,
                        }
            finally:
                close_reader = getattr(reader, "close", None)
                if callable(close_reader):
                    close_reader()

            summaries.append({
                "name": table_name,
                "version": version_id,
                "rows": expected_rows,
                "scanned_rows": scanned_rows,
            })
            if scanned_rows != expected_rows:
                return {
                    "status": "row_count_mismatch",
                    "table_count": len(table_names),
                    "scanned_tables": len(summaries),
                    "scanned_rows": scanned_rows_total,
                    "scanned_bytes": scanned_bytes_total,
                    "tables": summaries,
                }

        return {
            "status": "readable",
            "table_count": len(table_names),
            "scanned_tables": len(summaries),
            "scanned_rows": scanned_rows_total,
            "scanned_bytes": scanned_bytes_total,
            "tables": summaries,
        }
    except Exception:
        return {
            "status": "error",
            "table_count": len(summaries),
            "scanned_tables": len(summaries),
            "scanned_rows": scanned_rows_total,
            "scanned_bytes": scanned_bytes_total,
            "tables": summaries,
        }
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass


def _normalize_dataset_selector(dataset_ref: str | UUID) -> tuple[str, str]:
    if isinstance(dataset_ref, UUID):
        return "id", str(dataset_ref)
    if not isinstance(dataset_ref, str):
        raise MemoryGatewayError("Dataset selector must be an owned name or UUID.")
    value = dataset_ref.strip()
    if (
        not value
        or len(value) > 120
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise MemoryGatewayError("Dataset selector is empty, too long, or invalid.")
    try:
        return "id", str(UUID(value))
    except ValueError:
        return "name", value


def _inspect_dataset_recovery_sync(dataset_ref: str | UUID) -> dict[str, Any]:
    selector_kind, selector_value = _normalize_dataset_selector(dataset_ref)
    with authorized_owner_connection() as (owner, connection):
        selector_predicate = (
            "id = CAST(:selector AS uuid)"
            if selector_kind == "id"
            else "name = :selector"
        )
        dataset_rows = (
            connection.execute(
                text(
                    f"""
                    SELECT id::text AS id, name,
                           owner_id::text AS owner_id,
                           tenant_id::text AS tenant_id
                    FROM datasets
                    WHERE {selector_predicate}
                      AND owner_id = CAST(:owner_id AS uuid)
                      AND tenant_id = CAST(:tenant_id AS uuid)
                    """
                ),
                {
                    "selector": selector_value,
                    "owner_id": str(owner.context.service_user_id),
                    "tenant_id": str(owner.context.tenant_id),
                },
            )
            .mappings()
            .all()
        )
        if not dataset_rows:
            raise MemoryGatewayError("The requested Alice-owned dataset does not exist.")
        if len(dataset_rows) != 1:
            raise MemoryGatewayError("The requested Alice-owned dataset name is ambiguous.")

        dataset_row = dataset_rows[0]
        dataset_id = UUID(dataset_row["id"])
        dataset_context = replace(owner.context, dataset_id=dataset_id)
        authorization = validate_memory_scope(
            connection, dataset_context, owner.storage
        )
        authorized = AuthorizedMemoryContext(
            context=dataset_context,
            storage=owner.storage,
            authorization=authorization,
            database_identity=owner.database_identity,
        )

        metadata = (
            connection.execute(
                text(
                    """
                    SELECT owner_id::text AS owner_id,
                           graph_database_provider, graph_database_name,
                           graph_database_url, graph_dataset_database_handler,
                           vector_database_provider, vector_database_name,
                           vector_database_url, vector_dataset_database_handler
                    FROM dataset_database WHERE dataset_id = CAST(:dataset_id AS uuid)
                    """
                ),
                {"dataset_id": str(dataset_id)},
            )
            .mappings()
            .one_or_none()
        )
        acl_rows = (
            connection.execute(
                text(
                    """
                    SELECT a.principal_id::text AS principal_id,
                           p.name AS permission_name, count(*) AS row_count
                    FROM acls a
                    JOIN permissions p ON p.id = a.permission_id
                    WHERE a.dataset_id = CAST(:dataset_id AS uuid)
                    GROUP BY a.principal_id, p.name
                    """
                ),
                {"dataset_id": str(dataset_id)},
            )
            .mappings()
            .all()
        )
        source_count = connection.execute(
            text(
                """
                SELECT count(*)
                FROM data
                WHERE dataset_id = CAST(:dataset_id AS uuid)
                  AND owner_id = CAST(:owner_id AS uuid)
                  AND tenant_id = CAST(:tenant_id AS uuid)
                """
            ),
            {
                "dataset_id": str(dataset_id),
                "owner_id": str(owner.context.service_user_id),
                "tenant_id": str(owner.context.tenant_id),
            },
        ).scalar_one()
        source_rows = (
            connection.execute(
                text(
                    """
                    SELECT raw_data_location
                    FROM data
                    WHERE dataset_id = CAST(:dataset_id AS uuid)
                      AND owner_id = CAST(:owner_id AS uuid)
                      AND tenant_id = CAST(:tenant_id AS uuid)
                    ORDER BY id
                    LIMIT 10001
                    """
                ),
                {
                    "dataset_id": str(dataset_id),
                    "owner_id": str(owner.context.service_user_id),
                    "tenant_id": str(owner.context.tenant_id),
                },
            )
            .mappings()
            .all()
        )

    source_files_verified = source_count <= 10000
    if source_files_verified:
        data_root = Path(authorized.storage.data_root_directory).resolve(strict=True)
        for source_row in source_rows:
            location = source_row["raw_data_location"]
            if not isinstance(location, str):
                source_files_verified = False
                break
            parsed = urlsplit(location)
            if (
                parsed.scheme != "file"
                or parsed.netloc
                or parsed.query
                or parsed.fragment
                or not parsed.path.startswith("/")
            ):
                source_files_verified = False
                break
            try:
                source_path = Path(unquote(parsed.path)).resolve(strict=True)
            except (OSError, RuntimeError, ValueError):
                source_files_verified = False
                break
            if (
                source_path == data_root
                or data_root not in source_path.parents
                or not source_path.is_file()
            ):
                source_files_verified = False
                break

    expected_acl = {
        (str(authorized.context.service_user_id), "read"): 1,
        (str(authorized.context.service_user_id), "write"): 1,
        (str(authorized.context.service_user_id), "delete"): 1,
    }
    actual_acl = {
        (str(row["principal_id"]), row["permission_name"]): int(row["row_count"])
        for row in acl_rows
    }
    acl_valid = actual_acl == expected_acl

    system_root = Path(authorized.storage.system_root_directory).resolve(strict=True)
    databases_root = system_root / "databases"
    owner_root = databases_root / str(authorized.context.service_user_id)
    # Keep all components lexical so lstat() can detect symlinked parents.
    expected_graph = owner_root / f"{dataset_id}.lbug"
    expected_vector = owner_root / f"{dataset_id}.lance.db"
    for candidate in (databases_root, owner_root, expected_graph, expected_vector):
        if candidate == system_root or system_root not in candidate.parents:
            raise MemoryGatewayError(
                "Dataset storage paths cannot be proven to remain inside Alice's memory root."
            )

    metadata_valid = bool(
        dataset_row["owner_id"] == str(authorized.context.service_user_id)
        and dataset_row["tenant_id"] == str(authorized.context.tenant_id)
        and metadata
        and metadata["owner_id"] == str(authorized.context.service_user_id)
        and metadata["graph_database_provider"] == authorized.storage.graph_provider
        and metadata["graph_database_name"] == f"{dataset_id}.lbug"
        and metadata["graph_database_url"] in ("", None)
        and metadata["graph_dataset_database_handler"] == authorized.storage.graph_handler
        and metadata["vector_database_provider"] == authorized.storage.vector_provider
        and metadata["vector_database_name"] == f"{dataset_id}.lance.db"
        and metadata["vector_dataset_database_handler"] == authorized.storage.vector_handler
    )
    vector_path_valid = False
    if metadata and isinstance(metadata["vector_database_url"], str):
        try:
            vector_path_valid = (
                Path(metadata["vector_database_url"]).resolve(strict=False)
                == expected_vector
            )
        except (OSError, RuntimeError, ValueError):
            vector_path_valid = False

    def observe_path(path: Path, expected_kind: str) -> str:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return "missing"
        except OSError:
            return "inaccessible"
        if stat.S_ISLNK(mode):
            return "symlink"
        if expected_kind == "file" and stat.S_ISREG(mode):
            return "present"
        if expected_kind == "directory" and stat.S_ISDIR(mode):
            return "present"
        return "wrong_type"

    databases_root_state = observe_path(databases_root, "directory")
    owner_root_state = observe_path(owner_root, "directory")
    graph_state = observe_path(expected_graph, "file")
    vector_state = observe_path(expected_vector, "directory")
    graph_wal_state = observe_path(Path(f"{expected_graph}.wal"), "file")
    graph_checkpoint_wal_state = observe_path(
        Path(f"{expected_graph}.wal.checkpoint"), "file"
    )
    graph_shadow_state = observe_path(Path(f"{expected_graph}.shadow"), "file")
    graph_pinned_marker_state = observe_path(
        Path(f"{expected_graph}.pinned.tmp"), "file"
    )
    graph_lock_state = observe_path(Path(f"{expected_graph}.lock"), "file")
    graph_checkpoint_intent_lock_state = observe_path(
        Path(f"{expected_graph}.checkpoint.intent.lock"), "file"
    )
    graph_checkpoint_apply_lock_state = observe_path(
        Path(f"{expected_graph}.checkpoint.apply.lock"), "file"
    )

    all_path_states = (
        databases_root_state,
        owner_root_state,
        graph_state,
        vector_state,
        graph_wal_state,
        graph_checkpoint_wal_state,
        graph_shadow_state,
        graph_pinned_marker_state,
        graph_lock_state,
        graph_checkpoint_intent_lock_state,
        graph_checkpoint_apply_lock_state,
    )
    store_paths_safe = all(
        state in ("present", "missing") for state in all_path_states
    )
    checkpoint_artifacts = any(
        state == "present"
        for state in (
            graph_checkpoint_wal_state,
            graph_shadow_state,
            graph_pinned_marker_state,
        )
    )
    components = {
        "dataset_record": "present",
        "memory_databases_root": databases_root_state,
        "memory_owner_root": owner_root_state,
        "storage_metadata": "valid" if metadata_valid and vector_path_valid else (
            "missing" if metadata is None else "inconsistent"
        ),
        "access_control": "valid" if acl_valid else "inconsistent",
        "ladybug_store": graph_state,
        "ladybug_wal": graph_wal_state,
        "ladybug_checkpoint_wal": graph_checkpoint_wal_state,
        "ladybug_shadow": graph_shadow_state,
        "ladybug_pinned_checkpoint_marker": graph_pinned_marker_state,
        "ladybug_lock": graph_lock_state,
        "ladybug_checkpoint_intent_lock": graph_checkpoint_intent_lock_state,
        "ladybug_checkpoint_apply_lock": graph_checkpoint_apply_lock_state,
        "lancedb_store": vector_state if vector_path_valid else "inconsistent",
        "source_records": source_count,
        "source_files": "verified" if source_files_verified else "missing_or_unverified",
    }

    orphaned_graph_artifacts = graph_state == "missing" and any(
        state == "present"
        for state in (
            graph_wal_state,
            graph_lock_state,
            graph_checkpoint_intent_lock_state,
            graph_checkpoint_apply_lock_state,
        )
    )
    ladybug_native = {"status": "not_checked"}
    lancedb_native = {"status": "not_checked"}
    if (
        acl_valid and metadata_valid and vector_path_valid and store_paths_safe
        and not checkpoint_artifacts and not orphaned_graph_artifacts
        and source_count > 0 and source_files_verified
    ):
        if graph_state == "present":
            ladybug_native = _inspect_ladybug_read_only(expected_graph)
        if vector_state == "present":
            lancedb_native = _inspect_lancedb_read_only(expected_vector)

    components["ladybug_native_inspection"] = ladybug_native
    components["lancedb_native_inspection"] = lancedb_native
    components["ladybug_orphaned_artifacts"] = orphaned_graph_artifacts

    ladybug_rebuild_safe = (
        graph_state == "missing"
        or ladybug_native.get("status") in ("readable", "empty")
    )
    lancedb_rebuild_safe = (
        vector_state == "missing"
        or lancedb_native.get("status") in ("readable", "empty")
    )

    if (
        not acl_valid or not metadata_valid or not vector_path_valid
        or not store_paths_safe
    ):
        recovery = "blocked"
        reason = (
            "La identidad, los permisos, los metadatos o los tipos de ruta no "
            "permiten demostrar un alcance seguro. No se abrió ningún almacén."
        )
    elif checkpoint_artifacts:
        recovery = "native_checkpoint_pending"
        reason = (
            "Ladybug conserva artefactos de checkpoint o recuperación. No se abrió "
            "ningún almacén y esos archivos permanecen intactos."
        )
    elif orphaned_graph_artifacts:
        recovery = "orphaned_graph_artifacts"
        reason = (
            "Faltan el archivo principal de Ladybug pero quedan WAL o archivos de "
            "bloqueo asociados. Se preservan para evitar perder una recuperación posible."
        )
    elif source_count == 0:
        recovery = "no_source_records"
        reason = "No hay registros originales asociados a este dataset."
    elif not source_files_verified:
        recovery = "source_files_unverified"
        reason = (
            "No se pudo verificar la existencia y pertenencia de todos los archivos "
            "originales; no se iniciará la reconstrucción."
        )
    elif ladybug_rebuild_safe and lancedb_rebuild_safe:
        recovery = "rebuild_available"
        reason = (
            "Los almacenes existentes se pudieron leer sin escrituras, o están "
            "ausentes sin artefactos huérfanos; los registros y archivos originales "
            "están verificados. La reconstrucción limpiará únicamente memoria derivada "
            "(grafo, vectores y estado de pipeline), conservará los datos originales "
            "y volverá a procesarlos. Si el pipeline falla, puede quedar memoria "
            "derivada parcial, pero los archivos fuente permanecerán."
        )
    elif lancedb_native.get("status") == "scan_limit_reached":
        recovery = "lancedb_scan_incomplete"
        reason = (
            "La lectura de LanceDB alcanzó el límite de diagnóstico antes de recorrer "
            "todos los registros; no se considera seguro reconstruir."
        )
    else:
        recovery = "native_store_unverified"
        reason = (
            "Al menos uno de los motores no pudo completar la inspección read-only. "
            "No se modificó ningún almacén y la reconstrucción permanece bloqueada."
        )

    return {
        "dataset_id": str(dataset_id),
        "dataset_name": dataset_row["name"],
        "components": components,
        "recovery": recovery,
        "reason": reason,
        "read_only_inspection": True,
    }


async def inspect_dataset_recovery(dataset_ref: str | UUID) -> dict[str, Any]:
    """Inspect one owner-scoped dataset using the restricted authorization role."""
    async with _MEMORY_OPERATION_LOCK:
        return await asyncio.to_thread(_inspect_dataset_recovery_sync, dataset_ref)


async def recover_dataset_memory(dataset_ref: str | UUID) -> dict[str, Any]:
    """Rebuild only Alice-owned derived memory from verified, preserved sources."""
    async with _MEMORY_OPERATION_LOCK:
        report = await asyncio.to_thread(_inspect_dataset_recovery_sync, dataset_ref)
        if report.get("recovery") != "rebuild_available":
            return {
                "status": "blocked",
                **report,
                "message": (
                    "No se modificó deliberadamente el dataset: el diagnóstico no "
                    "habilitó una reconstrucción segura."
                ),
            }

        dataset_id = UUID(report["dataset_id"])
        try:
            owner_authorized, user = await _authorize_owner()
            resolved_id, dataset_name = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_id
            )
            if resolved_id != dataset_id:
                raise MemoryGatewayError("Dataset ownership changed during recovery.")
            # This rechecks the Cognee adapter contract and provenance deletion
            # boundary. Missing stores may be initialized as empty stores here.
            await _verify_active_memory_store(dataset_id, user)
        except Exception:
            return {
                "status": "preflight_failed",
                "dataset_id": str(dataset_id),
                "dataset_name": report["dataset_name"],
                "raw_sources_preserved": True,
                "message": (
                    "La verificación operativa o de procedencia no pasó. No se inició "
                    "la limpieza intencional; un almacén ausente podría haberse "
                    "inicializado vacío durante la comprobación."
                ),
            }

        try:
            from cognee.api.v1.forget.forget import _forget_dataset_memory
            from cognee.modules.operations import record_operation

            async with record_operation("forget", user=user) as operation:
                operation.set_dataset(dataset_id)
                clear_result = await _forget_dataset_memory(dataset_id, user)
            if not isinstance(clear_result, dict) or clear_result.get("status") != "success":
                return {
                    "status": "partial",
                    "stage": "clear_derived_memory",
                    "dataset_id": str(dataset_id),
                    "dataset_name": dataset_name,
                    "raw_sources_preserved": True,
                    "message": (
                        "La limpieza de memoria derivada no confirmó éxito. Los datos "
                        "y archivos fuente se conservaron; el estado derivado puede "
                        "haber quedado parcialmente limpio."
                    ),
                }
        except Exception:
            return {
                "status": "partial",
                "stage": "clear_derived_memory",
                "dataset_id": str(dataset_id),
                "dataset_name": dataset_name,
                "raw_sources_preserved": True,
                "message": (
                    "La limpieza de memoria derivada falló. Los registros y archivos "
                    "fuente se conservaron; el grafo o los vectores podrían haber "
                    "quedado parcialmente limpios."
                ),
            }

        try:
            from cognee.api.v1.cognify.cognify import cognify

            run_result = await cognify(
                datasets=[dataset_id],
                user=user,
                run_in_background=False,
                incremental_loading=True,
                data_cache=False,
                raise_on_error=True,
                extractor="llm",
            )
        except Exception:
            return {
                "status": "partial",
                "stage": "re_cognify",
                "dataset_id": str(dataset_id),
                "dataset_name": dataset_name,
                "data_records_reset": clear_result.get("data_records_reset", 0),
                "raw_sources_preserved": True,
                "message": (
                    "La limpieza terminó, pero Cognee no completó la reconstrucción. "
                    "Los archivos fuente siguen disponibles y los fallos del pipeline "
                    "se revierten por elemento cuando Cognee puede hacerlo; la memoria "
                    "derivada puede estar incompleta y se puede reintentar."
                ),
            }

        try:
            await _verify_active_memory_store(dataset_id, user)
            post_report = await asyncio.to_thread(
                _inspect_dataset_recovery_sync, dataset_id
            )
            if post_report.get("recovery") != "rebuild_available":
                return {
                    "status": "partial",
                    "stage": "post_rebuild_verification",
                    "dataset_id": str(dataset_id),
                    "dataset_name": dataset_name,
                    "data_records_reset": clear_result.get("data_records_reset", 0),
                    "raw_sources_preserved": True,
                    "post_inspection": {
                        "recovery": post_report.get("recovery"),
                        "components": post_report.get("components"),
                    },
                    "message": (
                        "Cognee terminó el reprocesamiento, pero la inspección "
                        "read-only posterior no confirmó que ambos almacenes estén "
                        "completamente legibles. No se declara la reconstrucción "
                        "como completa."
                    ),
                }
        except Exception:
            return {
                "status": "partial",
                "stage": "post_rebuild_verification",
                "dataset_id": str(dataset_id),
                "dataset_name": dataset_name,
                "data_records_reset": clear_result.get("data_records_reset", 0),
                "raw_sources_preserved": True,
                "message": (
                    "Cognee terminó el reprocesamiento, pero la verificación final de "
                    "los almacenes no pasó. La memoria se conserva para inspección; "
                    "no se declara la reconstrucción como completa."
                ),
            }

        run_summaries = []
        if isinstance(run_result, dict):
            run_items = run_result.items()
        elif isinstance(run_result, (list, tuple)):
            run_items = enumerate(run_result)
        else:
            run_items = []
        for key, info in run_items:
            run_status = getattr(info, "status", None)
            if hasattr(run_status, "value"):
                run_status = run_status.value
            run_summaries.append({
                "dataset": str(key),
                "status": str(run_status) if run_status is not None else type(info).__name__,
                "pipeline_run_id": (
                    str(getattr(info, "pipeline_run_id"))
                    if getattr(info, "pipeline_run_id", None) is not None
                    else None
                ),
            })

        return {
            "status": "rebuilt",
            "dataset_id": str(dataset_id),
            "dataset_name": dataset_name,
            "data_records_reset": clear_result.get("data_records_reset", 0),
            "raw_sources_preserved": True,
            "pipeline_runs": run_summaries,
            "message": (
                "La memoria derivada se limpió y volvió a procesar desde los registros "
                "y archivos fuente conservados. La verificación final de los almacenes "
                "pasó correctamente."
            ),
        }
