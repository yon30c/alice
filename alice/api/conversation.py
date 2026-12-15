"""Conversation context and response helpers for the persistent API."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from fastapi import HTTPException

from alice.config import AGENT_PROMPT_BUDGET_TOKENS, APP_MODEL_ID
from alice.summaries import estimate_tokens
from alice.work.prompts import _work_phase_plan


def _background_work_context(items: list[dict[str, object]]) -> str | None:
    """Render at most three compact work summaries for conversational continuity."""
    if not items:
        return None
    lines = [
        "BACKGROUND WORK (recent work in this conversation; use this context to answer status and result questions):",
        "Never resume or modify waiting work merely because it exists. Resume only when the user's message explicitly starts with "
        "'ACLARACIÓN: <answer>' for the sole waiting work, or 'ACLARACIÓN #<first 8 hex characters of request ID>: <answer>' "
        "when selecting among several waiting works. Otherwise continue normal conversation and do not resume execution."
    ]
    for item in items[:3]:
        state = item.get("work_state")
        state = state if isinstance(state, dict) else {}
        plan = _work_phase_plan(state)
        if plan:
            current = next(
                (index for index, phase in enumerate(plan, start=1) if phase.status == "in_progress"),
                None,
            )
            if current is None:
                current = next(
                    (index for index, phase in enumerate(plan, start=1) if phase.status == "pending"),
                    len(plan),
                )
            phase_text = f"fase {current} de {len(plan)}"
        else:
            phase_text = "fase 1 de 1"
        objective = " ".join(str(item.get("objective", "")).split())
        if len(objective) > 80:
            objective = objective[:77].rstrip() + "..."
        request_id = str(item.get("request_id", ""))[:8]
        status = str(item.get("status", "processing"))
        lines.append(
            f"- #{request_id} [{status}] {objective} — {phase_text}"
        )
        pending_question = state.get("pending_question")
        if status == "waiting" and isinstance(pending_question, str) and pending_question.strip():
            question = " ".join(pending_question.split())
            if len(question) > 180:
                question = question[:177].rstrip() + "..."
            lines.append(f"  Pregunta pendiente: {question}")
    return "\n".join(lines)


def _persistent_prompt(
    messages: list[Any],
    *,
    summary_content: str | None = None,
    background_work_content: str | None = None,
    max_tokens: int | None = AGENT_PROMPT_BUDGET_TOKENS,
) -> str:
    """Build the variable prompt and enforce its share of the full context budget."""
    sections: list[str] = []
    if summary_content:
        sections.append(
            "EARLIER CONVERSATION SUMMARY (derived context; original messages remain authoritative):\n"
            + summary_content
        )

    grouped: dict[UUID | None, dict[str, object]] = {}
    for message in messages:
        key = message.request_id
        entry = grouped.setdefault(
            key,
            {
                "sequence": message.sequence,
                "user": None,
                "assistant": None,
                "request_status": message.request_status,
            },
        )
        if message.role == "user":
            entry["user"] = message.content
        else:
            entry["assistant"] = message.content

    transcript: list[str] = []
    for entry in sorted(grouped.values(), key=lambda item: int(item["sequence"])):
        user_content = entry["user"]
        assistant_content = entry["assistant"]
        if not isinstance(user_content, str):
            raise HTTPException(
                status_code=503,
                detail="Alice found a transcript message without its request; retry shortly.",
            )
        if isinstance(assistant_content, str):
            transcript.append(
                f"user: {user_content}\nassistant: {assistant_content}"
            )
        elif entry.get("request_status") == "processing":
            transcript.append(
                f"user: {user_content}\n"
                "assistant: Alice accepted this as background work and is continuing it independently."
            )
        else:
            transcript.append(f"current user: {user_content}")

    if transcript:
        sections.append("CONVERSATION TRANSCRIPT:\n" + "\n".join(transcript))
    if background_work_content:
        sections.append(background_work_content)
    if not sections:
        raise HTTPException(status_code=413, detail="Conversation context is too large.")

    prompt = "\n\n".join(sections)
    if max_tokens is not None and estimate_tokens(prompt) > max_tokens:
        raise HTTPException(
            status_code=413,
            detail="Conversation context exceeds Alice's reserved prompt budget.",
        )
    return prompt


def _completion_response(
    *,
    completion_id: str,
    created: int,
    content: str,
    request_status: str | None = None,
    work_request_id: UUID | None = None,
    error_code: str | None = None,
) -> dict[str, object]:
    response: dict[str, object] = {
        "id": completion_id,
        "object": "chat.completion",
        "created": created,
        "model": APP_MODEL_ID,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
    }
    if request_status is not None:
        response["alice_request_status"] = request_status
    if work_request_id is not None:
        response["alice_work_request_id"] = str(work_request_id)
    if error_code is not None:
        response["alice_error_code"] = error_code
    return response


async def complete_persistent_turn(
    *,
    store: Any,
    claim: Any,
    content: str,
    enqueue_summary: Callable[..., Awaitable[Any]],
) -> None:
    """Persist a normal persistent-turn answer and schedule transcript summarization."""
    if not isinstance(content, str) or not content.strip():
        raise ValueError("A persistent turn cannot be completed with an empty answer.")
    await store.complete_turn(claim, content)
    await enqueue_summary(store, claim.conversation_id)


async def run_normal_persistent_turn(
    *,
    prompt: str,
    claim: Any,
    request_id: UUID | None,
    store: Any,
    run_generation: Callable[..., Awaitable[Any]],
    enqueue_summary: Callable[..., Awaitable[Any]],
) -> str:
    """Generate and persist one ordinary conversational turn."""
    content = await run_generation(
        prompt,
        claim,
        output_type=str,
        request_id=request_id,
    )
    if not isinstance(content, str) or not content.strip():
        raise ValueError("The agent returned an empty normal answer.")
    await complete_persistent_turn(
        store=store,
        claim=claim,
        content=content,
        enqueue_summary=enqueue_summary,
    )
    return content


def _parse_explicit_work_clarification(content: str) -> tuple[str | None, str] | None:
    """Parse an explicit clarification marker and optional eight-character work ID."""
    match = re.match(
        r"^\s*ACLARACI[ÓO]N(?:\s+#?([0-9a-fA-F]{8,32}))?\s*:\s*(.*?)\s*$",
        content,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if match is None or not match.group(2).strip():
        return None
    return (match.group(1).lower() if match.group(1) else None, match.group(2).strip())
