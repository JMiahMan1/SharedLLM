"""The household's Audiobookshelf connection, in Identity."""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

from services.identity import main as identity_main
from services.identity.main import app, get_session, require_api_key
from services.identity.models import GlobalSetting, User

FORM = {"url": "https://abs.example.com", "auth": "api_key", "admin_user": "", "secret": "KEY-1"}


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
        answer = client.put("/api/auth/audiobookshelf/connection", json=FORM)
        assert answer.status_code == status, (name, answer.text)
        assert "KEY-1" not in answer.text
    who["name"] = "root"
    assert client.get("/api/auth/audiobookshelf/connection").json()["has_secret"] is True
    with Session(engine) as session:
        assert all("KEY-1" not in (row.value or "") for row in session.exec(select(GlobalSetting)).all())


def test_a_blank_secret_is_kept_only_for_the_same_server_and_sign_in(home):
    client, _who, engine, _ = home
    client.put("/api/auth/audiobookshelf/connection", json=FORM)
    assert client.put("/api/auth/audiobookshelf/connection", json={**FORM, "secret": ""}).status_code == 200
    assert client.put("/api/auth/audiobookshelf/connection", json={**FORM, "secret": "", "url": "https://other.example.com"}).status_code == 422
    assert client.put("/api/auth/audiobookshelf/connection", json={**FORM, "url": "http://abs.example.com"}).status_code == 422
    stored = client.get("/api/auth/audiobookshelf/connection").json()
    assert stored == {"configured": True, "url": FORM["url"], "auth": "api_key", "admin_user": "", "has_secret": True}


def test_disconnecting_forgets_it(home):
    client, _who, engine, _ = home
    client.put("/api/auth/audiobookshelf/connection", json=FORM)
    assert client.delete("/api/auth/audiobookshelf/connection").json()["configured"] is False
    assert client.get("/api/auth/audiobookshelf/connection").json()["configured"] is False
    with Session(engine) as session:
        assert session.exec(select(GlobalSetting).where(GlobalSetting.key.in_({"abs_url", "abs_secret_enc"}))).all() == []


def test_saved_connection_is_not_given_to_a_child_without_a_login(home):
    client, who, _engine, internal = home
    who["name"] = "root"
    client.put("/api/auth/audiobookshelf/connection", json=FORM)
    resp = client.post("/api/resolve", json={"rag_user": "casey"}, headers=internal)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body.get("audiobookshelf_api_key") in (None, "")
    assert body.get("audiobookshelf_url") in (None, "")
    assert body.get("credential_sources", {}).get("audiobookshelf") == "absent"
    assert FORM["secret"] not in resp.text

    who["name"] = "root"
    read = client.get("/api/auth/audiobookshelf/connection")
    assert FORM["secret"] not in read.text
