"""Alice-owned, fail-closed Ladybug worker for Cognee 1.6.11.

This module is a spawn-safe process entrypoint. It intentionally does not
import Cognee and does not expose the upstream worker's database-init,
migration, WAL-repair, or extension-install operations.
"""

from __future__ import annotations

import os
import re
import stat
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cognee_db_workers.harness import (
    DEFAULT_DISPATCH,
    HandleRegistry,
    HandleResult,
    Request,
    run_worker_loop,
)

from alice.memory_paths import (
    UnsafeMemoryPathError,
    validate_memory_path,
    validate_memory_root,
)

# Compatible with Cognee 1.6.11's Kuzu proxy wire protocol.
# OP_DB_INIT (2) and OP_INSTALL_JSON (20) are deliberately not implemented.
OP_OPEN_DATABASE = 1
OP_DB_CLOSE = 3
OP_OPEN_CONNECTION = 10
OP_CONN_CLOSE = 11
OP_CONN_EXECUTE_FETCH_ALL = 12
OP_LOAD_JSON_EXTENSION = 21

_EXPECTED_LADYBUG_STORAGE_VERSION = 49  # ladybug 0.22.3
_EXPECTED_CATALOG_MAGIC = b"LBUG"
_LOCK_HELD_MARKER = "could not set lock on file"
_LOCK_RETRIES = 4
_LOCK_BACKOFF_SECONDS = 0.1

# Read-only projections bind the exact reviewed graph labels and properties
# without scanning data or issuing any schema/data mutation.
_SCHEMA_PROBES = (
    """
    MATCH (n:Node)
    RETURN n.id, n.name, n.type, n.created_at, n.updated_at, n.properties,
           n.source_ref_keys, n.source_dataset_ids, n.source_run_ids,
           n.source_run_refs
    LIMIT 0
    """,
    """
    MATCH ()-[r:EDGE]->()
    RETURN r.relationship_name, r.created_at, r.updated_at, r.properties,
           r.source_ref_keys, r.source_dataset_ids, r.source_run_ids,
           r.source_run_refs
    LIMIT 0
    """,
    """
    MATCH (m:GraphMetadata)
    RETURN m.key, m.value
    LIMIT 0
    """,
)


class LadybugWorkerError(RuntimeError):
    """A Ladybug worker operation violated Alice's local-store contract."""


@dataclass(slots=True)
class _DatabaseHandle:
    database: Any
    catalog_fd: int


def _existing_database_catalog(database_path: str, allowed_root: str) -> tuple[Path, int]:
    """Pin and validate an existing dataset store before native open.

    The authorized owner directory is supplied by the Alice-side factory; a
    dataset database must be its direct child. No directory or file is created.
    """
    try:
        root = validate_memory_root(allowed_root)
        candidate = Path(database_path)
        if not candidate.is_absolute() or candidate.parent != root:
            raise UnsafeMemoryPathError("Graph path is not a direct child of its owner root.")
        path = validate_memory_path(
            candidate,
            root,
            expected_kind="directory",
            must_exist=True,
        )
        catalog = path / "catalog.kz"
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(catalog, flags)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise LadybugWorkerError("The existing Ladybug catalog is not a regular file.")
            header = os.read(fd, 12)
            if len(header) != 12 or header[:4] != _EXPECTED_CATALOG_MAGIC:
                raise LadybugWorkerError("The existing Ladybug catalog header is invalid.")
            version = struct.unpack("<Q", header[4:12])[0]
            if version != _EXPECTED_LADYBUG_STORAGE_VERSION:
                raise LadybugWorkerError(
                    "The Ladybug store format does not match the pinned runtime."
                )
            return path, fd
        except BaseException:
            os.close(fd)
            raise
    except (OSError, RuntimeError, ValueError) as error:
        if isinstance(error, LadybugWorkerError):
            raise
        raise LadybugWorkerError(
            "The existing Ladybug dataset path could not be validated safely."
        ) from error


def _validate_open_kwargs(kwargs: dict[str, Any]) -> tuple[str, str, dict[str, Any]]:
    expected = {
        "database_path",
        "allowed_root",
        "buffer_pool_size",
        "max_num_threads",
        "max_db_size",
    }
    if set(kwargs) != expected:
        raise LadybugWorkerError("The Ladybug open request has an unexpected argument set.")
    database_path = kwargs["database_path"]
    allowed_root = kwargs["allowed_root"]
    if not isinstance(database_path, str) or not isinstance(allowed_root, str):
        raise LadybugWorkerError("The Ladybug database paths must be strings.")
    numeric = ("buffer_pool_size", "max_num_threads", "max_db_size")
    if any(type(kwargs[name]) is not int or kwargs[name] < 0 for name in numeric):
        raise LadybugWorkerError("The Ladybug resource limits are invalid.")
    open_kwargs = {
        "database_path": database_path,
        "buffer_pool_size": kwargs["buffer_pool_size"],
        "max_num_threads": kwargs["max_num_threads"],
        "max_db_size": kwargs["max_db_size"],
    }
    return database_path, allowed_root, open_kwargs


def _open_database(registry: HandleRegistry, req: Request) -> HandleResult:
    _database_path, _allowed_root, open_kwargs = _validate_open_kwargs(req.kwargs)
    _path, catalog_fd = _existing_database_catalog(
        req.kwargs["database_path"],
        req.kwargs["allowed_root"],
    )
    try:
        import ladybug

        try:
            database = ladybug.Database(**open_kwargs)
        except RuntimeError as error:
            if _LOCK_HELD_MARKER not in str(error).lower():
                raise
            last_error = error
            for attempt in range(_LOCK_RETRIES):
                time.sleep(min(_LOCK_BACKOFF_SECONDS * (2**attempt), 0.5))
                try:
                    database = ladybug.Database(**open_kwargs)
                    break
                except RuntimeError as retry_error:
                    if _LOCK_HELD_MARKER not in str(retry_error).lower():
                        raise
                    last_error = retry_error
            else:
                raise last_error
        return HandleResult(
            value=None,
            handle_id=registry.register(_DatabaseHandle(database, catalog_fd)),
        )
    except BaseException:
        os.close(catalog_fd)
        raise


def _close_database(registry: HandleRegistry, req: Request) -> None:
    handle = registry.pop(req.handle_id)
    if handle is None:
        return
    try:
        handle.database.close()
    finally:
        os.close(handle.catalog_fd)


def _open_connection(registry: HandleRegistry, req: Request) -> HandleResult:
    if len(req.args) != 1 or type(req.args[0]) is not int:
        raise LadybugWorkerError("The Ladybug connection request is invalid.")
    import ladybug

    database_handle = registry.get(req.args[0])
    connection = ladybug.Connection(database_handle.database)
    try:
        _verify_existing_schema(connection)
    except BaseException:
        connection.close()
        raise
    return HandleResult(value=None, handle_id=registry.register(connection))


def _verify_existing_schema(connection: Any) -> None:
    """Bind the reviewed graph schema using read-only projections."""
    for query in _SCHEMA_PROBES:
        result = connection.execute(query)
        try:
            while result.has_next():
                result.get_next()
        finally:
            close = getattr(result, "close", None)
            if callable(close):
                close()


def _close_connection(registry: HandleRegistry, req: Request) -> None:
    connection = registry.pop(req.handle_id)
    if connection is not None:
        connection.close()


def _execute_fetch_all(registry: HandleRegistry, req: Request) -> list[tuple[Any, ...]]:
    if len(req.args) != 2:
        raise LadybugWorkerError("The Ladybug query request is invalid.")
    query, params = req.args
    if not isinstance(query, str) or (params is not None and not isinstance(params, dict)):
        raise LadybugWorkerError("The Ladybug query arguments are invalid.")
    connection = registry.get(req.handle_id)
    result = connection.execute(query) if params is None else connection.execute(query, params)
    rows: list[tuple[Any, ...]] = []
    try:
        while result.has_next():
            raw = result.get_next()
            rows.append(
                tuple(
                    cell.as_py() if callable(getattr(cell, "as_py", None)) else cell
                    for cell in raw
                )
            )
    finally:
        close = getattr(result, "close", None)
        if callable(close):
            close()
    return rows


def _extension_package_root() -> Path:
    """Return Cognee's installed local extension bundle directory."""
    import cognee_db_workers

    package_file = getattr(cognee_db_workers, "__file__", None)
    if not isinstance(package_file, str) or not package_file:
        raise LadybugWorkerError("The local Ladybug extension bundle is unavailable.")
    return Path(package_file).resolve().parent / "ladybug_extensions"


def _bundled_json_extension_path(connection: Any) -> Path:
    """Resolve only the exact local extension ABI requested by Ladybug.

    The deliberately invalid absolute source is Cognee's pinned offline ABI
    probe. It cannot resolve to the remote extension repository; only the
    engine-announced version/platform binary is considered.
    """
    match = None
    try:
        connection.execute("INSTALL JSON FROM '/cognee-nonexistent-extension-repo/';")
    except Exception as error:
        match = re.search(
            r"(v[\d.]+)[/\\]([A-Za-z0-9_]+)[/\\]json[/\\]libjson",
            str(error),
        )
    if match is None:
        raise LadybugWorkerError(
            "Ladybug did not identify a compatible local JSON extension binary."
        )
    version_dir, platform_token = match.groups()
    root = _extension_package_root()
    candidate = root / version_dir / platform_token / "libjson.lbug_extension"
    try:
        root_info = root.lstat()
        resolved_root = root.resolve(strict=True)
        if stat.S_ISLNK(root_info.st_mode) or not stat.S_ISDIR(root_info.st_mode):
            raise LadybugWorkerError("The local extension bundle root is not a real directory.")
        current = root
        relative_parts = (version_dir, platform_token, "libjson.lbug_extension")
        for index, part in enumerate(relative_parts):
            current = current / part
            component_info = current.lstat()
            final = index == len(relative_parts) - 1
            if stat.S_ISLNK(component_info.st_mode):
                raise LadybugWorkerError("A local extension path component is a symlink.")
            if final and not stat.S_ISREG(component_info.st_mode):
                raise LadybugWorkerError("The local extension binary is not a regular file.")
            if not final and not stat.S_ISDIR(component_info.st_mode):
                raise LadybugWorkerError("A local extension path component is not a directory.")
        resolved_candidate = current.resolve(strict=True)
        resolved_candidate.relative_to(resolved_root)
    except LadybugWorkerError:
        raise
    except (OSError, RuntimeError, ValueError):
        raise LadybugWorkerError(
            "The engine-matched local JSON extension binary is missing or unsafe."
        ) from None
    return resolved_candidate


def _load_json_extension(registry: HandleRegistry, req: Request) -> None:
    """Load JSON by name or exact local bundle; never install from a remote."""
    if req.args:
        raise LadybugWorkerError("The JSON extension request must not contain arguments.")
    connection = registry.get(req.handle_id)
    try:
        connection.execute("LOAD EXTENSION JSON;")
        return
    except RuntimeError as error:
        if "not been installed" not in str(error).lower():
            raise
    extension_path = _bundled_json_extension_path(connection)
    escaped_path = str(extension_path).replace("\\", "/").replace("'", "''")
    connection.execute(f"LOAD EXTENSION '{escaped_path}';")


DISPATCH = {
    **DEFAULT_DISPATCH,
    OP_OPEN_DATABASE: _open_database,
    OP_DB_CLOSE: _close_database,
    OP_OPEN_CONNECTION: _open_connection,
    OP_CONN_CLOSE: _close_connection,
    OP_CONN_EXECUTE_FETCH_ALL: _execute_fetch_all,
    OP_LOAD_JSON_EXTENSION: _load_json_extension,
}


def worker_main(req_q, resp_q) -> None:
    """Top-level spawn target; imports no Cognee modules in the child."""
    run_worker_loop(DISPATCH, req_q, resp_q)
