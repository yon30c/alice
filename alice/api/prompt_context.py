"""Persistent transcript prompt assembly and summary compaction."""

from __future__ import annotations

import asyncio
import logging
from uuid import UUID

from fastapi import HTTPException
from ollama import AsyncClient as OllamaAsyncClient

from alice.api.conversation import _persistent_prompt
from alice.work.context import _background_work_context
from alice.config import OLLAMA_BASE_URL, SUMMARY_MODEL, AGENT_PROMPT_BUDGET_TOKENS
from alice.conversations import ConversationStore, ConversationStoreError, SummaryVersion
from alice.work.manager import WORK_ENABLED
from alice.summaries import (
    SUMMARY_CONTEXT_TOKENS,
    SUMMARY_MAX_TOKENS,
    SUMMARY_MAX_ESTIMATED_TOKENS,
    SUMMARY_TIMEOUT_SECONDS,
    SUMMARY_TRIGGER_TOKENS,
    SUMMARY_RECENT_TOKENS,
    SummaryPolicy,
    build_summary_compaction_prompt,
    enqueue_if_needed,
    estimate_tokens,
    validated_summary_content,
)

logger = logging.getLogger(__name__)


async def compact_stored_summary(
    store: ConversationStore,
    summary: SummaryVersion,
    *,
    max_tokens: int = SUMMARY_MAX_TOKENS,
) -> SummaryVersion:
    """Compact an oversized legacy summary and append an immutable replacement version."""
    try:
        prompt = build_summary_compaction_prompt(
            summary.content,
            max_tokens=max_tokens,
        )
        client = OllamaAsyncClient(host=OLLAMA_BASE_URL)
        response = await asyncio.wait_for(
            client.generate(
                model=SUMMARY_MODEL,
                prompt=prompt,
                think=False,
                options={
                    "temperature": 0,
                    "num_ctx": SUMMARY_CONTEXT_TOKENS,
                    "num_predict": max_tokens,
                },
            ),
            timeout=SUMMARY_TIMEOUT_SECONDS,
        )
    except TimeoutError as error:
        raise HTTPException(
            status_code=503,
            detail="Alice's saved summary is being compacted; retry this turn shortly.",
        ) from error
    except Exception as error:
        logger.warning(
            "Alice could not prepare summary compaction (%s).",
            type(error).__name__,
        )
        raise HTTPException(
            status_code=503,
            detail="Alice could not compact the saved conversation summary; retry shortly.",
        ) from error
    try:
        content = validated_summary_content(response)
    except RuntimeError as error:
        raise HTTPException(
            status_code=503,
            detail="Alice could not produce a valid compacted summary; retry shortly.",
        ) from error

    try:
        version = await store.compact_summary_version(summary, content.strip())
    except ConversationStoreError as error:
        latest = await store.latest_summary(summary.conversation_id)
        if latest is not None and estimate_tokens(latest.content) <= SUMMARY_MAX_TOKENS:
            return latest
        raise HTTPException(
            status_code=503,
            detail="The saved summary changed during compaction; retry this turn shortly.",
        ) from error

    return SummaryVersion(
        conversation_id=summary.conversation_id,
        version=version,
        covers_through_sequence=summary.covers_through_sequence,
        content=content.strip(),
    )


async def build_stored_prompt(store: ConversationStore, conversation_id: UUID) -> str:
    summary = await store.latest_summary(conversation_id)
    covered = summary.covers_through_sequence if summary else 0
    messages = await store.recent_messages(
        conversation_id,
        after_sequence=covered,
        limit=200,
    )
    if len(messages) == 200 and messages[0].sequence > covered + 1:
        await enqueue_if_needed(
            store,
            conversation_id,
            policy=SummaryPolicy(trigger_tokens=256, recent_tokens=128),
        )
        raise HTTPException(
            status_code=503,
            detail="Alice is compacting older conversation history; retry this turn shortly.",
        )

    current_user_tokens = (
        estimate_tokens(messages[-1].content)
        if messages and messages[-1].role == "user"
        else 0
    )
    if summary is not None:
        summary_tokens = estimate_tokens(summary.content)
        available_summary_tokens = (
            AGENT_PROMPT_BUDGET_TOKENS - current_user_tokens - 256 - 32
        )
        if (
            summary_tokens > SUMMARY_MAX_ESTIMATED_TOKENS
            or summary_tokens + current_user_tokens > AGENT_PROMPT_BUDGET_TOKENS - 256
        ):
            if available_summary_tokens < (256 * 7 // 5):
                raise HTTPException(
                    status_code=413,
                    detail="The current message is too large to fit with Alice's saved summary.",
                )
            compact_target = min(
                SUMMARY_MAX_TOKENS,
                max(256, available_summary_tokens * 5 // 7),
            )
            summary = await _compact_stored_summary(
                store,
                summary,
                max_tokens=compact_target,
            )

    summary_content = summary.content if summary else None
    recent_work = (
        await store.recent_conversation_work(conversation_id, limit=3)
        if WORK_ENABLED
        else []
    )
    prompt = ""
    # Drop the oldest work references first if the extra context would crowd out
    # the current user message or the saved conversation history.
    for work_count in range(min(3, len(recent_work)), -1, -1):
        background_context = _background_work_context(recent_work[:work_count])
        prompt = _persistent_prompt(
            messages,
            summary_content=summary_content,
            background_work_content=background_context,
            max_tokens=None,
        )
        if estimate_tokens(prompt) <= AGENT_PROMPT_BUDGET_TOKENS:
            return prompt

    summary_tokens = estimate_tokens(summary_content or "")
    current_user_tokens = (
        estimate_tokens(messages[-1].content)
        if messages and messages[-1].role == "user"
        else 0
    )
    available_history_tokens = (
        AGENT_PROMPT_BUDGET_TOKENS
        - summary_tokens
        - current_user_tokens
        - 32
    )
    if available_history_tokens < 256:
        raise HTTPException(
            status_code=413,
            detail=(
                "The current message and saved summary exceed Alice's active context budget. "
                "Shorten the current message or compact the conversation summary."
            ),
        )

    trigger_tokens = max(
        256,
        min(SUMMARY_TRIGGER_TOKENS, available_history_tokens),
    )
    recent_tokens = max(
        128,
        min(SUMMARY_RECENT_TOKENS, trigger_tokens // 2),
    )
    if recent_tokens >= trigger_tokens:
        recent_tokens = trigger_tokens - 1

    queued = await enqueue_if_needed(
        store,
        conversation_id,
        policy=SummaryPolicy(
            trigger_tokens=trigger_tokens,
            recent_tokens=recent_tokens,
        ),
    )
    if queued:
        raise HTTPException(
            status_code=503,
            detail="Alice is compacting older conversation history; retry this turn shortly.",
        )
    raise HTTPException(
        status_code=413,
        detail=(
            "The current conversation exceeds Alice's active context budget and has no "
            "complete older turns available for compaction."
        ),
    )

