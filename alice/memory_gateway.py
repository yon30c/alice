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


async def _authorize_owner() -> tuple[AuthorizedMemoryContext, Any]:
    try:
        authorized = await asyncio.to_thread(authorize_memory_scope)
        user = await load_cognee_service_user(authorized)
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
        return dataset_id, name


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
                await _authorize_dataset(dataset_id)
                await _verify_dataset_source_attribution(
                    dataset_id, user, owner_authorized.context.tenant_id
                )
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

    async def forget_item(self, dataset_ref: str | UUID, data_id: UUID) -> dict[str, Any]:
        """Forget one exact source item through Cognee's native API."""
        if not isinstance(data_id, UUID):
            raise MemoryGatewayError("Memory item selector must be a UUID.")

        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            dataset_id, dataset_name = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_ref
            )
            await _authorize_dataset(dataset_id)

            try:
                import cognee

                result = await cognee.forget(
                    data_id=data_id,
                    dataset_id=dataset_id,
                    user=user,
                )
            except Exception:
                raise MemoryGatewayError(
                    "Cognee could not complete the requested memory deletion."
                ) from None

            if not isinstance(result, dict) or result.get("status") not in {
                "success",
                "not_found",
            }:
                raise MemoryGatewayError(
                    "Cognee did not return a confirmed result for the memory deletion."
                )

            return {
                **result,
                "dataset_name": dataset_name,
            }


    async def delete_dataset(self, dataset_ref: str | UUID) -> dict[str, Any]:
        """Delete one Alice-owned dataset through Cognee's native forget API."""
        async with _memory_operation_guard():
            owner_authorized, user = await _authorize_owner()
            dataset_id, dataset_name = await _resolve_owned_dataset(
                user, owner_authorized.context.tenant_id, dataset_ref
            )
            await _authorize_dataset(dataset_id)

            try:
                import cognee

                result = await cognee.forget(
                    dataset_id=dataset_id,
                    user=user,
                )
            except Exception:
                raise MemoryGatewayError(
                    "Cognee could not complete deletion of the selected memory dataset."
                ) from None

            if not isinstance(result, dict) or result.get("status") != "success":
                raise MemoryGatewayError(
                    "Cognee did not confirm deletion of the selected memory dataset."
                )

            return {
                "id": str(dataset_id),
                "name": dataset_name,
                "status": "deleted",
                "search_history_removed": result.get("search_history_removed", False),
            }


memory_gateway = MemoryGateway()
