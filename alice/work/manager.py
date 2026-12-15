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


async def execute_background_work(
    *,
    store: Any,
    request: Any,
    claim: Any,
    clarification: str | None = None,
    approved_action: dict[str, Any] | None = None,
    lease_seconds: int,
    store_error_type: type[Exception],
    logger: Any,
    inference_priority: Any,
    inference_queue_wait: Any,
    background_scope: Callable[..., Any],
    renew_lease: Callable[..., Awaitable[None]],
    work_generation_prompt: Callable[..., str],
    current_local_time_context: Callable[[], str],
    run_agent_generation: Callable[..., Awaitable[Any]],
    generation_result_type: type,
    run_work_manager: Callable[..., Awaitable[str]],
    work_phase_plan: Callable[[dict[str, Any]], list[Any]],
    last_generation_agent: Any,
    last_generation_input_tokens: Any,
    last_generation_queue_wait: Any,
) -> None:
    """Run one persisted Work item using dependencies supplied by the app runtime."""
    # asyncio.create_task copies the caller's ContextVars. A work task can be
    # created while the router holds an INTERACTIVE inference reservation; it
    # must not inherit that reservation or bypass InferenceGate for its phases.
    priority_token = inference_priority.set(None)
    queue_wait_token = inference_queue_wait.set(0.0)
    heartbeat_task = asyncio.create_task(
        renew_lease(
            store,
            claim,
            lease_seconds=lease_seconds,
            store_error_type=store_error_type,
            logger=logger,
        ),
        name=f"alice-work-lease-{claim.request_id}",
    )
    try:
        with background_scope(approved_action=approved_action):
            try:
                work = await store.get_work(claim.conversation_id, claim.request_id)
                if work is None:
                    raise store_error_type("The persisted background work state is unavailable.")
                state = work["work_state"] if isinstance(work["work_state"], dict) else {}
                phase_managed = state.get("phase_plan_version") in {1, 2}
                initial: generation_result_type | None = None
                if not phase_managed:
                    continuation_prompt = work_generation_prompt(
                        str(work["objective"]),
                        state,
                        time_context=current_local_time_context(),
                    )
                    if clarification:
                        continuation_prompt += "\n\nUSER CLARIFICATION:\n" + clarification
                        if clarification.strip().casefold().strip(" .,!¡¿?;:") == "cancelar":
                            continuation_prompt += (
                                "\n\nThe user declined the proposed side effect. Do not retry it; "
                                "continue only with a read-only alternative or ask for a different direction."
                            )
                    initial = await run_agent_generation(
                        continuation_prompt,
                        claim,
                        output_type=generation_result_type,
                        request_id=claim.request_id,
                        phase_label="legacy",
                    )
                    if not isinstance(initial, generation_result_type):
                        raise store_error_type("The legacy work generator returned invalid output.")

                await run_work_manager(
                    request=request,
                    claim=claim,
                    initial=initial,
                    create_work=False,
                )
                final_status = await store.get_request_status(
                    claim.conversation_id, claim.request_id
                )
                final_work = await store.get_work(
                    claim.conversation_id, claim.request_id
                )
                final_state = (
                    final_work["work_state"]
                    if final_work is not None and isinstance(final_work["work_state"], dict)
                    else {}
                )
                final_plan = work_phase_plan(final_state)
                active_phase = next(
                    (phase for phase in final_plan if phase.status == "in_progress"),
                    None,
                )
                phase_label = (
                    f"phase:{active_phase.id}" if active_phase is not None
                    else "finalization" if final_status == "completed"
                    else "work"
                )
                logger.info(
                    "Alice Work Manager transition: request_id=%s state=%s "
                    "phase_label=%s agent=%s input_tokens=%d queue_wait_seconds=%.3f",
                    claim.request_id,
                    final_status,
                    phase_label,
                    last_generation_agent.get(),
                    last_generation_input_tokens.get(),
                    last_generation_queue_wait.get(),
                )
            except BackgroundWriteApprovalRequired as error:
                proposed_action = error.actions[0]
                question = build_write_approval_question(proposed_action)
                await store.pause_work(
                    claim, question, pending_action=[proposed_action]
                )
                logger.info(
                    "Alice Work Manager transition: request_id=%s state=waiting "
                    "phase_label=tool-approval agent=%s input_tokens=%d "
                    "queue_wait_seconds=%.3f",
                    claim.request_id,
                    last_generation_agent.get(),
                    last_generation_input_tokens.get(),
                    last_generation_queue_wait.get(),
                )
    except asyncio.CancelledError:
        logger.info(
            "Alice background work task stopped during shutdown; persisted lease remains "
            "available for later recovery: request_id=%s",
            claim.request_id,
        )
        raise
    except Exception as error:
        logger.exception(
            "Alice background work execution failed: request_id=%s error=%s",
            claim.request_id,
            type(error).__name__,
        )
        try:
            await store.fail_work(
                claim,
                error_code="background_work_error",
                failure_message=(
                    "No pude completar el trabajo por un error interno. "
                    "Conservé los checkpoints confirmados para poder reintentarlo."
                ),
            )
            logger.info(
                "Alice Work Manager transition: request_id=%s state=failed "
                "phase_label=worker agent=unknown input_tokens=0 queue_wait_seconds=%.3f",
                claim.request_id,
                last_generation_queue_wait.get(),
            )
        except Exception as persistence_error:
            logger.exception(
                "Alice could not persist background work failure: request_id=%s error=%s",
                claim.request_id,
                type(persistence_error).__name__,
            )
    finally:
        heartbeat_task.cancel()
        await asyncio.gather(heartbeat_task, return_exceptions=True)
        inference_queue_wait.reset(queue_wait_token)
        inference_priority.reset(priority_token)

async def run_legacy_work_manager(
    *,
    store: Any,
    request: Any,
    claim: Any,
    objective: str,
    initial: Any,
    run_agent_generation: Callable[..., Awaitable[Any]],
    work_generation_prompt: Callable[..., str],
    current_local_time_context: Callable[[], str],
    generation_result_type: type,
    incomplete_error_type: type[Exception],
    state_error_type: type[Exception],
    enqueue_summary: Callable[..., Awaitable[Any]],
    lease_seconds: int,
) -> str:
    """Preserve the original persisted Work cycle for legacy work rows."""
    if initial is None:
        initial = await run_agent_generation(
            work_generation_prompt(
                objective,
                {},
                time_context=current_local_time_context(),
            ),
            claim,
            output_type=generation_result_type,
            request_id=request.request_id,
            phase_label="legacy",
        )
    if not isinstance(initial, generation_result_type):
        raise state_error_type("The agent returned an invalid initial work decision.")
    decision = initial

    while True:
        if decision.decision == "plan":
            raise incomplete_error_type("Legacy work cannot switch to phase planning implicitly.")
        if decision.decision == "continue":
            previous_work = await store.get_work(claim.conversation_id, claim.request_id)
            previous_state = (
                previous_work["work_state"]
                if previous_work is not None and isinstance(previous_work["work_state"], dict)
                else {}
            )
            previous_progress = previous_state.get("progress", [])
            previous_results = previous_state.get("results", [])
            last_progress = previous_progress[-1] if isinstance(previous_progress, list) and previous_progress else None
            last_result = previous_results[-1] if isinstance(previous_results, list) and previous_results else None
            repeats_progress = not decision.progress or decision.progress == last_progress
            repeats_result = not decision.result or decision.result == last_result
            if decision.next_step == previous_state.get("next_step") and repeats_progress and repeats_result:
                failure_message = (
                    "Detuve el trabajo porque la última generación no produjo "
                    "progreso ni un resultado nuevo. Puedes pedirme que lo reorganice."
                )
                await store.fail_work(
                    claim, error_code="work_no_progress", failure_message=failure_message
                )
                return failure_message

        await store.save_work_checkpoint(
            claim,
            progress=decision.progress,
            result=decision.result[:2000] if decision.result else None,
            next_step=decision.next_step,
            progress_message=decision.progress,
        )
        if decision.decision == "complete":
            final_answer = decision.final_answer or ""
            await store.complete_turn(claim, final_answer)
            await enqueue_summary(store, claim.conversation_id)
            return final_answer
        if decision.decision == "ask_user":
            question = decision.question or ""
            await store.pause_work(claim, question)
            return question
        if decision.decision == "fail":
            reason = decision.failure_reason or "Alice encontró un impedimento."
            failure_message = f"No pude completar la tarea: {reason}"
            await store.fail_work(
                claim, error_code="work_blocked", failure_message=failure_message
            )
            return failure_message

        work = await store.get_work(claim.conversation_id, claim.request_id)
        if work is None:
            raise state_error_type("The persisted work state could not be read.")
        await store.renew_work_lease(claim, lease_seconds=lease_seconds)
        next_prompt = work_generation_prompt(
            str(work["objective"]),
            work["work_state"] if isinstance(work["work_state"], dict) else {},
            time_context=current_local_time_context(),
        )
        next_result = await run_agent_generation(
            next_prompt,
            claim,
            output_type=generation_result_type,
            request_id=request.request_id,
            phase_label="legacy",
        )
        if not isinstance(next_result, generation_result_type):
            raise state_error_type("The agent returned an invalid work decision.")
        if next_result.decision == "plan":
            raise incomplete_error_type("Legacy work cannot switch to phase planning implicitly.")
        decision = next_result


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

