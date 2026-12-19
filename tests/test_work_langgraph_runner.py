from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import asyncio
from langgraph.checkpoint.memory import InMemorySaver

from alice.work.langgraph_runner import run_langgraph_work
from alice.work.langgraph_runtime import GraphTask, TaskExecution


class FakeStore:
    def __init__(self) -> None:
        self.checkpoints: list[dict[str, object]] = []
        self.completed: list[str] = []
        self.paused: list[str] = []

    async def save_work_checkpoint(self, claim, *, state_updates):
        self.checkpoints.append(state_updates)

    async def complete_turn(self, claim, result):
        self.completed.append(result)

    async def pause_work(self, claim, question):
        self.paused.append(question)


class FakeCheckpointStore:
    def __init__(self) -> None:
        self.saver = InMemorySaver()


def test_langgraph_runner_persists_and_completes_work():
    async def scenario():
        store = FakeStore()
        checkpoint_store = FakeCheckpointStore()
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        summaries: list[object] = []

        async def planner(objective):
            return [
                GraphTask(
                    id="one",
                    title="Do one thing",
                    objective=objective,
                    acceptance_criteria="Return a verified result",
                )
            ]

        async def worker(task, dependencies):
            return TaskExecution(
                status="completed",
                summary="Task completed",
                verification=["Worker returned a verified result"],
            )

        async def finalizer(objective, results):
            return "Trabajo terminado."

        async def enqueue_summary(store_arg, conversation_id):
            summaries.append(conversation_id)

        result = await run_langgraph_work(
            store=store,
            checkpoint_store=checkpoint_store,
            claim=claim,
            objective="Test objective",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
        )

        assert result == "Trabajo terminado."
        assert store.completed == [result]
        assert not store.paused
        assert store.checkpoints
        assert store.checkpoints[-1]["langgraph_status"] == "completed"
        assert summaries == [claim.conversation_id]


    def test_langgraph_runner_pauses_when_a_task_is_blocked():
        async def scenario():


    asyncio.run(scenario())

        store = FakeStore()
        checkpoint_store = FakeCheckpointStore()
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())

        async def planner(objective):
            return [
                GraphTask(
                    id="blocked-task",
                    title="Blocked task",
                    objective=objective,
                    acceptance_criteria="Needs user input",
                )
            ]

        async def worker(task, dependencies):
            return TaskExecution(
                status="blocked",
                summary="Falta una decisión del usuario.",
            )

        async def finalizer(objective, results):
            raise AssertionError("A blocked graph must not be finalized.")

        async def enqueue_summary(store_arg, conversation_id):
            raise AssertionError("A blocked graph must not enqueue a summary.")

        result = await run_langgraph_work(
            store=store,
            checkpoint_store=checkpoint_store,
            claim=claim,
            objective="Test blocked objective",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
        )

        assert "Falta una decisión" in result
        assert not store.completed
        assert len(store.paused) == 1
        assert store.checkpoints[-1]["langgraph_status"] == "blocked"


    asyncio.run(scenario())
