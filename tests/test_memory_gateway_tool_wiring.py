from __future__ import annotations

import ast
from pathlib import Path
import unittest


class MemoryGatewayToolWiringTests(unittest.TestCase):
    def test_model_recovery_tool_routes_through_gateway(self) -> None:
        repository_root = Path(__file__).resolve().parents[1]
        source = (repository_root / "alice" / "main.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        function = next(
            node for node in module.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "recover_memory_dataset"
        )
        calls = [
            ast.unparse(node.func)
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
        ]
        self.assertIn("memory_gateway.rebuild_dataset_memory", calls)
        self.assertNotIn("recover_dataset_memory", calls)


if __name__ == "__main__":
    unittest.main()
