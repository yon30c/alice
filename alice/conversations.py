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
from typing import Literal
from uuid import UUID, uuid4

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
    """Raised when the current request no longer owns its processing lease."""


@dataclass(frozen=True, slots=True)
class TurnClaim:
    conversation_id: UUID
    request_id: UUID
    lease_token: UUID | None
    user_sequence: int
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
    message_type: Literal["user", "assistant_progress", "assistant_final"] = "user"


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
        try:
            async with self._pool.connection() as connection:
                for table in (
                    "conversations",
                    "conversation_requests",
                    "messages",
                ):
                    await connection.execute(
                        f"SELECT 1 FROM alice_chat.{table} LIMIT 0"
                    )
                await connection.execute(
                    "SELECT message_type FROM alice_chat.messages LIMIT 0"
                )
                await connection.execute(
                    "SELECT next_update_offset FROM alice_chat.telegram_state LIMIT 0"
                )
                await connection.execute(
                    "SELECT checkpoint_id FROM alice_context.checkpoints LIMIT 0"
                )
                await connection.execute(
                    "SELECT conversation_id FROM alice_context.checkpoint_heads LIMIT 0"
                )
                cursor = await connection.execute(
                    """
                    SELECT
                        to_regclass('alice_chat.conversation_summaries') IS NULL AS no_summaries,
                        to_regclass('alice_chat.summary_jobs') IS NULL AS no_summary_jobs,
                        to_regclass('alice_chat.conversation_work') IS NULL AS no_work_state,
                        to_regclass('alice_chat.telegram_work_outbox') IS NULL AS no_work_outbox,
                        NOT EXISTS (
                            SELECT 1 FROM information_schema.columns
                            WHERE table_schema = 'alice_chat'
                              AND table_name = 'conversation_requests'
                              AND column_name = 'resumes_request_id'
                        ) AS no_resume_link
                    """
                )
                schema = await cursor.fetchone()
                if schema is None or not all(schema.values()):
                    raise ConversationStoreError(
                        "The retired summary/work schema is still present; apply migration 006."
                    )
        except Exception:
            await self._pool.close()
            raise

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
        lease_seconds: int = 300,
    ) -> TurnClaim:
        """Persist a user message or safely claim an existing retry."""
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
                            replayed_response=row["content"],
                        )
                    if existing["status"] == "processing" and existing["lease_active"]:
                        raise TurnInProgress("This turn is already being processed.")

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
                    SELECT request_id
                    FROM alice_chat.conversation_requests
                    WHERE conversation_id = %s
                      AND request_id <> %s
                      AND status = 'processing'
                      AND lease_expires_at > now()
                    LIMIT 1
                    FOR UPDATE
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
                    )

                next_sequence = int(conversation["last_sequence"]) + 1
                await connection.execute(
                    """
                    INSERT INTO alice_chat.conversation_requests (
                        conversation_id, request_id, payload_sha256, status,
                        attempt_count, lease_token, lease_expires_at
                    )
                    VALUES (
                        %s, %s, %s, 'processing', 1, %s,
                        now() + (%s * interval '1 second')
                    )
                    """,
                    (
                        conversation_id,
                        request_id,
                        fingerprint,
                        lease_token,
                        lease_seconds,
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
                )

    async def complete_turn(self, claim: TurnClaim, assistant_content: str) -> int:
        """Atomically append the assistant response and complete its request."""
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
                      AND message_type <> 'assistant_progress'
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
                           AS request_lease_active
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
            SELECT payload_sha256, status,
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
