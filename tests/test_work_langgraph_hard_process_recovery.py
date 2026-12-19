from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest


_CHILD = r"""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runner import run_langgraph_work
from alice.work.langgraph_runtime import GraphTask, TaskExecution

MODE = os.environ["ALICE_RECOVERY_PHASE"]
LEDGER = Path(os.environ["ALICE_RECOVERY_LEDGER"])
DATABASE_URL = os.environ["ALICE_CONVERSATIONS_DATABASE_URL"]
CLAIM = SimpleNamespace(
    request_id=UUID(os.environ["ALICE_RECOVERY_THREAD_ID"]),
    conversation_id=UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"),
)

def record(event, **data):
    with LEDGER.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"event": event, **data}) + "\n")
        stream.flush()
        os.fsync(stream.fileno())

class Store:
    async def save_work_checkpoint(self, claim, *, state_updates):
        record("conversation_checkpoint", status=state_updates["langgraph_status"])

    async def complete_turn(self, claim, result, *, work_state_updates=None):
        record("conversation_completed", result=result, work_state_updates=work_state_updates or {})

    async def pause_work(self, claim, question, *, pending_action=None):
        record("conversation_paused", question=question)

async def planner(objective):
    record("planner")
    return [
        GraphTask(id="hard-A", title="A", objective="Execute A", acceptance_criteria="A verified"),
        GraphTask(id="hard-B", title="B", objective="Execute B", acceptance_criteria="B verified", depends_on=["hard-A"]),
        GraphTask(id="hard-C", title="C", objective="Execute C", acceptance_criteria="C verified", depends_on=["hard-B"]),
    ]

async def worker(task, dependencies):
    record("worker", task=task.id)
    if task.id == "hard-B":
        assert dependencies["hard-A"]["summary"] == "hard-A done"
    if task.id == "hard-C":
        assert dependencies["hard-B"]["summary"] == "hard-B done"
        if MODE == "crash":
            # Simulate the OS process disappearing while a worker is executing.
            # No Python finally blocks, pool.close(), or runner cleanup can run.
            os._exit(73)
    suffix = task.id[-1]
    return TaskExecution(
        status="completed",
        summary=f"{task.id} done",
        verification=[f"{task.id} independently verified"],
        artifacts=[f"{task.id}.artifact"],
    )

async def finalizer(objective, results):
    record("finalizer")
    assert {item["task_id"] for item in results} == {"hard-A", "hard-B", "hard-C"}
    return "HARD PROCESS RESTART RECOVERED"

async def enqueue_summary(*args):
    record("summary_enqueued")

async def main():
    checkpoint = LangGraphCheckpointStore(DATABASE_URL)
    await checkpoint.open()
    try:
        result = await run_langgraph_work(
            store=Store(),
            checkpoint_store=checkpoint,
            claim=CLAIM,
            objective="Run three dependent stages and recover after a hard process crash.",
            planner=planner,
            worker=worker,
            finalizer=finalizer,
            enqueue_summary=enqueue_summary,
        )
        if MODE == "crash":
            raise AssertionError(f"Crash phase unexpectedly returned: {result}")
        assert result == "HARD PROCESS RESTART RECOVERED"
        await checkpoint.saver.adelete_thread(str(CLAIM.request_id))
    finally:
        await checkpoint.close()

asyncio.run(main())
"""


def _events(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_hard_process_restart_recovers_postgres_graph_without_replaying_completed_tasks(tmp_path):
    """Kill the worker process mid-task, then resume from PostgreSQL in a new process."""
    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    ledger = tmp_path / "process-events.jsonl"
    env = os.environ.copy()
    env["ALICE_RECOVERY_LEDGER"] = str(ledger)
    env["ALICE_RECOVERY_THREAD_ID"] = str(uuid4())
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(Path.cwd()), env.get("PYTHONPATH", "")])
    )

    crash_env = {**env, "ALICE_RECOVERY_PHASE": "crash"}
    crashed = subprocess.run(
        [sys.executable, "-c", _CHILD],
        cwd=Path.cwd(),
        env=crash_env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert crashed.returncode == 73, (
        f"Expected deliberate hard exit 73, got {crashed.returncode}. "
        f"stdout={crashed.stdout!r}, stderr={crashed.stderr!r}"
    )

    before_resume = _events(ledger)
    assert [event["task"] for event in before_resume if event["event"] == "worker"] == [
        "hard-A", "hard-B", "hard-C"
    ]
    assert sum(event["event"] == "planner" for event in before_resume) == 1
    assert not any(event["event"] == "finalizer" for event in before_resume)

    resume_env = {**env, "ALICE_RECOVERY_PHASE": "resume"}
    resumed = subprocess.run(
        [sys.executable, "-c", _CHILD],
        cwd=Path.cwd(),
        env=resume_env,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )
    assert resumed.returncode == 0, (
        f"Recovery process failed with {resumed.returncode}. "
        f"stdout={resumed.stdout!r}, stderr={resumed.stderr!r}"
    )

    events = _events(ledger)
    worker_calls = [
        event["task"] for event in events if event["event"] == "worker"
    ]
    assert worker_calls == [
        "hard-A", "hard-B", "hard-C", "hard-C"
    ], f"Completed tasks replayed or unfinished task not resumed: {worker_calls}"
    assert sum(event["event"] == "planner" for event in events) == 1
    assert sum(event["event"] == "finalizer" for event in events) == 1
    assert sum(event["event"] == "conversation_completed" for event in events) == 1
    assert sum(event["event"] == "summary_enqueued" for event in events) == 1
