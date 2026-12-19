from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver

from alice.work.langgraph_runner import run_langgraph_work
from alice.work.langgraph_runtime import GraphTask, TaskExecution


class FakeStore:
    def __init__(self) -> None:
        self.checkpoints: list[dict[str, object]] = []
        self.completed: list[str] = []
        self.paused: list[str] = []
        self.final_state_updates: list[dict[str, object]] = []
        self.fail_first_completion = False

    async def save_work_checkpoint(self, claim, *, state_updates):
        self.checkpoints.append(state_updates)

    async def complete_turn(self, claim, result, *, work_state_updates=None):
        if self.fail_first_completion:
            self.fail_first_completion = False
            raise ConnectionError("simulated crash before conversation completion")
        self.completed.append(result)
        if work_state_updates:
            self.final_state_updates.append(work_state_updates)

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

    asyncio.run(scenario())


def test_langgraph_runner_pauses_when_a_task_is_blocked():
    async def scenario():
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


def test_langgraph_runner_resumes_blocked_task_with_user_clarification():
    async def scenario():
        store = FakeStore()
        checkpoint_store = FakeCheckpointStore()
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        attempts = 0

        async def planner(objective):
            return [
                GraphTask(
                    id="needs-input",
                    title="Task needing input",
                    objective=objective,
                    acceptance_criteria="Use the user's decision",
                )
            ]

        async def worker(task, dependencies):
            nonlocal attempts
            attempts += 1
            if "USER CLARIFICATION:" not in task.context:
                return TaskExecution(
                    status="blocked",
                    summary="Necesito una decisión del usuario.",
                )
            return TaskExecution(
                status="completed",
                summary="Se aplicó la decisión del usuario.",
                verification=["La aclaración recibida figura en el contexto de la tarea."],
            )

        async def finalizer(objective, results):
            return "Trabajo reanudado correctamente."

        async def enqueue_summary(store_arg, conversation_id):
            return None

        first = await run_langgraph_work(
            store=store,
            checkpoint_store=checkpoint_store,
            claim=claim,
            objective="Test resumable objective",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
        )
        assert "Necesito una decisión" in first
        assert store.paused

        second = await run_langgraph_work(
            store=store,
            checkpoint_store=checkpoint_store,
            claim=claim,
            objective="Test resumable objective",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
            clarification="Usa el formato CSV.",
        )

        assert second == "Trabajo reanudado correctamente."
        assert attempts == 2
        assert store.completed == [second]

    asyncio.run(scenario())


def test_langgraph_runner_resumes_interrupted_worker_from_checkpoint():
    async def scenario():
        store = FakeStore()
        checkpoint_store = FakeCheckpointStore()
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        planner_calls = 0
        worker_calls = 0

        class ApprovalRequired(RuntimeError):
            pass

        async def planner(objective):
            nonlocal planner_calls
            planner_calls += 1
            return [
                GraphTask(
                    id="write-task",
                    title="Perform approved write",
                    objective=objective,
                    acceptance_criteria="The approved write is verified",
                    needs_tools=True,
                )
            ]

        async def worker(task, dependencies):
            nonlocal worker_calls
            worker_calls += 1
            if worker_calls == 1:
                raise ApprovalRequired("User approval is required.")
            return TaskExecution(
                status="completed",
                summary="Approved write completed.",
                verification=["The worker confirmed the requested write."],
            )

        async def finalizer(objective, results):
            return "La acción aprobada terminó correctamente."

        async def enqueue_summary(store_arg, conversation_id):
            return None

        try:
            await run_langgraph_work(
                store=store,
                checkpoint_store=checkpoint_store,
                claim=claim,
                objective="Perform an approved write",
                planner=planner,
                worker=worker,
                finalizer=finalizer,
                enqueue_summary=enqueue_summary,
            )
        except ApprovalRequired:
            pass
        else:
            raise AssertionError("The first worker attempt should request approval.")

        result = await run_langgraph_work(
            store=store,
            checkpoint_store=checkpoint_store,
            claim=claim,
            objective="Perform an approved write",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
        )

        assert result == "La acción aprobada terminó correctamente."
        assert planner_calls == 1
        assert worker_calls == 2
        assert store.completed == [result]

    asyncio.run(scenario())


def test_langgraph_runner_supports_maximum_initial_dependency_chain():
    async def scenario():
        store = FakeStore()
        checkpoint_store = FakeCheckpointStore()
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        worker_calls: list[str] = []

        async def planner(objective):
            return [
                GraphTask(
                    id=f"stage-{index}",
                    title=f"Stage {index}",
                    objective=f"Execute stage {index}",
                    acceptance_criteria=f"Stage {index} is verified",
                    depends_on=[f"stage-{index - 1}"] if index else [],
                )
                for index in range(12)
            ]

        async def worker(task, dependencies):
            worker_calls.append(task.id)
            return TaskExecution(
                status="completed",
                summary=f"{task.id} completed",
                verification=[f"{task.id} verified"],
            )

        async def finalizer(objective, results):
            assert len(results) == 12
            return "Las doce etapas terminaron."

        async def enqueue_summary(store_arg, conversation_id):
            return None

        result = await run_langgraph_work(
            store=store,
            checkpoint_store=checkpoint_store,
            claim=claim,
            objective="Execute the maximum supported initial dependency chain.",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
        )

        assert result == "Las doce etapas terminaron."
        assert worker_calls == [f"stage-{index}" for index in range(12)]
        assert store.completed == [result]

    asyncio.run(scenario())


def test_final_checkpoint_is_delivered_without_reexecuting_graph_after_completion_failure():
    async def scenario():
        store = FakeStore()
        store.fail_first_completion = True
        checkpoint_store = FakeCheckpointStore()
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        planner_calls = 0
        worker_calls = 0
        finalizer_calls = 0
        summaries = []

        async def planner(objective):
            nonlocal planner_calls
            planner_calls += 1
            return [
                GraphTask(
                    id="durable-final",
                    title="Create durable final result",
                    objective=objective,
                    acceptance_criteria="The result is checkpointed",
                )
            ]

        async def worker(task, dependencies):
            nonlocal worker_calls
            worker_calls += 1
            return TaskExecution(
                status="completed",
                summary="Work completed before simulated process failure.",
                verification=["The worker completed once."],
            )

        async def finalizer(objective, results):
            nonlocal finalizer_calls
            finalizer_calls += 1
            return "Resultado recuperado desde el checkpoint."

        async def enqueue_summary(store_arg, conversation_id):
            summaries.append(conversation_id)

        try:
            await run_langgraph_work(
                store=store,
                checkpoint_store=checkpoint_store,
                claim=claim,
                objective="Finish and persist the final response.",
                planner=planner,
                worker=worker,
                finalizer=finalizer,
                enqueue_summary=enqueue_summary,
            )
        except ConnectionError:
            pass
        else:
            raise AssertionError("The simulated completion failure must propagate.")

        assert store.checkpoints[-1]["langgraph_status"] == "completed"
        assert not store.completed

        recovered = await run_langgraph_work(
            store=store,
            checkpoint_store=checkpoint_store,
            claim=claim,
            objective="Finish and persist the final response.",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
        )

        assert recovered == "Resultado recuperado desde el checkpoint."
        assert planner_calls == 1
        assert worker_calls == 1
        assert finalizer_calls == 1
        assert store.completed == [recovered]
        assert store.final_state_updates[-1]["langgraph_status"] == "completed"
        assert store.final_state_updates[-1]["langgraph"]["final_result"] == recovered
        assert summaries == [claim.conversation_id]

    asyncio.run(scenario())



def test_parallel_worker_recovery_keeps_successful_sibling_checkpointed():
    async def scenario():
        store = FakeStore()
        checkpoint_store = FakeCheckpointStore()
        claim = SimpleNamespace(request_id=uuid4(), conversation_id=uuid4())
        first_finished = asyncio.Event()
        calls = {"already-done": 0, "fails-once": 0, "queued": 0}
        planner_calls = 0

        async def planner(objective):
            nonlocal planner_calls
            planner_calls += 1
            return [
                GraphTask(
                    id=task_id,
                    title=task_id,
                    objective=f"Execute {task_id}",
                    acceptance_criteria=f"{task_id} is verified",
                )
                for task_id in calls
            ]

        async def worker(task, dependencies):
            calls[task.id] += 1
            if task.id == "already-done":
                first_finished.set()
                return TaskExecution(
                    status="completed",
                    summary="First parallel worker completed.",
                    verification=["Its result was returned."],
                )
            if task.id == "fails-once" and calls[task.id] == 1:
                await first_finished.wait()
                # Let the successful sibling finish its node write so the
                # checkpointer can retain it as a pending write in this superstep.
                await asyncio.sleep(0.05)
                raise ConnectionError("simulated worker interruption")
            return TaskExecution(
                status="completed",
                summary=f"{task.id} completed.",
                verification=[f"{task.id} was verified."],
            )

        async def finalizer(objective, results):
            assert {item["task_id"] for item in results} == set(calls)
            return "Los tres trabajadores terminaron."

        async def enqueue_summary(store_arg, conversation_id):
            return None

        try:
            await run_langgraph_work(
                store=store,
                checkpoint_store=checkpoint_store,
                claim=claim,
                objective="Run independent workers in parallel.",
                planner=planner,
                worker=worker,
                finalizer=finalizer,
                enqueue_summary=enqueue_summary,
                max_concurrency=2,
            )
        except ConnectionError:
            pass
        else:
            raise AssertionError("The first parallel run must be interrupted.")

        recovered = await run_langgraph_work(
            store=store,
            checkpoint_store=checkpoint_store,
            claim=claim,
            objective="Run independent workers in parallel.",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
            max_concurrency=2,
        )

        assert recovered == "Los tres trabajadores terminaron."
        assert planner_calls == 1
        assert calls == {"already-done": 1, "fails-once": 2, "queued": 1}
        assert store.completed == [recovered]

    asyncio.run(scenario())
