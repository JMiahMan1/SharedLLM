"""Workspace proxies must act as the authenticated caller.

A browser-supplied user_context used to pass straight through to the
workspace runtime when present, so a caller could claim to be another user
(or an admin). The gateway now always replaces it with the resolved caller.
"""
import pytest
from fastapi import HTTPException

from services.gateway import main as gateway_main


@pytest.fixture
def signed_out(monkeypatch):
    async def _anonymous(request, body):
        raise HTTPException(status_code=401, detail="Authentication required")

    monkeypatch.setattr(gateway_main, "_resolve_user_context", _anonymous)


@pytest.mark.parametrize(
    "path,runtime_path",
    [
        ("/api/workspaces/files/write", "/files/write"),
        ("/api/workspaces/files/raw", "/files/raw"),
        ("/api/workspaces/files/zip", "/files/zip"),
    ],
)
def test_workspace_proxies_replace_a_client_supplied_user_context(client, runtime_upstream, path, runtime_path):
    client.post(path, json={"workspace_id": "w1", "user_context": {"user": "mallory", "is_admin": True}})
    assert runtime_upstream["url"].endswith(runtime_path)
    assert runtime_upstream["json"]["user_context"] == runtime_upstream["caller"]


@pytest.mark.parametrize("path", [
    "/api/workspaces/files/read", "/api/workspaces/files/list", "/api/workspaces/files/write",
    "/api/workspaces/files/delete", "/api/workspaces/files/raw", "/api/workspaces/files/zip",
    "/api/workspaces/git/push", "/api/workspaces/ports/expose",
])
def test_nobody_gets_in_by_claiming_a_name(client, runtime_upstream, signed_out, path):
    """Who is asking comes from the sign-in only, never from the request's own fields."""
    client.post(path, json={"workspace_id": "w1", "rag_user": "alice", "voice_id": "v", "device_id": "d", "user_context": {"user": "alice"}})
    assert runtime_upstream["json"] == {"workspace_id": "w1"}


def test_the_ports_of_a_workspace_are_only_for_people_who_signed_in(client, signed_out):
    assert client.get("/api/workspaces/ports/w1").status_code == 401


def test_anonymous_proxy_call_carries_no_user_context(client, runtime_upstream, signed_out):
    client.post("/api/workspaces/files/read", json={"workspace_id": "w1", "user_context": {"user": "mallory"}})
    assert "user_context" not in runtime_upstream["json"]
