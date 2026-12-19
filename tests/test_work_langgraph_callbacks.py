from __future__ import annotations

import asyncio
from collections.abc import Mapping
from uuid import uuid4

from pydantic_ai import ToolOutput

from alice.main import _is_structured_output_type

from alice.work.langgraph_callbacks import build_langgraph_callbacks
from alice.work.langgraph_runtime import GraphPlanOutput, GraphTask, TaskExecution


def test_langgraph_callbacks_use_structured_outputs_and_isolated_agents() -> None:
    async def scenario() -> None:
        calls: list[tuple[type, str, bool]] = []
        agents: list[bool] = []

        def agent_factory(needs_tools: bool):
            agents.append(needs_tools)
            return {"tools": needs_tools}

        async def generate(
            prompt: str,
            _claim,
            *,
            output_type,
            request_id,
            max_tokens,
            phase_label,
            agent_mode,
            agent_override,
        ):
            assert request_id == request_id_expected
            assert max_tokens == 700
            assert agent_mode == ("full" if agent_override["tools"] else "light")
            normalized_type = TaskExecution if isinstance(output_type, ToolOutput) else output_type
            calls.append((normalized_type, phase_label, agent_override["tools"]))
            if output_type is GraphPlanOutput:
                return GraphPlanOutput(
                    tasks=[
                        GraphTask(
                            id="research",
                            title="Research",
                            objective="Research the topic",
                            acceptance_criteria="Sources are summarized",
                            needs_tools=True,
                        )
                    ]
                )
            if output_type is TaskExecution or isinstance(output_type, ToolOutput):
                return TaskExecution(
                    status="completed",
                    summary="Research completed",
                    verification=["Reviewed two sources"],
                )
            return "Trabajo completado con evidencia."

        request_id_expected = uuid4()
        planner, worker, finalizer = build_langgraph_callbacks(
            generate=generate,
            claim=object(),
            request_id=request_id_expected,
            agent_factory=agent_factory,
            max_tokens=700,
        )

        tasks = await planner("Research a topic")
        assert len(tasks) == 1
        task = tasks[0]
        assert task.needs_tools is True

        dependencies: Mapping[str, Mapping[str, object]] = {}
        result = await worker(task, dependencies)
        assert result.status == "completed"
        assert result.verification == ["Reviewed two sources"]

        final = await finalizer(
            "Research a topic",
            [{"task_id": task.id, "summary": result.summary}],
        )
        assert final == "Trabajo completado con evidencia."
        assert agents == [False, True, False]
        assert calls == [
            (GraphPlanOutput, "langgraph:plan", False),
            (TaskExecution, "langgraph:worker:research", True),
            (str, "langgraph:finalize", False),
        ]

    asyncio.run(scenario())



def test_tool_output_is_recognized_as_structured_generation() -> None:
    wrapped = ToolOutput(TaskExecution)
    assert _is_structured_output_type(wrapped)
    assert _is_structured_output_type(TaskExecution)
    assert not _is_structured_output_type(str)
