"""Background Work Manager lifecycle helpers.

The module owns detached-task retention, durable-work recovery polling, and
Work-specific startup/shutdown. Execution remains behind app callbacks so the
runtime dependencies stay in main.py.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from typing import Any

from alice.work.prompts import _work_phase_plan


_background_work_tasks: set[asyncio.Task[Any]] = set()


def work_transition_context(state: dict[str, object]) -> tuple[str, str]:
    """Return the current Work phase label and its selected agent surface."""
    plan = _work_phase_plan(state)
    current = next((phase for phase in plan if phase.status == "in_progress"), None)
    if current is None:
        current = next((phase for phase in plan if phase.status == "pending"), None)
    if current is not None:
        return f"phase:{current.id}", "full" if current.needs_tools else "light"
    if state.get("phase_plan_version") in {1, 2}:
        return "planning", "light"
    return "legacy", "full"


def is_explicit_work_approval(value: str | None) -> bool:
    """Require an unambiguous confirmation token for a proposed side effect."""
    normalized = (value or "").strip().casefold().strip(" .,!¡¿?;:")
    return normalized in {"confirmo", "confirmo la accion", "confirmo la acción"}


def resolve_pending_write_action(
    clarification: str | None,
    pending_action: Any,
) -> tuple[dict[str, Any] | None, str | None]:
    """Resolve approval, cancellation, or a request for explicit clarification."""
    normalized = (clarification or "").strip().casefold().strip(" .,!¡¿?;:")
    action = pending_action if isinstance(pending_action, dict) else None
    if is_explicit_work_approval(clarification):
        return action, None
    if normalized == "cancelar":
        return None, None

    proposal = json.dumps(pending_action, ensure_ascii=False, indent=2)
    question = (
        "El trabajo está esperando autorización para esta acción. "
        "Responde CONFIRMO para ejecutar exactamente la acción o "
        "CANCELAR para descartarla.\n\nACCIÓN PROPUESTA:\n"
        + proposal
    )
    return None, question


def start_background_work_task(
    *,
    execute: Callable[..., Any],
    request: Any,
    claim: Any,
    clarification: str | None = None,
    approved_action: dict[str, Any] | None = None,
) -> asyncio.Task[Any]:
    """Create and retain a detached worker until its coroutine finishes."""
    task = asyncio.create_task(
        execute(
            request=request,
            claim=claim,
            clarification=clarification,
            approved_action=approved_action,
        ),
        name=f"alice-work-{claim.request_id}",
    )
    _background_work_tasks.add(task)
    task.add_done_callback(_background_work_tasks.discard)
    return task


def start_work_recovery_task(
    *,
    enabled: bool,
    store: Any,
    recover_loop: Callable[[Any], Any],
) -> asyncio.Task[Any] | None:
    """Start durable Work recovery only when the feature is explicitly enabled."""
    if not enabled:
        return None
    return asyncio.create_task(
        recover_loop(store),
        name="alice-work-recovery",
    )


async def shutdown_work_runtime(
    recovery_task: asyncio.Task[Any] | None,
) -> None:
    """Stop Work recovery and detached workers without affecting other app workers."""
    tasks = ([recovery_task] if recovery_task is not None else []) + list(_background_work_tasks)
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
    _background_work_tasks.clear()


async def recover_background_work_loop(
    store: Any,
    *,
    max_active: int,
    lease_seconds: int,
    start_work: Callable[..., Any],
    make_request: Callable[[str], Any],
    logger: Any,
) -> None:
    """Reclaim expired persisted work and resume it through the app callback."""
    while True:
        try:
            active_work = await store.count_active_work()
            recovery_capacity = max(0, max_active - active_work)
            recovered = (
                await store.claim_expired_work(
                    limit=min(10, recovery_capacity),
                    lease_seconds=lease_seconds,
                )
                if recovery_capacity
                else []
            )
            for item in recovered:
                request = make_request(item.user_content)
                start_work(request=request, claim=item.claim)
                logger.info(
                    "Alice recovered persisted work: request_id=%s source=%s",
                    item.claim.request_id,
                    item.source,
                )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logger.warning(
                "Alice background work recovery scan failed (%s).",
                type(error).__name__,
            )
        await asyncio.sleep(10)

async def renew_background_work_lease(
    store: Any,
    claim: Any,
    *,
    lease_seconds: int,
    store_error_type: type[Exception],
    logger: Any,
    owner_task: asyncio.Task[Any] | None = None,
) -> None:
    """Renew a detached work claim and stop its owner immediately if fenced out."""
    interval = max(15, min(60, lease_seconds // 3))
    while True:
        await asyncio.sleep(interval)
        try:
            await store.renew_work_lease(claim, lease_seconds=lease_seconds)
        except Exception as error:
            # A renewal failure does not prove the lease was stolen, but it
            # means this process can no longer prove ownership. Fail closed:
            # stop the owner before it can perform more work or side effects.
            logger.warning(
                "Alice background work lease could not be renewed: request_id=%s "
                "error=%s; cancelling the worker because ownership is uncertain.",
                claim.request_id,
                type(error).__name__,
            )
            if owner_task is not None and owner_task is not asyncio.current_task():
                owner_task.cancel("background work lease ownership uncertain")
            return

async def resume_existing_work(
    *,
    store: Any,
    request: Any,
    claim: Any,
    clarification_text: str | None,
    is_clarification: bool,
    lease_seconds: int,
    start_work: Callable[..., Any],
    transition_context: Callable[[dict[str, Any]], tuple[str, str]],
    logger: Any,
) -> tuple[Any, str | None, str] | None:
    """Resume an existing persisted Work item, including pending write approval."""
    resumed_claim = claim
    if is_clarification:
        resumed_claim = await store.resume_waiting_work(
            claim,
            clarification_text=clarification_text,
            lease_seconds=lease_seconds,
        )

    existing_work = await store.get_work(
        resumed_claim.conversation_id,
        resumed_claim.request_id,
    )
    if existing_work is None:
        return None

    await store.renew_work_lease(resumed_claim, lease_seconds=lease_seconds)
    existing_state = (
        dict(existing_work["work_state"])
        if isinstance(existing_work["work_state"], dict)
        else {}
    )
    pending_actions = existing_state.get("pending_write_action")
    approved_action: dict[str, Any] | None = None
    resume_worker = True

    if is_clarification and isinstance(pending_actions, list) and pending_actions:
        pending_action = pending_actions[0]
        approved_action, approval_question = resolve_pending_write_action(
            clarification_text, pending_action
        )
        if approval_question is not None:
            await store.pause_work(
                resumed_claim,
                approval_question,
                pending_action=[pending_action] if isinstance(pending_action, dict) else [],
            )
            phase_label, agent = transition_context(existing_state)
            logger.info(
                "Alice Work Manager transition: request_id=%s state=waiting "
                "phase_label=%s agent=%s input_tokens=0 queue_wait_seconds=%.3f",
                resumed_claim.request_id,
                phase_label,
                agent,
                0.0,
            )
            resume_worker = False
            content = "Necesito una respuesta explícita: CONFIRMO o CANCELAR."

    if resume_worker:
        # Keep an approved action in durable state until LangGraph has had a
        # chance to execute it. Clearing it before the worker starts creates a
        # crash window: recovery would lose the user's approval even though
        # the graph may not yet have reached the tool node. A declined action
        # is safe to clear immediately because it must never be executed.
        if (
            is_clarification
            and isinstance(pending_actions, list)
            and pending_actions
            and approved_action is None
        ):
            await store.save_work_checkpoint(
                resumed_claim,
                state_updates={"pending_write_action": None},
            )
        start_work(
            request=request,
            claim=resumed_claim,
            clarification=clarification_text,
            approved_action=approved_action,
        )
        phase_label, agent = transition_context(existing_state)
        logger.info(
            "Alice Work Manager transition: request_id=%s state=processing "
            "phase_label=%s agent=%s input_tokens=0 queue_wait_seconds=0.000",
            resumed_claim.request_id,
            phase_label,
            agent,
        )
        content = (
            "Aclaración recibida. Retomo el trabajo en segundo plano."
            if is_clarification
            else "Estoy retomando el trabajo. Te entregaré los resultados cuando termine."
        )

    return resumed_claim, clarification_text, content

