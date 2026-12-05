"""Offline contract tests for Alice's LanceDB worker boundary."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from cognee_db_workers.harness import HandleRegistry, Request

from alice.cognee_workers import lancedb as worker


class LanceDBPathGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / f"{uuid4()}.lance.db"
        self.path.mkdir()
        (self.path / "table_a").mkdir()

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_existing_provisioned_store_is_accepted_and_pinned(self) -> None:
        path, fd, identity = worker._validate_store_path(str(self.path), str(self.root))
        try:
            info = os.fstat(fd)
            self.assertEqual(path, self.path)
            self.assertEqual(identity, (info.st_dev, info.st_ino))
        finally:
            os.close(fd)

    def test_missing_store_fails_without_creating_it(self) -> None:
        missing = self.root / f"{uuid4()}.lance.db"
        with self.assertRaises(worker.LanceDBStoreNotFoundError):
            worker._validate_store_path(str(missing), str(self.root))
        self.assertFalse(missing.exists())

    def test_empty_directory_is_not_treated_as_provisioned_store(self) -> None:
        empty = self.root / f"{uuid4()}.lance.db"
        empty.mkdir()
        with self.assertRaises(worker.LanceDBStoreNotFoundError):
            worker._validate_store_path(str(empty), str(self.root))
        self.assertTrue(empty.is_dir())
        self.assertEqual(list(empty.iterdir()), [])

    def test_symlinked_store_is_rejected(self) -> None:
        target = self.root / f"{uuid4()}.lance.db"
        target.mkdir()
        (target / "table_a").mkdir()
        link = self.root / f"{uuid4()}.lance.db"
        link.symlink_to(target, target_is_directory=True)
        with self.assertRaises(worker.LanceDBStoreNotFoundError):
            worker._validate_store_path(str(link), str(self.root))

    def test_symlink_inside_store_is_rejected(self) -> None:
        target = self.root / "outside"
        target.mkdir()
        link = self.path / "linked"
        link.symlink_to(target, target_is_directory=True)
        with self.assertRaises(worker.LanceDBWorkerError):
            worker._validate_store_path(str(self.path), str(self.root))

    def test_path_must_be_a_uuid_named_direct_child(self) -> None:
        nested = self.root / "nested"
        nested.mkdir()
        with self.assertRaises(worker.LanceDBWorkerError):
            worker._validate_store_path(str(nested / self.path.name), str(self.root))

    def test_store_replacement_is_detected_after_open(self) -> None:
        path, fd, identity = worker._validate_store_path(str(self.path), str(self.root))
        moved = self.root / "moved"
        path.rename(moved)
        path.mkdir()
        (path / "table_a").mkdir()
        handle = worker._ConnectionHandle(
            connection=SimpleNamespace(),
            directory_fd=fd,
            directory_identity=identity,
            database_path=path,
        )
        try:
            with self.assertRaises(worker.LanceDBWorkerError):
                worker._verify_store_identity(handle)
        finally:
            os.close(fd)


class LanceDBDispatchTests(unittest.TestCase):
    def test_provisioning_and_destructive_table_ops_are_not_dispatched(self) -> None:
        from cognee_db_workers.lancedb_protocol import OP_CREATE_TABLE, OP_DROP_TABLE

        self.assertNotIn(OP_CREATE_TABLE, worker.DISPATCH)
        self.assertNotIn(OP_DROP_TABLE, worker.DISPATCH)

    def test_only_local_path_and_no_api_key_are_accepted(self) -> None:
        req = Request(
            op=worker.OP_CONNECT,
            kwargs={
                "database_path": "/tmp/00000000-0000-0000-0000-000000000001.lance.db",
                "allowed_root": "/tmp",
                "api_key": "not-allowed",
            },
        )
        with self.assertRaises(worker.LanceDBWorkerError):
            worker._validate_connect_request(req)

    def test_connect_requires_exact_request_shape(self) -> None:
        req = Request(op=worker.OP_CONNECT, kwargs={"url": "s3://bucket/path"})
        with self.assertRaises(worker.LanceDBWorkerError):
            worker._validate_connect_request(req)

    def test_builder_chain_rejects_unapproved_methods(self) -> None:
        class Builder:
            def where(self, value):
                return self

            def drop_table(self, value):
                raise AssertionError("must not be invoked")

        with self.assertRaises(worker.LanceDBWorkerError):
            worker._apply_chain(Builder(), [("drop_table", ("x",), {})], frozenset({"where"}))

    def test_table_names_request_rejects_unexpected_payload(self) -> None:
        registry = HandleRegistry()
        req = Request(op=worker.OP_TABLE_NAMES, args=("unexpected",))
        with self.assertRaises(worker.LanceDBWorkerError):
            import asyncio
            asyncio.run(worker._op_table_names(registry, req))


if __name__ == "__main__":
    unittest.main()
