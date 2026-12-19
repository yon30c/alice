from __future__ import annotations

import asyncio
import os
from uuid import UUID, uuid4

import psycopg
import pytest

import alice.conversations as conversations
import alice.main as alice_main
from alice.conversations import ConversationStore
from alice.work.langgraph_checkpoint import LangGraphCheckpointStore
from alice.work.langgraph_runtime import GraphTask, TaskExecution
from alice.work.runtime import shutdown_work_runtime, start_work_recovery_task


def test_app_recovery_loop_resumes_langgraph_through_real_background_worker(monkeypatch):
    """Exercise startup recovery through Alice's app worker and LangGraph dispatch.

    Requires a test database with alice_chat and alice_langgraph already migrated.
    Model calls are replaced with deterministic callbacks; the app recovery,
    background execution, persisted routing, runner, and PostgreSQL saver are real.
    """
    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario():
        conversation_id = uuid4()
        request_id = uuid4()
        objective = "Resume this LangGraph job through Alice's application recovery loop."
        result_text = "APP RECOVERY LOOP COMPLETED."
        store = ConversationStore(database_url)
        checkpoints = LangGraphCheckpointStore(database_url)
        await store.open()
        await checkpoints.open()

        async def planner(user_objective):
            assert user_objective == objective
            return [
                GraphTask(
                    id="app-recover",
                    title="Resume through app worker",
                    objective="Complete the recovered application-level task.",
                    acceptance_criteria="The real app worker completes and persists the result.",
                )
            ]

        async def worker(task, dependencies):
            return TaskExecution(
                status="completed",
                summary="Application-level recovery worker completed.",
                verification=["Alice's real background execution path invoked this worker."],
            )

        async def finalizer(user_objective, results):
            return result_text

        async def no_summary(*args):
            return None

        def fake_callbacks(**kwargs):
            return planner, worker, finalizer

        monkeypatch.setattr(conversations, "WORK_ORCHESTRATOR", "langgraph")
        monkeypatch.setattr(alice_main, "WORK_ORCHESTRATOR", "langgraph")
        monkeypatch.setattr(alice_main, "WORK_MAX_ACTIVE", 50)
        monkeypatch.setattr(alice_main, "WORK_LEASE_SECONDS", 60)
        monkeypatch.setattr(alice_main, "_conversation_store", store)
        monkeypatch.setattr(alice_main, "_langgraph_checkpoint_store", checkpoints)
        monkeypatch.setattr(alice_main, "build_langgraph_callbacks", fake_callbacks)
        monkeypatch.setattr(alice_main, "enqueue_summary_if_needed", no_summary)

        recovery_task = None
        try:
            original_claim = await store.claim_turn(
                conversation_id=conversation_id,
                request_id=request_id,
                action="create",
                source="telegram",
                model="app-recovery-test",
                user_content=objective,
                lease_seconds=60,
            )
            await store.start_work(
                original_claim,
                objective=objective,
                acknowledgement="Trabajo aceptado para recuperación de aplicación.",
                telegram_chat_id=765432109,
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

            # This is the same task factory used by FastAPI lifespan startup.
            recovery_task = start_work_recovery_task(
                enabled=True,
                store=store,
                recover_loop=alice_main._recover_background_work_loop,
            )

            status = None
            for _ in range(200):
                status = await store.get_request_status(conversation_id, request_id)
                if status in {"completed", "failed", "waiting"}:
                    break
                await asyncio.sleep(0.05)

            assert status == "completed", (
                f"App recovery did not complete the work; final status={status!r}"
            )
            persisted = await store.get_work(conversation_id, request_id)
            assert persisted is not None
            state = persisted["work_state"]
            assert state["orchestrator"] == "langgraph"
            assert state["langgraph_status"] == "completed"
            assert state["langgraph"]["final_result"] == result_text
            assert await store.get_request_status(conversation_id, request_id) == "completed"

            async with store._pool.connection() as connection:
                delivery_cursor = await connection.execute(
                    """
                    SELECT chat_id, content
                    FROM alice_chat.telegram_work_outbox
                    WHERE conversation_id = %s AND request_id = %s
                    """,
                    (conversation_id, request_id),
                )
                delivery = await delivery_cursor.fetchone()
            assert delivery is not None
            assert delivery["chat_id"] == 765432109
            assert delivery["content"] == result_text

            # Exercise the durable outbox lease and acknowledgement contract.
            claimed_delivery = await store.claim_telegram_work_delivery()
            assert claimed_delivery is not None
            assert claimed_delivery["chat_id"] == 765432109
            assert claimed_delivery["content"] == result_text
            await store.complete_telegram_work_delivery(
                UUID(claimed_delivery["id"]),
                __import__("uuid").UUID(claimed_delivery["lease_token"]),
            )
            async with store._pool.connection() as connection:
                delivered_cursor = await connection.execute(
                    """
                    SELECT status, delivered_at, lease_token
                    FROM alice_chat.telegram_work_outbox
                    WHERE conversation_id = %s AND request_id = %s
                    """,
                    (conversation_id, request_id),
                )
                delivered = await delivered_cursor.fetchone()
            assert delivered["status"] == "delivered"
            assert delivered["delivered_at"] is not None
            assert delivered["lease_token"] is None
        finally:
            await shutdown_work_runtime(recovery_task)
            try:
                delete_thread = getattr(checkpoints.saver, "adelete_thread", None)
                if delete_thread is not None:
                    await delete_thread(str(request_id))
            finally:
                async with store._pool.connection() as connection:
                    async with connection.transaction():
                        for table in (
                            "telegram_work_outbox",
                            "summary_jobs",
                            "conversation_summaries",
                            "messages",
                            "conversation_work",
                            "conversation_requests",
                        ):
                            privilege = await connection.execute(
                                "SELECT has_table_privilege(current_user, %s, 'DELETE') AS allowed",
                                (f"alice_chat.{table}",),
                            )
                            if not (await privilege.fetchone())["allowed"]:
                                continue
                            try:
                                async with connection.transaction():
                                    await connection.execute(
                                        f"DELETE FROM alice_chat.{table} WHERE conversation_id = %s",
                                        (conversation_id,),
                                    )
                            except psycopg.errors.ForeignKeyViolation:
                                continue

                        privilege = await connection.execute(
                            "SELECT has_table_privilege(current_user, 'alice_chat.conversations', 'DELETE') AS allowed"
                        )
                        if (await privilege.fetchone())["allowed"]:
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
