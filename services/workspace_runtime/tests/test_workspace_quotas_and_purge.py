"""Workspace storage quotas and admin purge-files."""

from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path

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
    import services.workspace_runtime.upload_ops as upload_ops

    os.makedirs(_ROOT, exist_ok=True)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(upload_ops, "engine", engine)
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


def _upload_file(client: TestClient, workspace_id: str, relative_path: str, data: bytes, user=_ADMIN):
    files = {"files": (relative_path, io.BytesIO(data), "application/octet-stream")}
    form = {"workspace_id": workspace_id, "paths": [relative_path]}
    return client.post("/files/upload", data=form, files=files, headers=_ctx_header(user))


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


def test_upload_within_quota_is_not_double_counted(client: TestClient):
    _create_workspace(client, "dq-ws", owner="alice", quota_mb=1)
    # A 700 KB upload fits in a 1 MB workspace when the in-progress temp file
    # is excluded from storage stats (without the fix it is double-counted: 0 +
    # 700 KB temp + 700 KB incoming > 1 MB -> 413).
    resp = _upload_file(client, "dq-ws", "a.txt", b"x" * 700_000)
    assert resp.status_code == 200, resp.text
    assert os.path.exists(os.path.join(_ROOT, "dq-ws", "a.txt"))

    # No .upload temp files left behind after a successful upload.
    leftovers = list(Path(_ROOT, "dq-ws").rglob("*.upload"))
    assert not leftovers, leftovers

    # A second 400 KB upload pushes 700 + 400 = 1100 KB over 1 MB: rejected,
    # no file left behind, no temp files left behind.
    resp2 = _upload_file(client, "dq-ws", "b.txt", b"y" * 400_000)
    assert resp2.status_code == 413, resp2.text
    assert not os.path.exists(os.path.join(_ROOT, "dq-ws", "b.txt"))
    leftovers = list(Path(_ROOT, "dq-ws").rglob("*.upload"))
    assert not leftovers, leftovers


def test_upload_double_counted_per_user_quota(client: TestClient):
    _create_workspace(client, "uq-1", owner="alice")
    _create_workspace(client, "uq-2", owner="alice")
    client.put(
        "/workspaces/quotas/users/alice",
        json={"quota_mb": 1, "user_context": _ADMIN},
        headers=_HEADERS,
    )

    # 700 KB fits in alice's 1 MB user quota.
    assert _upload_file(client, "uq-1", "a.txt", b"x" * 700_000).status_code == 200

    # 400 KB more across alice's workspaces exceeds 1 MB: rejected. Without the
    # exclude fix, the temp file would also be counted and the very first upload
    # would already be rejected.
    assert _upload_file(client, "uq-2", "b.txt", b"y" * 400_000).status_code == 413
    assert not os.path.exists(os.path.join(_ROOT, "uq-2", "b.txt"))


def test_write_skips_stats_walk_when_no_quota(client: TestClient, monkeypatch):
    import services.workspace_runtime.main as main

    _create_workspace(client, "no-quota-ws", owner="alice")

    calls = {"n": 0}
    real_stats = main._workspace_storage_stats

    def counting_stats(root, exclude=None):
        calls["n"] += 1
        return real_stats(root, exclude=exclude)

    monkeypatch.setattr(main, "_workspace_storage_stats", counting_stats)

    # No workspace quota and no user quota: the stats walk must be skipped
    # entirely, so even a stats function that raises does not block the write.
    monkeypatch.setattr(main, "_workspace_storage_stats", lambda root, exclude=None: (_ for _ in ()).throw(RuntimeError("should not walk")))

    resp = _write_file(client, "no-quota-ws", "small.txt", "hello")
    assert resp.status_code == 200, resp.text
    assert calls["n"] == 0


def test_put_quota_stores_lowercased_stripped_username(client: TestClient):
    admin_ctx = {"user": "admin-user", "is_admin": True}

    # Mixed case with surrounding whitespace is stored lower-cased and stripped,
    # so lookups by owner_user (lower-case) always match the quota row.
    resp = client.put(
        "/workspaces/quotas/users/  BoB  ",
        json={"quota_mb": 50, "user_context": admin_ctx},
        headers=_HEADERS,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["quota"]["username"] == "bob"

    # The stored row is findable by the lower-cased name.
    from sqlmodel import Session, select

    from services.workspace_runtime import database as _database
    from services.workspace_runtime.models import UserWorkspaceQuota

    with Session(_database.engine) as session:
        rows = list(session.exec(select(UserWorkspaceQuota)).all())
    assert any(r.username == "bob" and r.quota_mb == 50 for r in rows), rows


def test_put_quota_rejects_empty_username(client: TestClient):
    admin_ctx = {"user": "admin-user", "is_admin": True}

    # A whitespace-only name is empty after stripping: rejected with 422.
    resp = client.put(
        "/workspaces/quotas/users/   ",
        json={"quota_mb": 50, "user_context": admin_ctx},
        headers=_HEADERS,
    )
    assert resp.status_code == 422, resp.text
