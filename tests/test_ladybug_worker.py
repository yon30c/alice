"""Offline contract tests for the Alice-owned Ladybug worker."""

from __future__ import annotations

import os
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from cognee_db_workers.harness import HandleRegistry, Request

from alice.cognee_workers import ladybug as worker


class LadybugWorkerPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.database_path = self.root / "dataset.lbug"
        self.database_path.mkdir()
        (self.database_path / "catalog.kz").write_bytes(
            b"LBUG" + struct.pack("<Q", worker._EXPECTED_LADYBUG_STORAGE_VERSION)
        )

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_existing_catalog_is_opened_read_only_for_validation(self) -> None:
        path, fd = worker._existing_database_catalog(str(self.database_path), str(self.root))
        try:
            self.assertEqual(path, self.database_path)
            self.assertTrue(os.path.isfile(self.database_path / "catalog.kz"))
        finally:
            os.close(fd)

    def test_missing_catalog_fails_before_native_open(self) -> None:
        (self.database_path / "catalog.kz").unlink()
        with self.assertRaises(worker.LadybugWorkerError):
            worker._existing_database_catalog(str(self.database_path), str(self.root))

    def test_wrong_storage_version_fails_closed(self) -> None:
        (self.database_path / "catalog.kz").write_bytes(b"LBUG" + struct.pack("<Q", 48))
        with self.assertRaises(worker.LadybugWorkerError):
            worker._existing_database_catalog(str(self.database_path), str(self.root))

    def test_symlink_catalog_is_rejected(self) -> None:
        catalog = self.database_path / "catalog.kz"
        catalog.unlink()
        target = self.root / "catalog-target"
        target.write_bytes(b"LBUG" + struct.pack("<Q", 49))
        catalog.symlink_to(target)
        with self.assertRaises((worker.LadybugWorkerError, OSError)):
            worker._existing_database_catalog(str(self.database_path), str(self.root))

    def test_database_must_be_direct_child_of_authorized_owner_root(self) -> None:
        nested = self.root / "nested"
        nested.mkdir()
        with self.assertRaises(worker.LadybugWorkerError):
            worker._existing_database_catalog(str(self.database_path), str(nested))


class LadybugWorkerDispatchTests(unittest.TestCase):
    def test_init_and_install_operations_are_not_exposed(self) -> None:
        self.assertNotIn(2, worker.DISPATCH)  # upstream OP_DB_INIT
        self.assertNotIn(20, worker.DISPATCH)  # upstream OP_INSTALL_JSON

    def test_open_request_rejects_unexpected_arguments(self) -> None:
        with self.assertRaises(worker.LadybugWorkerError):
            worker._validate_open_kwargs({"database_path": "/tmp/x"})

    def test_json_loader_uses_only_engine_matched_local_binary(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            extension_root = Path(temp_dir)
            binary = extension_root / "v0.22.0" / "linux_amd64" / "libjson.lbug_extension"
            binary.parent.mkdir(parents=True)
            binary.write_bytes(b"local test binary")
            calls: list[str] = []

            def execute(query):
                calls.append(query)
                if query == "LOAD EXTENSION JSON;":
                    raise RuntimeError("JSON extension has not been installed")
                if query.startswith("INSTALL JSON FROM "):
                    raise RuntimeError(
                        "missing v0.22.0/linux_amd64/json/libjson.lbug_extension"
                    )

            registry = HandleRegistry()
            handle_id = registry.register(SimpleNamespace(execute=execute))
            with patch.object(worker, "_extension_package_root", return_value=extension_root):
                worker._load_json_extension(
                    registry,
                    Request(op=worker.OP_LOAD_JSON_EXTENSION, handle_id=handle_id),
                )
            self.assertEqual(calls[0], "LOAD EXTENSION JSON;")
            self.assertTrue(
                calls[1].startswith("INSTALL JSON FROM '/cognee-nonexistent-extension-repo/';")
            )
            self.assertEqual(calls[2], f"LOAD EXTENSION '{binary}';")
            self.assertNotIn("INSTALL JSON;", calls)

    def test_json_loader_does_not_probe_after_unrelated_load_error(self) -> None:
        calls: list[str] = []

        def execute(query):
            calls.append(query)
            raise RuntimeError("database connection failed")

        registry = HandleRegistry()
        handle_id = registry.register(SimpleNamespace(execute=execute))
        with self.assertRaisesRegex(RuntimeError, "database connection failed"):
            worker._load_json_extension(
                registry,
                Request(op=worker.OP_LOAD_JSON_EXTENSION, handle_id=handle_id),
            )
        self.assertEqual(calls, ["LOAD EXTENSION JSON;"])

    def test_schema_verification_uses_only_read_only_probes(self) -> None:
        executed: list[str] = []

        class Result:
            def has_next(self):
                return False

            def close(self):
                return None

        class Connection:
            def execute(self, query):
                executed.append(query)
                return Result()

        worker._verify_existing_schema(Connection())
        self.assertEqual(len(executed), 3)
        self.assertTrue(all("CREATE " not in query.upper() for query in executed))
        self.assertTrue(all("LIMIT 0" in query.upper() for query in executed))


if __name__ == "__main__":
    unittest.main()
