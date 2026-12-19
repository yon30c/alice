"""PydanticAI adapters for the LangGraph Work execution graph.

The graph owns planning lifecycle, dependencies, decomposition and persistence.
This module only turns bounded graph inputs into structured model calls.
"""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from alice.work.langgraph_runtime import (
    GraphPlanOutput,
    GraphTask,
    TaskExecution,
)


Generate = Callable[..., Awaitable[Any]]
AgentFactory = Callable[[bool], Any]


def build_langgraph_callbacks(
    *,
    generate: Generate,
    claim: Any,
    request_id: UUID,
    agent_factory: AgentFactory,
    max_tokens: int,
) -> tuple[
    Callable[[str], Awaitable[Sequence[GraphTask]]],
    Callable[[GraphTask, Mapping[str, Mapping[str, object]]], Awaitable[TaskExecution]],
    Callable[[str, Sequence[Mapping[str, object]]], Awaitable[str]],
]:
    """Create planner, isolated worker, and finalizer callbacks for one work claim."""

    async def structured_call(
        prompt: str,
        output_type: type[BaseModel] | type[str],
        *,
        phase_label: str,
        needs_tools: bool = False,
    ) -> Any:
        return await generate(
            prompt,
            claim,
            output_type=output_type,
            request_id=request_id,
            max_tokens=max_tokens,
            phase_label=phase_label,
            agent_mode="full" if needs_tools else "light",
            agent_override=agent_factory(needs_tools),
        )

    async def planner(objective: str) -> Sequence[GraphTask]:
        prompt = (
            "PLAN THE USER'S COMPLEX WORK. Do not execute tasks.\n"
            f"OBJECTIVE:\n{objective}\n\n"
            "Return GraphPlanOutput with 1 to 12 independent or dependency-linked tasks. "
            "Each task needs a unique short id, title, objective, and observable "
            "acceptance_criteria. Set depends_on only to IDs in this plan. Avoid cycles. "
            "Use needs_tools=true when a task requires Alice's connected tools or external "
            "data. Give each task only the instructions and context it needs. Prefer "
            "parallel tasks when genuinely independent. Keep each task small enough for "
            "one specialist; broad tasks should be decomposed by their worker later. "
            "Do not include execution status or claim any work is complete."
        )
        output = await structured_call(
            prompt,
            GraphPlanOutput,
            phase_label="langgraph:plan",
        )
        if not isinstance(output, GraphPlanOutput):
            output = GraphPlanOutput.model_validate(output)
        return output.tasks

    async def worker(
        task: GraphTask,
        dependencies: Mapping[str, Mapping[str, object]],
    ) -> TaskExecution:
        dependency_json = json.dumps(
            dependencies, ensure_ascii=False, separators=(",", ":")
        )
        prompt = (
            "SPECIALIST WORKER TASK\n"
            f"ID: {task.id}\nTITLE: {task.title}\n"
            f"OBJECTIVE:\n{task.objective}\n"
            f"ACCEPTANCE CRITERIA:\n{task.acceptance_criteria}\n"
            f"TOOL USE REQUIRED: {'yes' if task.needs_tools else 'no'}\n"
            f"INSTRUCTIONS:\n{task.instructions or 'Use your judgment within this task.'}\n"
            f"RELEVANT CONTEXT:\n{task.context or 'No additional context.'}\n"
            "COMPLETED DEPENDENCY RESULTS (JSON):\n"
            f"{dependency_json}\n\n"
            "Execute only this task, not the overall objective. Use tools only when "
            "needed and available. Return TaskExecution. Use status=completed only when "
            "the acceptance criteria have actually been met and verification contains "
            "evidence you performed. Include real artifact paths/names only. If the task "
            "is too broad for one worker, use status=decompose and provide 1 to 12 "
            "smaller child task briefs. If blocked by missing information, permission, "
            "or unavailable capability, use status=blocked and explain precisely. "
            "Never invent successful actions, tests, or artifacts."
        )
        output = await structured_call(
            prompt,
            TaskExecution,
            phase_label=f"langgraph:worker:{task.id}",
            needs_tools=task.needs_tools,
        )
        if not isinstance(output, TaskExecution):
            output = TaskExecution.model_validate(output)
        return output

    async def finalizer(
        objective: str,
        results: Sequence[Mapping[str, object]],
    ) -> str:
        compact_results = json.dumps(
            list(results), ensure_ascii=False, separators=(",", ":")
        )
        prompt = (
            "Synthesize the verified results of a completed work graph for Alice's user. "
            "Be direct and truthful. Distinguish completed work from limitations. "
            "Do not claim anything beyond the supplied evidence.\n"
            f"ORIGINAL OBJECTIVE:\n{objective}\n\n"
            f"VERIFIED TASK RESULTS (JSON):\n{compact_results}\n\n"
            "Return a concise, useful final response in natural Spanish unless the "
            "objective clearly requires another language."
        )
        output = await structured_call(
            prompt,
            str,
            phase_label="langgraph:finalize",
        )
        if not isinstance(output, str) or not output.strip():
            raise ValueError("LangGraph finalizer returned an empty response.")
        return output.strip()

    return planner, worker, finalizer
