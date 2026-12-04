"""Read-only diagnostics and guarded recovery for Alice-owned memory datasets."""

from __future__ import annotations

import asyncio
import os
from dataclasses import replace
from pathlib import Path
import stat
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import UUID

from sqlalchemy import text

from .memory import validate_memory_scope
from .memory_gateway import MemoryGatewayError, _MEMORY_OPERATION_LOCK
from .memory_identity import (
    AuthorizedMemoryContext,
    authorized_owner_connection,
)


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

    source_paths_safe = True
    source_files_present = True
    configured_data_root = Path(authorized.storage.data_root_directory)
    try:
        data_root = configured_data_root.resolve(strict=True)
    except FileNotFoundError:
        data_root = configured_data_root.resolve(strict=False)
        if source_rows:
            source_paths_safe = False
            source_files_present = False
    if source_rows and (not source_paths_safe or not data_root.is_dir()):
        source_paths_safe = False
        source_files_present = False
    for source_row in source_rows:
        location = source_row["raw_data_location"]
        if not isinstance(location, str):
            source_paths_safe = False
            source_files_present = False
            break
        parsed = urlsplit(location)
        if (
            parsed.scheme != "file"
            or parsed.netloc
            or parsed.query
            or parsed.fragment
            or not parsed.path.startswith("/")
        ):
            source_paths_safe = False
            source_files_present = False
            break

        # Normalize lexically without following symlinks, then inspect every
        # existing component beneath the dedicated data root.
        source_path = Path(os.path.normpath(unquote(parsed.path)))
        if source_path == data_root or data_root not in source_path.parents:
            source_paths_safe = False
            source_files_present = False
            break

        relative_parts = source_path.relative_to(data_root).parts
        current = data_root
        missing = False
        for index, part in enumerate(relative_parts):
            current = current / part
            try:
                mode = current.lstat().st_mode
            except FileNotFoundError:
                missing = True
                source_files_present = False
                break
            except OSError:
                source_paths_safe = False
                source_files_present = False
                break

            if stat.S_ISLNK(mode):
                source_paths_safe = False
                source_files_present = False
                break
            is_final = index == len(relative_parts) - 1
            if is_final and not stat.S_ISREG(mode):
                source_paths_safe = False
                source_files_present = False
                break
            if not is_final and not stat.S_ISDIR(mode):
                source_paths_safe = False
                source_files_present = False
                break

        if not source_paths_safe:
            break
        if missing:
            continue

    source_files_verified = source_paths_safe and source_files_present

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
            graph_checkpoint_intent_lock_state,
            graph_checkpoint_apply_lock_state,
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
        "source_paths": "safe" if source_paths_safe else "unsafe",
        "source_files": "verified" if source_files_verified else (
            "missing" if source_paths_safe else "unsafe"
        ),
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
    # Recovery deliberately discards the two dataset-specific derived stores
    # after proving their exact paths and ownership. It therefore does not need
    # to open LanceDB (or a damaged Ladybug store) merely to decide whether a
    # rebuild can proceed. Raw Data records and files are preserved.
    ladybug_native = {"status": "not_opened_scoped_rebuild"}
    lancedb_native = {"status": "not_opened_scoped_rebuild"}
    components["ladybug_native_inspection"] = ladybug_native
    components["lancedb_native_inspection"] = lancedb_native
    components["ladybug_orphaned_artifacts"] = orphaned_graph_artifacts

    ladybug_rebuild_safe = graph_state in ("present", "missing")
    lancedb_rebuild_safe = (
        vector_path_valid and vector_state in ("present", "missing")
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
            "Ladybug conserva artefactos de checkpoint o bloqueos de checkpoint. "
            "Se preservan intactos hasta disponer de una recuperación nativa segura."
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
            "La identidad, los permisos, los metadatos y las rutas exactas de ambos "
            "almacenes derivados están verificados. La recuperación descartará "
            "únicamente el grafo y los vectores de este dataset, conservará los "
            "registros y archivos originales y volverá a procesarlos desde cero."
        )
    else:
        recovery = "native_store_unverified"
        reason = (
            "No se pudo demostrar que ambos almacenes derivados estén confinados "
            "a las rutas autorizadas de este dataset."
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


def _validate_derived_store_paths(
    authorized: AuthorizedMemoryContext,
    dataset_id: UUID,
) -> tuple[Path, Path]:
    """Reject symlinks, wrong path types and pending checkpoints before store removal."""
    system_root = Path(authorized.storage.system_root_directory).resolve(strict=True)
    databases_root = system_root / "databases"
    owner_root = databases_root / str(authorized.context.service_user_id)
    graph_path = owner_root / f"{dataset_id}.lbug"
    vector_path = owner_root / f"{dataset_id}.lance.db"

    def state(path: Path, expected: str) -> str:
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return "missing"
        except OSError:
            return "inaccessible"
        if stat.S_ISLNK(mode):
            return "symlink"
        if expected == "directory" and stat.S_ISDIR(mode):
            return "present"
        if expected == "file" and stat.S_ISREG(mode):
            return "present"
        return "wrong_type"

    for path, expected in (
        (databases_root, "directory"),
        (owner_root, "directory"),
        (graph_path, "file"),
        (Path(f"{graph_path}.wal"), "file"),
        (Path(f"{graph_path}.lock"), "file"),
        (vector_path, "directory"),
    ):
        if state(path, expected) not in ("present", "missing"):
            raise MemoryGatewayError(
                "A dataset memory path is a symlink, inaccessible, or has an unexpected type."
            )

    checkpoint_paths = (
        Path(f"{graph_path}.wal.checkpoint"),
        Path(f"{graph_path}.shadow"),
        Path(f"{graph_path}.pinned.tmp"),
        Path(f"{graph_path}.checkpoint.intent.lock"),
        Path(f"{graph_path}.checkpoint.apply.lock"),
    )
    if any(state(path, "file") != "missing" for path in checkpoint_paths):
        raise MemoryGatewayError(
            "A Ladybug checkpoint is pending; its recovery artifacts were preserved."
        )

    for candidate in (databases_root, owner_root, graph_path, vector_path):
        if candidate == system_root or system_root not in candidate.parents:
            raise MemoryGatewayError(
                "A dataset memory path is outside Alice's authorized system root."
            )
    return graph_path, vector_path


def _remove_dropped_graph_files(
    authorized: AuthorizedMemoryContext,
    dataset_id: UUID,
) -> None:
    """Remove only known regular-file companions left after Cognee evicts a store."""
    system_root = Path(authorized.storage.system_root_directory).resolve(strict=True)
    databases_root = system_root / "databases"
    owner_root = databases_root / str(authorized.context.service_user_id)
    graph_path = owner_root / f"{dataset_id}.lbug"
    vector_path = owner_root / f"{dataset_id}.lance.db"

    for parent in (databases_root, owner_root):
        try:
            mode = parent.lstat().st_mode
        except FileNotFoundError:
            continue
        except OSError:
            raise MemoryGatewayError(
                "The dataset memory directory could not be inspected safely."
            ) from None
        if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
            raise MemoryGatewayError(
                "The dataset memory directory is a symlink or has an unexpected type."
            )

    for candidate in (
        graph_path,
        Path(f"{graph_path}.wal"),
        Path(f"{graph_path}.lock"),
        Path(f"{graph_path}.wal.checkpoint"),
        Path(f"{graph_path}.shadow"),
        Path(f"{graph_path}.pinned.tmp"),
        Path(f"{graph_path}.checkpoint.intent.lock"),
        Path(f"{graph_path}.checkpoint.apply.lock"),
    ):
        try:
            mode = candidate.lstat().st_mode
        except FileNotFoundError:
            continue
        except OSError:
            raise MemoryGatewayError(
                "A dataset graph-store companion could not be inspected safely."
            ) from None
        if not stat.S_ISREG(mode):
            raise MemoryGatewayError(
                "A dataset graph-store companion is not a regular file; it was preserved."
            )
        try:
            candidate.unlink()
        except OSError:
            raise MemoryGatewayError(
                "A dataset graph-store companion could not be removed."
            ) from None

    try:
        vector_mode = vector_path.lstat().st_mode
    except FileNotFoundError:
        vector_mode = None
    except OSError:
        raise MemoryGatewayError(
            "The dataset vector-store path could not be verified after removal."
        ) from None
    if vector_mode is not None:
        raise MemoryGatewayError(
            "The dataset vector store remains after Cognee's scoped removal."
        )


async def _drop_dataset_derived_stores(
    authorized: AuthorizedMemoryContext,
    dataset_id: UUID,
) -> None:
    """Drop only the exact graph/vector stores belonging to one verified dataset."""
    from sqlalchemy import select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.infrastructure.databases.utils.get_graph_dataset_database_handler import (
        get_graph_dataset_database_handler,
    )
    from cognee.infrastructure.databases.utils.get_vector_dataset_database_handler import (
        get_vector_dataset_database_handler,
    )
    from cognee.modules.users.models import DatasetDatabase

    expected_owner = authorized.context.service_user_id
    expected_graph_name = f"{dataset_id}.lbug"
    expected_vector_name = f"{dataset_id}.lance.db"
    _, expected_vector_path = _validate_derived_store_paths(
        authorized, dataset_id
    )

    db_engine = get_relational_engine()
    async with db_engine.get_async_session() as session:
        metadata = await session.scalar(
            select(DatasetDatabase).where(DatasetDatabase.dataset_id == dataset_id)
        )

    if metadata is None:
        raise MemoryGatewayError(
            "The dataset has no verified Cognee storage metadata; its stores were not changed."
        )
    if (
        metadata.owner_id != expected_owner
        or metadata.graph_database_provider != authorized.storage.graph_provider
        or metadata.graph_dataset_database_handler != authorized.storage.graph_handler
        or metadata.graph_database_name != expected_graph_name
        or metadata.graph_database_url not in ("", None)
        or metadata.vector_database_provider != authorized.storage.vector_provider
        or metadata.vector_dataset_database_handler != authorized.storage.vector_handler
        or metadata.vector_database_name != expected_vector_name
        or not isinstance(metadata.vector_database_url, str)
    ):
        raise MemoryGatewayError(
            "The dataset storage metadata changed or no longer matches Alice's authorized paths."
        )

    try:
        actual_vector_path = Path(metadata.vector_database_url).resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        raise MemoryGatewayError(
            "The dataset vector-store path could not be verified."
        ) from None
    if actual_vector_path != expected_vector_path:
        raise MemoryGatewayError(
            "The dataset vector store is outside its exact authorized memory path."
        )

    # These pinned Cognee handlers evict cached engines and remove the
    # dataset-specific stores without opening either database. The caller has
    # already verified path types, ownership, ACLs and checkpoint state.
    graph_handler = get_graph_dataset_database_handler(metadata)
    vector_handler = get_vector_dataset_database_handler(metadata)
    await graph_handler["handler_instance"].delete_dataset(metadata)
    await vector_handler["handler_instance"].delete_dataset(metadata)
    _remove_dropped_graph_files(authorized, dataset_id)


async def rebuild_dataset_from_sources(dataset_id: UUID, user: Any) -> None:
    """Recreate verified empty stores and fully reprocess the dataset's source records."""
    from .memory_gateway import _verify_active_memory_store

    await _verify_active_memory_store(dataset_id, user)

    from cognee.api.v1.cognify.cognify import cognify

    await cognify(
        datasets=[dataset_id],
        user=user,
        run_in_background=False,
        incremental_loading=False,
        data_cache=False,
        raise_on_error=True,
        extractor="llm",
    )
    await _verify_active_memory_store(dataset_id, user)


async def recover_dataset_memory(dataset_ref: str | UUID) -> dict[str, Any]:
    """Rebuild one owned dataset by replacing only its verified derived stores."""
    async with _MEMORY_OPERATION_LOCK:
        report = await asyncio.to_thread(_inspect_dataset_recovery_sync, dataset_ref)
        if report.get("recovery") != "rebuild_available":
            return {
                "status": "blocked",
                **report,
                "message": (
                    "La reconstrucción no comenzó. Los registros y archivos originales "
                    "permanecen intactos."
                ),
            }

        dataset_id = UUID(report["dataset_id"])
        from .memory_gateway import (
            _authorize_dataset,
            _authorize_owner,
        )

        _owner_authorized, user = await _authorize_owner()
        dataset_authorized = await _authorize_dataset(dataset_id)

        try:
            from cognee.infrastructure.locks import dataset_lock

            # Serialize store replacement with Cognee's own pipeline and
            # deletion lifecycle for this exact dataset. Nested Cognee calls
            # use the same re-entrant dataset lock.
            async with dataset_lock(dataset_id):
                await _drop_dataset_derived_stores(dataset_authorized, dataset_id)

                # Opening fresh, path-verified stores is now an intentional write:
                # the old derived state has been discarded and will be rebuilt.
                await rebuild_dataset_from_sources(dataset_id, user)
        except Exception:
            return {
                "status": "partial",
                **report,
                "recovery": "rebuild_incomplete",
                "reason": (
                    "La reconstrucción no terminó. Los registros y archivos originales "
                    "se conservaron; los almacenes derivados pueden estar vacíos o "
                    "parcialmente reconstruidos. Alice puede volver a intentar la operación."
                ),
                "message": (
                    "No se informa éxito: la memoria derivada necesita otro intento "
                    "de reconstrucción."
                ),
            }

        return {
            "status": "rebuilt",
            **report,
            "recovery": "completed",
            "reason": (
                "Los almacenes derivados del dataset se reconstruyeron desde sus "
                "registros y archivos originales verificados."
            ),
            "message": "La reconstrucción de este dataset terminó correctamente.",
        }
