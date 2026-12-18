"""Hermes-inspired child-task orchestration for Alice Work.

The module owns task-graph validation, child lifecycle, dependency gating and
checkpoint callbacks. Agent construction and inference remain application-owned.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class SubagentTask(BaseModel):
    """A bounded task brief for one independent child agent."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=120)
    objective: str = Field(min_length=1, max_length=2000)
    acceptance_criteria: str = Field(default="", max_length=1000)
    needs_tools: bool = False
    instructions: str = Field(default="", max_length=4000)
    context: str = Field(default="", max_length=8000)
    depends_on: list[str] = Field(default_factory=list, max_length=12)


class SubagentOutput(BaseModel):
    """Explicit child result; blocked work cannot be marked completed."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Literal["completed", "blocked"]
    summary: str = Field(min_length=1, max_length=4000)
    artifacts: list[str] = Field(default_factory=list, max_length=40)
    verification: list[str] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def require_verification_for_completion(self) -> SubagentOutput:
        if self.status == "completed" and not self.verification:
            raise ValueError("A completed subagent output requires verification evidence.")
        return self


class SubagentToolCall(BaseModel):
    """Privacy-safe record of a tool actually invoked by a child run."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    status: Literal["success", "error", "cache_hit", "running"] 
    duration_ms: int = Field(default=0, ge=0)
    error_type: str | None = Field(default=None, max_length=100)


class SubagentRunResult(BaseModel):
    """Structured child output plus runtime-captured tool trace."""

    model_config = ConfigDict(extra="forbid")

    output: SubagentOutput
    tool_trace: list[SubagentToolCall] = Field(default_factory=list, max_length=50)


class SubagentRecoveryOutput(BaseModel):
    """Supervisor decision after one or more workers fail or become blocked."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    decision: Literal["retry", "ask_user", "fail"]
    reason: str = Field(min_length=1, max_length=1200)
    retry_tasks: list[SubagentTask] = Field(default_factory=list, max_length=4)
    question: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def validate_recovery_decision(self) -> SubagentRecoveryOutput:
        if self.decision == "retry" and not self.retry_tasks:
            raise ValueError("A retry decision requires replacement tasks.")
        if self.decision == "retry" and any(
            not task.acceptance_criteria.strip() for task in self.retry_tasks
        ):
            raise ValueError("Replacement tasks require acceptance criteria.")
        if self.decision != "retry" and self.retry_tasks:
            raise ValueError("Replacement tasks are only valid for a retry decision.")
        if self.decision == "ask_user" and not self.question:
            raise ValueError("An ask_user decision requires a question.")
        return self


class SubagentRecord(BaseModel):
    """Persistable lifecycle record for one child."""

    model_config = ConfigDict(extra="forbid")

    task: SubagentTask
    status: Literal["pending", "running", "completed", "failed", "blocked"] = "pending"
    attempts: int = Field(default=0, ge=0, le=5)
    output: SubagentOutput | None = None
    tool_trace: list[SubagentToolCall] = Field(default_factory=list, max_length=50)
    error: str | None = None

    @model_validator(mode="after")
    def validate_record_completion(self) -> SubagentRecord:
        if self.status == "completed" and (
            self.output is None or self.output.status != "completed"
        ):
            raise ValueError("A completed subagent record requires a completed output.")
        if self.status == "blocked" and (
            self.output is not None and self.output.status != "blocked"
        ):
            raise ValueError("A blocked subagent record cannot contain completed output.")
        return self


RunChild = Callable[
    [SubagentTask, Mapping[str, SubagentOutput]],
    Awaitable[SubagentOutput | SubagentRunResult],
]
PersistChildren = Callable[[list[dict[str, object]]], Awaitable[None]]


def validate_task_graph(tasks: Sequence[SubagentTask]) -> None:
    """Reject duplicate IDs, unknown dependencies and dependency cycles."""
    by_id = {task.id: task for task in tasks}
    if len(by_id) != len(tasks):
        raise ValueError("Subagent task IDs must be unique.")

    for task in tasks:
        if task.id in task.depends_on:
            raise ValueError(f"Subagent task {task.id!r} cannot depend on itself.")
        unknown = sorted(set(task.depends_on) - by_id.keys())
        if unknown:
            raise ValueError(
                f"Subagent task {task.id!r} has unknown dependencies: {', '.join(unknown)}."
            )
        if len(set(task.depends_on)) != len(task.depends_on):
            raise ValueError(f"Subagent task {task.id!r} has duplicate dependencies.")

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in visiting:
            raise ValueError("Subagent task dependencies contain a cycle.")
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency_id in by_id[task_id].depends_on:
            visit(dependency_id)
        visiting.remove(task_id)
        visited.add(task_id)

    for task in tasks:
        visit(task.id)


async def execute_subagent_batch(
    tasks: Sequence[SubagentTask],
    *,
    run_child: RunChild,
    persist: PersistChildren,
    max_concurrency: int = 2,
    previous_records: Sequence[SubagentRecord] | None = None,
) -> list[SubagentRecord]:
    """Run dependency-ready children and persist every lifecycle transition.

    Child agent creation is delegated to the injected runner so Alice can
    supply a fresh PydanticAI agent/context while reusing its inference gate.
    The concurrency bound controls task orchestration, not simultaneous model
    generations.
    """
    if not 1 <= max_concurrency <= 4:
        raise ValueError("max_concurrency must be between 1 and 4.")
    validate_task_graph(tasks)

    previous = {record.task.id: record for record in (previous_records or [])}
    records: dict[str, SubagentRecord] = {}
    for task in tasks:
        old = previous.get(task.id)
        if old is None:
            records[task.id] = SubagentRecord(task=task)
            continue
        if old.task != task:
            if old.status not in {"failed", "blocked"}:
                raise ValueError(
                    f"Persisted active or completed subagent task {task.id!r} differs from its plan."
                )
            records[task.id] = SubagentRecord(
                task=task,
                status="pending",
                attempts=old.attempts,
            )
        elif old.status == "running":
            records[task.id] = old.model_copy(
                update={"status": "pending", "error": None}
            )
        else:
            records[task.id] = old.model_copy(deep=True)

    persist_lock = asyncio.Lock()

    async def persist_snapshot() -> None:
        await persist(
            [records[task.id].model_dump(mode="json") for task in tasks]
        )

    async def checkpoint() -> None:
        async with persist_lock:
            await persist_snapshot()

    await checkpoint()

    async def set_record(task_id: str, **updates: object) -> None:
        async with persist_lock:
            records[task_id] = records[task_id].model_copy(update=updates)
            await persist_snapshot()

    async def execute_one(task: SubagentTask) -> None:
        dependency_outputs = {
            dependency_id: records[dependency_id].output
            for dependency_id in task.depends_on
            if records[dependency_id].output is not None
        }
        await set_record(
            task.id,
            status="running",
            attempts=records[task.id].attempts + 1,
            error=None,
        )
        try:
            child_result = await run_child(task, dependency_outputs)
            if isinstance(child_result, SubagentRunResult):
                output = child_result.output
                tool_trace = child_result.tool_trace
            else:
                output = (
                    child_result
                    if isinstance(child_result, SubagentOutput)
                    else SubagentOutput.model_validate(child_result)
                )
                tool_trace = []
            if (
                output.status == "completed"
                and task.needs_tools
                and not any(call.status in {"success", "cache_hit"} for call in tool_trace)
            ):
                output = SubagentOutput(
                    status="blocked",
                    summary="This task required tool use, but no successful tool call was recorded.",
                )
            if output.status == "blocked":
                await set_record(
                    task.id,
                    status="blocked",
                    output=output,
                    tool_trace=tool_trace,
                    error=output.summary[:1000],
                )
            else:
                await set_record(
                    task.id,
                    status="completed",
                    output=output,
                    tool_trace=tool_trace,
                    error=None,
                )
        except asyncio.CancelledError:
            await set_record(task.id, status="pending", error="Child execution cancelled.")
            raise
        except Exception as error:
            error_trace = getattr(error, "subagent_tool_trace", [])
            if not isinstance(error_trace, list):
                error_trace = []
            await set_record(
                task.id,
                status="failed",
                output=None,
                tool_trace=error_trace,
                error=f"{type(error).__name__}: {str(error)[:1000]}",
            )

    while True:
        pending = [
            task for task in tasks if records[task.id].status == "pending"
        ]
        if not pending:
            break

        blocked = [
            task for task in pending
            if any(
                records[dependency_id].status in {"failed", "blocked"}
                for dependency_id in task.depends_on
            )
        ]
        for task in blocked:
            await set_record(
                task.id,
                status="blocked",
                error="A required dependency did not complete successfully.",
            )

        ready = [
            task for task in pending
            if records[task.id].status == "pending"
            and all(
                records[dependency_id].status == "completed"
                for dependency_id in task.depends_on
            )
        ]
        if not ready:
            if any(record.status == "pending" for record in records.values()):
                raise RuntimeError("Subagent batch has pending tasks but none are runnable.")
            continue

        await asyncio.gather(
            *(execute_one(task) for task in ready[:max_concurrency])
        )

    return [records[task.id] for task in tasks]
