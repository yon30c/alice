"""Persistent conversation storage for Alice.

This module owns database transactions only. It does not call Ollama, assemble
model prompts, or perform schema provisioning/migrations.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from alice.config import WORK_ORCHESTRATOR
from psycopg import AsyncConnection
from psycopg.errors import UniqueViolation
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


logger = logging.getLogger(__name__)


ConversationAction = Literal["create", "continue"]


class ConversationStoreError(Exception):
    """Base exception for conversation persistence errors."""


class ConversationAlreadyExists(ConversationStoreError):
    """Raised when create is called with an existing conversation ID."""


class ConversationNotFound(ConversationStoreError):
    """Raised when continue is called for an unknown conversation ID."""


class IdempotencyConflict(ConversationStoreError):
    """Raised when a request ID is reused with a different payload."""


class TurnInProgress(ConversationStoreError):
    """Raised when the same turn is already being processed."""


class TurnLeaseLost(ConversationStoreError):
    """Raised when a worker no longer owns the request processing lease."""


class WorkCapacityReached(ConversationStoreError):
    """Raised when the global unattended-work limit has been reached."""


@dataclass(frozen=True, slots=True)
class TurnClaim:
    conversation_id: UUID
    request_id: UUID
    lease_token: UUID | None
    user_sequence: int
    resumes_request_id: UUID | None = None
    replayed_response: str | None = None

    @property
    def is_replay(self) -> bool:
        return self.replayed_response is not None


@dataclass(frozen=True, slots=True)
class StoredMessage:
    sequence: int
    role: Literal["user", "assistant"]
    content: str
    created_at: datetime
    request_id: UUID | None = None
    request_status: str | None = None
    request_lease_active: bool | None = None
    request_has_work: bool = False
    message_type: Literal["user", "assistant_progress", "assistant_final"] = "user"


@dataclass(frozen=True, slots=True)
class RecoveredWorkClaim:
    claim: TurnClaim
    objective: str
    user_content: str
    source: str


@dataclass(frozen=True, slots=True)
class SummaryVersion:
    conversation_id: UUID
    version: int
    covers_through_sequence: int
    content: str


@dataclass(frozen=True, slots=True)
class SummaryJobClaim:
    id: UUID
    conversation_id: UUID
    base_summary_version: int | None
    base_covers_through: int
    base_summary: str | None
    from_sequence: int
    through_sequence: int
    lease_token: UUID
    messages: tuple[StoredMessage, ...]


def normalize_search_query(query: str, limit: int) -> str:
    """Validate and normalize a bounded PostgreSQL full-text query."""
    normalized = " ".join(query.split())
    if not 2 <= len(normalized) <= 500:
        raise ValueError("Search query must contain 2–500 non-whitespace characters.")
    if not 1 <= limit <= 10:
        raise ValueError("Search limit must be between 1 and 10.")
    return normalized


def payload_fingerprint(*, model: str, user_content: str) -> str:
    """Return a stable SHA-256 fingerprint for the semantic turn payload."""
    canonical = json.dumps(
        {"model": model, "user_content": user_content},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ConversationStore:
    """Small async repository for idempotent, append-only conversation turns."""

    def __init__(self, database_url: str, *, min_size: int = 1, max_size: int = 5) -> None:
        if not database_url:
            raise ValueError("ALICE_CONVERSATIONS_DATABASE_URL is not configured.")
        if min_size < 0 or max_size < 1 or min_size > max_size:
            raise ValueError("Invalid conversation database pool bounds.")
        self._pool = AsyncConnectionPool(
            conninfo=database_url,
            min_size=min_size,
            max_size=max_size,
            open=False,
            kwargs={"row_factory": dict_row},
        )

    async def open(self) -> None:
        """Open the bounded pool and verify the complete conversation schema."""
        await self._pool.open(wait=True)
        async with self._pool.connection() as connection:
            for table in (
                "conversations",
                "conversation_requests",
                "messages",
                "conversation_summaries",
                "summary_jobs",
                "conversation_work",
                "telegram_work_outbox",
            ):
                await connection.execute(
                    f"SELECT 1 FROM alice_chat.{table} LIMIT 0"
                )
            await connection.execute(
                "SELECT message_type FROM alice_chat.messages LIMIT 0"
            )

    async def close(self) -> None:
        """Close all pooled database connections."""
        await self._pool.close()

    async def claim_turn(
        self,
        *,
        conversation_id: UUID,
        request_id: UUID,
        action: ConversationAction,
        source: str,
        model: str,
        user_content: str,
        resume_request_id: UUID | None = None,
        lease_seconds: int = 300,
    ) -> TurnClaim:
        """Persist a new user message or safely claim an existing retry.

        The conversation row lock serializes sequence allocation and request
        claims for this conversation. No transaction is held during inference.
        """
        if not 30 <= lease_seconds <= 3600:
            raise ValueError("lease_seconds must be between 30 and 3600.")
        fingerprint = payload_fingerprint(model=model, user_content=user_content)
        lease_token = uuid4()

        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation, conversation_created = await self._lock_conversation(
                    connection,
                    conversation_id=conversation_id,
                    action=action,
                    source=source,
                )
                existing = await self._get_request(
                    connection,
                    conversation_id=conversation_id,
                    request_id=request_id,
                )
                if action == "create" and not conversation_created and existing is None:
                    raise ConversationAlreadyExists(str(conversation_id))

                if existing is not None:
                    if existing["payload_sha256"].strip() != fingerprint:
                        raise IdempotencyConflict(
                            "request_id was already used with a different payload."
                        )
                    if existing["status"] == "completed":
                        assistant = await connection.execute(
                            """
                            SELECT content
                            FROM alice_chat.messages
                            WHERE conversation_id = %s
                              AND request_id = %s
                              AND message_type = 'assistant_final'
                            """,
                            (conversation_id, request_id),
                        )
                        row = await assistant.fetchone()
                        if row is None:
                            raise ConversationStoreError(
                                "Completed request has no assistant message."
                            )
                        user_sequence = await self._user_sequence(
                            connection, conversation_id, request_id
                        )
                        return TurnClaim(
                            conversation_id=conversation_id,
                            request_id=request_id,
                            lease_token=None,
                            user_sequence=user_sequence,
                            resumes_request_id=existing.get("resumes_request_id"),
                            replayed_response=row["content"],
                        )
                    if existing["status"] == "processing" and existing["lease_active"]:
                        raise TurnInProgress("This turn is already being processed.")
                    if existing["status"] == "waiting":
                        raise TurnInProgress(
                            "This work is waiting for a new user clarification."
                        )

                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET status = 'failed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = 'lease_expired',
                        updated_at = now()
                    WHERE conversation_id = %s
                      AND request_id <> %s
                      AND status = 'processing'
                      AND lease_expires_at <= now()
                    """,
                    (conversation_id, request_id),
                )
                active = await connection.execute(
                    """
                    SELECT active_request.request_id
                    FROM alice_chat.conversation_requests AS active_request
                    WHERE active_request.conversation_id = %s
                      AND active_request.request_id <> %s
                      AND active_request.status = 'processing'
                      AND active_request.lease_expires_at > now()
                      AND NOT EXISTS (
                          SELECT 1
                          FROM alice_chat.conversation_work AS active_work
                          WHERE active_work.conversation_id = active_request.conversation_id
                            AND active_work.request_id = active_request.request_id
                      )
                    LIMIT 1
                    FOR UPDATE OF active_request
                    """,
                    (conversation_id, request_id),
                )
                if await active.fetchone() is not None:
                    raise TurnInProgress(
                        "Another turn is already being processed in this conversation."
                    )

                if existing is not None:
                    await connection.execute(
                        """
                        UPDATE alice_chat.conversation_requests
                        SET status = 'processing',
                            attempt_count = attempt_count + 1,
                            lease_token = %s,
                            lease_expires_at = now() + (%s * interval '1 second'),
                            error_code = NULL,
                            updated_at = now(),
                            completed_at = NULL
                        WHERE conversation_id = %s AND request_id = %s
                        """,
                        (lease_token, lease_seconds, conversation_id, request_id),
                    )
                    user_sequence = await self._user_sequence(
                        connection, conversation_id, request_id
                    )
                    return TurnClaim(
                        conversation_id=conversation_id,
                        request_id=request_id,
                        lease_token=lease_token,
                        user_sequence=user_sequence,
                        resumes_request_id=existing.get("resumes_request_id"),
                    )

                if resume_request_id is not None:
                    waiting_cursor = await connection.execute(
                        """
                        SELECT request.request_id
                        FROM alice_chat.conversation_requests AS request
                        JOIN alice_chat.conversation_work AS work
                          ON work.conversation_id = request.conversation_id
                         AND work.request_id = request.request_id
                        WHERE request.conversation_id = %s
                          AND request.request_id = %s
                          AND (
                              request.status = 'waiting'
                              OR (
                                  request.status = 'failed'
                                  AND work.work_state->>'orchestrator' = 'langgraph'
                              )
                          )
                        FOR UPDATE OF request
                        """,
                        (conversation_id, resume_request_id),
                    )
                    if await waiting_cursor.fetchone() is None:
                        raise ConversationStoreError(
                            "The explicitly selected work is not resumable in this conversation."
                        )

                next_sequence = int(conversation["last_sequence"]) + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.conversation_requests (
                        conversation_id, request_id, payload_sha256, status,
                        attempt_count, lease_token, lease_expires_at, resumes_request_id
                    )
                    VALUES (
                        %s, %s, %s, 'processing', 1, %s,
                        now() + (%s * interval '1 second'), %s
                    )
                    """,
                    (
                        conversation_id,
                        request_id,
                        fingerprint,
                        lease_token,
                        lease_seconds,
                        resume_request_id,
                    ),
                )
                await connection.execute(
                    """
                    INSERT INTO alice_chat.messages (
                        id, conversation_id, request_id, sequence, role, message_type, content
                    )
                    VALUES (%s, %s, %s, %s, 'user', 'user', %s)
                    """,
                    (uuid4(), conversation_id, request_id, next_sequence, user_content),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversations
                    SET last_sequence = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (next_sequence, conversation_id),
                )
                return TurnClaim(
                    conversation_id=conversation_id,
                    request_id=request_id,
                    lease_token=lease_token,
                    user_sequence=next_sequence,
                    resumes_request_id=resume_request_id,
                )

    async def resume_waiting_work(
        self,
        clarification_claim: TurnClaim,
        *,
        clarification_text: str | None = None,
        lease_seconds: int = 300,
    ) -> TurnClaim:
        """Accept a clarification or retry request and reacquire the original work lease."""
        if (
            clarification_claim.lease_token is None
            or clarification_claim.resumes_request_id is None
            or not 30 <= lease_seconds <= 3600
        ):
            raise ValueError("A live clarification claim linked to waiting work is required.")
        new_lease = uuid4()
        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation = await connection.execute(
                    """
                    SELECT last_sequence
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (clarification_claim.conversation_id,),
                )
                current = await conversation.fetchone()
                if current is None:
                    raise ConversationNotFound(str(clarification_claim.conversation_id))
                clarification = await connection.execute(
                    """
                    SELECT status, lease_token, (lease_expires_at > now()) AS lease_active
                    FROM alice_chat.conversation_requests
                    WHERE conversation_id = %s AND request_id = %s
                    FOR UPDATE
                    """,
                    (clarification_claim.conversation_id, clarification_claim.request_id),
                )
                clarification_row = await clarification.fetchone()
                if (
                    clarification_row is None
                    or clarification_row["status"] != "processing"
                    or clarification_row["lease_token"] != clarification_claim.lease_token
                    or not clarification_row["lease_active"]
                ):
                    raise TurnLeaseLost("The clarification request lease is no longer owned.")
                original = await connection.execute(
                    """
                    SELECT request.status, work.work_state
                    FROM alice_chat.conversation_requests AS request
                    JOIN alice_chat.conversation_work AS work
                      ON work.conversation_id = request.conversation_id
                     AND work.request_id = request.request_id
                    WHERE request.conversation_id = %s AND request.request_id = %s
                    FOR UPDATE OF request
                    """,
                    (
                        clarification_claim.conversation_id,
                        clarification_claim.resumes_request_id,
                    ),
                )
                original_row = await original.fetchone()
                original_status = original_row["status"] if original_row is not None else None
                original_state = (
                    original_row["work_state"]
                    if original_row is not None and isinstance(original_row["work_state"], dict)
                    else {}
                )
                retryable_failure = (
                    original_status == "failed"
                    and original_state.get("orchestrator") == "langgraph"
                )
                if original_status != "waiting" and not retryable_failure:
                    raise ConversationStoreError(
                        "The referenced work is neither waiting nor a retryable LangGraph failure."
                    )
                clarification_user = await connection.execute(
                    """
                    SELECT sequence, content
                    FROM alice_chat.messages
                    WHERE conversation_id = %s
                      AND request_id = %s
                      AND message_type = 'user'
                    """,
                    (clarification_claim.conversation_id, clarification_claim.request_id),
                )
                user_row = await clarification_user.fetchone()
                if user_row is None:
                    raise ConversationStoreError("The clarification has no user message.")
                accepted_clarification = (
                    clarification_text.strip()
                    if isinstance(clarification_text, str)
                    else user_row["content"]
                )
                if not accepted_clarification:
                    raise ConversationStoreError("The clarification message is empty.")
                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_work
                    SET work_state = jsonb_set(
                            work_state,
                            '{clarifications}',
                            COALESCE(work_state->'clarifications', '[]'::jsonb)
                                || to_jsonb(%s::text),
                            true
                        ) - 'pending_question',
                        updated_at = now()
                    WHERE conversation_id = %s AND request_id = %s
                    """,
                    (
                        accepted_clarification,
                        clarification_claim.conversation_id,
                        clarification_claim.resumes_request_id,
                    ),
                )
                next_sequence = int(current["last_sequence"]) + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.messages (
                        id, conversation_id, request_id, sequence,
                        role, message_type, content
                    )
                    VALUES (%s, %s, %s, %s, 'assistant', 'assistant_final', %s)
                    """,
                    (
                        uuid4(),
                        clarification_claim.conversation_id,
                        clarification_claim.request_id,
                        next_sequence,
                        "Aclaración recibida. Retomo el trabajo.",
                    ),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET status = 'completed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = NULL,
                        completed_at = now(),
                        updated_at = now()
                    WHERE conversation_id = %s AND request_id = %s
                    """,
                    (clarification_claim.conversation_id, clarification_claim.request_id),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET status = 'processing',
                        attempt_count = attempt_count + 1,
                        lease_token = %s,
                        lease_expires_at = now() + (%s * interval '1 second'),
                        error_code = NULL,
                        completed_at = NULL,
                        updated_at = now()
                    WHERE conversation_id = %s
                      AND request_id = %s
                      AND status = %s
                    """,
                    (
                        new_lease,
                        lease_seconds,
                        clarification_claim.conversation_id,
                        clarification_claim.resumes_request_id,
                        original_status,
                    ),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversations
                    SET last_sequence = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (next_sequence, clarification_claim.conversation_id),
                )
                return TurnClaim(
                    conversation_id=clarification_claim.conversation_id,
                    request_id=clarification_claim.resumes_request_id,
                    lease_token=new_lease,
                    user_sequence=int(user_row["sequence"]),
                )

    async def _enqueue_telegram_work_delivery(
        self, connection: Any, claim: TurnClaim, content: str
    ) -> None:
        """Queue a terminal or blocking Work message for its originating Telegram chat."""
        delivery_target = await connection.execute(
            """
            SELECT conversation.source, work.work_state
            FROM alice_chat.conversations AS conversation
            JOIN alice_chat.conversation_work AS work
              ON work.conversation_id = conversation.id
            WHERE conversation.id = %s AND work.request_id = %s
            """,
            (claim.conversation_id, claim.request_id),
        )
        delivery_row = await delivery_target.fetchone()
        if delivery_row is None or delivery_row["source"] != "telegram":
            return
        work_state = delivery_row["work_state"]
        chat_id = (
            work_state.get("telegram_chat_id")
            if isinstance(work_state, dict) else None
        )
        if not isinstance(chat_id, int) or isinstance(chat_id, bool) or chat_id <= 0:
            return
        await connection.execute(
            """
            INSERT INTO alice_chat.telegram_work_outbox (
                id, conversation_id, request_id, chat_id, content
            )
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (conversation_id, request_id) DO NOTHING
            """,
            (
                uuid4(),
                claim.conversation_id,
                claim.request_id,
                chat_id,
                content.strip(),
            ),
        )

    async def complete_turn(
        self,
        claim: TurnClaim,
        assistant_content: str,
        *,
        work_state_updates: dict[str, object] | None = None,
    ) -> int:
        """Atomically persist final work state, append response, and complete request."""
        if claim.is_replay or claim.lease_token is None:
            raise ValueError("A live turn claim is required.")
        if not assistant_content.strip():
            raise ValueError("Assistant response must not be empty.")

        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation = await connection.execute(
                    """
                    SELECT last_sequence
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id,),
                )
                current = await conversation.fetchone()
                if current is None:
                    raise ConversationNotFound(str(claim.conversation_id))

                request = await connection.execute(
                    """
                    SELECT status, lease_token, (lease_expires_at > now()) AS lease_active
                    FROM alice_chat.conversation_requests
                    WHERE conversation_id = %s AND request_id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id, claim.request_id),
                )
                row = await request.fetchone()
                if (
                    row is None
                    or row["status"] != "processing"
                    or row["lease_token"] != claim.lease_token
                    or not row["lease_active"]
                ):
                    raise TurnLeaseLost("The turn processing lease is no longer owned.")

                if work_state_updates:
                    work_cursor = await connection.execute(
                        """
                        SELECT work_state
                        FROM alice_chat.conversation_work
                        WHERE conversation_id = %s AND request_id = %s
                        FOR UPDATE
                        """,
                        (claim.conversation_id, claim.request_id),
                    )
                    work_row = await work_cursor.fetchone()
                    if work_row is None or not isinstance(work_row["work_state"], dict):
                        raise ConversationStoreError("Final work state could not be persisted.")
                    final_state = dict(work_row["work_state"])
                    final_state.update(work_state_updates)
                    await connection.execute(
                        """
                        UPDATE alice_chat.conversation_work
                        SET work_state = %s::jsonb, updated_at = now()
                        WHERE conversation_id = %s AND request_id = %s
                        """,
                        (
                            json.dumps(final_state, ensure_ascii=False),
                            claim.conversation_id,
                            claim.request_id,
                        ),
                    )

                next_sequence = int(current["last_sequence"]) + 1

                await connection.execute(
                    """
                    INSERT INTO alice_chat.messages (
                        id, conversation_id, request_id, sequence, role, message_type, content
                    )
                    VALUES (%s, %s, %s, %s, 'assistant', 'assistant_final', %s)
                    """,
                    (
                        uuid4(),
                        claim.conversation_id,
                        claim.request_id,
                        next_sequence,
                        assistant_content,
                    ),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversations
                    SET last_sequence = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (next_sequence, claim.conversation_id),
                )
                await self._enqueue_telegram_work_delivery(
                    connection, claim, assistant_content
                )

                updated = await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET status = 'completed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = NULL,
                        completed_at = now(),
                        updated_at = now()
                    WHERE conversation_id = %s
                      AND request_id = %s
                      AND status = 'processing'
                      AND lease_token = %s
                    """,
                    (claim.conversation_id, claim.request_id, claim.lease_token),
                )
                if updated.rowcount != 1:
                    raise TurnLeaseLost("The turn lease changed during completion.")
                return next_sequence

    async def create_work(
        self,
        claim: TurnClaim,
        *,
        objective: str,
        constraints: list[str] | None = None,
        max_active: int = 2,
    ) -> None:
        """Create the single durable work-state row for a claimed request."""
        if claim.lease_token is None or not objective.strip():
            raise ValueError("A live claim and non-empty objective are required.")
        if max_active < 1:
            raise ValueError("max_active must be positive.")
        state = {
            "constraints": [item.strip() for item in (constraints or []) if item.strip()],
            "progress": [],
            "results": [],
            "next_step": None,
            # New work rows opt into phase planning; older rows remain legacy-compatible.
            "phase_plan_version": 2,
            "orchestrator": WORK_ORCHESTRATOR,
        }
        async with self._pool.connection() as connection:
            async with connection.transaction():
                # Serialize capacity checks globally without adding a schema object.
                await connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtext('alice_work_manager_active_limit'))"
                )
                active = await connection.execute(
                    """
                    SELECT count(*) AS active_count
                    FROM alice_chat.conversation_requests AS request
                    JOIN alice_chat.conversation_work AS work
                      ON work.conversation_id = request.conversation_id
                     AND work.request_id = request.request_id
                    WHERE request.status = 'waiting'
                       OR (
                           request.status = 'processing'
                           AND request.lease_expires_at > now()
                       )
                    """
                )
                active_row = await active.fetchone()
                if int(active_row["active_count"]) >= max_active:
                    raise WorkCapacityReached("Alice already has the maximum number of active background works.")
                request = await connection.execute(
                    """
                    SELECT status, lease_token, (lease_expires_at > now()) AS lease_active
                    FROM alice_chat.conversation_requests
                    WHERE conversation_id = %s AND request_id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id, claim.request_id),
                )
                row = await request.fetchone()
                if (
                    row is None
                    or row["status"] != "processing"
                    or row["lease_token"] != claim.lease_token
                    or not row["lease_active"]
                ):
                    raise TurnLeaseLost("The work request lease is no longer owned.")
                await connection.execute(
                    """
                    INSERT INTO alice_chat.conversation_work (
                        conversation_id, request_id, objective, work_state
                    )
                    VALUES (%s, %s, %s, %s::jsonb)
                    ON CONFLICT (conversation_id, request_id) DO NOTHING
                    """,
                    (
                        claim.conversation_id,
                        claim.request_id,
                        objective.strip(),
                        json.dumps(state, ensure_ascii=False),
                    ),
                )

    async def start_work(
        self,
        claim: TurnClaim,
        *,
        objective: str,
        acknowledgement: str,
        telegram_chat_id: int | None = None,
        constraints: list[str] | None = None,
        max_active: int = 2,
    ) -> None:
        """Atomically create durable work state and its initial assistant progress message."""
        if claim.lease_token is None or not objective.strip() or not acknowledgement.strip():
            raise ValueError("A live claim, objective, and acknowledgement are required.")
        if telegram_chat_id is not None and (
            isinstance(telegram_chat_id, bool) or telegram_chat_id <= 0
        ):
            raise ValueError("Telegram chat ID must be a positive integer.")
        state = {
            "constraints": [item.strip() for item in (constraints or []) if item.strip()],
            "progress": [],
            "results": [],
            "next_step": None,
            # New work rows opt into phase planning; older rows remain legacy-compatible.
            "phase_plan_version": 2,
            "orchestrator": WORK_ORCHESTRATOR,
        }
        if telegram_chat_id is not None:
            state["telegram_chat_id"] = telegram_chat_id
        if max_active < 1:
            raise ValueError("max_active must be positive.")
        async with self._pool.connection() as connection:
            async with connection.transaction():
                # Serialize capacity checks globally without adding a schema object.
                await connection.execute(
                    "SELECT pg_advisory_xact_lock(hashtext('alice_work_manager_active_limit'))"
                )
                active = await connection.execute(
                    """
                    SELECT count(*) AS active_count
                    FROM alice_chat.conversation_requests AS request
                    JOIN alice_chat.conversation_work AS work
                      ON work.conversation_id = request.conversation_id
                     AND work.request_id = request.request_id
                    WHERE request.status = 'waiting'
                       OR (
                           request.status = 'processing'
                           AND request.lease_expires_at > now()
                       )
                    """
                )
                active_row = await active.fetchone()
                if int(active_row["active_count"]) >= max_active:
                    raise WorkCapacityReached("Alice already has the maximum number of active background works.")
                conversation = await connection.execute(
                    """
                    SELECT last_sequence
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id,),
                )
                conversation_row = await conversation.fetchone()
                if conversation_row is None:
                    raise ConversationNotFound(str(claim.conversation_id))
                request = await connection.execute(
                    """
                    SELECT status, lease_token, (lease_expires_at > now()) AS lease_active
                    FROM alice_chat.conversation_requests
                    WHERE conversation_id = %s AND request_id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id, claim.request_id),
                )
                row = await request.fetchone()
                if (
                    row is None
                    or row["status"] != "processing"
                    or row["lease_token"] != claim.lease_token
                    or not row["lease_active"]
                ):
                    raise TurnLeaseLost("The work request lease is no longer owned.")
                next_sequence = int(conversation_row["last_sequence"]) + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.messages (
                        id, conversation_id, request_id, sequence,
                        role, message_type, content
                    )
                    VALUES (%s, %s, %s, %s, 'assistant', 'assistant_progress', %s)
                    """,
                    (
                        uuid4(),
                        claim.conversation_id,
                        claim.request_id,
                        next_sequence,
                        acknowledgement.strip(),
                    ),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversations
                    SET last_sequence = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (next_sequence, claim.conversation_id),
                )
                await connection.execute(
                    """
                    INSERT INTO alice_chat.conversation_work (
                        conversation_id, request_id, objective, work_state
                    )
                    VALUES (%s, %s, %s, %s::jsonb)
                    ON CONFLICT (conversation_id, request_id) DO NOTHING
                    """,
                    (
                        claim.conversation_id,
                        claim.request_id,
                        objective.strip(),
                        json.dumps(state, ensure_ascii=False),
                    ),
                )


    async def get_request_status(
        self,
        conversation_id: UUID,
        request_id: UUID,
    ) -> str:
        """Return the canonical status for one persisted request."""
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT status
                FROM alice_chat.conversation_requests
                WHERE conversation_id = %s AND request_id = %s
                """,
                (conversation_id, request_id),
            )
            row = await cursor.fetchone()
        if row is None:
            raise ConversationStoreError("The conversation request could not be found.")
        return str(row["status"])

    async def get_work(
        self,
        conversation_id: UUID,
        request_id: UUID,
    ) -> dict[str, object] | None:
        """Return the compact persisted objective and state for one request."""
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT objective, work_state, updated_at
                FROM alice_chat.conversation_work
                WHERE conversation_id = %s AND request_id = %s
                """,
                (conversation_id, request_id),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "objective": row["objective"],
            "work_state": row["work_state"],
            "updated_at": row["updated_at"].isoformat(),
        }

    async def waiting_work_items(
        self,
        conversation_id: UUID,
    ) -> list[dict[str, object]]:
        """Return waiting work and retryable failed LangGraph jobs for explicit resumption."""
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT request.request_id, work.objective, work.work_state,
                       request.status, work.updated_at
                FROM alice_chat.conversation_requests AS request
                JOIN alice_chat.conversation_work AS work
                  ON work.conversation_id = request.conversation_id
                 AND work.request_id = request.request_id
                WHERE request.conversation_id = %s
                  AND (
                      request.status = 'waiting'
                      OR (
                          request.status = 'failed'
                          AND work.work_state->>'orchestrator' = 'langgraph'
                      )
                  )
                ORDER BY request.updated_at DESC
                """,
                (conversation_id,),
            )
            rows = await cursor.fetchall()
        return [
            {
                "request_id": row["request_id"],
                "objective": row["objective"],
                "work_state": row["work_state"],
                "status": row["status"],
                "updated_at": row["updated_at"].isoformat(),
            }
            for row in rows
        ]

    async def save_work_checkpoint(
        self,
        claim: TurnClaim,
        *,
        progress: str | None = None,
        result: str | None = None,
        next_step: str | None = None,
        progress_message: str | None = None,
        state_updates: dict[str, object] | None = None,
    ) -> int | None:
        """Atomically save incremental state and, when useful, its transcript update."""
        if claim.lease_token is None:
            raise ValueError("A live work claim is required.")
        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation = await connection.execute(
                    """
                    SELECT last_sequence
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id,),
                )
                current = await conversation.fetchone()
                if current is None:
                    raise ConversationNotFound(str(claim.conversation_id))
                request = await connection.execute(
                    """
                    SELECT status, lease_token, (lease_expires_at > now()) AS lease_active
                    FROM alice_chat.conversation_requests
                    WHERE conversation_id = %s AND request_id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id, claim.request_id),
                )
                request_row = await request.fetchone()
                if (
                    request_row is None
                    or request_row["status"] != "processing"
                    or request_row["lease_token"] != claim.lease_token
                    or not request_row["lease_active"]
                ):
                    raise TurnLeaseLost("The work request lease is no longer owned.")
                work_cursor = await connection.execute(
                    """
                    SELECT work_state
                    FROM alice_chat.conversation_work
                    WHERE conversation_id = %s AND request_id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id, claim.request_id),
                )
                work_row = await work_cursor.fetchone()
                if work_row is None:
                    raise ConversationStoreError("Work state has not been initialized.")
                state = work_row["work_state"]
                if not isinstance(state, dict):
                    raise ConversationStoreError("Persisted work state is invalid.")
                state = dict(state)
                if progress and progress.strip():
                    state.setdefault("progress", []).append(progress.strip())
                if result and result.strip():
                    state.setdefault("results", []).append(result.strip())
                if next_step is not None:
                    state["next_step"] = next_step.strip() or None
                if state_updates:
                    state.update(state_updates)
                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_work
                    SET work_state = %s::jsonb, updated_at = now()
                    WHERE conversation_id = %s AND request_id = %s
                    """,
                    (
                        json.dumps(state, ensure_ascii=False),
                        claim.conversation_id,
                        claim.request_id,
                    ),
                )
                if not progress_message or not progress_message.strip():
                    return None
                next_sequence = int(current["last_sequence"]) + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.messages (
                        id, conversation_id, request_id, sequence,
                        role, message_type, content
                    )
                    VALUES (%s, %s, %s, %s, 'assistant', 'assistant_progress', %s)
                    """,
                    (
                        uuid4(),
                        claim.conversation_id,
                        claim.request_id,
                        next_sequence,
                        progress_message.strip(),
                    ),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversations
                    SET last_sequence = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (next_sequence, claim.conversation_id),
                )
                return next_sequence

    async def renew_work_lease(
        self,
        claim: TurnClaim,
        *,
        lease_seconds: int = 300,
    ) -> None:
        """Extend the current generation lease without changing its ownership token."""
        if claim.lease_token is None or not 30 <= lease_seconds <= 3600:
            raise ValueError("A live claim and lease between 30 and 3600 seconds are required.")
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE alice_chat.conversation_requests
                SET lease_expires_at = now() + (%s * interval '1 second'),
                    updated_at = now()
                WHERE conversation_id = %s
                  AND request_id = %s
                  AND status = 'processing'
                  AND lease_token = %s
                  AND lease_expires_at > now()
                """,
                (lease_seconds, claim.conversation_id, claim.request_id, claim.lease_token),
            )
            if cursor.rowcount != 1:
                raise TurnLeaseLost("The work request lease could not be renewed.")

    async def pause_work(
        self,
        claim: TurnClaim,
        question: str,
        *,
        pending_action: list[dict[str, object]] | None = None,
    ) -> int:
        """Persist a question or proposed action and release the request lease."""
        if claim.lease_token is None or not question.strip():
            raise ValueError("A live claim and non-empty question are required.")
        work_id = str(claim.request_id).replace("-", "")[:8]
        clarification_hint = (
            "\n\nPara responder y reanudar este trabajo, inicia tu mensaje con:\n"
            f"ACLARACIÓN #{work_id}: <tu respuesta>"
        )
        display_question = question.strip()
        if clarification_hint not in display_question:
            display_question += clarification_hint
        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation = await connection.execute(
                    """
                    SELECT last_sequence
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id,),
                )
                current = await conversation.fetchone()
                if current is None:
                    raise ConversationNotFound(str(claim.conversation_id))
                request = await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET status = 'waiting',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = NULL,
                        updated_at = now()
                    WHERE conversation_id = %s
                      AND request_id = %s
                      AND status = 'processing'
                      AND lease_token = %s
                      AND lease_expires_at > now()
                    """,
                    (claim.conversation_id, claim.request_id, claim.lease_token),
                )
                if request.rowcount != 1:
                    raise TurnLeaseLost("The work request lease is no longer owned.")
                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_work
                    SET work_state = jsonb_set(
                            work_state,
                            '{pending_question}',
                            to_jsonb(%s::text),
                            true
                        ) || jsonb_build_object(
                            'next_step', NULL,
                            'pending_write_action', %s::jsonb
                        ),
                        updated_at = now()
                    WHERE conversation_id = %s AND request_id = %s
                    """,
                    (
                        display_question,
                        json.dumps(pending_action, ensure_ascii=False) if pending_action else "null",
                        claim.conversation_id,
                        claim.request_id,
                    ),
                )
                next_sequence = int(current["last_sequence"]) + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.messages (
                        id, conversation_id, request_id, sequence,
                        role, message_type, content
                    )
                    VALUES (%s, %s, %s, %s, 'assistant', 'assistant_progress', %s)
                    """,
                    (
                        uuid4(),
                        claim.conversation_id,
                        claim.request_id,
                        next_sequence,
                        display_question,
                    ),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversations
                    SET last_sequence = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (next_sequence, claim.conversation_id),
                )
                await self._enqueue_telegram_work_delivery(
                    connection, claim, display_question
                )
                return next_sequence

    async def fail_work(
        self,
        claim: TurnClaim,
        *,
        error_code: str,
        failure_message: str | None = None,
    ) -> None:
        """Stop a work request while preserving its checkpoints and visible blocker."""
        if claim.lease_token is None:
            return
        safe_error_code = error_code[:64] or "work_failed"
        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation = await connection.execute(
                    """
                    SELECT last_sequence
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id,),
                )
                current = await conversation.fetchone()
                if current is None:
                    raise ConversationNotFound(str(claim.conversation_id))
                cursor = await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET status = 'failed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = %s,
                        updated_at = now()
                    WHERE conversation_id = %s
                      AND request_id = %s
                      AND status = 'processing'
                      AND lease_token = %s
                      AND lease_expires_at > now()
                    """,
                    (safe_error_code, claim.conversation_id, claim.request_id, claim.lease_token),
                )
                if cursor.rowcount != 1:
                    raise TurnLeaseLost("The work request lease is no longer owned.")
                display_failure = (
                    failure_message.strip()
                    if isinstance(failure_message, str) and failure_message.strip()
                    else (
                        "No pude completar este trabajo por un error interno. "
                        "Conservé el progreso confirmado para que podamos reintentarlo."
                    )
                )
                next_sequence = int(current["last_sequence"]) + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.messages (
                        id, conversation_id, request_id, sequence,
                        role, message_type, content
                    )
                    VALUES (%s, %s, %s, %s, 'assistant', 'assistant_progress', %s)
                    """,
                    (
                        uuid4(),
                        claim.conversation_id,
                        claim.request_id,
                        next_sequence,
                        display_failure,
                    ),
                )
                await connection.execute(
                    """
                    UPDATE alice_chat.conversations
                    SET last_sequence = %s, updated_at = now()
                    WHERE id = %s
                    """,
                    (next_sequence, claim.conversation_id),
                )
                await self._enqueue_telegram_work_delivery(
                    connection, claim, display_failure
                )

    async def fail_turn(self, claim: TurnClaim, *, error_code: str) -> None:
        """Mark a failed attempt retryable without removing its user message."""
        if claim.is_replay or claim.lease_token is None:
            return
        safe_error_code = error_code[:64] or "unknown_error"
        async with self._pool.connection() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET status = 'failed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = %s,
                        updated_at = now()
                    WHERE conversation_id = %s
                      AND request_id = %s
                      AND status = 'processing'
                      AND lease_token = %s
                    """,
                    (
                        safe_error_code,
                        claim.conversation_id,
                        claim.request_id,
                        claim.lease_token,
                    ),
                )

    async def claim_expired_work(
        self,
        *,
        limit: int = 10,
        lease_seconds: int = 300,
    ) -> list[RecoveredWorkClaim]:
        """Atomically fence and reclaim expired background work for this process."""
        if not 1 <= limit <= 50 or not 30 <= lease_seconds <= 3600:
            raise ValueError("Invalid recovery batch or lease duration.")
        recovered: list[RecoveredWorkClaim] = []
        async with self._pool.connection() as connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    """
                    WITH candidates AS (
                        SELECT request.conversation_id, request.request_id
                        FROM alice_chat.conversation_requests AS request
                        JOIN alice_chat.conversation_work AS work
                          ON work.conversation_id = request.conversation_id
                         AND work.request_id = request.request_id
                        JOIN alice_chat.messages AS user_message
                          ON user_message.conversation_id = request.conversation_id
                         AND user_message.request_id = request.request_id
                         AND user_message.message_type = 'user'
                        WHERE request.status = 'processing'
                          AND request.lease_expires_at <= now()
                        ORDER BY request.lease_expires_at, request.updated_at
                        LIMIT %s
                        FOR UPDATE OF request SKIP LOCKED
                    ),
                    reclaimed AS (
                        UPDATE alice_chat.conversation_requests AS request
                        SET lease_token = gen_random_uuid(),
                            lease_expires_at = now() + (%s * interval '1 second'),
                            attempt_count = attempt_count + 1,
                            error_code = NULL,
                            updated_at = now()
                        FROM candidates
                        WHERE request.conversation_id = candidates.conversation_id
                          AND request.request_id = candidates.request_id
                          AND request.status = 'processing'
                          AND request.lease_expires_at <= now()
                        RETURNING request.conversation_id, request.request_id,
                                  request.lease_token
                    )
                    SELECT
                        reclaimed.conversation_id,
                        reclaimed.request_id,
                        reclaimed.lease_token,
                        user_message.sequence AS user_sequence,
                        user_message.content AS user_content,
                        work.objective,
                        conversation.source
                    FROM reclaimed
                    JOIN alice_chat.messages AS user_message
                      ON user_message.conversation_id = reclaimed.conversation_id
                     AND user_message.request_id = reclaimed.request_id
                     AND user_message.message_type = 'user'
                    JOIN alice_chat.conversation_work AS work
                      ON work.conversation_id = reclaimed.conversation_id
                     AND work.request_id = reclaimed.request_id
                    JOIN alice_chat.conversations AS conversation
                      ON conversation.id = reclaimed.conversation_id
                    ORDER BY user_message.sequence
                    """,
                    (limit, lease_seconds),
                )
                rows = await cursor.fetchall()
                for row in rows:
                    recovered.append(
                        RecoveredWorkClaim(
                            claim=TurnClaim(
                                conversation_id=row["conversation_id"],
                                request_id=row["request_id"],
                                lease_token=row["lease_token"],
                                user_sequence=int(row["user_sequence"]),
                            ),
                            objective=row["objective"],
                            user_content=row["user_content"],
                            source=row["source"],
                        )
                    )
        return recovered

    async def count_active_work(self) -> int:
        """Count globally active or waiting work rows."""
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT count(*) AS active_count
                FROM alice_chat.conversation_requests AS request
                JOIN alice_chat.conversation_work AS work
                  ON work.conversation_id = request.conversation_id
                 AND work.request_id = request.request_id
                WHERE request.status = 'waiting'
                   OR (
                       request.status = 'processing'
                       AND request.lease_expires_at > now()
                   )
                """
            )
            row = await cursor.fetchone()
        return int(row["active_count"]) if row else 0

    async def recent_conversation_work(
        self, conversation_id: UUID, *, limit: int = 3
    ) -> list[dict[str, object]]:
        """Return recent work context for one conversation, including recent completions."""
        if not 1 <= limit <= 3:
            raise ValueError("Conversation work context limit must be between 1 and 3.")
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT work.request_id, work.objective, work.work_state,
                       request.status, work.updated_at
                FROM alice_chat.conversation_work AS work
                JOIN alice_chat.conversation_requests AS request
                  ON request.conversation_id = work.conversation_id
                 AND request.request_id = work.request_id
                WHERE work.conversation_id = %s
                  AND (
                      request.status IN ('processing', 'waiting', 'completed')
                      OR (
                          request.status = 'failed'
                          AND work.work_state->>'orchestrator' = 'langgraph'
                      )
                  )
                  AND (
                      request.status <> 'processing'
                      OR request.lease_expires_at > now()
                  )
                  AND work.updated_at > now() - interval '7 days'
                ORDER BY
                    CASE WHEN request.status IN ('processing', 'waiting', 'failed') THEN 0 ELSE 1 END,
                    work.updated_at DESC
                LIMIT %s
                """,
                (conversation_id, limit),
            )
            rows = await cursor.fetchall()
        return [
            {
                "request_id": str(row["request_id"]),
                "objective": row["objective"],
                "work_state": row["work_state"],
                "status": row["status"],
                "updated_at": row["updated_at"].isoformat(),
            }
            for row in rows
        ]

    async def list_active_work(self, *, limit: int = 10) -> list[dict[str, object]]:
        """List active and waiting work across Alice's shared conversations."""
        if not 1 <= limit <= 50:
            raise ValueError("Active work limit must be between 1 and 50.")
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT
                    work.conversation_id,
                    work.request_id,
                    work.objective,
                    work.work_state,
                    request.status,
                    (request.status = 'processing' AND request.lease_expires_at > now())
                        AS lease_active,
                    conversation.source,
                    work.updated_at
                FROM alice_chat.conversation_work AS work
                JOIN alice_chat.conversation_requests AS request
                  ON request.conversation_id = work.conversation_id
                 AND request.request_id = work.request_id
                JOIN alice_chat.conversations AS conversation
                  ON conversation.id = work.conversation_id
                WHERE request.status IN ('processing', 'waiting')
                ORDER BY work.updated_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = await cursor.fetchall()
        return [
            {
                "conversation_id": str(row["conversation_id"]),
                "request_id": str(row["request_id"]),
                "objective": row["objective"],
                "work_state": row["work_state"],
                "status": row["status"],
                "lease_active": row["lease_active"],
                "source": row["source"],
                "updated_at": row["updated_at"].isoformat(),
            }
            for row in rows
        ]

    async def ensure_conversation(
        self,
        conversation_id: UUID,
        *,
        source: str,
    ) -> None:
        """Create a persistent conversation identity if it does not exist."""
        if not 1 <= len(source) <= 64:
            raise ValueError("Conversation source must contain 1–64 characters.")
        async with self._pool.connection() as connection:
            await connection.execute(
                """
                INSERT INTO alice_chat.conversations (id, source)
                VALUES (%s, %s)
                ON CONFLICT (id) DO NOTHING
                """,
                (conversation_id, source),
            )

    async def claim_telegram_work_delivery(
        self,
        *,
        lease_seconds: int = 90,
    ) -> dict[str, object] | None:
        """Claim one pending or expired Telegram delivery with a fresh lease token."""
        if not 30 <= lease_seconds <= 600:
            raise ValueError("Telegram delivery lease must be between 30 and 600 seconds.")
        lease_token = uuid4()
        async with self._pool.connection() as connection:
            async with connection.transaction():
                cursor = await connection.execute(
                    """
                    WITH candidate AS (
                        SELECT id
                        FROM alice_chat.telegram_work_outbox
                        WHERE (
                            status = 'pending' AND available_at <= now()
                        ) OR (
                            status = 'delivering' AND lease_expires_at <= now()
                        )
                        ORDER BY created_at
                        LIMIT 1
                        FOR UPDATE SKIP LOCKED
                    )
                    UPDATE alice_chat.telegram_work_outbox AS outbox
                    SET status = 'delivering',
                        attempts = attempts + 1,
                        lease_token = %s,
                        lease_expires_at = now() + (%s * interval '1 second'),
                        updated_at = now()
                    FROM candidate
                    WHERE outbox.id = candidate.id
                    RETURNING outbox.id, outbox.chat_id, outbox.content,
                              outbox.lease_token
                    """,
                    (lease_token, lease_seconds),
                )
                row = await cursor.fetchone()
        if row is None:
            return None
        return {
            "id": str(row["id"]),
            "chat_id": int(row["chat_id"]),
            "content": row["content"],
            "lease_token": str(row["lease_token"]),
        }

    async def complete_telegram_work_delivery(
        self,
        delivery_id: UUID,
        lease_token: UUID,
    ) -> None:
        """Mark an outbox item delivered only while holding its current lease."""
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE alice_chat.telegram_work_outbox
                SET status = 'delivered',
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    delivered_at = now(),
                    last_error = NULL,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'delivering'
                  AND lease_token = %s
                  AND lease_expires_at > now()
                """,
                (delivery_id, lease_token),
            )
        if cursor.rowcount != 1:
            raise ConversationStoreError("Telegram delivery lease was lost before acknowledgement.")

    async def retry_telegram_work_delivery(
        self,
        delivery_id: UUID,
        lease_token: UUID,
        *,
        error_code: str,
        retry_seconds: int = 30,
    ) -> None:
        """Release a failed delivery for a later retry without losing its payload."""
        if not 5 <= retry_seconds <= 3600:
            raise ValueError("Telegram delivery retry delay must be between 5 and 3600 seconds.")
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                UPDATE alice_chat.telegram_work_outbox
                SET status = 'pending',
                    lease_token = NULL,
                    lease_expires_at = NULL,
                    available_at = now() + (%s * interval '1 second'),
                    last_error = %s,
                    updated_at = now()
                WHERE id = %s
                  AND status = 'delivering'
                  AND lease_token = %s
                """,
                (retry_seconds, error_code[:64] or "telegram_delivery_error", delivery_id, lease_token),
            )
        if cursor.rowcount != 1:
            raise ConversationStoreError("Telegram delivery lease was lost before retry scheduling.")

    async def get_telegram_offset(self) -> int:
        """Read or initialize the durable next-update offset for Telegram."""
        async with self._pool.connection() as connection:
            # A full state reset intentionally removes this singleton row. Start
            # from offset zero so Telegram can deliver any still-pending updates.
            await connection.execute(
                """
                INSERT INTO alice_chat.telegram_state (singleton, next_update_offset)
                VALUES (1, 0)
                ON CONFLICT (singleton) DO NOTHING
                """
            )
            cursor = await connection.execute(
                """
                SELECT next_update_offset
                FROM alice_chat.telegram_state
                WHERE singleton = 1
                """
            )
            row = await cursor.fetchone()
        if row is None:
            raise ConversationStoreError("Telegram polling state could not be initialized.")
        return int(row["next_update_offset"])

    async def set_telegram_offset(self, next_update_offset: int) -> None:
        """Advance Telegram's durable offset monotonically."""
        if next_update_offset < 0:
            raise ValueError("Telegram update offset cannot be negative.")
        async with self._pool.connection() as connection:
            await connection.execute(
                """
                INSERT INTO alice_chat.telegram_state (
                    singleton, next_update_offset
                )
                VALUES (1, %s)
                ON CONFLICT (singleton) DO UPDATE
                SET next_update_offset = GREATEST(
                        alice_chat.telegram_state.next_update_offset,
                        EXCLUDED.next_update_offset
                    ),
                    updated_at = now()
                """,
                (next_update_offset,),
            )

    async def list_conversations(self, *, limit: int = 100) -> list[dict[str, object]]:
        """Return recent non-empty conversations with a short transcript preview."""
        if not 1 <= limit <= 200:
            raise ValueError("Conversation list limit must be between 1 and 200.")
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT
                    c.id,
                    c.created_at,
                    c.updated_at,
                    c.last_sequence,
                    COALESCE(
                        NULLIF(c.title, ''),
                        first_message.content,
                        'Conversación nueva'
                    ) AS title,
                    latest_message.content AS preview,
                    latest_message.created_at AS latest_at
                FROM alice_chat.conversations AS c
                JOIN LATERAL (
                    SELECT content
                    FROM alice_chat.messages
                    WHERE conversation_id = c.id AND role = 'user'
                    ORDER BY sequence ASC
                    LIMIT 1
                ) AS first_message ON TRUE
                JOIN LATERAL (
                    SELECT content, created_at
                    FROM alice_chat.messages
                    WHERE conversation_id = c.id
                    ORDER BY sequence DESC
                    LIMIT 1
                ) AS latest_message ON TRUE
                WHERE c.last_sequence > 0
                ORDER BY latest_message.created_at DESC, c.id DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = await cursor.fetchall()
        return [
            {
                "conversation_id": str(row["id"]),
                "title": str(row["title"])[:80],
                "preview": str(row["preview"])[:160],
                "created_at": row["created_at"].isoformat(),
                "updated_at": row["updated_at"].isoformat(),
                "latest_at": row["latest_at"].isoformat(),
                "message_count": int(row["last_sequence"]),
            }
            for row in rows
        ]

    async def transcript_page(
        self,
        conversation_id: UUID,
        *,
        after_sequence: int = 0,
        limit: int = 100,
    ) -> tuple[list[StoredMessage], bool]:
        """Read an ascending, cursor-paginated page of the canonical transcript."""
        if after_sequence < 0 or not 1 <= limit <= 200:
            raise ValueError("Invalid transcript page range.")
        async with self._pool.connection() as connection:
            exists = await connection.execute(
                "SELECT 1 FROM alice_chat.conversations WHERE id = %s",
                (conversation_id,),
            )
            if await exists.fetchone() is None:
                raise ConversationNotFound(str(conversation_id))
            cursor = await connection.execute(
                """
                SELECT m.sequence, m.role, m.message_type, m.content, m.created_at,
                       m.request_id, r.status AS request_status,
                       (r.status = 'processing' AND r.lease_expires_at > now())
                           AS request_lease_active,
                       EXISTS (
                           SELECT 1 FROM alice_chat.conversation_work AS work
                           WHERE work.conversation_id = m.conversation_id
                             AND work.request_id = m.request_id
                       ) AS request_has_work
                FROM alice_chat.messages AS m
                LEFT JOIN alice_chat.conversation_requests AS r
                  ON r.conversation_id = m.conversation_id
                 AND r.request_id = m.request_id
                WHERE m.conversation_id = %s AND m.sequence > %s
                ORDER BY m.sequence ASC
                LIMIT %s
                """,
                (conversation_id, after_sequence, limit + 1),
            )
            rows = await cursor.fetchall()
        has_more = len(rows) > limit
        page = rows[:limit]
        return (
            [
                StoredMessage(
                    sequence=row["sequence"],
                    role=row["role"],
                    content=row["content"],
                    created_at=row["created_at"],
                    request_id=row["request_id"],
                    request_status=row["request_status"],
                    request_lease_active=row["request_lease_active"],
                    request_has_work=bool(row["request_has_work"]),
                    message_type=row["message_type"],
                )
                for row in page
            ],
            has_more,
        )

    async def recent_messages(
        self,
        conversation_id: UUID,
        *,
        after_sequence: int = 0,
        limit: int = 40,
    ) -> list[StoredMessage]:
        """Return recent complete requests, never a message-truncated turn window."""
        if after_sequence < 0 or not 1 <= limit <= 200:
            raise ValueError("Invalid transcript range.")
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                WITH eligible_messages AS (
                    SELECT message.sequence, message.role, message.message_type,
                           message.content, message.created_at, message.request_id,
                           request.status AS request_status
                    FROM alice_chat.messages AS message
                    JOIN alice_chat.conversation_requests AS request
                      ON request.conversation_id = message.conversation_id
                     AND request.request_id = message.request_id
                    WHERE message.conversation_id = %s
                      AND message.sequence > %s
                      AND message.message_type <> 'assistant_progress'
                      AND (
                          request.status = 'completed'
                          OR (request.status = 'processing' AND message.role = 'user')
                      )
                ),
                recent_requests AS (
                    SELECT request_id, max(sequence) AS last_sequence
                    FROM eligible_messages
                    GROUP BY request_id
                    ORDER BY last_sequence DESC
                    LIMIT %s
                )
                SELECT message.sequence, message.role, message.message_type,
                       message.content, message.created_at, message.request_id,
                       message.request_status
                FROM eligible_messages AS message
                JOIN recent_requests AS recent USING (request_id)
                ORDER BY message.sequence ASC
                """,
                (conversation_id, after_sequence, limit),
            )
            rows = await cursor.fetchall()
        return [
            StoredMessage(
                sequence=row["sequence"],
                role=row["role"],
                content=row["content"],
                created_at=row["created_at"],
                request_id=row["request_id"],
                request_status=row["request_status"],
                message_type=row["message_type"],
            )
            for row in rows
        ]

    async def _lock_conversation(
        self,
        connection: AsyncConnection,
        *,
        conversation_id: UUID,
        action: ConversationAction,
        source: str,
    ) -> tuple[dict[str, object], bool]:
        if action == "create":
            cursor = await connection.execute(
                """
                INSERT INTO alice_chat.conversations (id, source)
                VALUES (%s, %s)
                ON CONFLICT (id) DO NOTHING
                RETURNING id, last_sequence
                """,
                (conversation_id, source),
            )
            row = await cursor.fetchone()
            if row is not None:
                return row, True
            cursor = await connection.execute(
                "SELECT id, last_sequence FROM alice_chat.conversations WHERE id = %s FOR UPDATE",
                (conversation_id,),
            )
            existing = await cursor.fetchone()
            if existing is None:
                raise ConversationStoreError("Conversation create collision could not be resolved.")
            return existing, False

        cursor = await connection.execute(
            """
            SELECT id, last_sequence
            FROM alice_chat.conversations
            WHERE id = %s
            FOR UPDATE
            """,
            (conversation_id,),
        )
        row = await cursor.fetchone()
        if row is None:
            raise ConversationNotFound(str(conversation_id))
        return row, False

    @staticmethod
    async def _get_request(
        connection: AsyncConnection,
        *,
        conversation_id: UUID,
        request_id: UUID,
    ) -> dict[str, object] | None:
        cursor = await connection.execute(
            """
            SELECT payload_sha256, status, resumes_request_id,
                   (lease_expires_at > now()) AS lease_active
            FROM alice_chat.conversation_requests
            WHERE conversation_id = %s AND request_id = %s
            FOR UPDATE
            """,
            (conversation_id, request_id),
        )
        return await cursor.fetchone()

    @staticmethod
    async def _user_sequence(
        connection: AsyncConnection,
        conversation_id: UUID,
        request_id: UUID,
    ) -> int:
        cursor = await connection.execute(
            """
            SELECT sequence
            FROM alice_chat.messages
            WHERE conversation_id = %s
              AND request_id = %s
              AND role = 'user'
            """,
            (conversation_id, request_id),
        )
        row = await cursor.fetchone()
        if row is None:
            raise ConversationStoreError("Request has no persisted user message.")
        return int(row["sequence"])

    async def search_messages(
        self,
        query: str,
        *,
        conversation_id: UUID | None = None,
        before_sequence: int | None = None,
        exclude_conversation_id: UUID | None = None,
        limit: int = 5,
    ) -> list[dict[str, object]]:
        """Search transcript messages with PostgreSQL FTS.

        A null conversation_id deliberately searches across all conversations.
        Callers must make that scope choice explicitly; this method never
        expands a current-conversation search on its own.
        """
        normalized = normalize_search_query(query, limit)

        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                WITH search AS (
                    SELECT plainto_tsquery('simple', %s) AS terms
                )
                SELECT
                    m.conversation_id,
                    c.title AS conversation_title,
                    m.sequence,
                    m.role,
                    m.content,
                    m.created_at,
                    ts_rank_cd(m.search_vector, search.terms) AS rank,
                    ts_headline(
                        'simple',
                        m.content,
                        search.terms,
                        'MaxFragments=2,MaxWords=32,MinWords=12,ShortWord=2'
                    ) AS excerpt
                FROM alice_chat.messages AS m
                JOIN alice_chat.conversations AS c
                  ON c.id = m.conversation_id
                CROSS JOIN search
                WHERE m.search_vector @@ search.terms
                  AND (%s::uuid IS NULL OR m.conversation_id = %s::uuid)
                  AND (%s::bigint IS NULL OR m.sequence < %s::bigint)
                  AND (%s::uuid IS NULL OR m.conversation_id <> %s::uuid)
                  AND m.message_type <> 'assistant_progress'
                ORDER BY rank DESC, m.created_at DESC, m.sequence DESC
                LIMIT %s
                """,
                (normalized, conversation_id, conversation_id, before_sequence, before_sequence, exclude_conversation_id, exclude_conversation_id, limit),
            )
            rows = await cursor.fetchall()

        return [
            {
                "conversation_id": str(row["conversation_id"]),
                "conversation_title": row["conversation_title"],
                "sequence": int(row["sequence"]),
                "role": row["role"],
                "content": row["content"][:2000],
                "excerpt": row["excerpt"],
                "created_at": row["created_at"].isoformat(),
                "rank": float(row["rank"]),
            }
            for row in rows
        ]

    async def latest_summary(self, conversation_id: UUID) -> SummaryVersion | None:
        """Return the newest immutable summary version, if one exists."""
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT version, covers_through_sequence, content
                FROM alice_chat.conversation_summaries
                WHERE conversation_id = %s
                ORDER BY version DESC
                LIMIT 1
                """,
                (conversation_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        return SummaryVersion(
            conversation_id=conversation_id,
            version=int(row["version"]),
            covers_through_sequence=int(row["covers_through_sequence"]),
            content=row["content"],
        )

    async def messages_after(
        self,
        conversation_id: UUID,
        *,
        after_sequence: int = 0,
        limit: int = 500,
    ) -> list[StoredMessage]:
        """Read a bounded immutable transcript delta after a summary coverage point."""
        if after_sequence < 0 or not 1 <= limit <= 5000:
            raise ValueError("Invalid transcript delta range.")
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT message.sequence, message.role, message.message_type,
                       message.content, message.created_at, message.request_id
                FROM alice_chat.messages AS message
                JOIN alice_chat.conversation_requests AS request
                  ON request.conversation_id = message.conversation_id
                 AND request.request_id = message.request_id
                WHERE message.conversation_id = %s
                  AND message.sequence > %s
                  AND message.message_type <> 'assistant_progress'
                  AND request.status = 'completed'
                ORDER BY message.sequence ASC
                LIMIT %s
                """,
                (conversation_id, after_sequence, limit),
            )
            rows = await cursor.fetchall()
        return [
            StoredMessage(
                sequence=int(row["sequence"]),
                role=row["role"],
                content=row["content"],
                created_at=row["created_at"],
                request_id=row["request_id"],
                message_type=row["message_type"],
            )
            for row in rows
        ]

    async def enqueue_summary_job(
        self,
        conversation_id: UUID,
        *,
        through_sequence: int,
    ) -> bool:
        """Durably enqueue one incremental range without overlapping active work."""
        if through_sequence < 1:
            raise ValueError("through_sequence must be positive.")
        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation_cursor = await connection.execute(
                    """
                    SELECT id
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (conversation_id,),
                )
                if await conversation_cursor.fetchone() is None:
                    raise ConversationNotFound(str(conversation_id))

                summary_cursor = await connection.execute(
                    """
                    SELECT version, covers_through_sequence
                    FROM alice_chat.conversation_summaries
                    WHERE conversation_id = %s
                    ORDER BY version DESC
                    LIMIT 1
                    """,
                    (conversation_id,),
                )
                summary = await summary_cursor.fetchone()
                base_version = int(summary["version"]) if summary else None
                covered = int(summary["covers_through_sequence"]) if summary else 0
                from_sequence = covered + 1
                if through_sequence <= covered:
                    return False

                boundary_cursor = await connection.execute(
                    """
                    SELECT role, message_type
                    FROM alice_chat.messages
                    WHERE conversation_id = %s AND sequence = %s
                    """,
                    (conversation_id, through_sequence),
                )
                boundary = await boundary_cursor.fetchone()
                if boundary is None or boundary["message_type"] != "assistant_final":
                    raise ConversationStoreError(
                        "A summary range must end at a persisted assistant message."
                    )

                active_cursor = await connection.execute(
                    """
                    SELECT id
                    FROM alice_chat.summary_jobs
                    WHERE conversation_id = %s
                      AND status IN ('pending', 'running')
                    LIMIT 1
                    """,
                    (conversation_id,),
                )
                if await active_cursor.fetchone() is not None:
                    return False

                existing_cursor = await connection.execute(
                    """
                    SELECT id, status
                    FROM alice_chat.summary_jobs
                    WHERE conversation_id = %s
                      AND from_sequence = %s
                      AND through_sequence = %s
                    FOR UPDATE
                    """,
                    (conversation_id, from_sequence, through_sequence),
                )
                existing = await existing_cursor.fetchone()
                if existing is not None and existing["status"] == "completed":
                    return False

                await connection.execute(
                    """
                    UPDATE alice_chat.summary_jobs
                    SET status = 'failed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = 'superseded',
                        updated_at = now()
                    WHERE conversation_id = %s
                      AND status = 'failed'
                      AND (%s::uuid IS NULL OR id <> %s)
                    """,
                    (
                        conversation_id,
                        existing["id"] if existing is not None else None,
                        existing["id"] if existing is not None else None,
                    ),
                )
                if existing is not None:
                    await connection.execute(
                        """
                        UPDATE alice_chat.summary_jobs
                        SET base_summary_version = %s,
                            status = 'pending',
                            lease_token = NULL,
                            lease_expires_at = NULL,
                            error_code = NULL,
                            completed_at = NULL,
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (base_version, existing["id"]),
                    )
                    return True

                await connection.execute(
                    """
                    INSERT INTO alice_chat.summary_jobs (
                        id, conversation_id, base_summary_version,
                        from_sequence, through_sequence, status
                    )
                    VALUES (%s, %s, %s, %s, %s, 'pending')
                    """,
                    (
                        uuid4(),
                        conversation_id,
                        base_version,
                        from_sequence,
                        through_sequence,
                    ),
                )
                return True

    async def pending_summary_job_ids(
        self, *, limit: int = 10, max_attempts: int = 3
    ) -> list[UUID]:
        """Return retryable candidates; exhausted jobs stay inspectable but dormant."""
        if not 1 <= limit <= 100 or not 1 <= max_attempts <= 10:
            raise ValueError("Invalid summary candidate limit or retry budget.")
        async with self._pool.connection() as connection:
            async with connection.transaction():
                # Expired final leases must not occupy the active-job constraint.
                await connection.execute(
                    """
                    UPDATE alice_chat.summary_jobs
                    SET status = 'failed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = 'summary_retry_exhausted',
                        updated_at = now()
                    WHERE status = 'running'
                      AND lease_expires_at <= now()
                      AND attempt_count >= %s
                    """,
                    (max_attempts,),
                )
                cursor = await connection.execute(
                    """
                    SELECT id
                    FROM alice_chat.summary_jobs
                    WHERE status = 'pending'
                       OR (
                            status = 'failed'
                            AND attempt_count < %s
                            AND (error_code IS NULL OR error_code NOT IN (
                                'stale_summary_base', 'invalid_summary_range',
                                'superseded', 'summary_retry_exhausted'
                            ))
                            AND NOT EXISTS (
                                SELECT 1
                                FROM alice_chat.summary_jobs AS active_job
                                WHERE active_job.conversation_id = summary_jobs.conversation_id
                                  AND active_job.id <> summary_jobs.id
                                  AND active_job.status IN ('pending', 'running')
                            )
                            AND updated_at <= now() - make_interval(
                                secs => LEAST(300, power(2, LEAST(attempt_count, 8))::integer)
                            )
                        )
                       OR (
                            status = 'running'
                            AND lease_expires_at <= now()
                            AND attempt_count < %s
                        )
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (max_attempts, max_attempts, limit),
                )
                rows = await cursor.fetchall()
        return [row["id"] for row in rows]

    async def claim_summary_job(
        self,
        job_id: UUID,
        *,
        lease_seconds: int = 300,
    ) -> SummaryJobClaim | None:
        """Acquire a durable summary job after locking conversation then job."""
        if not 30 <= lease_seconds <= 3600:
            raise ValueError("Summary lease must be between 30 and 3600 seconds.")
        try:
            async with self._pool.connection() as connection:
                async with connection.transaction():
                    lookup = await connection.execute(
                        "SELECT conversation_id FROM alice_chat.summary_jobs WHERE id = %s",
                        (job_id,),
                    )
                    reference = await lookup.fetchone()
                    if reference is None:
                        return None
                    conversation_id = reference["conversation_id"]
    
                    conversation_cursor = await connection.execute(
                        """
                        SELECT id
                        FROM alice_chat.conversations
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (conversation_id,),
                    )
                    if await conversation_cursor.fetchone() is None:
                        raise ConversationNotFound(str(conversation_id))
    
                    job_cursor = await connection.execute(
                        """
                        SELECT id, conversation_id, base_summary_version,
                               from_sequence, through_sequence, status,
                               lease_token, (lease_expires_at > now()) AS lease_active
                        FROM alice_chat.summary_jobs
                        WHERE id = %s
                        FOR UPDATE
                        """,
                        (job_id,),
                    )
                    job = await job_cursor.fetchone()
                    if job is None or job["status"] == "completed":
                        return None
                    if job["status"] == "running" and job["lease_active"]:
                        return None
    
                    active_cursor = await connection.execute(
                        """
                        SELECT id
                        FROM alice_chat.summary_jobs
                        WHERE conversation_id = %s
                          AND id <> %s
                          AND status IN ('pending', 'running')
                        LIMIT 1
                        """,
                        (conversation_id, job_id),
                    )
                    if await active_cursor.fetchone() is not None:
                        await connection.execute(
                            """
                            UPDATE alice_chat.summary_jobs
                            SET status = 'failed',
                                lease_token = NULL,
                                lease_expires_at = NULL,
                                error_code = 'superseded',
                                updated_at = now()
                            WHERE id = %s
                            """,
                            (job_id,),
                        )
                        return None
    
                    summary_cursor = await connection.execute(
                        """
                        SELECT version, covers_through_sequence, content
                        FROM alice_chat.conversation_summaries
                        WHERE conversation_id = %s
                        ORDER BY version DESC
                        LIMIT 1
                        """,
                        (conversation_id,),
                    )
                    summary = await summary_cursor.fetchone()
                    current_version = int(summary["version"]) if summary else None
                    current_coverage = int(summary["covers_through_sequence"]) if summary else 0
                    if (
                        job["base_summary_version"] != current_version
                        or int(job["from_sequence"]) != current_coverage + 1
                    ):
                        await connection.execute(
                            """
                            UPDATE alice_chat.summary_jobs
                            SET status = 'failed',
                                lease_token = NULL,
                                lease_expires_at = NULL,
                                error_code = 'stale_summary_base',
                                updated_at = now()
                            WHERE id = %s
                            """,
                            (job_id,),
                        )
                        return None
    
                    messages_cursor = await connection.execute(
                        """
                        SELECT message.sequence, message.request_id, message.role,
                               message.message_type, message.content, message.created_at
                        FROM alice_chat.messages AS message
                        JOIN alice_chat.conversation_requests AS request
                          ON request.conversation_id = message.conversation_id
                         AND request.request_id = message.request_id
                        WHERE message.conversation_id = %s
                          AND message.sequence BETWEEN %s AND %s
                          AND message.message_type <> 'assistant_progress'
                          AND request.status = 'completed'
                        ORDER BY message.sequence ASC
                        """,
                        (conversation_id, job["from_sequence"], job["through_sequence"]),
                    )
                    rows = await messages_cursor.fetchall()
                    expected_cursor = await connection.execute(
                        """
                        SELECT count(*) AS message_count
                        FROM alice_chat.messages AS message
                        JOIN alice_chat.conversation_requests AS request
                          ON request.conversation_id = message.conversation_id
                         AND request.request_id = message.request_id
                        WHERE message.conversation_id = %s
                          AND message.sequence BETWEEN %s AND %s
                          AND message.message_type <> 'assistant_progress'
                          AND request.status = 'completed'
                        """,
                        (conversation_id, job["from_sequence"], job["through_sequence"]),
                    )
                    expected_count = int((await expected_cursor.fetchone())["message_count"])
                    grouped_roles: dict[UUID, set[str]] = {}
                    for message in rows:
                        grouped_roles.setdefault(message["request_id"], set()).add(
                            message["role"]
                        )
                    if (
                        len(rows) != expected_count
                        or not rows
                        or rows[-1]["role"] != "assistant"
                        or any(roles != {"user", "assistant"} for roles in grouped_roles.values())
                    ):
                        await connection.execute(
                            """
                            UPDATE alice_chat.summary_jobs
                            SET status = 'failed',
                                lease_token = NULL,
                                lease_expires_at = NULL,
                                error_code = 'invalid_summary_range',
                                updated_at = now()
                            WHERE id = %s
                            """,
                            (job_id,),
                        )
                        return None
    
                    lease_token = uuid4()
                    await connection.execute(
                        """
                        UPDATE alice_chat.summary_jobs
                        SET status = 'running',
                            attempt_count = attempt_count + 1,
                            lease_token = %s,
                            lease_expires_at = now() + (%s * interval '1 second'),
                            error_code = NULL,
                            completed_at = NULL,
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (lease_token, lease_seconds, job_id),
                    )
                    stored_messages = tuple(
                        StoredMessage(
                            sequence=int(row["sequence"]),
                            role=row["role"],
                            content=row["content"],
                            created_at=row["created_at"],
                            request_id=row["request_id"],
                            message_type=row["message_type"],
                        )
                        for row in rows
                    )
                    return SummaryJobClaim(
                        id=job_id,
                        conversation_id=conversation_id,
                        base_summary_version=current_version,
                        base_covers_through=current_coverage,
                        base_summary=summary["content"] if summary else None,
                        from_sequence=int(job["from_sequence"]),
                        through_sequence=int(job["through_sequence"]),
                        lease_token=lease_token,
                        messages=stored_messages,
                    )
        except UniqueViolation:
            logger.warning("Alice summary job claim conflicted with an active job.")
            async with self._pool.connection() as connection:
                async with connection.transaction():
                    await connection.execute(
                        """
                        UPDATE alice_chat.summary_jobs
                        SET status = 'failed',
                            lease_token = NULL,
                            lease_expires_at = NULL,
                            error_code = 'superseded',
                            updated_at = now()
                        WHERE id = %s
                        """,
                        (job_id,),
                    )
            return None

    async def complete_summary_job(self, claim: SummaryJobClaim, content: str) -> int:
        """Atomically append a new summary version and complete its durable job."""
        if not content.strip():
            raise ValueError("Summary content must not be empty.")
        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation_cursor = await connection.execute(
                    """
                    SELECT id
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (claim.conversation_id,),
                )
                if await conversation_cursor.fetchone() is None:
                    raise ConversationNotFound(str(claim.conversation_id))

                job_cursor = await connection.execute(
                    """
                    SELECT status, lease_token,
                           (lease_expires_at > now()) AS lease_active
                    FROM alice_chat.summary_jobs
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (claim.id,),
                )
                job = await job_cursor.fetchone()
                if (
                    job is None
                    or job["status"] != "running"
                    or job["lease_token"] != claim.lease_token
                    or not job["lease_active"]
                ):
                    raise TurnLeaseLost("The summary processing lease is no longer owned.")

                latest_cursor = await connection.execute(
                    """
                    SELECT version, covers_through_sequence
                    FROM alice_chat.conversation_summaries
                    WHERE conversation_id = %s
                    ORDER BY version DESC
                    LIMIT 1
                    """,
                    (claim.conversation_id,),
                )
                latest = await latest_cursor.fetchone()
                current_version = int(latest["version"]) if latest else None
                current_coverage = int(latest["covers_through_sequence"]) if latest else 0
                if (
                    current_version != claim.base_summary_version
                    or current_coverage != claim.base_covers_through
                    or claim.from_sequence != current_coverage + 1
                ):
                    raise ConversationStoreError("Summary base changed before commit.")

                new_version = (current_version or 0) + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.conversation_summaries (
                        conversation_id, version, covers_through_sequence,
                        previous_version, content
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        claim.conversation_id,
                        new_version,
                        claim.through_sequence,
                        current_version,
                        content.strip(),
                    ),
                )
                updated = await connection.execute(
                    """
                    UPDATE alice_chat.summary_jobs
                    SET status = 'completed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = NULL,
                        completed_at = now(),
                        updated_at = now()
                    WHERE id = %s
                      AND status = 'running'
                      AND lease_token = %s
                    """,
                    (claim.id, claim.lease_token),
                )
                if updated.rowcount != 1:
                    raise TurnLeaseLost("The summary lease changed during completion.")
                return new_version

    async def compact_summary_version(
        self,
        summary: SummaryVersion,
        content: str,
    ) -> int:
        """Append a compacted version without changing transcript coverage."""
        if not content.strip():
            raise ValueError("Compacted summary content must not be empty.")
        async with self._pool.connection() as connection:
            async with connection.transaction():
                conversation_cursor = await connection.execute(
                    """
                    SELECT id
                    FROM alice_chat.conversations
                    WHERE id = %s
                    FOR UPDATE
                    """,
                    (summary.conversation_id,),
                )
                if await conversation_cursor.fetchone() is None:
                    raise ConversationNotFound(str(summary.conversation_id))

                latest_cursor = await connection.execute(
                    """
                    SELECT version, covers_through_sequence
                    FROM alice_chat.conversation_summaries
                    WHERE conversation_id = %s
                    ORDER BY version DESC
                    LIMIT 1
                    """,
                    (summary.conversation_id,),
                )
                latest = await latest_cursor.fetchone()
                if (
                    latest is None
                    or int(latest["version"]) != summary.version
                    or int(latest["covers_through_sequence"])
                    != summary.covers_through_sequence
                ):
                    raise ConversationStoreError(
                        "Summary changed while its compacted version was being generated."
                    )

                new_version = summary.version + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.conversation_summaries (
                        conversation_id, version, covers_through_sequence,
                        previous_version, content
                    )
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        summary.conversation_id,
                        new_version,
                        summary.covers_through_sequence,
                        summary.version,
                        content.strip(),
                    ),
                )
                return new_version

    async def fail_summary_job(
        self,
        claim: SummaryJobClaim,
        *,
        error_code: str,
        max_attempts: int = 3,
    ) -> None:
        """Release a failed attempt, suspending it permanently at its retry limit."""
        if not 1 <= max_attempts <= 10:
            raise ValueError("Summary retry limit must be between 1 and 10.")
        safe_error_code = error_code[:64] or "summary_error"
        async with self._pool.connection() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    UPDATE alice_chat.summary_jobs
                    SET status = 'failed',
                        lease_token = NULL,
                        lease_expires_at = NULL,
                        error_code = CASE
                            WHEN attempt_count >= %s THEN 'summary_retry_exhausted'
                            ELSE %s
                        END,
                        updated_at = now()
                    WHERE id = %s
                      AND status = 'running'
                      AND lease_token = %s
                    """,
                    (max_attempts, safe_error_code, claim.id, claim.lease_token),
                )

