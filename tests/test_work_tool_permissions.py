from __future__ import annotations

from dataclasses import dataclass

from alice.work.execution import SIDE_EFFECT_TOOL_NAMES, read_only_worker_tools


@dataclass
class FakeTool:
    name: str


def test_langgraph_worker_tool_filter_excludes_every_registered_side_effect():
    side_effect_tools = [FakeTool(name) for name in sorted(SIDE_EFFECT_TOOL_NAMES)]
    read_only_tools = [FakeTool("web_search"), FakeTool("read_workspace_file")]

    available = read_only_worker_tools([*side_effect_tools, *read_only_tools])

    assert {tool.name for tool in available} == {
        "web_search",
        "read_workspace_file",
    }
    assert not ({tool.name for tool in available} & SIDE_EFFECT_TOOL_NAMES)


def test_langgraph_worker_tool_filter_keeps_unknown_tools_read_only_by_default():
    # New tools must be explicitly added to SIDE_EFFECT_TOOL_NAMES before
    # they can be treated as mutating; this test documents the allow-by-default
    # contract so registry changes receive deliberate review.
    available = read_only_worker_tools([FakeTool("new_read_tool")])
    assert [tool.name for tool in available] == ["new_read_tool"]
