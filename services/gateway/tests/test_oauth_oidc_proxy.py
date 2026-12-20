"""Public gateway proxies for OIDC token, userinfo and discovery.

The gateway exposes the OAuth2/OIDC endpoints publicly (no API-key gate for
these protocol paths): token form posts pass through byte-for-byte with status
and headers preserved, userinfo passes the Bearer header through, and discovery
is available at the standard well-known path. Secrets in the form or headers
are never logged.
"""
import logging

from services.gateway import main as gateway_main


class _FakeResp:
    def __init__(self, status=200, payload=None, headers=None, text_body=""):
        self.status = status
        self._payload = payload
        self.headers = headers or {}
        self._text = text_body

    async def json(self):
        if self._payload is None:
            raise ValueError("no json body")
        return self._payload

    async def text(self):
        return self._text


class _FakeIdentity:
    def __init__(self, *, post_resp=None, get_resp=None):
        self.post_resp = post_resp or _FakeResp(payload={"access_token": "tok", "token_type": "Bearer", "expires_in": 900})
        self.get_resp = get_resp or _FakeResp(payload={"sub": "1"})
        self.calls = []

    async def post(self, url, *, data=None, json=None, headers=None, timeout=None):
        self.calls.append({"method": "POST", "url": url, "data": data, "json": json,
                           "headers": headers or {}})
        return self.post_resp

    async def get(self, url, *, headers=None, timeout=None):
        self.calls.append({"method": "GET", "url": url, "headers": headers or {}})
        return self.get_resp


def _install(monkeypatch, fake):
    class _Session:
        async def __aenter__(self):
            return fake

        async def __aexit__(self, *_args):
            return False

    monkeypatch.setattr(gateway_main, "shared_http_client", lambda: _Session())


def test_token_proxy_forwards_form_body_auth_origin_and_response_headers(client, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    secret = "gateway-test-secret-value"
    fake = _FakeIdentity(post_resp=_FakeResp(
        status=200,
        payload={"access_token": "signed", "token_type": "Bearer", "expires_in": 900, "id_token": "id"},
        headers={"Cache-Control": "no-store", "X-Not-Forwarded": "hidden"},
    ))
    _install(monkeypatch, fake)
    raw = f"grant_type=authorization_code&code=code-1&redirect_uri=https%3A%2F%2Fmail.example.test%2Fcb&client_id=mailcow&client_secret={secret}"
    resp = client.post(
        "/api/oauth/token",
        content=raw.encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Authorization": "Basic bWFpbGNvdzpzZWNyZXQ=",
            "X-Real-IP": "203.0.113.50",
        },
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["access_token"] == "signed"
    assert resp.headers.get("Cache-Control") == "no-store"
    assert "X-Not-Forwarded" not in resp.headers
    call = fake.calls[0]
    assert call["method"] == "POST"
    assert call["url"].endswith("/api/oauth/token")
    assert call["data"] == raw.encode("utf-8")
    assert call["json"] is None
    headers = call["headers"]
    assert headers["Content-Type"] == "application/x-www-form-urlencoded"
    assert headers["Authorization"] == "Basic bWFpbGNvdzpzZWNyZXQ="
    assert headers["X-Real-IP"] == "203.0.113.50"
    assert headers["X-Forwarded-For"] == "203.0.113.50"
    assert headers["X-Internal-Secret"] == gateway_main.INTERNAL_SECRET
    assert secret not in caplog.text
    assert "bWFpbGNvdzpzZWNyZXQ=" not in caplog.text
    assert secret not in resp.text


def test_token_proxy_preserves_error_status_body_and_www_authenticate(client, monkeypatch):
    secret = "wrong-gateway-secret"
    fake = _FakeIdentity(post_resp=_FakeResp(
        status=401,
        payload={"error": "invalid_client", "error_description": "Invalid client credentials"},
        headers={"Cache-Control": "no-store", "WWW-Authenticate": 'Basic realm="jarvis-oauth"'},
    ))
    _install(monkeypatch, fake)
    resp = client.post(
        "/api/oauth/token",
        data={"grant_type": "authorization_code", "code": "c", "client_secret": secret},
    )
    assert resp.status_code == 401, resp.text
    assert resp.json()["error"] == "invalid_client"
    assert resp.headers.get("Cache-Control") == "no-store"
    assert resp.headers.get("WWW-Authenticate") == 'Basic realm="jarvis-oauth"'
    assert secret not in resp.text


def test_userinfo_proxy_forwards_bearer_and_preserves_401_challenge(client, monkeypatch):
    fake = _FakeIdentity(get_resp=_FakeResp(
        status=200,
        payload={"sub": "1", "email": "user@example.test", "email_verified": True},
        headers={"Cache-Control": "no-store"},
    ))
    _install(monkeypatch, fake)
    resp = client.get("/api/oauth/userinfo", headers={"Authorization": "Bearer user-access-token"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["email"] == "user@example.test"
    call = fake.calls[0]
    assert call["method"] == "GET"
    assert call["url"].endswith("/api/oauth/userinfo")
    assert call["headers"]["Authorization"] == "Bearer user-access-token"

    fake.get_resp = _FakeResp(
        status=401,
        payload={"detail": "A Bearer access token is required"},
        headers={"WWW-Authenticate": "Bearer"},
    )
    refused = client.get("/api/oauth/userinfo", headers={"Authorization": ""})
    assert refused.status_code == 401, refused.text
    assert refused.headers.get("WWW-Authenticate") == "Bearer"
    assert refused.json()["detail"] == "A Bearer access token is required"


def test_openid_discovery_is_public_on_both_gateway_paths(client, monkeypatch):
    doc = {
        "issuer": "https://identity.example.test",
        "authorization_endpoint": "https://identity.example.test/oauth/authorize",
        "token_endpoint": "https://identity.example.test/api/oauth/token",
        "userinfo_endpoint": "https://identity.example.test/api/oauth/userinfo",
    }
    fake = _FakeIdentity(get_resp=_FakeResp(status=200, payload=doc, headers={"Cache-Control": "no-store"}))
    _install(monkeypatch, fake)
    for path in ("/.well-known/openid-configuration", "/api/oauth/.well-known/openid-configuration"):
        resp = client.get(path)
        assert resp.status_code == 200, resp.text
        assert resp.json() == doc
        assert resp.headers.get("Cache-Control") == "no-store"
        call = fake.calls[-1]
        assert call["method"] == "GET"
        assert call["url"].endswith("/.well-known/openid-configuration")
