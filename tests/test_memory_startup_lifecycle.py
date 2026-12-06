from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI

from alice.main import lifespan


class MemoryStartupLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_startup_prepares_native_identity_without_blocking_lifespan(self):
        identity = object()
        application = FastAPI()

        with (
            patch("alice.main.bootstrap_cognee_environment"),
            patch("alice.main.resolve_alice_memory_identity", return_value=identity) as resolve,
            patch("alice.main.load_alice_cognee_user", new_callable=AsyncMock) as load_user,
        ):
            async with lifespan(application):
                self.assertTrue(application.state.memory_identity_ready)

        resolve.assert_called_once_with()
        load_user.assert_awaited_once_with(identity)

    async def test_relational_backend_failure_does_not_prevent_chat_lifespan(self):
        identity = object()
        application = FastAPI()

        with (
            patch("alice.main.bootstrap_cognee_environment"),
            patch("alice.main.resolve_alice_memory_identity", return_value=identity),
            patch(
                "alice.main.load_alice_cognee_user",
                new_callable=AsyncMock,
                side_effect=RuntimeError("backend unavailable"),
            ) as load_user,
        ):
            async with lifespan(application):
                self.assertFalse(application.state.memory_identity_ready)

        load_user.assert_awaited_once_with(identity)


if __name__ == "__main__":
    unittest.main()
