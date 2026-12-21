"""The gateway's Echo health routes: admin only, and proxied to the hub with the internal secret.

The hub is faked at ``automation_routes._hub`` (it records each call), as the automation route tests do;
identity is faked as in the camera tests. The snapshot values are made up.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.gateway import automation_routes
from services.gateway import main as gateway_main

SNAPSHOT = {
    "supported": True, "device_id": "dev-echo", "entry_id": "entry-echo", "name": "Echo Kitchen",
    "severity": "degraded", "reasons": ["HomeHub does not hold its arbitration network key."],
    "checked_at": "2026-01-01T00:00:00Z", "reachable": True,
    "firmware": {"version": "2026.11.1", "model": "hassmic.echo-dot-assist"},
    "online_updates": {"available": False, "installed_version": "2026.11.1", "latest_version": None},
    "wake": {"engine": "microwakeword", "engine_label": "microWakeWord", "installed_models": ["hey_jarvis"],
             "wanted_models": ["hey_jarvis"], "missing_models": [], "sensitivity": "standard",
             "sensitivity_label": "Standard", "models_reason": None, "sensitivity_reason": None,
             "online_updates": "release", "last_detection": None},
    "arbitration": {"in_network": False, "logged_in": True},
    "microphone": {"state": "off", "reason": None, "dead_since": None, "last_automatic_reboot": None},
    "network": {"host": "192.168.10.21", "port": 6053, "has_web_login": True},
    "restarts": {"supported": True, "connected": True, "last": None, "counts_24h": {"restart": 0},
                 "reset_reason": None, "uptime": 100.0, "missing_sensors": []},
    "errors": [],
}


@pytest.fixture
def hub(monkeypatch):
    """``seen`` records (method, path); ``answers`` overrides by path."""
    seen: list[tuple[str, str]] = []
    answers: dict[str, tuple[int, object]] = {}

    async def call(method, path, *, creds=None, params=None, json=None, timeout=None, request=None):
        assert creds is None, "an Echo's health is an admin read: it goes with the internal secret"
        seen.append((method, path))
        return answers.get(path, (200, SNAPSHOT))

    monkeypatch.setattr(automation_routes, "_hub", call)
    return seen, answers


ADMIN = {"sub": "admin-user", "is_admin": True}


@pytest.fixture
def client(monkeypatch):
    async def check(request):
        return ADMIN

    monkeypatch.setattr(gateway_main, "_require_admin", check)
    return TestClient(gateway_main.app)


def _refuse(request):
    from fastapi import HTTPException

    raise HTTPException(status_code=403, detail="Admins only")


def test_the_snapshot_is_forwarded_and_returned_unchanged(hub, client):
    seen, _answers = hub
    r = client.get("/api/homehub/devices/dev-echo/hassmic")
    assert r.status_code == 200
    assert r.json() == SNAPSHOT
    assert seen == [("GET", "/hub/devices/dev-echo/hassmic")]


def test_every_echo_is_listed(hub, client):
    seen, answers = hub
    listed = {"devices": [SNAPSHOT], "checked_at": "2026-01-01T00:00:00Z"}
    answers["/hub/hassmic/health"] = (200, listed)
    r = client.get("/api/homehub/hassmic/health")
    assert r.status_code == 200
    assert r.json() == listed
    assert seen == [("GET", "/hub/hassmic/health")]


def test_refresh_is_forwarded_as_a_post(hub, client):
    seen, answers = hub
    answers["/hub/devices/dev-echo/hassmic/refresh"] = (200, {**SNAPSHOT, "refreshing": True})
    r = client.post("/api/homehub/devices/dev-echo/hassmic/refresh")
    assert r.status_code == 200
    assert r.json()["refreshing"] is True
    assert seen == [("POST", "/hub/devices/dev-echo/hassmic/refresh")]


def test_a_device_that_is_not_an_echo_is_passed_through_unsupported(hub, client):
    _seen, answers = hub
    answers["/hub/devices/dev-lamp/hassmic"] = (200, {"supported": False, "device_id": "dev-lamp"})
    body = client.get("/api/homehub/devices/dev-lamp/hassmic").json()
    assert body == {"supported": False, "device_id": "dev-lamp"}


def test_a_hub_that_does_not_answer_is_reported_as_a_failure(hub, client):
    _seen, answers = hub
    answers["/hub/devices/dev-echo/hassmic"] = (503, {"status": "error", "message": "unavailable"})
    r = client.get("/api/homehub/devices/dev-echo/hassmic")
    assert r.status_code == 503, "a hub that is off keeps its own answer, as every other admin read does"
    assert r.json().get("detail") == "unavailable"


def test_an_unexpected_hub_answer_is_a_502(hub, client):
    _seen, answers = hub
    answers["/hub/devices/dev-echo/hassmic"] = (500, {"status": "error", "message": "boom"})
    r = client.get("/api/homehub/devices/dev-echo/hassmic")
    assert r.status_code == 502


@pytest.mark.parametrize("method,path", [
    ("get", "/api/homehub/devices/dev-echo/hassmic"),
    ("get", "/api/homehub/hassmic/health"),
    ("post", "/api/homehub/devices/dev-echo/hassmic/refresh"),
])
def test_every_route_is_admins_only(monkeypatch, hub, method, path):
    seen, _answers = hub
    monkeypatch.setattr(gateway_main, "_require_admin", _refuse)
    client = TestClient(gateway_main.app)
    r = getattr(client, method)(path)
    assert r.status_code in (401, 403), (method, path, r.status_code)
    assert seen == [], "nothing reaches the hub for a caller who is not an admin"
