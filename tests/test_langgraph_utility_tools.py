from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from alice import main


@pytest.mark.asyncio
async def test_langgraph_utility_registry_binds_current_conversation_history(monkeypatch):
    conversation_id = uuid4()
    claim = SimpleNamespace(
        conversation_id=conversation_id,
        user_sequence=17,
    )
    calls = []

    class FakeConversationStore:
        async def search_messages(self, query, **kwargs):
            calls.append((query, kwargs))
            return [{"role": "user", "content": "Earlier Alice discussion"}]

    monkeypatch.setattr(
        main,
        "_require_conversation_store",
        lambda: FakeConversationStore(),
    )

    tools = main._build_langgraph_utility_tools(claim=claim)
    history_tool = next(
        tool for tool in tools if tool.name == "search_conversation_history"
    )

    result = await history_tool.ainvoke({"query": "Alice memory"})

    assert result["status"] == "success"
    assert result["count"] == 1
    assert calls == [
        (
            "Alice memory",
            {
                "conversation_id": conversation_id,
                "before_sequence": 17,
                "exclude_conversation_id": None,
                "limit": 5,
            },
        )
    ]


@pytest.mark.asyncio
async def test_langgraph_utility_registry_can_search_other_conversations(monkeypatch):
    current_conversation_id = uuid4()
    claim = SimpleNamespace(
        conversation_id=current_conversation_id,
        user_sequence=23,
    )
    calls = []

    class FakeConversationStore:
        async def search_messages(self, query, **kwargs):
            calls.append(kwargs)
            return []

    monkeypatch.setattr(
        main,
        "_require_conversation_store",
        lambda: FakeConversationStore(),
    )

    tools = main._build_langgraph_utility_tools(claim=claim)
    history_tool = next(
        tool for tool in tools if tool.name == "search_conversation_history"
    )

    result = await history_tool.ainvoke(
        {"query": "old project", "scope": "all"}
    )

    assert result["status"] == "success"
    assert calls == [
        {
            "conversation_id": None,
            "before_sequence": None,
            "exclude_conversation_id": current_conversation_id,
            "limit": 5,
        }
    ]
