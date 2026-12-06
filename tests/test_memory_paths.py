from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from alice.memory_paths import UnsafeMemoryPathError, validate_memory_path


class ValidateMemoryPathTests(unittest.TestCase):
    def test_accepts_regular_file_inside_canonical_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            candidate = root / "owner" / "memory.txt"
            candidate.parent.mkdir()
            candidate.write_text("private", encoding="utf-8")

            self.assertEqual(
                validate_memory_path(
                    candidate, root, expected_kind="file", must_exist=True
                ),
                candidate,
            )

    def test_rejects_root_that_is_a_symlink_even_when_target_is_inside_parent(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            real_root = parent / "real-root"
            real_root.mkdir()
            linked_root = parent / "linked-root"
            linked_root.symlink_to(real_root, target_is_directory=True)

            with self.assertRaises(UnsafeMemoryPathError):
                validate_memory_path(
                    real_root / "memory.txt",
                    linked_root,
                    expected_kind="file",
                )

    def test_rejects_symlinked_parent_component_of_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            real_parent = parent / "real-parent"
            real_parent.mkdir()
            root = real_parent / "memory-root"
            root.mkdir()
            linked_parent = parent / "linked-parent"
            linked_parent.symlink_to(real_parent, target_is_directory=True)

            with self.assertRaises(UnsafeMemoryPathError):
                validate_memory_path(
                    linked_parent / "memory-root" / "memory.txt",
                    linked_parent / "memory-root",
                    expected_kind="file",
                )

    def test_rejects_path_traversal_outside_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "root"
            root.mkdir()
            outside = Path(temporary) / "outside.txt"
            outside.write_text("outside", encoding="utf-8")

            with self.assertRaises(UnsafeMemoryPathError):
                validate_memory_path(outside, root, expected_kind="file")

    def test_rejects_final_symlink_even_when_target_is_inside_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            target = root / "real.txt"
            target.write_text("private", encoding="utf-8")
            link = root / "linked.txt"
            link.symlink_to(target)

            with self.assertRaises(UnsafeMemoryPathError):
                validate_memory_path(link, root, expected_kind="file", must_exist=True)

    def test_rejects_symlinked_intermediate_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            real_directory = root / "real"
            real_directory.mkdir()
            (real_directory / "memory.txt").write_text("private", encoding="utf-8")
            linked_directory = root / "linked"
            linked_directory.symlink_to(real_directory, target_is_directory=True)

            with self.assertRaises(UnsafeMemoryPathError):
                validate_memory_path(
                    linked_directory / "memory.txt",
                    root,
                    expected_kind="file",
                    must_exist=True,
                )

    def test_rejects_wrong_final_path_type(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            candidate = root / "directory"
            candidate.mkdir()

            with self.assertRaises(UnsafeMemoryPathError):
                validate_memory_path(candidate, root, expected_kind="file", must_exist=True)

    def test_allows_a_missing_server_generated_path_when_not_required(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            candidate = root / "databases" / "owner" / "dataset.lbug"

            self.assertEqual(
                validate_memory_path(candidate, root, expected_kind="file"),
                candidate,
            )


if __name__ == "__main__":
    unittest.main()
