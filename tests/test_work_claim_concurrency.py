from __future__ import annotations

import asyncio
import os
from uuid import uuid4

import psycopg
import pytest

from alice.conversations import ConversationStore


def test_two_recovery_workers_cannot_claim_the_same_expired_work():
    database_url = os.getenv("ALICE_CONVERSATIONS_DATABASE_URL", "").strip()
    if not database_url:
        pytest.skip("ALICE_CONVERSATIONS_DATABASE_URL is not set.")

    async def scenario():
        conversation_id, request_id = uuid4(), uuid4()
        store_a = ConversationStore(database_url)
        store_b = ConversationStore(database_url)
        await store_a.open()
        await store_b.open()
        try:
            original = await store_a.claim_turn(
                conversation_id=conversation_id,
                request_id=request_id,
                action="create",
                source="test",
                model="recovery-race-test",
                user_content="Recover this work exactly once.",
                lease_seconds=60,
            )
            await store_a.start_work(
                original,
                objective="Recover this work exactly once.",
                acknowledgement="Trabajo aceptado.",
                max_active=50,
            )
            async with store_a._pool.connection() as connection:
                await connection.execute(
                    """
                    UPDATE alice_chat.conversation_requests
                    SET lease_expires_at = now() - interval '1 minute'
                    WHERE conversation_id = %s AND request_id = %s
                    """,
                    (conversation_id, request_id),
                )

            first, second = await asyncio.gather(
                store_a.claim_expired_work(limit=1, lease_seconds=60),
                store_b.claim_expired_work(limit=1, lease_seconds=60),
            )
            claims = first + second
            assert len(claims) == 1
            assert claims[0].claim.request_id == request_id

            # Once one process has fenced and renewed the row, the other cannot
            # claim it again, even in a subsequent recovery scan.
            assert await store_b.claim_expired_work(limit=1, lease_seconds=60) == []
        finally:
            async with store_a._pool.connection() as connection:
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
            await store_a.close()
            await store_b.close()

    asyncio.run(scenario())
