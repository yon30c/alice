from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest

from alice.work.workspace_tools import (
    _write_workspace_file_atomic,
    build_workspace_tools,
)


def test_workspace_atomic_overwrite_keeps_previous_file_if_publish_fails(
    tmp_path, monkeypatch
):
    target = tmp_path / "artifact.txt"
    target.write_text("previous complete artifact", encoding="utf-8")

    def fail_replace(source, destination):
        raise OSError("simulated publish failure")

    monkeypatch.setattr("alice.work.workspace_tools.os.replace", fail_replace)

    with pytest.raises(OSError, match="simulated publish failure"):
        _write_workspace_file_atomic(
            target, "new artifact", overwrite=True
        )

    assert target.read_text(encoding="utf-8") == "previous complete artifact"
    assert list(tmp_path.glob(".artifact.txt.*.tmp")) == []


def test_workspace_atomic_write_publishes_complete_file(tmp_path):
    target = tmp_path / "artifact.txt"

    _write_workspace_file_atomic(target, "complete artifact", overwrite=False)

    assert target.read_text(encoding="utf-8") == "complete artifact"
    assert list(tmp_path.glob(".artifact.txt.*.tmp")) == []



@pytest.mark.asyncio
async def test_workspace_tools_write_read_and_list_are_request_scoped(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    first_id = uuid4()
    second_id = uuid4()

    first_tools = {
        tool.name: tool for tool in build_workspace_tools(first_id)
    }
    second_tools = {
        tool.name: tool for tool in build_workspace_tools(second_id)
    }

    written = await first_tools["write_workspace_file"].ainvoke({
        "path": "tasks/task_1/result.txt",
        "content": "Alice workspace artifact",
    })
    assert written["status"] == "success"
    assert written["path"] == "tasks/task_1/result.txt"

    read = await first_tools["read_workspace_file"].ainvoke({
        "path": "tasks/task_1/result.txt",
    })
    assert read["status"] == "success"
    assert read["content"] == "Alice workspace artifact"

    listing = await first_tools["list_workspace_files"].ainvoke({"path": "."})
    assert listing["status"] == "success"
    assert any(
        item["path"] == "tasks/task_1/result.txt"
        for item in listing["entries"]
    )

    isolated_read = await second_tools["read_workspace_file"].ainvoke({
        "path": "tasks/task_1/result.txt",
    })
    assert isolated_read["status"] == "error"


@pytest.mark.asyncio
async def test_workspace_copy_creates_scoped_destination_without_overwriting(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    tools = {tool.name: tool for tool in build_workspace_tools(uuid4())}

    source = await tools["write_workspace_file"].ainvoke({
        "path": "drafts/meeting.md",
        "content": "# Meeting\\n15 de enero",
    })
    copied = await tools["copy_workspace_file"].ainvoke({
        "source_path": "drafts/meeting.md",
        "destination_path": "organized/Meetings/meeting.md",
    })
    replay = await tools["copy_workspace_file"].ainvoke({
        "source_path": "drafts/meeting.md",
        "destination_path": "organized/Meetings/meeting.md",
    })
    await tools["write_workspace_file"].ainvoke({
        "path": "drafts/other.md",
        "content": "Different content",
    })
    conflict = await tools["copy_workspace_file"].ainvoke({
        "source_path": "drafts/other.md",
        "destination_path": "organized/Meetings/meeting.md",
        "overwrite": False,
    })

    assert source["status"] == "success"
    assert copied["status"] == "success"
    assert copied["path"] == "organized/Meetings/meeting.md"
    assert replay["status"] == "success"
    assert replay["idempotent_replay"] is True
    assert conflict["status"] == "error"
    read = await tools["read_workspace_file"].ainvoke({
        "path": "organized/Meetings/meeting.md",
    })
    assert read["content"] == "# Meeting\\n15 de enero"


@pytest.mark.asyncio
async def test_workspace_tools_reject_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    tools = {
        tool.name: tool for tool in build_workspace_tools(uuid4())
    }

    result = await tools["write_workspace_file"].ainvoke({
        "path": "../../outside.txt",
        "content": "must not escape",
    })
    assert result["status"] == "error"
    assert not (tmp_path / "outside.txt").exists()


@pytest.mark.asyncio
async def test_workspace_write_preserves_existing_files_without_overwrite(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("HOME", str(tmp_path))
    tools = {
        tool.name: tool for tool in build_workspace_tools(uuid4())
    }

    first = await tools["write_workspace_file"].ainvoke({
        "path": "notes.txt",
        "content": "original",
    })
    replay = await tools["write_workspace_file"].ainvoke({
        "path": "notes.txt",
        "content": "original",
    })
    second = await tools["write_workspace_file"].ainvoke({
        "path": "notes.txt",
        "content": "replacement",
    })
    assert first["status"] == "success"
    assert replay["status"] == "success"
    assert replay["idempotent_replay"] is True
    assert second["status"] == "error"

    read = await tools["read_workspace_file"].ainvoke({"path": "notes.txt"})
    assert read["content"] == "original"
