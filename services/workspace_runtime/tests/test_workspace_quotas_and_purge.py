"""Workspace storage quotas and admin purge-files."""

from __future__ import annotations

import base64
import json
import os

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, StaticPool, create_engine

_ROOT = os.path.abspath(".tmp/workspaces-quotas-purge")
_HEADERS = {"X-Internal-Secret": "test-secret"}
_ADMIN = {"user": "admin-user", "is_admin": True}
_USER = {"user": "alice", "is_admin": False}


def _ctx_header(user_context: dict) -> dict[str, str]:
    raw = base64.b64encode(json.dumps(user_context).encode("utf-8")).decode("ascii")
    return {"X-Workspace-User-Context": raw, **_HEADERS}


@pytest.fixture
def client(monkeypatch):
    import services.workspace_runtime.database as database
    import services.workspace_runtime.main as main

    os.makedirs(_ROOT, exist_ok=True)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setenv("WORKSPACE_RUNTIME_ROOT", _ROOT)
    monkeypatch.setattr(main, "WORKSPACE_ROOT", main.Path(_ROOT))

    with TestClient(main.app) as test_client:
        yield test_client


def _create_workspace(client: TestClient, workspace_id: str, owner: str, quota_mb: int | None = None):
    payload = {
        "id": workspace_id,
        "display_name": workspace_id,
        "local_path": workspace_id,
        "scope": "user",
        "owner_user": owner,
        "capabilities": ["read", "write"],
        "user_context": _ADMIN,
    }
    if quota_mb is not None:
        payload["quota_mb"] = quota_mb
    resp = client.post("/workspaces", json=payload, headers=_HEADERS)
    assert resp.status_code == 200, resp.text
    return resp.json()["workspace"]


def _write_file(client: TestClient, workspace_id: str, relative_path: str, content: str, user=_ADMIN):
    return client.post(
        "/files/write",
        json={
            "workspace_id": workspace_id,
            "relative_path": relative_path,
            "content": content,
            "create_parents": True,
            "user_context": user,
        },
        headers=_HEADERS,
    )


def test_workspace_quota_enforcement_and_delete_allowed(client: TestClient):
    _create_workspace(client, "quota-ws", owner="alice", quota_mb=1)
    ok = _write_file(client, "quota-ws", "small.txt", "a" * 1024)
    assert ok.status_code == 200, ok.text

    over = _write_file(client, "quota-ws", "big.txt", "b" * (1024 * 1024 + 2048))
    assert over.status_code == 413, over.text
    detail = over.json().get("detail", "")
    assert "quota" in detail.lower()

    # Delete is always allowed even when over-quota situations are simulated by lowering quota.
    lowered = client.patch(
        "/workspaces/quota-ws",
        json={"quota_mb": 1, "user_context": _ADMIN},
        headers=_HEADERS,
    )
    assert lowered.status_code == 200, lowered.text
    # Existing small file can still be deleted.
    deleted = client.post(
        "/files/delete",
        json={"workspace_id": "quota-ws", "relative_path": "small.txt", "user_context": _ADMIN},
        headers=_HEADERS,
    )
    assert deleted.status_code == 200, deleted.text


def test_user_quota_enforced_across_workspaces(client: TestClient):
    _create_workspace(client, "u1", owner="alice")
    _create_workspace(client, "u2", owner="alice")

    set_quota = client.put(
        "/workspaces/quotas/users/alice",
        json={"quota_mb": 1, "user_context": _ADMIN},
        headers=_HEADERS,
    )
    assert set_quota.status_code == 200, set_quota.text

    first = _write_file(client, "u1", "a.txt", "x" * 600_000)
    assert first.status_code == 200, first.text

    second = _write_file(client, "u2", "b.txt", "y" * 600_000)
    assert second.status_code == 413, second.text
    assert "user" in second.json().get("detail", "").lower()


def test_non_admin_blocked_from_setting_quotas_and_purging(client: TestClient):
    _create_workspace(client, "secure-ws", owner="alice")

    patch_resp = client.patch(
        "/workspaces/secure-ws",
        json={"quota_mb": 10, "user_context": _USER},
        headers=_HEADERS,
    )
    assert patch_resp.status_code == 403, patch_resp.text

    set_user = client.put(
        "/workspaces/quotas/users/alice",
        json={"quota_mb": 10, "user_context": _USER},
        headers=_HEADERS,
    )
    assert set_user.status_code == 403, set_user.text

    purge_resp = client.post(
        "/workspaces/secure-ws/purge-files",
        json={"confirm_workspace_id": "secure-ws", "user_context": _USER},
        headers=_HEADERS,
    )
    assert purge_resp.status_code == 403, purge_resp.text


def test_admin_purge_requires_confirm_and_reports_stats(client: TestClient):
    _create_workspace(client, "purge-ws", owner="alice")
    w1 = _write_file(client, "purge-ws", "dir/a.txt", "hello")
    w2 = _write_file(client, "purge-ws", "b.txt", "world")
    assert w1.status_code == 200 and w2.status_code == 200

    bad = client.post(
        "/workspaces/purge-ws/purge-files",
        json={"confirm_workspace_id": "wrong", "user_context": _ADMIN},
        headers=_HEADERS,
    )
    assert bad.status_code == 400, bad.text

    ok = client.post(
        "/workspaces/purge-ws/purge-files",
        json={"confirm_workspace_id": "purge-ws", "user_context": _ADMIN},
        headers=_HEADERS,
    )
    assert ok.status_code == 200, ok.text
    data = ok.json()
    assert data["workspace_id"] == "purge-ws"
    assert data["deleted_files"] >= 2
    assert data["freed_bytes"] > 0
    assert data["used_bytes"] == 0

    # Workspace record still exists.
    from sqlmodel import Session, select

    from services.workspace_runtime import database as _database
    from services.workspace_runtime.models import Workspace

    with Session(_database.engine) as session:
        rows = list(session.exec(select(Workspace)))
    assert any(row.id == "purge-ws" for row in rows)


def test_storage_summary_reports_admin_and_non_admin(client: TestClient):
    _create_workspace(client, "a-ws", owner="alice", quota_mb=100)
    _create_workspace(client, "b-ws", owner="bob", quota_mb=200)
    assert _write_file(client, "a-ws", "a.txt", "12345").status_code == 200
    assert _write_file(client, "b-ws", "b.txt", "1234567890").status_code == 200

    admin_resp = client.get("/workspaces/storage/summary", headers=_ctx_header(_ADMIN))
    assert admin_resp.status_code == 200, admin_resp.text
    admin_data = admin_resp.json()
    ws_ids = {w["workspace_id"] for w in admin_data.get("workspaces", [])}
    assert {"a-ws", "b-ws"} <= ws_ids
    users = {u["username"]: u for u in admin_data.get("users", [])}
    assert "alice" in users and "bob" in users
    assert users["alice"]["used_bytes"] >= 5

    user_resp = client.get("/workspaces/storage/summary", headers=_ctx_header(_USER))
    assert user_resp.status_code == 200, user_resp.text
    user_data = user_resp.json()
    ws_ids_user = {w["workspace_id"] for w in user_data.get("workspaces", [])}
    assert "a-ws" in ws_ids_user
    assert "b-ws" not in ws_ids_user
