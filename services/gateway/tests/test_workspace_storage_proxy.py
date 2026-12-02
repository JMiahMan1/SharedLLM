"""Gateway proxies for workspace storage statistics, quotas and the admin purge.

The runtime trusts the caller context the gateway hands it, so these routes must
forward the resolved caller (never a body-supplied one) and the admin-only
routes must refuse a member before the runtime is ever called.
"""
import base64
import json

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app


@pytest.fixture
def member_client(monkeypatch):
    """An authenticated non-admin caller."""

    async def _strict(api_key: str):
        return {"user": "alice", "is_admin": False} if api_key else None

    monkeypatch.setattr(gateway_main, "_resolve_strict_identity", _strict)
    return TestClient(app, headers={"Authorization": "Bearer k"}, raise_server_exceptions=False)


def test_purge_files_forwards_body_and_resolved_caller(client, runtime_upstream):
    resp = client.post(
        "/api/workspaces/w1/purge-files",
        json={
            "confirm_workspace_id": "w1",
            "include_hidden": True,
            "user_context": {"user": "mallory", "is_admin": True},
        },
    )

    assert resp.status_code == 200
    assert runtime_upstream["url"].endswith("/workspaces/w1/purge-files")
    assert runtime_upstream["method"] == "POST"
    assert runtime_upstream["json"]["confirm_workspace_id"] == "w1"
    assert runtime_upstream["json"]["include_hidden"] is True
    # The identity is the gateway's, not whatever the browser sent.
    assert runtime_upstream["json"]["user_context"] == runtime_upstream["caller"]


def test_purge_files_is_admin_only(member_client, runtime_upstream):
    resp = member_client.post(
        "/api/workspaces/w1/purge-files",
        json={"confirm_workspace_id": "w1"},
    )

    assert resp.status_code == 403
    assert "url" not in runtime_upstream, "the runtime was called for a non-admin"


def test_storage_summary_proxies_the_resolved_caller(client, runtime_upstream):
    resp = client.get("/api/workspaces/storage/summary")

    assert resp.status_code == 200
    assert runtime_upstream["url"].endswith("/workspaces/storage/summary")
    assert runtime_upstream["method"] == "GET"
    encoded = runtime_upstream["headers"]["X-Workspace-User-Context"]
    assert json.loads(base64.b64decode(encoded)) == runtime_upstream["caller"]


def test_list_user_quotas_is_admin_only_and_proxied(client, runtime_upstream):
    resp = client.get("/api/workspaces/quotas/users")

    assert resp.status_code == 200
    assert runtime_upstream["url"].endswith("/workspaces/quotas/users")
    assert runtime_upstream["method"] == "GET"


def test_list_user_quotas_refuses_members(member_client, runtime_upstream):
    resp = member_client.get("/api/workspaces/quotas/users")

    assert resp.status_code == 403
    assert "url" not in runtime_upstream


def test_set_user_quota_forwards_body_and_resolved_caller(client, runtime_upstream):
    resp = client.put(
        "/api/workspaces/quotas/users/bob",
        json={"quota_mb": 2048, "user_context": {"user": "mallory", "is_admin": True}},
    )

    assert resp.status_code == 200
    assert runtime_upstream["url"].endswith("/workspaces/quotas/users/bob")
    assert runtime_upstream["method"] == "PUT"
    assert runtime_upstream["json"]["quota_mb"] == 2048
    assert runtime_upstream["json"]["user_context"] == runtime_upstream["caller"]


def test_set_user_quota_refuses_members(member_client, runtime_upstream):
    resp = member_client.put("/api/workspaces/quotas/users/bob", json={"quota_mb": 2048})

    assert resp.status_code == 403
    assert "url" not in runtime_upstream
