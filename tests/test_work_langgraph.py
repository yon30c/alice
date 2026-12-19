from __future__ import annotations

import asyncio
from collections.abc import Mapping

import pytest

from alice.work.langgraph_runtime import (
    GraphPlanOutput,
    GraphTask,
    TaskExecution,
    build_work_graph,
)


def test_work_graph_runs_dependency_order_and_recursive_decomposition() -> None:
    async def scenario() -> None:
        planned = [
            GraphTask(
                id="catalog",
                title="Catalog",
                objective="Build the book catalog",
                acceptance_criteria="Catalog operations work",
                needs_tools=True,
            ),
            GraphTask(
                id="stock",
                title="Stock",
                objective="Build stock tracking",
                acceptance_criteria="Stock quantities are tracked",
                depends_on=["catalog"],
            ),
        ]
        seen_dependencies: dict[str, set[str]] = {}
        seen_tool_requirements: dict[str, bool] = {}

        async def planner(_objective: str):
            return planned

        async def worker(
            task: GraphTask,
            dependencies: Mapping[str, Mapping[str, object]],
        ) -> TaskExecution:
            seen_dependencies[task.id] = set(dependencies)
            seen_tool_requirements[task.id] = task.needs_tools
            if task.id == "catalog":
                return TaskExecution(
                    status="decompose",
                    summary="The catalog needs separate model and search work.",
                    children=[
                        GraphTask(
                            id="book-model",
                            title="Book model",
                            objective="Define the book model",
                            acceptance_criteria="The model validates book records",
                        ),
                        GraphTask(
                            id="catalog-search",
                            title="Catalog search",
                            objective="Implement catalog search",
                            acceptance_criteria="Search returns matching books",
                            depth=1,
                        ),
                    ],
                )
            return TaskExecution(
                status="completed",
                summary=f"{task.id} is complete",
                verification=[f"verified:{task.id}"],
            )

        async def finalizer(objective: str, results):
            assert objective == "Build a bookstore inventory system"
            assert {item["task_id"] for item in results} == {
                "catalog/book-model",
                "catalog/catalog-search",
                "stock",
            }
            return "Inventory system verified."

        graph = build_work_graph(
            planner=planner,
            worker=worker,
            finalizer=finalizer,
        )
        result = await graph.ainvoke(
            {"objective": "Build a bookstore inventory system"}
        )

        assert result["final_result"] == "Inventory system verified."
        assert seen_dependencies["stock"] == {"catalog"}
        assert seen_tool_requirements["catalog"] is True
        assert seen_tool_requirements["catalog/book-model"] is True
        assert seen_tool_requirements["catalog/catalog-search"] is True
        statuses = {
            update["id"]: update["status"]
            for update in result["task_updates"]
        }
        assert statuses == {
            "catalog": "decomposed",
            "stock": "completed",
            "catalog/book-model": "completed",
            "catalog/catalog-search": "completed",
        }

    asyncio.run(scenario())



def test_graph_plan_output_and_dependency_cycle_validation() -> None:
    async def scenario() -> None:
        tasks = [
            GraphTask(
                id="a",
                title="Task A",
                objective="Do A",
                acceptance_criteria="A is verified",
                depends_on=["b"],
            ),
            GraphTask(
                id="b",
                title="Task B",
                objective="Do B",
                acceptance_criteria="B is verified",
                depends_on=["a"],
            ),
        ]
        plan = GraphPlanOutput(tasks=tasks)
        assert len(plan.tasks) == 2

        async def planner(_objective: str):
            return plan.tasks

        async def worker(_task: GraphTask, _dependencies):
            raise AssertionError("A cyclic plan must be rejected before dispatch.")

        async def finalizer(_objective: str, _results):
            raise AssertionError("A cyclic plan must not be finalized.")

        graph = build_work_graph(planner=planner, worker=worker, finalizer=finalizer)
        with pytest.raises(ValueError, match="cycle"):
            await graph.ainvoke({"objective": "Validate a cyclic plan"})

    asyncio.run(scenario())



def test_completed_task_execution_requires_verification_evidence() -> None:
    with pytest.raises(ValueError, match="verification evidence"):
        TaskExecution(
            status="completed",
            summary="The worker claims the task is complete.",
        )

    blocked = TaskExecution(status="blocked", summary="A required tool is unavailable.")
    decomposed = TaskExecution(\n        status="decompose",\n        summary="The task needs smaller tasks.",\n        children=[\n            GraphTask(\n                id="child",\n                title="Smaller task",\n                objective="Complete one part of the task",\n                acceptance_criteria="The part is complete and checkable",\n            )\n        ],\n    )
    assert blocked.status == "blocked"
    assert decomposed.status == "decompose"
