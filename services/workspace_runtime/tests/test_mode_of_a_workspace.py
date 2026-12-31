"""Choosing what a workspace is for: who may, and what it changes."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from services.workspace_runtime import main
from services.workspace_runtime.models import Workspace

H = {"X-Internal-Secret": "test-secret"}


@pytest.fixture
def client(monkeypatch, tmp_path):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        for owner, caps in (("alice", ["read", "write"]), ("default", ["read", "write"])):
            session.add(Workspace(id=f"of-{owner}", display_name="Songs", local_path=f"of-{owner}", owner_user=owner, capabilities=caps))
        session.commit()
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(main, "get_workspace_root", lambda: tmp_path)
    monkeypatch.setattr(main, "_resolve_identity_context", lambda ref: ref.user_context)
    return TestClient(main.app)


def choose(client, mode, user, workspace="of-alice"):
    context = {"user_context": {"user": user, "is_admin": False}} if user else {}
    return client.put(f"/workspaces/{workspace}/mode", json={"mode": mode, **context}, headers=H)


def saved(client, workspace="of-alice"):
    context = {"user": "alice", "is_admin": False}
    listed = client.post("/files/list", json={"workspace_id": workspace, "relative_path": ".", "user_context": context}, headers=H)
    return listed.json()["workspace"]["mode"]


def test_the_owner_chooses_and_the_choice_stays(client):
    assert saved(client) is None
    for mode in ("music", "everything", "social"):
        assert choose(client, mode, "alice").status_code == 200
        assert saved(client) == mode


@pytest.mark.parametrize(("user", "status"), [("bob", 404), (None, 400)])
def test_nobody_else_chooses(client, user, status):
    assert choose(client, "music", user).status_code == status
    assert saved(client) is None


def test_an_unknown_mode_is_refused(client):
    assert choose(client, "dancing", "alice").status_code == 422


def test_the_general_change_does_not_touch_the_mode(client):
    client.patch("/workspaces/of-alice", json={"mode": "dancing", "description": "x"}, headers=H)
    assert saved(client) is None
