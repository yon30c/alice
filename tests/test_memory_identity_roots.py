from __future__ import annotations

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from alice.memory_identity import (
    MemoryIdentityConfigurationError,
    _read_storage_root,
)


class ReadStorageRootTests(unittest.TestCase):
    def test_accepts_existing_canonical_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "memory"
            root.mkdir()
            with patch.dict(os.environ, {"ALICE_TEST_ROOT": str(root)}):
                self.assertEqual(_read_storage_root("ALICE_TEST_ROOT"), str(root))

    def test_rejects_symlinked_root_before_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            target = parent / "real-root"
            target.mkdir()
            linked = parent / "linked-root"
            linked.symlink_to(target, target_is_directory=True)
            with patch.dict(os.environ, {"ALICE_TEST_ROOT": str(linked)}):
                with self.assertRaises(MemoryIdentityConfigurationError):
                    _read_storage_root("ALICE_TEST_ROOT")

    def test_rejects_symlinked_ancestor_before_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            parent = Path(temporary)
            real_parent = parent / "real-parent"
            real_parent.mkdir()
            root = real_parent / "memory"
            root.mkdir()
            linked_parent = parent / "linked-parent"
            linked_parent.symlink_to(real_parent, target_is_directory=True)
            with patch.dict(
                os.environ,
                {"ALICE_TEST_ROOT": str(linked_parent / "memory")},
            ):
                with self.assertRaises(MemoryIdentityConfigurationError):
                    _read_storage_root("ALICE_TEST_ROOT")


if __name__ == "__main__":
    unittest.main()
