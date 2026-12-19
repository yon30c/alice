"""Validated output contracts for Alice's routed, phase-based Work Manager."""

from __future__ import annotations

import os
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from alice.work.subagents import SubagentTask


WORK_MAX_PHASES = int(os.getenv("ALICE_WORK_MAX_PHASES", "4"))
if not 2 <= WORK_MAX_PHASES <= 12:
    raise RuntimeError("ALICE_WORK_MAX_PHASES must be between 2 and 12.")


class WorkGenerationIncomplete(RuntimeError):
    """A generation ended without a complete, valid structured result."""


class WorkPhase(BaseModel):
    """One bounded, independently executable phase in a durable work plan."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=60)
    instruction: str = Field(min_length=1, max_length=300)
    done_when: str = Field(min_length=1, max_length=150)
    needs_tools: bool = False
    depends_on: list[int] = Field(default_factory=list)
    subagents: list[SubagentTask] = Field(default_factory=list, max_length=4)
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


class PlanSubagentOutput(BaseModel):
    """Model-authored brief for one independent worker inside a phase."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=24)
    title: str = Field(min_length=1, max_length=80)
    objective: str = Field(min_length=1, max_length=1200)
    acceptance_criteria: str = Field(min_length=1, max_length=1000)
    needs_tools: bool = False
    instructions: str = Field(default="", max_length=1800)
    context: str = Field(default="", max_length=3000)
    depends_on: list[str] = Field(default_factory=list, max_length=4)


class PlanPhaseOutput(BaseModel):
    """Minimal model-authored phase fields; Alice owns IDs and runtime status."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str
    instruction: str
    done_when: str
    needs_tools: bool
    depends_on: list[int] = Field(default_factory=list)
    subagents: list[PlanSubagentOutput] = Field(default_factory=list, max_length=4)


class PlanOutput(BaseModel):
    """Dedicated planning contract with no general work-decision fields."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    _generation_finish_reason: str | None = PrivateAttr(default=None)
    _generation_output_tokens: int | None = PrivateAttr(default=None)
    _generation_requests: int = PrivateAttr(default=0)
    _generation_input_tokens_by_request: list[int] = PrivateAttr(default_factory=list)

    phases: list[PlanPhaseOutput]


class PhaseOutput(BaseModel):
    """One independently checkpointed work step inside a planned phase."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    result: str
    step_summary: str | None = Field(default=None, max_length=200)
    phase_summary: str | None = Field(default=None, max_length=200)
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
        for field_name in ("step_summary", "phase_summary"):
            summary = sanitized.get(field_name)
            if isinstance(summary, str):
                sanitized[field_name] = " ".join(summary.split())[:200]
        return sanitized

    @model_validator(mode="after")
    def validate_phase_completion(self) -> PhaseOutput:
        waiting_for_user = bool(self.question and self.question.strip())
        if self.phase_done and not self.phase_summary:
            raise ValueError("A completed phase requires a non-empty phase_summary.")
        if not self.phase_done and self.phase_summary is not None:
            raise ValueError("phase_summary is only valid when phase_done=true.")
        if (self.phase_done or not waiting_for_user) and not (
            self.step_summary and self.step_summary.strip()
        ):
            raise ValueError("A completed work step requires a non-empty step_summary.")
        return self


class FinalOutput(BaseModel):
    """Dedicated concise synthesis contract; Alice assembles the complete phase body."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    synthesis: str = Field(min_length=1, max_length=2000)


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


class AgentTurnResult(BaseModel):
    """Let the existing agent choose a normal answer or a durable multi-generation task."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    mode: Literal["normal", "tools", "work"]
    normal_answer: str | None = Field(default=None, max_length=12000)
    work: WorkGenerationResult | None = None

    @model_validator(mode="after")
    def validate_mode_fields(self) -> AgentTurnResult:
        if self.mode in {"normal", "tools"}:
            if not self.normal_answer:
                raise ValueError(f"mode={self.mode!r} requires a non-empty normal_answer.")
            if self.work is not None:
                raise ValueError(f"mode={self.mode!r} cannot include work output.")
        else:
            if self.work is None:
                raise ValueError("mode='work' requires a structured work decision.")
            if self.normal_answer is not None:
                raise ValueError("mode='work' cannot include normal_answer.")
        return self


class WorkRoutingDecision(BaseModel):
    """Choose an execution path and explain the classification briefly."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    reason: str = Field(min_length=1, max_length=160)
    mode: Literal["normal", "tools", "work"]
    response: str = Field(default="", max_length=12000)

    @model_validator(mode="after")
    def validate_work_response(self) -> WorkRoutingDecision:
        if self.mode == "work" and not self.response.strip():
            raise ValueError("mode='work' requires a non-empty contextual response.")
        return self


WORK_ROUTING_INSTRUCTIONS = """
Classify the user's CURRENT REQUEST, not the general topic of the conversation.
Return exactly the structured routing decision. The JSON fields must be ordered:
reason (at most 160 characters), mode, response.
- 'normal': conversation and questions answerable with the context already supplied.
  response is Alice's complete, natural answer.
- 'tools': the request needs a small number of read-only lookups in memory, conversation
  history, calendar, or tasks. response must be empty; Alice will run the read-only agent.
  The agent may make at most ALICE_TOOLS_MODE_MAX_CALLS tool calls.
- 'work': a long deliverable with multiple parts/generations, writes, external actions,
  or an explicit request to work in phases or in the background. response is REQUIRED:
  write a brief, natural acknowledgement that recognizes the user's specific request
  and relevant context. Do not use a generic canned sentence. Do not expose JSON,
  routing labels, or implementation details.
When unsure between 'tools' and 'work', choose 'tools'. Tool dependence alone is NOT
a reason to choose 'work'. Do not classify the whole conversation topic; classify only
what the user is asking now.
Calendar special case: a request consisting solely of one read-only list_calendar_events
lookup covering no more than seven consecutive days is 'tools'; Alice will enforce
exactly one calendar call for that case.
Examples:
- normal: "¿Qué opinas de esta idea?"
- normal: "Explícame la diferencia entre estos dos conceptos."
- tools: "¿Qué acordamos la semana pasada sobre Atlas?"
- tools: "¿Qué eventos tengo mañana?"
- work: "Prepara una guía completa dividida en varias secciones."
- work: "Investiga esto por fases y continúa en segundo plano."
Do not expose routing or return JSON/code as response text. Use Alice's identity and
the user's language. Never invent tool results or claim to have accessed anything.
"""
