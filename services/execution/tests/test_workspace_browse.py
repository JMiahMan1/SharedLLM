"""Tests for read-only cross-workspace browse (WorkspaceBrowseRequest)."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from services.execution.handlers.workspace import (
    _is_workspace_readable_by,
    handle_workspace_browse,
)
from services.execution.schemas import UserContext, WorkspaceBrowseRequest


def _req(**kwargs):
    base = {
        "user_context": UserContext(user="jeremiah", is_admin=False),
        "action": "list_workspaces",
    }
    base.update(kwargs)
    return WorkspaceBrowseRequest(**base)


@pytest.mark.asyncio
async def test_list_workspaces_filters_owner_and_shared_excludes_other_private():
    workspaces = [
        {"id": "mine", "display_name": "Mine", "owner_user": "jeremiah", "access_policy": "authenticated", "scope": "user"},
        {"id": "shared-default", "display_name": "Shared", "owner_user": "default", "access_policy": "authenticated", "scope": "system"},
        {"id": "shared-no-owner", "display_name": "House", "owner_user": None, "access_policy": "authenticated", "scope": "system"},
        {"id": "michele-private", "display_name": "Michele", "owner_user": "michele", "access_policy": "authenticated", "scope": "user"},
        {"id": "admin-only", "display_name": "Admin", "owner_user": "jeremiah", "access_policy": "admin_only", "scope": "user"},
    ]

    async def fake_runtime(method, path, *, json_body=None, params=None):
        assert method == "GET"
        assert path == "/workspaces"
        return 200, {"workspaces": workspaces}

    req = _req(user_context=UserContext(user="jeremiah", is_admin=True))
    with patch("services.execution.handlers.workspace._ws_runtime_json", new=AsyncMock(side_effect=fake_runtime)):
        res = await handle_workspace_browse(req)

    assert res.status == "SUCCESS"
    ids = {ws["id"] for ws in res.detail["workspaces"]}
    assert ids == {"mine", "shared-default", "shared-no-owner", "admin-only"}
    assert "michele-private" not in ids


@pytest.mark.asyncio
async def test_list_files_owned_workspace_succeeds():
    async def fake_runtime(method, path, *, json_body=None, params=None):
        if path == "/workspace/resolve":
            return 200, {"status": "SUCCESS", "workspace": {"id": "mine", "owner_user": "jeremiah", "access_policy": "authenticated"}}
        if path == "/files/list":
            return 200, {"entries": [{"path": "notes.txt", "type": "file"}], "truncated": False}
        raise AssertionError(path)

    req = _req(action="list_files", target_workspace_id="mine", path=".")
    with patch("services.execution.handlers.workspace._ws_runtime_json", new=AsyncMock(side_effect=fake_runtime)):
        res = await handle_workspace_browse(req)
    assert res.status == "SUCCESS"
    assert res.detail["workspace_id"] == "mine"
    assert res.detail["entries"][0]["path"] == "notes.txt"


@pytest.mark.asyncio
async def test_list_files_shared_workspace_succeeds():
    async def fake_runtime(method, path, *, json_body=None, params=None):
        if path == "/workspace/resolve":
            return 200, {"status": "SUCCESS", "workspace": {"id": "shared", "owner_user": "default", "access_policy": "authenticated"}}
        if path == "/files/list":
            return 200, {"entries": [{"path": "readme.md", "type": "file"}], "truncated": False}
        raise AssertionError(path)

    req = _req(action="list_files", target_workspace_id="shared", path=".")
    with patch("services.execution.handlers.workspace._ws_runtime_json", new=AsyncMock(side_effect=fake_runtime)):
        res = await handle_workspace_browse(req)
    assert res.status == "SUCCESS"


@pytest.mark.asyncio
async def test_read_file_with_offset_limit_returns_source_uri():
    content = "\n".join(f"line {i}" for i in range(1, 21))

    async def fake_runtime(method, path, *, json_body=None, params=None):
        if path == "/workspace/resolve":
            return 200, {"status": "SUCCESS", "workspace": {"id": "mine", "owner_user": "jeremiah", "access_policy": "authenticated"}}
        if path == "/files/read":
            return 200, {"status": "SUCCESS", "content": content, "truncated": False}
        raise AssertionError(path)

    req = _req(action="read_file", target_workspace_id="mine", path="Sermons/Dec 6/Sermon-WIP.md", offset_lines=5, limit_lines=3)
    with patch("services.execution.handlers.workspace._ws_runtime_json", new=AsyncMock(side_effect=fake_runtime)):
        res = await handle_workspace_browse(req)

    assert res.status == "SUCCESS"
    assert res.detail["file_path"] == "Sermons/Dec 6/Sermon-WIP.md"
    assert res.detail["total_lines"] == 20
    assert res.detail["offset_lines"] == 5
    assert res.detail["limit_lines"] == 3
    assert res.detail["content"] == "line 6\nline 7\nline 8"
    assert res.detail["source_uri"] == "workspace://mine/Sermons/Dec 6/Sermon-WIP.md"
    assert res.detail["truncated"] is True


@pytest.mark.asyncio
async def test_search_owned_workspace_succeeds():
    async def fake_runtime(method, path, *, json_body=None, params=None):
        if path == "/workspace/resolve":
            return 200, {"status": "SUCCESS", "workspace": {"id": "mine", "owner_user": "jeremiah", "access_policy": "authenticated"}}
        if path == "/files/list":
            return 200, {"entries": [{"path": "notes.md", "type": "file"}], "truncated": False}
        if path == "/files/read":
            return 200, {"status": "SUCCESS", "content": "Advent hope\nOther line\n", "truncated": False}
        raise AssertionError(path)

    req = _req(action="search", target_workspace_id="mine", query="Advent")
    with patch("services.execution.handlers.workspace._ws_runtime_json", new=AsyncMock(side_effect=fake_runtime)):
        res = await handle_workspace_browse(req)
    assert res.status == "SUCCESS"
    assert res.detail["matches"][0]["path"] == "notes.md"
    assert res.detail["matches"][0]["matches"][0]["line"] == 1


@pytest.mark.asyncio
async def test_denies_other_users_private_workspace_even_if_admin():
    async def fake_runtime(method, path, *, json_body=None, params=None):
        if path == "/workspace/resolve":
            return 200, {"status": "SUCCESS", "workspace": {"id": "michele-private", "owner_user": "michele", "access_policy": "authenticated"}}
        raise AssertionError(f"should not read files: {path}")

    req = _req(action="read_file", target_workspace_id="michele-private", path="notes.txt", user_context=UserContext(user="jeremiah", is_admin=True))
    with patch("services.execution.handlers.workspace._ws_runtime_json", new=AsyncMock(side_effect=fake_runtime)):
        res = await handle_workspace_browse(req)
    assert res.status == "FAILURE"
    assert "denied" in res.message.lower() or "not owned" in res.message.lower()


@pytest.mark.asyncio
async def test_denies_secret_env_file():
    async def fake_runtime(method, path, *, json_body=None, params=None):
        if path == "/workspace/resolve":
            return 200, {"status": "SUCCESS", "workspace": {"id": "mine", "owner_user": "jeremiah", "access_policy": "authenticated"}}
        raise AssertionError(f"should not read secret: {path}")

    req = _req(action="read_file", target_workspace_id="mine", path=".env")
    with patch("services.execution.handlers.workspace._ws_runtime_json", new=AsyncMock(side_effect=fake_runtime)):
        res = await handle_workspace_browse(req)
    assert res.status == "FAILURE"
    assert "secret" in res.message.lower() or "denied" in res.message.lower()


def test_is_workspace_readable_by_rules():
    assert _is_workspace_readable_by({"owner_user": "jeremiah", "access_policy": "authenticated"}, "jeremiah") is True
    assert _is_workspace_readable_by({"owner_user": "default", "access_policy": "authenticated"}, "jeremiah") is True
    assert _is_workspace_readable_by({"owner_user": None, "access_policy": "authenticated"}, "jeremiah") is True
    assert _is_workspace_readable_by({"owner_user": "michele", "access_policy": "authenticated"}, "jeremiah") is False
    assert _is_workspace_readable_by({"owner_user": "jeremiah", "access_policy": "admin_only"}, "michele") is False
