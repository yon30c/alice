"""Work-specific context rendering and clarification parsing."""

from __future__ import annotations

import re

from alice.work.prompts import _work_phase_plan


def _background_work_context(items: list[dict[str, object]]) -> str | None:
    """Render at most three compact work summaries for conversational continuity."""
    if not items:
        return None
    lines = [
        "BACKGROUND WORK (recent work in this conversation; use this context to answer status and result questions):",
        "Never resume or modify work merely because it exists. Resume only when the user's message explicitly starts with "
        "'ACLARACIÓN: <answer>' for the sole waiting or retryable failed LangGraph work, or "
        "'ACLARACIÓN #<first 8 hex characters of request ID>: <answer>' when selecting among several resumable works. "
        "A failed LangGraph work can be retried by sending 'ACLARACIÓN: REINTENTAR'. Otherwise continue normal conversation."
    ]
    for item in items[:3]:
        state = item.get("work_state")
        state = state if isinstance(state, dict) else {}
        plan = _work_phase_plan(state)
        if plan:
            current = next(
                (index for index, phase in enumerate(plan, start=1) if phase.status == "in_progress"),
                None,
            )
            if current is None:
                current = next(
                    (index for index, phase in enumerate(plan, start=1) if phase.status == "pending"),
                    len(plan),
                )
            phase_text = f"fase {current} de {len(plan)}"
        else:
            phase_text = "fase 1 de 1"
        objective = " ".join(str(item.get("objective", "")).split())
        if len(objective) > 80:
            objective = objective[:77].rstrip() + "..."
        request_id = str(item.get("request_id", ""))[:8]
        status = str(item.get("status", "processing"))
        lines.append(f"- #{request_id} [{status}] {objective} — {phase_text}")
        pending_question = state.get("pending_question")
        if status == "waiting" and isinstance(pending_question, str) and pending_question.strip():
            question = " ".join(pending_question.split())
            if len(question) > 180:
                question = question[:177].rstrip() + "..."
            lines.append(f"  Pregunta pendiente: {question}")
    return "\n".join(lines)


def parse_explicit_work_clarification(content: str) -> tuple[str | None, str] | None:
    """Parse an explicit clarification marker and optional eight-character work ID."""
    match = re.match(
        r"^\s*ACLARACI[ÓO]N(?:\s+#?([0-9a-fA-F]{8,32}))?\s*:\s*(.*?)\s*$",
        content,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if match is None or not match.group(2).strip():
        return None
    return (match.group(1).lower() if match.group(1) else None, match.group(2).strip())
