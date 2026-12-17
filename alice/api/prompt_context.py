"""Build a bounded, non-blocking view of a persistent conversation."""

from __future__ import annotations

from uuid import UUID

from fastapi import HTTPException

from alice.api.conversation import _persistent_prompt
from alice.work.context import _background_work_context
from alice.config import AGENT_PROMPT_BUDGET_TOKENS
from alice.conversations import ConversationStore
from alice.work.manager import WORK_ENABLED
from alice.summaries import estimate_tokens


def _message_groups(messages: list[object]) -> list[list[object]]:
    """Group transcript messages by request while preserving chronological order."""
    grouped: dict[object, list[object]] = {}
    order: list[object] = []
    for message in messages:
        request_id = getattr(message, "request_id", None)
        # Legacy rows without request IDs must not collapse into one giant turn.
        key = request_id if request_id is not None else f"legacy:{message.sequence}"
        if key not in grouped:
            grouped[key] = []
            order.append(key)
        grouped[key].append(message)
    return [grouped[key] for key in order]


def _fit_recent_messages(
    messages: list[object],
    *,
    summary_content: str | None,
    background_work: list[object],
    budget: int,
) -> str:
    """Keep the newest whole requests that fit; never invoke inference here."""
    groups = _message_groups(messages)
    selected: list[object] = []
    selected_summary = summary_content

    # Preserve the newest request first, then add older requests while they fit.
    for group in reversed(groups):
        candidate = group + selected
        fitted = False
        for checkpoint in (selected_summary, None):
            for work_count in range(min(3, len(background_work)), -1, -1):
                prompt = _persistent_prompt(
                    candidate,
                    summary_content=checkpoint,
                    background_work_content=_background_work_context(
                        background_work[:work_count]
                    ),
                    max_tokens=None,
                )
                if estimate_tokens(prompt) <= budget:
                    selected = candidate
                    selected_summary = checkpoint
                    fitted = True
                    break
            if fitted:
                break
        if not fitted:
            # The oldest request that does not fit stays in the canonical
            # transcript and remains available through history retrieval.
            break

    if not selected:
        raise HTTPException(
            status_code=413,
            detail="The current message is too large for Alice's active context budget.",
        )

    prompt = _persistent_prompt(
        selected,
        summary_content=selected_summary,
        background_work_content=_background_work_context(background_work),
        max_tokens=None,
    )
    if estimate_tokens(prompt) > budget:
        prompt = _persistent_prompt(
            selected,
            summary_content=None,
            background_work_content=None,
            max_tokens=None,
        )
    if estimate_tokens(prompt) > budget:
        raise HTTPException(
            status_code=413,
            detail="The current message is too large for Alice's active context budget.",
        )
    return prompt


async def build_stored_prompt(store: ConversationStore, conversation_id: UUID) -> str:
    """Assemble recent context without waiting for summary generation or compaction."""
    summary = await store.latest_summary(conversation_id)
    covered = summary.covers_through_sequence if summary else 0
    messages = await store.recent_messages(
        conversation_id,
        after_sequence=covered,
        limit=200,
    )

    # A checkpoint is optional derived context. It may be omitted when it
    # crowds out the current request; the canonical transcript is untouched.
    summary_content = (
        summary.content.strip()
        if summary is not None and summary.content.strip()
        else None
    )
    recent_work = (
        await store.recent_conversation_work(conversation_id, limit=3)
        if WORK_ENABLED
        else []
    )
    return _fit_recent_messages(
        messages,
        summary_content=summary_content,
        background_work=recent_work,
        budget=AGENT_PROMPT_BUDGET_TOKENS,
    )
