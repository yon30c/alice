"""Dormant execution and orchestration helpers for Alice Work."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Any, Awaitable, Callable
from uuid import UUID

from ollama import AsyncClient as OllamaAsyncClient

from alice.config import (
    OLLAMA_BASE_URL,
    AGENT_MODEL,
    CHAT_TIMEOUT_SECONDS,
    AGENT_CONTEXT_TOKENS,
    AGENT_MAX_TOKENS,
)
from alice.work.models import WorkRoutingDecision, WORK_ROUTING_INSTRUCTIONS

logger = logging.getLogger(__name__)

# Alice Work is intentionally dormant. Keep its implementation available without
# allowing startup, routing, or request handling to activate it accidentally.
WORK_ENABLED = False

SIDE_EFFECT_TOOL_NAMES = frozenset(
    {
        "configure_reminder", "disable_reminder",
        "remember_memory", "update_memory", "forget_memory", "clear_memory",
        "create_calendar_event", "update_calendar_event",
        "cancel_calendar_event", "delete_calendar_event",
        "create_nextcloud_task", "update_nextcloud_task",
        "cancel_nextcloud_task", "complete_nextcloud_task", "delete_nextcloud_task",
    }
)

class BackgroundWriteApprovalRequired(RuntimeError):
    """A work phase proposed a side effect that requires the user's confirmation."""

    def __init__(self, actions: list[dict[str, Any]]) -> None:
        self.actions = actions
        super().__init__("A background phase proposed a side-effecting tool call.")


def _background_write_proposals(
    messages: list[object], executed_tool_names: set[str]
) -> list[dict[str, Any]]:
    """Detect hidden write-tool attempts that never reached a registered tool."""
    proposals: list[dict[str, Any]] = []
    for message in messages:
        for part in getattr(message, "parts", ()):
            tool_name = getattr(part, "tool_name", None)
            if (
                tool_name not in SIDE_EFFECT_TOOL_NAMES
                or tool_name in executed_tool_names
            ):
                continue
            arguments = getattr(part, "args", None)
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments)
                except json.JSONDecodeError:
                    arguments = {"raw": arguments}
            proposals.append(
                {
                    "tool": tool_name,
                    "arguments": arguments if isinstance(arguments, dict) else {},
                }
            )
    return proposals

async def _route_persistent_turn(
    prompt: str,
    *,
    request_id: UUID | None,
    force_work: bool = False,
    persona: str,
) -> WorkRoutingDecision:
    """Make a bounded routing decision and model-authored acknowledgement."""
    client = OllamaAsyncClient(host=OLLAMA_BASE_URL)
    routing_instructions = WORK_ROUTING_INSTRUCTIONS
    if force_work:
        routing_instructions += (
            "\n\nFORCED WORK MODE: The configuration requires mode='work'. "
            "Return mode='work' and a concise, contextual response acknowledging "
            "the exact user request. Do not choose normal or tools."
        )
    try:
        response = await asyncio.wait_for(
            client.chat(
                model=AGENT_MODEL,
                messages=[
                    {
                        "role": "system",
                        "content": persona + "\n\n" + routing_instructions,
                    },
                    {"role": "user", "content": prompt},
                ],
                format=WorkRoutingDecision.model_json_schema(),
                think=False,
                options={
                    "temperature": 0,
                    "num_ctx": AGENT_CONTEXT_TOKENS,
                    "num_predict": AGENT_MAX_TOKENS,
                },
            ),
            timeout=CHAT_TIMEOUT_SECONDS,
        )
    except Exception:
        logger.exception(
            "Alice request routing call failed: request_id=%s",
            str(request_id) if request_id is not None else "-",
        )
        raise

    content = response.message.content
    prompt_tokens = getattr(response, "prompt_eval_count", 0)
    output_tokens = getattr(response, "eval_count", 0)
    finish_reason = getattr(response, "done_reason", None)
    logger.info(
        "Alice request routing response: request_id=%s prompt_tokens=%s "
        "output_tokens=%s finish_reason=%s content_type=%s content_chars=%s",
        str(request_id) if request_id is not None else "-",
        prompt_tokens,
        output_tokens,
        finish_reason or "unknown",
        type(content).__name__,
        len(content) if isinstance(content, str) else 0,
    )

    if not isinstance(content, str) or not content.strip():
        logger.warning(
            "Alice request routing returned empty content; falling back to normal agent: request_id=%s",
            str(request_id) if request_id is not None else "-",
        )
        return WorkRoutingDecision(
            reason="El router devolvió una salida vacía; usar agente normal.",
            mode="normal",
            response="",
        )
    try:
        decision = WorkRoutingDecision.model_validate_json(content)
    except Exception as error:
        logger.warning(
            "Alice request routing schema validation failed; falling back to normal agent: "
            "request_id=%s error_type=%s",
            str(request_id) if request_id is not None else "-",
            type(error).__name__,
        )
        return WorkRoutingDecision(
            reason="El esquema del router no fue válido; usar agente normal.",
            mode="normal",
            response="",
        )

    if decision.mode == "tools" and decision.response:
        decision.response = ""
    return decision


def build_write_approval_question(proposed_action: dict[str, Any]) -> str:
    """Render the explicit confirmation request for one proposed side effect."""
    proposal = json.dumps(proposed_action, ensure_ascii=False, indent=2)
    return (
        "Para continuar necesito que confirmes esta acción con efectos. "
        "No la ejecuté porque el trabajo desatendido solo tiene permisos "
        "de lectura.\n\nACCIÓN PROPUESTA:\n"
        + proposal
        + "\n\nResponde CONFIRMO para ejecutar exactamente esta acción, o CANCELAR para descartarla."
    )


async def dispatch_work_manager(
    *,
    store: Any,
    request: Any,
    claim: Any,
    initial: Any,
    create_work: bool,
    run_phase: Callable[..., Awaitable[str]],
    run_legacy: Callable[..., Awaitable[str]],
    state_error: type[Exception],
) -> str:
    """Select the persisted Work execution contract without importing app runtime state."""
    objective = request.messages[0].content.strip()
    if create_work:
        await store.create_work(claim, objective=objective)
    work = await store.get_work(claim.conversation_id, claim.request_id)
    if work is None:
        raise state_error("The persisted work state could not be read.")
    state = work["work_state"] if isinstance(work["work_state"], dict) else {}
    runner = run_phase if state.get("phase_plan_version") in {1, 2} else run_legacy
    return await runner(
        request=request,
        claim=claim,
        objective=str(work["objective"]),
        initial=initial,
    )

__all__ = [
    "WORK_ENABLED",
    "SIDE_EFFECT_TOOL_NAMES",
    "BackgroundWriteApprovalRequired",
    "_background_write_proposals",
    "_route_persistent_turn",
    "dispatch_work_manager",
    "build_write_approval_question",
]
