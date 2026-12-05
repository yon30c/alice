"""Guard the boundary between read-only authorization and Cognee runtime access."""

from __future__ import annotations

import ast
import builtins
import os
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from alice.memory_gateway import MemoryGatewayError, _memory_operation_guard
from alice.memory_reconciliation import _source_ref_findings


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


class MemoryReconciliationImportOrderTests(unittest.TestCase):
    def test_cognee_imports_are_not_executed_at_module_import_time(self):
        source_path = (
            Path(__file__).resolve().parents[1]
            / "alice"
            / "memory_reconciliation.py"
        )
        module = ast.parse(source_path.read_text(encoding="utf-8"))
        top_level_cognee_imports = [
            node
            for node in module.body
            if (
                isinstance(node, ast.Import)
                and any(alias.name.startswith("cognee") for alias in node.names)
            )
            or (
                isinstance(node, ast.ImportFrom)
                and (node.module or "").startswith("cognee")
            )
        ]
        self.assertEqual(top_level_cognee_imports, [])


class MemoryReconciliationSourceReferenceTests(unittest.TestCase):
    def test_source_ref_parser_is_passed_to_the_pure_inventory_helper(self):
        dataset_id = __import__("uuid").UUID("11111111-1111-1111-1111-111111111111")
        source_id = "22222222-2222-2222-2222-222222222222"

        def parse_source_ref_key(value):
            self.assertEqual(value, "valid-reference")
            return SimpleNamespace(dataset_id=dataset_id, data_id=source_id)

        represented, invalid = _source_ref_findings(
            {"node-1": ["valid-reference"]},
            dataset_id=dataset_id,
            source_ids={source_id},
            parse_source_ref_key=parse_source_ref_key,
        )

        self.assertEqual(represented, {source_id: 1})
        self.assertEqual(invalid, [])
