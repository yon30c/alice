"""Background generation of validated conversation checkpoints."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import urllib.request
from typing import Any

from alice_context_engine.adapters.ollama import OllamaCheckpointGenerator
from alice_context_engine.checkpointing import (
    persist_checkpoint,
    plan_checkpoint_range,
)
from alice_context_engine.contracts import MessageRange

from alice.audio import release_gpu_slot, try_acquire_gpu_slot
from alice.context_engine import (
    PsycopgCheckpointStore,
    PsycopgTranscriptReader,
    new_checkpoint,
)

logger = logging.getLogger(__name__)

CHECKPOINT_MIN_MESSAGES = max(10, int(os.getenv("ALICE_CONTEXT_CHECKPOINT_MIN_MESSAGES", "40")))
CHECKPOINT_MAX_MESSAGES = max(CHECKPOINT_MIN_MESSAGES, int(os.getenv("ALICE_CONTEXT_CHECKPOINT_MAX_MESSAGES", "100")))
CHECKPOINT_POLL_SECONDS = max(5, float(os.getenv("ALICE_CONTEXT_CHECKPOINT_POLL_SECONDS", "30")))
CHECKPOINT_IDLE_SECONDS = max(0, int(os.getenv("ALICE_CONTEXT_CHECKPOINT_IDLE_SECONDS", "300")))
CHECKPOINT_FAILURE_BACKOFF_SECONDS = max(30, int(os.getenv("ALICE_CONTEXT_CHECKPOINT_FAILURE_BACKOFF_SECONDS", "300")))


def _unload_ollama_model(base_url: str, model: str) -> None:
    """Release one Ollama model from VRAM without logging request content."""
    payload = json.dumps({"model": model, "keep_alive": 0}).encode("utf-8")
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(
        urllib.request.Request(f"{base_url.rstrip('/')}/api/ps", method="GET"),
        timeout=15,
    ) as response:
        loaded = json.loads(response.read().decode("utf-8"))
    models = loaded.get("models", []) if isinstance(loaded, dict) else []
    if not any(
        isinstance(item, dict) and model in {item.get("name"), item.get("model")}
        for item in models
    ):
        return
    with urllib.request.urlopen(request, timeout=45) as response:
        response.read()


async def _unload_model_safely(base_url: str, model: str) -> None:
    task = asyncio.create_task(asyncio.to_thread(_unload_ollama_model, base_url, model))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await task
        finally:
            raise




class ContextCheckpointWorker:
    """Create checkpoints from stable transcript prefixes, below interactive inference."""

    def __init__(
        self,
        *,
        store: Any,
        inference_gate: Any,
        ollama_base_url: str,
        agent_model: str,
        checkpoint_model: str,
    ) -> None:
        self._store = store
        self._gate = inference_gate
        self._base_url = ollama_base_url.rstrip("/")
        self._agent_model = agent_model
        self._checkpoint_model = checkpoint_model
        self._reader = PsycopgTranscriptReader(store._pool)
        self._checkpoints = PsycopgCheckpointStore(store._pool)
        self._retry_after: dict[str, float] = {}
        self._generator = OllamaCheckpointGenerator(
            base_url=self._base_url,
            model=checkpoint_model,
            timeout_seconds=float(os.getenv("ALICE_CONTEXT_CHECKPOINT_TIMEOUT_SECONDS", "60")),
            max_output_tokens=int(os.getenv("ALICE_CONTEXT_CHECKPOINT_MAX_TOKENS", "2048")),
            max_prompt_chars=int(os.getenv("ALICE_CONTEXT_CHECKPOINT_MAX_PROMPT_CHARS", "120000")),
            retries=0,
        )

    async def _has_recent_activity(self) -> bool:
        async with self._store._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT EXISTS (
                    SELECT 1
                    FROM alice_chat.conversations
                    WHERE updated_at > now() - (%s * interval '1 second')
                ) AS has_recent_activity
                """,
                (CHECKPOINT_IDLE_SECONDS,),
            )
            row = await cursor.fetchone()
        return bool(row["has_recent_activity"])

    async def run_once(self) -> int:
        """Process eligible conversations and return the number successfully saved."""
        async with self._store._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT conversation.id::text AS conversation_id,
                       COALESCE(checkpoint.end_sequence, 0) AS covered_through
                FROM alice_chat.conversations AS conversation
                LEFT JOIN alice_context.checkpoint_heads AS head
                  ON head.conversation_id = conversation.id::text
                LEFT JOIN alice_context.checkpoints AS checkpoint
                  ON checkpoint.checkpoint_id = head.checkpoint_id
                WHERE conversation.last_sequence - COALESCE(checkpoint.end_sequence, 0) >= %s
                  AND conversation.updated_at <= now() - (%s * interval '1 second')
                  AND NOT EXISTS (
                      SELECT 1
                      FROM alice_chat.conversations AS recent_conversation
                      WHERE recent_conversation.updated_at >
                          now() - (%s * interval '1 second')
                  )
                ORDER BY conversation.updated_at ASC
                LIMIT 20
                """,
                (
                    CHECKPOINT_MIN_MESSAGES,
                    CHECKPOINT_IDLE_SECONDS,
                    CHECKPOINT_IDLE_SECONDS,
                ),
            )
            candidates = await cursor.fetchall()

        saved_count = 0
        now = time.monotonic()
        for candidate in candidates:
            if await self._has_recent_activity():
                break
            conversation_id = candidate["conversation_id"]
            if self._retry_after.get(conversation_id, 0.0) > now:
                continue
            covered_through = int(candidate["covered_through"])
            try:
                saved = await self._checkpoint_conversation(
                    conversation_id,
                    covered_through,
                )
                if saved:
                    self._retry_after.pop(conversation_id, None)
                saved_count += int(saved)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self._retry_after[conversation_id] = (
                    time.monotonic() + CHECKPOINT_FAILURE_BACKOFF_SECONDS
                )
                logger.warning(
                    "Alice context checkpoint skipped "
                    "(conversation=%s, error=%s, category=%s, detail=%s).",
                    conversation_id,
                    type(error).__name__,
                    getattr(error, "category", "unknown"),
                    str(error),
                )
        return saved_count

    async def _checkpoint_conversation(
        self,
        conversation_id: str,
        covered_through: int,
    ) -> bool:
        async with self._store._pool.connection() as connection:
            cursor = await connection.execute(
                """
                SELECT message.sequence, request.status AS request_status
                FROM alice_chat.messages AS message
                JOIN alice_chat.conversation_requests AS request
                  ON request.conversation_id = message.conversation_id
                 AND request.request_id = message.request_id
                WHERE message.conversation_id = %s
                  AND message.sequence > %s
                ORDER BY message.sequence ASC
                LIMIT %s
                """,
                (conversation_id, covered_through, CHECKPOINT_MAX_MESSAGES),
            )
            rows = await cursor.fetchall()

        # Do not checkpoint a live request. Its user message and progress trace
        # remain in the canonical transcript until the request reaches a terminal state.
        stable_rows = []
        for row in rows:
            if row["request_status"] not in {"completed", "failed"}:
                break
            stable_rows.append(row)
        if len(stable_rows) < CHECKPOINT_MIN_MESSAGES:
            return False

        previous = await self._checkpoints.latest_valid(conversation_id)
        if previous is not None and previous.covered_range.end_sequence != covered_through:
            # The head advanced after the candidate list was read; let the next poll retry.
            return False

        expected_start = covered_through + 1
        expected_end = int(stable_rows[min(len(stable_rows), CHECKPOINT_MAX_MESSAGES) - 1]["sequence"])
        message_range = MessageRange(
            conversation_id=conversation_id,
            start_sequence=expected_start,
            end_sequence=expected_end,
        )
        source_messages = await self._reader.read_range(message_range)
        planned = plan_checkpoint_range(
            source_messages,
            previous,
            max_messages=CHECKPOINT_MAX_MESSAGES,
        )
        if planned is None or planned != message_range:
            return False

        async with self._gate.acquire(
            "BACKGROUND",
            request_id=None,
            phase_label="context_checkpoint",
        ):
            # The worker may have waited behind an interactive turn; recheck
            # global inactivity before changing the loaded Ollama model.
            if await self._has_recent_activity():
                return False
            # Reserve the shared GPU slot for the complete model swap and
            # checkpoint generation. Releasing it after a probe would allow
            # Phonon/Whisper to start while Gemma is occupying VRAM.
            if not try_acquire_gpu_slot():
                return False
            try:
                await _unload_model_safely(self._base_url, self._agent_model)
                try:
                    content = await self._generator.generate(
                        message_range,
                        source_messages,
                        previous,
                    )
                finally:
                    await _unload_model_safely(
                        self._base_url,
                        self._checkpoint_model,
                    )
            finally:
                release_gpu_slot()

        checkpoint = new_checkpoint(message_range, content)
        return await persist_checkpoint(
            checkpoint,
            message_range,
            source_messages,
            self._checkpoints,
            previous_checkpoint=previous,
        )

    async def run_forever(self) -> None:
        while True:
            try:
                saved = await self.run_once()
                if saved:
                    logger.info("Alice context checkpoint worker saved %s checkpoint(s).", saved)
            except asyncio.CancelledError:
                raise
            except Exception as error:
                logger.warning(
                    "Alice context checkpoint worker cycle failed (%s).",
                    type(error).__name__,
                )
            await asyncio.sleep(CHECKPOINT_POLL_SECONDS)
