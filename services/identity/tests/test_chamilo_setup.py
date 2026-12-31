"""The household's Chamilo LMS connection, in Identity."""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

from services.identity import main as identity_main
from services.identity.main import app, get_session, require_api_key
from services.identity.models import GlobalSetting, User

FORM = {"url": "https://learn.sumemail.com", "auth": "api_key", "admin_user": "", "secret": "CHAMILO-TEST-KEY-1"}


@pytest.fixture()
def home(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(identity_main, "engine", engine)
    people = {
        "pat": User(username="pat", family_role="father"),
        "casey": User(username="casey", family_role="child"),
        "root": User(username="root", is_admin=True),
        "visitor": User(username="visitor", is_admin=True, account_scope="external"),
    }
    with Session(engine) as session:
        for user in people.values():
            session.add(user)
        session.commit()
    who = {"name": "root"}

    def session_():
        with Session(engine) as session:
            yield session

    def caller():
        with Session(engine) as session:
            return session.exec(select(User).where(User.username == who["name"])).one()

    app.dependency_overrides[get_session] = session_
    app.dependency_overrides[require_api_key] = caller
    secret = os.environ.get("INTERNAL_SECRET") or identity_main.INTERNAL_SECRET
    yield TestClient(app), who, engine, {"X-Internal-Secret": secret}
    app.dependency_overrides.clear()


def test_a_household_administrator_may_connect_it_and_nobody_sees_the_secret(home):
    client, who, engine, _ = home
    for name, status in (("root", 200), ("pat", 200), ("casey", 403), ("visitor", 403)):
        who["name"] = name
        answer = client.put("/api/auth/chamilo/connection", json=FORM)
        assert answer.status_code == status, (name, answer.text)
        assert "CHAMILO-TEST-KEY-1" not in answer.text
    who["name"] = "root"
    assert client.get("/api/auth/chamilo/connection").json()["has_secret"] is True
    with Session(engine) as session:
        assert all("CHAMILO-TEST-KEY-1" not in (row.value or "") for row in session.exec(select(GlobalSetting)).all())


def test_a_blank_secret_is_kept_only_for_the_same_server_and_sign_in(home):
    client, _who, _engine, _ = home
    client.put("/api/auth/chamilo/connection", json=FORM)
    assert client.put("/api/auth/chamilo/connection", json={**FORM, "secret": ""}).status_code == 200
    assert client.put("/api/auth/chamilo/connection", json={**FORM, "secret": "", "url": "https://other.example.com"}).status_code == 422
    assert client.put("/api/auth/chamilo/connection", json={**FORM, "url": "http://learn.sumemail.com"}).status_code == 422
    stored = client.get("/api/auth/chamilo/connection").json()
    assert stored == {"configured": True, "url": FORM["url"], "auth": "api_key", "admin_user": "", "has_secret": True}


def test_disconnecting_forgets_it(home):
    client, _who, engine, _ = home
    client.put("/api/auth/chamilo/connection", json=FORM)
    assert client.delete("/api/auth/chamilo/connection").json()["configured"] is False
    assert client.get("/api/auth/chamilo/connection").json()["configured"] is False
    with Session(engine) as session:
        assert session.exec(select(GlobalSetting).where(GlobalSetting.key.in_({"chamilo_url", "chamilo_secret_enc"}))).all() == []


def test_connection_url_must_be_https(home):
    client, who, _, _ = home
    who["name"] = "root"

    # Test HTTP is rejected
    response = client.put("/api/auth/chamilo/connection", json={**FORM, "url": "http://learn.sumemail.com"})
    assert response.status_code == 422
    assert "https://" in response.json()["detail"]


def test_connection_requires_secret_when_url_changes(home):
    client, who, _, _ = home
    who["name"] = "root"

    # First save
    client.put("/api/auth/chamilo/connection", json=FORM)

    # Changing URL without secret should fail
    response = client.put("/api/auth/chamilo/connection", json={**FORM, "secret": "", "url": "https://new.example.com"})
    assert response.status_code == 422


def test_saved_connection_is_not_given_to_a_child_without_a_login(home):
    client, who, _engine, internal = home
    who["name"] = "root"
    client.put("/api/auth/chamilo/connection", json=FORM)
    resp = client.post("/api/resolve", json={"rag_user": "casey"}, headers=internal)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Chamilo credentials should not leak to child users
    assert body.get("chamilo_api_key") in (None, "")
    assert body.get("chamilo_url") in (None, "")
    assert "CHAMILO-TEST-KEY-1" not in resp.text

    who["name"] = "root"
    read = client.get("/api/auth/chamilo/connection")
    assert FORM["secret"] not in read.text


def test_status_returns_not_connected_when_no_connection(home):
    client, who, _, _ = home
    who["name"] = "root"

    response = client.get("/api/auth/chamilo/connection/status")
    assert response.status_code == 200
    data = response.json()
    assert data["configured"] is False
    assert data["ok"] is False


def test_parents_can_read_connection_status(home):
    client, who, _, _ = home
    who["name"] = "pat"  # father

    # Set up connection first
    client.put("/api/auth/chamilo/connection", json=FORM)

    # Parents should be able to read status
    response = client.get("/api/auth/chamilo/connection/status")
    assert response.status_code == 200
    # May fail to reach server in tests, but should be configured
    assert response.json()["configured"] is True

def test_password_auth_with_admin_user_is_saved_and_returned(home):
    """Verify that auth='password' and non-empty admin_user are persisted."""
    client, who, _engine, _ = home
    who["name"] = "root"

    # Test with password auth and admin_user
    password_form = {**FORM, "auth": "password", "admin_user": "chamilo-admin-user", "secret": "CHAMILO-PASSWORD-123"}
    answer = client.put("/api/auth/chamilo/connection", json=password_form)
    assert answer.status_code == 200

    # Verify the values are saved and returned
    stored = client.get("/api/auth/chamilo/connection").json()
    assert stored["configured"] is True
    assert stored["auth"] == "password"
    assert stored["admin_user"] == "chamilo-admin-user"
    assert stored["has_secret"] is True

    # Test that switching back to api_key clears admin_user
    key_form = {**FORM, "auth": "api_key", "secret": "CHAMILO-TEST-KEY-1"}
    answer = client.put("/api/auth/chamilo/connection", json=key_form)
    assert answer.status_code == 200

    stored = client.get("/api/auth/chamilo/connection").json()
    assert stored["auth"] == "api_key"
    assert stored["admin_user"] == ""
