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
from alice.work.execution import (
    BackgroundWriteApprovalRequired,
    build_write_approval_question,
    execute_background_work,
    run_legacy_work_manager,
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
    "decide_persistent_turn",
    "accept_persistent_work",
    "process_persistent_work_turn",
    "process_persistent_work_request",
    "resolve_work_resume_request",
    "build_write_approval_question",
    "execute_background_work",
    "run_legacy_work_manager",
]

async def decide_persistent_turn(
    *,
    agent_prompt: str,
    user_content: str,
    request_id: UUID | None,
    claim: Any,
    routing_mode: str,
    capacity_available: bool,
    persona: str,
    inference_gate: Any,
    route_turn: Callable[..., Awaitable[WorkRoutingDecision]],
    run_agent_generation: Callable[..., Awaitable[Any]],
    output_limit_errors: tuple[type[Exception], ...],
    store_error_type: type[Exception],
    logger: Any,
) -> tuple[WorkRoutingDecision, str | None]:
    """Choose normal, tools, or background Work execution for one persistent turn."""
    normal_result: str | None = None
    routing_stage = "router"

    if routing_mode == "normal":
        return (
            WorkRoutingDecision(
                reason="Work Manager desactivado por configuración.",
                mode="normal",
            ),
            None,
        )

    if not capacity_available:
        return (
            WorkRoutingDecision(
                reason="La capacidad de trabajos en segundo plano está completa.",
                mode="normal",
            ),
            None,
        )

    if routing_mode == "work":
        routing_stage = "forced_work_acknowledgement"
        async with inference_gate.acquire(
            "INTERACTIVE",
            request_id=request_id,
            phase_label="forced-work-routing",
        ):
            routing = await route_turn(
                agent_prompt,
                request_id=request_id,
                force_work=True,
                persona=persona,
            )
        if routing.mode != "work" or not routing.response.strip():
            raise store_error_type(
                "The forced Work Manager router did not produce a valid acknowledgement."
            )
        logger.info(
            "Alice request routing: request_id=%s mode=%s reason=%s",
            request_id,
            routing.mode,
            routing.reason,
        )
        return routing, None

    try:
        async with inference_gate.acquire(
            "INTERACTIVE",
            request_id=request_id,
            phase_label="routing+interactive-turn",
        ):
            routing = await route_turn(
                agent_prompt,
                request_id=request_id,
                persona=persona,
            )
            if routing.mode == "normal":
                normal_result = routing.response
                if not normal_result.strip():
                    routing_stage = "normal"
                    normal_result = await run_agent_generation(
                        agent_prompt,
                        claim,
                        output_type=str,
                        request_id=request_id,
                    )
            elif routing.mode == "tools":
                routing_stage = "tools"
                normal_result = await run_agent_generation(
                    agent_prompt,
                    claim,
                    output_type=str,
                    request_id=request_id,
                    interactive_tools_only=True,
                )
    except output_limit_errors as error:
        logger.warning(
            "Alice Work Manager escalation: request_id=%s cause=%s "
            "reason=%s_generation_limit",
            request_id,
            type(error).__name__,
            routing_stage,
        )
        async with inference_gate.acquire(
            "INTERACTIVE",
            request_id=request_id,
            phase_label="work-escalation-acknowledgement",
        ):
            routing = await route_turn(
                "Solicitud actual del usuario:\n" + user_content,
                request_id=request_id,
                force_work=True,
                persona=persona,
            )
        if routing.mode != "work" or not routing.response.strip():
            raise store_error_type(
                "The Work Manager escalation did not produce a valid acknowledgement."
            )

    logger.info(
        "Alice request routing decision: request_id=%s mode=%s reason=%s",
        request_id,
        routing.mode,
        routing.reason,
    )

    if routing.mode != "work" and normal_result is None:
        try:
            normal_result = await run_agent_generation(
                agent_prompt,
                claim,
                output_type=str,
                request_id=request_id,
                interactive_tools_only=(routing.mode == "tools"),
            )
        except output_limit_errors as error:
            if routing_mode == "auto" and capacity_available:
                logger.warning(
                    "Alice Work Manager escalation: request_id=%s cause=%s "
                    "reason=interactive_turn_generation_limit mode=%s",
                    request_id,
                    type(error).__name__,
                    routing.mode,
                )
                routing = WorkRoutingDecision(
                    reason="El turno interactivo agotó su límite; continuar en Work Manager.",
                    mode="work",
                )
            else:
                raise

    return routing, normal_result

async def process_persistent_work_turn(
    *,
    store: Any,
    request: Any,
    claim: Any,
    work_claim: Any,
    agent_prompt: str,
    max_active: int,
    routing_mode: str,
    persona: str,
    inference_gate: Any,
    route_turn: Callable[..., Awaitable[WorkRoutingDecision]],
    run_agent_generation: Callable[..., Awaitable[Any]],
    complete_turn: Callable[..., Awaitable[Any]],
    enqueue_summary: Callable[..., Awaitable[Any]],
    start_background_work: Callable[..., Any],
    output_limit_errors: tuple[type[Exception], ...],
    capacity_error_type: type[Exception],
    store_error_type: type[Exception],
    logger: Any,
) -> str:
    """Route one persistent turn and persist either its normal answer or Work acceptance."""
    active_work_count = await store.count_active_work()
    capacity_available = active_work_count < max_active
    if not capacity_available:
        agent_prompt += (
            "\n\nBACKGROUND WORK CAPACITY: Alice already has "
            + str(active_work_count)
            + " active or waiting background works (limit "
            + str(max_active)
            + "). Do not start another work item. Explain this limit briefly "
            "and offer to continue with ordinary conversation."
        )

    routing, normal_result = await decide_persistent_turn(
        agent_prompt=agent_prompt,
        user_content=request.messages[0].content,
        request_id=request.request_id,
        claim=work_claim,
        routing_mode=routing_mode,
        capacity_available=capacity_available,
        persona=persona,
        inference_gate=inference_gate,
        route_turn=route_turn,
        run_agent_generation=run_agent_generation,
        output_limit_errors=output_limit_errors,
        store_error_type=store_error_type,
        logger=logger,
    )
    if routing.mode != "work":
        if not isinstance(normal_result, str) or not normal_result.strip():
            raise store_error_type("The agent returned an empty normal answer.")
        await complete_turn(
            store=store,
            claim=claim,
            content=normal_result,
            enqueue_summary=enqueue_summary,
        )
        return normal_result

    return await accept_persistent_work(
        store=store,
        request=request,
        claim=work_claim,
        acknowledgement=routing.response,
        agent_prompt=agent_prompt,
        max_active=max_active,
        run_agent_generation=run_agent_generation,
        start_background_work=start_background_work,
        enqueue_summary=enqueue_summary,
        capacity_error_type=capacity_error_type,
        store_error_type=store_error_type,
        logger=logger,
    )


async def resolve_work_resume_request(
    *,
    store: Any,
    conversation_id: UUID,
    user_content: str,
    parse_clarification: Callable[[str], Any],
    request_id: UUID | None,
    logger: Any,
) -> UUID | None:
    """Match an explicit clarification to exactly one waiting Work item."""
    explicit_clarification = parse_clarification(user_content)
    if explicit_clarification is None:
        return None

    requested_work_id, _ = explicit_clarification
    waiting = await store.waiting_work_items(conversation_id)
    candidates = waiting
    if requested_work_id is not None:
        candidates = [
            item for item in waiting
            if str(item["request_id"]).replace("-", "").lower().startswith(requested_work_id)
        ]
    elif len(waiting) == 1:
        candidates = waiting

    if len(candidates) == 1:
        return UUID(str(candidates[0]["request_id"]))

    logger.info(
        "Alice clarification was not linked: request_id=%s waiting_work_count=%d "
        "requested_work_id=%s",
        request_id,
        len(waiting),
        requested_work_id or "unspecified",
    )
    return None


async def process_persistent_work_request(
    *,
    store: Any,
    request: Any,
    claim: Any,
    agent_prompt: str,
    lease_seconds: int,
    resume_work: Callable[..., Awaitable[Any]],
    parse_clarification: Callable[[str], Any],
    start_background_work: Callable[..., Any],
    transition_context: Callable[[dict[str, Any]], tuple[str, str]],
    max_active: int,
    routing_mode: str,
    persona: str,
    inference_gate: Any,
    route_turn: Callable[..., Awaitable[WorkRoutingDecision]],
    run_agent_generation: Callable[..., Awaitable[Any]],
    complete_turn: Callable[..., Awaitable[Any]],
    enqueue_summary: Callable[..., Awaitable[Any]],
    output_limit_errors: tuple[type[Exception], ...],
    capacity_error_type: type[Exception],
    store_error_type: type[Exception],
    logger: Any,
) -> tuple[Any, str]:
    """Resume an explicitly clarified Work item or route a new persistent turn."""
    is_clarification = claim.resumes_request_id is not None
    parsed = parse_clarification(request.messages[0].content)
    clarification_text = (
        parsed[1]
        if is_clarification and parsed is not None
        else request.messages[0].content if is_clarification else None
    )
    resumed = await resume_work(
        store=store,
        request=request,
        claim=claim,
        clarification_text=clarification_text,
        is_clarification=is_clarification,
        lease_seconds=lease_seconds,
        start_work=start_background_work,
        transition_context=transition_context,
        logger=logger,
    )
    if resumed is not None:
        resumed_claim, _, content = resumed
        return resumed_claim, content

    content = await process_persistent_work_turn(
        store=store,
        request=request,
        claim=claim,
        work_claim=claim,
        agent_prompt=agent_prompt,
        max_active=max_active,
        routing_mode=routing_mode,
        persona=persona,
        inference_gate=inference_gate,
        route_turn=route_turn,
        run_agent_generation=run_agent_generation,
        complete_turn=complete_turn,
        enqueue_summary=enqueue_summary,
        start_background_work=start_background_work,
        output_limit_errors=output_limit_errors,
        capacity_error_type=capacity_error_type,
        store_error_type=store_error_type,
        logger=logger,
    )
    return claim, content


async def accept_persistent_work(
    *,
    store: Any,
    request: Any,
    claim: Any,
    acknowledgement: str,
    agent_prompt: str,
    max_active: int,
    run_agent_generation: Callable[..., Awaitable[Any]],
    start_background_work: Callable[..., Any],
    enqueue_summary: Callable[..., Awaitable[Any]],
    capacity_error_type: type[Exception],
    store_error_type: type[Exception],
    logger: Any,
) -> str:
    """Persist a routed Work objective or fall back to a normal capacity response."""
    if not acknowledgement.strip():
        raise store_error_type(
            "The Work Manager acknowledgement was empty; work was not accepted."
        )
    try:
        await store.start_work(
            claim,
            objective=request.messages[0].content,
            acknowledgement=acknowledgement,
            telegram_chat_id=request._telegram_chat_id,
            max_active=max_active,
        )
    except capacity_error_type:
        capacity_prompt = (
            agent_prompt
            + "\n\nBACKGROUND WORK CAPACITY: Alice reached the global "
            + str(max_active)
            + "-work limit while routing. Do not start another work item. "
            "Explain that existing work must finish first."
        )
        normal_result = await run_agent_generation(
            capacity_prompt,
            claim,
            output_type=str,
            request_id=request.request_id,
        )
        if not isinstance(normal_result, str) or not normal_result.strip():
            raise store_error_type("The agent returned an empty capacity response.")
        await store.complete_turn(claim, normal_result)
        await enqueue_summary(store, claim.conversation_id)
        return normal_result

    logger.info(
        "Alice Work Manager transition: request_id=%s state=processing "
        "phase_label=planning agent=light input_tokens=0 "
        "queue_wait_seconds=0.000",
        claim.request_id,
    )
    start_background_work(request=request, claim=claim)
    return acknowledgement

