from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import psycopg
import pytest

import alice.conversations as conversations
from alice.conversations import ConversationStore
from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runner import run_langgraph_work
from alice.work.langgraph_runtime import GraphTask, TaskExecution


def test_conversation_store_reclaims_expired_langgraph_work_and_completes_it(monkeypatch):
    """Exercise real conversation leases, work rows, and PostgreSQL graph checkpoints.

    Requires ALICE_CONVERSATIONS_DATABASE_URL pointing to a test database with
    the alice_chat and alice_langgraph schemas already migrated.
    """
    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario():
        conversation_id = uuid4()
        request_id = uuid4()
        objective = "Recover a durable LangGraph work item after its lease expires."
        result_text = "RECUPERACIÓN DEL WORK REAL COMPLETADA."
        monkeypatch.setattr(conversations, "WORK_ORCHESTRATOR", "langgraph")

        store = ConversationStore(database_url)
        checkpoints = LangGraphCheckpointStore(database_url)
        await store.open()
        await checkpoints.open()
        try:
            original_claim = await store.claim_turn(
                conversation_id=conversation_id,
                request_id=request_id,
                action="create",
                source="test",
                model="recovery-test",
                user_content=objective,
                lease_seconds=60,
            )
            await store.start_work(
                original_claim,
                objective=objective,
                acknowledgement="Trabajo aceptado para recuperación.",
                max_active=50,
            )

            async with store._pool.connection() as connection:
                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET lease_expires_at = now() - interval '1 day'
                    WHERE conversation_id = %s AND request_id = %s
                    """,
                    (conversation_id, request_id),
                )

            reclaimed = await store.claim_expired_work(limit=50, lease_seconds=60)
            match = next(
                (item for item in reclaimed if item.claim.request_id == request_id),
                None,
            )
            assert match is not None
            assert match.objective == objective
            assert match.claim.lease_token is not None

            async def planner(user_objective):
                assert user_objective == objective
                return [
                    GraphTask(
                        id="recover",
                        title="Recover the persisted work",
                        objective="Complete the recovered work.",
                        acceptance_criteria="The task result is persisted.",
                    )
                ]

            async def worker(task, dependencies):
                return TaskExecution(
                    status="completed",
                    summary="Recovered task completed.",
                    verification=["The real ConversationStore accepted the recovered lease."],
                )

            async def finalizer(user_objective, results):
                return result_text

            async def enqueue_summary(*args):
                return None

            final_result = await run_langgraph_work(
                store=store,
                checkpoint_store=checkpoints,
                claim=match.claim,
                objective=match.objective,
                planner=planner,
                worker=worker,
                finalizer=finalizer,
                enqueue_summary=enqueue_summary,
            )

            assert final_result == result_text
            assert await store.get_request_status(conversation_id, request_id) == "completed"
            persisted = await store.get_work(conversation_id, request_id)
            assert persisted is not None
            assert persisted["work_state"]["orchestrator"] == "langgraph"
            assert persisted["work_state"]["langgraph_status"] == "completed"
        finally:
            try:
                delete_thread = getattr(checkpoints.saver, "adelete_thread", None)
                if delete_thread is not None:
                    await delete_thread(str(request_id))
            finally:
                async with store._pool.connection() as connection:
                    async with connection.transaction():
                        for table in (
                            "summary_jobs",
                            "conversation_summaries",
                            "messages",
                            "conversation_work",
                            "conversation_requests",
                        ):
                            has_delete = await connection.execute(
                                "SELECT has_table_privilege(current_user, %s, 'DELETE') AS allowed",
                                (f"alice_chat.{table}",),
                            )
                            if not (await has_delete.fetchone())['allowed']:
                                continue
                            try:
                                async with connection.transaction():
                                    await connection.execute(
                                        f"DELETE FROM alice_chat.{table} WHERE conversation_id = %s",
                                        (conversation_id,),
                                    )
                            except psycopg.errors.ForeignKeyViolation:
                                # A dependent row is not deletable by this app role.
                                continue

                        has_delete = await connection.execute(
                            "SELECT has_table_privilege(current_user, 'alice_chat.conversations', 'DELETE') AS allowed"
                        )
                        if (await has_delete.fetchone())['allowed']:
                            try:
                                async with connection.transaction():
                                    await connection.execute(
                                        "DELETE FROM alice_chat.conversations WHERE id = %s",
                                        (conversation_id,),
                                    )
                            except psycopg.errors.ForeignKeyViolation:
                                pass
                await checkpoints.close()
                await store.close()

    asyncio.run(scenario())
