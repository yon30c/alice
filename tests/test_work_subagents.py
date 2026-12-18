from __future__ import annotations

import asyncio
import unittest

from pydantic import ValidationError

from alice.work.subagents import (
    SubagentOutput,
    SubagentRecord,
    SubagentRecoveryOutput,
    SubagentRunResult,
    SubagentTask,
    SubagentToolCall,
    execute_subagent_batch,
    validate_task_graph,
)


class SubagentOrchestrationTests(unittest.IsolatedAsyncioTestCase):
    async def test_independent_children_run_concurrently_and_checkpoint(self) -> None:
        tasks = [
            SubagentTask(id="a", title="A", objective="Do A"),
            SubagentTask(id="b", title="B", objective="Do B"),
        ]
        active = 0
        peak_active = 0
        snapshots: list[list[dict[str, object]]] = []

        async def run_child(task, dependencies):
            nonlocal active, peak_active
            active += 1
            peak_active = max(peak_active, active)
            await asyncio.sleep(0.01)
            active -= 1
            return SubagentOutput(status="completed", verification=["Checked the acceptance criteria"], summary=f"finished {task.id}")

        async def persist(snapshot):
            snapshots.append(snapshot)

        result = await execute_subagent_batch(
            tasks, run_child=run_child, persist=persist, max_concurrency=2
        )

        self.assertEqual(peak_active, 2)
        self.assertEqual([item.status for item in result], ["completed", "completed"])
        self.assertGreaterEqual(len(snapshots), 5)

    async def test_dependency_receives_only_its_declared_result(self) -> None:
        tasks = [
            SubagentTask(id="first", title="First", objective="Do first"),
            SubagentTask(
                id="second",
                title="Second",
                objective="Use first result",
                depends_on=["first"],
            ),
        ]
        seen: dict[str, list[str]] = {}

        async def run_child(task, dependencies):
            seen[task.id] = sorted(dependencies)
            if task.id == "first":
                return SubagentOutput(status="completed", verification=["Checked the acceptance criteria"], summary="first output")
            self.assertEqual(dependencies["first"].summary, "first output")
            return SubagentOutput(status="completed", verification=["Checked the acceptance criteria"], summary="second output")

        async def persist(snapshot):
            return None

        result = await execute_subagent_batch(
            tasks, run_child=run_child, persist=persist
        )

        self.assertEqual(seen, {"first": [], "second": ["first"]})
        self.assertEqual([item.status for item in result], ["completed", "completed"])

    async def test_resume_preserves_completed_children_and_requeues_running_child(self) -> None:
        first = SubagentTask(id="first", title="First", objective="First objective")
        second = SubagentTask(id="second", title="Second", objective="Second objective")
        previous = [
            SubagentRecord(
                task=first,
                status="completed",
                output=SubagentOutput(status="completed", verification=["Checked the acceptance criteria"], summary="Already finished"),
            ),
            SubagentRecord(task=second, status="running"),
        ]
        calls: list[str] = []

        async def run_child(task, dependencies):
            calls.append(task.id)
            return SubagentOutput(status="completed", verification=["Checked the acceptance criteria"], summary="Recovered after restart")

        async def persist(snapshot):
            return None

        result = await execute_subagent_batch(
            [first, second],
            run_child=run_child,
            persist=persist,
            previous_records=previous,
        )

        self.assertEqual(calls, ["second"])
        self.assertEqual([item.status for item in result], ["completed", "completed"])
        self.assertEqual(result[0].output.summary, "Already finished")

    async def test_revised_failed_brief_can_be_redelegated(self) -> None:
        original = SubagentTask(
            id="worker",
            title="Worker",
            objective="Perform the task",
            instructions="Initial instructions",
        )
        revised = original.model_copy(
            update={"instructions": "Use the available read-only source and return evidence"}
        )
        previous = [
            SubagentRecord(
                task=original,
                status="failed",
                attempts=1,
                error="Tool call timed out",
            )
        ]
        calls: list[str] = []

        async def run_child(task, dependencies):
            calls.append(task.instructions)
            return SubagentOutput(status="completed", verification=["Checked the acceptance criteria"], summary="Recovered")

        async def persist(snapshot):
            return None

        result = await execute_subagent_batch(
            [revised],
            run_child=run_child,
            persist=persist,
            previous_records=previous,
        )

        self.assertEqual(calls, [revised.instructions])
        self.assertEqual(result[0].status, "completed")
        self.assertEqual(result[0].attempts, 2)

    async def test_failed_dependency_blocks_dependent_task(self) -> None:
        tasks = [
            SubagentTask(id="bad", title="Bad", objective="Fail"),
            SubagentTask(
                id="later", title="Later", objective="Needs bad", depends_on=["bad"]
            ),
        ]

        async def run_child(task, dependencies):
            raise RuntimeError("simulated failure")

        async def persist(snapshot):
            return None

        result = await execute_subagent_batch(
            tasks, run_child=run_child, persist=persist
        )

        self.assertEqual(result[0].status, "failed")
        self.assertEqual(result[1].status, "blocked")

    async def test_failed_child_keeps_actual_tool_trace(self) -> None:
        task = SubagentTask(id="failed-trace", title="Failure", objective="Use a tool")

        async def run_child(task, dependencies):
            error = RuntimeError("tool failed")
            error.subagent_tool_trace = [
                SubagentToolCall(name="web_search", status="error", duration_ms=9)
            ]
            raise error

        async def persist(snapshot):
            return None

        result = await execute_subagent_batch(
            [task], run_child=run_child, persist=persist
        )

        self.assertEqual(result[0].status, "failed")
        self.assertEqual(result[0].tool_trace[0].status, "error")

    async def test_runtime_tool_trace_is_persisted_with_child_record(self) -> None:
        task = SubagentTask(id="trace", title="Trace", objective="Use a tool")

        async def run_child(task, dependencies):
            return SubagentRunResult(
                output=SubagentOutput(status="completed", verification=["Checked the acceptance criteria"], summary="Used the tool"),
                tool_trace=[
                    SubagentToolCall(
                        name="web_search",
                        status="success",
                        duration_ms=42,
                    )
                ],
            )

        async def persist(snapshot):
            return None

        result = await execute_subagent_batch(
            [task], run_child=run_child, persist=persist
        )

        self.assertEqual(result[0].status, "completed")
        self.assertEqual(result[0].tool_trace[0].name, "web_search")
        self.assertEqual(result[0].tool_trace[0].status, "success")

    async def test_tool_dependent_task_requires_a_successful_tool_trace(self) -> None:
        task = SubagentTask(
            id="tool-required",
            title="Tool required",
            objective="Read current data",
            acceptance_criteria="A source was read",
            needs_tools=True,
        )

        async def run_child(task, dependencies):
            return SubagentOutput(
                status="completed",
                summary="I read the source",
                verification=["Claimed that the source was read"],
            )

        async def persist(snapshot):
            return None

        result = await execute_subagent_batch(
            [task], run_child=run_child, persist=persist
        )

        self.assertEqual(result[0].status, "blocked")
        self.assertIn("no successful tool call", result[0].error or "")

    async def test_child_can_report_blocked_without_false_completion(self) -> None:
        tasks = [SubagentTask(id="blocked", title="Blocked", objective="Do blocked work")]

        async def run_child(task, dependencies):
            return SubagentOutput(status="blocked", summary="Required capability unavailable")

        async def persist(snapshot):
            return None

        result = await execute_subagent_batch(
            tasks, run_child=run_child, persist=persist
        )

        self.assertEqual(result[0].status, "blocked")
        self.assertIn("capability unavailable", result[0].error or "")

    def test_completed_record_requires_completed_output(self) -> None:
        task = SubagentTask(id="invalid", title="Invalid", objective="No false completion")
        with self.assertRaises(ValidationError):
            SubagentRecord(task=task, status="completed")

    def test_recovery_requires_revised_tasks_or_user_question(self) -> None:
        with self.assertRaises(ValidationError):
            SubagentRecoveryOutput(decision="retry", reason="Retry without a task")

        with self.assertRaises(ValidationError):
            SubagentRecoveryOutput(
                decision="retry",
                reason="Replacement lacks acceptance criteria",
                retry_tasks=[
                    SubagentTask(id="worker", title="Worker", objective="Retry the task")
                ],
            )

        with self.assertRaises(ValidationError):
            SubagentRecoveryOutput(decision="ask_user", reason="Need input")

        valid = SubagentRecoveryOutput(
            decision="ask_user",
            reason="A permission is missing",
            question="May I access the required service?",
        )
        self.assertEqual(valid.decision, "ask_user")

    def test_rejects_dependency_cycles(self) -> None:
        tasks = [
            SubagentTask(id="a", title="A", objective="A", depends_on=["b"]),
            SubagentTask(id="b", title="B", objective="B", depends_on=["a"]),
        ]
        with self.assertRaisesRegex(ValueError, "cycle"):
            validate_task_graph(tasks)


if __name__ == "__main__":
    unittest.main()
