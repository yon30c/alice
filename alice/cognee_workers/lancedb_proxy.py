"""Parent-side LanceDB proxies for Alice's existing-store worker.

No replay registration exists here. Native table handles belong to one
worker lifetime; writes are issued once and a transport failure is surfaced.
"""
from __future__ import annotations

import asyncio
from typing import Any

import pyarrow as pa
from cognee_db_workers.harness import Request
from cognee_db_workers.lancedb_protocol import (
    OP_CONNECT,
    OP_OPEN_TABLE,
    OP_TABLE_ADD,
    OP_TABLE_COUNT_ROWS,
    OP_TABLE_DELETE,
    OP_TABLE_MERGE_INSERT_EXECUTE,
    OP_TABLE_NAMES,
    OP_TABLE_QUERY_EXECUTE,
    OP_TABLE_RELEASE,
    OP_TABLE_SCHEMA,
    OP_TABLE_TO_ARROW,
    OP_TABLE_VECTOR_SEARCH_EXECUTE,
)

from alice.cognee_workers.lancedb import OP_CLOSE_CONNECTION, worker_main
from alice.cognee_workers.session import AliceWorkerSession


class _Builder:
    def __init__(self, table: "RemoteLanceDBTable", opcode: int, root_args: tuple):
        self._table = table
        self._opcode = opcode
        self._root_args = root_args
        self._steps: list[tuple[str, tuple, dict]] = []

    def _add(self, name: str, *args: Any, **kwargs: Any):
        if len(self._steps) >= 16:
            raise ValueError("The LanceDB query builder chain exceeds its limit.")
        self._steps.append((name, args, kwargs))
        return self

    async def _terminal(self, name: str, *args: Any, **kwargs: Any):
        response = await self._table._session.call_async(
            Request(
                op=self._opcode,
                handle_id=self._table.handle_id,
                args=(self._root_args, list(self._steps), name, args, kwargs),
            )
        )
        return response.result


class RemoteQuery(_Builder):
    def where(self, predicate: str):
        return self._add("where", predicate)

    def select(self, columns: list[str]):
        return self._add("select", columns)

    def limit(self, limit: int):
        return self._add("limit", limit)

    async def to_list(self) -> list:
        return await self._terminal("to_list")


class RemoteVectorSearch(_Builder):
    def bypass_vector_index(self):
        return self._add("bypass_vector_index")

    def distance_type(self, metric: str):
        return self._add("distance_type", metric)

    def where(self, predicate: str):
        return self._add("where", predicate)

    def select(self, columns: list[str]):
        return self._add("select", columns)

    def limit(self, limit: int):
        return self._add("limit", limit)

    async def to_list(self) -> list:
        return await self._terminal("to_list")


class RemoteMergeInsert(_Builder):
    def when_matched_update_all(self):
        return self._add("when_matched_update_all")

    def when_not_matched_insert_all(self):
        return self._add("when_not_matched_insert_all")

    async def execute(self, records: list) -> None:
        await self._terminal("execute", records)


class RemoteLanceDBTable:
    def __init__(self, session: AliceWorkerSession, handle_id: int, name: str):
        self._session = session
        self._handle_id: int | None = handle_id
        self.name = name

    @property
    def handle_id(self) -> int:
        if self._handle_id is None:
            raise RuntimeError("LanceDB table handle has been released.")
        return self._handle_id

    async def count_rows(self) -> int:
        response = await self._session.call_async(
            Request(op=OP_TABLE_COUNT_ROWS, handle_id=self.handle_id)
        )
        return int(response.result)

    async def to_arrow(self) -> pa.Table:
        response = await self._session.call_async(
            Request(op=OP_TABLE_TO_ARROW, handle_id=self.handle_id)
        )
        with pa.ipc.open_stream(pa.py_buffer(response.result)) as reader:
            return reader.read_all()

    async def schema(self) -> pa.Schema:
        response = await self._session.call_async(
            Request(op=OP_TABLE_SCHEMA, handle_id=self.handle_id)
        )
        return pa.ipc.read_schema(pa.py_buffer(response.result))

    async def add(self, records: Any) -> None:
        await self._session.call_async(
            Request(op=OP_TABLE_ADD, handle_id=self.handle_id, args=(records,))
        )

    async def delete(self, where_expr: str) -> None:
        await self._session.call_async(
            Request(op=OP_TABLE_DELETE, handle_id=self.handle_id, args=(where_expr,))
        )

    def query(self) -> RemoteQuery:
        return RemoteQuery(self, OP_TABLE_QUERY_EXECUTE, ())

    def vector_search(self, vector: list) -> RemoteVectorSearch:
        return RemoteVectorSearch(self, OP_TABLE_VECTOR_SEARCH_EXECUTE, (vector,))

    def merge_insert(self, key: str) -> RemoteMergeInsert:
        return RemoteMergeInsert(self, OP_TABLE_MERGE_INSERT_EXECUTE, (key,))

    async def release(self) -> None:
        handle_id = self._handle_id
        if handle_id is None:
            return
        self._handle_id = None
        await self._session.call_async(
            Request(op=OP_TABLE_RELEASE, handle_id=handle_id)
        )

    def release_sync(self) -> None:
        handle_id = self._handle_id
        if handle_id is None:
            return
        self._handle_id = None
        self._session.call(Request(op=OP_TABLE_RELEASE, handle_id=handle_id))

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.release_sync()
        return False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        await self.release()
        return False


class RemoteLanceDBConnection:
    def __init__(self, session: AliceWorkerSession, database_path: str, allowed_root: str):
        self._session = session
        self._database_path = database_path
        self._allowed_root = allowed_root
        self._connect_lock = asyncio.Lock()
        self._connected = False
        self._closed = False

    async def connect(self) -> None:
        if self._closed:
            raise RuntimeError("LanceDB connection has been closed.")
        if self._connected:
            return
        async with self._connect_lock:
            if self._connected:
                return
            await self._session.call_async(
                Request(
                    op=OP_CONNECT,
                    kwargs={
                        "database_path": self._database_path,
                        "allowed_root": self._allowed_root,
                        "api_key": None,
                    },
                )
            )
            self._connected = True

    async def _ensure_connected(self) -> None:
        if self._closed:
            raise RuntimeError("LanceDB connection has been closed.")
        if not self._connected:
            await self.connect()

    async def table_names(self) -> list[str]:
        await self._ensure_connected()
        response = await self._session.call_async(Request(op=OP_TABLE_NAMES))
        return list(response.result or [])

    async def open_table(self, name: str) -> RemoteLanceDBTable:
        await self._ensure_connected()
        response = await self._session.call_async(
            Request(op=OP_OPEN_TABLE, args=(name,))
        )
        if response.new_handle_id is None:
            raise RuntimeError("LanceDB worker did not return a table handle.")
        return RemoteLanceDBTable(self._session, response.new_handle_id, name)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._connected:
            await self._session.call_async(Request(op=OP_CLOSE_CONNECTION))
            self._connected = False


class AliceLanceDBProxies:
    """Owns one LanceDB worker and its existing-store connection proxy."""

    def __init__(
        self,
        *,
        database_path: str,
        allowed_root: str,
        init_timeout: float = AliceWorkerSession.DEFAULT_INIT_TIMEOUT,
        call_timeout: float = AliceWorkerSession.DEFAULT_CALL_TIMEOUT,
        shutdown_timeout: float = AliceWorkerSession.DEFAULT_SHUTDOWN_TIMEOUT,
    ) -> None:
        self.session = AliceWorkerSession.start(
            worker_main,
            init_timeout=init_timeout,
            call_timeout=call_timeout,
            shutdown_timeout=shutdown_timeout,
        )
        self.connection = RemoteLanceDBConnection(
            self.session, database_path, allowed_root
        )

    async def close(self) -> None:
        try:
            await self.connection.close()
        finally:
            self.session.close()


__all__ = [
    "AliceLanceDBProxies",
    "RemoteLanceDBConnection",
    "RemoteLanceDBTable",
    "RemoteMergeInsert",
    "RemoteQuery",
    "RemoteVectorSearch",
]
