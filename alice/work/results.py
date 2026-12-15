"""Final response assembly for completed Work Manager phase plans."""

from __future__ import annotations

from typing import Any

from alice.work_manager import WorkPhase


def assemble_phase_response(
    plan: list[WorkPhase],
    phase_results: Any,
    synthesis: str,
    *,
    max_chars: int,
) -> tuple[str, str, bool]:
    """Preserve all phase results and append the model's concise synthesis."""
    results = phase_results if isinstance(phase_results, dict) else {}
    body_parts = [
        f"## {phase.title}\n\n{str(results[str(phase.id)]).strip()}"
        for phase in sorted(plan, key=lambda item: item.id)
        if str(phase.id) in results
        and isinstance(results[str(phase.id)], str)
        and results[str(phase.id)].strip()
    ]
    assembled_body = "\n\n".join(body_parts)
    combined_response = (
        assembled_body + "\n\n## Síntesis\n\n" + synthesis
        if assembled_body else synthesis
    )
    exceeds_soft_limit = len(combined_response) > max_chars
    return combined_response, assembled_body, exceeds_soft_limit
