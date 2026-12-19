"""Request-scoped durable workspace tools for LangGraph workers."""

from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID

from langchain_core.tools import StructuredTool

from alice.tool_trace import track_tool

MAX_WORKSPACE_FILE_BYTES = 1_048_576
MAX_WORKSPACE_LIST_ENTRIES = 200


def _write_workspace_file_atomic(target: Path, content: str, *, overwrite: bool) -> None:
    """Publish a complete file atomically so a hard process exit cannot leave a partial artifact."""
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary_path = temporary.name
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        if overwrite:
            os.replace(temporary_path, target)
            temporary_path = None
        else:
            # A hard link publishes the fully-written inode without replacing
            # a file another worker may have created in the meantime.
            os.link(temporary_path, target)
    finally:
        if temporary_path is not None:
            try:
                os.unlink(temporary_path)
            except FileNotFoundError:
                pass


def build_workspace_tools(workspace_id: UUID) -> list[StructuredTool]:
    """Create a private workspace scoped to one persisted Alice Work request."""
    root = (Path.home() / ".local" / "share" / "alice" / "workspaces" / str(workspace_id)).resolve()
    root.mkdir(parents=True, exist_ok=True)

    def resolve_path(relative_path: str) -> Path:
        candidate_text = relative_path.strip()
        if not candidate_text:
            candidate_text = "."
        candidate = Path(candidate_text)
        if candidate.is_absolute():
            raise ValueError("Workspace paths must be relative.")
        resolved = (root / candidate).resolve()
        try:
            resolved.relative_to(root)
        except ValueError as error:
            raise ValueError("Workspace path escapes this work request.") from error
        return resolved

    async def list_workspace_files(path: str = ".") -> dict[str, Any]:
        """List files and directories inside this work request's private workspace."""
        try:
            directory = resolve_path(path)
            if not directory.is_dir():
                return {"status": "error", "message": "Workspace directory does not exist."}
            entries = []
            for item in sorted(directory.rglob("*")):
                resolved = item.resolve()
                try:
                    resolved.relative_to(root)
                except ValueError:
                    continue
                if len(entries) >= MAX_WORKSPACE_LIST_ENTRIES:
                    break
                entries.append({
                    "path": resolved.relative_to(root).as_posix(),
                    "type": "directory" if resolved.is_dir() else "file",
                    "size": resolved.stat().st_size if resolved.is_file() else 0,
                })
            return {"status": "success", "root": str(root), "entries": entries, "truncated": len(entries) >= MAX_WORKSPACE_LIST_ENTRIES}
        except (OSError, ValueError) as error:
            return {"status": "error", "message": str(error)}

    async def read_workspace_file(path: str) -> dict[str, Any]:
        """Read UTF-8 text from a relative path in this work request's workspace."""
        try:
            target = resolve_path(path)
            if not target.is_file():
                return {"status": "error", "message": "Workspace file does not exist."}
            size = target.stat().st_size
            if size > MAX_WORKSPACE_FILE_BYTES:
                return {"status": "error", "message": "Workspace file exceeds the 1 MiB read limit."}
            content = await asyncio.to_thread(target.read_text, encoding="utf-8")
            return {
                "status": "success",
                "path": target.relative_to(root).as_posix(),
                "size": size,
                "content": content,
            }
        except (OSError, UnicodeError, ValueError) as error:
            return {"status": "error", "message": str(error)}

    async def write_workspace_file(path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
        """Write a UTF-8 text artifact inside this work request's private workspace."""
        if len(content.encode("utf-8")) > MAX_WORKSPACE_FILE_BYTES:
            return {"status": "error", "message": "Workspace writes are limited to 1 MiB per file."}
        try:
            target = resolve_path(path)
            if target.exists() and not overwrite:
                existing = await asyncio.to_thread(target.read_text, encoding="utf-8")
                if existing == content:
                    return {
                        "status": "success",
                        "path": target.relative_to(root).as_posix(),
                        "size": target.stat().st_size,
                        "workspace": str(root),
                        "idempotent_replay": True,
                    }
                return {"status": "error", "message": "File already exists with different content; set overwrite=true to replace it."}
            await asyncio.to_thread(target.parent.mkdir, parents=True, exist_ok=True)
            # Re-resolve after creating parent directories to reject symlink escapes.
            target = resolve_path(path)
            if target.exists() and not overwrite:
                existing = await asyncio.to_thread(target.read_text, encoding="utf-8")
                if existing == content:
                    return {
                        "status": "success",
                        "path": target.relative_to(root).as_posix(),
                        "size": target.stat().st_size,
                        "workspace": str(root),
                        "idempotent_replay": True,
                    }
                return {"status": "error", "message": "File already exists with different content; set overwrite=true to replace it."}
            try:
                await asyncio.to_thread(
                    _write_workspace_file_atomic,
                    target,
                    content,
                    overwrite=overwrite,
                )
            except FileExistsError:
                # Another retry may have published the same complete artifact
                # after our initial existence check.
                existing = await asyncio.to_thread(target.read_text, encoding="utf-8")
                if not overwrite and existing == content:
                    return {
                        "status": "success",
                        "path": target.relative_to(root).as_posix(),
                        "size": target.stat().st_size,
                        "workspace": str(root),
                        "idempotent_replay": True,
                    }
                return {
                    "status": "error",
                    "message": "File already exists with different content; set overwrite=true to replace it.",
                }
            return {
                "status": "success",
                "path": target.relative_to(root).as_posix(),
                "size": target.stat().st_size,
                "workspace": str(root),
            }
        except (OSError, UnicodeError, ValueError) as error:
            return {"status": "error", "message": str(error)}

    async def copy_workspace_file(
        source_path: str, destination_path: str, overwrite: bool = False
    ) -> dict[str, Any]:
        """Copy a UTF-8 text file to another relative path in this request's workspace."""
        try:
            source = resolve_path(source_path)
            destination = resolve_path(destination_path)
            if not source.is_file():
                return {"status": "error", "message": "Source workspace file does not exist."}
            size = source.stat().st_size
            if size > MAX_WORKSPACE_FILE_BYTES:
                return {"status": "error", "message": "Workspace copies are limited to 1 MiB per file."}
            content = await asyncio.to_thread(source.read_text, encoding="utf-8")
            await asyncio.to_thread(destination.parent.mkdir, parents=True, exist_ok=True)
            destination = resolve_path(destination_path)
            if destination.exists() and not overwrite:
                existing = await asyncio.to_thread(destination.read_text, encoding="utf-8")
                if existing == content:
                    return {
                        "status": "success",
                        "path": destination.relative_to(root).as_posix(),
                        "size": size,
                        "workspace": str(root),
                        "idempotent_replay": True,
                    }
                return {"status": "error", "message": "Destination exists with different content; set overwrite=true to replace it."}
            await asyncio.to_thread(
                _write_workspace_file_atomic,
                destination,
                content,
                overwrite=overwrite,
            )
            return {
                "status": "success",
                "path": destination.relative_to(root).as_posix(),
                "size": size,
                "workspace": str(root),
                "source_path": source.relative_to(root).as_posix(),
            }
        except (OSError, UnicodeError, ValueError) as error:
            return {"status": "error", "message": str(error)}

    functions = (
        list_workspace_files,
        read_workspace_file,
        write_workspace_file,
        copy_workspace_file,
    )
    return [
        StructuredTool.from_function(
            coroutine=track_tool(function),
            name=function.__name__,
            description=function.__doc__ or function.__name__,
        )
        for function in functions
    ]
