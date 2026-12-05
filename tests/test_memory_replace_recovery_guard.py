from __future__ import annotations

import ast
from pathlib import Path
from unittest import TestCase
from uuid import uuid4

from alice.memory_gateway import (
    MemoryGatewayError,
    _replacement_id_from_cleanup_intent,
)


class MemoryReplaceRecoveryGuardTests(TestCase):
    def test_accepts_distinct_replacement_id(self) -> None:
        replacement_id = uuid4()
        record = {"source_snapshot": {"replacement_data_id": str(replacement_id)}}
        self.assertEqual(
            _replacement_id_from_cleanup_intent(record, {uuid4(): ("file:///source.txt",)}),
            replacement_id,
        )

    def test_rejects_missing_replacement_id(self) -> None:
        with self.assertRaises(MemoryGatewayError):
            _replacement_id_from_cleanup_intent({"source_snapshot": {"items": []}}, {})

    def test_rejects_malformed_replacement_id(self) -> None:
        with self.assertRaises(MemoryGatewayError):
            _replacement_id_from_cleanup_intent(
                {"source_snapshot": {"replacement_data_id": "not-a-uuid"}}, {}
            )

    def test_rejects_replacement_id_in_deletion_set(self) -> None:
        replacement_id = uuid4()
        with self.assertRaises(MemoryGatewayError):
            _replacement_id_from_cleanup_intent(
                {"source_snapshot": {"replacement_data_id": str(replacement_id)}},
                {replacement_id: ("file:///source.txt",)},
            )

    def test_recovery_verifies_replacement_owner_scope_before_deleting_sources(self) -> None:
        source_path = Path(__file__).resolve().parents[1] / "alice" / "memory_gateway.py"
        module = ast.parse(source_path.read_text(encoding="utf-8"))
        recovery = next(
            node for node in module.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "_recover_replace_merge_cleanup_intent"
        )
        nodes = list(ast.walk(recovery))
        checks = [
            node for node in nodes
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "scalar"
        ]
        deletes = [
            node for node in nodes
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "delete_data"
        ]
        self.assertTrue(checks)
        self.assertTrue(deletes)
        self.assertLess(min(node.lineno for node in checks), min(node.lineno for node in deletes))
        source = ast.get_source_segment(source_path.read_text(encoding="utf-8"), recovery)
        self.assertIn("Data.owner_id == user.id", source)
        self.assertIn("Data.tenant_id == tenant_id", source)
        self.assertIn("Data.dataset_id == dataset_id", source)


if __name__ == "__main__":
    import unittest
    unittest.main()
