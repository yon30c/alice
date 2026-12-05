"""Durable, owner-scoped lifecycle intents for destructive Alice memory operations.

The table is created only by an operator-controlled migration. This module never
creates schema objects and uses only the runtime role's narrowly granted DML.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID


class MemoryCleanupJournalError(RuntimeError):
    """The durable cleanup journal is missing, unavailable or inconsistent."""


@dataclass(frozen=True)
class CleanupIntent:
    operation_id: UUID
    owner_id: UUID
    tenant_id: UUID
    dataset_id: UUID
    operation_kind: str
    phase: str
    status: str
    revision: int


_PHASES = {
    "forget_item": (
        "prepared",
        "source_deleted",
        "evidence_reconciled",
        "files_verified",
        "completed",
    ),
    "replace_merge": (
        "prepared",
        "source_deletion_started",
        "source_deleted",
        "evidence_reconciled",
        "files_verified",
        "completed",
    ),
    "delete_dataset": (
        "prepared",
        "routing_removed",
        "auxiliary_removed",
        "cognee_delete_reconciled",
        "files_verified",
        "completed",
    ),
}


def _intent_from_row(row: Any) -> CleanupIntent:
    return CleanupIntent(
        operation_id=row["operation_id"],
        owner_id=row["owner_id"],
        tenant_id=row["tenant_id"],
        dataset_id=row["dataset_id"],
        operation_kind=row["operation_kind"],
        phase=row["phase"],
        status=row["status"],
        revision=int(row["revision"]),
    )


async def create_cleanup_intent(
    *,
    owner_id: UUID,
    tenant_id: UUID,
    dataset_id: UUID,
    operation_kind: str,
    source_snapshot: dict[str, Any],
    storage_snapshot: dict[str, Any] | None = None,
) -> CleanupIntent:
    """Persist the exact immutable scope and source locations before deletion."""
    import json

    from sqlalchemy import text
    from cognee.infrastructure.databases.relational import get_relational_engine

    if operation_kind not in _PHASES:
        raise ValueError("Unsupported cleanup operation kind.")
    if not all(isinstance(value, UUID) for value in (owner_id, tenant_id, dataset_id)):
        raise ValueError("Cleanup intent scope must contain UUID identities.")
    if not isinstance(source_snapshot, dict) or not isinstance(storage_snapshot or {}, dict):
        raise ValueError("Cleanup snapshots must be JSON objects.")

    db_engine = get_relational_engine()
    try:
        async with db_engine.get_async_session() as session:
            result = await session.execute(
                text(
                    """
                    INSERT INTO alice_memory_cleanup_intents (
                        operation_id, owner_id, tenant_id, dataset_id,
                        operation_kind, phase, status, source_snapshot,
                        storage_snapshot, revision, created_at, updated_at
                    )
                    VALUES (
                        gen_random_uuid(), :owner_id, :tenant_id, :dataset_id,
                        :operation_kind, 'prepared', 'pending',
                        CAST(:source_snapshot AS jsonb),
                        CAST(:storage_snapshot AS jsonb), 0,
                        CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                    )
                    RETURNING operation_id, owner_id, tenant_id, dataset_id,
                              operation_kind, phase, status, revision
                    """
                ),
                {
                    "owner_id": owner_id,
                    "tenant_id": tenant_id,
                    "dataset_id": dataset_id,
                    "operation_kind": operation_kind,
                    "source_snapshot": json.dumps(source_snapshot, separators=(",", ":")),
                    "storage_snapshot": json.dumps(storage_snapshot or {}, separators=(",", ":")),
                },
            )
            row = result.mappings().one()
            await session.commit()
            return _intent_from_row(row)
    except Exception:
        raise MemoryCleanupJournalError(
            "Alice could not persist the cleanup intent; no destructive step was authorized."
        ) from None


async def advance_cleanup_intent(
    intent: CleanupIntent,
    *,
    phase: str,
    status: str = "pending",
    last_error: str | None = None,
) -> CleanupIntent:
    """Advance one intent monotonically using revision compare-and-swap."""
    from sqlalchemy import text
    from cognee.infrastructure.databases.relational import get_relational_engine

    phases = _PHASES.get(intent.operation_kind)
    if phases is None or phase not in phases or status not in {"pending", "completed", "blocked"}:
        raise ValueError("Invalid cleanup intent transition.")
    if status == "completed" and phase != "completed":
        raise ValueError("A completed cleanup intent must be in the completed phase.")
    if status != "completed" and phase == "completed":
        raise ValueError("The completed phase requires completed status.")
    current_index = phases.index(intent.phase)
    next_index = phases.index(phase)
    if next_index < current_index or next_index > current_index + 1:
        raise ValueError("Cleanup intent phases must advance one step at a time.")

    db_engine = get_relational_engine()
    try:
        async with db_engine.get_async_session() as session:
            result = await session.execute(
                text(
                    """
                    UPDATE alice_memory_cleanup_intents
                    SET phase = :phase,
                        status = :status,
                        revision = revision + 1,
                        last_error = :last_error,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE operation_id = :operation_id
                      AND owner_id = :owner_id
                      AND tenant_id = :tenant_id
                      AND dataset_id = :dataset_id
                      AND revision = :revision
                      AND status = 'pending'
                    RETURNING operation_id, owner_id, tenant_id, dataset_id,
                              operation_kind, phase, status, revision
                    """
                ),
                {
                    "phase": phase,
                    "status": status,
                    "last_error": last_error,
                    "operation_id": intent.operation_id,
                    "owner_id": intent.owner_id,
                    "tenant_id": intent.tenant_id,
                    "dataset_id": intent.dataset_id,
                    "revision": intent.revision,
                },
            )
            row = result.mappings().one_or_none()
            if row is None:
                raise MemoryCleanupJournalError(
                    "The cleanup intent changed concurrently or is no longer pending."
                )
            await session.commit()
            return _intent_from_row(row)
    except MemoryCleanupJournalError:
        raise
    except Exception:
        raise MemoryCleanupJournalError(
            "Alice could not persist the cleanup phase transition."
        ) from None


async def list_pending_cleanup_intents(
    *,
    owner_id: UUID,
    tenant_id: UUID,
    dataset_id: UUID | None = None,
) -> list[dict[str, Any]]:
    """Read pending intents only within an already-authorized owner/tenant scope."""
    from sqlalchemy import text
    from cognee.infrastructure.databases.relational import get_relational_engine

    if not isinstance(owner_id, UUID) or not isinstance(tenant_id, UUID):
        raise ValueError("Pending cleanup lookup requires UUID owner and tenant scope.")
    if dataset_id is not None and not isinstance(dataset_id, UUID):
        raise ValueError("Pending cleanup dataset selector must be a UUID.")

    db_engine = get_relational_engine()
    try:
        async with db_engine.get_async_session() as session:
            result = await session.execute(
                text(
                    """
                    SELECT operation_id, owner_id, tenant_id, dataset_id,
                           operation_kind, phase, status, source_snapshot,
                           storage_snapshot, revision, created_at, updated_at,
                           last_error
                    FROM alice_memory_cleanup_intents
                    WHERE owner_id = :owner_id
                      AND tenant_id = :tenant_id
                      AND status IN ('pending', 'blocked')
                      AND (:dataset_id IS NULL OR dataset_id = :dataset_id)
                    ORDER BY created_at, operation_id
                    """
                ),
                {
                    "owner_id": owner_id,
                    "tenant_id": tenant_id,
                    "dataset_id": dataset_id,
                },
            )
            return [dict(row) for row in result.mappings().all()]
    except Exception:
        raise MemoryCleanupJournalError(
            "Alice could not inspect pending cleanup intents in the authorized scope."
        ) from None
