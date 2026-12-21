"""The /api/mail gateway proxy: every route is the caller's own mailbox.

The mail service is faked at ``mail_routes._call`` for the routing tests, and
``_call`` itself is tested against a fake HTTP client. Nothing here reaches a
real mail server, and every address in it is synthetic.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.gateway import mail_routes
from services.gateway import main as gateway_main
from services.gateway.config import MAIL_SVC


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


def test_anonymous_is_refused(monkeypatch):
    """No Bearer token: 401 before anything is asked of the mail service."""
    async def nobody(_key: str):
        return None

    monkeypatch.setattr(gateway_main, "_resolve_strict_identity", nobody)
    with TestClient(gateway_main.app) as anon:
        resp = anon.get("/api/mail/account")
    assert resp.status_code == 401


def test_forwards_only_the_callers_own_username(client, forwarded):
    """A spoofed X-User-Id or admin header is ignored: the token's owner wins."""
    seen, _answers = forwarded
    resp = client.get(
        "/api/mail/account",
        headers={"X-User-Id": "someone-else", "X-Is-Admin": "true", "X-User-Role": "father"},
    )
    assert resp.status_code == 200
    assert [row["user"] for row in seen] == ["testuser"]


def test_admin_cannot_address_another_mailbox(client, forwarded):
    """An admin's query parameter cannot redirect the route to another person."""
    seen, _answers = forwarded
    resp = client.get("/api/mail/folders", params={"user_id": "someone-else", "username": "someone-else"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/folders"
    assert seen[0]["user"] == "testuser"
    assert seen[0]["params"] is None


def test_messages_forwards_a_clamped_page(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/messages", params={"folder": "Archive", "page": -3, "page_size": 9999})
    assert resp.status_code == 200
    row = seen[0]
    assert row["method"] == "GET" and row["path"] == "/messages"
    assert row["params"] == {"folder": "Archive", "page": 1, "page_size": 50}


def test_message_detail_names_the_folder(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/messages/42", params={"folder": "Sent"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/messages/42"
    assert seen[0]["params"] == {"folder": "Sent"}


def test_search_needs_a_query(client, forwarded):
    assert client.get("/api/mail/search").status_code == 422


def test_search_forwards_query_and_folder(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/search", params={"q": "dinner", "folder": "INBOX"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/search"
    assert seen[0]["params"] == {"q": "dinner", "folder": "INBOX"}


def test_connection_check_is_a_post(client, forwarded):
    seen, _answers = forwarded
    assert client.post("/api/mail/connection/test").status_code == 200
    assert seen[0]["method"] == "POST" and seen[0]["path"] == "/connection/test"


# --- _call itself, against a fake HTTP client -------------------------------


class _Response:
    def __init__(self, status: int, body):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class _Request:
    def __init__(self, response, seen, url):
        self._response = response
        self._seen = seen
        self._url = url

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *exc_info):
        return False


class _FakeClient:
    def __init__(self, response, seen):
        self._response = response
        self._seen = seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    def request(self, method, url, **kwargs):
        self._seen.append({"method": method, "url": url, **kwargs})
        if isinstance(self._response, Exception):
            raise self._response
        return _Request(self._response, self._seen, url)


@pytest.fixture()
def http(monkeypatch):
    """Serve one canned upstream answer (or raise one) for mail_routes._call."""
    seen: list[dict] = []
    state: dict = {"response": _Response(200, {})}

    def shared_http_client():
        return _FakeClient(state["response"], seen)

    monkeypatch.setattr(gateway_main, "shared_http_client", shared_http_client)
    return state, seen


async def test_successful_body_drops_secret_keys(http):
    state, _seen = http
    state["response"] = _Response(
        200,
        {
            "linked": True,
            "provider": "mailcow",
            "password": "never",
            "nested": {"token": "never", "api_key": "never", "address": "casey@mail.invalid"},
            "rows": [{"refresh_token": "never", "uid": 4}],
        },
    )
    body = await mail_routes._call("GET", "/account", user="casey")
    assert body == {
        "linked": True,
        "provider": "mailcow",
        "nested": {"address": "casey@mail.invalid"},
        "rows": [{"uid": 4}],
    }


async def test_owner_header_is_the_only_identity_sent(http):
    _state, seen = http
    await mail_routes._call("GET", "/folders", user="casey")
    headers = seen[0]["headers"]
    assert headers["X-User-Id"] == "casey"
    assert seen[0]["url"].endswith("/folders")


async def test_error_detail_with_an_address_is_not_forwarded(http):
    state, _seen = http
    state["response"] = _Response(502, {"detail": "could not reach http://upstream.invalid:993"})
    resp = await mail_routes._call("GET", "/folders", user="casey")
    assert resp.status_code == 502
    assert b"upstream.invalid" not in resp.body
    assert b"The mail service did not answer" in resp.body


async def test_settings_gap_keeps_the_setting_name(http):
    state, _seen = http
    state["response"] = _Response(
        503,
        {"detail": "The mail setting mail_imap_port is not set.", "setting": "mail_imap_port"},
    )
    resp = await mail_routes._call("GET", "/folders", user="casey")
    assert resp.status_code == 503
    assert b"mail_imap_port" in resp.body


async def test_unlinked_mailbox_status_passes_through(http):
    state, _seen = http
    state["response"] = _Response(409, {"detail": "No mailbox is linked to this account yet"})
    resp = await mail_routes._call("GET", "/folders", user="casey")
    assert resp.status_code == 409
    assert b"No mailbox is linked" in resp.body


async def test_unreachable_service_is_a_503_that_names_no_host(http):
    state, _seen = http
    state["response"] = OSError(f"connection refused: {MAIL_SVC}")
    with pytest.raises(Exception) as raised:
        await mail_routes._call("GET", "/folders", user="casey")
    assert getattr(raised.value, "status_code", None) == 503
    assert MAIL_SVC not in str(raised.value.detail)
