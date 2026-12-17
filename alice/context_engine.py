"""Alice adapters for the independent conversation context engine.

The canonical transcript remains in alice_chat.messages. Only derived,
validated checkpoints are stored in alice_context.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from alice_context_engine.contracts import Checkpoint, Message, MessageRange


class PsycopgTranscriptReader:
    """Read exact, contiguous transcript ranges from Alice's existing pool."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def read_range(self, message_range: MessageRange) -> tuple[Message, ...]:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT
                    message.conversation_id::text AS conversation_id,
                    message.sequence,
                    message.id::text AS message_id,
                    message.role,
                    message.content,
                    message.message_type,
                    message.request_id::text AS request_id,
                    request.status AS request_status,
                    message.created_at
                FROM alice_chat.messages AS message
                JOIN alice_chat.conversation_requests AS request
                  ON request.conversation_id = message.conversation_id
                 AND request.request_id = message.request_id
                WHERE message.conversation_id = %s
                  AND message.sequence BETWEEN %s AND %s
                ORDER BY message.sequence ASC
                """,
                (
                    message_range.conversation_id,
                    message_range.start_sequence,
                    message_range.end_sequence,
                ),
            )
            rows = await cursor.fetchall()

        messages = tuple(
            Message(
                conversation_id=row["conversation_id"],
                sequence=int(row["sequence"]),
                message_id=row["message_id"],
                role=row["role"],
                content=row["content"],
                message_type=row["message_type"],
                request_id=row["request_id"],
                request_status=row["request_status"],
                created_at=row["created_at"],
            )
            for row in rows
        )
        expected_count = message_range.size
        if len(messages) != expected_count:
            raise ValueError(
                "Transcript range is incomplete: "
                f"expected {expected_count} messages, received {len(messages)}."
            )
        return messages


class PsycopgCheckpointStore:
    """Persist validated checkpoints with a transactional compare-and-set head."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    async def latest_valid(self, conversation_id: str) -> Checkpoint | None:
        async with self._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT checkpoint.checkpoint_id, checkpoint.conversation_id,
                       checkpoint.start_sequence, checkpoint.end_sequence,
                       checkpoint.content, checkpoint.format_version,
                       checkpoint.created_at, checkpoint.validated
                FROM alice_context.checkpoint_heads AS head
                JOIN alice_context.checkpoints AS checkpoint
                  ON checkpoint.checkpoint_id = head.checkpoint_id
                WHERE head.conversation_id = %s
                  AND checkpoint.validated = TRUE
                """,
                (conversation_id,),
            )
            row = await cursor.fetchone()
        return self._from_row(row) if row is not None else None

    async def save(
        self,
        checkpoint: Checkpoint,
        *,
        expected_previous_checkpoint_id: str | None,
    ) -> bool:
        conversation_id = checkpoint.covered_range.conversation_id
        async with self._pool.connection() as connection:
            async with connection.transaction():
                await connection.execute(
                    """
                    INSERT INTO alice_context.checkpoint_heads
                        (conversation_id, checkpoint_id)
                    VALUES (%s, NULL)
                    ON CONFLICT (conversation_id) DO NOTHING
                    """,
                    (conversation_id,),
                )
                cursor = await connection.execute(
                    """
                    SELECT checkpoint_id
                    FROM alice_context.checkpoint_heads
                    WHERE conversation_id = %s
                    FOR UPDATE
                    """,
                    (conversation_id,),
                )
                head = await cursor.fetchone()
                current_id = head["checkpoint_id"]
                if current_id != expected_previous_checkpoint_id:
                    return False

                if current_id is not None:
                    cursor = await connection.execute(
                        """
                        SELECT end_sequence
                        FROM alice_context.checkpoints
                        WHERE checkpoint_id = %s AND conversation_id = %s
                        """,
                        (current_id, conversation_id),
                    )
                    previous = await cursor.fetchone()
                    if previous is None:
                        raise RuntimeError("Checkpoint head references a missing checkpoint.")
                    if checkpoint.covered_range.start_sequence != previous["end_sequence"] + 1:
                        raise ValueError("Checkpoint range must immediately follow current coverage.")

                await connection.execute(
                    """
                    INSERT INTO alice_context.checkpoints (
                        checkpoint_id, conversation_id, start_sequence, end_sequence,
                        content, format_version, created_at, validated
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, TRUE)
                    """,
                    (
                        checkpoint.checkpoint_id,
                        conversation_id,
                        checkpoint.covered_range.start_sequence,
                        checkpoint.covered_range.end_sequence,
                        checkpoint.content,
                        checkpoint.format_version,
                        checkpoint.created_at,
                    ),
                )
                await connection.execute(
                    """
                    UPDATE alice_context.checkpoint_heads
                    SET checkpoint_id = %s
                    WHERE conversation_id = %s
                    """,
                    (checkpoint.checkpoint_id, conversation_id),
                )
        return True

    @staticmethod
    def _from_row(row: Any) -> Checkpoint:
        return Checkpoint(
            checkpoint_id=row["checkpoint_id"],
            covered_range=MessageRange(
                conversation_id=row["conversation_id"],
                start_sequence=int(row["start_sequence"]),
                end_sequence=int(row["end_sequence"]),
            ),
            content=row["content"],
            format_version=int(row["format_version"]),
            created_at=row["created_at"],
            validated=bool(row["validated"]),
        )


class ApproximateTokenCounter:
    """Conservative UTF-8 byte estimate, matching Alice's former estimator."""

    def count_text(self, text: str) -> int:
        if not text:
            return 0
        return max(1, (len(text.encode("utf-8")) + 2) // 3)


def new_checkpoint(
    message_range: MessageRange,
    content: str,
    *,
    format_version: int = 1,
) -> Checkpoint:
    """Create an immutable candidate; the engine validates before persistence."""
    return Checkpoint(
        checkpoint_id=str(uuid4()),
        covered_range=message_range,
        content=content,
        format_version=format_version,
        created_at=datetime.now(timezone.utc),
        validated=True,
    )
