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
