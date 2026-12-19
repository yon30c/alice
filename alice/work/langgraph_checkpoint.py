"""Lifecycle-managed PostgreSQL checkpointer for Alice's LangGraph runs."""

from __future__ import annotations

from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver


class LangGraphCheckpointStore:
    """Own a pool scoped to alice_langgraph; schema setup is an operator migration."""

    def __init__(self, connection_string: str) -> None:
        if not connection_string.strip():
            raise ValueError("A PostgreSQL connection string is required.")
        self._pool = AsyncConnectionPool(
            conninfo=connection_string,
            min_size=1,
            max_size=3,
            kwargs={
                "autocommit": True,
                "prepare_threshold": 0,
                "options": "-c search_path=alice_langgraph",
            },
            open=False,
        )
        self._saver = AsyncPostgresSaver(self._pool)
        self._opened = False

    @property
    def saver(self) -> AsyncPostgresSaver:
        if not self._opened:
            raise RuntimeError("LangGraph checkpoint store is not open.")
        return self._saver

    async def open(self) -> None:
        """Open the pool without creating or altering database objects."""
        if self._opened:
            return
        await self._pool.open(wait=True)
        self._opened = True

    async def close(self) -> None:
        """Close the dedicated checkpoint pool."""
        if not self._opened:
            return
        await self._pool.close()
        self._opened = False
