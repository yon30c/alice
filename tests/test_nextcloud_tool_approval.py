from __future__ import annotations

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace

from alice.nextcloud import build_nextcloud_tools
from alice.nextcloud_files import build_nextcloud_file_tools
from alice.tool_permissions import background_work_scope


class CalendarService:
    def __init__(self):
        self.calls = []
        self.config = SimpleNamespace(default_calendar_name="Personal")

    def create_event(self, *args):
        self.calls.append(("create_event", args))
        return {"status": "created"}

    def update_event(self, *args):
        self.calls.append(("update_event", args))
        return {"status": "updated"}

    def create_task(self, *args):
        self.calls.append(("create_task", args))
        return {"status": "created"}


class FilesService:
    def __init__(self):
        self.calls = []

    def create_folder(self, *args):
        self.calls.append(("create_folder", args))
        return {"status": "created"}

    def upload_file(self, *args):
        self.calls.append(("upload_file", args))
        return {"status": "uploaded"}

    def move_file(self, *args):
        self.calls.append(("move_file", args))
        return {"status": "moved"}


def _tool(tools, name):
    return next(tool for tool in tools if tool.name == name)


def test_calendar_mutation_requires_exact_approved_arguments():
    async def scenario():
        service = CalendarService()
        tools = build_nextcloud_tools(lambda: service, allow_write_tools=False)
        approved = {
            "tool": "create_calendar_event",
            "arguments": {
                "summary": "Reunión aprobada",
                "start": "2026-12-20T10:00:00-04:00",
                "end": "2026-12-20T10:30:00-04:00",
            },
        }
        args = {
            "summary": "Reunión distinta",
            "start": "2026-12-20T10:00:00-04:00",
            "end": "2026-12-20T10:30:00-04:00",
        }
        with background_work_scope(approved_action=approved):
            result = await _tool(tools, "create_calendar_event").ainvoke(args)
        assert result["status"] == "confirmation_required"
        assert service.calls == []

        # Matching the approved required fields is not enough: an extra
        # non-default location is also a change to the approved action.
        args["summary"] = "Reunión aprobada"
        args["location"] = "Otra ubicación"
        with background_work_scope(approved_action=approved):
            result = await _tool(tools, "create_calendar_event").ainvoke(args)
        assert result["status"] == "confirmation_required"
        assert service.calls == []

        args["location"] = ""
        with background_work_scope(approved_action=approved):
            result = await _tool(tools, "create_calendar_event").ainvoke(args)
        assert result["status"] == "created"
        assert len(service.calls) == 1

    asyncio.run(scenario())


def test_nextcloud_file_mutation_requires_exact_approved_arguments():
    async def scenario():
        service = FilesService()
        tools = build_nextcloud_file_tools(lambda: service)
        approved = {
            "tool": "upload_nextcloud_text_file",
            "arguments": {"path": "Reports/approved.txt", "content": "approved"},
        }
        with background_work_scope(approved_action=approved):
            result = await _tool(tools, "upload_nextcloud_text_file").ainvoke({
                "path": "Reports/other.txt",
                "content": "approved",
            })
        assert result["status"] == "confirmation_required"
        assert service.calls == []

        # A non-default overwrite flag is an additional, unapproved mutation.
        with background_work_scope(approved_action=approved):
            result = await _tool(tools, "upload_nextcloud_text_file").ainvoke({
                "path": "Reports/approved.txt",
                "content": "approved",
                "overwrite": True,
            })
        assert result["status"] == "confirmation_required"
        assert service.calls == []

        with background_work_scope(approved_action=approved):
            result = await _tool(tools, "upload_nextcloud_text_file").ainvoke({
                "path": "Reports/approved.txt",
                "content": "approved",
            })
        assert result["status"] == "uploaded"
        assert len(service.calls) == 1

    asyncio.run(scenario())


def test_nextcloud_folder_creation_cannot_change_approved_path():
    async def scenario():
        service = FilesService()
        tools = build_nextcloud_file_tools(lambda: service)
        approved = {
            "tool": "create_nextcloud_folder",
            "arguments": {"path": "Approved"},
        }
        with background_work_scope(approved_action=approved):
            result = await _tool(tools, "create_nextcloud_folder").ainvoke({
                "path": "Unapproved",
            })
        assert result["status"] == "confirmation_required"
        assert service.calls == []

    asyncio.run(scenario())
