"""Offline tests for Alice-owned parent proxy request contracts."""
from __future__ import annotations

import unittest
from unittest.mock import Mock

from cognee_db_workers.harness import Response
from cognee_db_workers.kuzu_protocol import (
    OP_CONN_EXECUTE_FETCH_ALL,
    OP_OPEN_DATABASE,
)
from cognee_db_workers.lancedb_protocol import (
    OP_OPEN_TABLE,
    OP_TABLE_ADD,
    OP_TABLE_QUERY_EXECUTE,
)

from alice.cognee_workers.ladybug_proxy import (
    RemoteLadybugConnection,
    RemoteLadybugDatabase,
)
from alice.cognee_workers.lancedb_proxy import (
    RemoteLanceDBConnection,
    RemoteLanceDBTable,
)


class ProxyRequestContractTests(unittest.TestCase):
    def test_ladybug_database_passes_authorized_root_to_worker(self) -> None:
        session = Mock()
        session.call.return_value = Response(new_handle_id=7)
        RemoteLadybugDatabase(
            session,
            database_path="/owner/dataset",
            allowed_root="/owner",
            buffer_pool_size=1024,
            max_num_threads=2,
            max_db_size=4096,
        )
        request = session.call.call_args.args[0]
        self.assertEqual(request.op, OP_OPEN_DATABASE)
        self.assertEqual(request.kwargs["allowed_root"], "/owner")
        self.assertEqual(request.kwargs["database_path"], "/owner/dataset")

    def test_ladybug_query_is_single_non_replayed_rpc(self) -> None:
        session = Mock()
        session.call.return_value = Response(result=[("a",)])
        database = Mock()
        connection = RemoteLadybugConnection.__new__(RemoteLadybugConnection)
        connection._session = session
        connection._database = database
        connection._handle_id = 9
        result = connection.execute("RETURN $value", {"value": "a"})
        request = session.call.call_args.args[0]
        self.assertEqual(request.op, OP_CONN_EXECUTE_FETCH_ALL)
        self.assertEqual(request.handle_id, 9)
        self.assertTrue(result.has_next())

    def test_lancedb_table_open_uses_only_existing_table_opcode(self) -> None:
        session = Mock()
        session.call_async.return_value = _awaitable_response(11)
        connection = RemoteLanceDBConnection(session, "/owner/id.lance.db", "/owner")
        connection._connected = True
        import asyncio
        table = asyncio.run(connection.open_table("memory"))
        request = session.call_async.call_args.args[0]
        self.assertEqual(request.op, OP_OPEN_TABLE)
        self.assertEqual(table.handle_id, 11)

    def test_lancedb_add_and_query_have_expected_operations(self) -> None:
        session = Mock()
        table = RemoteLanceDBTable(session, 4, "memory")
        add = _capture_async(session, table.add([{"id": "x"}]))
        self.assertEqual(add.op, OP_TABLE_ADD)
        self.assertEqual(add.handle_id, 4)
        builder = table.query().where("id = 'x'").limit(1)
        self.assertEqual(builder._opcode, OP_TABLE_QUERY_EXECUTE)


def _awaitable_response(handle_id: int):
    async def value():
        return Response(new_handle_id=handle_id)
    return value()


def _capture_async(session, coroutine):
    import asyncio
    async def fake_call(request):
        session.captured = request
        return Response()
    session.call_async = fake_call
    asyncio.run(coroutine)
    return session.captured


if __name__ == "__main__":
    unittest.main()
