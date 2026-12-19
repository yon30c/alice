from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from uuid import uuid4

import pytest
from langchain_core.tools import StructuredTool

from alice.tool_trace import track_tool
from alice.work.langgraph_callbacks import build_langgraph_callbacks
from alice.work.langgraph_runtime import GraphTask


class FakeInferenceGate:
    @asynccontextmanager
    async def acquire(self, priority, *, request_id, phase_label):
        assert priority == "BACKGROUND"
        assert request_id is not None
        yield 0.0


class FakeOllama:
    def __init__(self):
        self.calls = 0

    async def chat(self, **kwargs):
        self.calls += 1
        if kwargs.get("tools"):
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
            message = SimpleNamespace(
                content=json.dumps({
                    "status": "completed",
                    "summary": "The lookup was completed.",
                    "artifacts": [],
                    "verification": ["The returned lookup result was inspected."],
                    "children": [],
                }),
                tool_calls=[],
            )
        return SimpleNamespace(message=message)


@pytest.mark.asyncio
async def test_langgraph_worker_executes_tools_and_records_evidence():
    calls = []

    async def sample_lookup(query: str):
        calls.append(query)
        return {"status": "success", "matches": ["Alice"]}

    tool = StructuredTool.from_function(
        coroutine=track_tool(sample_lookup),
        name="sample_lookup",
        description="Look up a sample record.",
    )
    client = FakeOllama()
    _, worker, _ = build_langgraph_callbacks(
        client=client,
        model="fake-model",
        tools=[tool],
        inference_gate=FakeInferenceGate(),
        request_id=uuid4(),
        generation_timeout=5,
        max_tokens=512,
    )

    output = await worker(
        GraphTask(
            id="lookup",
            title="Look up Alice",
            objective="Look up the Alice record.",
            acceptance_criteria="The lookup result is inspected.",
            needs_tools=True,
        ),
        {},
    )

    assert calls == ["Alice"]
    assert client.calls == 2
    assert output.status == "completed"
    assert any("ToolNode ejecutó sample_lookup" in item for item in output.verification)


@pytest.mark.asyncio
async def test_langgraph_worker_cannot_complete_tool_task_without_tool_execution():
    client = FakeOllama()

    class NoToolCallOllama(FakeOllama):
        async def chat(self, **kwargs):
            self.calls += 1
            message = SimpleNamespace(
                content=json.dumps({
                    "status": "completed",
                    "summary": "Pretend work is complete.",
                    "artifacts": [],
                    "verification": ["Model claimed success."],
                    "children": [],
                }),
                tool_calls=[],
            )
            return SimpleNamespace(message=message)

    client = NoToolCallOllama()
    _, worker, _ = build_langgraph_callbacks(
        client=client,
        model="fake-model",
        tools=[],
        inference_gate=FakeInferenceGate(),
        request_id=uuid4(),
        generation_timeout=5,
        max_tokens=512,
    )

    output = await worker(
        GraphTask(
            id="required",
            title="Inspect external data",
            objective="Inspect external data.",
            acceptance_criteria="A real tool result is inspected.",
            needs_tools=True,
        ),
        {},
    )

    assert output.status == "blocked"
    assert "no se registró ninguna ejecución exitosa" in output.summary
