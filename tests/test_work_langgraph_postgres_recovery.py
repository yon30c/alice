from __future__ import annotations

import asyncio
import os
from types import SimpleNamespace
from uuid import uuid4

import pytest

from alice.tool_permissions import background_work_scope, deny_background_write
from alice.work.execution import BackgroundWriteApprovalRequired
from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runner import run_langgraph_work
from alice.work.langgraph_runtime import GraphTask, TaskExecution
from alice.work.runtime import resume_existing_work


class _PersistentWorkStore:
    """Small conversation-store stand-in; its state survives checkpoint-pool restart."""

    def __init__(self):
        self.work_state = {"orchestrator": "langgraph"}
        self.completed = []
        self.paused = []

    async def get_work(self, conversation_id, request_id):
        return {"work_state": dict(self.work_state)}

    async def save_work_checkpoint(self, claim, *, state_updates):
        self.work_state.update(state_updates)

    async def pause_work(self, claim, question, *, pending_action=None):
        self.paused.append(question)
        if pending_action is not None:
            self.work_state["pending_write_action"] = pending_action

    async def resume_waiting_work(self, claim, *, clarification_text, lease_seconds):
        return claim

    async def renew_work_lease(self, claim, *, lease_seconds):
        return None

    async def complete_turn(self, claim, result, *, work_state_updates=None):
        self.completed.append(result)
        if work_state_updates:
            self.work_state.update(work_state_updates)


class _Logger:
    def info(self, *args, **kwargs):
        pass


def test_postgres_checkpoint_recovery_preserves_exactly_once_write_approval():
    """Exercise approval, pool shutdown/reopen, graph resume, and one-shot permission.

    Set ALICE_CONVERSATIONS_DATABASE_URL to a test database whose alice_langgraph
    checkpoint tables have already been migrated. The test creates a unique thread.
    """

    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario():
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        thread_id = str(claim.request_id)
        store = _PersistentWorkStore()
        action = {
            "tool": "create_nextcloud_folder",
            "arguments": {"path": f"/Experiments/{thread_id}"},
        }
        planner_calls = 0
        worker_calls = 0
        executed = []

        async def planner(objective):
            nonlocal planner_calls
            planner_calls += 1
            return [
                GraphTask(
                    id="create-folder",
                    title="Create the approved folder",
                    objective=objective,
                    acceptance_criteria="The exact folder creation is verified.",
                    needs_tools=True,
                )
            ]

        async def worker(task, dependencies):
            nonlocal worker_calls
            worker_calls += 1
            arguments = dict(action["arguments"])
            denial = deny_background_write("create_nextcloud_folder", arguments)
            if denial is not None:
                raise BackgroundWriteApprovalRequired([{
                    "tool": "create_nextcloud_folder",
                    "arguments": arguments,
                }])

            executed.append(arguments)
            # The one-shot grant must reject a duplicate invocation.
            duplicate = deny_background_write("create_nextcloud_folder", arguments)
            assert duplicate is not None
            return TaskExecution(
                status="completed",
                summary="The approved folder operation ran once.",
                verification=["The exact approved call was accepted once."],
            )

        async def finalizer(objective, results):
            return "APROBACIÓN RECUPERADA Y ESCRITURA EJECUTADA UNA SOLA VEZ."

        async def enqueue_summary(*args):
            return None

        first_checkpoint_store = LangGraphCheckpointStore(database_url)
        second_checkpoint_store = None
        try:
            await first_checkpoint_store.open()
            try:
                with background_work_scope():
                    await run_langgraph_work(
                        store=store,
                        checkpoint_store=first_checkpoint_store,
                        claim=claim,
                        objective="Create the approved experiment folder.",
                        planner=planner,
                        worker=worker,
                        finalizer=finalizer,
                        enqueue_summary=enqueue_summary,
                    )
            except BackgroundWriteApprovalRequired as error:
                assert error.actions == [action]
                await store.pause_work(
                    claim,
                    "Waiting for explicit approval.",
                    pending_action=[action],
                )
            else:
                raise AssertionError("The initial attempt must require approval.")

            assert planner_calls == 1
            assert worker_calls == 1
            assert not executed

            # Simulate process shutdown: close the original PostgreSQL pool and
            # construct a fresh checkpointer before resuming the same thread.
            await first_checkpoint_store.close()
            second_checkpoint_store = LangGraphCheckpointStore(database_url)
            await second_checkpoint_store.open()

            started = []

            def start_work(**kwargs):
                started.append(kwargs)

            resumed = await resume_existing_work(
                store=store,
                request=object(),
                claim=claim,
                clarification_text="CONFIRMO",
                is_clarification=True,
                lease_seconds=60,
                start_work=start_work,
                transition_context=lambda state: ("worker", "gemma4"),
                logger=_Logger(),
            )
            assert resumed is not None
            assert len(started) == 1
            assert started[0]["approved_action"] == action
            # Approval remains durable until the resumed worker starts;\n            # clearing it here would create a crash window before execution.\n            assert store.work_state["pending_write_action"] == [action]

            with background_work_scope(approved_action=started[0]["approved_action"]):
                result = await run_langgraph_work(
                    store=store,
                    checkpoint_store=second_checkpoint_store,
                    claim=claim,
                    objective="Create the approved experiment folder.",
                    planner=planner,
                    worker=worker,
                    finalizer=finalizer,
                    enqueue_summary=enqueue_summary,
                )

            assert result == "APROBACIÓN RECUPERADA Y ESCRITURA EJECUTADA UNA SOLA VEZ."
            assert planner_calls == 1, "The persisted plan must not be generated again."
            assert worker_calls == 2, "Only the interrupted worker should be retried."
            assert executed == [action["arguments"]]
            assert store.completed == [result]
        finally:
            if second_checkpoint_store is not None:
                try:
                    delete_thread = getattr(second_checkpoint_store.saver, "adelete_thread", None)
                    if delete_thread is not None:
                        await delete_thread(thread_id)
                finally:
                    await second_checkpoint_store.close()
            else:
                await first_checkpoint_store.close()

    asyncio.run(scenario())
