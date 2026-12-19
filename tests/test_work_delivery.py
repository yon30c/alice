from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import psycopg
import pytest

from alice.conversations import ConversationStore


def test_background_work_terminal_states_are_persisted_and_queued_for_delivery():
    """Completed, blocked, and failed work all create a visible conversation result.

    Requires the isolated test database configured by ALICE_CONVERSATIONS_DATABASE_URL.
    """
    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario():
        store = ConversationStore(database_url)
        await store.open()
        cases = [
            ("completed", "Investigación terminada con resultados."),
            ("waiting", "Necesito una aclaración para continuar."),
            ("failed", None),
        ]
        created: list[tuple[object, object]] = []
        try:
            for outcome, message in cases:
                conversation_id = uuid4()
                request_id = uuid4()
                chat_id = 700000000 + len(created)
                claim = await store.claim_turn(
                    conversation_id=conversation_id,
                    request_id=request_id,
                    action="create",
                    source="telegram",
                    model="delivery-test",
                    user_content=f"Test {outcome} delivery",
                    lease_seconds=60,
                )
                created.append((conversation_id, request_id))
                await store.start_work(
                    claim,
                    objective=f"Test {outcome} delivery",
                    acknowledgement="Alice accepted the work.",
                    telegram_chat_id=chat_id,
                    max_active=20,
                )

                if outcome == "completed":
                    await store.complete_turn(claim, message or "")
                    expected_fragment = message
                    expected_type = "assistant_final"
                elif outcome == "waiting":
                    await store.pause_work(claim, message or "")
                    expected_fragment = message
                    expected_type = "assistant_progress"
                else:
                    await store.fail_work(claim, error_code="test_failure")
                    expected_fragment = "No pude completar este trabajo"
                    expected_type = "assistant_progress"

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

                assert delivery is not None, f"{outcome} work did not enqueue delivery"
                assert delivery["chat_id"] == chat_id
                assert expected_fragment in delivery["content"]

                transcript, _ = await store.transcript_page(
                    conversation_id, after_sequence=0, limit=20
                )
                terminal_messages = [
                    item for item in transcript
                    if item.role == "assistant" and item.message_type == expected_type
                ]
                assert terminal_messages, f"{outcome} result is missing from the transcript"
                assert any(
                    expected_fragment in item.content for item in terminal_messages
                )

        finally:
            async with store._pool.connection() as connection:
                async with connection.transaction():
                    for conversation_id, _ in created:
                        for table in (
                            "telegram_work_outbox",
                            "messages",
                            "conversation_work",
                            "conversation_requests",
                            "conversations",
                        ):
                            privilege = await connection.execute(
                                "SELECT has_table_privilege(current_user, %s, 'DELETE') AS allowed",
                                (f"alice_chat.{table}",),
                            )
                            if not (await privilege.fetchone())["allowed"]:
                                continue
                            column = "id" if table == "conversations" else "conversation_id"
                            try:
                                async with connection.transaction():
                                    await connection.execute(
                                        f"DELETE FROM alice_chat.{table} WHERE {column} = %s",
                                        (conversation_id,),
                                    )
                            except psycopg.errors.ForeignKeyViolation:
                                continue
            await store.close()

    asyncio.run(scenario())
