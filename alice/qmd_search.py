"""Bounded local document search and retrieval through the QMD CLI."""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

DEFAULT_TIMEOUT_SECONDS = 20
MAX_SEARCH_RESULTS = 10
MAX_SEARCH_OUTPUT_BYTES = 256 * 1024
MAX_SNIPPET_CHARS = 1200
MAX_DOCUMENT_LINES = 120
MAX_DOCUMENT_CHARS = 12_000

_DOC_ID = re.compile(r"^#[a-fA-F0-9]{6,64}$")
_QMD_URI = re.compile(r"^qmd://[A-Za-z0-9_-]+/[A-Za-z0-9._/-]+$")


def _qmd_binary() -> str:
    return os.getenv("ALICE_QMD_BIN", "qmd").strip() or "qmd"


def _valid_document_ref(value: str) -> bool:
    if _DOC_ID.fullmatch(value):
        return True
    if not _QMD_URI.fullmatch(value):
        return False
    path = value.split("/", 3)[-1]
    return all(part not in {".", ".."} for part in path.split("/"))


async def _run_qmd(*args: str) -> tuple[int, str, str]:
    try:
        process = await asyncio.create_subprocess_exec(
            _qmd_binary(),
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except FileNotFoundError:
        raise RuntimeError(
            "QMD is not installed or ALICE_QMD_BIN does not point to its executable. "
            "Install it with: npm install -g @tobilu/qmd"
        ) from None

    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(), timeout=DEFAULT_TIMEOUT_SECONDS
        )
    except TimeoutError:
        process.kill()
        await process.communicate()
        raise RuntimeError("QMD exceeded its 20-second execution limit.") from None

    if len(stdout) > MAX_SEARCH_OUTPUT_BYTES:
        raise RuntimeError("QMD returned too much data; narrow the search and try again.")
    return (
        int(process.returncode or 0),
        stdout.decode("utf-8", errors="replace"),
        stderr.decode("utf-8", errors="replace")[:2000],
    )


def _search_rows(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("results", payload.get("documents", payload.get("items", [])))
    else:
        rows = []
    if not isinstance(rows, list):
        return []
    return [row for row in rows if isinstance(row, dict)]


async def search_local_documents(query: str, limit: int = 5, collection: str = "") -> dict:
    """Search configured QMD collections using local BM25 keyword search."""
    query = query.strip()
    if not query:
        return {"success": False, "message": "Search query cannot be empty."}
    if len(query) > 500:
        return {"success": False, "message": "Search query is limited to 500 characters."}
    limit = max(1, min(int(limit), MAX_SEARCH_RESULTS))
    args = ["search", query, "--format", "json", "-n", str(limit)]
    if collection:
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", collection):
            return {"success": False, "message": "Invalid QMD collection name."}
        args.extend(["-c", collection])

    try:
        returncode, stdout, stderr = await _run_qmd(*args)
        if returncode:
            return {
                "success": False,
                "message": stderr.strip() or "QMD search failed.",
            }
        try:
            rows = _search_rows(json.loads(stdout))
        except json.JSONDecodeError:
            return {"success": False, "message": "QMD returned invalid JSON output."}

        results = []
        for row in rows[:limit]:
            results.append(
                {
                    "docid": str(row.get("docid", ""))[:80],
                    "file": str(row.get("file", row.get("path", "")))[:500],
                    "title": str(row.get("title", ""))[:300],
                    "score": row.get("score"),
                    "line": row.get("line"),
                    "snippet": str(row.get("snippet", row.get("text", "")))[:MAX_SNIPPET_CHARS],
                }
            )
        return {
            "success": True,
            "count": len(results),
            "results": results,
            "note": "Snippets are leads. Retrieve the matching document before relying on its details.",
        }
    except (RuntimeError, OSError, ValueError) as exc:
        return {"success": False, "message": str(exc)}


async def read_local_document(
    document_ref: str, from_line: int = 1, max_lines: int = 80
) -> dict:
    """Retrieve a bounded line range from a QMD docid or qmd:// URI."""
    document_ref = document_ref.strip()
    if not _valid_document_ref(document_ref):
        return {
            "success": False,
            "message": "Use a QMD docid (#abc123) or qmd:// collection URI returned by search.",
        }
    if not 1 <= int(from_line) <= 1_000_000:
        return {"success": False, "message": "from_line must be between 1 and 1000000."}
    max_lines = max(1, min(int(max_lines), MAX_DOCUMENT_LINES))

    try:
        returncode, stdout, stderr = await _run_qmd(
            "get", document_ref, "--from", str(int(from_line)), "-l", str(max_lines)
        )
        if returncode:
            return {
                "success": False,
                "message": stderr.strip() or "QMD could not retrieve that document.",
            }
        content = stdout[:MAX_DOCUMENT_CHARS]
        return {
            "success": True,
            "document_ref": document_ref,
            "from_line": int(from_line),
            "max_lines": max_lines,
            "content": content,
            "truncated": len(stdout) > MAX_DOCUMENT_CHARS,
        }
    except (RuntimeError, OSError, ValueError) as exc:
        return {"success": False, "message": str(exc)}


__all__ = ["search_local_documents", "read_local_document"]
