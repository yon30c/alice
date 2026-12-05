from __future__ import annotations

import ast
from pathlib import Path
import unittest


class MemoryGatewayToolWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        repository_root = Path(__file__).resolve().parents[1]
        source = (repository_root / "alice" / "main.py").read_text(encoding="utf-8")
        cls.module = ast.parse(source)
        cls.functions = {
            node.name: node
            for node in cls.module.body
            if isinstance(node, ast.AsyncFunctionDef)
        }

    def _calls(self, function_name: str) -> list[str]:
        function = self.functions[function_name]
        return [
            ast.unparse(node.func)
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
        ]

    def test_all_model_memory_mutations_and_reads_route_through_gateway(self) -> None:
        expected_calls = {
            "list_memory_datasets": "memory_gateway.list_datasets",
            "create_memory_dataset": "memory_gateway.create_dataset",
            "remember_memory": "memory_gateway.remember",
            "recall_memory": "memory_gateway.recall",
            "list_memory_items": "memory_gateway.list_memory_items",
            "get_memory_item": "memory_gateway.get_memory_item",
            "recover_memory_dataset": "memory_gateway.rebuild_dataset_memory",
            "rebuild_memory_dataset": "memory_gateway.rebuild_dataset_memory",
            "forget_memory_item": "memory_gateway.forget_item",
            "replace_memory_item": "memory_gateway.replace_memory_item",
            "merge_memory_items": "memory_gateway.merge_memory_items",
            "clear_memory_dataset": "memory_gateway.clear_dataset_memory",
            "delete_memory_dataset": "memory_gateway.delete_dataset",
            "recover_pending_memory_cleanup": "memory_gateway.recover_pending_cleanup_intents",
        }
        for function_name, gateway_call in expected_calls.items():
            with self.subTest(tool=function_name):
                self.assertIn(gateway_call, self._calls(function_name))

    def test_recovery_inspection_uses_only_the_guarded_read_only_entry_point(self) -> None:
        calls = self._calls("inspect_memory_dataset_recovery")
        self.assertIn("inspect_dataset_recovery", calls)
        self.assertFalse(any(call.startswith("memory_gateway.") for call in calls))
        function = self.functions["inspect_memory_dataset_recovery"]
        imports = [
            node
            for node in ast.walk(function)
            if isinstance(node, ast.ImportFrom)
        ]
        self.assertTrue(any(node.level == 1 and node.module == "memory_recovery" for node in imports))
        self.assertFalse(any(
            (node.module or "").startswith("cognee") for node in imports
        ))

    def test_model_memory_tools_do_not_import_cognee_directly(self) -> None:
        tool_names = {
            "list_memory_datasets",
            "inspect_memory_dataset_recovery",
            "recover_memory_dataset",
            "create_memory_dataset",
            "remember_memory",
            "recall_memory",
            "list_memory_items",
            "get_memory_item",
            "rebuild_memory_dataset",
            "forget_memory_item",
            "replace_memory_item",
            "merge_memory_items",
            "clear_memory_dataset",
            "delete_memory_dataset",
            "recover_pending_memory_cleanup",
        }
        for function_name in tool_names:
            function = self.functions[function_name]
            with self.subTest(tool=function_name):
                imported_modules = [
                    node.module or ""
                    for node in ast.walk(function)
                    if isinstance(node, ast.ImportFrom)
                ]
                self.assertFalse(
                    any(module == "cognee" or module.startswith("cognee.") for module in imported_modules)
                )

    def test_recovery_tool_does_not_call_lower_level_recovery_directly(self) -> None:
        calls = self._calls("recover_memory_dataset")
        self.assertIn("memory_gateway.rebuild_dataset_memory", calls)
        self.assertNotIn("recover_dataset_memory", calls)


if __name__ == "__main__":
    unittest.main()
