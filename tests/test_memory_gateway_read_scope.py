from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

from alice.memory_gateway import (
    MemoryGatewayError,
    _verify_dataset_source_attribution,
)


class MemoryGatewaySourceAttributionTests(IsolatedAsyncioTestCase):
    async def _run_guard(self, foreign_count: int) -> None:
        session = SimpleNamespace(statement=None)

        async def scalar(statement):
            session.statement = statement
            return foreign_count

        session.scalar = scalar

        @asynccontextmanager
        async def get_async_session():
            yield session

        engine = SimpleNamespace(get_async_session=get_async_session)
        with patch(
            "cognee.infrastructure.databases.relational.get_relational_engine",
            return_value=engine,
        ):
            await _verify_dataset_source_attribution(
                uuid4(),
                SimpleNamespace(id=uuid4()),
                uuid4(),
            )

        compiled = str(
            session.statement.compile(compile_kwargs={"literal_binds": False})
        )
        self.assertIn("data.dataset_id", compiled)
        self.assertIn("IS DISTINCT FROM", compiled)

    async def test_accepts_dataset_with_no_foreign_source_rows(self) -> None:
        await self._run_guard(0)

    async def test_rejects_any_source_row_outside_owner_or_tenant(self) -> None:
        with self.assertRaises(MemoryGatewayError):
            await self._run_guard(1)
