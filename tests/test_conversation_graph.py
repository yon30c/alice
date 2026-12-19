from __future__ import annotations

from types import SimpleNamespace

import pytest
from langchain_core.tools import tool
from langgraph.checkpoint.memory import MemorySaver
from ollama import AsyncClient

from alice.conversation_graph import build_conversation_graph


class FakeOllama:
    def __init__(self) -> None:
        self.calls = 0

    async def chat(self, **kwargs):
        self.calls += 1
        if "tools" not in kwargs:
            return SimpleNamespace(
                message=SimpleNamespace(content="Found alice.", tool_calls=[])
            )
        if self.calls == 1:
            return SimpleNamespace(
                message=SimpleNamespace(
                    content="",
                    tool_calls=[
                        SimpleNamespace(
                            function=SimpleNamespace(
                                name="lookup",
                                arguments={"value": "alice"},
                            )
                        )
                    ],
                )
            )
        tool_messages = [m for m in kwargs["messages"] if m["role"] == "tool"]
        assert tool_messages
        return SimpleNamespace(
            message=SimpleNamespace(
                content="Found alice.",
                tool_calls=[],
            )
        )


@pytest.mark.asyncio
async def test_conversation_graph_runs_native_ollama_tool_cycle():
    @tool
    def lookup(value: str) -> str:
        """Return a deterministic lookup result."""
        return f"result:{value}"

    client = FakeOllama()
    graph = build_conversation_graph(
        client=client,  # type: ignore[arg-type]
        model="test-model",
        tools=[lookup],
        system_prompt="You are Alice.",
    )

    result = await graph.ainvoke({"messages": [("user", "Find alice.")]})

    assert client.calls == 2
    assert result["messages"][-1].content == "Found alice."
    assert any(getattr(message, "name", None) == "lookup" for message in result["messages"])


@pytest.mark.asyncio
async def test_conversation_graph_without_tools_finishes_after_one_model_call():
    client = FakeOllama()
    graph = build_conversation_graph(
        client=client,  # type: ignore[arg-type]
        model="test-model",
        tools=[],
        system_prompt="You are Alice.",
    )

    result = await graph.ainvoke({"messages": [("user", "Hello.")]})

    assert client.calls == 1
    assert result["messages"][-1].content == "Found alice."
