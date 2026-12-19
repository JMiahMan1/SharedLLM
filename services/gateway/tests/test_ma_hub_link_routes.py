"""The gateway's admin-only Home Assistant link routes and the OAuth authorize proxy.

"Sign in with Home Assistant" in Music Assistant routes through Jarvis and
HomeHub (docs/UNIFIED_LOGIN.md), so the gateway grew two admin-only windows
onto HomeHub — read the link status, (re)make the link — plus a pass-through
for the unified login's authorize call. HomeHub holds the plugin's login, so
nothing here may ever return a token: these tests pin the shapes, the admin
gate, and the refusal copy, with HomeHub and Identity replaced by stubs.
"""
import types

import pytest

from services.gateway import main as gateway_main


def test_the_link_status_comes_from_homehub(client):
    seen = {}

    async def hub(method, path, *, json=None, **_kwargs):
        seen.update({"method": method, "path": path})
        return 200, {
            "connected": True,
            "hub_url": "http://homehub.example.test:8123",
            "sso_available": True,
        }

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("services.gateway.automation_routes._hub", hub)
        resp = client.get("/api/media/music-assistant/hub-link/status")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert seen == {"method": "GET", "path": "/hub/music_assistant/link_ha/status"}
    assert body["status"] == "SUCCESS"
    assert body["connected"] is True
    assert body["hub_url"] == "http://homehub.example.test:8123"
    # The status never carries a token — only the shape above.
    assert set(body) == {"status", "connected", "hub_url", "sso_available"}


def test_connecting_the_link_passes_the_hub_url_to_homehub(client):
    seen = {}

    async def hub(method, path, *, json=None, **_kwargs):
        seen.update({"method": method, "path": path, "body": json})
        return 200, {"instance_id": "i1", "hub_url": "http://homehub.example.test:8123", "step": "done"}

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("services.gateway.automation_routes._hub", hub)
        resp = client.post(
            "/api/media/music-assistant/hub-link",
            json={"hub_url": "http://homehub.example.test:8123"},
        )

    assert resp.status_code == 200, resp.text
    assert seen["method"] == "POST" and seen["path"] == "/hub/music_assistant/link_ha"
    assert seen["body"] == {"hub_url": "http://homehub.example.test:8123"}
    assert resp.json()["status"] == "SUCCESS"
    assert resp.json()["instance_id"] == "i1"


def test_connecting_without_a_body_still_works(client):
    seen = {}

    async def hub(method, path, *, json=None, **_kwargs):
        seen.update({"body": json})
        return 200, {"instance_id": "i1", "hub_url": "http://homehub.example.test:8123"}

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("services.gateway.automation_routes._hub", hub)
        resp = client.post("/api/media/music-assistant/hub-link")

    assert resp.status_code == 200, resp.text
    assert seen["body"] in ({}, None)


def test_only_admins_may_read_or_make_the_link(client):
    async def not_admin(request):
        return {"user": "kid", "is_admin": False}

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gateway_main, "_acting_identity", not_admin)
        assert client.get("/api/media/music-assistant/hub-link/status").status_code == 403
        assert client.post("/api/media/music-assistant/hub-link", json={}).status_code == 403


def test_a_homehub_that_is_down_is_a_502_that_says_so(client):
    async def hub(*_args, **_kwargs):
        raise RuntimeError("down")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("services.gateway.automation_routes._hub", hub)
        assert client.get("/api/media/music-assistant/hub-link/status").status_code == 502
        resp = client.post("/api/media/music-assistant/hub-link", json={})

    assert resp.status_code == 502
    assert "HomeHub unreachable" in resp.json()["message"]


def test_a_refusal_from_homehub_keeps_its_reason(client):
    async def hub(method, path, *, json=None, **_kwargs):
        return 400, {"detail": "Music Assistant is not configured on this hub"}

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("services.gateway.automation_routes._hub", hub)
        resp = client.post("/api/media/music-assistant/hub-link", json={})

    assert resp.status_code == 400
    assert "not configured" in resp.json()["message"]


# -- the unified login's authorize pass-through --------------------------------------------------

class _FakeIdentity:
    """Stands in for Identity behind the gateway's shared HTTP client."""

    def __init__(self, status=200, payload=None):
        self.status = status
        self._payload = payload if payload is not None else {
            "code": "code-1", "state": "st-1",
            "redirect_uri": "http://homehub.example.test:8123/auth/sso/callback",
            "expires_in": 60, "token_type": "authorization_code",
        }
        self.calls = []

    async def post(self, url, *, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers or {}})
        return types.SimpleNamespace(status=self.status, json=_make_json(self._payload))


def _make_json(payload):
    async def _json():
        return payload
    return _json


def _install_fake_identity(monkeypatch, fake):
    class _Session:
        async def __aenter__(self):
            return fake

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(gateway_main, "shared_http_client", lambda: _Session())


def test_the_authorize_proxy_forwards_the_callers_key_and_body(client, monkeypatch):
    fake = _FakeIdentity()
    _install_fake_identity(monkeypatch, fake)
    body = {
        "client_id": "homehub",
        "redirect_uri": "http://homehub.example.test:8123/auth/sso/callback",
        "state": "st-1",
        "code_challenge": "x" * 43,
        "code_challenge_method": "S256",
    }
    resp = client.post(
        "/api/oauth/authorize",
        json=body,
        headers={"Authorization": "Bearer the-callers-key"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["code"] == "code-1"
    call = fake.calls[0]
    assert call["url"].endswith("/api/oauth/authorize")
    assert call["json"] == body
    # The caller's own key travels to Identity; the answer never echoes it.
    assert call["headers"]["Authorization"] == "Bearer the-callers-key"
    assert "the-callers-key" not in resp.text


def test_the_authorize_proxy_passes_a_refusal_through(client, monkeypatch):
    fake = _FakeIdentity(status=404, payload={"detail": "Unknown client_id 'nope'"})
    _install_fake_identity(monkeypatch, fake)
    resp = client.post(
        "/api/oauth/authorize",
        json={"client_id": "nope", "redirect_uri": "http://x/cb", "state": "s",
              "code_challenge": "x" * 43, "code_challenge_method": "S256"},
        headers={"Authorization": "Bearer k"},
    )
    assert resp.status_code == 404
    assert "Unknown client_id" in resp.json()["detail"]


def test_the_authorize_proxy_answers_a_malformed_body_with_a_400(client, monkeypatch):
    fake = _FakeIdentity()
    _install_fake_identity(monkeypatch, fake)
    resp = client.post(
        "/api/oauth/authorize",
        content=b"{not json",
        headers={"Authorization": "Bearer k", "Content-Type": "application/json"},
    )

    # A body that is not JSON is the caller's error, never a server fault.
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "Request body must be valid JSON"
    # Identity was never asked: the refusal happens before the proxy call
    # (the fake also sees the gateway's own log writes, so check the URL).
    assert all("/api/oauth/authorize" not in c["url"] for c in fake.calls)


def test_the_authorize_proxy_forwards_the_resolved_origin(client, monkeypatch):
    fake = _FakeIdentity()
    _install_fake_identity(monkeypatch, fake)
    body = {
        "client_id": "homehub",
        "redirect_uri": "http://homehub.example.test:8123/auth/sso/callback",
        "state": "st-1",
        "code_challenge": "x" * 43,
        "code_challenge_method": "S256",
    }
    resp = client.post(
        "/api/oauth/authorize",
        json=body,
        headers={"X-Real-IP": "203.0.113.9"},
    )

    assert resp.status_code == 200, resp.text
    headers = fake.calls[0]["headers"]
    # Caddy resolved the browser's address; Identity must see it (with the
    # internal secret that makes Identity believe it) instead of the gateway's.
    assert headers["X-Real-IP"] == "203.0.113.9"
    assert headers["X-Forwarded-For"] == "203.0.113.9"
    assert headers["X-Internal-Secret"] == gateway_main.INTERNAL_SECRET


def test_the_authorize_proxy_invents_no_origin_when_none_resolves(client, monkeypatch):
    fake = _FakeIdentity()
    _install_fake_identity(monkeypatch, fake)
    body = {
        "client_id": "homehub",
        "redirect_uri": "http://homehub.example.test:8123/auth/sso/callback",
        "state": "st-1",
        "code_challenge": "x" * 43,
        "code_challenge_method": "S256",
    }
    # The test client's address ("testclient") is not an IP: nothing may be
    # forwarded as if the browser had one.
    resp = client.post("/api/oauth/authorize", json=body)

    assert resp.status_code == 200, resp.text
    headers = fake.calls[0]["headers"]
    assert "X-Real-IP" not in headers
    assert "X-Internal-Secret" not in headers
