"""Execution loop for Alice Work's persisted phase plans.

This module is deliberately isolated from the API module. Runtime-specific
services are injected by the thin adapter in alice.main.
"""

from __future__ import annotations

import json
import logging
from typing import Any

from pydantic_ai.exceptions import OutputTokenLimitExceeded, UsageLimitExceeded

from alice.config import (
    WORK_LEASE_SECONDS,
    WORK_PLAN_MAX_TOKENS,
    WORK_PHASE_MAX_ATTEMPTS,
    WORK_PHASE_MAX_TOKENS,
    WORK_PHASE_RESULT_MAX_CHARS,
    WORK_FINAL_RESPONSE_MAX_CHARS,
)
from alice.api.context import phase_conversation_context, enqueue_summary_if_needed
from alice.conversations import ConversationStoreError
from alice.summaries import estimate_tokens
from alice.work.subagents import (
    SubagentRecord,
    validate_task_graph,
)
from alice.work.models import (
    WorkGenerationIncomplete,
    WorkPhase,
    PlanOutput,
    PhaseOutput,
    FinalOutput,
    WORK_MAX_PHASES,
)
from alice.work.plan import sanitize_work_plan
from alice.work.prompts import (
    _work_phase_plan,
    _work_agent_prompt_budget,
    _work_generation_prompt,
    _work_finalization_prompt,
)
from alice.work.results import assemble_phase_response
from alice.work.phase_results import build_phase_decision, update_phase_progress
from alice.work.phase_errors import (
    classify_phase_failure,
    normalize_phase_failure_category,
)

logger = logging.getLogger(__name__)


async def run_phase_work_manager(
    *, request: Any, claim: Any, objective: str, initial: Any,
    store: Any, run_agent_generation: Any, current_local_time_context: Any,
    run_subagent_batch: Any = None,
    run_subagent_recovery: Any = None,
) -> str:
    """Plan with a small schema, execute dedicated phase outputs, then consolidate."""
    work = await store.get_work(claim.conversation_id, claim.request_id)
    if work is None:
        raise ConversationStoreError("The persisted work state could not be read.")
    state = work["work_state"] if isinstance(work["work_state"], dict) else {}

    if not _work_phase_plan(state):
        previous_failure_category: str | None = None
        plan: list[WorkPhase] | None = None
        await store.renew_work_lease(claim, lease_seconds=WORK_LEASE_SECONDS)
        for planning_attempt in range(2):
            try:
                plan_output = await run_agent_generation(
                    _work_generation_prompt(
                        objective,
                        state,
                        planning_failure_category=previous_failure_category,
                        conversation_context=await phase_conversation_context(store, claim.conversation_id, estimate_tokens),
                        prompt_budget_tokens=_work_agent_prompt_budget(
                            max_tokens=WORK_PLAN_MAX_TOKENS, needs_tools=False
                        ),
                        time_context=current_local_time_context(),
                    ),
                    claim,
                    output_type=PlanOutput,
                    request_id=request.request_id,
                    max_tokens=WORK_PLAN_MAX_TOKENS,
                    phase_label="planning",
                    agent_mode="light",
                )
                if not isinstance(plan_output, PlanOutput):
                    raise WorkGenerationIncomplete("The planner returned an invalid plan.")
                plan = sanitize_work_plan(plan_output)
                if len(plan_output.phases) > WORK_MAX_PHASES:
                    logger.info(
                        "Alice Work Manager plan sanitized: request_id=%s supplied_phases=%d "
                        "kept_phases=%d",
                        str(request.request_id),
                        len(plan_output.phases),
                        len(plan),
                    )
                break
            except (
                OutputTokenLimitExceeded,
                WorkGenerationIncomplete,
                UsageLimitExceeded,
                TimeoutError,
            ) as error:
                category = getattr(error, "failure_category", None)
                if category not in {"campo vacío", "demasiadas fases", "JSON inválido", "timeout"}:
                    category = "timeout" if isinstance(error, TimeoutError) else "JSON inválido"
                previous_failure_category = category
                logger.warning(
                    "Alice Work Manager planning failed: request_id=%s phase_label=planning "
                    "attempt=%d/2 category=%s finish_reason=%s prompt_tokens=%s output_tokens=%s "
                    "requests=%s input_tokens_by_request=%s validation_errors=%s error=%s",
                    str(request.request_id),
                    planning_attempt + 1,
                    category,
                    getattr(error, "finish_reason", None) or "unavailable",
                    getattr(error, "prompt_tokens", None)
                    if getattr(error, "prompt_tokens", None) is not None else "unavailable",
                    getattr(error, "output_tokens", None)
                    if getattr(error, "output_tokens", None) is not None else "unavailable",
                    getattr(error, "usage_requests", "unavailable"),
                    json.dumps(
                        getattr(error, "input_tokens_by_request", []),
                        separators=(",", ":"),
                    ),
                    json.dumps(
                        getattr(error, "validation_errors", []),
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    type(error).__name__,
                )
                if planning_attempt == 1:
                    failure_message = (
                        "No pude continuar con la tarea porque falló la planificación "
                        "después de dos generaciones. No se inició ninguna fase; "
                        "puedes reintentarlo con una descripción más concreta."
                    )
                    await store.fail_work(
                        claim,
                        error_code="work_plan_failed",
                        failure_message=failure_message,
                    )
                    return failure_message
        if not plan:
            raise ConversationStoreError("The phase planner completed without a plan.")
        plan[0].status = "in_progress"
        await store.save_work_checkpoint(
            claim,
            state_updates={
                "plan": [phase.model_dump(mode="json") for phase in plan],
                "phase_attempts": {},
                "phase_results": {},
                "phase_signatures": {},
                "phase_failure_categories": {},
                "phase_agent_escalated": {},
            },
        )

    while True:
        work = await store.get_work(claim.conversation_id, claim.request_id)
        if work is None:
            raise ConversationStoreError("The persisted work state could not be read.")
        state = work["work_state"] if isinstance(work["work_state"], dict) else {}
        plan = _work_phase_plan(state)
        if not plan:
            raise ConversationStoreError("The persisted phase plan is invalid.")

        current = next((phase for phase in plan if phase.status == "in_progress"), None)
        if current is None:
            pending = next((phase for phase in plan if phase.status == "pending"), None)
            if pending is not None:
                pending.status = "in_progress"
                current = pending
                await store.save_work_checkpoint(
                    claim,
                    state_updates={"plan": [phase.model_dump(mode="json") for phase in plan]},
                )
            else:
                if any(phase.status != "done" for phase in plan):
                    raise WorkGenerationIncomplete("The phase plan has no runnable phase.")
                await store.renew_work_lease(claim, lease_seconds=WORK_LEASE_SECONDS)
                final_output = await run_agent_generation(
                    _work_finalization_prompt(
                        str(work["objective"]),
                        state,
                        prompt_budget_tokens=_work_agent_prompt_budget(
                            max_tokens=WORK_PHASE_MAX_TOKENS, needs_tools=False
                        ),
                        time_context=current_local_time_context(),
                    ),
                    claim,
                    output_type=FinalOutput,
                    request_id=request.request_id,
                    max_tokens=WORK_PHASE_MAX_TOKENS,
                    phase_label="finalization",
                    agent_mode="light",
                )
                if not isinstance(final_output, FinalOutput) or not final_output.synthesis.strip():
                    raise WorkGenerationIncomplete("The final synthesis returned no answer.")
                synthesis = final_output.synthesis.strip()
                combined_response, assembled_body, response_truncated = assemble_phase_response(
                    plan,
                    state.get("phase_results", {}),
                    synthesis,
                    max_chars=WORK_FINAL_RESPONSE_MAX_CHARS,
                )
                # The transcript is the durable user-facing result; never replace
                # the complete phase body with its short synthesis.
                final_answer = combined_response
                await store.save_work_checkpoint(
                    claim,
                    state_updates={
                        "assembled_body": assembled_body,
                        "final_synthesis": synthesis,
                        "final_response_truncated": False,
                        "final_response_exceeds_soft_limit": response_truncated,
                    },
                )
                await store.complete_turn(claim, final_answer)
                await enqueue_summary_if_needed(store, claim.conversation_id)
                return final_answer

        attempts = state.get("phase_attempts", {})
        attempts = dict(attempts) if isinstance(attempts, dict) else {}
        failure_categories = state.get("phase_failure_categories", {})
        failure_categories = dict(failure_categories) if isinstance(failure_categories, dict) else {}
        previous_category = normalize_phase_failure_category(
            failure_categories.get(str(current.id))
        )
        escalated_phases = state.get("phase_agent_escalated", {})
        escalated_phases = dict(escalated_phases) if isinstance(escalated_phases, dict) else {}
        phase_escalated = bool(escalated_phases.get(str(current.id), False))
        agent_used = "full" if current.needs_tools or phase_escalated else "light"
        phase_prompt_budget = _work_agent_prompt_budget(
            max_tokens=WORK_PHASE_MAX_TOKENS,
            needs_tools=agent_used == "full",
        )
        phase_prompt = _work_generation_prompt(
            str(work["objective"]),
            state,
            previous_failure_category=(
                previous_category if isinstance(previous_category, str) else None
            ),
            needs_tools=current.needs_tools or phase_escalated,
            conversation_context=await phase_conversation_context(store, claim.conversation_id, estimate_tokens),
            prompt_budget_tokens=phase_prompt_budget,
            time_context=current_local_time_context(),
        )
        if current.subagents:
            if run_subagent_batch is None:
                raise ConversationStoreError(
                    "The phase plan requires subagents, but no subagent runner is configured."
                )
            runs_by_phase = state.get("subagent_runs", {})
            runs_by_phase = dict(runs_by_phase) if isinstance(runs_by_phase, dict) else {}
            raw_records = runs_by_phase.get(str(current.id), [])
            if not isinstance(raw_records, list):
                raw_records = []
            previous_records = [
                SubagentRecord.model_validate(item)
                for item in raw_records
                if isinstance(item, dict)
            ]

            async def persist_subagent_records(records: list[dict[str, object]]) -> None:
                latest_work = await store.get_work(claim.conversation_id, claim.request_id)
                if latest_work is None:
                    raise ConversationStoreError(
                        "The work state disappeared while a subagent was running."
                    )
                latest_state = (
                    latest_work["work_state"]
                    if isinstance(latest_work["work_state"], dict)
                    else {}
                )
                latest_runs = latest_state.get("subagent_runs", {})
                latest_runs = dict(latest_runs) if isinstance(latest_runs, dict) else {}
                latest_runs[str(current.id)] = records
                await store.save_work_checkpoint(
                    claim,
                    state_updates={"subagent_runs": latest_runs},
                )

            await store.renew_work_lease(claim, lease_seconds=WORK_LEASE_SECONDS)
            subagent_records = await run_subagent_batch(
                current.subagents,
                claim=claim,
                request_id=request.request_id,
                previous_records=previous_records,
                persist=persist_subagent_records,
            )
            incomplete_workers = [
                record for record in subagent_records
                if record.status != "completed" or record.output is None
            ]
            if incomplete_workers:
                failed_ids = {record.task.id for record in incomplete_workers}
                worker_status = [
                    {
                        "id": record.task.id,
                        "status": record.status,
                        "attempts": record.attempts,
                        "error": record.error,
                    }
                    for record in incomplete_workers
                ]
                recovery_rounds = state.get("subagent_recovery_rounds", {})
                recovery_rounds = (
                    dict(recovery_rounds) if isinstance(recovery_rounds, dict) else {}
                )
                recovery_count = int(recovery_rounds.get(str(current.id), 0))
                if recovery_count < 1 and run_subagent_recovery is not None:
                    recovery = await run_subagent_recovery(
                        [record.task for record in incomplete_workers],
                        records=subagent_records,
                        claim=claim,
                        request_id=request.request_id,
                    )
                    if recovery.decision == "ask_user":
                        question = recovery.question or recovery.reason
                        await store.pause_work(claim, question)
                        return question
                    if recovery.decision == "retry":
                        replacements = {task.id: task for task in recovery.retry_tasks}
                        current_tasks = {task.id: task for task in current.subagents}
                        recovery_error: str | None = None
                        if set(replacements) != failed_ids:
                            recovery_error = (
                                "The recovery plan must replace exactly the failed subagents."
                            )
                        elif any(
                            replacements[task_id] == current_tasks[task_id]
                            for task_id in failed_ids
                        ):
                            recovery_error = (
                                "The recovery plan did not materially revise failed task briefs."
                            )
                        revised_tasks = [
                            replacements.get(task.id, task)
                            for task in current.subagents
                        ]
                        if recovery_error is None:
                            try:
                                validate_task_graph(revised_tasks)
                            except ValueError as error:
                                recovery_error = str(error)
                        if recovery_error is not None:
                            failure_message = (
                                "No pude recuperar los subagentes porque el plan de "
                                "redelegación no era válido: " + recovery_error
                            )
                            await store.fail_work(
                                claim,
                                error_code="work_subagent_recovery_invalid",
                                failure_message=failure_message,
                            )
                            return failure_message

                        current.subagents = revised_tasks
                        recovery_rounds[str(current.id)] = recovery_count + 1
                        await store.save_work_checkpoint(
                            claim,
                            state_updates={
                                "plan": [phase.model_dump(mode="json") for phase in plan],
                                "subagent_recovery_rounds": recovery_rounds,
                            },
                        )
                        logger.warning(
                            "Alice Work Manager subagents redelegated: request_id=%s phase_id=%s "
                            "failed_workers=%s reason=%s",
                            str(request.request_id),
                            current.id,
                            json.dumps(sorted(failed_ids), separators=(",", ":")),
                            recovery.reason,
                        )
                        continue

                failure_message = (
                    f"No pude completar la fase {current.id} ({current.title}): "
                    f"{len(incomplete_workers)} subagente(s) siguieron fallando después "
                    "de la oportunidad de recuperación. Los estados y resultados parciales "
                    "quedaron guardados."
                )
                await store.fail_work(
                    claim,
                    error_code="work_subagent_failed",
                    failure_message=failure_message,
                )
                logger.error(
                    "Alice Work Manager subagent batch failed: request_id=%s phase_id=%s workers=%s",
                    str(request.request_id),
                    current.id,
                    json.dumps(worker_status, ensure_ascii=False, separators=(",", ":")),
                )
                return failure_message

            child_results = [
                {
                    "id": record.task.id,
                    "title": record.task.title,
                    "acceptance_criteria": record.task.acceptance_criteria,
                    "summary": record.output.summary,
                    "artifacts": record.output.artifacts,
                    "verification": record.output.verification,
                    "tool_trace": [
                        call.model_dump(mode="json") for call in record.tool_trace
                    ],
                }
                for record in subagent_records
                if record.output is not None
            ]
            child_results_json = json.dumps(
                child_results, ensure_ascii=False, separators=(",", ":")
            )[:6000]
            phase_prompt += (
                "\n\nCOMPLETED SPECIALIST RESULTS (JSON):\n"
                + child_results_json
                + "\nIntegrate these results into the phase result. Check each worker's "
                "acceptance_criteria against its artifacts, verification, and runtime tool_trace. "
                "Preserve the distinction between model-reported verification and actual tool calls. "
                "Do not claim tests or checks passed unless the evidence above says they ran. "
                "If a criterion is unsupported, do not mark the phase complete."
            )

        included_dependency_ids = [
            phase.id for phase in plan
            if phase.id in current.depends_on and phase.status == "done" and phase.summary
        ]
        await store.renew_work_lease(claim, lease_seconds=WORK_LEASE_SECONDS)
        try:
            phase_output = await run_agent_generation(
                phase_prompt,
                claim,
                output_type=PhaseOutput,
                request_id=request.request_id,
                max_tokens=WORK_PHASE_MAX_TOKENS,
                phase_label=f"phase:{current.id}",
                agent_mode=agent_used,
            )
            if not isinstance(phase_output, PhaseOutput):
                raise WorkGenerationIncomplete("The phase generator returned invalid output.")
            if not phase_output.question and not phase_output.step_summary:
                error = WorkGenerationIncomplete("The step summary is empty.")
                error.failure_category = "campo vacío"
                error.finish_reason = phase_output._generation_finish_reason
                error.output_tokens = phase_output._generation_output_tokens
                error.usage_requests = phase_output._generation_requests
                error.input_tokens_by_request = phase_output._generation_input_tokens_by_request
                raise error
        except (
            OutputTokenLimitExceeded,
            UsageLimitExceeded,
            TimeoutError,
            WorkGenerationIncomplete,
        ) as error:
            attempt_number = int(attempts.get(str(current.id), 0)) + 1
            attempts[str(current.id)] = attempt_number
            category = classify_phase_failure(error)
            failure_categories[str(current.id)] = category
            error_input_tokens = getattr(error, "input_tokens_by_request", [])
            if not isinstance(error_input_tokens, list):
                error_input_tokens = []
            if not error_input_tokens:
                prompt_tokens = getattr(error, "prompt_tokens", None)
                if type(prompt_tokens) is int:
                    error_input_tokens = [prompt_tokens]
            logger.warning(
                "Alice Work Manager phase attempt failed: phase_label=%s agent=%s attempt=%d "
                "category=%s finish_reason=%s prompt_tokens=%s output_tokens=%s requests=%s "
                "input_tokens=%d input_tokens_by_request=%s dependencies_included=%s "
                "validation_errors=%s",
                f"phase:{current.id}",
                agent_used,
                attempt_number,
                category,
                getattr(error, "finish_reason", None) or "unavailable",
                getattr(error, "prompt_tokens", None)
                if getattr(error, "prompt_tokens", None) is not None else "unavailable",
                getattr(error, "output_tokens", None)
                if getattr(error, "output_tokens", None) is not None else "unavailable",
                getattr(error, "usage_requests", "unavailable"),
                sum(token_count for token_count in error_input_tokens if type(token_count) is int),
                json.dumps(error_input_tokens, separators=(",", ":")),
                json.dumps(included_dependency_ids, separators=(",", ":")),
                json.dumps(
                    getattr(error, "validation_errors", []),
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
            )
            if agent_used == "light" and attempt_number >= WORK_PHASE_MAX_ATTEMPTS:
                escalated_phases[str(current.id)] = True
                logger.warning(
                    "Alice Work Manager phase escalated: phase_label=%s from_agent=light "
                    "to_agent=full reason=light_attempts_exhausted",
                    f"phase:{current.id}",
                )
            await store.save_work_checkpoint(
                claim,
                state_updates={
                    "phase_attempts": attempts,
                    "phase_failure_categories": failure_categories,
                    "phase_agent_escalated": escalated_phases,
                },
            )
            if attempt_number >= WORK_PHASE_MAX_ATTEMPTS and agent_used == "light":
                continue
            if attempt_number >= (
                WORK_PHASE_MAX_ATTEMPTS + 1 if phase_escalated else WORK_PHASE_MAX_ATTEMPTS
            ):
                failure_message = (
                    f"No pude completar la fase {current.id} ({current.title}) tras "
                    f"{WORK_PHASE_MAX_ATTEMPTS} generaciones incompletas. "
                    "Los checkpoints confirmados se conservaron."
                )
                await store.fail_work(
                    claim,
                    error_code="work_phase_attempts_exhausted",
                    failure_message=failure_message,
                )
                return failure_message
            continue

        phase_input_tokens = sum(phase_output._generation_input_tokens_by_request)
        logger.info(
            "Alice Work Manager phase generation: phase_label=%s agent=%s requests=%d "
            "input_tokens=%d input_tokens_by_request=%s dependencies_included=%s",
            f"phase:{current.id}",
            agent_used,
            phase_output._generation_requests,
            phase_input_tokens,
            json.dumps(
                phase_output._generation_input_tokens_by_request,
                separators=(",", ":"),
            ),
            json.dumps(included_dependency_ids, separators=(",", ":")),
        )
        if (
            agent_used == "light"
            and phase_output.question
            and not phase_output.phase_done
        ):
            question_requires_tools = phase_output.question.strip().startswith("NEEDS_TOOLS:")
            attempts[str(current.id)] = max(
                int(attempts.get(str(current.id), 0)) + 1,
                WORK_PHASE_MAX_ATTEMPTS,
            )
            escalated_phases[str(current.id)] = True
            await store.save_work_checkpoint(
                claim,
                state_updates={
                    "phase_attempts": attempts,
                    "phase_agent_escalated": escalated_phases,
                    "phase_failure_categories": failure_categories,
                },
            )
            logger.warning(
                "Alice Work Manager phase escalated: phase_label=%s from_agent=light "
                "to_agent=full reason=%s requests=%d input_tokens_by_request=%s",
                f"phase:{current.id}",
                "tool_required" if question_requires_tools else "light_agent_question",
                phase_output._generation_requests,
                json.dumps(
                    phase_output._generation_input_tokens_by_request,
                    separators=(",", ":"),
                ),
            )
            continue

        decision, phase_result_content, notes_for_user = build_phase_decision(
            phase_output, state
        )

        phase_results, phase_step_summaries = update_phase_progress(
            state,
            current.id,
            phase_output,
            phase_result_content,
            max_result_chars=WORK_PHASE_RESULT_MAX_CHARS,
        )

        if decision.phase_done and not decision.result.strip():
            attempt_number = int(attempts.get(str(current.id), 0)) + 1
            attempts[str(current.id)] = attempt_number
            failure_categories[str(current.id)] = "campo vacío"
            logger.warning(
                "Alice Work Manager phase attempt failed: phase_label=%s agent=%s attempt=%d "
                "category=campo vacío finish_reason=%s output_tokens=%s requests=%s "
                "input_tokens_by_request=%s validation_errors=[]",
                f"phase:{current.id}",
                agent_used,
                attempt_number,
                phase_output._generation_finish_reason or "unavailable",
                phase_output._generation_output_tokens
                if phase_output._generation_output_tokens is not None else "unavailable",
                phase_output._generation_requests,
                json.dumps(
                    phase_output._generation_input_tokens_by_request,
                    separators=(",", ":"),
                ),
            )
            await store.save_work_checkpoint(
                claim,
                state_updates={
                    "phase_attempts": attempts,
                    "phase_failure_categories": failure_categories,
                    "phase_results": phase_results,
                },
            )
            if agent_used == "light" and attempt_number >= WORK_PHASE_MAX_ATTEMPTS:
                escalated_phases[str(current.id)] = True
                await store.save_work_checkpoint(
                    claim,
                    state_updates={"phase_agent_escalated": escalated_phases},
                )
                logger.warning(
                    "Alice Work Manager phase escalated: phase_label=%s from_agent=light "
                    "to_agent=full reason=empty_result",
                    f"phase:{current.id}",
                )
                continue
            if attempt_number >= (
                WORK_PHASE_MAX_ATTEMPTS + 1 if phase_escalated else WORK_PHASE_MAX_ATTEMPTS
            ):
                failure_message = (
                    f"No pude completar la fase {current.id} ({current.title}) porque "
                    "el campo result llegó vacío tras varios intentos."
                )
                await store.fail_work(
                    claim,
                    error_code="work_phase_attempts_exhausted",
                    failure_message=failure_message,
                )
                return failure_message
            continue

        if decision.decision == "ask_user":
            signatures = state.get("phase_signatures", {})
            signatures = dict(signatures) if isinstance(signatures, dict) else {}
            signatures[str(current.id)] = {
                "phase_id": current.id,
                "result": decision.result,
                "phase_done": decision.phase_done,
            }
            await store.save_work_checkpoint(
                claim,
                progress=None,
                next_step=None,
                progress_message=None,
                state_updates={
                    "phase_results": phase_results,
                    "phase_step_summaries": phase_step_summaries,
                    "phase_signatures": signatures,
                },
            )
            question = decision.question or ""
            await store.pause_work(claim, question)
            return question

        signatures = state.get("phase_signatures", {})
        signatures = dict(signatures) if isinstance(signatures, dict) else {}
        signature = {
            "phase_id": current.id,
            "result": decision.result,
            "phase_done": decision.phase_done,
        }
        if signatures.get(str(current.id)) == signature and not decision.phase_done:
            if agent_used == "light":
                attempts[str(current.id)] = int(attempts.get(str(current.id), 0)) + 1
                escalated_phases[str(current.id)] = True
                await store.save_work_checkpoint(
                    claim,
                    state_updates={
                        "phase_attempts": attempts,
                        "phase_results": phase_results,
                        "phase_step_summaries": phase_step_summaries,
                        "phase_agent_escalated": escalated_phases,
                    },
                )
                logger.warning(
                    "Alice Work Manager phase escalated: phase_label=%s from_agent=light "
                    "to_agent=full reason=no_progress",
                    f"phase:{current.id}",
                )
                continue
            await store.save_work_checkpoint(
                claim,
                state_updates={
                    "phase_results": phase_results,
                    "phase_step_summaries": phase_step_summaries,
                },
            )
            failure_message = (
                f"Detuve el trabajo porque la fase {current.id} repitió el mismo resultado "
                "sin avanzar."
            )
            await store.fail_work(
                claim, error_code="work_no_progress", failure_message=failure_message
            )
            return failure_message
        signatures[str(current.id)] = signature

        failure_categories.pop(str(current.id), None)
        if decision.phase_done:
            current.status = "done"
            current.summary = decision.phase_summary
            next_phase = next((phase for phase in plan if phase.status == "pending"), None)
            if next_phase is not None:
                next_phase.status = "in_progress"
        else:
            attempts[str(current.id)] = int(attempts.get(str(current.id), 0)) + 1

        await store.save_work_checkpoint(
            claim,
            progress=None,
            next_step=decision.next_step,
            progress_message=decision.phase_summary or None,
            state_updates={
                "plan": [phase.model_dump(mode="json") for phase in plan],
                "phase_attempts": attempts,
                "phase_results": phase_results,
                "phase_step_summaries": phase_step_summaries,
                "phase_signatures": signatures,
                "phase_failure_categories": failure_categories,
                "notes_for_user": notes_for_user,
            },
        )
        if (
            not decision.phase_done
            and int(attempts[str(current.id)]) >= WORK_PHASE_MAX_ATTEMPTS
            and agent_used == "light"
        ):
            escalated_phases[str(current.id)] = True
            await store.save_work_checkpoint(
                claim,
                state_updates={"phase_agent_escalated": escalated_phases},
            )
            logger.warning(
                "Alice Work Manager phase escalated: phase_label=%s from_agent=light "
                "to_agent=full reason=light_attempts_exhausted",
                f"phase:{current.id}",
            )
            continue
        if (
            not decision.phase_done
            and int(attempts[str(current.id)]) >= (
                WORK_PHASE_MAX_ATTEMPTS + 1 if phase_escalated else WORK_PHASE_MAX_ATTEMPTS
            )
        ):
            failure_message = (
                f"No pude completar la fase {current.id} ({current.title}) tras "
                f"{WORK_PHASE_MAX_ATTEMPTS} intentos. Los checkpoints confirmados se conservaron."
            )
            await store.fail_work(
                claim, error_code="work_phase_attempts_exhausted", failure_message=failure_message
            )
            return failure_message
