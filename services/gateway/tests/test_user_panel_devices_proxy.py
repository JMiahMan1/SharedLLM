"""The gateway must proxy every /api/user-panel route.

The phones only ever talk to the gateway. Identity serving these routes is
therefore not enough: without a gateway route the register call 404s, the
``Device`` table stays empty, and the server cannot answer "which build is this
device on?".

That is not hypothetical. This exact gap shipped once -- identity had all six
routes, the gateway had none, and 33 identity-side tests all passed while
self-registration was dead in production. It is the same mistake as the missing
``/api/users/sharing-recipients`` route, which also only surfaced under a live
non-admin probe. Hence the emphasis here: the tests assert the *gateway* has
each route, not that identity has one.
"""
import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app


def _patch_identity(monkeypatch, status=200, payload=None):
    """Capture what the gateway forwards to identity.

    Only identity-bound calls are recorded: ``shared_http_client`` is also used
    by the request-logging POST, which shares the client and would otherwise
    overwrite the capture.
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
                        "params": kwargs.get("params"),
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


DEVICE = {
    "device_key": "abc12345-1234-5678-9012-abcdefabcdef",
    "kind": "phone",
    "registered_by": "self",
    "owner_username": "alex",
    "app_build": "25",
}


class TestRegisterRoute:
    def test_registering_a_phone_is_not_a_404(self, client, monkeypatch):
        """The regression: this answered 404 while identity served it fine."""
        _patch_identity(monkeypatch, payload=DEVICE)
        r = client.post(
            "/api/user-panel/devices/register",
            json={"device_key": DEVICE["device_key"], "app_build": "25"},
        )
        assert r.status_code == 200
        assert r.json() == DEVICE

    def test_forwards_the_body_to_identity(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DEVICE)
        client.post(
            "/api/user-panel/devices/register",
            json={"device_key": DEVICE["device_key"], "model": "Pixel 7", "os_version": "14"},
        )
        assert cap["calls"][0]["url"].endswith("/api/user-panel/devices/register")
        assert cap["calls"][0]["json"]["model"] == "Pixel 7"
        assert cap["calls"][0]["json"]["os_version"] == "14"

    def test_forwards_the_callers_own_token(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DEVICE)
        client.post(
            "/api/user-panel/devices/register",
            headers={"Authorization": "Bearer alex-token"},
            json={"device_key": DEVICE["device_key"]},
        )
        assert cap["calls"][0]["headers"].get("Authorization") == "Bearer alex-token"

    def test_never_invents_an_identity(self, client, monkeypatch):
        """Inventing one would register the device against the default admin."""
        cap = _patch_identity(monkeypatch, payload=DEVICE)
        client.post(
            "/api/user-panel/devices/register",
            json={"device_key": DEVICE["device_key"]},
        )
        assert "Authorization" not in cap["calls"][0]["headers"]


class TestListingAndAdminRoutes:
    def test_lists_devices(self, client, monkeypatch):
        _patch_identity(monkeypatch, payload=[DEVICE])
        r = client.get("/api/user-panel/devices")
        assert r.status_code == 200
        assert r.json() == [DEVICE]

    def test_creates_a_device(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload={**DEVICE, "kind": "assistant"})
        r = client.post("/api/user-panel/devices", json={"device_key": "k", "kind": "assistant"})
        assert r.status_code == 200
        assert cap["calls"][0]["verb"] == "post"

    def test_assigns_a_device(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DEVICE)
        r = client.patch("/api/user-panel/devices/abc", json={"owner_username": "sam"})
        assert r.status_code == 200
        assert cap["calls"][0]["verb"] == "patch"
        assert cap["calls"][0]["url"].endswith("/api/user-panel/devices/abc")

    def test_reports_capabilities(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DEVICE)
        r = client.post(
            "/api/user-panel/devices/abc/capabilities",
            json={"capabilities": {"climate": True}},
        )
        assert r.status_code == 200
        assert cap["calls"][0]["url"].endswith("/api/user-panel/devices/abc/capabilities")


class TestTelemetryRoute:
    def test_ingests_telemetry(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload={"written": 2, "rejected": []})
        r = client.post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": "abc", "events": [{"event": "app_open"}]},
        )
        assert r.status_code == 200
        assert r.json()["written"] == 2
        assert cap["calls"][0]["url"].endswith("/api/user-panel/devices/telemetry")

    # The {device_key} PATCH would otherwise swallow this: a POST to
    # /devices/telemetry must not be read as a request about a device whose
    # key is literally "telemetry".
    def test_telemetry_is_not_captured_as_a_device_key(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload={"written": 0, "rejected": []})
        client.post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": "abc", "events": []},
        )
        forwarded = cap["calls"]
        assert len(forwarded) == 1
        assert forwarded[0]["url"].endswith("/devices/telemetry")
        assert "/devices/telemetry/capabilities" not in forwarded[0]["url"]


class TestRefusalsAreRelayed:
    def test_relays_a_403_from_identity(self, client, monkeypatch):
        """An admin-only refusal must not become a 200, or the UI would think an
        unauthorised registration succeeded."""
        _patch_identity(monkeypatch, status=403, payload={"detail": "Admin only"})
        r = client.post("/api/user-panel/devices", json={"device_key": "k", "kind": "light"})
        assert r.status_code == 403

    def test_relays_a_409_from_identity(self, client, monkeypatch):
        _patch_identity(monkeypatch, status=409, payload={"detail": "already registered"})
        r = client.post(
            "/api/user-panel/devices/register", json={"device_key": DEVICE["device_key"]}
        )
        assert r.status_code == 409


def test_battery_history_is_proxied_with_the_callers_token(client, monkeypatch):
    cap = _patch_identity(monkeypatch, payload=[{"at": "2026-10-06T10:00:00", "pct": 80.0}])
    r = client.get("/api/user-panel/devices/esphome:744dbd2c9728/battery?hours=48",
                   headers={"Authorization": "Bearer alex-token"})
    assert r.status_code == 200
    assert cap["calls"][0]["url"].endswith("/api/user-panel/devices/esphome:744dbd2c9728/battery")
    assert cap["calls"][0]["headers"].get("Authorization") == "Bearer alex-token"


class TestWindowsAgentKeyRoute:
    """The family PC installer mints its device key through the gateway.

    install.ps1 talks only to the public hub address, which routes /api/* to
    the gateway. Identity served the mint route; the gateway did not, so every
    Windows enrolment stopped at "mint this PC's key" with a 404.
    """

    def test_minting_a_pc_key_is_not_a_404(self, client, monkeypatch):
        minted = {"agent_key": "wg_fake", "device_key": "windows-test-guid", "owner_username": "kid", "kind": "windows-pc"}
        cap = _patch_identity(monkeypatch, payload=minted)
        r = client.post(
            "/api/user-panel/devices/windows-test-guid/agent-key",
            headers={"Authorization": "Bearer parent-token"},
        )
        assert r.status_code == 200
        assert r.json()["agent_key"] == "wg_fake"
        assert cap["calls"][0]["verb"] == "post"
        assert cap["calls"][0]["url"].endswith("/api/user-panel/devices/windows-test-guid/agent-key")
        assert cap["calls"][0]["headers"].get("Authorization") == "Bearer parent-token"

    def test_a_refusal_is_relayed(self, client, monkeypatch):
        _patch_identity(monkeypatch, status=403, payload={"detail": "Admin only"})
        r = client.post("/api/user-panel/devices/windows-test-guid/agent-key")
        assert r.status_code == 403


class TestAdminDeviceIdentityRoutes:
    """Merge, delete and duplicate suggestions must reach identity through us."""

    def test_duplicate_suggestions_are_not_a_404(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload={"pairs": []})
        r = client.get("/api/admin/devices/duplicates", headers={"Authorization": "Bearer parent-token"})
        assert r.status_code == 200
        assert r.json() == {"pairs": []}
        assert cap["calls"][0]["verb"] == "get"
        assert cap["calls"][0]["url"].endswith("/api/admin/devices/duplicates")
        assert cap["calls"][0]["headers"].get("Authorization") == "Bearer parent-token"

    def test_merge_forwards_both_keys(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DEVICE)
        r = client.post(
            "/api/admin/devices/merge",
            headers={"Authorization": "Bearer parent-token"},
            json={"keep_key": "new-key", "merge_key": "old-key"},
        )
        assert r.status_code == 200
        assert cap["calls"][0]["verb"] == "post"
        assert cap["calls"][0]["url"].endswith("/api/admin/devices/merge")
        assert cap["calls"][0]["json"] == {"keep_key": "new-key", "merge_key": "old-key"}

    def test_delete_requires_and_forwards_confirmation(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload={"status": "deleted"})
        r = client.delete(
            "/api/admin/devices/old-key?confirm=true", headers={"Authorization": "Bearer parent-token"}
        )
        assert r.status_code == 200
        assert cap["calls"][0]["verb"] == "delete"
        assert cap["calls"][0]["url"].endswith("/api/admin/devices/old-key")
        assert cap["calls"][0]["params"] == {"confirm": "true"}


class TestForwardedClientIp:
    def test_registration_passes_the_origin_and_internal_secret(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=DEVICE)
        client.post(
            "/api/user-panel/devices/register",
            json={"device_key": DEVICE["device_key"]},
            headers={"X-Real-IP": "192.168.1.5", "X-Forwarded-For": "10.9.9.9"},
        )
        headers = cap["calls"][0]["headers"]
        assert headers["X-Real-IP"] == "192.168.1.5"
        assert headers["X-Forwarded-For"] == "192.168.1.5"
        assert headers["X-Internal-Secret"] == gateway_main.INTERNAL_SECRET

    def test_telemetry_passes_the_origin_too(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload={"written": 0, "rejected": []})
        client.post(
            "/api/user-panel/devices/telemetry",
            json={"device_key": DEVICE["device_key"], "events": []},
            headers={"X-Forwarded-For": "172.16.0.8, 10.0.0.1"},
        )
        headers = cap["calls"][0]["headers"]
        assert headers["X-Real-IP"] == "172.16.0.8"
        assert headers["X-Internal-Secret"] == gateway_main.INTERNAL_SECRET

    def test_other_device_routes_do_not_carry_the_internal_secret(self, client, monkeypatch):
        cap = _patch_identity(monkeypatch, payload=[DEVICE])
        client.get("/api/user-panel/devices")
        assert "X-Internal-Secret" not in cap["calls"][0]["headers"]
