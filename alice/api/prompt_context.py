"""Build a bounded conversation prompt using validated context checkpoints."""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException

from alice.api.conversation import _persistent_prompt
from alice.config import AGENT_PROMPT_BUDGET_TOKENS
from alice.conversations import ConversationStore
from alice.context_engine import (
    ApproximateTokenCounter,
    PsycopgCheckpointStore,
    PsycopgTranscriptReader,
)
from alice_context_engine.context_builder import build_context
from alice_context_engine.contracts import ContextRequest, MessageRange


async def build_stored_prompt(
    store: ConversationStore,
    conversation_id: UUID,
    *,
    current_sequence: int,
) -> str:
    """Compose current context without invoking a model or mutating the transcript."""
    checkpoint_store = PsycopgCheckpointStore(store._pool)
    transcript_reader = PsycopgTranscriptReader(store._pool)
    checkpoint = await checkpoint_store.latest_valid(str(conversation_id))
    # Keep the full source transcript available: the engine may discard an
    # oversized checkpoint and must then be able to restore its original messages.
    messages = await transcript_reader.read_range(
        MessageRange(
            conversation_id=str(conversation_id),
            start_sequence=1,
            end_sequence=current_sequence,
        )
    )
    current = next(
        (message for message in messages if message.sequence == current_sequence),
        None,
    )
    if current is None:
        raise HTTPException(
            status_code=500,
            detail="Alice could not locate the current message in the transcript.",
        )

    counter = ApproximateTokenCounter()
    context = build_context(
        ContextRequest(
            conversation_id=str(conversation_id),
            current_message_id=current.message_id,
            messages=messages,
            token_budget=AGENT_PROMPT_BUDGET_TOKENS,
            checkpoint=checkpoint,
        ),
        counter,
    )
    if not context.current_message_fits or context.budget_exceeded:
        raise HTTPException(
            status_code=413,
            detail="The current message is too large for Alice's active context budget.",
        )

    prompt = _persistent_prompt(
        list(context.messages),
        checkpoint_content=context.checkpoint.content if context.checkpoint else None,
        max_tokens=None,
    )
    if counter.count_text(prompt) > AGENT_PROMPT_BUDGET_TOKENS:
        raise HTTPException(
            status_code=413,
            detail="The composed conversation context exceeds Alice's active context budget.",
        )
    return prompt
