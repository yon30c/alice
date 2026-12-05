from __future__ import annotations

import ast
from pathlib import Path
import unittest


class AlicePythonSourceSyntaxTests(unittest.TestCase):
    def test_operator_scripts_parse_without_import_side_effects(self) -> None:
        repository_root = Path(__file__).resolve().parents[1]
        scripts_root = repository_root / "scripts"
        scripts = sorted(scripts_root.rglob("*.py"))
        self.assertTrue(scripts, "Operator script sources must exist")

        for source_path in scripts:
            with self.subTest(path=source_path.relative_to(repository_root)):
                ast.parse(
                    source_path.read_text(encoding="utf-8"),
                    filename=str(source_path),
                )

    def test_all_alice_modules_parse_without_import_side_effects(self) -> None:
        repository_root = Path(__file__).resolve().parents[1]
        package_root = repository_root / "alice"
        modules = sorted(package_root.rglob("*.py"))
        self.assertTrue(modules, "Alice package source files must exist")

        for source_path in modules:
            with self.subTest(path=source_path.relative_to(repository_root)):
                ast.parse(
                    source_path.read_text(encoding="utf-8"),
                    filename=str(source_path),
                )


if __name__ == "__main__":
    unittest.main()
