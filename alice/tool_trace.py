"""Minimal per-turn timing for agent tool executions."""

from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from typing import Any

_tool_trace: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "alice_tool_trace",
    default=None,
)


def track_tool(function: Callable[..., Any]) -> Callable[..., Any]:
    """Record a tool's name and elapsed time without capturing its arguments or result."""

    @wraps(function)
    async def wrapped(*args: Any, **kwargs: Any) -> Any:
        trace = _tool_trace.get()
        entry: dict[str, Any] | None = None
        if trace is not None:
            entry = {"name": function.__name__, "duration_ms": 0}
            trace.append(entry)
        started = perf_counter()
        try:
            return await function(*args, **kwargs)
        finally:
            if entry is not None:
                entry["duration_ms"] = round((perf_counter() - started) * 1000)

    return wrapped


def start_tool_trace() -> tuple[list[dict[str, Any]], Any]:
    """Start collecting tool calls in the current async context."""
    trace: list[dict[str, Any]] = []
    return trace, _tool_trace.set(trace)


def stop_tool_trace(token: Any) -> None:
    """Restore the previous trace context."""
    _tool_trace.reset(token)
