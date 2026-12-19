from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.tools import StructuredTool

from alice.tool_trace import track_tool
from alice.work.langgraph_callbacks import build_langgraph_callbacks


class FakeInferenceGate:
    def __init__(self) -> None:
        self.phases: list[str] = []

    @asynccontextmanager
    async def acquire(self, priority, *, request_id, phase_label):
        assert priority == "BACKGROUND"
        assert request_id is not None
        self.phases.append(phase_label)
        yield 0.0


class ScriptedOllama:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls: list[dict[str, object]] = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        if not self.responses:
            raise AssertionError("Unexpected Ollama call.")
        response = self.responses.pop(0)
        if response == "CALL_SAMPLE_LOOKUP":
            message = SimpleNamespace(
                content="",
                tool_calls=[
                    SimpleNamespace(
                        function=SimpleNamespace(
                            name="sample_lookup",
                            arguments={"query": "Alice"},
                        )
                    )
                ],
            )
        else:
            message = SimpleNamespace(content=response, tool_calls=[])
        return SimpleNamespace(message=message)


@pytest.mark.asyncio
async def test_callbacks_use_langgraph_tool_cycle_and_isolated_phase_calls():
    tool_calls: list[str] = []

    async def sample_lookup(query: str):
        tool_calls.append(query)
        return {"status": "success", "matches": ["Alice"]}

    tool = StructuredTool.from_function(
        coroutine=track_tool(sample_lookup),
        name="sample_lookup",
        description="Look up a sample record.",
    )
    client = ScriptedOllama([
        json.dumps({
            "tasks": [{
                "id": "research",
                "title": "Research",
                "objective": "Look up the Alice record.",
                "acceptance_criteria": "The returned record is inspected.",
                "depends_on": [],
                "depth": 0,
                "needs_tools": True,
                "instructions": "",
                "context": "",
            }]
        }),
        "CALL_SAMPLE_LOOKUP",
        json.dumps({
            "status": "completed",
            "summary": "Research completed.",
            "artifacts": [],
            "verification": ["The returned lookup result was inspected."],
            "children": [],
        }),
        "Trabajo completado con evidencia.",
    ])
    gate = FakeInferenceGate()
    request_id = uuid4()
    planner, worker, finalizer = build_langgraph_callbacks(
        client=client,
        model="fake-model",
        tools=[tool],
        inference_gate=gate,
        request_id=request_id,
        generation_timeout=5,
        max_tokens=512,
    )

    tasks = await planner("Research the Alice record using tools.")
    assert len(tasks) == 1
    assert tasks[0].needs_tools is True

    result = await worker(tasks[0], {})
    assert result.status == "completed"
    assert tool_calls == ["Alice"]
    assert any("ToolNode ejecutó sample_lookup" in item for item in result.verification)

    final = await finalizer(
        "Research the Alice record using tools.",
        [{"task_id": tasks[0].id, "summary": result.summary}],
    )
    assert final == "Trabajo completado con evidencia."
    assert len(client.calls) == 4
    assert gate.phases == [
        "langgraph:plan",
        "langgraph:worker:research",
        "langgraph:finalize",
    ]
    assert not client.responses


@pytest.mark.asyncio
async def test_explicit_no_tools_objective_overrides_planner_tool_flag():
    client = ScriptedOllama([
        json.dumps({
            "tasks": [{
                "id": "design",
                "title": "Conceptual design",
                "objective": "Design the data model.",
                "acceptance_criteria": "The model is specified.",
                "depends_on": [],
                "depth": 0,
                "needs_tools": True,
                "instructions": "",
                "context": "",
            }]
        })
    ])
    planner, _, _ = build_langgraph_callbacks(
        client=client,
        model="fake-model",
        tools=[],
        inference_gate=FakeInferenceGate(),
        request_id=uuid4(),
        generation_timeout=5,
        max_tokens=512,
    )

    tasks = await planner(
        "Diseña conceptualmente el modelo. No crees archivos y no solicites herramientas."
    )
    assert len(tasks) == 1
    assert tasks[0].needs_tools is False
    assert not client.responses
