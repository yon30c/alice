"""Narrow, owner-scoped lifecycle operations for Alice's private Cognee memory.

Cognee and database imports stay lazy. Dataset selectors are resolved only
inside the authenticated owner scope; callers never supply storage paths,
Cognee users, tenant IDs, ACLs, or database configuration.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

from .memory_cognee import load_cognee_service_user
from .memory_identity import AuthorizedMemoryContext, authorize_memory_scope
from .memory_paths import UnsafeMemoryPathError, validate_memory_path


class MemoryGatewayError(RuntimeError):
    """Sanitized failure from Alice's private memory gateway."""


class MemoryDatasetNotFoundError(MemoryGatewayError):
    """Raised when a dataset name or UUID is not owned by Alice."""


# The process-local lock prevents task overlap; the PostgreSQL advisory lock below
# extends the serialization boundary across Alice workers sharing one Cognee database.
_MEMORY_OPERATION_LOCK = asyncio.Lock()
_ALLOWED_DATASET_PERMISSIONS = ("read", "write", "delete")


@asynccontextmanager
async def _memory_operation_guard():
    """Authorize the owner before opening Cognee's runtime database connection.

    The initial owner check uses only ALICE_MEMORY_DATABASE_URL and its
    dedicated read-only role. The Cognee runtime engine is not imported or
    touched unless that authorization succeeds. Callers revalidate the owner
    and, where applicable, the exact dataset after acquiring this lock.
    """
    try:
        authorized = await asyncio.to_thread(authorize_memory_scope)
        runtime_role = os.getenv("ALICE_MEMORY_RUNTIME_DB_ROLE", "")
        if (
            not runtime_role
            or runtime_role != runtime_role.strip()
            or len(runtime_role.encode("utf-8")) > 63
            or runtime_role in {
                authorized.database_identity.current_user,
                authorized.database_identity.session_user,
            }
        ):
            raise MemoryGatewayError(
                "Alice's Cognee runtime login is missing or not distinct "
                "from the read-only authorization login."
            )
    except MemoryGatewayError:
        raise
    except Exception:
        raise MemoryGatewayError(
            "Alice's private memory owner scope is not configured or authorized."
        ) from None

    async with _MEMORY_OPERATION_LOCK:
        from sqlalchemy import text
        from cognee.infrastructure.databases.relational import get_relational_engine

        db_engine = get_relational_engine()
        try:
            async with db_engine.get_async_session() as lock_session:
                async with lock_session.begin():
                    try:
                        await lock_session.execute(
                            text("SELECT pg_advisory_xact_lock(:lock_key)"),
                            {"lock_key": 0x414C4943454D454D},
                        )
                    except Exception:
                        raise MemoryGatewayError(
                            "Alice could not acquire the cross-process memory operation lock."
                        ) from None
                    yield
        except MemoryGatewayError:
            raise
_OFFLINE_LADYBUG_EXTENSION_GUARD_INSTALLED = False


def _install_offline_ladybug_extension_guard() -> None:
    """Disable Cognee's remote JSON-extension install fallback."""
    global _OFFLINE_LADYBUG_EXTENSION_GUARD_INSTALLED
    if _OFFLINE_LADYBUG_EXTENSION_GUARD_INSTALLED:
        return

    from cognee_db_workers import _kuzu_helpers

    def no_remote_warmup(*, buffer_pool_size: int, max_db_size: int | None = None) -> None:
        # The real connection loads only a statically linked or matching bundled
        # extension. Never create a temporary database to run INSTALL JSON.
        return None

    def load_json_extension_offline(execute) -> None:
        try:
            execute("LOAD EXTENSION JSON;")
            return
        except Exception as error:
            if "not been installed" not in str(error).lower():
                raise

        bundled = _kuzu_helpers.bundled_json_extension_path(execute)
        if bundled is None:
            raise RuntimeError(
                "No compatible bundled Ladybug JSON extension is available; "
                "remote extension installation is disabled."
            ) from None
        escaped = bundled.replace("\\", "/").replace("'", "''")
        execute(f"LOAD EXTENSION '{escaped}';")

    _kuzu_helpers.install_json_extension_local = no_remote_warmup
    _kuzu_helpers.load_json_extension = load_json_extension_offline
    _OFFLINE_LADYBUG_EXTENSION_GUARD_INSTALLED = True


def _validate_dataset_name(value: str) -> str:
    if not isinstance(value, str):
        raise MemoryGatewayError("Dataset name must be text.")
    name = value.strip()
    if (
        not name
        or len(name) > 120
        or any(ord(character) < 32 or ord(character) == 127 for character in name)
    ):
        raise MemoryGatewayError("Dataset name is empty, too long, or contains control characters.")
    return name


def _validate_new_dataset_paths(
    authorized: AuthorizedMemoryContext,
    dataset_id: UUID,
) -> None:
    """Prove future embedded-store paths stay inside Alice's canonical system root."""
    system_root = Path(authorized.storage.system_root_directory).resolve(strict=True)
    owner_root = system_root / "databases" / str(authorized.context.service_user_id)
    graph_path = owner_root / f"{dataset_id}.lbug"
    vector_path = owner_root / f"{dataset_id}.lance.db"

    try:
        validate_memory_path(owner_root, system_root, expected_kind="directory")
        validate_memory_path(graph_path, system_root, expected_kind="file")
        validate_memory_path(vector_path, system_root, expected_kind="directory")
    except UnsafeMemoryPathError:
        raise MemoryGatewayError(
            "The new dataset's storage path is a symlink, has an unexpected type, "
            "or escapes Alice's dedicated system root."
        ) from None


async def _verify_dataset_auxiliary_attribution(
    dataset_id: UUID,
    user: Any,
    tenant_id: UUID,
) -> None:
    """Reject unowned search-history or edge-evidence rows before scoped cleanup."""
    from sqlalchemy import func, or_, select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.provenance.edge_evidence.models import ProvenanceEdgeEvidence
    from cognee.modules.search.models.Query import Query
    from cognee.modules.search.models.Result import Result

    db_engine = get_relational_engine()
    async with db_engine.get_async_session() as session:
        for model, label in ((Query, "query history"), (Result, "result history")):
            foreign_count = await session.scalar(
                select(func.count()).select_from(model).where(
                    model.dataset_id == dataset_id,
                    model.user_id.is_distinct_from(user.id),
                )
            )
            if int(foreign_count or 0) != 0:
                raise MemoryGatewayError(
                    f"The dataset contains {label} rows outside Alice's private owner scope."
                )

        from cognee.modules.data.models import Data

        foreign_data_reference = (
            select(Data.id)
            .where(
                Data.id == ProvenanceEdgeEvidence.data_id,
                or_(
                    Data.dataset_id.is_distinct_from(dataset_id),
                    Data.owner_id.is_distinct_from(user.id),
                    Data.tenant_id.is_distinct_from(tenant_id),
                ),
            )
            .exists()
        )
        foreign_evidence = await session.scalar(
            select(func.count())
            .select_from(ProvenanceEdgeEvidence)
            .where(
                ProvenanceEdgeEvidence.dataset_id == dataset_id,
                or_(
                    ProvenanceEdgeEvidence.user_id.is_distinct_from(user.id),
                    ProvenanceEdgeEvidence.tenant_id.is_distinct_from(tenant_id),
                    foreign_data_reference,
                ),
            )
        )
        if int(foreign_evidence or 0) != 0:
            raise MemoryGatewayError(
                "The dataset contains edge-evidence rows outside Alice's private owner/tenant scope."
            )


async def _verify_dataset_source_attribution(
    dataset_id: UUID,
    user: Any,
    tenant_id: UUID,
) -> None:
    """Fail closed if any source row in the dataset belongs to another scope."""
    from sqlalchemy import func, or_, select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.data.models import Data

    db_engine = get_relational_engine()
    async with db_engine.get_async_session() as session:
        foreign_count = await session.scalar(
            select(func.count())
            .select_from(Data)
            .where(
                Data.dataset_id == dataset_id,
                or_(
                    Data.owner_id.is_distinct_from(user.id),
                    Data.tenant_id.is_distinct_from(tenant_id),
                ),
            )
        )
    if int(foreign_count or 0) != 0:
        raise MemoryGatewayError(
            "The dataset contains source records outside Alice's private owner/tenant scope."
        )


async def _reconcile_deleted_item_evidence(
    dataset_id: UUID,
    data_id: UUID,
    user: Any,
    tenant_id: UUID,
) -> None:
    """Remove only residual evidence after its exact source Data row is gone."""
    from sqlalchemy import delete, func, select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.data.models import Data
    from cognee.modules.provenance.edge_evidence.models import ProvenanceEdgeEvidence

    await _verify_dataset_auxiliary_attribution(dataset_id, user, tenant_id)
    db_engine = get_relational_engine()
    async with db_engine.get_async_session() as session:
        source_row = await session.scalar(
            select(Data.id).where(
                Data.id == data_id,
                Data.dataset_id == dataset_id,
            )
        )
        if source_row is not None:
            return

        await session.execute(
            delete(ProvenanceEdgeEvidence).where(
                ProvenanceEdgeEvidence.dataset_id == dataset_id,
                ProvenanceEdgeEvidence.data_id == data_id,
                ProvenanceEdgeEvidence.user_id == user.id,
                ProvenanceEdgeEvidence.tenant_id == tenant_id,
            )
        )
        await session.commit()
        remaining = await session.scalar(
            select(func.count()).select_from(ProvenanceEdgeEvidence).where(
                ProvenanceEdgeEvidence.dataset_id == dataset_id,
                ProvenanceEdgeEvidence.data_id == data_id,
            )
        )
        if int(remaining or 0) != 0:
            raise MemoryGatewayError(
                "Residual edge evidence remains outside the confirmed item cleanup."
            )


async def _delete_dataset_edge_evidence(
    dataset_id: UUID,
    user: Any,
    tenant_id: UUID,
) -> None:
    """Delete verified dataset-owned evidence and verify no rows remain."""
    from sqlalchemy import delete, func, select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.provenance.edge_evidence.models import ProvenanceEdgeEvidence

    await _verify_dataset_auxiliary_attribution(dataset_id, user, tenant_id)
    db_engine = get_relational_engine()
    async with db_engine.get_async_session() as session:
        await session.execute(
            delete(ProvenanceEdgeEvidence).where(
                ProvenanceEdgeEvidence.dataset_id == dataset_id,
                ProvenanceEdgeEvidence.user_id == user.id,
                ProvenanceEdgeEvidence.tenant_id == tenant_id,
            )
        )
        await session.commit()
        remaining = await session.scalar(
            select(func.count()).select_from(ProvenanceEdgeEvidence).where(
                ProvenanceEdgeEvidence.dataset_id == dataset_id
            )
        )
        if int(remaining or 0) != 0:
            raise MemoryGatewayError(
                "Dataset edge-evidence cleanup could not be verified."
            )


async def _snapshot_source_files(
    dataset_id: UUID,
    user: Any,
    tenant_id: UUID,
    data_root: str | Path,
    data_ids: set[UUID] | None = None,
) -> dict[UUID, tuple[str, ...]]:
    """Capture exact local source locations before Cognee commits source deletion."""
    import os
    from urllib.parse import unquote, urlsplit

    from sqlalchemy import select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.data.models import Data

    db_engine = get_relational_engine()
    statement = select(
        Data.id, Data.raw_data_location, Data.original_data_location
    ).where(
        Data.dataset_id == dataset_id,
        Data.owner_id == user.id,
        Data.tenant_id == tenant_id,
    )
    if data_ids is not None:
        if not data_ids:
            return {}
        statement = statement.where(Data.id.in_(data_ids))

    async with db_engine.get_async_session() as session:
        rows = (await session.execute(statement)).all()

    if data_ids is not None and {row.id for row in rows} != data_ids:
        raise MemoryGatewayError(
            "The source-file snapshot could not prove every selected item belongs to Alice."
        )

    try:
        root = Path(data_root).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise MemoryGatewayError("Alice's canonical data root could not be verified.") from None
    snapshot: dict[UUID, tuple[str, ...]] = {}
    for row in rows:
        locations: list[str] = []
        for field, location in (
            ("raw_data_location", row.raw_data_location),
            ("original_data_location", row.original_data_location),
        ):
            if location is None and field == "original_data_location":
                continue
            if not isinstance(location, str) or not location:
                raise MemoryGatewayError("A selected source record has no valid managed file location.")
            parsed = urlsplit(location)
            if (
                parsed.scheme != "file"
                or parsed.netloc
                or parsed.query
                or parsed.fragment
                or not parsed.path.startswith("/")
            ):
                raise MemoryGatewayError("A selected source record uses an unsupported file location.")
            candidate = Path(os.path.normpath(unquote(parsed.path)))
            try:
                validate_memory_path(
                    candidate, root, expected_kind="file", must_exist=False
                )
            except UnsafeMemoryPathError:
                raise MemoryGatewayError(
                    "A selected source file is symlinked or outside Alice's data root."
                ) from None
            if location not in locations:
                locations.append(location)
        snapshot[row.id] = tuple(locations)
    return snapshot


async def _verify_source_file_cleanup(
    snapshot: dict[UUID, tuple[str, ...]],
    data_root: str | Path,
) -> dict[str, Any]:
    """Verify shared references and file presence without unlinking any file."""
    import os
    import stat
    from urllib.parse import unquote, urlsplit

    from sqlalchemy import func, or_, select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.data.models import Data

    locations = {
        location
        for item_locations in snapshot.values()
        for location in item_locations
    }
    if not locations:
        return {
            "status": "verified",
            "files_absent": 0,
            "files_still_shared": 0,
            "files_cleanup_pending": 0,
        }

    db_engine = get_relational_engine()
    absent = 0
    shared = 0
    pending = 0
    async with db_engine.get_async_session() as session:
        for location in locations:
            references = await session.scalar(
                select(func.count()).select_from(Data).where(
                    or_(
                        Data.raw_data_location == location,
                        Data.original_data_location == location,
                    )
                )
            )
            parsed = urlsplit(location)
            candidate = Path(os.path.normpath(unquote(parsed.path)))
            try:
                validate_memory_path(candidate, data_root, expected_kind="file")
                mode = candidate.lstat().st_mode
            except FileNotFoundError:
                mode = None
            except (OSError, RuntimeError, ValueError):
                raise MemoryGatewayError(
                    "A source file could not be safely inspected after deletion."
                ) from None

            if mode is not None and not stat.S_ISREG(mode):
                raise MemoryGatewayError(
                    "A source-file path changed to a symlink or non-regular file."
                )
            reference_count = int(references or 0)
            if reference_count and mode is None:
                raise MemoryGatewayError(
                    "A source file is missing while surviving Data rows still reference it."
                )
            if reference_count:
                shared += 1
            elif mode is None:
                absent += 1
            else:
                # A zero-reference file may still be protected by Cognee's concurrent
                # stored-file claim. Preserve it for a separately reviewed exact reconciliation.
                pending += 1

    return {
        "status": "pending" if pending else "verified",
        "files_absent": absent,
        "files_still_shared": shared,
        "files_cleanup_pending": pending,
    }


async def _verify_dataset_relational_cleanup(dataset_id: UUID) -> None:
    """Require every dataset-owned relational child to be gone after Cognee deletion."""
    from sqlalchemy import select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.data.models import Data, Dataset, DatasetConfiguration
    from cognee.modules.provenance.edge_evidence.models import ProvenanceEdgeEvidence
    from cognee.modules.search.models.Query import Query
    from cognee.modules.search.models.Result import Result
    from cognee.modules.users.models import ACL, DatasetDatabase

    checks = (
        (Dataset, Dataset.id, "dataset"),
        (Data, Data.dataset_id, "source records"),
        (DatasetDatabase, DatasetDatabase.dataset_id, "storage metadata"),
        (ACL, ACL.dataset_id, "ACL records"),
        (DatasetConfiguration, DatasetConfiguration.dataset_id, "dataset configuration"),
        (Query, Query.dataset_id, "query history"),
        (Result, Result.dataset_id, "result history"),
        (ProvenanceEdgeEvidence, ProvenanceEdgeEvidence.dataset_id, "edge evidence"),
    )
    db_engine = get_relational_engine()
    async with db_engine.get_async_session() as session:
        for model, column, label in checks:
            remaining = await session.scalar(
                select(column).where(column == dataset_id).limit(1)
            )
            if remaining is not None:
                raise MemoryGatewayError(
                    f"Dataset deletion left relational {label} behind."
                )


def _pending_cleanup_only_preserves_unreferenced_files(
    recovery: dict[str, Any],
) -> bool:
    """Allow non-destructive memory work when the only residue is a preserved file."""
    results = recovery.get("results")
    if not isinstance(results, list) or not results:
        return False
    unresolved = [
        item for item in results
        if isinstance(item, dict) and item.get("status") != "recovered"
    ]
    return bool(unresolved) and all(
        item.get("status") == "partial"
        and item.get("reason") == "unreferenced_source_file_preserved"
        for item in unresolved
    )


async def _assert_no_pending_cleanup_intents(
    owner_id: UUID,
    tenant_id: UUID,
    dataset_id: UUID,
    *,
    allow_preserved_unreferenced_files: bool = False,
    data_root: str | Path | None = None,
) -> None:
    """Recheck the durable journal while the cross-process operation lock is held.

    Recovery is intentionally attempted before entering a new operation. This
    second check closes the gap in which another worker could create an intent
    after recovery released its lock but before this operation acquired it.
    """
    from .memory_journal import list_pending_cleanup_intents

    records = await list_pending_cleanup_intents(
        owner_id=owner_id,
        tenant_id=tenant_id,
        dataset_id=dataset_id,
    )
    if not records:
        return

    if allow_preserved_unreferenced_files and data_root is not None:
        only_preserved_files = True
        for record in records:
            if (
                record.get("status") != "pending"
                or record.get("phase") != "evidence_reconciled"
                or record.get("operation_kind") not in {"forget_item", "replace_merge"}
            ):
                only_preserved_files = False
                break
            snapshot = record.get("source_snapshot")
            items = snapshot.get("items") if isinstance(snapshot, dict) else None
            if not isinstance(items, list) or not items:
                only_preserved_files = False
                break
            source_snapshot: dict[UUID, tuple[str, ...]] = {}
            try:
                for item in items:
                    if not isinstance(item, dict):
                        raise ValueError
                    data_id = UUID(str(item.get("data_id")))
                    locations = item.get("locations")
                    if (
                        data_id in source_snapshot
                        or not isinstance(locations, list)
                        or any(not isinstance(value, str) or not value for value in locations)
                        or len(set(locations)) != len(locations)
                    ):
                        raise ValueError
                    source_snapshot[data_id] = tuple(locations)
            except (TypeError, ValueError):
                only_preserved_files = False
                break
            cleanup = await _verify_source_file_cleanup(source_snapshot, data_root)
            if cleanup.get("status") != "pending":
                only_preserved_files = False
                break
        if only_preserved_files:
            return

    raise MemoryGatewayError(
        "An unresolved memory cleanup intent appeared before the operation acquired its lock."
    )


async def _authorize_owner() -> tuple[AuthorizedMemoryContext, Any]:
    try:
        authorized = await asyncio.to_thread(authorize_memory_scope)
        user = await load_cognee_service_user(authorized)
        _install_offline_ladybug_extension_guard()
        return authorized, user
    except Exception:
        raise MemoryGatewayError(
            "Alice's private memory owner scope is not configured or authorized."
        ) from None


async def _authorize_dataset(dataset_id: UUID) -> AuthorizedMemoryContext:
    try:
        return await asyncio.to_thread(authorize_memory_scope, dataset_id)
    except Exception:
        raise MemoryGatewayError(
            "The dataset is not an authorized Alice-owned memory dataset."
        ) from None


async def _verify_active_memory_store(
    dataset_id: UUID,
    user: Any,
    *,
    require_provenance: bool = True,
) -> None:
    """Verify embedded adapters and, for writes/deletes, the persisted provenance marker."""
    try:
        _install_offline_ladybug_extension_guard()
        from cognee.context_global_variables import set_database_global_context_variables
        from cognee.infrastructure.databases.cache.config import get_cache_config
        from cognee.infrastructure.databases.provenance.markers import (
            mark_graph_provenance_if_empty,
            stores_provenance_in_graph,
        )
        from cognee.infrastructure.databases.unified import get_unified_engine

        if get_cache_config().shared_ladybug_lock:
            raise MemoryGatewayError(
                "Ladybug subprocess/shared-lock mode is disabled for Alice's local memory."
            )

        async with set_database_global_context_variables(dataset_id, user.id):
            unified = await get_unified_engine()
            if not unified.supports_graph_provenance_delete():
                raise MemoryGatewayError(
                    "The selected graph/vector backend does not support scoped provenance deletion."
                )
            graph_handle = unified.graph
            vector_handle = unified.vector
            graph_resolver = getattr(graph_handle, "_engine", None)
            vector_resolver = getattr(vector_handle, "_engine", None)
            if not callable(graph_resolver) or not callable(vector_resolver):
                raise MemoryGatewayError(
                    "Cognee did not expose the reviewed local graph/vector engine handles."
                )
            graph = graph_resolver()
            vector = vector_resolver()
            if (
                type(graph).__name__ != "LadybugAdapter"
                or type(graph).__module__ != "cognee.infrastructure.databases.graph.ladybug.adapter"
                or type(vector).__name__ != "LanceDBAdapter"
                or type(vector).__module__ != (
                    "cognee.infrastructure.databases.vector.lancedb.LanceDBAdapter"
                )
            ):
                raise MemoryGatewayError(
                    "The active graph/vector adapters differ from the reviewed embedded backends."
                )
            required_graph_methods = (
                "get_graph_metadata",
                "set_graph_metadata",
                "find_nodes_by_source_ref",
                "find_edges_by_source_ref",
                "find_node_source_refs_by_pipeline_run",
                "find_edge_source_refs_by_pipeline_run",
                "find_node_source_refs_by_data",
                "find_edge_source_refs_by_data",
                "find_node_source_refs_by_dataset",
                "find_edge_source_refs_by_dataset",
                "get_node_delete_data",
                "get_edge_delete_data",
                "remove_node_source_refs",
                "remove_edge_source_refs",
                "delete_nodes",
                "delete_edge_triples",
                "find_edge_texts_in_use",
                "is_empty",
            )
            if any(not callable(getattr(graph, name, None)) for name in required_graph_methods):
                raise MemoryGatewayError(
                    "The Ladybug adapter is missing a required provenance deletion capability."
                )
            if not callable(getattr(vector, "has_collection", None)) or not callable(
                getattr(vector, "delete_data_points", None)
            ):
                raise MemoryGatewayError(
                    "The LanceDB adapter is missing a required vector deletion capability."
                )
            if not require_provenance:
                return
            if not await stores_provenance_in_graph(graph):
                if not await graph.is_empty():
                    raise MemoryGatewayError(
                        "The existing graph lacks the required provenance marker; "
                        "legacy deletion is disabled."
                    )
                if not await mark_graph_provenance_if_empty(graph):
                    raise MemoryGatewayError(
                        "The empty graph could not be marked for scoped provenance deletion."
                    )
            if not await stores_provenance_in_graph(graph):
                raise MemoryGatewayError(
                    "The graph provenance marker/version could not be verified."
                )
    except MemoryGatewayError:
        raise
    except Exception:
        raise MemoryGatewayError(
            "Alice could not verify the graph provenance deletion boundary."
        ) from None


async def _create_or_verify_private_dataset_record(
    user: Any,
    tenant_id: UUID,
    name: str,
) -> UUID:
    """Create Dataset plus its exact three ACL rows in one transaction.

    Existing rows are accepted only when their ACL is already exact. A partial
    or shared legacy dataset is not silently repaired or adopted.
    """
    from sqlalchemy import select
    from sqlalchemy.exc import IntegrityError
    from sqlalchemy.orm import joinedload

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.data.methods.get_unique_dataset_id import get_unique_dataset_id
    from cognee.modules.data.models import Dataset
    from cognee.modules.users.models import ACL, Permission

    db_engine = get_relational_engine()

    def require_exact_acl(acl_rows: list[Any]) -> None:
        names: list[str] = []
        for acl in acl_rows:
            permission_name = getattr(acl.permission, "name", None)
            if (
                acl.principal_id != user.id
                or permission_name not in _ALLOWED_DATASET_PERMISSIONS
            ):
                raise MemoryGatewayError(
                    "The dataset has an unexpected or duplicate access-control entry."
                )
            names.append(permission_name)
        if (
            len(names) != len(_ALLOWED_DATASET_PERMISSIONS)
            or len(set(names)) != len(_ALLOWED_DATASET_PERMISSIONS)
            or set(names) != set(_ALLOWED_DATASET_PERMISSIONS)
        ):
            raise MemoryGatewayError(
                "The dataset does not have the exact private read/write/delete ACL."
            )

    async def load_existing(session: Any) -> Any:
        matches = (
            await session.execute(
                select(Dataset).where(
                    Dataset.name == name,
                    Dataset.owner_id == user.id,
                    Dataset.tenant_id == tenant_id,
                )
            )
        ).scalars().all()
        if len(matches) > 1:
            raise MemoryGatewayError(
                "The requested private dataset name is ambiguous."
            )
        return matches[0] if matches else None

    async def verify_existing(session: Any, dataset: Any) -> UUID:
        acl_rows = (
            await session.execute(
                select(ACL)
                .options(joinedload(ACL.permission))
                .where(ACL.dataset_id == dataset.id)
            )
        ).unique().scalars().all()
        require_exact_acl(acl_rows)
        return dataset.id

    dataset_id = await get_unique_dataset_id(name, user)
    try:
        async with db_engine.get_async_session() as session:
            existing = await load_existing(session)
            if existing is not None:
                return await verify_existing(session, existing)

            permission_rows = (
                await session.execute(
                    select(Permission).where(
                        Permission.name.in_(_ALLOWED_DATASET_PERMISSIONS)
                    )
                )
            ).scalars().all()
            permissions = {permission.name: permission for permission in permission_rows}
            if (
                len(permission_rows) != len(_ALLOWED_DATASET_PERMISSIONS)
                or set(permissions) != set(_ALLOWED_DATASET_PERMISSIONS)
            ):
                raise MemoryGatewayError(
                    "Cognee's fixed read/write/delete permission catalog must be "
                    "provisioned before Alice can create datasets."
                )

            dataset = Dataset(
                id=dataset_id,
                name=name,
                owner_id=user.id,
                tenant_id=tenant_id,
            )
            session.add(dataset)
            session.add_all(
                [
                    ACL(
                        principal_id=user.id,
                        dataset_id=dataset_id,
                        permission_id=permissions[permission_name].id,
                    )
                    for permission_name in _ALLOWED_DATASET_PERMISSIONS
                ]
            )
            await session.commit()
            return dataset_id
    except IntegrityError:
        # Another process may have committed the deterministic dataset first.
        # Adopt it only if the owner/tenant/name and complete ACL now verify.
        async with db_engine.get_async_session() as session:
            existing = await load_existing(session)
            if existing is None:
                raise MemoryGatewayError(
                    "The private dataset could not be created atomically."
                ) from None
            return await verify_existing(session, existing)




async def _resolve_owned_dataset(
    user: Any,
    tenant_id: UUID,
    dataset_ref: str | UUID,
) -> tuple[UUID, str]:
    from sqlalchemy import select

    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.modules.data.models import Dataset

    db_engine = get_relational_engine()
    async with db_engine.get_async_session() as session:
        statement = select(Dataset).where(
            Dataset.owner_id == user.id, Dataset.tenant_id == tenant_id
        )
        if isinstance(dataset_ref, UUID):
            statement = statement.where(Dataset.id == dataset_ref)
        elif isinstance(dataset_ref, str):
            normalized_ref = _validate_dataset_name(dataset_ref)
            try:
                dataset_uuid = UUID(normalized_ref)
            except ValueError:
                statement = statement.where(Dataset.name == normalized_ref)
            else:
                statement = statement.where(Dataset.id == dataset_uuid)
        else:
            raise MemoryGatewayError("Dataset selector must be an owned name or UUID.")
        matches = (await session.execute(statement)).scalars().all()
        resolved = [(dataset.id, dataset.name) for dataset in matches]
    if not resolved:
        raise MemoryDatasetNotFoundError(
            "The requested Alice-owned dataset does not exist."
        )
    if len(resolved) != 1:
        raise MemoryGatewayError(
            "The requested Alice-owned dataset name is ambiguous."
        )
    return resolved[0]


async def _create_dataset_locked(
    owner_authorized: AuthorizedMemoryContext,
    user: Any,
    name: str,
) -> tuple[UUID, str]:
    from cognee.infrastructure.databases.utils.get_or_create_dataset_database import (
        get_or_create_dataset_database,
    )
    from cognee.modules.operations import record_operation

    async with record_operation("create_dataset", user=user) as operation:
        dataset_id = await _create_or_verify_private_dataset_record(
            user, owner_authorized.context.tenant_id, name
        )
        await _resolve_owned_dataset(user, owner_authorized.context.tenant_id, dataset_id)
        operation.set_dataset(dataset_id)
        _validate_new_dataset_paths(owner_authorized, dataset_id)
        await get_or_create_dataset_database(dataset_id, user)
        await _authorize_dataset(dataset_id)
        await _verify_dataset_source_attribution(
            dataset_id, user, owner_authorized.context.tenant_id
        )
        await _verify_active_memory_store(
            dataset_id, user, require_provenance=False
        )
        return dataset_id, name


async def _recover_deleted_dataset_cleanup_intent(
    record: dict[str, Any],
    user: Any,
    owner_authorized: Any,
) -> dict[str, Any]:
    """Resume a dataset deletion from its exact journaled owner and source snapshot."""
    from .memory_journal import CleanupIntent, advance_cleanup_intent
    from .memory_recovery import (
        _inspect_dataset_recovery_sync,
        _remove_dropped_graph_files_for_scope,
    )
    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.infrastructure.locks import dataset_lock
    from cognee.modules.data.models import Data, Dataset
    from sqlalchemy import select

    dataset_id = record["dataset_id"]
    tenant_id = owner_authorized.context.tenant_id
    if record["owner_id"] != user.id or record["tenant_id"] != tenant_id:
        raise MemoryGatewayError("The pending dataset intent is outside the authorized owner scope.")

    storage = record.get("storage_snapshot")
    expected_store_paths = {
        "ladybug": str(
            Path(owner_authorized.storage.system_root_directory)
            / "databases" / str(user.id) / f"{dataset_id}.lbug"
        ),
        "lancedb": str(
            Path(owner_authorized.storage.system_root_directory)
            / "databases" / str(user.id) / f"{dataset_id}.lance.db"
        ),
    }
    if not isinstance(storage, dict) or any((
        storage.get("graph_provider") != owner_authorized.storage.graph_provider,
        storage.get("graph_handler") != owner_authorized.storage.graph_handler,
        storage.get("vector_provider") != owner_authorized.storage.vector_provider,
        storage.get("vector_handler") != owner_authorized.storage.vector_handler,
        storage.get("system_root_directory") != owner_authorized.storage.system_root_directory,
        storage.get("data_root_directory") != owner_authorized.storage.data_root_directory,
        storage.get("dataset_store_paths") != expected_store_paths,
    )):
        raise MemoryGatewayError("The recorded dataset storage snapshot differs from current authorization.")

    source = record.get("source_snapshot")
    items = source.get("items") if isinstance(source, dict) else None
    if not isinstance(items, list):
        raise MemoryGatewayError("The pending dataset source snapshot is malformed.")
    source_snapshot: dict[UUID, tuple[str, ...]] = {}
    for item in items:
        if not isinstance(item, dict):
            raise MemoryGatewayError("The pending dataset source item is malformed.")
        data_id = UUID(str(item.get("data_id")))
        locations = item.get("locations")
        if (
            data_id in source_snapshot
            or not isinstance(locations, list)
            or any(not isinstance(value, str) or not value for value in locations)
            or len(set(locations)) != len(locations)
        ):
            raise MemoryGatewayError("The pending dataset source snapshot is ambiguous.")
        source_snapshot[data_id] = tuple(locations)

    intent = CleanupIntent(
        operation_id=record["operation_id"],
        owner_id=record["owner_id"],
        tenant_id=record["tenant_id"],
        dataset_id=dataset_id,
        operation_kind=record["operation_kind"],
        phase=record["phase"],
        status=record["status"],
        revision=int(record["revision"]),
    )
    phases = (
        "prepared",
        "routing_removed",
        "auxiliary_removed",
        "cognee_delete_reconciled",
        "files_verified",
        "completed",
    )
    if intent.phase not in phases:
        raise MemoryGatewayError("The pending dataset intent has an unknown lifecycle phase.")

    db_engine = get_relational_engine()
    async with db_engine.get_async_session() as session:
        dataset = await session.scalar(select(Dataset).where(Dataset.id == dataset_id))

    if dataset is not None and (
        dataset.owner_id != user.id or dataset.tenant_id != tenant_id
    ):
        raise MemoryGatewayError("The journaled dataset ID now resolves outside its recorded scope.")
    if dataset is not None and phases.index(intent.phase) >= phases.index("cognee_delete_reconciled"):
        raise MemoryGatewayError("The dataset row reappeared after deletion was journaled as reconciled.")

    if dataset is not None:
        authorized = await _authorize_dataset(dataset_id)
        if authorized.context.service_user_id != user.id or authorized.context.tenant_id != tenant_id:
            raise MemoryGatewayError("The pending dataset authorization changed.")
        async with dataset_lock(dataset_id):
            authorized = await _authorize_dataset(dataset_id)
            if (
                authorized.context.service_user_id != user.id
                or authorized.context.tenant_id != tenant_id
            ):
                raise MemoryGatewayError("The pending dataset authorization changed under lock.")
            report = await asyncio.to_thread(_inspect_dataset_recovery_sync, dataset_id)
            components = report.get("components", {})
            safe_path_fields = (
                "memory_databases_root", "memory_owner_root", "ladybug_store",
                "ladybug_wal", "ladybug_checkpoint_wal", "ladybug_shadow",
                "ladybug_pinned_checkpoint_marker", "ladybug_lock",
                "ladybug_checkpoint_intent_lock", "ladybug_checkpoint_apply_lock",
                "lancedb_store",
            )
            if (
                components.get("storage_metadata") != "valid"
                or components.get("access_control") != "valid"
                or components.get("source_paths") != "safe"
                or components.get("source_scope_consistent") is not True
                or report.get("recovery") == "native_checkpoint_pending"
                or any(components.get(field) not in ("present", "missing") for field in safe_path_fields)
            ):
                raise MemoryGatewayError("The pending dataset no longer passes its storage and ACL checks.")

            async with db_engine.get_async_session() as session:
                data_rows = (
                    await session.execute(
                        select(
                            Data.id, Data.owner_id, Data.tenant_id,
                        ).where(Data.dataset_id == dataset_id)
                    )
                ).all()
            current_ids = {row.id for row in data_rows}
            if (
                any(row.owner_id != user.id or row.tenant_id != tenant_id for row in data_rows)
                or not current_ids.issubset(set(source_snapshot))
                or (
                    phases.index(intent.phase) < phases.index("auxiliary_removed")
                    and current_ids != set(source_snapshot)
                )
            ):
                raise MemoryGatewayError("The current dataset source inventory differs from its durable snapshot.")
            if current_ids:
                current_snapshot = await _snapshot_source_files(
                    dataset_id, user, tenant_id,
                    owner_authorized.storage.data_root_directory, current_ids
                )
                if any(current_snapshot.get(data_id) != source_snapshot[data_id] for data_id in current_ids):
                    raise MemoryGatewayError("A dataset source location changed after its deletion intent was recorded.")

            from cognee.modules.search.dataset_routing import remove_dataset_routes
            from cognee.modules.search.operations import delete_dataset_search_history
            from cognee.modules.operations import record_operation
            from cognee.modules.session_lifecycle.invalidate_sessions import invalidate_sessions_for_dataset

            route_ids = list(source_snapshot)
            await remove_dataset_routes(dataset_id, route_ids)
            if phases.index(intent.phase) < phases.index("routing_removed"):
                intent = await advance_cleanup_intent(intent, phase="routing_removed")

            if phases.index(intent.phase) < phases.index("auxiliary_removed"):
                await _verify_dataset_auxiliary_attribution(dataset_id, user, tenant_id)
                await delete_dataset_search_history(dataset_id)
                await _delete_dataset_edge_evidence(dataset_id, user, tenant_id)
                intent = await advance_cleanup_intent(intent, phase="auxiliary_removed")

            try:
                await invalidate_sessions_for_dataset(dataset_id)
            except Exception:
                pass

            async with db_engine.get_async_session() as session:
                dataset = await session.scalar(
                    select(Dataset).where(
                        Dataset.id == dataset_id,
                        Dataset.owner_id == user.id,
                        Dataset.tenant_id == tenant_id,
                    )
                )
            if dataset is None:
                raise MemoryGatewayError("The authorized dataset disappeared before Cognee deletion resumed.")
            from cognee.modules.data.methods.delete_dataset import (
                delete_dataset as cognee_delete_dataset,
            )
            async with record_operation("forget", user=user) as operation:
                operation.set_dataset(dataset_id)
                await cognee_delete_dataset(dataset)
    else:
        # A missing Dataset row is not enough on its own. Before touching
        # history/evidence, prove the source and storage/ACL ownership records
        # are already absent; those records cannot be safely inferred later.
        from cognee.modules.data.models import (
            DatasetConfiguration,
        )
        from cognee.modules.users.models import ACL, DatasetDatabase
        async with db_engine.get_async_session() as session:
            for model, column, label in (
                (Data, Data.dataset_id, "source records"),
                (DatasetDatabase, DatasetDatabase.dataset_id, "storage metadata"),
                (ACL, ACL.dataset_id, "ACL records"),
                (DatasetConfiguration, DatasetConfiguration.dataset_id, "dataset configuration"),
            ):
                remaining = await session.scalar(
                    select(column).where(column == dataset_id).limit(1)
                )
                if remaining is not None:
                    raise MemoryGatewayError(
                        f"The deleted dataset still has relational {label}; cleanup was preserved."
                    )
        from cognee.modules.search.dataset_routing import remove_dataset_routes
        await remove_dataset_routes(dataset_id, list(source_snapshot))
        from cognee.modules.search.operations import delete_dataset_search_history
        await delete_dataset_search_history(dataset_id)
        await _delete_dataset_edge_evidence(dataset_id, user, tenant_id)
        if phases.index(intent.phase) < phases.index("routing_removed"):
            intent = await advance_cleanup_intent(intent, phase="routing_removed")
        if phases.index(intent.phase) < phases.index("auxiliary_removed"):
            intent = await advance_cleanup_intent(intent, phase="auxiliary_removed")
    # Recheck relational absence before recording the low-level deletion as
    # reconciled. If Cognee returned without removing all rows, leave the
    # previous phase pending so a later worker can retry safely.
    # Recheck relational absence and resume the append-only tombstone regardless
    # of whether the original worker or this recovery worker removed the row.
    await _verify_dataset_relational_cleanup(dataset_id)
    if phases.index(intent.phase) < phases.index("cognee_delete_reconciled"):
        intent = await advance_cleanup_intent(
            intent, phase="cognee_delete_reconciled"
        )
    from cognee.modules.provenance.tombstones import tombstone_dataset
    await tombstone_dataset(dataset_id, user=user)
    _remove_dropped_graph_files_for_scope(
        owner_authorized.storage.system_root_directory, user.id, dataset_id
    )
    file_cleanup = await _verify_source_file_cleanup(
        source_snapshot, owner_authorized.storage.data_root_directory
    )
    if file_cleanup["status"] == "pending":
        return {
            "operation_id": str(intent.operation_id),
            "status": "partial",
            "reason": "unreferenced_source_file_preserved",
            "source_file_cleanup": file_cleanup,
        }
    if phases.index(intent.phase) < phases.index("files_verified"):
        intent = await advance_cleanup_intent(intent, phase="files_verified")
    await advance_cleanup_intent(intent, phase="completed", status="completed")
    return {
        "operation_id": str(intent.operation_id),
        "status": "recovered",
        "dataset_id": str(dataset_id),
        "dataset_name": storage.get("dataset_name", ""),
        "source_file_cleanup": file_cleanup,
    }




def _replacement_id_from_cleanup_intent(
    record: dict[str, Any],
    source_snapshot: dict[UUID, tuple[str, ...]],
) -> UUID:
    """Require a distinct, durable replacement ID before resuming source deletion."""
    snapshot = record.get("source_snapshot")
    if not isinstance(snapshot, dict):
        raise MemoryGatewayError("The pending replacement snapshot is malformed.")
    try:
        replacement_id = UUID(str(snapshot.get("replacement_data_id")))
    except (TypeError, ValueError):
        raise MemoryGatewayError(
            "The pending replacement intent does not identify a verifiable replacement item."
        ) from None
    if replacement_id in source_snapshot:
        raise MemoryGatewayError(
            "The recorded replacement item overlaps the source items scheduled for deletion."
        )
    return replacement_id


async def _recover_replace_merge_cleanup_intent(
    record: dict[str, Any],
    user: Any,
    tenant_id: UUID,
    data_root: str | Path,
) -> dict[str, Any]:
    """Resume a recorded replace/merge source deletion and rebuild its exact dataset."""
    from .memory_journal import CleanupIntent, advance_cleanup_intent
    from .memory_recovery import (
        _drop_dataset_derived_stores,
        _inspect_dataset_recovery_sync,
        rebuild_dataset_from_sources,
    )
    from cognee.api.v1.datasets.datasets import datasets as cognee_datasets
    from cognee.infrastructure.databases.relational import get_relational_engine
    from cognee.infrastructure.locks import dataset_lock
    from cognee.modules.data.models import Data
    from sqlalchemy import select

    dataset_id = record["dataset_id"]
    if record["owner_id"] != user.id or record["tenant_id"] != tenant_id:
        raise MemoryGatewayError("The pending replacement intent is outside the authorized scope.")
    snapshot = record.get("source_snapshot")
    items = snapshot.get("items") if isinstance(snapshot, dict) else None
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        raise MemoryGatewayError("The pending replacement snapshot is malformed.")
    source_snapshot: dict[UUID, tuple[str, ...]] = {}
    for item in items:
        if not isinstance(item, dict):
            raise MemoryGatewayError("The pending replacement item is malformed.")
        data_id = UUID(str(item.get("data_id")))
        locations = item.get("locations")
        if (
            data_id in source_snapshot
            or not isinstance(locations, list)
            or any(not isinstance(value, str) or not value for value in locations)
            or len(set(locations)) != len(locations)
        ):
            raise MemoryGatewayError("The pending replacement source snapshot is ambiguous.")
        source_snapshot[data_id] = tuple(locations)
    replacement_id = _replacement_id_from_cleanup_intent(record, source_snapshot)

    authorized = await _authorize_dataset(dataset_id)
    if authorized.context.service_user_id != user.id or authorized.context.tenant_id != tenant_id:
        raise MemoryGatewayError("The pending replacement dataset authorization changed.")

    intent = CleanupIntent(
        operation_id=record["operation_id"],
        owner_id=record["owner_id"],
        tenant_id=record["tenant_id"],
        dataset_id=record["dataset_id"],
        operation_kind=record["operation_kind"],
        phase=record["phase"],
        status=record["status"],
        revision=int(record["revision"]),
    )
    phases = (
        "prepared",
        "source_deletion_started",
        "source_deleted",
        "evidence_reconciled",
        "files_verified",
        "completed",
    )
    db_engine = get_relational_engine()

    async with dataset_lock(dataset_id):
        authorized = await _authorize_dataset(dataset_id)
        if authorized.context.service_user_id != user.id or authorized.context.tenant_id != tenant_id:
            raise MemoryGatewayError("The pending replacement authorization changed under lock.")
        async with db_engine.get_async_session() as session:
            replacement_row = await session.scalar(
                select(Data.id).where(
                    Data.id == replacement_id,
                    Data.dataset_id == dataset_id,
                    Data.owner_id == user.id,
                    Data.tenant_id == tenant_id,
                )
            )
        if replacement_row is None:
            raise MemoryGatewayError(
                "The recorded replacement item is no longer present in its authorized dataset; "
                "the original source items were preserved."
            )

        report = await asyncio.to_thread(_inspect_dataset_recovery_sync, dataset_id)
        components = report.get("components", {})
        if (
            report.get("recovery") != "rebuild_available"
            or components.get("source_scope_consistent") is not True
            or components.get("source_inventory_consistent") is not True
            or components.get("source_files") != "verified"
            or components.get("source_paths") != "safe"
            or components.get("access_control") != "valid"
            or components.get("storage_metadata") != "valid"
        ):
            raise MemoryGatewayError("The pending replacement dataset failed recovery preflight.")
        await _verify_dataset_auxiliary_attribution(dataset_id, user, tenant_id)

        if phases.index(intent.phase) < phases.index("source_deletion_started"):
            intent = await advance_cleanup_intent(
                intent, phase="source_deletion_started"
            )

        for data_id, expected_locations in source_snapshot.items():
            async with db_engine.get_async_session() as session:
                row = await session.scalar(select(Data).where(Data.id == data_id))
            if row is None:
                continue
            if (
                row.dataset_id != dataset_id
                or row.owner_id != user.id
                or row.tenant_id != tenant_id
            ):
                raise MemoryGatewayError("A pending source ID resolves outside its recorded scope.")
            if phases.index(intent.phase) >= phases.index("source_deleted"):
                raise MemoryGatewayError("A source row reappeared after the journal recorded its deletion.")
            current = await _snapshot_source_files(
                dataset_id, user, tenant_id, data_root, {data_id}
            )
            if current.get(data_id) != expected_locations:
                raise MemoryGatewayError("A pending source location differs from its durable snapshot.")
            try:
                await cognee_datasets.delete_data(
                    dataset_id=dataset_id,
                    data_id=data_id,
                    user=user,
                    delete_dataset_if_empty=False,
                )
            except Exception:
                # Cognee can raise after committing its relational delete; the
                # authoritative scoped Data row below decides whether retry is safe.
                pass
            async with db_engine.get_async_session() as session:
                still_present = await session.scalar(
                    select(Data.id).where(
                        Data.id == data_id,
                        Data.dataset_id == dataset_id,
                        Data.owner_id == user.id,
                        Data.tenant_id == tenant_id,
                    )
                )
            if still_present is not None:
                return {
                    "operation_id": str(intent.operation_id),
                    "status": "partial",
                    "reason": "source_deletion_still_pending",
                    "remaining_data_id": str(data_id),
                }

        async with db_engine.get_async_session() as session:
            remaining = (
                await session.execute(
                    select(Data.id).where(
                        Data.id.in_(set(source_snapshot)),
                        Data.dataset_id == dataset_id,
                        Data.owner_id == user.id,
                        Data.tenant_id == tenant_id,
                    )
                )
            ).scalars().all()
        if remaining:
            raise MemoryGatewayError("One or more selected source rows remain after recovery.")

        if phases.index(intent.phase) < phases.index("source_deleted"):
            intent = await advance_cleanup_intent(intent, phase="source_deleted")

        for data_id in source_snapshot:
            await _reconcile_deleted_item_evidence(
                dataset_id, data_id, user, tenant_id
            )
        if phases.index(intent.phase) < phases.index("evidence_reconciled"):
            intent = await advance_cleanup_intent(intent, phase="evidence_reconciled")

        rebuild_report = await asyncio.to_thread(
            _inspect_dataset_recovery_sync, dataset_id
        )
        rebuild_components = rebuild_report.get("components", {})
        if (
            rebuild_report.get("recovery") != "rebuild_available"
            or rebuild_components.get("source_scope_consistent") is not True
            or rebuild_components.get("source_inventory_consistent") is not True
            or rebuild_components.get("source_files") != "verified"
            or rebuild_components.get("source_paths") != "safe"
            or rebuild_components.get("access_control") != "valid"
            or rebuild_components.get("storage_metadata") != "valid"
        ):
            raise MemoryGatewayError("The remaining replacement sources are not safe to rebuild.")
        expected_ids = set(
            rebuild_report.get("source_reconciliation", {}).get("source_item_ids", [])
        )
        await _drop_dataset_derived_stores(authorized, dataset_id)
        await _verify_active_memory_store(dataset_id, user)
        await rebuild_dataset_from_sources(dataset_id, user)

        completed_report = await asyncio.to_thread(
            _inspect_dataset_recovery_sync, dataset_id
        )
        completed_components = completed_report.get("components", {})
        completed_ids = set(
            completed_report.get("source_reconciliation", {}).get("source_item_ids", [])
        )
        if (
            completed_ids != expected_ids
            or completed_components.get("source_scope_consistent") is not True
            or completed_components.get("source_inventory_consistent") is not True
            or completed_components.get("source_files") != "verified"
            or completed_components.get("source_paths") != "safe"
        ):
            raise MemoryGatewayError("The replacement rebuild did not preserve the verified source inventory.")

        file_cleanup = await _verify_source_file_cleanup(source_snapshot, data_root)
        if file_cleanup["status"] == "pending":
            return {
                "operation_id": str(intent.operation_id),
                "status": "partial",
                "reason": "unreferenced_source_file_preserved",
                "source_file_cleanup": file_cleanup,
            }
        if phases.index(intent.phase) < phases.index("files_verified"):
            intent = await advance_cleanup_intent(intent, phase="files_verified")
        await advance_cleanup_intent(intent, phase="completed", status="completed")
        return {
            "operation_id": str(intent.operation_id),
            "status": "recovered",
            "removed_data_ids": [str(value) for value in source_snapshot],
            "source_file_cleanup": file_cleanup,
            "recovered_rebuild": True,
        }


class MemoryGateway:
    """Manage only datasets owned by Alice's configured Cognee service identity."""

    async def list_datasets(self) -> list[dict[str, str]]:
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            from sqlalchemy import select

            from cognee.infrastructure.databases.relational import get_relational_engine
            from cognee.modules.data.models import Dataset

            db_engine = get_relational_engine()
            async with db_engine.get_async_session() as session:
                datasets = (
                    await session.execute(
                        select(Dataset)
                        .where(
                            Dataset.owner_id == user.id,
                            Dataset.tenant_id == owner_authorized.context.tenant_id,
                        )
                        .order_by(Dataset.name, Dataset.id)
                    )
                ).scalars().all()
            result = []
            for dataset in datasets:
                authorized_dataset = await _authorize_dataset(dataset.id)
                if (
                    authorized_dataset.context.service_user_id != user.id
                    or authorized_dataset.context.tenant_id != owner_authorized.context.tenant_id
                ):
                    raise MemoryGatewayError(
                        "A listed dataset no longer matches Alice's authorized owner scope."
                    )
                result.append({"id": str(dataset.id), "name": dataset.name})
            return result

    async def create_dataset(self, dataset_name: str) -> dict[str, str]:
        """Create or resume provisioning of one private dataset, without share ACLs."""
        name = _validate_dataset_name(dataset_name)
        recovery = await self.recover_pending_cleanup_intents(name)
        if (
            recovery.get("status") == "partial"
            and recovery.get("pending_intents_inspected", 0)
            and not _pending_cleanup_only_preserves_unreferenced_files(recovery)
        ):
            raise MemoryGatewayError("A previous cleanup intent remains pending; Alice cannot create a dataset yet.")
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            try:
                dataset_id, resolved_name = await _create_dataset_locked(
                    owner_authorized, user, name
                )
                return {"id": str(dataset_id), "name": resolved_name}
            except MemoryGatewayError:
                raise
            except Exception:
                raise MemoryGatewayError(
                    "Alice could not finish creating the private memory dataset."
                ) from None

    async def remember(self, text: str, dataset_name: str = "personal") -> dict[str, Any]:
        """Store bounded literal text in one owner-scoped permanent dataset."""
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise MemoryGatewayError("Memory text must contain 1–8000 characters.")
        name = _validate_dataset_name(dataset_name)
        recovery = await self.recover_pending_cleanup_intents(name)
        if (
            recovery.get("status") == "partial"
            and recovery.get("pending_intents_inspected", 0)
            and not _pending_cleanup_only_preserves_unreferenced_files(recovery)
        ):
            raise MemoryGatewayError("A previous cleanup intent remains pending; Alice cannot add memory yet.")
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            try:
                try:
                    dataset_id, resolved_name = await _resolve_owned_dataset(
                        user, owner_authorized.context.tenant_id, name
                    )
                except MemoryDatasetNotFoundError:
                    dataset_id, resolved_name = await _create_dataset_locked(
                        owner_authorized, user, name
                    )
                await _assert_no_pending_cleanup_intents(
                    user.id,
                    owner_authorized.context.tenant_id,
                    dataset_id,
                    allow_preserved_unreferenced_files=True,
                    data_root=owner_authorized.storage.data_root_directory,
                )
                await _authorize_dataset(dataset_id)
                await _verify_dataset_source_attribution(
                    dataset_id, user, owner_authorized.context.tenant_id
                )
                await _verify_dataset_auxiliary_attribution(
                    dataset_id, user, owner_authorized.context.tenant_id
                )
                await _verify_active_memory_store(dataset_id, user)
                from cognee.api.v1.remember.remember import remember as cognee_remember
                from cognee.tasks.ingestion.data_item import DataItem

                result = await cognee_remember(
                    DataItem(data=text, literal_text=True),
                    dataset_name=resolved_name,
                    dataset_id=dataset_id,
                    session_id=None,
                    run_in_background=False,
                    self_improvement=False,
                    data_cache=False,
                    user=user,
                )
                if (
                    getattr(result, "status", None) != "completed"
                    or getattr(result, "error", None) is not None
                ):
                    raise MemoryGatewayError(
                        "Cognee did not complete the permanent memory ingestion."
                    )
                result_items = getattr(result, "items", []) or []
                item_ids = [
                    str(item["id"])
                    for item in result_items
                    if isinstance(item, dict) and item.get("id")
                ]
                return {
                    "status": "stored",
                    "dataset_id": str(dataset_id),
                    "dataset_name": resolved_name,
                    "item_ids": item_ids,
                    "items_processed": int(getattr(result, "items_processed", 0)),
                    "content_hash": getattr(result, "content_hash", None),
                }
            except MemoryGatewayError:
                raise
            except Exception:
                raise MemoryGatewayError(
                    "Alice could not store the requested private memory."
                ) from None

    async def recall(
        self, query: str, dataset_ref: str | UUID | None = None, top_k: int = 5
    ) -> list[dict[str, Any]]:
        """Search only explicitly authorized Alice-owned datasets."""
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise MemoryGatewayError("Memory query must contain 1–2000 characters.")
        if type(top_k) is not int or not 1 <= top_k <= 10:
            raise MemoryGatewayError("Memory result limit must be between 1 and 10.")
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            try:
                if dataset_ref is None:
                    from sqlalchemy import select
                    from cognee.infrastructure.databases.relational import get_relational_engine
                    from cognee.modules.data.models import Dataset
                    db_engine = get_relational_engine()
                    async with db_engine.get_async_session() as session:
                        dataset_ids = (
                            await session.execute(
                                select(Dataset.id).where(
                                    Dataset.owner_id == user.id,
                                    Dataset.tenant_id == owner_authorized.context.tenant_id,
                                )
                            )
                        ).scalars().all()
                else:
                    dataset_id, _ = await _resolve_owned_dataset(
                        user, owner_authorized.context.tenant_id, dataset_ref
                    )
                    dataset_ids = [dataset_id]
                if not dataset_ids:
                    return []
                for dataset_id in dataset_ids:
                    await _authorize_dataset(dataset_id)
                    await _verify_dataset_source_attribution(
                        dataset_id, user, owner_authorized.context.tenant_id
                    )
                    await _verify_active_memory_store(
                        dataset_id, user, require_provenance=False
                    )
                from cognee.api.v1.recall.recall import recall as cognee_recall
                from cognee.modules.search.types import SearchType
                results = await cognee_recall(
                    query.strip(),
                    query_type=SearchType.GRAPH_COMPLETION,
                    dataset_ids=list(dataset_ids),
                    top_k=top_k,
                    auto_route=False,
                    scope=["graph"],
                    session_id=None,
                    record_context_usage=False,
                    include_references=True,
                    tool_connections=[],
                    user=user,
                )
                return [
                    (
                        item.model_dump(mode="json")
                        if hasattr(item, "model_dump")
                        else {"text": str(item)}
                    )
                    for item in results[:top_k]
                ]
            except MemoryGatewayError:
                raise
            except Exception:
                raise MemoryGatewayError(
                    "Alice could not retrieve the requested private memories."
                ) from None

    async def list_memory_items(
        self, dataset_ref: str | UUID, limit: int = 50
    ) -> list[dict[str, Any]]:
        """List safe metadata and stable IDs for items in one owned dataset."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MemoryGatewayError("Memory item limit must be between 1 and 100.")
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            dataset_id, _ = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_ref
            )
            await _authorize_dataset(dataset_id)
            await _verify_dataset_source_attribution(
                dataset_id, user, owner_authorized.context.tenant_id
            )
            from sqlalchemy import select
            from cognee.infrastructure.databases.relational import get_relational_engine
            from cognee.modules.data.models import Data
            db_engine = get_relational_engine()
            async with db_engine.get_async_session() as session:
                rows = (
                    await session.execute(
                        select(
                            Data.id, Data.name, Data.label, Data.content_hash,
                            Data.created_at, Data.token_count,
                        )
                        .where(
                            Data.dataset_id == dataset_id,
                            Data.owner_id == user.id,
                            Data.tenant_id == owner_authorized.context.tenant_id,
                        )
                        .order_by(Data.created_at.desc(), Data.id)
                        .limit(limit)
                    )
                ).all()
                return [
                    {
                        "id": str(row.id),
                        "name": row.name,
                        "label": row.label,
                        "content_hash": row.content_hash,
                        "created_at": row.created_at.isoformat() if row.created_at else None,
                        "token_count": row.token_count,
                    }
                    for row in rows
                ]

    async def get_memory_item(
        self, dataset_ref: str | UUID, data_id: UUID
    ) -> dict[str, Any]:
        """Read one bounded literal-text memory item from an Alice-owned dataset."""
        if not isinstance(data_id, UUID):
            raise MemoryGatewayError("Memory item selector must be a UUID.")
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            dataset_id, dataset_name = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_ref
            )
            await _authorize_dataset(dataset_id)
            await _verify_dataset_source_attribution(
                dataset_id, user, owner_authorized.context.tenant_id
            )

            from sqlalchemy import select
            from cognee.infrastructure.databases.relational import get_relational_engine
            from cognee.modules.data.models import Data

            db_engine = get_relational_engine()
            async with db_engine.get_async_session() as session:
                row = (
                    await session.execute(
                        select(
                            Data.id, Data.name, Data.extension, Data.mime_type,
                            Data.raw_data_location, Data.data_size,
                            Data.created_at, Data.content_hash,
                        ).where(
                            Data.id == data_id,
                            Data.dataset_id == dataset_id,
                            Data.owner_id == user.id,
                            Data.tenant_id == owner_authorized.context.tenant_id,
                        )
                    )
                ).one_or_none()

            if row is None:
                raise MemoryGatewayError(
                    "The selected memory item does not exist in that owned dataset."
                )
            if (
                (row.mime_type or "").lower() != "text/plain"
                or (row.extension or "").lower().lstrip(".") != "txt"
                or not row.raw_data_location
                or row.data_size is None
                or row.data_size < 0
                or row.data_size > 65536
            ):
                raise MemoryGatewayError(
                    "The selected item is not a supported bounded plain-text memory."
                )

            from urllib.parse import unquote, urlsplit
            import os
            from cognee.infrastructure.files.storage import get_file_storage

            location = str(row.raw_data_location)
            parsed = urlsplit(location)
            if (
                parsed.scheme != "file"
                or parsed.netloc
                or parsed.query
                or parsed.fragment
                or not parsed.path.startswith("/")
            ):
                raise MemoryGatewayError(
                    "The selected memory does not use Alice's local managed text storage."
                )
            root = Path(owner_authorized.storage.data_root_directory).resolve(strict=True)
            candidate = Path(os.path.normpath(unquote(parsed.path)))
            try:
                validate_memory_path(
                    candidate, root, expected_kind="file", must_exist=True
                )
            except UnsafeMemoryPathError:
                raise MemoryGatewayError(
                    "The selected memory file is missing, symlinked, or outside "
                    "Alice's dedicated data root."
                ) from None

            storage = get_file_storage(str(root))
            try:
                async with storage.open(str(candidate), "rb") as stored_file:
                    content = stored_file.read(65537)
            except Exception:
                raise MemoryGatewayError(
                    "Alice could not safely read the selected memory item."
                ) from None
            if len(content) > 65536:
                raise MemoryGatewayError(
                    "The selected memory item exceeds Alice's read limit."
                )
            try:
                decoded = content.decode("utf-8", errors="strict")
            except UnicodeDecodeError:
                raise MemoryGatewayError(
                    "The selected memory item is not valid UTF-8 text."
                ) from None

            return {
                "id": str(row.id),
                "dataset_id": str(dataset_id),
                "dataset_name": dataset_name,
                "name": row.name,
                "content": decoded,
                "content_hash": row.content_hash,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }

    async def rebuild_dataset_memory(self, dataset_ref: str | UUID) -> dict[str, Any]:
        """Use the single guarded recovery path; never invoke cognify directly."""
        recovery = await self.recover_pending_cleanup_intents(dataset_ref)
        if (
            recovery.get("status") == "partial"
            and recovery.get("pending_intents_inspected", 0)
            and not _pending_cleanup_only_preserves_unreferenced_files(recovery)
        ):
            raise MemoryGatewayError("A previous cleanup intent remains pending; Alice cannot rebuild yet.")
        from .memory_recovery import recover_dataset_memory

        return await recover_dataset_memory(dataset_ref)

    async def repair_dataset_derived_memory(self, dataset_ref: str | UUID) -> dict[str, Any]:
        """Autonomously repair proven derived-store drift, preserving unknown data."""
        recovery = await self.recover_pending_cleanup_intents(dataset_ref)
        if (
            recovery.get("status") == "partial"
            and recovery.get("pending_intents_inspected", 0)
            and not _pending_cleanup_only_preserves_unreferenced_files(recovery)
        ):
            raise MemoryGatewayError("A previous cleanup intent remains pending; Alice cannot repair yet.")
        from .memory_recovery import repair_dataset_derived_memory

        return await repair_dataset_derived_memory(dataset_ref)

    async def forget_item(self, dataset_ref: str | UUID, data_id: UUID) -> dict[str, Any]:
        """Forget one source item; rebuild the remaining dataset if an index is damaged."""
        if not isinstance(data_id, UUID):
            raise MemoryGatewayError("Memory item selector must be a UUID.")
        recovery = await self.recover_pending_cleanup_intents(dataset_ref)
        if recovery.get("status") == "partial" and recovery.get("pending_intents_inspected", 0):
            raise MemoryGatewayError(
                "A previous cleanup intent remains pending; Alice could not safely start another deletion."
            )
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            dataset_id, dataset_name = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_ref
            )
            await _assert_no_pending_cleanup_intents(
                user.id, owner_authorized.context.tenant_id, dataset_id
            )
            dataset_authorized = await _authorize_dataset(dataset_id)

            from cognee.api.v1.datasets.datasets import datasets as cognee_datasets

            source_file_snapshot: dict[UUID, tuple[str, ...]] | None = None
            cleanup_intent = None

            async def delete_selected_item() -> dict[str, Any]:
                nonlocal source_file_snapshot, cleanup_intent
                await _verify_dataset_auxiliary_attribution(
                    dataset_id, user, owner_authorized.context.tenant_id
                )
                if source_file_snapshot is None:
                    source_file_snapshot = await _snapshot_source_files(
                        dataset_id,
                        user,
                        owner_authorized.context.tenant_id,
                        owner_authorized.storage.data_root_directory,
                        {data_id},
                    )
                if cleanup_intent is None:
                    from .memory_journal import create_cleanup_intent
                    cleanup_intent = await create_cleanup_intent(
                        owner_id=user.id,
                        tenant_id=owner_authorized.context.tenant_id,
                        dataset_id=dataset_id,
                        operation_kind="forget_item",
                        source_snapshot={
                            "dataset_name": dataset_name,
                            "items": [
                                {
                                    "data_id": str(item_id),
                                    "locations": list(locations),
                                }
                                for item_id, locations in source_file_snapshot.items()
                            ]
                        },
                    )
                try:
                    receipt = await cognee_datasets.delete_data(
                        dataset_id=dataset_id,
                        data_id=data_id,
                        user=user,
                        delete_dataset_if_empty=False,
                    )
                except Exception:
                    # Cognee commits the Data row before best-effort evidence cleanup.
                    # Reconcile only this exact item if that first commit succeeded.
                    await _reconcile_deleted_item_evidence(
                        dataset_id, data_id, user, owner_authorized.context.tenant_id
                    )
                    raise
                if (
                    not isinstance(receipt, dict)
                    or receipt.get("status") != "success"
                    or receipt.get("data_record_found") is not True
                    or receipt.get("data_remaining") is not False
                ):
                    raise MemoryGatewayError(
                        "Cognee did not confirm deletion of the selected source record."
                    )
                from .memory_journal import advance_cleanup_intent
                cleanup_intent = await advance_cleanup_intent(
                    cleanup_intent, phase="source_deleted"
                )
                await _reconcile_deleted_item_evidence(
                    dataset_id, data_id, user, owner_authorized.context.tenant_id
                )
                cleanup_intent = await advance_cleanup_intent(
                    cleanup_intent, phase="evidence_reconciled"
                )
                file_cleanup = await _verify_source_file_cleanup(
                    source_file_snapshot or {}, owner_authorized.storage.data_root_directory
                )
                receipt["source_file_cleanup"] = file_cleanup["status"]
                receipt["source_file_cleanup_details"] = file_cleanup
                cleanup_intent = await advance_cleanup_intent(
                    cleanup_intent,
                    phase="files_verified" if file_cleanup["status"] == "verified" else "evidence_reconciled",
                )
                if file_cleanup["status"] == "verified":
                    cleanup_intent = await advance_cleanup_intent(
                        cleanup_intent, phase="completed", status="completed"
                    )
                if file_cleanup["status"] == "pending":
                    return {
                        **receipt,
                        "status": "partial",
                        "item_deletion_status": receipt.get("status"),
                    }
                return receipt

            try:
                from cognee.infrastructure.locks import dataset_lock

                async with dataset_lock(dataset_id):
                    dataset_authorized = await _authorize_dataset(dataset_id)
                    if (
                        dataset_authorized.context.service_user_id != user.id
                        or dataset_authorized.context.tenant_id != owner_authorized.context.tenant_id
                    ):
                        raise MemoryGatewayError(
                            "The selected dataset authorization changed before deletion."
                        )
                    from .memory_recovery import _inspect_dataset_recovery_sync

                    delete_report = await asyncio.to_thread(
                        _inspect_dataset_recovery_sync, dataset_id
                    )
                    delete_components = delete_report.get("components", {})
                    if (
                        delete_components.get("source_scope_consistent") is not True
                        or delete_components.get("source_inventory_consistent") is not True
                        or delete_components.get("access_control") != "valid"
                        or delete_components.get("storage_metadata") != "valid"
                        or delete_components.get("source_paths") != "safe"
                    ):
                        raise MemoryGatewayError(
                            "The dataset source ownership, ACL, metadata or paths "
                            "could not be verified before item deletion."
                        )
                    await _verify_active_memory_store(dataset_id, user)
                    return await delete_selected_item()
            except Exception:
                # The first attempt may have failed before or during index
                # cleanup. Replace only this dataset's derived stores, retry
                # the source deletion, then rebuild every remaining source item.
                try:
                    from .memory_recovery import (
                        _drop_dataset_derived_stores,
                        _inspect_dataset_recovery_sync,
                        rebuild_dataset_from_sources,
                    )

                    recovery_report = await asyncio.to_thread(
                        _inspect_dataset_recovery_sync, dataset_id
                    )
                    recovery_components = recovery_report["components"]
                    if recovery_components.get("source_paths") != "safe":
                        raise MemoryGatewayError(
                            "The selected dataset contains a source path outside Alice's dedicated data root."
                        )

                    from cognee.infrastructure.locks import dataset_lock

                    async with dataset_lock(dataset_id):
                        dataset_authorized = await _authorize_dataset(dataset_id)
                        if (
                            dataset_authorized.context.service_user_id != user.id
                            or dataset_authorized.context.tenant_id != owner_authorized.context.tenant_id
                        ):
                            raise MemoryGatewayError(
                                "The selected dataset authorization changed before recovery."
                            )
                        locked_report = await asyncio.to_thread(
                            _inspect_dataset_recovery_sync, dataset_id
                        )
                        locked_components = locked_report.get("components", {})
                        if (
                            locked_report.get("recovery") != "rebuild_available"
                            or locked_components.get("access_control") != "valid"
                            or locked_components.get("storage_metadata") != "valid"
                            or locked_components.get("source_paths") != "safe"
                            or locked_components.get("source_scope_consistent") is not True
                        ):
                            raise MemoryGatewayError(
                                "The selected dataset no longer meets the recovery preflight."
                            )
                        await _verify_dataset_auxiliary_attribution(
                            dataset_id, user, owner_authorized.context.tenant_id
                        )
                        await _drop_dataset_derived_stores(
                            dataset_authorized, dataset_id
                        )
                        await _verify_active_memory_store(dataset_id, user)
                        receipt = await delete_selected_item()

                        remaining_report = await asyncio.to_thread(
                            _inspect_dataset_recovery_sync, dataset_id
                        )
                        remaining_components = remaining_report["components"]
                        if (
                            remaining_report.get("recovery") != "rebuild_available"
                            or remaining_components.get("source_scope_consistent") is not True
                            or remaining_components.get("source_inventory_consistent") is not True
                            or remaining_components.get("source_paths") != "safe"
                            or remaining_components.get("source_files") != "verified"
                        ):
                            return {
                                **receipt,
                                "status": "partial",
                                "item_deletion_status": receipt.get("status"),
                                "recovered_rebuild": False,
                                "recovery": "remaining_sources_unavailable",
                                "message": (
                                    "No se reconstruyó el índice porque no todos los "
                                    "archivos originales restantes están disponibles. "
                                    "Consulta item_deletion_status para conocer el resultado "
                                    "de la eliminación del elemento; los demás registros "
                                    "y archivos fuente no se eliminaron."
                                ),
                            }

                        await rebuild_dataset_from_sources(dataset_id, user)
                    return {**receipt, "recovered_rebuild": True}
                except Exception:
                    raise MemoryGatewayError(
                        "Alice could not confirm completion of the selected memory deletion. "
                        "The original source records were preserved where they had not "
                        "already been deleted; derived memory may require another rebuild."
                    ) from None

    async def recover_pending_cleanup_intents(
        self, dataset_ref: str | UUID | None = None
    ) -> dict[str, Any]:
        """Resume exact pending item, replacement/merge and dataset deletion intents.

        Every handler revalidates owner, tenant, dataset, source snapshots and
        storage scope. Ambiguous or unsupported work remains pending.
        """
        from .memory_journal import (
            CleanupIntent,
            advance_cleanup_intent,
            list_pending_cleanup_intents,
        )

        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            selected_dataset_id = None
            selected_dataset_name = None
            if isinstance(dataset_ref, UUID):
                selected_dataset_id = dataset_ref
            elif isinstance(dataset_ref, str):
                try:
                    selected_dataset_id, _ = await _resolve_owned_dataset(
                        user, owner_authorized.context.tenant_id, dataset_ref
                    )
                except MemoryDatasetNotFoundError:
                    try:
                        # A deleted dataset can be selected by its durable UUID
                        # after its Cognee Dataset row no longer exists.
                        selected_dataset_id = UUID(dataset_ref)
                    except ValueError:
                        selected_dataset_name = dataset_ref
            pending = await list_pending_cleanup_intents(
                owner_id=user.id,
                tenant_id=owner_authorized.context.tenant_id,
                dataset_id=selected_dataset_id,
            )
            if selected_dataset_name is not None:
                pending = [
                    record for record in pending
                    if (
                        isinstance(record.get("source_snapshot"), dict)
                        and record["source_snapshot"].get("dataset_name") == selected_dataset_name
                    ) or (
                        isinstance(record.get("storage_snapshot"), dict)
                        and record["storage_snapshot"].get("dataset_name") == selected_dataset_name
                    )
                ]
            results: list[dict[str, Any]] = []

            for record in pending:
                operation_id = record.get("operation_id")
                if record.get("status") == "blocked":
                    results.append({
                        "operation_id": str(operation_id),
                        "status": "partial",
                        "reason": "cleanup_intent_blocked",
                    })
                    continue
                if record.get("operation_kind") == "delete_dataset":
                    try:
                        results.append(await _recover_deleted_dataset_cleanup_intent(
                            record, user, owner_authorized
                        ))
                    except Exception:
                        results.append({
                            "operation_id": str(operation_id),
                            "status": "partial",
                            "reason": "dataset_delete_recovery_failed_or_scope_unverified",
                        })
                    continue
                if record.get("operation_kind") == "replace_merge":
                    try:
                        results.append(await _recover_replace_merge_cleanup_intent(
                            record,
                            user,
                            owner_authorized.context.tenant_id,
                            owner_authorized.storage.data_root_directory,
                        ))
                    except Exception:
                        results.append({
                            "operation_id": str(operation_id),
                            "status": "partial",
                            "reason": "replacement_recovery_failed_or_scope_unverified",
                        })
                    continue
                if record.get("operation_kind") != "forget_item":
                    results.append({
                        "operation_id": str(operation_id),
                        "status": "pending",
                        "operation_kind": record.get("operation_kind"),
                        "reason": "recovery_handler_not_available",
                    })
                    continue

                try:
                    dataset_id = record["dataset_id"]
                    if (
                        record["owner_id"] != user.id
                        or record["tenant_id"] != owner_authorized.context.tenant_id
                        or (selected_dataset_id is not None and dataset_id != selected_dataset_id)
                    ):
                        raise MemoryGatewayError(
                            "The pending cleanup intent is outside the authorized scope."
                        )

                    snapshot = record.get("source_snapshot")
                    items = snapshot.get("items") if isinstance(snapshot, dict) else None
                    if not isinstance(items, list) or len(items) != 1:
                        raise MemoryGatewayError(
                            "The pending item-forget snapshot is malformed or ambiguous."
                        )
                    item = items[0]
                    if not isinstance(item, dict):
                        raise MemoryGatewayError("The pending source snapshot is invalid.")
                    data_id = UUID(str(item.get("data_id")))
                    locations = item.get("locations")
                    if (
                        not isinstance(locations, list)
                        or any(not isinstance(location, str) or not location for location in locations)
                        or len(set(locations)) != len(locations)
                    ):
                        raise MemoryGatewayError("The pending source locations are invalid.")
                    source_snapshot = {data_id: tuple(locations)}

                    dataset_authorized = await _authorize_dataset(dataset_id)
                    if (
                        dataset_authorized.context.service_user_id != user.id
                        or dataset_authorized.context.tenant_id != owner_authorized.context.tenant_id
                    ):
                        raise MemoryGatewayError(
                            "The pending cleanup dataset authorization changed."
                        )

                    from cognee.infrastructure.locks import dataset_lock
                    from sqlalchemy import select
                    from cognee.infrastructure.databases.relational import get_relational_engine
                    from cognee.modules.data.models import Data
                    from cognee.api.v1.datasets.datasets import datasets as cognee_datasets

                    db_engine = get_relational_engine()
                    async with dataset_lock(dataset_id):
                        dataset_authorized = await _authorize_dataset(dataset_id)
                        if (
                            dataset_authorized.context.service_user_id != user.id
                            or dataset_authorized.context.tenant_id != owner_authorized.context.tenant_id
                        ):
                            raise MemoryGatewayError(
                                "The pending cleanup authorization changed while waiting for its lock."
                            )
                        from .memory_recovery import _inspect_dataset_recovery_sync
                        report = await asyncio.to_thread(
                            _inspect_dataset_recovery_sync, dataset_id
                        )
                        components = report.get("components", {})
                        if (
                            components.get("source_scope_consistent") is not True
                            or components.get("source_inventory_consistent") is not True
                            or components.get("access_control") != "valid"
                            or components.get("storage_metadata") != "valid"
                            or components.get("source_paths") != "safe"
                        ):
                            raise MemoryGatewayError(
                                "The pending dataset no longer passes its ownership and path checks."
                            )

                        async with db_engine.get_async_session() as session:
                            data_row = await session.scalar(
                                select(Data).where(Data.id == data_id)
                            )
                        if data_row is not None:
                            if (
                                data_row.dataset_id != dataset_id
                                or data_row.owner_id != user.id
                                or data_row.tenant_id != owner_authorized.context.tenant_id
                            ):
                                raise MemoryGatewayError(
                                    "The pending source ID now resolves outside its recorded owner scope."
                                )
                            current_snapshot = await _snapshot_source_files(
                                dataset_id,
                                user,
                                owner_authorized.context.tenant_id,
                                owner_authorized.storage.data_root_directory,
                                {data_id},
                            )
                            if current_snapshot.get(data_id) != source_snapshot[data_id]:
                                raise MemoryGatewayError(
                                    "The pending source locations changed after the cleanup intent was recorded."
                                )
                            receipt = await cognee_datasets.delete_data(
                                dataset_id=dataset_id,
                                data_id=data_id,
                                user=user,
                                delete_dataset_if_empty=False,
                            )
                            if (
                                not isinstance(receipt, dict)
                                or receipt.get("status") != "success"
                                or receipt.get("data_record_found") is not True
                                or receipt.get("data_remaining") is not False
                            ):
                                async with db_engine.get_async_session() as session:
                                    still_present = await session.scalar(
                                        select(Data.id).where(
                                            Data.id == data_id,
                                            Data.dataset_id == dataset_id,
                                            Data.owner_id == user.id,
                                            Data.tenant_id == owner_authorized.context.tenant_id,
                                        )
                                    )
                                if still_present is not None:
                                    results.append({
                                        "operation_id": str(operation_id),
                                        "status": "partial",
                                        "reason": "source_deletion_not_confirmed",
                                    })
                                    continue

                        async with db_engine.get_async_session() as session:
                            still_present = await session.scalar(
                                select(Data.id).where(
                                    Data.id == data_id,
                                    Data.dataset_id == dataset_id,
                                    Data.owner_id == user.id,
                                    Data.tenant_id == owner_authorized.context.tenant_id,
                                )
                            )
                        if still_present is not None:
                            raise MemoryGatewayError(
                                "The exact source record remains after recovery deletion."
                            )

                        intent = CleanupIntent(
                            operation_id=record["operation_id"],
                            owner_id=record["owner_id"],
                            tenant_id=record["tenant_id"],
                            dataset_id=record["dataset_id"],
                            operation_kind=record["operation_kind"],
                            phase=record["phase"],
                            status=record["status"],
                            revision=int(record["revision"]),
                        )
                        phases = (
                            "prepared",
                            "source_deleted",
                            "evidence_reconciled",
                            "files_verified",
                            "completed",
                        )
                        if phases.index(intent.phase) < phases.index("source_deleted"):
                            intent = await advance_cleanup_intent(
                                intent, phase="source_deleted"
                            )
                        await _reconcile_deleted_item_evidence(
                            dataset_id, data_id, user, owner_authorized.context.tenant_id
                        )
                        if phases.index(intent.phase) < phases.index("evidence_reconciled"):
                            intent = await advance_cleanup_intent(
                                intent, phase="evidence_reconciled"
                            )
                        file_cleanup = await _verify_source_file_cleanup(
                            source_snapshot, owner_authorized.storage.data_root_directory
                        )
                        if file_cleanup["status"] == "pending":
                            results.append({
                                "operation_id": str(operation_id),
                                "status": "partial",
                                "reason": "unreferenced_source_file_preserved",
                                "source_file_cleanup": file_cleanup,
                            })
                            continue
                        if phases.index(intent.phase) < phases.index("files_verified"):
                            intent = await advance_cleanup_intent(
                                intent, phase="files_verified"
                            )
                        await advance_cleanup_intent(
                            intent, phase="completed", status="completed"
                        )
                        results.append({
                            "operation_id": str(operation_id),
                            "status": "recovered",
                            "data_id": str(data_id),
                            "source_file_cleanup": file_cleanup,
                        })
                except Exception:
                    results.append({
                        "operation_id": str(operation_id),
                        "status": "partial",
                        "reason": "recovery_failed_or_scope_unverified",
                    })

            return {
                "status": (
                    "recovered" if results and all(item["status"] == "recovered" for item in results)
                    else "partial" if results else "clean"
                ),
                "pending_intents_inspected": len(pending),
                "results": results,
            }

    async def clear_dataset_memory(self, dataset_ref: str | UUID) -> dict[str, Any]:
        """Clear derived memory while preserving every original data record and file."""
        recovery = await self.recover_pending_cleanup_intents(dataset_ref)
        if (
            recovery.get("status") == "partial"
            and recovery.get("pending_intents_inspected", 0)
            and not _pending_cleanup_only_preserves_unreferenced_files(recovery)
        ):
            raise MemoryGatewayError("A previous cleanup intent remains pending; Alice cannot clear derived memory yet.")
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            dataset_id, _ = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_ref
            )
            await _assert_no_pending_cleanup_intents(
                user.id,
                owner_authorized.context.tenant_id,
                dataset_id,
                allow_preserved_unreferenced_files=True,
                data_root=owner_authorized.storage.data_root_directory,
            )
            dataset_authorized = await _authorize_dataset(dataset_id)

            from .memory_recovery import _drop_dataset_derived_stores
            from cognee.infrastructure.locks import dataset_lock

            async with dataset_lock(dataset_id):
                for attempt in range(2):
                    try:
                        dataset_authorized = await _authorize_dataset(dataset_id)
                        if (
                            dataset_authorized.context.service_user_id != user.id
                            or dataset_authorized.context.tenant_id != owner_authorized.context.tenant_id
                        ):
                            raise MemoryGatewayError(
                                "The selected dataset authorization changed before clearing."
                            )
                        from .memory_recovery import _inspect_dataset_recovery_sync

                        clear_report = await asyncio.to_thread(
                            _inspect_dataset_recovery_sync, dataset_id
                        )
                        clear_components = clear_report.get("components", {})
                        if (
                            clear_components.get("source_scope_consistent") is not True
                            or clear_components.get("source_inventory_consistent") is not True
                            or clear_components.get("access_control") != "valid"
                            or clear_components.get("storage_metadata") != "valid"
                            or clear_components.get("source_paths") != "safe"
                        ):
                            raise MemoryGatewayError(
                                "The dataset's source ownership, ACL, metadata or paths "
                                "could not be verified before clearing derived memory."
                            )
                        await _verify_active_memory_store(dataset_id, user)
                        from cognee.api.v1.forget.forget import _forget_dataset_memory
                        from cognee.modules.operations import record_operation

                        async with record_operation("forget", user=user) as operation:
                            operation.set_dataset(dataset_id)
                            return await _forget_dataset_memory(dataset_id, user)
                    except Exception:
                        if attempt == 1:
                            raise MemoryGatewayError(
                                "Alice could not completely clear the selected dataset's derived memory. "
                                "Original data records and source files were preserved."
                            ) from None
                        # A failed adapter operation may have left one derived store
                        # partially changed. Drop only this dataset's exact verified
                        # stores, then retry the scoped clear against fresh stores.
                        try:
                            dataset_authorized = await _authorize_dataset(dataset_id)
                            if (
                                dataset_authorized.context.service_user_id != user.id
                                or dataset_authorized.context.tenant_id != owner_authorized.context.tenant_id
                            ):
                                raise MemoryGatewayError(
                                    "The selected dataset authorization changed before reset."
                                )
                            reset_report = await asyncio.to_thread(
                                _inspect_dataset_recovery_sync, dataset_id
                            )
                            reset_components = reset_report.get("components", {})
                            if (
                                reset_components.get("source_scope_consistent") is not True
                                or reset_components.get("source_inventory_consistent") is not True
                                or reset_components.get("access_control") != "valid"
                                or reset_components.get("storage_metadata") != "valid"
                                or reset_components.get("source_paths") != "safe"
                            ):
                                raise MemoryGatewayError(
                                    "The dataset no longer meets the scoped reset preflight."
                                )
                            await _drop_dataset_derived_stores(
                                dataset_authorized, dataset_id
                            )
                        except Exception:
                            raise MemoryGatewayError(
                                "Alice could not safely reset the selected dataset's derived stores. "
                                "Original data records and source files were preserved."
                            ) from None
            raise MemoryGatewayError("Alice could not clear the selected dataset's memory.")

    async def delete_dataset(self, dataset_ref: str | UUID) -> dict[str, str]:
        """Delete one owned dataset without opening its potentially damaged stores."""
        recovery = await self.recover_pending_cleanup_intents(dataset_ref)
        if recovery.get("status") == "partial" and recovery.get("pending_intents_inspected", 0):
            raise MemoryGatewayError(
                "A previous cleanup intent remains pending; Alice could not safely start dataset deletion."
            )
        for recovered in recovery.get("results", []):
            if recovered.get("status") != "recovered" or not recovered.get("dataset_id"):
                continue
            if (
                str(dataset_ref) == recovered.get("dataset_name")
                or str(dataset_ref) == recovered.get("dataset_id")
            ):
                return {
                    "id": recovered["dataset_id"],
                    "name": recovered.get("dataset_name", str(dataset_ref)),
                    "status": "deleted",
                    "recovered": "true",
                }
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            dataset_id, dataset_name = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_ref
            )
            await _assert_no_pending_cleanup_intents(
                user.id, owner_authorized.context.tenant_id, dataset_id
            )
            await _authorize_dataset(dataset_id)

            try:
                from .memory_recovery import _inspect_dataset_recovery_sync

                report = await asyncio.to_thread(
                    _inspect_dataset_recovery_sync, dataset_id
                )
                components = report["components"]
                safe_path_fields = (
                    "memory_databases_root",
                    "memory_owner_root",
                    "ladybug_store",
                    "ladybug_wal",
                    "ladybug_checkpoint_wal",
                    "ladybug_shadow",
                    "ladybug_pinned_checkpoint_marker",
                    "ladybug_lock",
                    "ladybug_checkpoint_intent_lock",
                    "ladybug_checkpoint_apply_lock",
                    "lancedb_store",
                )
                if (
                    components.get("storage_metadata") != "valid"
                    or components.get("access_control") != "valid"
                    or components.get("source_paths") != "safe"
                    or report.get("recovery") == "native_checkpoint_pending"
                    or any(
                        components.get(field) not in ("present", "missing")
                        for field in safe_path_fields
                    )
                ):
                    raise MemoryGatewayError(
                        "The dataset's storage paths or source-file ownership could not be verified."
                    )

                from sqlalchemy import select
                from cognee.infrastructure.databases.relational import get_relational_engine
                from cognee.modules.data.models import Dataset

                db_engine = get_relational_engine()
                async with db_engine.get_async_session() as session:
                    dataset = await session.scalar(
                        select(Dataset).where(
                            Dataset.id == dataset_id,
                            Dataset.owner_id == user.id,
                            Dataset.tenant_id == owner_authorized.context.tenant_id,
                        )
                    )
                if dataset is None:
                    raise MemoryDatasetNotFoundError(
                        "The requested Alice-owned dataset does not exist."
                    )

                # This pinned low-level Cognee lifecycle path removes routing
                # entries, evicts cached engines and drops the exact per-dataset
                # graph/vector stores before deleting source records and files.
                # Unlike empty_dataset(), it does not open a damaged graph/vector
                # store merely to delete it.
                from cognee.modules.data.methods.delete_dataset import (
                    delete_dataset as cognee_delete_dataset,
                )
                from cognee.modules.search.operations import delete_dataset_search_history
                from cognee.modules.operations import record_operation
                from cognee.modules.session_lifecycle.invalidate_sessions import (
                    invalidate_sessions_for_dataset,
                )

                from cognee.infrastructure.locks import dataset_lock

                async with dataset_lock(dataset_id):
                    locked_authorized = await _authorize_dataset(dataset_id)
                    if (
                        locked_authorized.context.service_user_id != user.id
                        or locked_authorized.context.tenant_id != owner_authorized.context.tenant_id
                    ):
                        raise MemoryGatewayError(
                            "The selected dataset authorization changed before deletion."
                        )
                    locked_report = await asyncio.to_thread(
                        _inspect_dataset_recovery_sync, dataset_id
                    )
                    locked_components = locked_report.get("components", {})
                    if (
                        locked_components.get("storage_metadata") != "valid"
                        or locked_components.get("access_control") != "valid"
                        or locked_components.get("source_paths") != "safe"
                        or locked_components.get("source_scope_consistent") is not True
                        or locked_components.get("source_inventory_consistent") is not True
                        or locked_report.get("recovery") == "native_checkpoint_pending"
                        or any(
                            locked_components.get(field) not in ("present", "missing")
                            for field in safe_path_fields
                        )
                    ):
                        raise MemoryGatewayError(
                            "The dataset's deletion preflight changed while waiting for its lock."
                        )
                    async with db_engine.get_async_session() as session:
                        dataset = await session.scalar(
                            select(Dataset).where(
                                Dataset.id == dataset_id,
                                Dataset.owner_id == user.id,
                                Dataset.tenant_id == owner_authorized.context.tenant_id,
                            )
                        )
                    if dataset is None:
                        raise MemoryDatasetNotFoundError(
                            "The requested Alice-owned dataset does not exist."
                        )
                    source_file_snapshot = await _snapshot_source_files(
                        dataset_id,
                        user,
                        owner_authorized.context.tenant_id,
                        locked_authorized.storage.data_root_directory,
                    )
                    await _verify_dataset_auxiliary_attribution(
                        dataset_id, user, owner_authorized.context.tenant_id
                    )
                    from .memory_journal import create_cleanup_intent, advance_cleanup_intent
                    cleanup_intent = await create_cleanup_intent(
                        owner_id=user.id,
                        tenant_id=owner_authorized.context.tenant_id,
                        dataset_id=dataset_id,
                        operation_kind="delete_dataset",
                        source_snapshot={
                            "items": [
                                {
                                    "data_id": str(item_id),
                                    "locations": list(locations),
                                }
                                for item_id, locations in source_file_snapshot.items()
                            ]
                        },
                        storage_snapshot={
                            "graph_provider": locked_authorized.storage.graph_provider,
                            "graph_handler": locked_authorized.storage.graph_handler,
                            "vector_provider": locked_authorized.storage.vector_provider,
                            "vector_handler": locked_authorized.storage.vector_handler,
                            "dataset_name": dataset_name,
                            "system_root_directory": locked_authorized.storage.system_root_directory,
                            "data_root_directory": locked_authorized.storage.data_root_directory,
                            "dataset_store_paths": {
                                "ladybug": str(
                                    Path(locked_authorized.storage.system_root_directory)
                                    / "databases" / str(user.id) / f"{dataset_id}.lbug"
                                ),
                                "lancedb": str(
                                    Path(locked_authorized.storage.system_root_directory)
                                    / "databases" / str(user.id) / f"{dataset_id}.lance.db"
                                ),
                            },
                            "dataset_store_state": {
                                field: locked_components.get(field)
                                for field in safe_path_fields
                            },
                        },
                    )
                    # Remove only the dataset-derived routing IDs first. Cognee's
                    # delete_dataset() repeats this idempotent scoped removal before
                    # dropping physical stores; doing it here ensures a routing-store
                    # failure does not erase history/evidence while the dataset remains.
                    from cognee.modules.search.dataset_routing import remove_dataset_routes

                    route_data_ids = list(source_file_snapshot)
                    await remove_dataset_routes(dataset_id, route_data_ids)
                    cleanup_intent = await advance_cleanup_intent(
                        cleanup_intent, phase="routing_removed"
                    )
                    await delete_dataset_search_history(dataset_id)
                    await _delete_dataset_edge_evidence(
                        dataset_id, user, owner_authorized.context.tenant_id
                    )
                    cleanup_intent = await advance_cleanup_intent(
                        cleanup_intent, phase="auxiliary_removed"
                    )
                    try:
                        await invalidate_sessions_for_dataset(dataset_id)
                    except Exception:
                        # Session caching is disabled in Alice's reviewed runtime;
                        # this best-effort cleanup must not block memory deletion.
                        pass
                    async with record_operation("forget", user=user) as operation:
                        operation.set_dataset(dataset_id)
                        await cognee_delete_dataset(dataset)
                    from cognee.modules.provenance.tombstones import tombstone_dataset
                    await tombstone_dataset(dataset_id, user=user)

                    from .memory_recovery import _remove_dropped_graph_files
                    _remove_dropped_graph_files(locked_authorized, dataset_id)
                    await _verify_dataset_relational_cleanup(dataset_id)
                    cleanup_intent = await advance_cleanup_intent(
                        cleanup_intent, phase="cognee_delete_reconciled"
                    )
                    file_cleanup = await _verify_source_file_cleanup(source_file_snapshot, locked_authorized.storage.data_root_directory)
                    if file_cleanup["status"] == "verified":
                        cleanup_intent = await advance_cleanup_intent(
                            cleanup_intent, phase="files_verified"
                        )
                        cleanup_intent = await advance_cleanup_intent(
                            cleanup_intent, phase="completed", status="completed"
                        )

                if file_cleanup["status"] == "pending":
                    return {
                        "id": str(dataset_id),
                        "name": dataset_name,
                        "status": "partial",
                        "source_file_cleanup": "pending",
                    }
                return {"id": str(dataset_id), "name": dataset_name, "status": "deleted"}
            except MemoryGatewayError:
                raise
            except Exception:
                raise MemoryGatewayError(
                    "Alice could not completely delete the selected memory dataset. "
                    "No success was reported; the operation can be retried."
                ) from None

    async def _replace_or_merge_items(
        self,
        dataset_ref: str | UUID,
        source_ids: list[UUID],
        replacement_text: str,
    ) -> dict[str, Any]:
        """Replace/merge source memories without losing recoverable source data.

        The replacement is ingested first. Source deletion is then serialized
        under Cognee's dataset lock and verified against relational ownership.
        If a delete fails or its receipt is ambiguous, only this dataset's
        derived stores may be reset and rebuilt from verified remaining sources.
        """
        if (
            not isinstance(replacement_text, str)
            or not replacement_text.strip()
            or len(replacement_text) > 8000
        ):
            raise MemoryGatewayError("Replacement text must contain 1–8000 characters.")
        if (
            not isinstance(source_ids, list)
            or not source_ids
            or len(source_ids) > 50
            or any(not isinstance(item_id, UUID) for item_id in source_ids)
            or len(set(source_ids)) != len(source_ids)
        ):
            raise MemoryGatewayError(
                "Source memory item IDs must be 1–50 unique UUIDs."
            )

        recovery = await self.recover_pending_cleanup_intents(dataset_ref)
        if recovery.get("status") == "partial" and recovery.get("pending_intents_inspected", 0):
            raise MemoryGatewayError(
                "A previous cleanup intent remains pending; Alice could not safely start replacement or merge."
            )
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            dataset_id, dataset_name = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_ref
            )
            await _assert_no_pending_cleanup_intents(
                user.id, owner_authorized.context.tenant_id, dataset_id
            )
            dataset_authorized = await _authorize_dataset(dataset_id)

            from sqlalchemy import select
            from cognee.infrastructure.databases.relational import get_relational_engine
            from cognee.modules.data.models import Data
            from cognee.infrastructure.locks import dataset_lock

            db_engine = get_relational_engine()

            async def existing_source_ids() -> set[UUID]:
                async with db_engine.get_async_session() as session:
                    rows = (
                        await session.execute(
                            select(Data.id).where(
                                Data.id.in_(source_ids),
                                Data.dataset_id == dataset_id,
                                Data.owner_id == user.id,
                                Data.tenant_id == owner_authorized.context.tenant_id,
                            )
                        )
                    ).scalars().all()
                return set(rows)

            async with dataset_lock(dataset_id):
                dataset_authorized = await _authorize_dataset(dataset_id)
                if (
                    dataset_authorized.context.service_user_id != user.id
                    or dataset_authorized.context.tenant_id != owner_authorized.context.tenant_id
                ):
                    raise MemoryGatewayError(
                        "The selected dataset authorization changed before replacement."
                    )
                # Do not start a destructive replacement unless every current
                # source file is recoverable and all storage/ACL boundaries pass.
                from .memory_recovery import _inspect_dataset_recovery_sync

                initial_report = await asyncio.to_thread(
                    _inspect_dataset_recovery_sync, dataset_id
                )
                initial_components = initial_report.get("components", {})
                if (
                    initial_report.get("recovery") != "rebuild_available"
                    or initial_components.get("source_paths") != "safe"
                    or initial_components.get("source_files") != "verified"
                    or initial_components.get("source_scope_consistent") is not True
                    or initial_components.get("storage_metadata") != "valid"
                    or initial_components.get("access_control") != "valid"
                ):
                    raise MemoryGatewayError(
                        "Replacement/merge was not started because the dataset's "
                        "source files, storage metadata, or access boundary could not "
                        "be verified. Existing memories were left untouched."
                    )

                if await existing_source_ids() != set(source_ids):
                    raise MemoryGatewayError(
                        "Every source memory item must exist in the selected Alice-owned dataset."
                    )
                source_file_snapshot = await _snapshot_source_files(
                    dataset_id,
                    user,
                    owner_authorized.context.tenant_id,
                    owner_authorized.storage.data_root_directory,
                    set(source_ids),
                )

                await _verify_active_memory_store(dataset_id, user)
                from cognee.api.v1.remember.remember import remember as cognee_remember
                from cognee.tasks.ingestion.data_item import DataItem

                try:
                    result = await cognee_remember(
                        DataItem(data=replacement_text, literal_text=True),
                        dataset_name=dataset_name,
                        dataset_id=dataset_id,
                        session_id=None,
                        run_in_background=False,
                        self_improvement=False,
                        data_cache=False,
                        user=user,
                    )
                except Exception:
                    raise MemoryGatewayError(
                        "Replacement ingestion did not complete. The selected source "
                        "memories were not deleted; Cognee may require inspection for "
                        "an incomplete additional ingestion."
                    ) from None

                if (
                    getattr(result, "status", None) != "completed"
                    or getattr(result, "error", None) is not None
                ):
                    raise MemoryGatewayError(
                        "Cognee did not complete replacement ingestion. The selected "
                        "source memories were not deleted."
                    )
                result_items = getattr(result, "items", []) or []
                new_ids = list(dict.fromkeys(
                    UUID(str(item["id"]))
                    for item in result_items
                    if isinstance(item, dict) and item.get("id")
                ))
                if len(new_ids) != 1:
                    raise MemoryGatewayError(
                        "Replacement ingestion completed without identifying exactly "
                        "one item. The selected source memories were left untouched."
                    )

                replacement_id = new_ids[0]
                async with db_engine.get_async_session() as session:
                    replacement_owned = await session.scalar(
                        select(Data.id).where(
                            Data.id == replacement_id,
                            Data.dataset_id == dataset_id,
                            Data.owner_id == user.id,
                            Data.tenant_id == owner_authorized.context.tenant_id,
                        )
                    )
                if replacement_owned is None:
                    raise MemoryGatewayError(
                        "Cognee did not confirm that the replacement belongs to the "
                        "selected Alice-owned dataset. Source memories were left untouched."
                    )

                retained_ids = [
                    str(item_id) for item_id in source_ids
                    if item_id == replacement_id
                ]
                target_ids = [
                    item_id for item_id in source_ids if item_id != replacement_id
                ]
                if not target_ids:
                    return {
                        "status": "unchanged",
                        "dataset_id": str(dataset_id),
                        "dataset_name": dataset_name,
                        "replacement_item_id": str(replacement_id),
                        "removed_item_ids": [],
                        "retained_existing_item_ids": retained_ids,
                    }

                from .memory_journal import create_cleanup_intent, advance_cleanup_intent
                cleanup_intent = await create_cleanup_intent(
                    owner_id=user.id,
                    tenant_id=owner_authorized.context.tenant_id,
                    dataset_id=dataset_id,
                    operation_kind="replace_merge",
                    source_snapshot={
                        "dataset_name": dataset_name,
                        "replacement_data_id": str(replacement_id),
                        "items": [
                            {
                                "data_id": str(item_id),
                                "locations": list(source_file_snapshot[item_id]),
                            }
                            for item_id in target_ids
                        ]
                    },
                )
                cleanup_intent = await advance_cleanup_intent(
                    cleanup_intent, phase="source_deletion_started"
                )

                from cognee.api.v1.datasets.datasets import datasets as cognee_datasets

                deletion_problem = False
                for source_id in target_ids:
                    try:
                        receipt = await cognee_datasets.delete_data(
                            dataset_id=dataset_id,
                            data_id=source_id,
                            user=user,
                            delete_dataset_if_empty=False,
                        )
                        await _reconcile_deleted_item_evidence(
                            dataset_id, source_id, user, owner_authorized.context.tenant_id
                        )
                    except Exception:
                        deletion_problem = True
                        break
                    if (
                        not isinstance(receipt, dict)
                        or receipt.get("status") != "success"
                        or receipt.get("data_record_found") is not True
                        or receipt.get("data_remaining") is not False
                    ):
                        deletion_problem = True
                        break

                remaining_ids = await existing_source_ids()
                for removed_id in set(target_ids) - remaining_ids:
                    await _reconcile_deleted_item_evidence(
                        dataset_id, removed_id, user, owner_authorized.context.tenant_id
                    )
                if not deletion_problem and not (remaining_ids & set(target_ids)):
                    cleanup_intent = await advance_cleanup_intent(
                        cleanup_intent, phase="source_deleted"
                    )
                    cleanup_intent = await advance_cleanup_intent(
                        cleanup_intent, phase="evidence_reconciled"
                    )
                    removed_snapshot = {
                        item_id: source_file_snapshot[item_id]
                        for item_id in set(target_ids)
                    }
                    file_cleanup = await _verify_source_file_cleanup(removed_snapshot, owner_authorized.storage.data_root_directory)
                    if file_cleanup["status"] == "verified":
                        cleanup_intent = await advance_cleanup_intent(
                            cleanup_intent, phase="files_verified"
                        )
                        cleanup_intent = await advance_cleanup_intent(
                            cleanup_intent, phase="completed", status="completed"
                        )
                    if file_cleanup["status"] == "pending":
                        return {
                            "status": "partial",
                            "dataset_id": str(dataset_id),
                            "dataset_name": dataset_name,
                            "replacement_item_id": str(replacement_id),
                            "removed_item_ids": [str(item_id) for item_id in target_ids],
                            "retained_existing_item_ids": retained_ids,
                            "source_file_cleanup": file_cleanup,
                            "recovery": "unreferenced_source_file_preserved",
                            "recovered_rebuild": False,
                        }
                    return {
                        "status": "replaced" if len(source_ids) == 1 else "merged",
                        "dataset_id": str(dataset_id),
                        "dataset_name": dataset_name,
                        "replacement_item_id": str(replacement_id),
                        "removed_item_ids": [str(item_id) for item_id in target_ids],
                        "retained_existing_item_ids": retained_ids,
                        "source_file_cleanup": file_cleanup,
                    }

                # A Cognee delete can fail after changing one backend, or its
                # receipt can be ambiguous. Reconcile against authoritative
                # source rows, reset only this dataset's derived stores, retry
                # remaining source deletions, then rebuild from what remains.
                def partial_result(
                    remaining: set[UUID],
                    *,
                    recovery_status: str,
                    recovered_rebuild: bool,
                    source_file_cleanup: dict[str, Any] | None = None,
                ) -> dict[str, Any]:
                    removed = [
                        str(item_id) for item_id in target_ids
                        if item_id not in remaining
                    ]
                    return {
                        "status": "partial",
                        "dataset_id": str(dataset_id),
                        "dataset_name": dataset_name,
                        "replacement_item_id": str(replacement_id),
                        "removed_item_ids": removed,
                        "remaining_source_item_ids": [
                            str(item_id) for item_id in target_ids
                            if item_id in remaining
                        ],
                        "retained_existing_item_ids": retained_ids,
                        "recovery": recovery_status,
                        "recovered_rebuild": recovered_rebuild,
                        "source_file_cleanup": source_file_cleanup,
                        "message": (
                            "The replacement is retained. The listed source IDs "
                            "remain in the dataset; derived memory was rebuilt only "
                            "when every remaining original source file was verified."
                        ),
                    }

                try:
                    recovery_report = await asyncio.to_thread(
                        _inspect_dataset_recovery_sync, dataset_id
                    )
                    recovery_components = recovery_report.get("components", {})
                    if (
                        recovery_report.get("recovery") != "rebuild_available"
                        or recovery_components.get("source_paths") != "safe"
                        or recovery_components.get("source_files") != "verified"
                        or recovery_components.get("storage_metadata") != "valid"
                        or recovery_components.get("access_control") != "valid"
                    ):
                        return partial_result(
                            remaining_ids,
                            recovery_status="source_or_store_verification_blocked",
                            recovered_rebuild=False,
                        )

                    from .memory_recovery import (
                        _drop_dataset_derived_stores,
                        rebuild_dataset_from_sources,
                    )

                    await _drop_dataset_derived_stores(dataset_authorized, dataset_id)
                    await _verify_active_memory_store(dataset_id, user)

                    # Retry only IDs still present in the owner/dataset source
                    # table. An earlier call may have deleted a row before raising.
                    remaining_ids = await existing_source_ids()
                    for source_id in target_ids:
                        if source_id not in remaining_ids:
                            continue
                        try:
                            await cognee_datasets.delete_data(
                                dataset_id=dataset_id,
                                data_id=source_id,
                                user=user,
                                delete_dataset_if_empty=False,
                            )
                            await _reconcile_deleted_item_evidence(
                                dataset_id, source_id, user, owner_authorized.context.tenant_id
                            )
                        except Exception:
                            # The final inspection/rebuild below reconciles the
                            # actual surviving source rows rather than trusting
                            # this exception boundary.
                            break

                    remaining_ids = await existing_source_ids()
                    for removed_id in set(target_ids) - remaining_ids:
                        await _reconcile_deleted_item_evidence(
                            dataset_id, removed_id, user, owner_authorized.context.tenant_id
                        )

                    final_report = await asyncio.to_thread(
                        _inspect_dataset_recovery_sync, dataset_id
                    )
                    final_components = final_report.get("components", {})
                    if (
                        final_report.get("recovery") != "rebuild_available"
                        or final_components.get("source_paths") != "safe"
                        or final_components.get("source_files") != "verified"
                    ):
                        remaining_ids = await existing_source_ids()
                        return partial_result(
                            remaining_ids,
                            recovery_status="remaining_sources_unverified",
                            recovered_rebuild=False,
                        )

                    await rebuild_dataset_from_sources(dataset_id, user)
                    remaining_ids = await existing_source_ids()
                    removed_snapshot = {
                        item_id: source_file_snapshot[item_id]
                        for item_id in set(target_ids) - remaining_ids
                    }
                    file_cleanup = await _verify_source_file_cleanup(removed_snapshot, owner_authorized.storage.data_root_directory)
                    if not (remaining_ids & set(target_ids)) and file_cleanup["status"] == "verified":
                        cleanup_intent = await advance_cleanup_intent(
                            cleanup_intent, phase="source_deleted"
                        )
                        cleanup_intent = await advance_cleanup_intent(
                            cleanup_intent, phase="evidence_reconciled"
                        )
                        cleanup_intent = await advance_cleanup_intent(
                            cleanup_intent, phase="files_verified"
                        )
                        cleanup_intent = await advance_cleanup_intent(
                            cleanup_intent, phase="completed", status="completed"
                        )
                    if remaining_ids & set(target_ids):
                        return partial_result(
                            remaining_ids,
                            recovery_status="rebuilt_with_sources_retained",
                            recovered_rebuild=True,
                            source_file_cleanup=file_cleanup,
                        )
                    if file_cleanup["status"] == "pending":
                        return partial_result(
                            remaining_ids,
                            recovery_status="unreferenced_source_file_preserved",
                            recovered_rebuild=True,
                            source_file_cleanup=file_cleanup,
                        )

                    return {
                        "status": "replaced" if len(source_ids) == 1 else "merged",
                        "dataset_id": str(dataset_id),
                        "dataset_name": dataset_name,
                        "replacement_item_id": str(replacement_id),
                        "removed_item_ids": [str(item_id) for item_id in target_ids],
                        "retained_existing_item_ids": retained_ids,
                        "recovered_rebuild": True,
                        "source_file_cleanup": file_cleanup,
                    }
                except Exception:
                    remaining_ids = await existing_source_ids()
                    return partial_result(
                        remaining_ids,
                        recovery_status="recovery_failed_or_incomplete",
                        recovered_rebuild=False,
                    )

    async def replace_memory_item(
        self,
        dataset_ref: str | UUID,
        data_id: UUID,
        replacement_text: str,
    ) -> dict[str, Any]:
        """Correct one memory item by storing its replacement before deleting it."""
        if not isinstance(data_id, UUID):
            raise MemoryGatewayError("Memory item selector must be a UUID.")
        return await self._replace_or_merge_items(
            dataset_ref, [data_id], replacement_text
        )

    async def merge_memory_items(
        self,
        dataset_ref: str | UUID,
        data_ids: list[UUID],
        merged_text: str,
    ) -> dict[str, Any]:
        """Merge multiple memory items into one, preserving sources until ingestion succeeds."""
        if (
            not isinstance(data_ids, list)
            or len(data_ids) < 2
            or len(data_ids) > 20
        ):
            raise MemoryGatewayError("A memory merge requires 2–20 source item IDs.")
        return await self._replace_or_merge_items(
            dataset_ref, data_ids, merged_text
        )


memory_gateway = MemoryGateway()
