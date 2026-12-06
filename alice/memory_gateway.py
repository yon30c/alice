"""Thin single-user gateway over Cognee's native personal-memory APIs."""

from __future__ import annotations

import logging
import traceback
from time import monotonic
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit
from uuid import UUID

from .cognee_native import bootstrap_cognee_environment
from .memory_paths import UnsafeMemoryPathError, validate_memory_path
from .memory_single_user import (
    AliceMemoryIdentity,
    AliceMemoryIdentityError,
    load_alice_cognee_user,
    resolve_alice_memory_identity,
)


logger = logging.getLogger(__name__)


class MemoryGatewayError(RuntimeError):
    """Sanitized failure from Alice's private memory gateway."""


class MemoryDatasetNotFoundError(MemoryGatewayError):
    """Raised when Cognee does not authorize the selected dataset."""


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


async def _authorize_owner() -> tuple[AliceMemoryIdentity, Any]:
    try:
        bootstrap_cognee_environment()
        identity = resolve_alice_memory_identity()
        user = await load_alice_cognee_user(identity)
        return identity, user
    except AliceMemoryIdentityError:
        raise MemoryGatewayError(
            "Alice's private memory identity or local storage configuration is unavailable."
        ) from None
    except Exception:
        raise MemoryGatewayError(
            "Alice's private memory identity could not be loaded."
        ) from None


async def _authorized_datasets(user: Any, permission: str) -> list[Any]:
    if permission not in {"read", "write", "delete"}:
        raise MemoryGatewayError("Unsupported memory dataset operation.")
    try:
        from cognee.modules.data.methods import get_authorized_existing_datasets

        datasets = await get_authorized_existing_datasets([], permission, user)
    except Exception:
        raise MemoryGatewayError(
            "Cognee could not authorize Alice's requested memory datasets."
        ) from None
    return [
        dataset for dataset in datasets
        if getattr(dataset, "owner_id", None) == user.id
    ]


async def _resolve_authorized_dataset(
    user: Any,
    dataset_ref: str | UUID,
    permission: str = "read",
) -> tuple[UUID, str]:
    datasets = await _authorized_datasets(user, permission)
    if isinstance(dataset_ref, UUID):
        matches = [dataset for dataset in datasets if dataset.id == dataset_ref]
    elif isinstance(dataset_ref, str):
        normalized_ref = _validate_dataset_name(dataset_ref)
        try:
            dataset_id = UUID(normalized_ref)
        except ValueError:
            matches = [dataset for dataset in datasets if dataset.name == normalized_ref]
        else:
            matches = [dataset for dataset in datasets if dataset.id == dataset_id]
    else:
        raise MemoryGatewayError("Dataset selector must be an owned name or UUID.")

    if not matches:
        raise MemoryDatasetNotFoundError(
            "Cognee did not find a dataset Alice is authorized to access."
        )
    if len(matches) != 1:
        raise MemoryGatewayError("The selected memory dataset name is ambiguous.")
    return matches[0].id, matches[0].name


class MemoryGateway:
    """Expose bounded personal-memory operations for Alice's one Cognee user."""

    async def list_datasets(self) -> list[dict[str, str]]:
        _, user = await _authorize_owner()
        datasets = await _authorized_datasets(user, "read")
        return [
            {"id": str(dataset.id), "name": dataset.name}
            for dataset in datasets
        ]

    async def remember(self, text: str, dataset_name: str = "personal") -> dict[str, Any]:
        """Store text using Cognee's native permanent-memory API."""
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise MemoryGatewayError("Memory text must contain 1–8000 characters.")
        name = _validate_dataset_name(dataset_name)

        total_started = monotonic()
        authorize_started = monotonic()
        _, user = await _authorize_owner()
        authorize_ms = int((monotonic() - authorize_started) * 1000)

        # Resolve the existing owner-authorized dataset before calling Cognee.
        # Cognee 1.6.11 also validates stored names after UUID resolution.
        # The guarded downstream compatibility patch limits that validator to
        # name selectors; retain the authorized UUID and original name here.
        dataset_started = monotonic()
        dataset_id, resolved_name = await _resolve_authorized_dataset(
            user, name, "write"
        )
        dataset_ms = int((monotonic() - dataset_started) * 1000)
        stage = "cognee.remember"
        try:
            import cognee

            cognee_started = monotonic()
            result = await cognee.remember(
                text,
                dataset_name=resolved_name,
                dataset_id=dataset_id,
                run_in_background=False,
                self_improvement=False,
                raise_on_error=True,
                user=user,
            )
            cognee_ms = int((monotonic() - cognee_started) * 1000)
            result_items = getattr(result, "items", []) or []
            logger.info(
                "Alice memory timing operation=remember outcome=stored "
                "authorize_ms=%d dataset_ms=%d cognee_ms=%d total_ms=%d",
                authorize_ms,
                dataset_ms,
                cognee_ms,
                int((monotonic() - total_started) * 1000),
            )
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
        except MemoryGatewayError as error:
            logger.error(
                "Alice memory write diagnostic stage=%s exception_type=%s traceback_frames=%s",
                stage,
                type(error).__name__,
                [
                    {
                        "file": Path(frame.filename).name,
                        "line": frame.lineno,
                        "function": frame.name,
                    }
                    for frame in traceback.extract_tb(error.__traceback__)
                ],
            )
            raise
        except Exception as error:
            logger.error(
                "Alice memory write diagnostic stage=%s exception_type=%s traceback_frames=%s",
                stage,
                type(error).__name__,
                [
                    {
                        "file": Path(frame.filename).name,
                        "line": frame.lineno,
                        "function": frame.name,
                    }
                    for frame in traceback.extract_tb(error.__traceback__)
                ],
            )
            raise MemoryGatewayError(
                "Alice could not store the requested private memory."
            ) from None

    async def update_memory_item(
        self, dataset_ref: str | UUID, data_id: UUID, text: str
    ) -> dict[str, Any]:
        """Replace one existing plain-text source item through Cognee's native update API."""
        if not isinstance(data_id, UUID):
            raise MemoryGatewayError("Memory item selector must be a UUID.")
        if not isinstance(text, str) or not text.strip() or len(text) > 8000:
            raise MemoryGatewayError("Updated memory text must contain 1–8000 characters.")

        _, user = await _authorize_owner()
        dataset_id, dataset_name = await _resolve_authorized_dataset(
            user, dataset_ref, "write"
        )
        delete_dataset_id, _ = await _resolve_authorized_dataset(
            user, dataset_ref, "delete"
        )
        if delete_dataset_id != dataset_id:
            raise MemoryGatewayError("Cognee returned inconsistent permissions for the selected dataset.")

        try:
            from sqlalchemy import select
            from cognee.infrastructure.databases.relational import get_relational_engine
            from cognee.modules.data.models import Data

            db_engine = get_relational_engine()
            async with db_engine.get_async_session() as session:
                row = (
                    await session.execute(
                        select(Data.id, Data.extension, Data.mime_type).where(
                            Data.id == data_id,
                            Data.dataset_id == dataset_id,
                            Data.owner_id == user.id,
                        )
                    )
                ).one_or_none()
            if row is None:
                raise MemoryGatewayError(
                    "The selected memory item does not exist in that dataset."
                )
            if (
                (row.mime_type or "").lower() != "text/plain"
                or (row.extension or "").lower().lstrip(".") != "txt"
            ):
                raise MemoryGatewayError(
                    "Only existing plain-text memory items can be updated by this operation."
                )

            import cognee

            result = await cognee.update(
                data_id=data_id,
                data=text,
                dataset_id=dataset_id,
                user=user,
            )
        except MemoryGatewayError:
            raise
        except Exception:
            raise MemoryGatewayError(
                "Cognee could not complete the requested memory update."
            ) from None

        if not isinstance(result, dict) or result.get("status") not in {
            "incremental", "unchanged", "full_rebuild", "failed"
        }:
            raise MemoryGatewayError(
                "Cognee did not return a recognized result for the memory update."
            )
        try:
            returned_data_id = UUID(str(result.get("data_id")))
            returned_dataset_id = UUID(str(result.get("dataset_id")))
        except (TypeError, ValueError):
            raise MemoryGatewayError(
                "Cognee returned an invalid identity for the memory update."
            ) from None
        if returned_data_id != data_id or returned_dataset_id != dataset_id:
            raise MemoryGatewayError(
                "Cognee returned an unexpected target for the memory update."
            )

        response = {
            "status": result["status"],
            "data_id": str(data_id),
            "dataset_id": str(dataset_id),
            "dataset_name": dataset_name,
            "duration_seconds": result.get("duration_seconds"),
        }
        if result.get("fallback") is not None:
            fallback = result["fallback"]
            response["fallback"] = (
                fallback.model_dump(mode="json")
                if hasattr(fallback, "model_dump")
                else fallback
            )
        if result.get("error") is not None:
            error = result["error"]
            response["error"] = (
                {"error_class": getattr(error, "error_class", None)}
                if not isinstance(error, dict)
                else {"error_class": error.get("error_class")}
            )
        if result.get("after_run_error"):
            response["after_run_error"] = "A post-run operation reported an error."
        return response

    async def recall(
        self, query: str, dataset_ref: str | UUID | None = None, top_k: int = 5
    ) -> list[dict[str, Any]]:
        """Search only datasets Cognee authorizes for Alice."""
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise MemoryGatewayError("Memory query must contain 1–2000 characters.")
        if type(top_k) is not int or not 1 <= top_k <= 10:
            raise MemoryGatewayError("Memory result limit must be between 1 and 10.")

        total_started = monotonic()
        authorize_started = monotonic()
        _, user = await _authorize_owner()
        authorize_ms = int((monotonic() - authorize_started) * 1000)
        try:
            dataset_started = monotonic()
            if dataset_ref is None:
                datasets = await _authorized_datasets(user, "read")
                dataset_ids = [dataset.id for dataset in datasets]
            else:
                dataset_id, _ = await _resolve_authorized_dataset(
                    user, dataset_ref, "read"
                )
                dataset_ids = [dataset_id]
            dataset_ms = int((monotonic() - dataset_started) * 1000)
            if not dataset_ids:
                logger.info(
                    "Alice memory timing operation=recall outcome=empty "
                    "authorize_ms=%d dataset_ms=%d cognee_ms=0 normalize_ms=0 "
                    "total_ms=%d",
                    authorize_ms,
                    dataset_ms,
                    int((monotonic() - total_started) * 1000),
                )
                return []

            import cognee
            cognee_started = monotonic()
            results = await cognee.recall(
                query.strip(),
                dataset_ids=dataset_ids,
                top_k=top_k,
                auto_route=True,
                scope=["graph"],
                session_id=None,
                record_context_usage=False,
                include_references=True,
                tool_connections=[],
                user=user,
            )
            cognee_ms = int((monotonic() - cognee_started) * 1000)
            normalize_started = monotonic()
            normalized = [
                (
                    item.model_dump(mode="json")
                    if hasattr(item, "model_dump")
                    else {"text": str(item)}
                )
                for item in results[:top_k]
            ]
            normalize_ms = int((monotonic() - normalize_started) * 1000)
            logger.info(
                "Alice memory timing operation=recall outcome=success "
                "dataset_count=%d result_count=%d authorize_ms=%d dataset_ms=%d "
                "cognee_ms=%d normalize_ms=%d total_ms=%d",
                len(dataset_ids),
                len(normalized),
                authorize_ms,
                dataset_ms,
                cognee_ms,
                normalize_ms,
                int((monotonic() - total_started) * 1000),
            )
            return normalized
        except MemoryGatewayError:
            raise
        except Exception:
            raise MemoryGatewayError(
                "Alice could not retrieve the requested private memories."
            ) from None

    async def list_memory_items(
        self, dataset_ref: str | UUID, limit: int = 50
    ) -> list[dict[str, Any]]:
        """List source-item metadata within a Cognee-authorized dataset."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MemoryGatewayError("Memory item limit must be between 1 and 100.")
        _, user = await _authorize_owner()
        dataset_id, _ = await _resolve_authorized_dataset(user, dataset_ref, "read")
        try:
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
                        .where(Data.dataset_id == dataset_id, Data.owner_id == user.id)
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
        except Exception:
            raise MemoryGatewayError(
                "Alice could not list items in the selected memory dataset."
            ) from None

    async def get_memory_item(
        self, dataset_ref: str | UUID, data_id: UUID
    ) -> dict[str, Any]:
        """Read one bounded local plain-text item from an authorized dataset."""
        if not isinstance(data_id, UUID):
            raise MemoryGatewayError("Memory item selector must be a UUID.")
        identity, user = await _authorize_owner()
        dataset_id, dataset_name = await _resolve_authorized_dataset(
            user, dataset_ref, "read"
        )
        try:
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
                        )
                    )
                ).one_or_none()

            if row is None:
                raise MemoryGatewayError(
                    "The selected memory item does not exist in that dataset."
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
            root = Path(identity.storage.data_root_directory)
            candidate = Path(unquote(parsed.path))
            try:
                validate_memory_path(
                    candidate, root, expected_kind="file", must_exist=True
                )
            except UnsafeMemoryPathError:
                raise MemoryGatewayError(
                    "The selected memory file is missing, symlinked, or outside "
                    "Alice's dedicated data root."
                ) from None

            from cognee.infrastructure.files.storage import get_file_storage

            storage = get_file_storage(str(root))
            async with storage.open(str(candidate), "rb") as stored_file:
                content = stored_file.read(65537)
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
        except MemoryGatewayError:
            raise
        except Exception:
            raise MemoryGatewayError(
                "Alice could not safely read the selected memory item."
            ) from None

    async def forget_item(self, dataset_ref: str | UUID, data_id: UUID) -> dict[str, Any]:
        """Forget one exact source item through Cognee's native API."""
        if not isinstance(data_id, UUID):
            raise MemoryGatewayError("Memory item selector must be a UUID.")
        _, user = await _authorize_owner()
        dataset_id, dataset_name = await _resolve_authorized_dataset(
            user, dataset_ref, "delete"
        )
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
            "success", "not_found"
        }:
            raise MemoryGatewayError(
                "Cognee did not return a confirmed result for the memory deletion."
            )
        return {**result, "dataset_name": dataset_name}

    async def delete_dataset(self, dataset_ref: str | UUID) -> dict[str, Any]:
        """Delete one dataset Alice is authorized to delete through Cognee."""
        _, user = await _authorize_owner()
        dataset_id, dataset_name = await _resolve_authorized_dataset(
            user, dataset_ref, "delete"
        )
        try:
            import cognee

            result = await cognee.forget(dataset_id=dataset_id, user=user)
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
