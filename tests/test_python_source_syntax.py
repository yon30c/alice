from __future__ import annotations

import py_compile
import tempfile
import unittest
from pathlib import Path


class AlicePythonSourceSyntaxTests(unittest.TestCase):
    def test_all_repository_python_sources_compile_without_import_side_effects(self) -> None:
        repository_root = Path(__file__).resolve().parents[1]
        excluded_directories = {".git", ".venv", "venv", "__pycache__"}
        sources = sorted(
            path
            for path in repository_root.rglob("*.py")
            if not excluded_directories.intersection(path.relative_to(repository_root).parts)
        )
        self.assertTrue(sources, "Repository Python source files must exist")

        with tempfile.TemporaryDirectory(prefix="alice-pycompile-") as cache_dir:
            for index, source_path in enumerate(sources):
                with self.subTest(path=source_path.relative_to(repository_root)):
                    py_compile.compile(
                        str(source_path),
                        cfile=str(Path(cache_dir) / f"{index}.pyc"),
                        doraise=True,
                    )


if __name__ == "__main__":
    unittest.main()
