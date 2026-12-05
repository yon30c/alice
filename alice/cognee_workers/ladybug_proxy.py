"""Parent-side Ladybug proxies for Alice's restricted worker.

These intentionally implement only the API slice needed by the graph adapter.
They do not register replay steps and never recreate native handles after a
worker failure.
"""
from __future__ import annotations

from typing import Any

from cognee_db_workers.harness import Request
from cognee_db_workers.kuzu_protocol import (
    OP_CONN_CLOSE,
    OP_CONN_EXECUTE_FETCH_ALL,
    OP_DB_CLOSE,
    OP_LOAD_EXTENSION,
    OP_OPEN_CONNECTION,
    OP_OPEN_DATABASE,
)

from alice.cognee_workers.ladybug import worker_main
from alice.cognee_workers.session import AliceWorkerSession


class _Materialized:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows
        self._index = 0

    def has_next(self) -> bool:
        return self._index < len(self._rows)

    def get_next(self) -> tuple[Any, ...]:
        row = self._rows[self._index]
        self._index += 1
        return row

    def close(self) -> None:
        self._rows.clear()
        self._index = 0


class RemoteLadybugDatabase:
    def __init__(
        self,
        session: AliceWorkerSession,
        *,
        database_path: str,
        allowed_root: str,
        buffer_pool_size: int,
        max_num_threads: int,
        max_db_size: int,
    ) -> None:
        self._session = session
        self._handle_id: int | None = None
        response = session.call(
            Request(
                op=OP_OPEN_DATABASE,
                kwargs={
                    "database_path": database_path,
                    "allowed_root": allowed_root,
                    "buffer_pool_size": buffer_pool_size,
                    "max_num_threads": max_num_threads,
                    "max_db_size": max_db_size,
                },
            )
        )
        if response.new_handle_id is None:
            raise RuntimeError("Ladybug worker did not return a database handle.")
        self._handle_id = response.new_handle_id

    @property
    def handle_id(self) -> int:
        if self._handle_id is None:
            raise RuntimeError("Ladybug database handle is closed.")
        return self._handle_id

    def init_database(self) -> None:
        """Compatibility no-op: Alice opens existing stores and never initializes them."""
        _ = self.handle_id

    def close(self) -> None:
        handle_id = self._handle_id
        if handle_id is None:
            return
        self._handle_id = None
        self._session.call(Request(op=OP_DB_CLOSE, handle_id=handle_id))


class RemoteLadybugConnection:
    def __init__(
        self, session: AliceWorkerSession, database: RemoteLadybugDatabase
    ) -> None:
        self._session = session
        self._database = database
        response = session.call(
            Request(op=OP_OPEN_CONNECTION, args=(database.handle_id,))
        )
        if response.new_handle_id is None:
            raise RuntimeError("Ladybug worker did not return a connection handle.")
        self._handle_id: int | None = response.new_handle_id

    @property
    def handle_id(self) -> int:
        if self._handle_id is None:
            raise RuntimeError("Ladybug connection handle is closed.")
        return self._handle_id

    def execute(
        self, query: str, params: dict[str, Any] | None = None
    ) -> _Materialized:
        response = self._session.call(
            Request(
                op=OP_CONN_EXECUTE_FETCH_ALL,
                handle_id=self.handle_id,
                args=(query, params),
            )
        )
        return _Materialized(response.result or [])

    def load_extension(self, name: str) -> None:
        if name.upper() != "JSON":
            raise ValueError("Alice's Ladybug worker supports only the JSON extension.")
        self._session.call(
            Request(op=OP_LOAD_EXTENSION, handle_id=self.handle_id)
        )

    def close(self) -> None:
        handle_id = self._handle_id
        if handle_id is None:
            return
        self._handle_id = None
        self._session.call(Request(op=OP_CONN_CLOSE, handle_id=handle_id))


class AliceLadybugProxies:
    """Owns a Ladybug worker session and its database/connection proxies."""

    def __init__(
        self,
        *,
        database_path: str,
        allowed_root: str,
        buffer_pool_size: int,
        max_num_threads: int,
        max_db_size: int,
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
        self.database: RemoteLadybugDatabase | None = None
        self.connection: RemoteLadybugConnection | None = None
        try:
            self.database = RemoteLadybugDatabase(
                self.session,
                database_path=database_path,
                allowed_root=allowed_root,
                buffer_pool_size=buffer_pool_size,
                max_num_threads=max_num_threads,
                max_db_size=max_db_size,
            )
            self.database.init_database()
            self.connection = RemoteLadybugConnection(self.session, self.database)
            self.connection.load_extension("JSON")
        except BaseException:
            self.close()
            raise

    def close(self) -> None:
        try:
            if self.connection is not None:
                try:
                    self.connection.close()
                finally:
                    self.connection = None
        finally:
            try:
                if self.database is not None:
                    try:
                        self.database.close()
                    finally:
                        self.database = None
            finally:
                self.session.close()


__all__ = [
    "AliceLadybugProxies",
    "RemoteLadybugConnection",
    "RemoteLadybugDatabase",
]
