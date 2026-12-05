"""Alice-owned, fail-closed LanceDB worker for Cognee 1.6.11 / LanceDB 0.39.0.

The worker exposes existing-store operations only. Table/database provisioning
and destructive table operations are intentionally absent from its dispatch.
"""

from __future__ import annotations

import asyncio
import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cognee_db_workers.harness import (
    DEFAULT_DISPATCH,
    HandleRegistry,
    Request,
    run_worker_loop,
)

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

from alice.memory_paths import (
    UnsafeMemoryPathError,
    validate_memory_path,
    validate_memory_root,
)

_CONNECTION_HANDLE = 0
OP_CLOSE_CONNECTION = 101  # Alice-only lifecycle opcode; not an upstream table operation.
_DATASET_NAME = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.lance\.db$"
)
_TABLE_NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}$")
_MAX_BUILDER_STEPS = 16


class LanceDBWorkerError(RuntimeError):
    """A LanceDB worker request violated Alice's local-store contract."""


class LanceDBStoreNotFoundError(LanceDBWorkerError):
    """The authorized LanceDB store is missing or has not been provisioned."""


@dataclass(slots=True)
class _ConnectionHandle:
    connection: Any
    directory_fd: int
    directory_identity: tuple[int, int]
    database_path: Path


def _validate_store_path(
    database_path: str, allowed_root: str
) -> tuple[Path, int, tuple[int, int]]:
    """Pin an existing per-dataset local store; never create its directory."""
    try:
        root = validate_memory_root(allowed_root)
        candidate = Path(database_path)
        if (
            not candidate.is_absolute()
            or candidate.parent != root
            or not _DATASET_NAME.fullmatch(candidate.name)
        ):
            raise UnsafeMemoryPathError(
                "The LanceDB path must be a UUID-named direct child of its owner root."
            )
        path = validate_memory_path(
            candidate,
            root,
            expected_kind="directory",
            must_exist=True,
        )
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_DIRECTORY", 0)
        flags |= getattr(os, "O_NOFOLLOW", 0)
        directory_fd = os.open(path, flags)
        try:
            info = os.fstat(directory_fd)
            if not stat.S_ISDIR(info.st_mode):
                raise LanceDBStoreNotFoundError("The existing LanceDB store is not a directory.")
            # An empty directory is not accepted as a provisioned LanceDB store:
            # connect_async/native initialization must never turn it into one.
            with os.scandir(directory_fd) as entries:
                children = list(entries)
            if not children:
                raise LanceDBStoreNotFoundError(
                    "The LanceDB store directory is empty and has not been provisioned."
                )
            if any(entry.is_symlink() for entry in children):
                raise LanceDBWorkerError("A LanceDB store entry is a symbolic link.")
            if not any(entry.is_dir(follow_symlinks=False) for entry in children):
                raise LanceDBStoreNotFoundError(
                    "The LanceDB store contains no provisioned table directory."
                )
            identity = (info.st_dev, info.st_ino)
            return path, directory_fd, identity
        except BaseException:
            os.close(directory_fd)
            raise
    except (OSError, RuntimeError, ValueError) as error:
        if isinstance(error, LanceDBWorkerError):
            raise
        raise LanceDBStoreNotFoundError(
            "The existing LanceDB dataset path could not be validated safely."
        ) from error


def _verify_store_identity(handle: _ConnectionHandle) -> None:
    try:
        root = validate_memory_root(handle.database_path.parent)
        if root != handle.database_path.parent:
            raise UnsafeMemoryPathError("The owner root changed.")
        current = handle.database_path.lstat()
        pinned = os.fstat(handle.directory_fd)
    except (OSError, RuntimeError, ValueError):
        raise LanceDBWorkerError("The LanceDB store path changed while it was open.") from None
    if (
        stat.S_ISLNK(current.st_mode)
        or not stat.S_ISDIR(current.st_mode)
        or (current.st_dev, current.st_ino) != handle.directory_identity
        or (pinned.st_dev, pinned.st_ino) != handle.directory_identity
    ):
        raise LanceDBWorkerError("The LanceDB store path changed while it was open.")


def _validate_connect_request(req: Request) -> tuple[str, str]:
    if req.args or req.handle_id is not None:
        raise LanceDBWorkerError("The LanceDB connect request has an invalid shape.")
    if set(req.kwargs) != {"database_path", "allowed_root", "api_key"}:
        raise LanceDBWorkerError("The LanceDB connect request has unexpected arguments.")
    database_path = req.kwargs["database_path"]
    allowed_root = req.kwargs["allowed_root"]
    if not isinstance(database_path, str) or not isinstance(allowed_root, str):
        raise LanceDBWorkerError("The LanceDB paths must be strings.")
    if req.kwargs["api_key"] is not None:
        raise LanceDBWorkerError("Remote LanceDB credentials are not accepted by Alice's worker.")
    return database_path, allowed_root


async def _op_connect(registry: HandleRegistry, req: Request) -> None:
    database_path, allowed_root = _validate_connect_request(req)
    path, directory_fd, identity = _validate_store_path(database_path, allowed_root)
    try:
        try:
            registry.get(_CONNECTION_HANDLE)
        except KeyError:
            pass
        else:
            raise LanceDBWorkerError("The LanceDB worker already owns an open connection.")

        import lancedb

        connection = await lancedb.connect_async(str(path), api_key=None)
        handle = _ConnectionHandle(connection, directory_fd, identity, path)
        _verify_store_identity(handle)
        registry.register_at(_CONNECTION_HANDLE, handle)
    except BaseException:
        if "connection" in locals():
            try:
                connection.close()
            except Exception:
                pass
        os.close(directory_fd)
        raise


def _connection(registry: HandleRegistry) -> Any:
    handle = registry.get(_CONNECTION_HANDLE)
    _verify_store_identity(handle)
    return handle.connection


async def _op_close_connection(registry: HandleRegistry, req: Request) -> None:
    if req.args or req.kwargs or req.handle_id is not None:
        raise LanceDBWorkerError("The LanceDB close request is invalid.")
    handle = registry.pop(_CONNECTION_HANDLE)
    if handle is None:
        return
    try:
        handle.connection.close()
    finally:
        os.close(handle.directory_fd)


async def _op_table_names(registry: HandleRegistry, req: Request) -> list[str]:
    if req.args or req.kwargs or req.handle_id is not None:
        raise LanceDBWorkerError("The LanceDB table-list request is invalid.")
    return list(await _connection(registry).table_names())


def _validate_table_name(name: Any) -> str:
    if not isinstance(name, str) or not _TABLE_NAME.fullmatch(name):
        raise LanceDBWorkerError("The LanceDB table name is invalid.")
    return name


async def _op_open_table(registry: HandleRegistry, req: Request):
    if len(req.args) != 1 or req.kwargs or req.handle_id is not None:
        raise LanceDBWorkerError("The LanceDB open-table request is invalid.")
    name = _validate_table_name(req.args[0])
    connection = _connection(registry)
    if name not in await connection.table_names():
        raise LanceDBStoreNotFoundError(f"The provisioned LanceDB collection '{name}' is missing.")
    table = await connection.open_table(name)
    return _new_table_handle(registry, table)


def _new_table_handle(registry: HandleRegistry, table: Any):
    from cognee_db_workers.harness import HandleResult

    return HandleResult(value=None, handle_id=registry.register(table))


def _table(registry: HandleRegistry, req: Request) -> Any:
    if req.handle_id is None:
        raise LanceDBWorkerError("A LanceDB table handle is required.")
    return registry.get(req.handle_id)


def _op_release_table(registry: HandleRegistry, req: Request) -> None:
    if req.args or req.kwargs:
        raise LanceDBWorkerError("The LanceDB table-release request is invalid.")
    table = registry.pop(req.handle_id) if req.handle_id is not None else None
    if table is not None:
        close = getattr(table, "close", None)
        if callable(close):
            close()


async def _op_count_rows(registry: HandleRegistry, req: Request) -> int:
    if req.args or req.kwargs:
        raise LanceDBWorkerError("The LanceDB count request is invalid.")
    return int(await _table(registry, req).count_rows())


async def _op_to_arrow(registry: HandleRegistry, req: Request) -> bytes:
    if req.args or req.kwargs:
        raise LanceDBWorkerError("The LanceDB Arrow request is invalid.")
    import pyarrow as pa

    arrow = await _table(registry, req).to_arrow()
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, arrow.schema) as writer:
        writer.write_table(arrow)
    return sink.getvalue().to_pybytes()


async def _op_schema(registry: HandleRegistry, req: Request) -> bytes:
    if req.args or req.kwargs:
        raise LanceDBWorkerError("The LanceDB schema request is invalid.")
    schema = await _table(registry, req).schema()
    return schema.serialize().to_pybytes()


async def _op_add(registry: HandleRegistry, req: Request) -> None:
    if len(req.args) != 1 or req.kwargs:
        raise LanceDBWorkerError("The LanceDB add request is invalid.")
    await _table(registry, req).add(req.args[0])


async def _op_delete(registry: HandleRegistry, req: Request) -> None:
    if len(req.args) != 1 or req.kwargs or not isinstance(req.args[0], str):
        raise LanceDBWorkerError("The LanceDB delete request is invalid.")
    await _table(registry, req).delete(req.args[0])


def _apply_chain(builder: Any, steps: Any, allowed: frozenset[str]) -> Any:
    if not isinstance(steps, list) or len(steps) > _MAX_BUILDER_STEPS:
        raise LanceDBWorkerError("The LanceDB query builder chain is invalid.")
    for step in steps:
        if not isinstance(step, (tuple, list)) or len(step) != 3:
            raise LanceDBWorkerError("A LanceDB query builder step is malformed.")
        name, args, kwargs = step
        if (
            name not in allowed
            or not isinstance(args, (tuple, list))
            or not isinstance(kwargs, dict)
        ):
            raise LanceDBWorkerError("A LanceDB query builder method is not allowlisted.")
        builder = getattr(builder, name)(*args, **kwargs)
    return builder


async def _run_builder(
    table: Any,
    root_args: Any,
    steps: Any,
    terminal_name: str,
    terminal_args: Any,
    terminal_kwargs: Any,
    *,
    root_method: str,
    allowed_steps: frozenset[str],
    allowed_terminal: frozenset[str],
):
    if terminal_name not in allowed_terminal:
        raise LanceDBWorkerError("The LanceDB query terminal is not allowlisted.")
    if not isinstance(root_args, (tuple, list)):
        raise LanceDBWorkerError("The LanceDB query root arguments are invalid.")
    if not isinstance(terminal_args, (tuple, list)) or not isinstance(terminal_kwargs, dict):
        raise LanceDBWorkerError("The LanceDB query terminal arguments are invalid.")
    builder = getattr(table, root_method)(*root_args)
    builder = _apply_chain(builder, steps, allowed_steps)
    result = getattr(builder, terminal_name)(*terminal_args, **terminal_kwargs)
    if asyncio.iscoroutine(result) or hasattr(result, "__await__"):
        return await result
    return result


async def _op_query_execute(registry: HandleRegistry, req: Request):
    if len(req.args) != 5 or req.kwargs:
        raise LanceDBWorkerError("The LanceDB query request is invalid.")
    root_args, steps, terminal_name, terminal_args, terminal_kwargs = req.args
    return await _run_builder(
        _table(registry, req), root_args, steps, terminal_name, terminal_args, terminal_kwargs,
        root_method="query",
        allowed_steps=frozenset({"where", "select", "limit"}),
        allowed_terminal=frozenset({"to_list"}),
    )


async def _op_vector_search_execute(registry: HandleRegistry, req: Request):
    if len(req.args) != 5 or req.kwargs:
        raise LanceDBWorkerError("The LanceDB vector-search request is invalid.")
    root_args, steps, terminal_name, terminal_args, terminal_kwargs = req.args
    return await _run_builder(
        _table(registry, req), root_args, steps, terminal_name, terminal_args, terminal_kwargs,
        root_method="vector_search",
        allowed_steps=frozenset(
            {"bypass_vector_index", "distance_type", "where", "select", "limit"}
        ),
        allowed_terminal=frozenset({"to_list"}),
    )


async def _op_merge_insert_execute(registry: HandleRegistry, req: Request):
    if len(req.args) != 5 or req.kwargs:
        raise LanceDBWorkerError("The LanceDB merge-insert request is invalid.")
    root_args, steps, terminal_name, terminal_args, terminal_kwargs = req.args
    result = await _run_builder(
        _table(registry, req), root_args, steps, terminal_name, terminal_args, terminal_kwargs,
        root_method="merge_insert",
        allowed_steps=frozenset({"when_matched_update_all", "when_not_matched_insert_all"}),
        allowed_terminal=frozenset({"execute"}),
    )
    if result is None:
        return None
    return {
        "num_inserted_rows": getattr(result, "num_inserted_rows", None),
        "num_updated_rows": getattr(result, "num_updated_rows", None),
        "num_deleted_rows": getattr(result, "num_deleted_rows", None),
    }


DISPATCH = {
    **DEFAULT_DISPATCH,
    OP_CONNECT: _op_connect,
    OP_CLOSE_CONNECTION: _op_close_connection,
    OP_TABLE_NAMES: _op_table_names,
    OP_OPEN_TABLE: _op_open_table,
    OP_TABLE_RELEASE: _op_release_table,
    OP_TABLE_COUNT_ROWS: _op_count_rows,
    OP_TABLE_TO_ARROW: _op_to_arrow,
    OP_TABLE_SCHEMA: _op_schema,
    OP_TABLE_ADD: _op_add,
    OP_TABLE_DELETE: _op_delete,
    OP_TABLE_QUERY_EXECUTE: _op_query_execute,
    OP_TABLE_VECTOR_SEARCH_EXECUTE: _op_vector_search_execute,
    OP_TABLE_MERGE_INSERT_EXECUTE: _op_merge_insert_execute,
}


def worker_main(req_q, resp_q) -> None:
    """Top-level spawn target; no Cognee adapter or upstream worker is imported."""
    run_worker_loop(DISPATCH, req_q, resp_q)
