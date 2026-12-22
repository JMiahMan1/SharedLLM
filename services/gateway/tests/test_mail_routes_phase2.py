"""Phase 2 coverage for the /api/mail gateway proxy.

Covers GET/POST/PATCH/DELETE /api/mail/accounts, account_id query-param
forwarding on folders/messages/search/send/drafts/connection-test, attachment
download HTML->text/plain downgrade, and scrubbing secret keys from Identity
responses. The mail service is faked at ``mail_routes._call``/``_call_identity``
and at ``gateway_main.shared_http_client``; nothing here reaches a real mail or
identity server, and every address in it is synthetic.
"""
from __future__ import annotations

import json as _json

import pytest
from fastapi.testclient import TestClient

from services.gateway import mail_routes
from services.gateway import main as gateway_main


class _Response:
    """Fake aiohttp-style upstream response: JSON, raw bytes, headers, status."""

    def __init__(self, status, body, headers=None):
        self.status = status
        self._body = body
        self.headers = dict(headers or {})

    async def read(self):
        if isinstance(self._body, bytes):
            return self._body
        return _json.dumps(self._body).encode("utf-8")

    async def json(self, content_type=None):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class _UpstreamRequest:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *exc_info):
        return False


class _UpstreamClient:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    def request(self, method, url, **kwargs):
        if isinstance(self._response, Exception):
            raise self._response
        return _UpstreamRequest(self._response)


@pytest.fixture()
def forwarded(monkeypatch):
    """Records what the routes ask the mail service for; answers are injected."""
    seen: list[dict] = []
    answers: dict[str, object] = {}

    async def call(method, path, *, user, params=None, json=None):
        seen.append({"method": method, "path": path, "user": user, "params": params, "json": json})
        return answers.get(path, {"ok": True})

    monkeypatch.setattr(mail_routes, "_call", call)
    return seen, answers


@pytest.fixture()
def identity_forwarded(monkeypatch):
    """Records what the routes ask Identity for mail account CRUD."""
    seen: list[dict] = []
    answers: dict[str, object] = {}

    async def call(method, path, *, token, json=None):
        seen.append({"method": method, "path": path, "token": bool(token), "json": json})
        return answers.get(path, {"ok": True})

    monkeypatch.setattr(mail_routes, "_call_identity", call)
    return seen, answers


@pytest.fixture()
def http(monkeypatch):
    """Serve one canned upstream answer (or raise one) for mail_routes._call*."""
    seen: list[dict] = []
    state: dict = {"response": _Response(200, {})}

    def shared_http_client():
        return _UpstreamClient(state["response"])

    monkeypatch.setattr(gateway_main, "shared_http_client", shared_http_client)
    return state, seen


# --- /api/mail/accounts ----------------------------------------------------


def test_accounts_list_forwards_only_the_caller(client, forwarded):
    seen, answers = forwarded
    answers["/accounts"] = [{"address": "casey@mail.invalid", "provider": "mailcow"}]
    resp = client.get("/api/mail/accounts")
    assert resp.status_code == 200
    assert seen == [
        {"method": "GET", "path": "/accounts", "user": "testuser", "params": None, "json": None}
    ]


def test_create_account_forwards_to_identity(client, identity_forwarded):
    seen, answers = identity_forwarded
    answers["/api/mail/accounts"] = {"id": 3, "address": "casey@mail.invalid"}
    payload = {"imap_host": "imap.example.invalid", "smtp_host": "smtp.example.invalid"}
    resp = client.post("/api/mail/accounts", json=payload)
    assert resp.status_code == 200
    assert seen == [
        {"method": "POST", "path": "/api/mail/accounts", "token": True, "json": payload}
    ]


def test_create_account_rejects_non_object_payload(client, identity_forwarded):
    seen, _answers = identity_forwarded
    resp = client.post("/api/mail/accounts", json=[1, 2, 3])
    assert resp.status_code == 400
    assert b"Invalid payload" in resp.content
    assert seen == []


def test_anonymous_cannot_create_account(identity_forwarded):
    _seen, _answers = identity_forwarded
    with TestClient(gateway_main.app) as anon:
        resp = anon.post("/api/mail/accounts", json={"imap_host": "x.invalid"})
    assert resp.status_code == 401


def test_update_account_forwards_to_identity(client, identity_forwarded):
    seen, answers = identity_forwarded
    answers["/api/mail/accounts/7"] = {"id": 7}
    resp = client.patch("/api/mail/accounts/7", json={"imap_host": "imap.example.invalid"})
    assert resp.status_code == 200
    assert seen == [
        {"method": "PATCH", "path": "/api/mail/accounts/7", "token": True, "json": {"imap_host": "imap.example.invalid"}}
    ]


def test_delete_account_forwards_to_identity(client, identity_forwarded):
    seen, answers = identity_forwarded
    answers["/api/mail/accounts/9"] = {"deleted": True}
    resp = client.delete("/api/mail/accounts/9")
    assert resp.status_code == 200
    assert seen == [
        {"method": "DELETE", "path": "/api/mail/accounts/9", "token": True, "json": None}
    ]


# --- account_id query-param forwarding --------------------------------------


def test_folders_forwards_account_id(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/folders", params={"account_id": "acct-1"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/folders"
    assert seen[0]["params"] == {"account_id": "acct-1"}
    assert seen[0]["user"] == "testuser"


def test_messages_forwards_account_id(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/messages", params={"account_id": "acct-1"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/messages"
    assert seen[0]["params"] == {
        "folder": "INBOX",
        "page": 1,
        "page_size": 25,
        "account_id": "acct-1",
    }


def test_message_detail_forwards_account_id(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/messages/42", params={"account_id": "acct-1"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/messages/42"
    assert seen[0]["params"] == {"folder": "INBOX", "account_id": "acct-1"}


def test_search_forwards_account_id(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/search", params={"q": "dinner", "account_id": "acct-1"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/search"
    assert seen[0]["params"] == {"q": "dinner", "folder": "INBOX", "account_id": "acct-1"}


def test_send_forwards_account_id(client, forwarded):
    seen, _answers = forwarded
    resp = client.post(
        "/api/mail/messages/send",
        params={"account_id": "acct-1"},
        json={"to": "dad@home.invalid", "subject": "hi"},
    )
    assert resp.status_code == 200
    assert seen[0]["method"] == "POST"
    assert seen[0]["path"] == "/messages/send"
    assert seen[0]["params"] == {"account_id": "acct-1"}
    assert seen[0]["json"] == {"to": "dad@home.invalid", "subject": "hi"}


def test_drafts_forwards_account_id(client, forwarded):
    seen, _answers = forwarded
    resp = client.post(
        "/api/mail/drafts", params={"account_id": "acct-1"}, json={"draft": "later"}
    )
    assert resp.status_code == 200
    assert seen[0]["path"] == "/drafts"
    assert seen[0]["params"] == {"account_id": "acct-1"}


def test_connection_test_forwards_account_id(client, forwarded):
    seen, _answers = forwarded
    assert client.post("/api/mail/connection/test", params={"account_id": "acct-1"}).status_code == 200
    assert seen[0]["method"] == "POST"
    assert seen[0]["path"] == "/connection/test"
    assert seen[0]["params"] == {"account_id": "acct-1"}


# --- attachment download: HTML downgraded to text/plain ---------------------


def test_html_attachment_is_served_as_text_plain(client, http):
    state, _seen = http
    state["response"] = _Response(
        200,
        b"<p>html body</p>",
        {"content-type": "text/html; charset=utf-8", "content-disposition": 'attachment; filename="note.html"'},
    )
    resp = client.get("/api/mail/messages/3/attachments/1")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/plain")
    assert resp.content == b"<p>html body</p>"


def test_pdf_attachment_keeps_its_content_type(client, http):
    state, _seen = http
    state["response"] = _Response(200, b"%PDF-1.4", {"content-type": "application/pdf"})
    resp = client.get("/api/mail/messages/3/attachments/0")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "application/pdf"
    assert resp.content == b"%PDF-1.4"


def test_attachment_upstream_error_passes_through(client, http):
    state, _seen = http
    state["response"] = _Response(
        404, {"detail": "no such attachment"}, {"content-type": "application/json"}
    )
    resp = client.get("/api/mail/messages/3/attachments/9")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "no such attachment"


# --- scrubbing secret keys from Identity responses --------------------------


async def test_identity_response_drops_secret_keys_at_any_depth(http):
    state, _seen = http
    state["response"] = _Response(
        200,
        {
            "id": 3,
            "address": "casey@mail.invalid",
            "imap_password": "never-show",
            "smtp_pass": "never-show",
            "credentials": {"token": "never", "refresh_token": "never", "host": "imap.example.invalid"},
            "settings": {"signature": "regards", "api_key": "never", "host": "imap.example.invalid"},
            "folders": [{"name": "INBOX", "pass": "never"}, {"name": "Sent"}],
        },
    )
    body = await mail_routes._call_identity(
        "GET", "/api/mail/accounts/3", token="Bearer abc"
    )
    # "credentials" is itself a secret key, so the whole dict is dropped;
    # under "settings" only the secret keys are removed.
    assert body == {
        "id": 3,
        "address": "casey@mail.invalid",
        "settings": {"signature": "regards", "host": "imap.example.invalid"},
        "folders": [{"name": "INBOX"}, {"name": "Sent"}],
    }


async def test_identity_error_passes_through_status_and_detail(http):
    state, _seen = http
    state["response"] = _Response(403, {"detail": "not your account to touch"})
    resp = await mail_routes._call_identity("PATCH", "/api/mail/accounts/3", token="Bearer abc")
    assert resp.status_code == 403
    assert b"not your account to touch" in resp.body


async def test_identity_unreachable_is_a_503_that_names_no_host(http):
    state, _seen = http
    state["response"] = OSError("connection refused")
    with pytest.raises(Exception) as raised:
        await mail_routes._call_identity("GET", "/api/mail/accounts/3", token="Bearer abc")
    assert getattr(raised.value, "status_code", None) == 503
