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
from .memory_gateway import MemoryGatewayError, _memory_operation_guard
from .memory_identity import (
    AuthorizedMemoryContext,
    authorized_owner_connection,
)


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
                """
            ),
            {"dataset_id": str(dataset_id)},
        ).scalar_one()
        attributed_source_count = connection.execute(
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
                    SELECT id::text AS id, raw_data_location,
                           original_data_location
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

    source_file_audit: list[dict[str, str]] = []
    referenced_locations: set[str] = set()

    def inspect_source_location(location: Any) -> tuple[str, bool, bool]:
        """Return a safe status for one Cognee-managed file URI."""
        if not isinstance(location, str) or not location:
            return "missing_location", False, False
        parsed = urlsplit(location)
        if (
            parsed.scheme != "file"
            or parsed.netloc
            or parsed.query
            or parsed.fragment
            or not parsed.path.startswith("/")
        ):
            return "unsupported_location", False, False

        # Normalize lexically without following symlinks, then inspect every
        # existing component beneath the dedicated data root.
        source_path = Path(os.path.normpath(unquote(parsed.path)))
        if source_path == data_root or data_root not in source_path.parents:
            return "outside_data_root", False, False

        relative_parts = source_path.relative_to(data_root).parts
        current = data_root
        for index, part in enumerate(relative_parts):
            current = current / part
            try:
                mode = current.lstat().st_mode
            except FileNotFoundError:
                return "file_missing", True, False
            except OSError:
                return "inaccessible", False, False

            if stat.S_ISLNK(mode):
                return "symlink", False, False
            is_final = index == len(relative_parts) - 1
            if is_final and not stat.S_ISREG(mode):
                return "wrong_type", False, False
            if not is_final and not stat.S_ISDIR(mode):
                return "wrong_type", False, False
        return "verified", True, True

    for source_row in source_rows:
        item_id = str(source_row["id"])
        item_audit: dict[str, str] = {"item_id": item_id}
        for field in ("raw_data_location", "original_data_location"):
            location = source_row[field]
            # Cognee's original location is optional for literal text. When
            # present, it is still a managed-source dependency and must pass
            # the same canonical-root and regular-file checks as the raw copy.
            if field == "original_data_location" and location is None:
                item_audit[field] = "not_applicable"
                continue
            status, safe, present = inspect_source_location(location)
            item_audit[field] = status
            if isinstance(location, str) and location:
                referenced_locations.add(location)
            if not safe:
                source_paths_safe = False
            if not present:
                source_files_present = False
        source_file_audit.append(item_audit)

    # Cognee's Dataset delete path selects every Data row by dataset_id only.
    # Since Data.dataset_id has no FK and legacy rows may be misattributed, the
    # complete dataset inventory must equal the exact owner/tenant inventory.
    source_scope_consistent = (
        int(source_count) == int(attributed_source_count)
    )
    source_inventory_consistent = (
        source_scope_consistent and len(source_rows) == int(attributed_source_count)
    )
    source_files_verified = source_paths_safe and source_files_present
    source_items_verified = sum(
        1 for item in source_file_audit
        if item.get("raw_data_location") == "verified"
        and item.get("original_data_location") in ("verified", "not_applicable")
    )
    source_items_with_missing_files = [
        item["item_id"] for item in source_file_audit
        if item.get("raw_data_location") != "verified"
        or item.get("original_data_location") not in ("verified", "not_applicable")
    ]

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
            from .memory_paths import validate_memory_path

            vector_path_valid = (
                validate_memory_path(
                    metadata["vector_database_url"],
                    system_root,
                    expected_kind="directory",
                )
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
    if graph_state == "missing" and vector_state == "missing":
        derived_store_state = "both_missing"
    elif graph_state == "present" and vector_state == "present":
        derived_store_state = "both_present"
    elif graph_state == "missing" and vector_state == "present":
        derived_store_state = "graph_missing_vector_present"
    elif graph_state == "present" and vector_state == "missing":
        derived_store_state = "graph_present_vector_missing"
    else:
        derived_store_state = "one_or_both_unverified"

    components = {
        "dataset_record": "present",
        "derived_store_state": derived_store_state,
        "checkpoint_artifacts_pending": checkpoint_artifacts,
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
        "source_scope_consistent": source_scope_consistent,
        "source_inventory_consistent": source_inventory_consistent,
        "source_items_verified": source_items_verified,
        "source_items_unverified": len(source_items_with_missing_files),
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
    elif not source_inventory_consistent:
        recovery = "source_inventory_inconsistent"
        reason = (
            "El conteo y el inventario de registros originales no coinciden. "
            "No se modificará ningún almacén hasta obtener una lectura consistente."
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
        "source_reconciliation": {
            "authority": "postgresql_data_records",
            "source_record_count": source_count,
            "attributed_source_record_count": int(attributed_source_count),
            "source_item_ids": [item["item_id"] for item in source_file_audit],
            "source_inventory_rows": len(source_rows),
            "source_scope_consistent": source_scope_consistent,
            "source_inventory_consistent": source_inventory_consistent,
            "source_items_verified": source_items_verified,
            "source_items_unverified": len(source_items_with_missing_files),
            "source_item_ids_unverified": source_items_with_missing_files,
            "referenced_file_count": len(referenced_locations),
            "derived_store_content_inspected": False,
            "derived_store_policy": (
                "rebuild_from_verified_source_records"
                if recovery == "rebuild_available"
                else "preserve_until_source_and_scope_verification_passes"
            ),
        },
        "recovery": recovery,
        "reason": reason,
        "read_only_inspection": True,
    }


async def inspect_dataset_recovery(dataset_ref: str | UUID) -> dict[str, Any]:
    """Inspect one owner-scoped dataset using the restricted authorization role."""
    async with _memory_operation_guard():
        return await asyncio.to_thread(_inspect_dataset_recovery_sync, dataset_ref)


async def inspect_dataset_derived_consistency(
    dataset_ref: str | UUID,
) -> dict[str, Any]:
    """Read-only graph-provenance and vector-point reconciliation for one dataset."""
    from .memory_reconciliation import inspect_dataset_derived_consistency as inspect

    return await inspect(dataset_ref)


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


def _remove_dropped_graph_files_for_scope(
    system_root_directory: str | Path,
    service_user_id: UUID,
    dataset_id: UUID,
) -> None:
    """Remove only known regular-file graph companions for one deleted dataset."""
    from .memory_paths import validate_memory_root

    try:
        system_root = validate_memory_root(Path(system_root_directory))
    except (OSError, RuntimeError, ValueError):
        raise MemoryGatewayError(
            "The authorized system root could not be verified for deleted-store cleanup."
        ) from None
    databases_root = system_root / "databases"
    owner_root = databases_root / str(service_user_id)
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


def _remove_dropped_graph_files(
    authorized: AuthorizedMemoryContext,
    dataset_id: UUID,
) -> None:
    """Remove only known regular-file companions after an authorized store drop."""
    _remove_dropped_graph_files_for_scope(
        authorized.storage.system_root_directory,
        authorized.context.service_user_id,
        dataset_id,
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

    if (
        authorized.context.dataset_id != dataset_id
        or authorized.authorization.dataset_id != dataset_id
    ):
        raise MemoryGatewayError(
            "The derived-store reset requires an exact authorized dataset context."
        )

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
        from .memory_paths import validate_memory_path

        actual_vector_path = validate_memory_path(
            metadata.vector_database_url,
            authorized.storage.system_root_directory,
            expected_kind="directory",
        )
    except (OSError, RuntimeError, ValueError):
        raise MemoryGatewayError(
            "The dataset vector-store path is symlinked or could not be verified."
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


async def recover_dataset_memory(
    dataset_ref: str | UUID,
    *,
    _require_reconciliation: bool = False,
) -> dict[str, Any]:
    """Rebuild one owned dataset, optionally requiring a clean audit gate."""
    async with _memory_operation_guard():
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
            _assert_no_pending_cleanup_intents,
            _authorize_dataset,
            _authorize_owner,
        )

        _owner_authorized, user = await _authorize_owner()
        await _assert_no_pending_cleanup_intents(
            user.id,
            _owner_authorized.context.tenant_id,
            dataset_id,
            allow_preserved_unreferenced_files=True,
            data_root=_owner_authorized.storage.data_root_directory,
        )
        dataset_authorized = await _authorize_dataset(dataset_id)

        try:
            from cognee.infrastructure.locks import dataset_lock

            # Serialize store replacement with Cognee's own pipeline and
            # deletion lifecycle for this exact dataset. Nested Cognee calls
            # use the same re-entrant dataset lock.
            async with dataset_lock(dataset_id):
                # The first report is advisory only: another operation may have
                # changed source rows/files while this task waited for Cognee's
                # dataset lock. Reconcile again under the same lock immediately
                # before the destructive derived-store replacement.
                locked_report = await asyncio.to_thread(
                    _inspect_dataset_recovery_sync, dataset_id
                )
                if locked_report.get("recovery") != "rebuild_available":
                    return {
                        "status": "blocked",
                        **locked_report,
                        "message": (
                            "La reconstrucción no comenzó porque la verificación "
                            "cambió antes de adquirir el bloqueo del dataset. "
                            "Los almacenes derivados y los registros originales "
                            "permanecen intactos."
                        ),
                    }
                report = locked_report
                try:
                    dataset_authorized = await _authorize_dataset(dataset_id)
                except Exception:
                    return {
                        "status": "blocked",
                        **report,
                        "recovery": "authorization_changed",
                        "reason": (
                            "La autorización del dataset ya no pudo verificarse "
                            "inmediatamente antes de reemplazar sus almacenes derivados."
                        ),
                        "message": (
                            "La reconstrucción no comenzó; los registros y archivos "
                            "originales permanecen intactos."
                        ),
                    }
                if (
                    dataset_authorized.context.service_user_id != user.id
                    or dataset_authorized.context.tenant_id != _owner_authorized.context.tenant_id
                ):
                    return {
                        "status": "blocked",
                        **report,
                        "recovery": "authorization_changed",
                        "reason": "La identidad o el tenant autorizado cambió antes de la reconstrucción.",
                        "message": (
                            "La reconstrucción no comenzó; los registros y archivos "
                            "originales permanecen intactos."
                        ),
                    }
                if _require_reconciliation:
                    from .memory_reconciliation import inspect_dataset_derived_consistency

                    audit = await inspect_dataset_derived_consistency(
                        dataset_id, _operation_lock_held=True
                    )
                    audit_vectors = audit.get("vectors", {})
                    audit_findings = audit.get("findings", {})
                    if (
                        audit.get("status") != "inconsistent"
                        or audit_vectors.get("unclassified_collections")
                        or audit_findings.get("invalid_index_metadata")
                    ):
                        return {
                            "status": "blocked",
                            **report,
                            "reconciliation_audit": audit,
                            "recovery": "automatic_repair_not_proven_safe",
                            "reason": (
                                "La auditoría no demostró una discrepancia reparable "
                                "con todas las colecciones clasificadas. No se descartó "
                                "ningún almacén ni se modificaron las fuentes."
                            ),
                            "message": (
                                "La reparación automática se detuvo de forma conservadora; "
                                "los almacenes y recuerdos originales permanecen intactos."
                            ),
                        }
                await _drop_dataset_derived_stores(dataset_authorized, dataset_id)

                # Opening fresh, path-verified stores is now an intentional write:
                # the old derived state has been discarded and will be rebuilt.
                await rebuild_dataset_from_sources(dataset_id, user)

                # Cognee's indexing and cognify stages are separate pipeline
                # runs. Before reporting success, confirm that the authoritative
                # source inventory and every source dependency still match the
                # pre-rebuild snapshot. The active-store verifier above confirms
                # adapter/provenance readiness; it is not a source inventory check.
                completed_report = await asyncio.to_thread(
                    _inspect_dataset_recovery_sync, dataset_id
                )
                expected_source_ids = set(
                    report.get("source_reconciliation", {}).get("source_item_ids", [])
                )
                completed_reconciliation = completed_report.get(
                    "source_reconciliation", {}
                )
                completed_source_ids = set(
                    completed_reconciliation.get("source_item_ids", [])
                )
                completed_components = completed_report.get("components", {})
                if (
                    completed_source_ids != expected_source_ids
                    or not completed_reconciliation.get("source_inventory_consistent")
                    or completed_components.get("source_files") != "verified"
                    or completed_components.get("source_paths") != "safe"
                    or completed_components.get("storage_metadata") != "valid"
                    or completed_components.get("access_control") != "valid"
                ):
                    return {
                        "status": "partial",
                        **completed_report,
                        "recovery": "post_rebuild_reconciliation_incomplete",
                        "reason": (
                            "Cognee terminó su pipeline, pero la verificación posterior "
                            "no confirmó que el inventario y las fuentes originales "
                            "siguieran coincidiendo con el snapshot previo. Los almacenes "
                            "derivados no se declaran íntegros."
                        ),
                        "message": (
                            "La reconstrucción requiere reconciliación adicional; "
                            "no se informa éxito."
                        ),
                    }
                report = completed_report
                if _require_reconciliation:
                    from .memory_reconciliation import inspect_dataset_derived_consistency

                    post_audit = await inspect_dataset_derived_consistency(
                        dataset_id, _operation_lock_held=True
                    )
                    if post_audit.get("status") != "consistent":
                        return {
                            "status": "partial",
                            **completed_report,
                            "reconciliation_audit": post_audit,
                            "recovery": "post_rebuild_derived_audit_incomplete",
                            "reason": (
                                "Cognee terminó la reconstrucción y las fuentes siguen "
                                "verificadas, pero la auditoría posterior no confirmó "
                                "consistencia completa de grafo y vectores."
                            ),
                            "message": (
                                "La reconstrucción no se declara reparada; Alice conserva "
                                "las fuentes y el resultado detallado de la auditoría."
                            ),
                        }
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
            "status": "repaired" if _require_reconciliation else "rebuilt",
            **report,
            **(
                {"reconciliation_audit": post_audit}
                if _require_reconciliation
                else {}
            ),
            "rebuild_verification": {
                "cognee_pipeline_completed": True,
                "source_inventory_unchanged": True,
                "source_files_reverified": True,
                "derived_store_adapter_and_provenance_verified": True,
                "graph_vector_content_independently_audited": False,
            },
            "recovery": "completed",
            "reason": (
                "Los almacenes derivados del dataset se reconstruyeron desde sus "
                "registros y archivos originales verificados."
            ),
            "message": "La reconstrucción de este dataset terminó correctamente.",
        }


async def repair_dataset_derived_memory(dataset_ref: str | UUID) -> dict[str, Any]:
    """Repair only a proven graph/vector inconsistency from verified sources."""
    return await recover_dataset_memory(
        dataset_ref,
        _require_reconciliation=True,
    )
