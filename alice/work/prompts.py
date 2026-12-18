"""Prompt construction for Alice's durable Work Manager."""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

from alice.config import (
    AGENT_CONTEXT_TOKENS,
    AGENT_CONTEXT_SAFETY_TOKENS,
    AGENT_PROMPT_BUDGET_TOKENS,
    WORK_FULL_AGENT_FIXED_PROMPT_TOKENS,
    WORK_LIGHT_AGENT_FIXED_PROMPT_TOKENS,
    WORK_ALLOW_WRITE_TOOLS,
    WORK_PHASE_RESULT_MAX_CHARS,
)
from alice.summaries import estimate_tokens
from alice.work.models import (
    LegacyWorkPhase,
    WorkGenerationIncomplete,
    WorkPhase,
    WORK_MAX_PHASES,
)

def _work_phase_plan(work_state: dict[str, object]) -> list[WorkPhase | LegacyWorkPhase]:
    """Validate the JSONB phase plan before using it to drive execution."""
    raw_plan = work_state.get("plan")
    if not isinstance(raw_plan, list):
        return []
    phase_model = LegacyWorkPhase if work_state.get("phase_plan_version") == 1 else WorkPhase
    phases = [phase_model.model_validate(item) for item in raw_plan]
    valid_ids = {phase.id for phase in phases}
    for phase in phases:
        phase.depends_on = list(dict.fromkeys(
            dependency_id
            for dependency_id in phase.depends_on
            if type(dependency_id) is int
            and dependency_id in valid_ids
            and dependency_id < phase.id
        ))
    return phases


def _work_agent_prompt_budget(*, max_tokens: int, needs_tools: bool) -> int:
    """Budget user/work text after reserving context for the selected agent itself."""
    fixed_cost = (
        WORK_FULL_AGENT_FIXED_PROMPT_TOKENS
        if needs_tools
        else WORK_LIGHT_AGENT_FIXED_PROMPT_TOKENS
    )
    budget = (
        AGENT_CONTEXT_TOKENS
        - max_tokens
        - AGENT_CONTEXT_SAFETY_TOKENS
        - fixed_cost
    )
    if budget < 256:
        agent_name = "full" if needs_tools else "light"
        raise HTTPException(
            status_code=413,
            detail=(
                f"The {agent_name} Work Manager agent leaves only {budget} tokens "
                "for task content after reserving its system prompt, tools, output, "
                "and context safety margin."
            ),
        )
    return budget


def _work_generation_prompt(
    objective: str,
    work_state: dict[str, object],
    *,
    previous_failure_category: str | None = None,
    planning_failure_category: str | None = None,
    needs_tools: bool = False,
    conversation_context: str | None = None,
    prompt_budget_tokens: int | None = None,
    time_context: str,
) -> str:
    """Build a bounded planning, legacy, or single-phase prompt."""
    if work_state.get("phase_plan_version") not in {1, 2}:
        compact_state = dict(work_state)
        for key, keep in (("progress", 3), ("results", 2), ("clarifications", 3)):
            value = compact_state.get(key)
            if isinstance(value, list):
                compact_state[key] = list(value[-keep:])

        def render_legacy() -> str:
            return (
                time_context
                + "\n\nContinue the user's original objective. The state below contains "
                "confirmed checkpoints; older entries remain persisted but only the latest "
                "relevant items are included here. Preserve them and make explicit, justified updates.\n\n"
                f"OBJECTIVE:\n{objective}\n\n"
                "COMPACT CONFIRMED WORK STATE (JSON):\n"
                + json.dumps(compact_state, ensure_ascii=False, separators=(",", ":"))
                + "\n\nReturn one WorkGenerationResult in legacy checkpoint mode; do not create a phase plan. "
                "Execute the next concrete step now. Do not repeat completed work. If an omitted "
                "older detail is essential, retrieve the relevant conversation history or ask the user; "
                "do not invent it."
            )

        prompt = render_legacy()
        for key in ("progress", "clarifications", "results"):
            while estimate_tokens(prompt) > AGENT_PROMPT_BUDGET_TOKENS:
                value = compact_state.get(key)
                if not isinstance(value, list) or len(value) <= 1:
                    break
                value.pop(0)
                prompt = render_legacy()
        if estimate_tokens(prompt) > AGENT_PROMPT_BUDGET_TOKENS:
            raise HTTPException(
                status_code=413,
                detail="The confirmed work state is too large to fit the next generation's context.",
            )
        return prompt

    plan = _work_phase_plan(work_state)
    current_result_section = ""
    conversation_context_section = (
        "\n\nCONVERSATION CONTEXT (current saved summary):\n"
        + (conversation_context or "No saved conversation summary is available.")
    )
    if not plan:
        clarifications = work_state.get("clarifications", [])
        if not isinstance(clarifications, list):
            clarifications = []
        constraints = work_state.get("constraints", [])
        if not isinstance(constraints, list):
            constraints = []
        prompt = (
            time_context
            + "\n\nPLAN THE WORK; DO NOT EXECUTE IT YET.\n"
            + f"OBJECTIVE:\n{objective}"
            + conversation_context_section
            + "\n\nCONFIRMED CONSTRAINTS:\n"
            + json.dumps(constraints, ensure_ascii=False, separators=(",", ":"))
            + "\n\nUSER CLARIFICATIONS:\n"
            + json.dumps(clarifications[-3:], ensure_ascii=False, separators=(",", ":"))
            + "\n\nReturn a PlanOutput object with a phases array containing 2 to "
            + str(WORK_MAX_PHASES)
            + " small, ordered phases. Each phase must contain the required title, instruction, "
            "done_when, needs_tools, and depends_on fields; do not include id, status, or summary because Alice assigns those. "
            "A phase may optionally contain a subagents array with at most 4 workers when the phase has genuinely independent "
            "parts that benefit from separate specialists. Each worker must have id, title, objective, instructions, context, "
            "and depends_on fields. Use short unique worker IDs within that phase; dependencies may reference only worker IDs "
            "in the same phase. Leave subagents empty when one agent can handle the phase more simply. "
            "Give each worker only the context it needs; avoid duplicating responsibilities. "
            "Set needs_tools=true when a phase needs Alice's tools, external data, memory, conversation history, "
            "or interaction with a connected service. Set it false only when the supplied objective and context "
            "are enough to complete the phase without tools. Set depends_on to earlier 1-based phase IDs only "
            "when this phase needs their actual outputs; use [] otherwise. Never reference the current or a later "
            "phase. Keep title to 60 characters, instruction to 300 characters, and done_when to 150 characters. "
            "Each field must be one concise line. Define done_when as an observable acceptance criterion, such as "
            "a required artifact, successful operation, or test result. When the available tools support it, plan "
            "real execution, testing, and verification rather than merely writing a description. If a required "
            "capability is unavailable, make that limitation explicit instead of pretending the task can be done. "
            "Use brief concrete instructions. Do not include explanations outside the plan and do not perform any "
            "phase in this generation."
        )
        if planning_failure_category in {
            "campo vacío", "demasiadas fases", "JSON inválido", "timeout"
        }:
            prompt += (
                "\n\nCategoría del fallo anterior: "
                + planning_failure_category
                + ". Corrige únicamente ese problema."
            )
    else:
        current = next((phase for phase in plan if phase.status == "in_progress"), None)
        if current is None:
            current = next((phase for phase in plan if phase.status == "pending"), None)
        if current is None:
            raise WorkGenerationIncomplete("The phase plan has no active phase.")
        included_dependencies = [
            phase for phase in plan
            if phase.id in current.depends_on and phase.status == "done" and phase.summary
        ]
        dependency_summaries = "\n".join(
            f"{phase.id}. {phase.title}: {phase.summary}"
            for phase in included_dependencies
        )
        clarifications = work_state.get("clarifications", [])
        if not isinstance(clarifications, list):
            clarifications = []
        phase_step_summaries = work_state.get("phase_step_summaries", {})
        phase_step_summaries = (
            phase_step_summaries if isinstance(phase_step_summaries, dict) else {}
        )
        current_steps = phase_step_summaries.get(str(current.id), [])
        if not isinstance(current_steps, list):
            current_steps = []
        if not current_steps:
            legacy_phase_results = work_state.get("phase_results", {})
            if isinstance(legacy_phase_results, dict):
                legacy_result = legacy_phase_results.get(str(current.id))
                if isinstance(legacy_result, str) and legacy_result.strip():
                    current_steps = [
                        "Legacy confirmed checkpoint: " + legacy_result.strip()[:300]
                    ]
        current_result_section = (
            "\n\nCONFIRMED STEPS IN THIS PHASE (compact checkpoints):\n"
            + json.dumps(current_steps[-8:], ensure_ascii=False, separators=(",", ":"))
            if current_steps
            else ""
        )
        plan_summary = "\n".join(
            f"{phase.id}. {phase.title} [{phase.status}]" for phase in plan
        )
        phase_context = (
            "\n\nDEPENDENCY SUMMARIES:\n"
            + (dependency_summaries if dependency_summaries else "(no completed dependency summaries)")
            if current.depends_on
            else "\n\nPLAN:\n" + plan_summary
        )
        prompt = (
            time_context
            + "\n\nOBJECTIVE:\n"
            + objective
            + conversation_context_section
            + phase_context
            + "\n\nCURRENT PHASE "
            + str(current.id)
            + ": "
            + current.title
            + "\nINSTRUCTION:\n"
            + current.instruction
            + "\nDONE WHEN:\n"
            + current.done_when
            + current_result_section
            + "\n\nUSER CLARIFICATIONS (latest 3):\n"
            + json.dumps(clarifications[-3:], ensure_ascii=False, separators=(",", ":"))
            + "\n\nExecute only this phase. Be concise and preserve confirmed facts. "
            + (
                (
                    "Use Alice's read-only tools to consult memory and conversation history "
                    "for relevant project facts before asking the user. Search relevant sources "
                    "first and reuse retrieved context. Ask only if you cannot advance with the "
                    "supplied context or available read tools. "
                    + (
                        "Do not attempt creating, updating, deleting, scheduling, sending, or "
                        "modifying external data; request approval only when that side effect is essential. "
                        if not WORK_ALLOW_WRITE_TOOLS
                        else "Use write tools only for the explicitly requested external operations. "
                    )
                )
                if needs_tools
                else "You are running without tools. If external data must be read or written, "
                     "return question='NEEDS_TOOLS: briefly state the required external operation' "
                     "so Alice can escalate this phase to the full agent. "
            )
            + "Pregunta solo si no puedes avanzar ni con el contexto ni con las herramientas. "
            "Si falta un dato opcional, asume un valor razonable y declara la suposición en result. "
            "Complete exactly one bounded, independently checkpointable step in this generation. "
            "Return that step's useful output in result and a concise one-line step_summary "
            "(maximum 200 characters) describing only what this generation completed. If you "
            "must ask the user before completing a step, set step_summary=null and do not claim "
            "that work was completed. "
            "Do not reproduce previous step outputs; their summaries are supplied as checkpoints. "
            "The result is capped at "
            + str(WORK_PHASE_RESULT_MAX_CHARS)
            + " characters per step. Set phase_done=true only when the entire phase is complete; "
            "then provide phase_summary in one line (maximum 200 characters). Otherwise set "
            "phase_done=false and omit phase_summary so the next generation can continue with a "
            "fresh context. If clarification is essential, put the question in question; "
            "otherwise question must be null. Do not start another phase or repeat completed phases."
        )
        if any(
            isinstance(item, str)
            and item.strip().casefold().strip(" .,!¡¿?;:") == "cancelar"
            for item in clarifications[-3:]
        ):
            prompt += (
                "\n\nThe user declined the previously proposed side effect. Do not retry "
                "that action; continue with a read-only alternative or ask for a different direction."
            )
        if previous_failure_category in {
            "truncado por longitud",
            "campo vacío",
            "JSON inválido",
            "timeout",
        }:
            prompt += (
                "\n\nCategoría del fallo anterior: "
                + previous_failure_category
                + ". Corrige este problema en la nueva salida. "
                + (
                    "La generación anterior excedió la salida: reduce el alcance a una sola "
                    "acción pequeña y verificable; no intentes terminar toda la fase en esta "
                    "generación. Guarda un checkpoint breve y deja el resto para generaciones "
                    "posteriores."
                    if previous_failure_category == "truncado por longitud"
                    else "Mantén esta generación limitada a un único paso pequeño y verificable."
                )
            )

    # The caller supplies a budget that already reserves the selected agent's fixed context.
    effective_prompt_budget = (
        prompt_budget_tokens
        if prompt_budget_tokens is not None
        else AGENT_PROMPT_BUDGET_TOKENS
    )
    # Drop the oldest clarification first, then shorten compact step checkpoints if needed.
    clarifications = clarifications[-3:]
    rendered_clarifications = json.dumps(
        clarifications, ensure_ascii=False, separators=(",", ":")
    )
    while estimate_tokens(prompt) > effective_prompt_budget and len(clarifications) > 1:
        clarifications = clarifications[1:]
        next_clarifications = json.dumps(
            clarifications, ensure_ascii=False, separators=(",", ":")
        )
        prompt = prompt.replace(rendered_clarifications, next_clarifications, 1)
        rendered_clarifications = next_clarifications
    if conversation_context_section and estimate_tokens(prompt) > effective_prompt_budget:
        for context_limit in (2700, 1800, 900, 300, 0):
            context_text = conversation_context or ""
            shortened_context = context_text[:context_limit] if context_limit else ""
            shortened_section = (
                "\n\nCONVERSATION CONTEXT (current saved summary):\n"
                + (shortened_context or "(summary omitted to preserve the phase token budget)")
            )
            prompt = prompt.replace(conversation_context_section, shortened_section, 1)
            conversation_context_section = shortened_section
            if estimate_tokens(prompt) <= effective_prompt_budget:
                break
    if current_result_section and estimate_tokens(prompt) > effective_prompt_budget:
        for summary_limit in (1200, 600, 300, 120):
            compact_steps = current_steps[-4:]
            rendered_steps = json.dumps(
                compact_steps, ensure_ascii=False, separators=(",", ":")
            )[:summary_limit]
            shortened_section = (
                "\n\nCONFIRMED STEPS IN THIS PHASE (compact checkpoints):\n"
                + rendered_steps
            )
            prompt = prompt.replace(current_result_section, shortened_section, 1)
            current_result_section = shortened_section
            if estimate_tokens(prompt) <= effective_prompt_budget:
                break
    if estimate_tokens(prompt) > effective_prompt_budget:
        raise HTTPException(
            status_code=413,
            detail="The confirmed work state is too large to fit the next generation's context.",
        )
    return prompt


def _work_finalization_prompt(
    objective: str,
    work_state: dict[str, object],
    *,
    prompt_budget_tokens: int | None = None,
    time_context: str,
) -> str:
    """Ask the lightweight agent for a brief synthesis of one-line phase summaries only."""
    plan = _work_phase_plan(work_state)
    summaries = [
        f"{phase.id}. {phase.title}: {phase.summary}"
        for phase in plan
        if phase.status == "done" and phase.summary
    ]
    plan_summary = "\n".join(
        f"{phase.id}. {phase.title} [{phase.status}]" for phase in plan
    )
    prompt = (
        time_context
        + "\n\nOBJECTIVE:\n"
        + objective
        + "\n\nCOMPLETED PLAN:\n"
        + plan_summary
        + "\n\nONE-LINE PHASE SUMMARIES:\n"
        + "\n".join(summaries)
        + "\n\nAll phases are complete. Return only a brief synthesis (not the full work, "
        "not a phase-by-phase reproduction) grounded exclusively in the one-line summaries. "
        "Do not use or request the stored phase results. Do not restart the work."
    )
    effective_prompt_budget = (
        prompt_budget_tokens
        if prompt_budget_tokens is not None
        else AGENT_PROMPT_BUDGET_TOKENS
    )
    if estimate_tokens(prompt) > effective_prompt_budget:
        raise HTTPException(
            status_code=413,
            detail="The completed phase summaries do not fit the final synthesis context.",
        )
    return prompt

