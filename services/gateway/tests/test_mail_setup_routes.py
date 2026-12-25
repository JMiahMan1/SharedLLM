"""The gateway's mail setup routes: who asks, what is forwarded, and what may come back."""
from __future__ import annotations

import pytest

from services.gateway.tests.test_mail_routes_phase2 import (  # noqa: F401 - fixtures
    _Response,
    forwarded,
    http,
    identity_forwarded,
)


@pytest.mark.parametrize(
    ("method", "path", "upstream"),
    [
        ("POST", "/api/mail/accounts/test", "/accounts/test"),
        ("POST", "/api/mail/accounts/test-mail", "/accounts/test-mail"),
        ("POST", "/api/mail/accounts/discover", "/accounts/discover"),
        ("POST", "/api/mail/mailcow/connection/test", "/mailcow/test"),
        ("POST", "/api/mail/mailcow/link", "/mailcow/link"),
    ],
)
def test_setup_calls_go_out_as_the_caller(client, forwarded, method, path, upstream):  # noqa: F811
    seen, _answers = forwarded
    assert client.request(method, path, json={"address": "casey@mail.invalid", "user": "robin"}).status_code == 200
    assert [(call["method"], call["path"], call["user"]) for call in seen] == [(method, upstream, "testuser")]
    assert client.request(method, path, json=["x"]).status_code == 400


def test_the_overview_is_asked_for_as_its_caller(client, forwarded):  # noqa: F811
    seen, answers = forwarded
    answers["/mailcow/overview"] = {"configured": True, "url": "https://mail.example.com", "parts": {"queue": {"ok": True, "data": {"waiting": 1}}}}
    assert client.get("/api/mail/mailcow/overview").status_code == 200
    assert seen == [{"method": "GET", "path": "/mailcow/overview", "user": "testuser", "params": None, "json": None}]
    assert client.get("/api/mail/mailcow/overview").json()["parts"]["queue"]["data"]["waiting"] == 1


def test_the_connection_is_saved_only_after_it_worked(client, forwarded, identity_forwarded):  # noqa: F811
    _seen, answers = forwarded
    saved, _ = identity_forwarded
    form = {"url": "mail.example.com", "auth": "key", "secret": "K-1"}
    answers["/mailcow/test"] = {"ok": False, "message": "The API key is wrong", "hint": "Copy it again.", "code": "key"}
    refused = client.put("/api/mail/mailcow/connection", json=form)
    assert refused.status_code == 422
    assert refused.json()["detail"] == "The API key is wrong"
    assert saved == []
    answers["/mailcow/test"] = {"ok": True, "url": "https://mail.example.com", "version": "2026-11", "mailboxes": 3}
    assert client.put("/api/mail/mailcow/connection", json=form).status_code == 200
    assert saved[0]["json"] == {**form, "url": "https://mail.example.com"}


def test_a_refused_role_never_reaches_identity(client, http, identity_forwarded):  # noqa: F811
    state, _ = http
    saved, _ = identity_forwarded
    state["response"] = _Response(403, {"detail": "Only an admin or a parent can set up MailCow"})
    assert client.put("/api/mail/mailcow/connection", json={"url": "x"}).status_code == 403
    assert saved == []


def test_no_secret_comes_back_and_hints_stay_readable(client, http):  # noqa: F811
    state, _ = http
    state["response"] = _Response(200, {"ok": False, "secret": "s", "results": [{"protocol": "imap", "imap_pass": "p", "steps": [{"hint": "Use STARTTLS on port 587"}]}]})
    answer = client.post("/api/mail/accounts/test", json={})
    assert answer.json() == {"ok": False, "results": [{"protocol": "imap", "steps": [{"hint": "Use STARTTLS on port 587"}]}]}


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/api/mail/mailcow/mailboxes"),
        ("GET", "/api/mail/mailcow/overview"),
        ("GET", "/api/mail/mailcow/connection"),
        ("DELETE", "/api/mail/mailcow/connection"),
        ("PUT", "/api/mail/mailcow/connection"),
        ("POST", "/api/mail/mailcow/link"),
        ("POST", "/api/mail/accounts/test"),
    ],
)
def test_strangers_are_turned_away(method, path):
    from fastapi.testclient import TestClient

    from services.gateway import main as gateway_main

    stranger = TestClient(gateway_main.app)
    assert stranger.request(method, path, json={} if method in ("PUT", "POST") else None).status_code == 401
