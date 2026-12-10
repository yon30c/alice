"""Validated output contract for one Alice Work Manager generation."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WorkGenerationResult(BaseModel):
    """One incremental, validated decision returned by the existing Alice agent."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["continue", "ask_user", "complete", "fail"]
    progress: str | None = Field(default=None, max_length=2000)
    result: str | None = Field(default=None, max_length=8000)
    next_step: str | None = Field(default=None, max_length=2000)
    question: str | None = Field(default=None, max_length=2000)
    final_answer: str | None = Field(default=None, max_length=12000)
    failure_reason: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_decision_fields(self) -> WorkGenerationResult:
        """Require the field that makes each decision actionable and coherent."""
        required = {
            "continue": "next_step",
            "ask_user": "question",
            "complete": "final_answer",
            "fail": "failure_reason",
        }
        field_name = required[self.decision]
        value = getattr(self, field_name)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"decision={self.decision!r} requires a non-empty {field_name}.")

        incompatible = {
            "continue": ("question", "final_answer", "failure_reason"),
            "ask_user": ("next_step", "final_answer", "failure_reason"),
            "complete": ("next_step", "question", "failure_reason"),
            "fail": ("next_step", "question", "final_answer"),
        }[self.decision]
        present = [name for name in incompatible if getattr(self, name) is not None]
        if present:
            raise ValueError(
                f"decision={self.decision!r} cannot include: {', '.join(sorted(present))}."
            )
        return self

    def incremental_state(self) -> dict[str, Any]:
        """Return only confirmed incremental content, excluding control fields."""
        state: dict[str, Any] = {}
        if self.progress:
            state["progress"] = self.progress
        if self.result:
            state["result"] = self.result
        if self.next_step:
            state["next_step"] = self.next_step
        return state
