from __future__ import annotations

import asyncio
from collections.abc import Mapping

from alice.work.langgraph_runtime import (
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

        async def planner(_objective: str):
            return planned

        async def worker(
            task: GraphTask,
            dependencies: Mapping[str, Mapping[str, object]],
        ) -> TaskExecution:
            seen_dependencies[task.id] = set(dependencies)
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
                            depth=1,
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
                "book-model",
                "catalog-search",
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
        assert seen_dependencies["stock"] == set()
        assert result["error"] if "error" in result else True
        statuses = {
            update["id"]: update["status"]
            for update in result["task_updates"]
        }
        assert statuses == {
            "catalog": "decomposed",
            "stock": "completed",
            "book-model": "completed",
            "catalog-search": "completed",
        }

    asyncio.run(scenario())
