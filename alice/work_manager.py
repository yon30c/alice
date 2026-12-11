"""Validated output contracts for Alice's routed, phase-based Work Manager."""

from __future__ import annotations

import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator


WORK_MAX_PHASES = int(os.getenv("ALICE_WORK_MAX_PHASES", "4"))
if not 2 <= WORK_MAX_PHASES <= 12:
    raise RuntimeError("ALICE_WORK_MAX_PHASES must be between 2 and 12.")


class WorkPhase(BaseModel):
    """One bounded, independently executable phase in a durable work plan."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=60)
    instruction: str = Field(min_length=1, max_length=300)
    done_when: str = Field(min_length=1, max_length=150)
    status: Literal["pending", "in_progress", "done"] = "pending"
    summary: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def validate_summary_line(self) -> WorkPhase:
        if self.summary is not None and ("\n" in self.summary or "\r" in self.summary):
            raise ValueError("A phase summary must be a single line.")
        if self.status == "done" and not self.summary:
            raise ValueError("A completed phase requires a non-empty summary.")
        if self.status != "done" and self.summary is not None:
            raise ValueError("Only a completed phase may include a summary.")
        return self


class LegacyWorkPhase(WorkPhase):
    """Read phase records written before the compact phase-plan limits."""

    title: str = Field(min_length=1, max_length=80)
    instruction: str = Field(min_length=1, max_length=600)
    done_when: str = Field(min_length=1, max_length=300)


class PlanPhaseOutput(BaseModel):
    """Minimal model-authored phase fields; Alice owns IDs and runtime status."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str
    instruction: str
    done_when: str


class PlanOutput(BaseModel):
    """Dedicated planning contract with no general work-decision fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    _generation_finish_reason: str | None = PrivateAttr(default=None)
    _generation_output_tokens: int | None = PrivateAttr(default=None)
    _generation_requests: int = PrivateAttr(default=0)
    _generation_input_tokens_by_request: list[int] = PrivateAttr(default_factory=list)

    phases: list[PlanPhaseOutput]


class PhaseOutput(BaseModel):
    """Dedicated phase-generation contract with mandatory content fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    result: str
    phase_summary: str
    phase_done: bool
    question: str | None

    _generation_finish_reason: str | None = PrivateAttr(default=None)
    _generation_output_tokens: int | None = PrivateAttr(default=None)
    _generation_requests: int = PrivateAttr(default=0)
    _generation_input_tokens_by_request: list[int] = PrivateAttr(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def sanitize_phase_content(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        sanitized = dict(value)
        result = sanitized.get("result")
        if isinstance(result, str):
            max_chars = int(os.getenv("ALICE_WORK_PHASE_RESULT_MAX_CHARS", "3000"))
            sanitized["result"] = result[:max_chars]
        summary = sanitized.get("phase_summary")
        if isinstance(summary, str):
            sanitized["phase_summary"] = summary.splitlines()[0][:200] if summary.splitlines() else ""
        return sanitized


class FinalOutput(BaseModel):
    """Dedicated final-consolidation contract."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    final_answer: str


class WorkGenerationResult(BaseModel):
    """One incremental, validated decision returned by the existing Alice agent."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    _generation_finish_reason: str | None = PrivateAttr(default=None)
    _generation_output_tokens: int | None = PrivateAttr(default=None)

    decision: Literal["plan", "continue", "ask_user", "complete", "fail"]
    plan: list[WorkPhase] | None = Field(
        default=None,
        min_length=2,
        max_length=WORK_MAX_PHASES,
    )
    progress: str | None = Field(default=None, max_length=2000)
    result: str | None = Field(default=None, max_length=12000)
    next_step: str | None = Field(default=None, max_length=2000)
    question: str | None = Field(default=None, max_length=2000)
    final_answer: str | None = Field(default=None, max_length=12000)
    failure_reason: str | None = Field(default=None, max_length=2000)
    phase_done: bool | None = None
    phase_summary: str | None = Field(default=None, max_length=200)

    @model_validator(mode="after")
    def validate_decision_fields(self) -> WorkGenerationResult:
        """Require actionable fields and reject fields belonging to other decisions."""
        if self.decision == "plan":
            if self.plan is None or not 2 <= len(self.plan) <= WORK_MAX_PHASES:
                raise ValueError(
                    f"decision='plan' requires 2–{WORK_MAX_PHASES} phases."
                )
            if [phase.id for phase in self.plan] != list(range(1, len(self.plan) + 1)):
                raise ValueError("Plan phase IDs must be consecutive, starting at 1.")
            if any(phase.status != "pending" or phase.summary is not None for phase in self.plan):
                raise ValueError("Every new plan phase must be pending and have no summary.")
            forbidden = (
                "progress", "result", "next_step", "question", "final_answer",
                "failure_reason", "phase_done", "phase_summary",
            )
            self._reject_present(forbidden)
            return self

        if self.plan is not None:
            raise ValueError(f"decision={self.decision!r} cannot include a plan.")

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

        if self.decision in {"continue", "complete"}:
            # Missing phase fields remain valid for pre-phase work records.
            if self.phase_done is None and self.phase_summary is not None:
                raise ValueError("phase_summary requires phase_done=true.")
            if self.phase_done is not None:
                if self.phase_done and not self.phase_summary:
                    raise ValueError("phase_done=true requires a non-empty phase_summary.")
                if not self.phase_done and self.phase_summary is not None:
                    raise ValueError("phase_summary is only valid when phase_done=true.")
                if self.decision == "complete" and not self.phase_done:
                    raise ValueError("decision='complete' requires phase_done=true.")
        elif self.phase_done is not None or self.phase_summary is not None:
            raise ValueError(f"decision={self.decision!r} cannot include phase completion fields.")

        incompatible = {
            "continue": ("question", "final_answer", "failure_reason"),
            "ask_user": ("next_step", "final_answer", "failure_reason"),
            "complete": ("next_step", "question", "failure_reason"),
            "fail": ("next_step", "question", "final_answer"),
        }[self.decision]
        self._reject_present(incompatible)
        if self.phase_summary is not None and ("\n" in self.phase_summary or "\r" in self.phase_summary):
            raise ValueError("A phase summary must be a single line.")
        return self

    def _reject_present(self, names: tuple[str, ...]) -> None:
        present = [name for name in names if getattr(self, name) is not None]
        if present:
            raise ValueError(
                f"decision={self.decision!r} cannot include: {', '.join(sorted(present))}."
            )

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


class PhaseWorkGenerationResult(WorkGenerationResult):
    """Phase-only output contract with a pre-validation compatibility normalization."""

    @model_validator(mode="before")
    @classmethod
    def normalize_misplaced_phase_result(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        if (
            value.get("decision") == "continue"
            and not (isinstance(value.get("result"), str) and value["result"].strip())
            and isinstance(value.get("final_answer"), str)
            and value["final_answer"].strip()
        ):
            normalized = dict(value)
            normalized["result"] = normalized["final_answer"]
            normalized["final_answer"] = None
            return normalized
        return value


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
- Choose 'normal' for conversation, simple questions, one-step tasks, or a task that
  needs only one existing tool/action and one ordinary agent turn.
- Choose 'work' for genuinely multi-part requests or substantial deliverables that
  need several bounded generations and accumulated checkpoints: multiple files or
  sections, research followed by synthesis/writing, auditing several components,
  or a long plan with distinct stages.
- Do not choose 'work' merely because the user asks for detail, a list, or a long
  answer if it can be produced reliably in one normal generation.
- Do not execute tools, make plans, or provide a user-facing answer in this routing step.
"""
