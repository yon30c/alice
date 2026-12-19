"""LangGraph execution engine for recursively decomposed Alice Work tasks.

PydanticAI remains behind the injected planner, worker, and finalizer callbacks.
This module owns graph control flow, dependency scheduling, recursive fan-out,
and checkpoint-compatible state. Application services (tools, permissions,
InferenceGate, and the conversation store) are deliberately injected.
"""

from __future__ import annotations

import operator
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Annotated, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import BaseModel, ConfigDict, Field, model_validator


class GraphTask(BaseModel):
    """A bounded task brief; children receive only their own brief and dependencies."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    id: str = Field(min_length=1, max_length=96)
    title: str = Field(min_length=1, max_length=120)
    objective: str = Field(min_length=1, max_length=3000)
    acceptance_criteria: str = Field(min_length=1, max_length=1500)
    depends_on: list[str] = Field(default_factory=list, max_length=24)
    depth: int = Field(default=0, ge=0, le=8)
    needs_tools: bool = False
    instructions: str = Field(default="", max_length=1800)
    context: str = Field(default="", max_length=3000)


class GraphPlanOutput(BaseModel):
    """Model-authored initial task plan; LangGraph owns execution and scheduling."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    tasks: list[GraphTask] = Field(min_length=1, max_length=12)


class TaskExecution(BaseModel):
    """A worker's verified result or an explicit request for further decomposition."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    status: Literal["completed", "blocked", "decompose"]
    summary: str = Field(min_length=1, max_length=5000)
    artifacts: list[str] = Field(default_factory=list, max_length=80)
    verification: list[str] = Field(default_factory=list, max_length=80)
    children: list[GraphTask] = Field(default_factory=list, max_length=12)

    @model_validator(mode="after")
    def validate_status_contract(self) -> "TaskExecution":
        if self.status == "completed":
            if not self.verification:
                raise ValueError("Completed tasks require verification evidence.")
            if self.children:
                raise ValueError("Completed tasks cannot include child tasks; use status='decompose'.")
        elif self.status == "blocked" and self.children:
            raise ValueError("Blocked tasks cannot include child tasks.")
        elif self.status == "decompose" and not self.children:
            raise ValueError("Decomposed tasks must include at least one child task.")
        return self


class WorkGraphState(TypedDict, total=False):
    objective: str
    task_updates: Annotated[list[dict[str, object]], operator.add]
    task_results: Annotated[list[dict[str, object]], operator.add]
    final_result: str
    error: str


Planner = Callable[[str], Awaitable[Sequence[GraphTask]]]
Worker = Callable[
    [GraphTask, Mapping[str, Mapping[str, object]]],
    Awaitable[TaskExecution],
]
Finalizer = Callable[[str, Sequence[Mapping[str, object]]], Awaitable[str]]


def _latest_tasks(updates: Sequence[Mapping[str, object]]) -> dict[str, dict[str, object]]:
    latest: dict[str, dict[str, object]] = {}
    for update in updates:
        task_id = update.get("id")
        if isinstance(task_id, str):
            latest[task_id] = dict(update)
    return latest


def _validate_new_tasks(
    tasks: Sequence[GraphTask],
    known_ids: set[str],
    *,
    parent: GraphTask | None = None,
) -> None:
    ids = [task.id for task in tasks]
    if len(ids) != len(set(ids)) or known_ids.intersection(ids):
        raise ValueError("Task IDs must be unique across the complete work graph.")
    available = known_ids | set(ids)
    for task in tasks:
        if task.depth > 8:
            raise ValueError("Recursive task decomposition exceeded the maximum depth.")
        if parent is not None and task.depth != parent.depth + 1:
            raise ValueError("A child task must be exactly one level below its parent.")
        if task.id in task.depends_on:
            raise ValueError(f"Task {task.id!r} cannot depend on itself.")
        unknown = set(task.depends_on) - available
        if unknown:
            raise ValueError(
                f"Task {task.id!r} has unknown dependencies: {', '.join(sorted(unknown))}."
            )
        if len(task.depends_on) != len(set(task.depends_on)):
            raise ValueError(f"Task {task.id!r} has duplicate dependencies.")

    # Validate each planner/decomposer batch as a DAG before it enters the state.
    by_id = {task.id: task for task in tasks}
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(task_id: str) -> None:
        if task_id in visiting:
            raise ValueError("Task dependencies contain a cycle.")
        if task_id in visited:
            return
        visiting.add(task_id)
        for dependency_id in by_id[task_id].depends_on:
            if dependency_id in by_id:
                visit(dependency_id)
        visiting.remove(task_id)
        visited.add(task_id)

    for task in tasks:
        visit(task.id)


def build_work_graph(
    *,
    planner: Planner,
    worker: Worker,
    finalizer: Finalizer,
    checkpointer: object | None = None,
):
    """Compile the task graph; pass AsyncPostgresSaver for durable production runs."""

    async def plan_node(state: WorkGraphState) -> dict[str, object]:
        objective = state.get("objective", "").strip()
        if not objective:
            raise ValueError("A non-empty work objective is required.")
        # Depth is scheduler metadata, not model-authored data.
        tasks = [task.model_copy(update={"depth": 0}) for task in await planner(objective)]
        if not tasks:
            raise ValueError("The planner returned no executable tasks.")
        _validate_new_tasks(tasks, set())
        return {
            "task_updates": [
                {**task.model_dump(mode="json"), "status": "pending", "attempts": 0}
                for task in tasks
            ]
        }

    def dispatch(state: WorkGraphState):
        latest = _latest_tasks(state.get("task_updates", []))
        if not latest:
            return "blocked"

        def dependency_satisfied(task_id: str, seen: set[str] | None = None) -> bool:
            seen = set() if seen is None else seen
            if task_id in seen:
                return False
            seen.add(task_id)
            record = latest.get(task_id)
            if record is None:
                return False
            status = record.get("status")
            if status == "completed":
                return True
            if status != "decomposed":
                return False
            children = [
                str(item["id"]) for item in latest.values()
                if item.get("parent_id") == task_id and isinstance(item.get("id"), str)
            ]
            return bool(children) and all(
                dependency_satisfied(child_id, seen.copy()) for child_id in children
            )

        pending = [
            item for item in latest.values()
            if item.get("status") == "pending"
        ]
        ready = [
            item for item in pending
            if all(dependency_satisfied(str(dep)) for dep in item.get("depends_on", []))
        ]
        if ready:
            results_by_id = {
                str(item["task_id"]): item
                for item in state.get("task_results", [])
                if isinstance(item.get("task_id"), str)
            }

            def dependency_summary(task_id: str) -> dict[str, object]:
                record = latest[task_id]
                direct = results_by_id.get(task_id)
                if direct is not None:
                    return direct
                descendants = [
                    dependency_summary(str(item["id"]))
                    for item in latest.values()
                    if item.get("parent_id") == task_id
                    and isinstance(item.get("id"), str)
                ]
                return {
                    "task_id": task_id,
                    "summary": record.get("summary", ""),
                    "children": descendants,
                }

            sends = []
            for item in ready:
                task = GraphTask.model_validate({
                    key: value for key, value in item.items()
                    if key in GraphTask.model_fields
                })
                dependencies = {
                    dep: dependency_summary(dep)
                    for dep in task.depends_on
                }
                sends.append(Send("execute_task", {
                    "objective": state.get("objective", ""),
                    "task": task.model_dump(mode="json"),
                    "parent_id": item.get("parent_id"),
                    "dependency_results": dependencies,
                }))
            return sends

        unresolved = [
            item for item in latest.values()
            if item.get("status") in {"pending", "running"}
        ]
        if unresolved:
            return "blocked"
        if any(item.get("status") == "blocked" for item in latest.values()):
            return "blocked"
        return "finalize"

    async def execute_task(state: dict[str, object]) -> dict[str, object]:
        task = GraphTask.model_validate(state["task"])
        parent_id = state.get("parent_id")
        dependencies = state.get("dependency_results", {})
        if not isinstance(dependencies, Mapping):
            raise ValueError("Dependency results must be a mapping.")
        output = await worker(task, dependencies)
        if output.status == "completed":
            if not output.verification:
                raise ValueError(
                    f"Task {task.id!r} cannot complete without verification evidence."
                )
            if output.children:
                raise ValueError("A completed task cannot also return child tasks.")
            update = {
                **task.model_dump(mode="json"),
                "status": "completed",
                "attempts": 1,
                "summary": output.summary,
            }
            if isinstance(parent_id, str):
                update["parent_id"] = parent_id
            result = {
                "task_id": task.id,
                "summary": output.summary,
                "artifacts": output.artifacts,
                "verification": output.verification,
            }
            return {"task_updates": [update], "task_results": [result]}

        if output.status == "blocked":
            if output.children:
                raise ValueError("A blocked task cannot also return child tasks.")
            update = {
                **task.model_dump(mode="json"),
                "status": "blocked",
                "attempts": 1,
                "summary": output.summary,
            }
            if isinstance(parent_id, str):
                update["parent_id"] = parent_id
            return {"task_updates": [update]}

        if not output.children:
            raise ValueError("A decomposition result must contain child tasks.")
        if task.depth >= 8:
            raise ValueError("Recursive task decomposition exceeded the maximum depth.")
        existing_ids = {
            str(item["id"])
            for item in state.get("task_updates", [])
            if isinstance(item, Mapping) and isinstance(item.get("id"), str)
        }
        # Child IDs are model-authored labels, not globally reliable identities.
        # Scope them to the parent so repeated labels (e.g. ":" from Gemma) cannot
        # collide with tasks created by another worker.
        original_ids = [child.id for child in output.children]
        if len(original_ids) != len(set(original_ids)):
            raise ValueError("Child task IDs must be unique within a decomposition.")
        used_ids = set(existing_ids)
        id_map: dict[str, str] = {}
        for index, original_id in enumerate(original_ids, start=1):
            candidate = f"{task.id}/{original_id}"
            if candidate in used_ids:
                candidate = f"{task.id}/child-{index}"
            base = candidate
            suffix = 2
            while candidate in used_ids:
                candidate = f"{base}-{suffix}"
                suffix += 1
            id_map[original_id] = candidate
            used_ids.add(candidate)

        # LangGraph owns global identity, hierarchy, and parent linkage.
        children = [
            child.model_copy(update={
                "id": id_map[child.id],
                "depends_on": [id_map.get(dep, dep) for dep in child.depends_on],
                "depth": task.depth + 1,
                # A worker cannot accidentally strip a capability required by its parent.
                "needs_tools": task.needs_tools or child.needs_tools,
            })
            for child in output.children
        ]
        _validate_new_tasks(children, existing_ids, parent=task)
        child_updates = [
            {
                **child.model_dump(mode="json"),
                "parent_id": task.id,
                "status": "pending",
                "attempts": 0,
            }
            for child in children
        ]
        parent_update = {
            **task.model_dump(mode="json"),
            "status": "decomposed",
            "attempts": 1,
            "summary": output.summary,
        }
        if isinstance(parent_id, str):
            parent_update["parent_id"] = parent_id
        return {"task_updates": [parent_update, *child_updates]}

    async def finalize_node(state: WorkGraphState) -> dict[str, object]:
        results = state.get("task_results", [])
        final = await finalizer(state.get("objective", ""), results)
        if not isinstance(final, str) or not final.strip():
            raise ValueError("The work finalizer returned an empty result.")
        return {"final_result": final.strip()}

    def blocked_node(state: WorkGraphState) -> dict[str, object]:
        latest = _latest_tasks(state.get("task_updates", []))
        blocked = [
            f"{item.get('id')}: {item.get('summary', 'dependency blocked')}"
            for item in latest.values()
            if item.get("status") == "blocked"
        ]
        if not blocked:
            blocked = ["No runnable task remains; inspect task dependencies and checkpoints."]
        return {"error": "\n".join(blocked)}

    builder = StateGraph(WorkGraphState)
    builder.add_node("plan", plan_node)
    builder.add_node("dispatch", lambda state: {})
    builder.add_node("execute_task", execute_task)
    builder.add_node("finalize", finalize_node)
    builder.add_node("blocked", blocked_node)
    builder.add_edge(START, "plan")
    builder.add_edge("plan", "dispatch")
    builder.add_conditional_edges(
        "dispatch",
        dispatch,
        ["execute_task", "finalize", "blocked"],
    )
    builder.add_edge("execute_task", "dispatch")
    builder.add_edge("finalize", END)
    builder.add_edge("blocked", END)
    return builder.compile(checkpointer=checkpointer)
