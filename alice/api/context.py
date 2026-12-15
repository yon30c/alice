"""Conversation context and summary-queue helpers for the API layer."""

from __future__ import annotations

import logging
from typing import Callable
from uuid import UUID

from alice.conversations import ConversationStore
from alice.summaries import enqueue_if_needed

logger = logging.getLogger(__name__)


async def phase_conversation_context(
    store: ConversationStore,
    conversation_id: UUID,
    estimate_tokens: Callable[[str], int],
) -> str:
    """Return the latest saved conversation summary, bounded to about 1,200 tokens."""
    summary = await store.latest_summary(conversation_id)
    content = summary.content.strip() if summary is not None else ""
    if not content:
        return "No saved conversation summary is available."
    if estimate_tokens(content) > 1200:
        low, high = 0, len(content)
        while low < high:
            middle = (low + high + 1) // 2
            if estimate_tokens(content[:middle]) <= 1200:
                low = middle
            else:
                high = middle - 1
        content = content[:low].rstrip() + "\n[summary truncated to fit phase context]"
    return content


async def enqueue_summary_if_needed(
    store: ConversationStore,
    conversation_id: UUID,
) -> None:
    """Queue summary work after a completed turn without affecting chat success."""
    try:
        queued = await enqueue_if_needed(store, conversation_id)
        if queued:
            logger.info("Queued an incremental summary for conversation %s.", conversation_id)
    except Exception as error:
        logger.warning(
            "Could not enqueue a conversation summary (%s); transcript remains intact.",
            type(error).__name__,
        )
