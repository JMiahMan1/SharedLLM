"""A workspace's mode: saved as the signed-in caller, and told to the assistant."""
from unittest.mock import AsyncMock, MagicMock

import pytest

from services.gateway import main as gateway_main


def test_the_mode_is_saved_as_the_caller(client, runtime_upstream):
    client.put("/api/workspaces/songs/mode", json={"mode": "music", "user_context": {"user": "mallory", "is_admin": True}})
    assert runtime_upstream["url"].endswith("/workspaces/songs/mode")
    assert runtime_upstream["json"] == {"mode": "music", "user_context": runtime_upstream["caller"]}


@pytest.mark.asyncio
@pytest.mark.parametrize(("mode", "told"), [("music", True), ("everything", False), (None, False)])
async def test_the_assistant_hears_what_the_workspace_is_for(monkeypatch, mode, told):
    answer = MagicMock(status=200)
    answer.json = AsyncMock(return_value={"workspace": {"mode": mode}, "entries": [{"name": "a.mp3", "path": "a.mp3", "size": 3}]})
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: MagicMock(post=AsyncMock(return_value=answer)))
    overview = await gateway_main._workspace_file_overview("songs", {"user": "u"})
    assert ("uses it for music" in overview) is told
    assert "a.mp3" in overview
