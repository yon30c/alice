from __future__ import annotations

import ast
from pathlib import Path
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from alice.memory_gateway import (
    MemoryGatewayError,
    _assert_no_pending_cleanup_intents,
)


class MemoryGatewayPendingIntentRaceTests(IsolatedAsyncioTestCase):
    async def test_locked_recheck_accepts_empty_journal(self) -> None:
        with patch(
            "alice.memory_journal.list_pending_cleanup_intents",
            new=AsyncMock(return_value=[]),
        ):
            await _assert_no_pending_cleanup_intents(uuid4(), uuid4(), uuid4())

    async def test_locked_recheck_rejects_new_pending_intent(self) -> None:
        record = {
            "status": "pending",
            "phase": "prepared",
            "operation_kind": "forget_item",
        }
        with patch(
            "alice.memory_journal.list_pending_cleanup_intents",
            new=AsyncMock(return_value=[record]),
        ):
            with self.assertRaises(MemoryGatewayError):
                await _assert_no_pending_cleanup_intents(uuid4(), uuid4(), uuid4())

    async def test_clear_allows_only_verified_preserved_file_residue(self) -> None:
        owner_id, tenant_id, dataset_id, data_id = (uuid4() for _ in range(4))
        record = {
            "status": "pending",
            "phase": "evidence_reconciled",
            "operation_kind": "forget_item",
            "source_snapshot": {
                "items": [{"data_id": str(data_id), "locations": ["file:///safe/source.txt"]}]
            },
        }
        with (
            patch(
                "alice.memory_journal.list_pending_cleanup_intents",
                new=AsyncMock(return_value=[record]),
            ),
            patch(
                "alice.memory_gateway._verify_source_file_cleanup",
                new=AsyncMock(return_value={"status": "pending"}),
            ) as verify,
        ):
            await _assert_no_pending_cleanup_intents(
                owner_id,
                tenant_id,
                dataset_id,
                allow_preserved_unreferenced_files=True,
                data_root="/safe",
            )
        verify.assert_awaited_once()

    async def test_clear_rejects_blocked_or_ambiguous_intent(self) -> None:
        record = {
            "status": "blocked",
            "phase": "evidence_reconciled",
            "operation_kind": "forget_item",
            "source_snapshot": {"items": []},
        }
        with (
            patch(
                "alice.memory_journal.list_pending_cleanup_intents",
                new=AsyncMock(return_value=[record]),
            ),
            self.assertRaises(MemoryGatewayError),
        ):
            await _assert_no_pending_cleanup_intents(
                uuid4(),
                uuid4(),
                uuid4(),
                allow_preserved_unreferenced_files=True,
                data_root="/safe",
            )

    def test_every_mutating_lifecycle_entry_rechecks_inside_its_guarded_method(self) -> None:
        source_path = Path(__file__).resolve().parents[1] / "alice" / "memory_gateway.py"
        module = ast.parse(source_path.read_text(encoding="utf-8"))
        gateway = next(
            node for node in module.body
            if isinstance(node, ast.ClassDef) and node.name == "MemoryGateway"
        )
        methods = {
            node.name: node for node in gateway.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        }
        for method_name in (
            "forget_item",
            "clear_dataset_memory",
            "delete_dataset",
            "_replace_or_merge_items",
            "remember",
        ):
            with self.subTest(method=method_name):
                nodes = list(ast.walk(methods[method_name]))
                calls = [
                    node for node in nodes
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "_assert_no_pending_cleanup_intents"
                ]
                guards = [
                    node for node in nodes
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "_memory_operation_guard"
                ]
                self.assertEqual(len(calls), 1)
                self.assertEqual(len(guards), 1)
                self.assertGreater(calls[0].lineno, guards[0].lineno)

    def test_rebuild_and_repair_recheck_journal_after_acquiring_operation_guard(self) -> None:
        source_path = Path(__file__).resolve().parents[1] / "alice" / "memory_recovery.py"
        module = ast.parse(source_path.read_text(encoding="utf-8"))
        recovery = next(
            node for node in module.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "recover_dataset_memory"
        )
        nodes = list(ast.walk(recovery))
        calls = [
            node for node in nodes
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_assert_no_pending_cleanup_intents"
        ]
        guards = [
            node for node in nodes
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_memory_operation_guard"
        ]
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(guards), 1)
        self.assertGreater(calls[0].lineno, guards[0].lineno)


if __name__ == "__main__":
    import unittest
    unittest.main()
