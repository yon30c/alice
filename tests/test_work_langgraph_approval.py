from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from alice.tool_permissions import background_work_scope, deny_background_write
from alice.work.execution import BackgroundWriteApprovalRequired
from alice.work.langgraph_runner import run_langgraph_work
from alice.work.langgraph_runtime import GraphTask, TaskExecution
from alice.work.runtime import resume_existing_work


class _Store:
    def __init__(self, pending_action=None):
        self.pending_action = pending_action
        self.work_state = {"pending_write_action": [pending_action]} if pending_action else {}
        self.started = []
        self.paused = []
        self.checkpoints = []
        self.completed = []

    async def get_work(self, conversation_id, request_id):
        return {"work_state": dict(self.work_state)}

    async def resume_waiting_work(self, claim, *, clarification_text, lease_seconds):
        return claim

    async def renew_work_lease(self, claim, *, lease_seconds):
        return None

    async def save_work_checkpoint(self, claim, *, state_updates):
        self.checkpoints.append(state_updates)
        self.work_state.update(state_updates)

    async def pause_work(self, claim, question, *, pending_action=None):
        self.paused.append(question)
        if pending_action is not None:
            self.work_state["pending_write_action"] = pending_action

    async def complete_turn(self, claim, result, *, work_state_updates=None):
        self.completed.append(result)
        if work_state_updates:
            self.work_state.update(work_state_updates)


class _CheckpointStore:
    def __init__(self):
        self.saver = InMemorySaver()


def test_langgraph_write_approval_survives_worker_retry_and_is_exactly_once():
    async def scenario():
        store = _Store()
        checkpoint_store = _CheckpointStore()
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        action = {
            "tool": "create_nextcloud_folder",
            "arguments": {"path": "/Experiments/approved"},
        }
        worker_calls = 0
        executed = []

        async def planner(objective):
            return [
                GraphTask(
                    id="write-folder",
                    title="Create approved folder",
                    objective=objective,
                    acceptance_criteria="The exact folder creation is verified",
                    needs_tools=True,
                )
            ]

        async def worker(task, dependencies):
            nonlocal worker_calls
            worker_calls += 1
            arguments = {"path": "/Experiments/approved"}
            denial = deny_background_write("create_nextcloud_folder", arguments)
            if denial is not None:
                raise BackgroundWriteApprovalRequired([{
                    "tool": "create_nextcloud_folder",
                    "arguments": arguments,
                }])
            executed.append(arguments)
            # The same approval must not authorize a second invocation.
            second_attempt = deny_background_write(
                "create_nextcloud_folder", arguments
            )
            assert second_attempt is not None
            return TaskExecution(
                status="completed",
                summary="The approved folder operation was executed once.",
                verification=["The permission guard accepted the exact approved call."],
            )

        async def finalizer(objective, results):
            return "Acción aprobada y verificada."

        async def enqueue_summary(*args):
            return None

        try:
            with background_work_scope():
                await run_langgraph_work(
                    store=store,
                    checkpoint_store=checkpoint_store,
                    claim=claim,
                    objective="Create the approved folder",
                    planner=planner,
                    worker=worker,
                    finalizer=finalizer,
                    enqueue_summary=enqueue_summary,
                )
        except BackgroundWriteApprovalRequired as error:
            assert error.actions == [action]
        else:
            raise AssertionError("The first attempt must require approval.")

        with background_work_scope(approved_action=action):
            result = await run_langgraph_work(
                store=store,
                checkpoint_store=checkpoint_store,
                claim=claim,
                objective="Create the approved folder",
                planner=planner,
                worker=worker,
                finalizer=finalizer,
                enqueue_summary=enqueue_summary,
            )

        assert result == "Acción aprobada y verificada."
        assert worker_calls == 2
        assert executed == [action["arguments"]]
        assert store.completed == [result]

    asyncio.run(scenario())


def test_resume_existing_langgraph_work_passes_confirmed_action_to_worker():
    async def scenario():
        action = {
            "tool": "create_nextcloud_folder",
            "arguments": {"path": "/Experiments/approved"},
        }
        store = _Store(action)
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        started = []

        def start_work(**kwargs):
            started.append(kwargs)

        class Logger:
            def info(self, *args, **kwargs):
                pass

        result = await resume_existing_work(
            store=store,
            request=object(),
            claim=claim,
            clarification_text="CONFIRMO",
            is_clarification=True,
            lease_seconds=60,
            start_work=start_work,
            transition_context=lambda state: ("worker", "gemma4"),
            logger=Logger(),
        )

        assert result is not None
        assert len(started) == 1
        assert started[0]["approved_action"] == action
        assert store.work_state["pending_write_action"] == [action]

    asyncio.run(scenario())


def test_resume_existing_work_does_not_grant_action_without_explicit_confirmation():
    async def scenario():
        action = {
            "tool": "create_nextcloud_folder",
            "arguments": {"path": "/Experiments/approved"},
        }
        store = _Store(action)
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        started = []

        class Logger:
            def info(self, *args, **kwargs):
                pass

        await resume_existing_work(
            store=store,
            request=object(),
            claim=claim,
            clarification_text="tal vez",
            is_clarification=True,
            lease_seconds=60,
            start_work=lambda **kwargs: started.append(kwargs),
            transition_context=lambda state: ("worker", "gemma4"),
            logger=Logger(),
        )

        assert not started
        assert len(store.paused) == 1
        assert store.work_state["pending_write_action"] == [action]

    asyncio.run(scenario())
