"""Read-only diagnostics and guarded recovery for Alice-owned memory datasets."""

from __future__ import annotations
from pathlib import Path
import stat
from typing import Any
from uuid import UUID

from sqlalchemy import text

from .memory_gateway import (
    MemoryGatewayError,
    _MEMORY_OPERATION_LOCK,
    _authorize_owner,
    _resolve_owned_dataset,
)


async def inspect_dataset_recovery(dataset_ref: str | UUID) -> dict[str, Any]:
    """Inspect one owner-scoped dataset without creating, deleting, or changing stores."""
    async with _MEMORY_OPERATION_LOCK:
        owner, user = await _authorize_owner()
        dataset_id, dataset_name = await _resolve_owned_dataset(
            user, owner.context.tenant_id, dataset_ref
        )

        from cognee.infrastructure.databases.relational import get_relational_engine

        engine = get_relational_engine().engine
        async with engine.connect() as connection:
            await connection.execute(text("SET TRANSACTION READ ONLY"))
            dataset_row = (
                await connection.execute(
                    text(
                        """
                        SELECT id::text AS id, owner_id::text AS owner_id,
                               tenant_id::text AS tenant_id
                        FROM datasets WHERE id = :dataset_id
                        """
                    ),
                    {"dataset_id": str(dataset_id)},
                )
            ).mappings().one_or_none()
            metadata = (
                await connection.execute(
                    text(
                        """
                        SELECT owner_id::text AS owner_id,
                               graph_database_provider, graph_database_name,
                               graph_database_url, graph_dataset_database_handler,
                               vector_database_provider, vector_database_name,
                               vector_database_url, vector_dataset_database_handler
                        FROM dataset_database WHERE dataset_id = :dataset_id
                        """
                    ),
                    {"dataset_id": str(dataset_id)},
                )
            ).mappings().one_or_none()
            acl_rows = (
                await connection.execute(
                    text(
                        """
                        SELECT a.principal_id::text AS principal_id,
                               p.name AS permission_name, count(*) AS row_count
                        FROM acls a
                        JOIN permissions p ON p.id = a.permission_id
                        WHERE a.dataset_id = :dataset_id
                        GROUP BY a.principal_id, p.name
                        """
                    ),
                    {"dataset_id": str(dataset_id)},
                )
            ).mappings().all()
            source_count = (
                await connection.execute(
                    text(
                        """
                        SELECT count(*)
                        FROM data
                        WHERE dataset_id = :dataset_id
                          AND owner_id = :owner_id
                          AND tenant_id = :tenant_id
                        """
                    ),
                    {
                        "dataset_id": str(dataset_id),
                        "owner_id": str(user.id),
                        "tenant_id": str(owner.context.tenant_id),
                    },
                )
            ).scalar_one()
            source_rows = (
                await connection.execute(
                    text(
                        """
                        SELECT raw_data_location
                        FROM data
                        WHERE dataset_id = :dataset_id
                          AND owner_id = :owner_id
                          AND tenant_id = :tenant_id
                        ORDER BY id
                        LIMIT 10001
                        """
                    ),
                    {
                        "dataset_id": str(dataset_id),
                        "owner_id": str(user.id),
                        "tenant_id": str(owner.context.tenant_id),
                    },
                )
            ).mappings().all()

        source_files_verified = source_count <= 10000
        source_files_verified = source_count <= 10000
        if source_files_verified:
            from urllib.parse import unquote, urlsplit

            data_root = Path(owner.storage.data_root_directory).resolve(strict=True)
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
            (str(user.id), "read"): 1,
            (str(user.id), "write"): 1,
            (str(user.id), "delete"): 1,
        }
        actual_acl = {
            (str(row["principal_id"]), row["permission_name"]): int(row["row_count"])
            for row in acl_rows
        }
        acl_valid = actual_acl == expected_acl

        system_root = Path(owner.storage.system_root_directory).resolve(strict=True)
        owner_root = (
            system_root / "databases" / str(owner.context.service_user_id)
        ).resolve(strict=False)
        # Keep the final component lexical so lstat() below can detect a
        # symlink instead of silently resolving through it.
        expected_graph = owner_root / f"{dataset_id}.lbug"
        expected_vector = owner_root / f"{dataset_id}.lance.db"
        for candidate in (owner_root, expected_graph, expected_vector):
            if candidate == system_root or system_root not in candidate.parents:
                raise MemoryGatewayError(
                    "Dataset storage paths cannot be proven to remain inside Alice's memory root."
                )

        metadata_valid = bool(
            dataset_row
            and dataset_row["owner_id"] == str(user.id)
            and dataset_row["tenant_id"] == str(owner.context.tenant_id)
            and metadata
            and metadata["owner_id"] == str(user.id)
            and metadata["graph_database_provider"] == owner.storage.graph_provider
            and metadata["graph_database_name"] == f"{dataset_id}.lbug"
            and metadata["graph_database_url"] in ("", None)
            and metadata["graph_dataset_database_handler"] == owner.storage.graph_handler
            and metadata["vector_database_provider"] == owner.storage.vector_provider
            and metadata["vector_database_name"] == f"{dataset_id}.lance.db"
            and metadata["vector_dataset_database_handler"] == owner.storage.vector_handler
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

        graph_state = observe_path(expected_graph, "file")
        vector_state = observe_path(expected_vector, "directory")
        graph_wal_state = observe_path(Path(f"{expected_graph}.wal"), "file")
        graph_lock_state = observe_path(Path(f"{expected_graph}.lock"), "file")
        store_paths_safe = all(
            state in ("present", "missing")
            for state in (
                graph_state, vector_state, graph_wal_state, graph_lock_state
            )
        )
        components = {
            "dataset_record": "present" if dataset_row else "missing",
            "storage_metadata": "valid" if metadata_valid and vector_path_valid else (
                "missing" if metadata is None else "inconsistent"
            ),
            "access_control": "valid" if acl_valid else "inconsistent",
            "ladybug_store": graph_state,
            "ladybug_wal": graph_wal_state,
            "ladybug_lock": graph_lock_state,
            "lancedb_store": (
                vector_state if vector_path_valid else "inconsistent"
            ),
            "source_records": source_count,
            "source_files": "verified" if source_files_verified else "missing_or_unverified",
        }

        if (
            not acl_valid or not metadata_valid or not vector_path_valid
            or not store_paths_safe
        ):
            recovery = "blocked"
            reason = (
                "La identidad, los permisos, los metadatos o los tipos de ruta no "
                "permiten demostrar un alcance seguro. No se abrió ningún almacén."
            )
        elif graph_state == "missing" or vector_state == "missing":
            recovery = "store_missing_manual_recovery"
            reason = (
                "Falta un almacén derivado. No se recreará automáticamente: primero debe "
                "preservarse y evaluarse cualquier archivo, WAL o residuo existente."
            )
        elif source_count == 0:
            recovery = "no_source_records"
            reason = "Los almacenes existen, pero no hay registros originales para reconstruirlos."
        elif not source_files_verified:
            recovery = "source_files_unverified"
            reason = "No se pudo verificar la existencia y pertenencia de todos los archivos originales; no se iniciará la reconstrucción."
        else:
            recovery = "integrity_unverified"
            reason = (
                "Los archivos y metadatos están presentes, pero Cognee 1.6.11 puede eliminar "
                "un WAL que considere corrupto o iniciar una migración al abrir Ladybug. "
                "La integridad nativa aún no está verificada de forma no destructiva; "
                "por seguridad no se autoriza cognify ni una reconstrucción."
            )

        return {
            "dataset_id": str(dataset_id),
            "dataset_name": dataset_name,
            "components": components,
            "recovery": recovery,
            "reason": reason,
            "read_only_inspection": True,
        }


async def recover_dataset_memory(dataset_ref: str | UUID) -> dict[str, Any]:
    """Refuse automatic recovery until both embedded stores have safe integrity checks."""
    report = await inspect_dataset_recovery(dataset_ref)
    return {
        "status": "blocked",
        **report,
        "message": (
            "No se modificó el dataset. Cognee no ofrece todavía una comprobación "
            "no destructiva de integridad para Ladybug y LanceDB; la reconstrucción "
            "automática permanece deshabilitada."
        ),
    }
