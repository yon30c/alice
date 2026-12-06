from __future__ import annotations

import ast
from pathlib import Path
import unittest


class MemoryOrchestratorChatWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        root = Path(__file__).resolve().parents[1]
        source = (root / "alice" / "main.py").read_text(encoding="utf-8")
        cls.module = ast.parse(source)
        cls.chat_handler = next(
            node
            for node in cls.module.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "create_chat_completion"
        )

    def test_shared_memory_preparation_precedes_stream_branch(self) -> None:
        calls = [
            node
            for node in ast.walk(self.chat_handler)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "_memory_orchestrator.prepare"
        ]
        stream_branches = [
            node
            for node in ast.walk(self.chat_handler)
            if isinstance(node, ast.If)
            and ast.unparse(node.test) == "request.stream"
        ]
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(stream_branches), 1)
        call_line = calls[0].lineno
        branch_line = stream_branches[0].lineno
        self.assertLess(call_line, branch_line)

    def test_both_agent_modes_receive_the_prepared_prompt(self) -> None:
        calls = [
            node
            for node in ast.walk(self.chat_handler)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) in {"_agent.run", "_agent.run_stream"}
        ]
        self.assertEqual(
            {ast.unparse(node.func) for node in calls},
            {"_agent.run", "_agent.run_stream"},
        )
        for call in calls:
            with self.subTest(agent_call=ast.unparse(call.func)):
                self.assertEqual(ast.unparse(call.args[0]), "prompt")

    def test_orchestrator_has_no_direct_cognee_dependency(self) -> None:
        root = Path(__file__).resolve().parents[1]
        source = (root / "alice" / "memory_orchestrator.py").read_text(encoding="utf-8")
        module = ast.parse(source)
        imported = [
            alias.name
            for node in ast.walk(module)
            if isinstance(node, ast.Import)
            for alias in node.names
        ]
        imported.extend(
            node.module or ""
            for node in ast.walk(module)
            if isinstance(node, ast.ImportFrom)
        )
        self.assertFalse(
            any(name == "cognee" or name.startswith("cognee.") for name in imported)
        )


if __name__ == "__main__":
    unittest.main()
