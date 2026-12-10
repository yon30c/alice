"""Validated output contract for one Alice Work Manager generation."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class WorkGenerationResult(BaseModel):
    """One incremental, validated decision returned by the existing Alice agent."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["continue", "ask_user", "complete", "fail"]
    progress: str | None = Field(default=None, max_length=2000)
    result: str | None = Field(default=None, max_length=2000)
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



class AgentTurnResult(BaseModel):
    """Let the existing agent choose a normal answer or a durable multi-generation task."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    mode: Literal["normal", "work"]
    normal_answer: str | None = Field(default=None, max_length=12000)
    work: WorkGenerationResult | None = None

    @model_validator(mode="after")
    def validate_mode_fields(self) -> AgentTurnResult:
        if self.mode == "normal":
            if not self.normal_answer:
                raise ValueError("mode='normal' requires a non-empty normal_answer.")
            if self.work is not None:
                raise ValueError("mode='normal' cannot include work output.")
        else:
            if self.work is None:
                raise ValueError("mode='work' requires a structured work decision.")
            if self.normal_answer is not None:
                raise ValueError("mode='work' cannot include normal_answer.")
        return self


class WorkRoutingDecision(BaseModel):
    """Small, tool-free decision made before normal agent tools can run."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    mode: Literal["normal", "work"]


WORK_ROUTING_INSTRUCTIONS = """
Classify the user's current request using the supplied conversation context.
Return only the routing decision required by the schema; do not perform the task.
- Choose 'normal' for ordinary conversation, questions, and tasks Alice can reasonably
  complete in one normal agent turn, including tasks that need existing tools.
- Choose 'work' only when fulfilling the actual request genuinely requires multiple
  independent model generations and accumulated checkpoints.
- Do not choose 'work' merely because the user asks for detail, a list, or a long answer.
- Do not execute tools, make plans, or provide a user-facing answer in this routing step.
"""
