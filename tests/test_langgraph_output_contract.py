from __future__ import annotations

import pytest
from pydantic import ValidationError

from alice.work.langgraph_runtime import GraphTask, TaskExecution


def _child() -> GraphTask:
    return GraphTask(
        id="child",
        title="Child task",
        objective="Perform the child task",
        acceptance_criteria="The child task has a verifiable result.",
    )


def test_completed_task_requires_verification_and_no_children() -> None:
    with pytest.raises(ValidationError, match="verification evidence"):
        TaskExecution(status="completed", summary="Finished")

    with pytest.raises(ValidationError, match="cannot include child tasks"):
        TaskExecution(
            status="completed",
            summary="Finished",
            verification=["Checked output"],
            children=[_child()],
        )


def test_blocked_task_cannot_include_children() -> None:
    with pytest.raises(ValidationError, match="Blocked tasks cannot include child tasks"):
        TaskExecution(status="blocked", summary="Blocked", children=[_child()])


def test_decompose_requires_children() -> None:
    with pytest.raises(ValidationError, match="must include at least one child"):
        TaskExecution(status="decompose", summary="Needs decomposition")

    result = TaskExecution(
        status="decompose",
        summary="Split into a child task",
        children=[_child()],
    )
    assert len(result.children) == 1
