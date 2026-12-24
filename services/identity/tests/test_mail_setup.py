"""The household's MailCow connection and linking a mailbox, in Identity."""
from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

from services.identity import main as identity_main
from services.identity.main import app, get_session, require_api_key
from services.identity.models import GlobalSetting, User, UserMailAccount

FORM = {"url": "https://mail.example.com", "auth": "key", "admin_user": "", "secret": "KEY-1", "own_certificate": False}
BOX = {
    "label": "", "from_address": "casey@mail.invalid", "imap_host": "mail.example.com", "imap_port": 993, "imap_tls": True,
    "imap_user": "Casey@mail.invalid", "imap_pass": "right-Horse-7", "smtp_host": "mail.example.com", "smtp_port": 465, "smtp_tls": True,
    "dav_url": "https://mail.example.com/SOGo/dav/casey@mail.invalid/",
}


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
    who = {"name": "pat"}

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


def test_a_parent_and_an_admin_may_connect_it_and_nobody_sees_the_secret(home):
    client, who, engine, _ = home
    for name, status in (("pat", 200), ("root", 200), ("casey", 403), ("visitor", 403)):
        who["name"] = name
        answer = client.put("/api/mail/mailcow/connection", json=FORM)
        assert answer.status_code == status, (name, answer.text)
        assert "KEY-1" not in answer.text
    who["name"] = "pat"
    assert client.get("/api/mail/mailcow/connection").json()["has_secret"] is True
    with Session(engine) as session:
        assert all("KEY-1" not in (row.value or "") for row in session.exec(select(GlobalSetting)).all())


def test_a_blank_secret_is_kept_only_for_the_same_server_and_sign_in(home):
    client, _who, _engine, internal = home
    client.put("/api/mail/mailcow/connection", json=FORM)
    assert client.put("/api/mail/mailcow/connection", json={**FORM, "secret": "", "own_certificate": True}).status_code == 200
    assert client.put("/api/mail/mailcow/connection", json={**FORM, "secret": "", "url": "https://other.example.com"}).status_code == 422
    assert client.put("/api/mail/mailcow/connection", json={**FORM, "secret": "", "auth": "password", "admin_user": "boss"}).status_code == 422
    assert client.put("/api/mail/mailcow/connection", json={**FORM, "url": "http://mail.example.com"}).status_code == 422
    stored = client.get("/internal/mail/mailcow/casey", headers=internal).json()
    assert stored["connection"] == {"url": FORM["url"], "auth": "key", "admin_user": "", "secret": "KEY-1", "own_certificate": True}
    assert (stored["may_link"], stored["may_manage"]) == (True, False)


def test_the_internal_answer_needs_the_internal_secret(home):
    client, *_ = home
    assert client.get("/internal/mail/mailcow/casey").status_code in (401, 403)
    assert client.post("/internal/mail/mailcow/casey/link", json=BOX).status_code in (401, 403)


def test_linking_twice_keeps_one_account_and_stores_no_plain_password(home):
    client, _who, engine, internal = home
    first = client.post("/internal/mail/mailcow/casey/link", json=BOX, headers=internal)
    assert first.status_code == 200, first.text
    again = client.post("/internal/mail/mailcow/casey/link", json={**BOX, "imap_pass": "new-Horse-8"}, headers=internal)
    assert (first.json()["created"], again.json()["created"], again.json()["id"]) == (True, False, first.json()["id"])
    with Session(engine) as session:
        rows = session.exec(select(UserMailAccount)).all()
        assert [(r.username, r.imap_user, r.label) for r in rows] == [("casey", "casey@mail.invalid", "MailCow")]
        assert "Horse" not in (rows[0].imap_pass_enc or "")
    assert client.post("/internal/mail/mailcow/visitor/link", json=BOX, headers=internal).status_code == 403


def test_disconnecting_keeps_linked_mailboxes(home):
    client, _who, engine, internal = home
    client.put("/api/mail/mailcow/connection", json=FORM)
    client.post("/internal/mail/mailcow/casey/link", json=BOX, headers=internal)
    assert client.delete("/api/mail/mailcow/connection").json()["configured"] is False
    assert client.get("/internal/mail/mailcow/casey", headers=internal).json()["connection"] is None
    with Session(engine) as session:
        assert len(session.exec(select(UserMailAccount)).all()) == 1
