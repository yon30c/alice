"""Pure transformations for structured phase-generation output."""

from __future__ import annotations

from typing import Any

from alice.work.models import PhaseOutput, WorkGenerationResult


def build_phase_decision(
    phase_output: PhaseOutput,
    state: dict[str, Any],
) -> tuple[WorkGenerationResult, str, list[str]]:
    """Convert one validated phase output into a decision and user notes."""
    question_text = (
        phase_output.question.strip()[:2000]
        if isinstance(phase_output.question, str) and phase_output.question.strip()
        else None
    )
    phase_result_content = phase_output.result
    notes_for_user = state.get("notes_for_user", [])
    notes_for_user = list(notes_for_user) if isinstance(notes_for_user, list) else []

    if phase_output.phase_done and phase_output.result.strip():
        if question_text:
            phase_result_content = (
                phase_result_content.rstrip()
                + "\n\nNota para el usuario: "
                + question_text
            )
            if question_text not in notes_for_user:
                notes_for_user.append(question_text)
        decision = WorkGenerationResult(
            decision="continue",
            next_step="Fase completada.",
            result=phase_result_content,
            phase_done=True,
            phase_summary=phase_output.phase_summary,
        )
    elif question_text:
        decision = WorkGenerationResult(
            decision="ask_user",
            question=question_text,
            result=phase_result_content,
        )
    else:
        decision = WorkGenerationResult(
            decision="continue",
            next_step="Continuar la fase actual.",
            result=phase_result_content,
            phase_done=False,
        )

    return decision, phase_result_content, notes_for_user



def update_phase_progress(
    state: dict[str, Any],
    phase_id: int,
    phase_output: PhaseOutput,
    phase_result_content: str,
    *,
    max_result_chars: int,
) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Build updated per-phase result and completed-step summaries."""
    key = str(phase_id)

    phase_results = state.get("phase_results", {})
    phase_results = dict(phase_results) if isinstance(phase_results, dict) else {}
    previous_phase_result = phase_results.get(key, "")
    if not isinstance(previous_phase_result, str):
        previous_phase_result = ""
    if phase_result_content.strip() and not (
        previous_phase_result.rstrip().endswith(phase_result_content.strip())
    ):
        combined_phase_result = (
            previous_phase_result.rstrip() + "\\n\\n" + phase_result_content.strip()
            if previous_phase_result else phase_result_content.strip()
        )
        phase_results[key] = combined_phase_result[:max_result_chars]
    elif key not in phase_results:
        phase_results[key] = ""

    phase_step_summaries = state.get("phase_step_summaries", {})
    phase_step_summaries = (
        dict(phase_step_summaries) if isinstance(phase_step_summaries, dict) else {}
    )
    completed_steps = phase_step_summaries.get(key, [])
    completed_steps = list(completed_steps) if isinstance(completed_steps, list) else []
    if (
        (not phase_output.question or phase_output.phase_done)
        and phase_output.step_summary
        and (not completed_steps or completed_steps[-1] != phase_output.step_summary)
    ):
        completed_steps.append(phase_output.step_summary[:200])
    phase_step_summaries[key] = completed_steps
    return phase_results, phase_step_summaries
