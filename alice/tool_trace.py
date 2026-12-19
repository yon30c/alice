"""Per-turn tool tracing with privacy-safe calendar query diagnostics."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from typing import Any

_tool_trace: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "alice_tool_trace",
    default=None,
)
_tool_cache: ContextVar[dict[str, dict[str, int]] | None] = ContextVar(
    "alice_tool_cache",
    default=None,
)

_MUTATING_CALENDAR_TOOLS = frozenset(
    {
        "create_calendar_event",
        "update_calendar_event",
        "cancel_calendar_event",
        "delete_calendar_event",
        "create_nextcloud_task",
        "update_nextcloud_task",
        "cancel_nextcloud_task",
        "complete_nextcloud_task",
        "delete_nextcloud_task",
    }
)


def _argument_fingerprint(args: tuple[Any, ...], kwargs: dict[str, Any]) -> str:
    payload = json.dumps(
        {"args": args, "kwargs": kwargs},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def track_tool(function: Callable[..., Any]) -> Callable[..., Any]:
    """Record safe tool diagnostics without storing arguments or private results."""

    @wraps(function)
    async def wrapped(*args: Any, **kwargs: Any) -> Any:
        name = function.__name__
        trace = _tool_trace.get()
        cache = _tool_cache.get()
        entry: dict[str, Any] | None = None
        if trace is not None:
            entry = {"name": name, "duration_ms": 0, "status": "running"}
            trace.append(entry)

        if name in _MUTATING_CALENDAR_TOOLS and cache is not None:
            # A mutation makes an earlier calendar/task read potentially stale.
            cache.clear()

        fingerprint: str | None = None
        if name in {"list_calendar_events", "list_nextcloud_tasks"}:
            fingerprint = _argument_fingerprint(args, kwargs)
            if name == "list_calendar_events":
                start = kwargs.get("start", args[0] if len(args) > 0 else None)
                end = kwargs.get("end", args[1] if len(args) > 1 else None)
                if entry is not None:
                    entry.update(
                        argument_fingerprint=fingerprint,
                        range_start=str(start) if start is not None else None,
                        range_end=str(end) if end is not None else None,
                    )
            previous = cache.get(fingerprint) if cache is not None else None
            if previous is not None:
                if entry is not None:
                    entry.update(
                        status="cache_hit",
                        duration_ms=0,
                        duplicate=True,
                        result_count=previous["result_count"],
                        result_bytes=previous["result_bytes"],
                    )
                tool_label = (
                    "list_calendar_events"
                    if name == "list_calendar_events"
                    else "list_nextcloud_tasks"
                )
                return {
                    "status": "already_queried",
                    "message": (
                        f"This exact {tool_label} query was already run in this turn. "
                        "Use its previous result; do not repeat the read."
                    ),
                }

        started = perf_counter()
        try:
            result = await function(*args, **kwargs)
            if name in {"list_calendar_events", "list_nextcloud_tasks"} and fingerprint is not None:
                result_count = (
                    int(result.get("count", 0))
                    if isinstance(result, dict) and result.get("status") == "success"
                    else 0
                )
                result_bytes = len(
                    json.dumps(result, ensure_ascii=False, default=str).encode("utf-8")
                )
                if entry is not None:
                    entry.update(
                        duplicate=False,
                        result_count=result_count,
                        result_bytes=result_bytes,
                    )
                if cache is not None and isinstance(result, dict) and result.get("status") == "success":
                    cache[fingerprint] = {
                        "result_count": result_count,
                        "result_bytes": result_bytes,
                    }
            result_status = (
                result.get("status")
                if isinstance(result, dict)
                else None
            )
            failed_statuses = {
                "error", "unavailable", "confirmation_required",
                "failed", "blocked",
            }
            if entry is not None:
                entry["status"] = (
                    "error" if result_status in failed_statuses else "success"
                )
                if result_status in failed_statuses:
                    entry["error_type"] = str(result_status)
                if (
                    result_status == "success"
                    and name in {"write_workspace_file", "copy_workspace_file", "read_workspace_file"}
                    and isinstance(result, dict)
                    and isinstance(result.get("path"), str)
                ):
                    entry["workspace_path"] = result["path"]
                    if isinstance(result.get("workspace"), str):
                        entry["workspace_root"] = result["workspace"]
            return result
        except Exception as error:
            if entry is not None:
                entry["status"] = "error"
                entry["error_type"] = type(error).__name__
            raise
        finally:
            if entry is not None:
                entry["duration_ms"] = round((perf_counter() - started) * 1000)

    return wrapped


def start_tool_trace() -> tuple[list[dict[str, Any]], Any]:
    """Start collecting tool calls and exact calendar reads in this async turn."""
    trace: list[dict[str, Any]] = []
    trace_token = _tool_trace.set(trace)
    cache_token = _tool_cache.set({})
    return trace, (trace_token, cache_token)


def stop_tool_trace(token: Any) -> None:
    """Restore the previous trace and per-turn cache contexts."""
    trace_token, cache_token = token
    _tool_cache.reset(cache_token)
    _tool_trace.reset(trace_token)
