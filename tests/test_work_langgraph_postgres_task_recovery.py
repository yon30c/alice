from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runner import run_langgraph_work
from alice.work.langgraph_runtime import GraphTask, TaskExecution


class _ConversationStore:
    """Conversation-work adapter; LangGraph state itself lives in PostgreSQL."""

    def __init__(self):
        self.saved = []
        self.completed = []
        self.paused = []

    async def save_work_checkpoint(self, claim, *, state_updates):
        self.saved.append(dict(state_updates))

    async def complete_turn(self, claim, result, *, work_state_updates=None):
        self.completed.append(result)
        if work_state_updates:
            self.saved.append(dict(work_state_updates))

    async def pause_work(self, claim, question, *, pending_action=None):
        self.paused.append(question)


def test_postgres_restart_resumes_dependency_chain_without_replaying_completed_tasks():
    """Resume a failed multi-step graph through a newly opened PostgreSQL checkpointer.

    Set ALICE_CONVERSATIONS_DATABASE_URL to a test database with the
    alice_langgraph checkpoint migrations already applied. The worker failure
    simulates an abrupt interruption at task C; the original pool is closed
    and a fresh runner/checkpointer resumes the persisted thread.
    """
    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario():
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        thread_id = str(claim.request_id)
        store = _ConversationStore()
        calls = {"planner": 0, "A": 0, "B": 0, "C": 0, "finalizer": 0}
        interrupted = False

        async def planner(objective):
            calls["planner"] += 1
            return [
                GraphTask(
                    id="task-A",
                    title="Prepare source data",
                    objective="Prepare the source data.",
                    acceptance_criteria="Source data is validated.",
                ),
                GraphTask(
                    id="task-B",
                    title="Transform source data",
                    objective="Transform the validated source data.",
                    acceptance_criteria="Transformed data is validated.",
                    depends_on=["task-A"],
                ),
                GraphTask(
                    id="task-C",
                    title="Build final output",
                    objective="Build the final output from transformed data.",
                    acceptance_criteria="The final output passes verification.",
                    depends_on=["task-B"],
                ),
            ]

        async def worker(task, dependencies):
            nonlocal interrupted
            key = task.id[-1]
            calls[key] += 1

            if task.id == "task-B":
                assert "task-A" in dependencies
                assert dependencies["task-A"]["summary"] == "A completed"
            if task.id == "task-C":
                assert "task-B" in dependencies
                assert dependencies["task-B"]["summary"] == "B completed"
                if not interrupted:
                    interrupted = True
                    raise RuntimeError("SIMULATED_PROCESS_INTERRUPTION")

            return TaskExecution(
                status="completed",
                summary=f"{key} completed",
                verification=[f"Verified task {key}"],
                artifacts=[f"artifact-{key}.txt"],
            )

        async def finalizer(objective, results):
            calls["finalizer"] += 1
            completed = {item["task_id"] for item in results}
            assert completed == {"task-A", "task-B", "task-C"}
            return "RECUPERACIÓN COMPLETA: A, B y C sin repetir tareas completadas."

        async def enqueue_summary(*args):
            return None

        first = LangGraphCheckpointStore(database_url)
        second = None
        try:
            await first.open()
            with pytest.raises(RuntimeError, match="SIMULATED_PROCESS_INTERRUPTION"):
                await run_langgraph_work(
                    store=store,
                    checkpoint_store=first,
                    claim=claim,
                    objective="Build a verified output through three dependent stages.",
                    planner=planner,
                    worker=worker,
                    finalizer=finalizer,
                    enqueue_summary=enqueue_summary,
                )

            assert calls == {
                "planner": 1, "A": 1, "B": 1, "C": 1, "finalizer": 0
            }

            # Close every connection in the original pool, then use a new
            # checkpointer instance against the same PostgreSQL checkpoint DB.
            await first.close()
            second = LangGraphCheckpointStore(database_url)
            await second.open()

            result = await run_langgraph_work(
                store=store,
                checkpoint_store=second,
                claim=claim,
                objective="Build a verified output through three dependent stages.",
                planner=planner,
                worker=worker,
                finalizer=finalizer,
                enqueue_summary=enqueue_summary,
            )

            assert result == (
                "RECUPERACIÓN COMPLETA: A, B y C sin repetir tareas completadas."
            )
            assert calls == {
                "planner": 1,
                "A": 1,
                "B": 1,
                "C": 2,
                "finalizer": 1,
            }
            assert store.completed == [result]
            assert store.saved
            latest = store.saved[-1]["langgraph"]
            assert latest["completed_count"] == 3
            assert latest["task_count"] == 3
            assert latest["final_result"] == result
        finally:
            active = second or first
            try:
                delete_thread = getattr(active.saver, "adelete_thread", None)
                if delete_thread is not None:
                    await delete_thread(thread_id)
            finally:
                await active.close()

    asyncio.run(scenario())
