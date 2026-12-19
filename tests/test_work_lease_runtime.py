from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from alice.work.runtime import renew_background_work_lease


class LeaseLost(Exception):
    pass


class Logger:
    def __init__(self):
        self.warnings = []

    def warning(self, *args, **kwargs):
        self.warnings.append((args, kwargs))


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
        assert "cancelling the stale worker" in logger.warnings[0][0][0]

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
