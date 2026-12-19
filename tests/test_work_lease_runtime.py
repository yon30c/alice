from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from alice.work.runtime import renew_background_work_lease, resume_existing_work


class LeaseLost(Exception):
    pass


class Logger:
    def __init__(self):
        self.warnings = []

    def warning(self, *args, **kwargs):
        self.warnings.append((args, kwargs))

    def info(self, *args, **kwargs):
        pass


async def _wait_forever():
    await asyncio.Event().wait()


def test_lost_lease_cancels_stale_worker_immediately():
    async def scenario():
        store = SimpleNamespace(
            renew_work_lease=AsyncMock(side_effect=LeaseLost("lease fenced"))
        )
        logger = Logger()
        owner = asyncio.create_task(_wait_forever(), name="stale-work-owner")
        with patch("alice.work.runtime.asyncio.sleep", new_callable=AsyncMock):
            await renew_background_work_lease(
                store,
                SimpleNamespace(request_id="request-123"),
                lease_seconds=90,
                store_error_type=LeaseLost,
                logger=logger,
                owner_task=owner,
            )

        await asyncio.gather(owner, return_exceptions=True)
        assert store.renew_work_lease.await_count == 1
        assert owner.cancelled()
        assert logger.warnings
        assert "ownership is uncertain" in logger.warnings[0][0][0]

    asyncio.run(scenario())


def test_heartbeat_database_error_also_stops_worker_fail_closed():
    async def scenario():
        store = SimpleNamespace(
            renew_work_lease=AsyncMock(side_effect=ConnectionError("database unavailable"))
        )
        logger = Logger()
        owner = asyncio.create_task(_wait_forever(), name="uncertain-lease-owner")
        with patch("alice.work.runtime.asyncio.sleep", new_callable=AsyncMock):
            await renew_background_work_lease(
                store,
                SimpleNamespace(request_id="request-456"),
                lease_seconds=90,
                store_error_type=LeaseLost,
                logger=logger,
                owner_task=owner,
            )

        await asyncio.gather(owner, return_exceptions=True)
        assert owner.cancelled()
        assert store.renew_work_lease.await_count == 1
        assert logger.warnings

    asyncio.run(scenario())



def test_approved_action_remains_durable_until_langgraph_worker_starts():
    async def scenario():
        action = {
            "tool": "create_calendar_event",
            "arguments": {
                "summary": "Reunión de prueba",
                "start": "2026-12-20T10:00:00-04:00",
                "end": "2026-12-20T10:30:00-04:00",
            },
        }
        claim = SimpleNamespace(
            conversation_id="conversation-1",
            request_id="request-1",
        )
        store = SimpleNamespace(
            resume_waiting_work=AsyncMock(return_value=claim),
            get_work=AsyncMock(return_value={
                "work_state": {"pending_write_action": [action]},
            }),
            renew_work_lease=AsyncMock(),
            save_work_checkpoint=AsyncMock(),
        )
        started = []

        def start_work(**kwargs):
            started.append(kwargs)

        result = await resume_existing_work(
            store=store,
            request=SimpleNamespace(),
            claim=claim,
            clarification_text="CONFIRMO",
            is_clarification=True,
            lease_seconds=60,
            start_work=start_work,
            transition_context=lambda _state: ("phase:calendar", "full"),
            logger=Logger(),
        )

        assert result is not None
        assert len(started) == 1
        assert started[0]["approved_action"] == action
        # Approval remains persisted: a crash before the tool node must not
        # silently consume the user's confirmation.
        store.save_work_checkpoint.assert_not_awaited()

    asyncio.run(scenario())
