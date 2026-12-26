"""The household's Audiobookshelf connection, through the gateway.

Admin only: read without the secret, test against the server itself, save only
after it worked, and delete. Nothing here knows a real household or a real
Audiobookshelf server.
"""
import pytest

from services.gateway import main as gateway_main

FORM = {"url": "https://abs.example.com", "auth": "api_key", "admin_user": "", "secret": "GOOD-KEY"}


class _Resp:
    def __init__(self, status=200, payload=None):
        self.status = status
        self._payload = payload if payload is not None else {}

    async def json(self, content_type=None):
        return self._payload


class _CM:
    """An async context manager that yields one response (like aiohttp does)."""

    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *exc):
        return False


class _FakeClient:
    """Fakes Identity and the Audiobookshelf server, recorded by path."""

    def __init__(self):
        self.calls = []
        self.abs_key = "GOOD-KEY"
        self.abs_user = "admin"
        self.abs_user_type = "admin"

    def _handle(self, method, url, **kwargs):
        self.calls.append(
            {"method": method, "url": url, "json": kwargs.get("json"), "headers": kwargs.get("headers") or {}}
        )
        if "/api/auth/audiobookshelf/connection/credentials" in url:
            return _Resp(200, {"configured": True, "audiobookshelf_url": "https://abs.example.com", "audiobookshelf_user": "", "audiobookshelf_pass": "", "audiobookshelf_api_key": self.abs_key})
        if "/api/auth/audiobookshelf/connection" in url:
            return _Resp(200, {"configured": True, "url": "https://abs.example.com", "auth": "api_key", "admin_user": "", "has_secret": True})
        if "/api/me" in url:
            auth = (kwargs.get("headers") or {}).get("Authorization", "")
            if auth == f"Bearer {self.abs_key}":
                return _Resp(200, {"username": self.abs_user, "type": self.abs_user_type, "id": "u1"})
            return _Resp(401, {"detail": "bad key"})
        if "/api/authorize" in url:
            auth = (kwargs.get("headers") or {}).get("Authorization", "")
            if auth == f"Bearer {self.abs_key}":
                return _Resp(200, {"user": {"username": self.abs_user, "type": self.abs_user_type}, "serverSettings": {"version": "2.20.0"}})
            return _Resp(401, {"detail": "bad key"})
        return _Resp(200, {})

    def request(self, method, url, **kwargs):
        return _CM(self._handle(method, url, **kwargs))

    def get(self, url, **kwargs):
        return _CM(self._handle("GET", url, **kwargs))

    def post(self, url, **kwargs):
        return _CM(self._handle("POST", url, **kwargs))

    def put(self, url, **kwargs):
        return _CM(self._handle("PUT", url, **kwargs))

    def delete(self, url, **kwargs):
        return _CM(self._handle("DELETE", url, **kwargs))


class _Ctx:
    def __init__(self, client):
        self._client = client

    async def __aenter__(self):
        return self._client

    async def __aexit__(self, *exc):
        return False


def _wire(mp, fake):
    mp.setattr(gateway_main, "shared_http_client", lambda: _Ctx(fake))


def _admin(mp):
    async def _resolve(api_key):
        return {"user": "alice", "is_admin": True}

    mp.setattr(gateway_main, "_resolve_strict_identity", _resolve)


def _not_admin(mp):
    async def _resolve(api_key):
        return {"user": "kid", "is_admin": False}

    mp.setattr(gateway_main, "_resolve_strict_identity", _resolve)


def test_a_member_cannot_touch_the_connection(client):
    with pytest.MonkeyPatch.context() as mp:
        _not_admin(mp)
        assert client.get("/api/media/audiobookshelf/admin/connection").status_code == 403
        assert client.post("/api/media/audiobookshelf/admin/connection/test", json=FORM).status_code == 403
        assert client.put("/api/media/audiobookshelf/admin/connection", json=FORM).status_code == 403
        assert client.delete("/api/media/audiobookshelf/admin/connection").status_code == 403


def test_read_returns_the_connection_without_its_secret(client):
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, _FakeClient())
        resp = client.get("/api/media/audiobookshelf/admin/connection")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["configured"] is True
    assert "secret" not in body
    assert "GOOD-KEY" not in resp.text


def test_test_reaches_the_server_and_proves_the_key(client):
    fake = _FakeClient()
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, fake)
        resp = client.post("/api/media/audiobookshelf/admin/connection/test", json=FORM)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert fake.abs_user in body["message"]
    assert any(c["url"].endswith("/api/me") for c in fake.calls)


def test_test_refuses_a_bad_key(client):
    fake = _FakeClient()
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, fake)
        resp = client.post("/api/media/audiobookshelf/admin/connection/test", json={**FORM, "secret": "BAD-KEY"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is False
    assert "not accepted" in body["message"]


def test_test_refuses_a_non_admin_key(client):
    fake = _FakeClient()
    fake.abs_user_type = "user"
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, fake)
        resp = client.post("/api/media/audiobookshelf/admin/connection/test", json=FORM)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is False
    assert "administrator" in body["message"].lower()
    assert "administrator" in (body.get("hint") or "").lower()


def test_test_explains_an_unexpected_server_answer(client):
    class _Weird(_FakeClient):
        def _handle(self, method, url, **kwargs):
            if "/api/me" in url:
                return _Resp(500, {"detail": "broken"})
            return super()._handle(method, url, **kwargs)

    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, _Weird())
        resp = client.post("/api/media/audiobookshelf/admin/connection/test", json=FORM)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is False
    assert "500" in body["message"]


def test_test_refuses_a_non_https_address(client):
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, _FakeClient())
        resp = client.post("/api/media/audiobookshelf/admin/connection/test", json={**FORM, "url": "http://abs.example.com"})
    assert resp.status_code == 422, resp.text
    assert "https://" in resp.json()["detail"]


def test_test_refuses_an_internal_address(client):
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, _FakeClient())
        resp = client.post("/api/media/audiobookshelf/admin/connection/test", json={**FORM, "url": "https://127.0.0.1"})
    assert resp.status_code == 422, resp.text


def test_save_tests_first_and_only_saves_when_it_worked(client):
    fake = _FakeClient()
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, fake)
        resp = client.put("/api/media/audiobookshelf/admin/connection", json=FORM)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["configured"] is True
    assert any(c["method"] == "PUT" and "/api/auth/audiobookshelf/connection" in c["url"] for c in fake.calls)
    assert "GOOD-KEY" not in resp.text


def test_save_does_not_write_when_the_test_fails(client):
    fake = _FakeClient()
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, fake)
        resp = client.put("/api/media/audiobookshelf/admin/connection", json={**FORM, "secret": "BAD-KEY"})
    assert resp.status_code == 422, resp.text
    assert not any(c["method"] == "PUT" for c in fake.calls)


def test_delete_forgets_the_connection(client):
    fake = _FakeClient()
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, fake)
        resp = client.delete("/api/media/audiobookshelf/admin/connection")
    assert resp.status_code == 200, resp.text
    assert any(c["method"] == "DELETE" and "/api/auth/audiobookshelf/connection" in c["url"] for c in fake.calls)

def test_save_uses_stored_key_when_secret_blank_and_same_address(client):
    fake = _FakeClient()
    with pytest.MonkeyPatch.context() as mp:
        _admin(mp)
        _wire(mp, fake)
        resp = client.put("/api/media/audiobookshelf/admin/connection", json={**FORM, "secret": ""})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["configured"] is True
