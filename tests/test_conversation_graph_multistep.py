from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.tools import tool

from alice.conversation_graph import build_conversation_graph


class MultiStepOllama:
    def __init__(self) -> None:
        self.calls = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        if len(self.calls) == 1:
            return SimpleNamespace(message=SimpleNamespace(
                content="",
                tool_calls=[SimpleNamespace(function=SimpleNamespace(
                    name="first_lookup", arguments={"value": "alpha"}
                ))],
            ))
        if len(self.calls) == 2:
            tool_results = [m for m in kwargs["messages"] if m["role"] == "tool"]
            assert tool_results
            return SimpleNamespace(message=SimpleNamespace(
                content="",
                tool_calls=[SimpleNamespace(function=SimpleNamespace(
                    name="second_lookup", arguments={"value": "beta"}
                ))],
            ))
        tool_results = [m for m in kwargs["messages"] if m["role"] == "tool"]
        assert len(tool_results) == 2
        return SimpleNamespace(message=SimpleNamespace(
            content='{"status":"completed","summary":"Both lookups finished","verification":["two tool results received"],"artifacts":[],"children":[]}',
            tool_calls=[],
        ))


@pytest.mark.asyncio
async def test_conversation_graph_supports_multiple_tool_rounds_before_structured_output():
    @tool
    def first_lookup(value: str) -> str:
        """Return the first deterministic lookup."""
        return f"first:{value}"

    @tool
    def second_lookup(value: str) -> str:
        """Return the second deterministic lookup."""
        return f"second:{value}"

    client = MultiStepOllama()
    graph = build_conversation_graph(
        client=client,  # type: ignore[arg-type]
        model="test-model",
        tools=[first_lookup, second_lookup],
        system_prompt="You are Alice.",
        response_format={"type": "object"},
    )

    result = await graph.ainvoke({"messages": [("user", "Perform both lookups.")]})

    assert len(client.calls) == 3
    assert "format" not in client.calls[0]
    assert "format" in client.calls[1]
    assert "format" in client.calls[2]
    assert result["messages"][-1].content.startswith('{"status":"completed"')
