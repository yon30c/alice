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

    def test_memory_tools_route_through_the_gateway(self) -> None:
        expected_calls = {
            "list_memory_datasets": "memory_gateway.list_datasets",
            "remember_memory": "memory_gateway.remember",
            "update_memory_item": "memory_gateway.update_memory_item",
            "recall_memory": "memory_gateway.recall",
            "list_memory_items": "memory_gateway.list_memory_items",
            "get_memory_item": "memory_gateway.get_memory_item",
            "forget_memory_item": "memory_gateway.forget_item",
            "delete_memory_dataset": "memory_gateway.delete_dataset",
        }
        self.assertEqual(set(expected_calls), set(self.functions) & set(expected_calls))
        for function_name, gateway_call in expected_calls.items():
            with self.subTest(tool=function_name):
                self.assertIn(gateway_call, self._calls(function_name))

    def test_model_memory_tools_do_not_import_cognee_directly(self) -> None:
        tool_names = {
            "list_memory_datasets",
            "remember_memory",
            "update_memory_item",
            "recall_memory",
            "list_memory_items",
            "get_memory_item",
            "forget_memory_item",
            "delete_memory_dataset",
        }
        for function_name in tool_names:
            function = self.functions[function_name]
            imported_modules = [
                node.module or ""
                for node in ast.walk(function)
                if isinstance(node, ast.ImportFrom)
            ]
            self.assertFalse(
                any(module == "cognee" or module.startswith("cognee.") for module in imported_modules)
            )


if __name__ == "__main__":
    unittest.main()
