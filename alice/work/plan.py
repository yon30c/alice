"""Pure helpers for normalizing Work Manager phase plans."""

from __future__ import annotations

from alice.work.models import PlanOutput, WorkGenerationIncomplete, WorkPhase, WORK_MAX_PHASES
from alice.work.subagents import SubagentTask, validate_task_graph


def sanitize_work_plan(plan_output: PlanOutput) -> list[WorkPhase]:
    """Trim model output and convert it into Alice-owned, validated phase records."""
    selected_phases = plan_output.phases[:WORK_MAX_PHASES]
    if len(selected_phases) < 2:
        error = WorkGenerationIncomplete(
            "The plan must contain at least two non-empty phases."
        )
        error.failure_category = "JSON inválido"
        error.usage_requests = plan_output._generation_requests
        error.input_tokens_by_request = plan_output._generation_input_tokens_by_request
        raise error

    plan: list[WorkPhase] = []
    for index, phase_output in enumerate(selected_phases, start=1):
        title = " ".join(phase_output.title.split())[:60].strip()
        instruction = " ".join(phase_output.instruction.split())[:300].strip()
        done_when = " ".join(phase_output.done_when.split())[:150].strip()
        if not title or not instruction or not done_when:
            error = WorkGenerationIncomplete(
                "A planned phase contains an empty required field."
            )
            error.failure_category = "campo vacío"
            error.usage_requests = plan_output._generation_requests
            error.input_tokens_by_request = plan_output._generation_input_tokens_by_request
            raise error
        plan.append(
            WorkPhase(
                id=index,
                title=title,
                instruction=instruction,
                done_when=done_when,
                needs_tools=phase_output.needs_tools,
                depends_on=list(dict.fromkeys(
                    dependency_id
                    for dependency_id in phase_output.depends_on
                    if type(dependency_id) is int and 1 <= dependency_id < index
                )),
                subagents=[
                    SubagentTask(
                        id=f"phase{index}-{child.id}",
                        title=" ".join(child.title.split())[:120],
                        objective=" ".join(child.objective.split())[:1200],
                        acceptance_criteria=" ".join(child.acceptance_criteria.split())[:1000],
                        needs_tools=child.needs_tools,
                        instructions=" ".join(child.instructions.split())[:1800],
                        context=" ".join(child.context.split())[:3000],
                        depends_on=[
                            f"phase{index}-{dependency_id}"
                            for dependency_id in dict.fromkeys(child.depends_on)
                        ],
                    )
                    for child in phase_output.subagents
                ],
                status="pending",
            )
        )
        try:
            validate_task_graph(plan[-1].subagents)
        except ValueError as error:
            incomplete = WorkGenerationIncomplete(
                f"Phase {index} contains an invalid subagent dependency graph."
            )
            incomplete.failure_category = "JSON inválido"
            raise incomplete from error
    return plan
