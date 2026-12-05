"""Guard the boundary between read-only authorization and Cognee runtime access."""

from __future__ import annotations

import builtins
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from alice.memory_gateway import MemoryGatewayError, _memory_operation_guard


class MemoryGatewayAuthorizationOrderTests(unittest.IsolatedAsyncioTestCase):
    async def test_owner_authorization_fails_before_cognee_runtime_import(self):
        original_import = builtins.__import__

        def reject_cognee_import(name, *args, **kwargs):
            if name.startswith("cognee"):
                raise AssertionError(
                    "Cognee runtime must not be imported before owner authorization."
                )
            return original_import(name, *args, **kwargs)

        with (
            patch(
                "alice.memory_gateway.authorize_memory_scope",
                side_effect=RuntimeError("authorization unavailable"),
            ),
            patch("builtins.__import__", side_effect=reject_cognee_import),
        ):
            with self.assertRaises(MemoryGatewayError):
                async with _memory_operation_guard():
                    self.fail("The guarded operation must not be entered.")

    async def test_runtime_role_must_differ_from_read_only_login_before_import(self):
        original_import = builtins.__import__
        authorized = SimpleNamespace(
            database_identity=SimpleNamespace(
                current_user="alice_memory_ro",
                session_user="alice_memory_ro",
            )
        )

        def reject_cognee_import(name, *args, **kwargs):
            if name.startswith("cognee"):
                raise AssertionError(
                    "A reused read-only login must be rejected before Cognee import."
                )
            return original_import(name, *args, **kwargs)

        with (
            patch.dict(os.environ, {"ALICE_MEMORY_RUNTIME_DB_ROLE": "alice_memory_ro"}),
            patch("alice.memory_gateway.authorize_memory_scope", return_value=authorized),
            patch("builtins.__import__", side_effect=reject_cognee_import),
        ):
            with self.assertRaises(MemoryGatewayError):
                async with _memory_operation_guard():
                    self.fail("The guarded operation must not be entered.")

    async def test_authorization_preflight_runs_before_runtime_engine_import(self):
        events = []
        original_import = builtins.__import__

        def record_import(name, *args, **kwargs):
            if name.startswith("cognee.infrastructure.databases.relational"):
                events.append("cognee_runtime_import")
                raise RuntimeError("stop after observing runtime import")
            return original_import(name, *args, **kwargs)

        def authorize():
            events.append("read_only_authorization")
            return SimpleNamespace(
                database_identity=SimpleNamespace(
                    current_user="alice_memory_ro",
                    session_user="alice_memory_ro",
                )
            )

        with (
            patch.dict(os.environ, {"ALICE_MEMORY_RUNTIME_DB_ROLE": "alice_memory_runtime"}),
            patch("alice.memory_gateway.authorize_memory_scope", side_effect=authorize),
            patch("builtins.__import__", side_effect=record_import),
        ):
            with self.assertRaises(RuntimeError):
                async with _memory_operation_guard():
                    self.fail("Runtime import should have stopped the test.")

        self.assertEqual(
            events,
            ["read_only_authorization", "cognee_runtime_import"],
        )


if __name__ == "__main__":
    unittest.main()
