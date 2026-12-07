"""Persistent conversation storage for Alice.

This module owns database transactions only. It does not call Ollama, assemble
model prompts, or perform schema provisioning/migrations.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Literal
from uuid import UUID, uuid4

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool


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
        """Open the bounded pool and verify database connectivity."""
        await self._pool.open(wait=True)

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
                              AND role = 'assistant'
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
                        id, conversation_id, request_id, sequence, role, content
                    )
                    VALUES (%s, %s, %s, %s, 'user', %s)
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
                        id, conversation_id, request_id, sequence, role, content
                    )
                    VALUES (%s, %s, %s, %s, 'assistant', %s)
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

    async def recent_messages(
        self,
        conversation_id: UUID,
        *,
        after_sequence: int = 0,
        limit: int = 40,
    ) -> list[StoredMessage]:
        """Return ordered transcript messages after a summary coverage point."""
        if after_sequence < 0 or not 1 <= limit <= 200:
            raise ValueError("Invalid transcript range.")
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT sequence, role, content, created_at
                FROM (
                    SELECT sequence, role, content, created_at
                    FROM alice_chat.messages
                    WHERE conversation_id = %s AND sequence > %s
                    ORDER BY sequence DESC
                    LIMIT %s
                ) AS recent
                ORDER BY sequence ASC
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
            SELECT payload_sha256, status, (lease_expires_at > now()) AS lease_active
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
