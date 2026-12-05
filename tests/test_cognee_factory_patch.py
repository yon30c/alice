"""Offline tests for the pinned Cognee downstream patch helper."""

from __future__ import annotations

import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import apply_cognee_factory_patch as helper


class CogneeFactoryPatchHelperTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "cognee"
        self.source.mkdir()
        (self.source / "pyproject.toml").write_text(
            '[project]\nname = "cognee"\nversion = "1.6.11"\n',
            encoding="utf-8",
        )
        self.graph_relative = Path("cognee/infrastructure/databases/graph/get_graph_engine.py")
        self.vector_relative = Path("cognee/infrastructure/databases/vector/create_vector_engine.py")
        graph = self.source / self.graph_relative
        vector = self.source / self.vector_relative
        graph.parent.mkdir(parents=True)
        vector.parent.mkdir(parents=True)
        graph.write_text(
            "def factory():\n    return adapter(\n        graph_database_url=url,\n    )\n",
            encoding="utf-8",
        )
        vector.write_text(
            "def factory():\n    return adapter(\n        vector_db_host=host,\n    )\n",
            encoding="utf-8",
        )

        self.alice_root = self.root / "alice"
        (self.alice_root / "scripts").mkdir(parents=True)
        self.patch_relative = Path("patches/factory.patch")
        patch_path = self.alice_root / self.patch_relative
        patch_path.parent.mkdir(parents=True)
        patch_path.write_text(
            "diff --git a/cognee/infrastructure/databases/graph/get_graph_engine.py "
            "b/cognee/infrastructure/databases/graph/get_graph_engine.py\n"
            "--- a/cognee/infrastructure/databases/graph/get_graph_engine.py\n"
            "+++ b/cognee/infrastructure/databases/graph/get_graph_engine.py\n"
            "@@ -1,4 +1,5 @@\n"
            " def factory():\n"
            "     return adapter(\n"
            "+        # Alice downstream factory contract: preserve the complete local\n"
            "         graph_database_url=url,\n"
            "     )\n"
            "diff --git a/cognee/infrastructure/databases/vector/create_vector_engine.py "
            "b/cognee/infrastructure/databases/vector/create_vector_engine.py\n"
            "--- a/cognee/infrastructure/databases/vector/create_vector_engine.py\n"
            "+++ b/cognee/infrastructure/databases/vector/create_vector_engine.py\n"
            "@@ -1,4 +1,5 @@\n"
            " def factory():\n"
            "     return adapter(\n"
            "+        # Alice downstream factory contract: preserve LanceDB's\n"
            "         vector_db_host=host,\n"
            "     )\n",
            encoding="utf-8",
        )

        subprocess.run(["git", "init", "-q", str(self.source)], check=True)
        subprocess.run(
            ["git", "-C", str(self.source), "config", "user.email", "alice-tests@example.invalid"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.source), "config", "user.name", "Alice Tests"],
            check=True,
        )
        subprocess.run(["git", "-C", str(self.source), "add", "."], check=True)
        subprocess.run(
            ["git", "-C", str(self.source), "commit", "-qm", "fixture"],
            check=True,
        )
        self.commit = subprocess.run(
            ["git", "-C", str(self.source), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

        self.constants = contextlib.ExitStack()
        self.addCleanup(self.constants.close)
        self.constants.enter_context(patch.object(helper, "__file__", str(self.alice_root / "scripts" / "apply.py")))
        self.constants.enter_context(patch.object(helper, "PINNED_COMMIT", self.commit))
        self.constants.enter_context(patch.object(helper, "PINNED_VERSION", "1.6.11"))
        self.constants.enter_context(patch.object(helper, "PATCH_RELATIVE", self.patch_relative))
        self.constants.enter_context(patch.object(helper, "GRAPH_RELATIVE", self.graph_relative))
        self.constants.enter_context(patch.object(helper, "VECTOR_RELATIVE", self.vector_relative))
        self.constants.enter_context(
            patch.object(helper, "GRAPH_MARKER", "Alice downstream factory contract: preserve the complete local")
        )
        self.constants.enter_context(
            patch.object(helper, "VECTOR_MARKER", "Alice downstream factory contract: preserve LanceDB's")
        )

    def invoke(self, *arguments: str) -> tuple[int, str, str]:
        output = io.StringIO()
        errors = io.StringIO()
        with (
            patch("sys.argv", ["apply_cognee_factory_patch.py", str(self.source), *arguments]),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(errors),
        ):
            code = helper.main()
        return code, output.getvalue(), errors.getvalue()

    def test_check_only_verifies_patch_without_modifying_source(self) -> None:
        before = {
            path: (self.source / path).read_bytes()
            for path in (Path("pyproject.toml"), self.graph_relative, self.vector_relative)
        }
        code, stdout, stderr = self.invoke()
        self.assertEqual(code, 0, stderr)
        self.assertIn("no files changed", stdout)
        for path, content in before.items():
            self.assertEqual((self.source / path).read_bytes(), content)

    def test_apply_changes_only_the_two_factory_files_and_is_idempotent(self) -> None:
        code, stdout, stderr = self.invoke("--apply")
        self.assertEqual(code, 0, stderr)
        self.assertIn("applied:", stdout)
        graph = (self.source / self.graph_relative).read_text(encoding="utf-8")
        vector = (self.source / self.vector_relative).read_text(encoding="utf-8")
        self.assertIn(helper.GRAPH_MARKER, graph)
        self.assertIn(helper.VECTOR_MARKER, vector)

        code, stdout, stderr = self.invoke()
        self.assertEqual(code, 0, stderr)
        self.assertIn("already present", stdout)

    def test_wrong_revision_is_rejected_before_patch_check(self) -> None:
        with patch.object(helper, "PINNED_COMMIT", "0" * 40):
            code, stdout, stderr = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("does not match", stderr)
        self.assertEqual(stdout, "")

    def test_wrong_declared_version_is_rejected(self) -> None:
        pyproject = self.source / "pyproject.toml"
        pyproject.write_text(
            '[project]\nname = "cognee"\nversion = "1.6.10"\n',
            encoding="utf-8",
        )
        code, stdout, stderr = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("version is not 1.6.11", stderr)
        self.assertEqual(stdout, "")

    def test_partial_patch_state_is_rejected(self) -> None:
        graph = self.source / self.graph_relative
        graph.write_text(
            graph.read_text(encoding="utf-8") + "\n# " + helper.GRAPH_MARKER + "\n",
            encoding="utf-8",
        )
        code, stdout, stderr = self.invoke()
        self.assertEqual(code, 2)
        self.assertIn("partial Alice patch state", stderr)
        self.assertEqual(stdout, "")


if __name__ == "__main__":
    unittest.main()
