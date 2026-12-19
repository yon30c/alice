"""Execution engines for Alice Work background and legacy jobs."""

from __future__ import annotations

import asyncio
import json
from typing import Any, Awaitable, Callable

SIDE_EFFECT_TOOL_NAMES = frozenset(
    {
        "configure_reminder", "disable_reminder", "add_rss_feed", "remove_rss_feed",
        "remember_memory", "update_memory", "forget_memory", "clear_memory",
        "create_calendar_event", "update_calendar_event", "cancel_calendar_event", "delete_calendar_event",
        "create_nextcloud_task", "update_nextcloud_task", "cancel_nextcloud_task",
        "complete_nextcloud_task", "delete_nextcloud_task",
        "create_nextcloud_folder", "upload_nextcloud_text_file", "move_nextcloud_file",
        "delete_nextcloud_file", "send_nextcloud_file_to_telegram",
    }
)

def read_only_worker_tools(tools: Any) -> list[Any]:
    """Return only tools explicitly absent from the side-effect denylist."""
    return [tool for tool in tools if getattr(tool, "name", None) not in SIDE_EFFECT_TOOL_NAMES]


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


class BackgroundWriteApprovalRequired(RuntimeError):
    """A work phase proposed a side effect that requires the user's confirmation."""

    def __init__(self, actions: list[dict[str, Any]]) -> None:
        self.actions = actions
        super().__init__("A background phase proposed a side-effecting tool call.")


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
            owner_task=asyncio.current_task(),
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
                phase_managed = (
                    state.get("orchestrator") == "langgraph"
                    or state.get("phase_plan_version") in {1, 2}
                )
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
                    clarification=clarification,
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
