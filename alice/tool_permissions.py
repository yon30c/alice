"""Runtime permission context for tools invoked by unattended work."""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Iterator
from threading import Lock


_background_work: ContextVar[bool] = ContextVar("alice_background_work", default=False)
_denied_actions: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "alice_background_denied_actions", default=None
)
_approved_action: ContextVar[dict[str, Any] | None] = ContextVar(
    "alice_approved_background_action", default=None
)
_approval_lock = Lock()

# StructuredTool applies Python defaults before calling the tool coroutine.
# Normalize the user's proposal with those defaults, then compare the complete
# argument mapping so a worker cannot smuggle extra, unapproved fields.
_APPROVED_TOOL_DEFAULTS: dict[str, dict[str, Any]] = {
    "create_calendar_event": {"description": "", "location": ""},
    "update_calendar_event": {
        "summary": None, "start": None, "end": None,
        "description": None, "location": None,
    },
    "delete_calendar_event": {"confirmed": False},
    "create_nextcloud_task": {"due": None, "description": "", "priority": 5},
    "update_nextcloud_task": {
        "summary": None, "due": None, "description": None, "priority": None,
    },
    "delete_nextcloud_task": {"confirmed": False},
    "upload_nextcloud_text_file": {"overwrite": False},
    "move_nextcloud_file": {"overwrite": False},
    "delete_nextcloud_file": {"confirmed": False},
}


@contextmanager
def background_work_scope(
    approved_action: dict[str, Any] | None = None,
) -> Iterator[None]:
    """Mark a worker task as unattended and optionally grant one exact approved action."""
    background_token: Token[bool] = _background_work.set(True)
    actions: list[dict[str, Any]] = []
    actions_token: Token[list[dict[str, Any]] | None] = _denied_actions.set(actions)
    approval_state = (
        {"action": approved_action, "used": False}
        if approved_action is not None else None
    )
    approval_token: Token[dict[str, Any] | None] = _approved_action.set(approval_state)
    try:
        yield
    finally:
        _approved_action.reset(approval_token)
        _denied_actions.reset(actions_token)
        _background_work.reset(background_token)


def is_background_work() -> bool:
    return _background_work.get()


def deny_background_write(
    tool_name: str,
    arguments: dict[str, Any] | None = None,
    *,
    allow_write_tools: bool = False,
) -> dict[str, Any] | None:
    """Record and reject a side-effecting tool call made by unattended work."""
    if not is_background_work() or allow_write_tools:
        return None
    approval_state = _approved_action.get()
    if approval_state is not None:
        expected = approval_state.get("action")
        if isinstance(expected, dict) and expected.get("tool") == tool_name:
            expected_arguments = expected.get("arguments")
            actual_arguments = arguments or {}
            normalized_expected = (
                {**_APPROVED_TOOL_DEFAULTS.get(tool_name, {}), **expected_arguments}
                if isinstance(expected_arguments, dict)
                else None
            )
            if (
                isinstance(normalized_expected, dict)
                and actual_arguments == normalized_expected
            ):
                with _approval_lock:
                    if not approval_state.get("used"):
                        approval_state["used"] = True
                        return None
    actions = _denied_actions.get()
    if actions is not None:
        actions.append(
            {
                "tool": tool_name,
                "arguments": arguments or {},
            }
        )
    return {
        "status": "confirmation_required",
        "message": (
            "This side-effecting action was not executed because unattended work "
            "is restricted to read-only tools. Ask the user to confirm it in chat."
        ),
    }


def current_approved_background_write() -> dict[str, Any] | None:
    """Return the one action approved for this worker, if it has not been consumed."""
    state = _approved_action.get()
    if state is None or state.get("used"):
        return None
    action = state.get("action")
    return action if isinstance(action, dict) else None


def take_denied_background_writes() -> list[dict[str, Any]]:
    """Consume blocked action proposals after one model generation."""
    actions = _denied_actions.get()
    if actions is None or not actions:
        return []
    result = list(actions)
    actions.clear()
    return result
