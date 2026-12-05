from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from uuid import uuid4

from alice.memory_journal import list_pending_cleanup_intents


class MemoryJournalBlockedIntentTests(IsolatedAsyncioTestCase):
    async def test_pending_lookup_includes_blocked_intents(self) -> None:
        captured = {}

        class Result:
            def mappings(self):
                return self

            def all(self):
                return []

        class Session:
            async def execute(self, statement, parameters):
                captured["statement"] = statement
                captured["parameters"] = parameters
                return Result()

        @asynccontextmanager
        async def get_async_session():
            yield Session()

        engine = SimpleNamespace(get_async_session=get_async_session)
        with patch(
            "cognee.infrastructure.databases.relational.get_relational_engine",
            return_value=engine,
        ):
            result = await list_pending_cleanup_intents(
                owner_id=uuid4(),
                tenant_id=uuid4(),
            )

        self.assertEqual(result, [])
        sql = str(captured["statement"])
        self.assertIn("status IN ('pending', 'blocked')", sql)


if __name__ == "__main__":
    unittest.main()
