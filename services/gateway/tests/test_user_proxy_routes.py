"""The gateway must proxy user create/delete to identity, credentials intact.

The admin UI manages accounts through the gateway only: it POSTs
``/api/users`` to create an account and DELETEs ``/api/users/{username}`` to
remove one (``proxy_create_user`` / ``proxy_delete_user`` in
services/gateway/main.py). Both are thin forwarders -- identity owns the
policy: a non-admin gets 403 "Admin only", an external account is refused,
and a missing or system-default user answers 404/400.

Two failure modes these tests guard:

* **A dropped Authorization header.** Without the caller's token identity
  cannot tell who is asking. It must never receive an invented credential --
  a fabricated default would silently turn every anonymous call into the
  system admin's call.
* **A laundered refusal.** A 403/404 from identity must reach the caller
  unchanged; turning it into a 200 would tell the UI an account was created
  or deleted when nothing happened.

Identity's own accept/reject matrix is tested in the identity suite; the
gateway's only jobs here are to forward the caller's credentials and relay
the verdict.
"""
import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app

CREATED_USER = {
    "id": 5,
    "username": "kid",
    "family_role": "child",
    "is_admin": False,
}

DELETE_RESULT = {"status": "SUCCESS", "services": {"rag": {"ok": True}}, "pending": []}


def _patch_identity(monkeypatch, status=200, payload=None):
    """Capture whatever the gateway forwards to identity.

    ``shared_http_client`` also ships request logs, so a naive capture would be
    overwritten by the logging POST. Only identity-bound calls are recorded.
    """
    captured = {"calls": []}
    identity_svc = str(gateway_main.IDENTITY_SVC)

    class _Resp:
        def __init__(self):
            self.status = status
            self.text = json.dumps(payload if payload is not None else {})

        async def json(self):
            return payload if payload is not None else {}

        async def read(self):
            return json.dumps(payload if payload is not None else {}).encode()

    class _Client:
        async def _record(self, verb, url, **kwargs):
            if url.startswith(identity_svc):
                captured["calls"].append(
                    {
                        "verb": verb,
                        "url": url,
                        "headers": kwargs.get("headers") or {},
                        "json": kwargs.get("json"),
                    }
                )
            return _Resp()

        async def get(self, url, **kw):
            return await self._record("get", url, **kw)

        async def post(self, url, **kw):
            return await self._record("post", url, **kw)

        async def patch(self, url, **kw):
            return await self._record("patch", url, **kw)

        async def put(self, url, **kw):
            return await self._record("put", url, **kw)

        async def delete(self, url, **kw):
            return await self._record("delete", url, **kw)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(gateway_main, "shared_http_client", fake)
    return captured


@pytest.fixture
def client():
    return TestClient(app)


class TestCreateUserRoute:
    def test_creating_a_user_is_not_a_404(self, client, monkeypatch):
        """The route must exist and relay identity's answer, not 404."""
        _patch_identity(monkeypatch, status=201, payload=CREATED_USER)
        r = client.post(
            "/api/users",
            headers={"Authorization": "Bearer parent-token"},
            json={"username": "kid", "family_role": "child"},
        )
        assert r.status_code == 201
        assert r.json() == CREATED_USER

    def test_forwards_the_body_verbatim(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, status=201, payload=CREATED_USER)
        client.post(
            "/api/users",
            headers={"Authorization": "Bearer parent-token"},
            json={"username": "kid", "family_role": "child", "is_admin": False},
        )
        assert cap["calls"][0]["url"] == f"{gateway_main.IDENTITY_SVC}/api/users"
        assert cap["calls"][0]["verb"] == "post"
        assert cap["calls"][0]["json"] == {"username": "kid", "family_role": "child", "is_admin": False}

    def test_forwards_the_callers_own_token(self, client, monkeypatch):
        """Identity decides who may create users from the presented token, so
        it has to travel with the request unchanged."""
        cap = _patch_identity(monkeypatch, status=201, payload=CREATED_USER)
        client.post(
            "/api/users",
            headers={"Authorization": "Bearer parent-token"},
            json={"username": "kid"},
        )
        assert cap["calls"][0]["headers"].get("Authorization") == "Bearer parent-token"

    def test_never_invents_an_identity(self, client, monkeypatch):
        """No token must mean no Authorization header at all. Inventing one
        would make identity answer as the default admin instead of refusing."""
        cap = _patch_identity(monkeypatch, status=201, payload=CREATED_USER)
        client.post("/api/users", json={"username": "kid"})
        assert "Authorization" not in cap["calls"][0]["headers"]

    def test_relays_a_non_admin_refusal(self, client, monkeypatch):
        """Identity answers 403 "Admin only" for a non-admin creator; the
        gateway must not launder that into a 200 the UI would read as success."""
        _patch_identity(monkeypatch, status=403, payload={"detail": "Admin only"})
        r = client.post(
            "/api/users",
            headers={"Authorization": "Bearer non-admin-token"},
            json={"username": "kid"},
        )
        assert r.status_code == 403
        assert r.json()["detail"] == "Admin only"

    def test_relays_an_external_account_refusal(self, client, monkeypatch):
        """An external account is outside the family and may not mint
        accounts; identity's refusal is relayed unchanged."""
        _patch_identity(
            monkeypatch,
            status=403,
            payload={"detail": "External accounts are not allowed to access this route"},
        )
        r = client.post(
            "/api/users",
            headers={"Authorization": "Bearer external-token"},
            json={"username": "guest"},
        )
        assert r.status_code == 403
        assert "External accounts" in r.json()["detail"]


class TestDeleteUserRoute:
    def test_deleting_a_user_is_not_a_404(self, client, monkeypatch):
        _patch_identity(monkeypatch, payload=DELETE_RESULT)
        r = client.delete("/api/users/kid", headers={"Authorization": "Bearer parent-token"})
        assert r.status_code == 200
        assert r.json() == DELETE_RESULT

    def test_forwards_the_username_in_the_path(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DELETE_RESULT)
        client.delete("/api/users/kid", headers={"Authorization": "Bearer parent-token"})
        assert cap["calls"][0]["url"] == f"{gateway_main.IDENTITY_SVC}/api/users/kid"
        assert cap["calls"][0]["verb"] == "delete"

    def test_forwards_the_callers_own_token(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DELETE_RESULT)
        client.delete("/api/users/kid", headers={"Authorization": "Bearer parent-token"})
        assert cap["calls"][0]["headers"].get("Authorization") == "Bearer parent-token"

    def test_never_invents_an_identity(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DELETE_RESULT)
        client.delete("/api/users/kid")
        assert "Authorization" not in cap["calls"][0]["headers"]

    def test_relays_a_non_admin_refusal(self, client, monkeypatch):
        _patch_identity(monkeypatch, status=403, payload={"detail": "Admin only"})
        r = client.delete("/api/users/kid", headers={"Authorization": "Bearer non-admin-token"})
        assert r.status_code == 403
        assert r.json()["detail"] == "Admin only"

    def test_relays_an_external_account_refusal(self, client, monkeypatch):
        _patch_identity(
            monkeypatch,
            status=403,
            payload={"detail": "External accounts are not allowed to access this route"},
        )
        r = client.delete("/api/users/kid", headers={"Authorization": "Bearer external-token"})
        assert r.status_code == 403
        assert "External accounts" in r.json()["detail"]

    def test_relays_a_missing_user_as_404(self, client, monkeypatch):
        """A 404 from identity must survive: the UI distinguishes "no such
        user" from a successful delete."""
        _patch_identity(monkeypatch, status=404, payload={"detail": "User not found"})
        r = client.delete("/api/users/ghost", headers={"Authorization": "Bearer parent-token"})
        assert r.status_code == 404

    def test_relays_the_system_default_refusal(self, client, monkeypatch):
        """Deleting the system default user is refused with 400; the gateway
        relays it rather than reporting success."""
        _patch_identity(monkeypatch, status=400, payload={"detail": "Cannot delete system default user"})
        r = client.delete("/api/users/default", headers={"Authorization": "Bearer parent-token"})
        assert r.status_code == 400
