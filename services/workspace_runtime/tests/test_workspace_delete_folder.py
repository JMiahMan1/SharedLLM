"""Workspace delete removes managed backing folders safely."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine

import services.workspace_runtime.database as database
import services.workspace_runtime.main as main
from services.workspace_runtime.main import app
from services.workspace_runtime.models import UserWorkspaceQuota, Workspace

H = {"X-Internal-Secret": "test-secret"}


@pytest.fixture()
def ws_env(tmp_path: Path, monkeypatch):
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)

    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(main, "WORKSPACE_ROOT", tmp_path)
    monkeypatch.setattr(main, "get_workspace_root", lambda: tmp_path)

    # Prevent accidental network/sandbox side effects during delete.
    monkeypatch.setattr(main, "clear_sync_records", lambda _ws_id: None)

    import services.workspace_sandbox as sandbox

    monkeypatch.setattr(sandbox, "remove_workspace_container", lambda _ws_id: None)
    monkeypatch.setattr(sandbox, "unexpose_all_workspace_ports", lambda _ws_id: None)

    with TestClient(app) as client:
        yield client, engine, tmp_path


def _mk_ws(
    engine,
    *,
    ws_id: str,
    local_path: str | None,
    scope: str = "user",
    owner_user: str | None = "alice",
):
    with Session(engine) as session:
        ws = Workspace(
            id=ws_id,
            display_name=ws_id,
            local_path=local_path,
            scope=scope,
            owner_user=owner_user,
        )
        session.add(ws)
        session.commit()


def test_delete_workspace_removes_managed_folder(ws_env):
    client, engine, root = ws_env
    folder = root / "users" / "alice" / "project-a"
    folder.mkdir(parents=True)
    (folder / "notes.txt").write_text("hello")

    _mk_ws(engine, ws_id="ws-a", local_path="users/alice/project-a")

    resp = client.delete("/workspaces/ws-a", headers=H)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["files_removed"] is True
    assert body["files_removed_reason"] is None
    assert not folder.exists()

    with Session(engine) as session:
        assert session.get(Workspace, "ws-a") is None


def test_delete_workspace_outside_users_refuses_folder_deletion(ws_env):
    client, engine, root = ws_env
    outside = root / "SharedLLM1"
    outside.mkdir(parents=True)
    (outside / "keep.txt").write_text("keep")

    _mk_ws(engine, ws_id="ws-outside", local_path="SharedLLM1", scope="system", owner_user=None)

    resp = client.delete("/workspaces/ws-outside", headers=H)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["files_removed"] is False
    assert outside.exists()
    assert (outside / "keep.txt").read_text() == "keep"

    with Session(engine) as session:
        assert session.get(Workspace, "ws-outside") is None


def test_delete_workspace_user_root_refuses_folder_deletion(ws_env):
    client, engine, root = ws_env
    user_root = root / "users" / "alice"
    user_root.mkdir(parents=True)
    (user_root / "precious.txt").write_text("do not delete")

    _mk_ws(engine, ws_id="ws-user-root", local_path="users/alice")

    resp = client.delete("/workspaces/ws-user-root", headers=H)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["files_removed"] is False
    assert user_root.exists()
    assert (user_root / "precious.txt").read_text() == "do not delete"

    # Also refuse the users/ root itself.
    users_root = root / "users"
    _mk_ws(engine, ws_id="ws-users-root", local_path="users")

    resp2 = client.delete("/workspaces/ws-users-root", headers=H)
    assert resp2.status_code == 200, resp2.text
    body2 = resp2.json()
    assert body2["files_removed"] is False
    assert users_root.exists()


def test_delete_workspace_missing_folder_still_deletes_db_row(ws_env):
    client, engine, root = ws_env
    missing = root / "users" / "alice" / "gone"
    assert not missing.exists()

    _mk_ws(engine, ws_id="ws-missing", local_path="users/alice/gone")

    resp = client.delete("/workspaces/ws-missing", headers=H)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["files_removed"] is False
    assert body["files_removed_reason"] == "folder already absent"

    with Session(engine) as session:
        assert session.get(Workspace, "ws-missing") is None


def test_internal_purge_user_removes_managed_private_workspace_folders(ws_env):
    client, engine, root = ws_env

    private_folder = root / "users" / "alice" / "private-ws"
    private_folder.mkdir(parents=True)
    (private_folder / "data.txt").write_text("secret")

    shared_folder = root / "users" / "alice" / "shared-ws"
    shared_folder.mkdir(parents=True)

    with Session(engine) as session:
        session.add(
            Workspace(
                id="alice-private",
                display_name="Private",
                local_path="users/alice/private-ws",
                scope="user",
                owner_user="alice",
            )
        )
        session.add(
            Workspace(
                id="alice-shared",
                display_name="Shared",
                local_path="users/alice/shared-ws",
                scope="shared",
                owner_user="alice",
            )
        )
        session.commit()

    resp = client.post("/internal/users/alice/purge", headers=H)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["username"] == "alice"
    assert body["removed"].get("workspace") == 1
    assert body["removed"].get("workspace_folder_removed") == 1

    assert not private_folder.exists()
    assert shared_folder.exists()

    with Session(engine) as session:
        assert session.get(Workspace, "alice-private") is None
        assert session.get(Workspace, "alice-shared") is not None


def test_internal_purge_user_removes_user_workspace_quota_row(ws_env):
    client, engine, _root = ws_env
    admin_ctx = {"user": "admin-user", "is_admin": True}

    # Set quotas for bob and alice via the PUT route as admin.
    set_bob = client.put(
        "/workspaces/quotas/users/bob",
        json={"quota_mb": 100, "user_context": admin_ctx},
        headers=H,
    )
    assert set_bob.status_code == 200, set_bob.text
    set_alice = client.put(
        "/workspaces/quotas/users/alice",
        json={"quota_mb": 200, "user_context": admin_ctx},
        headers=H,
    )
    assert set_alice.status_code == 200, set_alice.text

    resp = client.post("/internal/users/bob/purge", headers=H)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["username"] == "bob"
    assert body["removed"].get("userworkspacequota") == 1, body

    # bob's quota row is gone; alice's row is untouched.
    with Session(engine) as session:
        assert session.get(UserWorkspaceQuota, "bob") is None
        alice_row = session.get(UserWorkspaceQuota, "alice")
        assert alice_row is not None
        assert alice_row.quota_mb == 200


def test_workspace_orphans_detects_unregistered_managed_folders(ws_env):
    _client, engine, root = ws_env

    registered = root / "users" / "alice" / "known-ws"
    registered.mkdir(parents=True)
    orphan = root / "users" / "alice" / "orphan-ws"
    orphan.mkdir(parents=True)

    with Session(engine) as session:
        session.add(
            Workspace(
                id="known-ws",
                display_name="Known",
                local_path="users/alice/known-ws",
                scope="user",
                owner_user="alice",
            )
        )
        session.commit()

    with Session(engine) as session:
        orphans = main._workspace_orphans(session, known={"alice"})

    assert "workspace.orphan_folders" in orphans
    orphan_paths = set(orphans["workspace.orphan_folders"])
    assert str(orphan) in orphan_paths
    assert str(registered) not in orphan_paths
