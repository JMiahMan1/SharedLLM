"""services/gateway/vacuum_routes.py: the vacuum room-mapping proxy to HomeHub."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services.gateway import automation_routes


@pytest.fixture
def client():
    from services.gateway.main import app

    return TestClient(app)


@pytest.fixture
def authed(monkeypatch):
    async def _always(request):
        return "someone"

    monkeypatch.setattr("services.gateway.main._require_authenticated", _always)


@pytest.fixture
def admin(monkeypatch):
    async def _always_admin(request):
        return "admin"

    monkeypatch.setattr(automation_routes, "_admin", _always_admin)


@pytest.fixture
def hub(monkeypatch):
    seen = []

    async def call(method, path, *, creds=None, params=None, json=None, timeout=None,
                   request=None):
        seen.append((method, path, json))
        if path == "/hub/vacuum/rooms":
            return 200, {"vacuums": [], "areas": []}
        if path == "/hub/vacuum/rooms/vacuum.living_room":
            return 200, {"entity_id": "vacuum.living_room", "area_map": {"kitchen": 3}}
        if path.endswith("/test_segment"):
            return 200, {"ok": True}
        return 404, {"detail": "unknown vacuum"}

    monkeypatch.setattr(automation_routes, "_hub", call)
    return seen


def test_list_requires_authentication(client, monkeypatch):
    async def refuse(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    monkeypatch.setattr("services.gateway.main._require_authenticated", refuse)
    assert client.get("/api/homehub/vacuum").status_code == 401


def test_get_requires_authentication(client, monkeypatch):
    async def refuse(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    monkeypatch.setattr("services.gateway.main._require_authenticated", refuse)
    assert client.get("/api/homehub/vacuum/vacuum.living_room").status_code == 401


def test_list_proxies_to_hub(client, authed, hub):
    resp = client.get("/api/homehub/vacuum")
    assert resp.status_code == 200
    assert resp.json() == {"vacuums": [], "areas": []}
    assert hub[-1] == ("GET", "/hub/vacuum/rooms", None)


def test_get_proxies_to_hub(client, authed, hub):
    resp = client.get("/api/homehub/vacuum/vacuum.living_room")
    assert resp.status_code == 200
    assert resp.json()["area_map"] == {"kitchen": 3}
    assert hub[-1] == ("GET", "/hub/vacuum/rooms/vacuum.living_room", None)


def test_get_unknown_is_404(client, authed, hub):
    resp = client.get("/api/homehub/vacuum/vacuum.missing")
    assert resp.status_code == 404


def test_update_requires_admin(client, authed, hub, monkeypatch):
    async def refuse(request):
        raise HTTPException(status_code=403, detail="Admin only")

    monkeypatch.setattr(automation_routes, "_admin", refuse)
    assert client.put("/api/homehub/vacuum/vacuum.living_room",
                      json={"area_map": {"kitchen": 3}}).status_code == 403


def test_update_proxies_json(client, authed, admin, hub):
    resp = client.put("/api/homehub/vacuum/vacuum.living_room",
                      json={"area_map": {"kitchen": 3}, "ble_auto_learn": False})
    assert resp.status_code == 200
    assert hub[-1] == ("PUT", "/hub/vacuum/rooms/vacuum.living_room",
                       {"area_map": {"kitchen": 3}, "ble_auto_learn": False})


def test_update_rejects_non_object(client, authed, admin):
    assert client.put("/api/homehub/vacuum/vacuum.living_room", json=[1, 2]).status_code == 400


def test_test_segment_requires_admin(client, authed, monkeypatch):
    async def refuse(request):
        raise HTTPException(status_code=403, detail="Admin only")

    monkeypatch.setattr(automation_routes, "_admin", refuse)
    assert client.post("/api/homehub/vacuum/vacuum.living_room/test_segment",
                       json={"segment_id": 3}).status_code == 403


def test_test_segment_proxies_body(client, authed, admin, hub):
    resp = client.post("/api/homehub/vacuum/vacuum.living_room/test_segment",
                       json={"segment_id": 3})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    assert hub[-1] == ("POST", "/hub/vacuum/rooms/vacuum.living_room/test_segment",
                       {"segment_id": 3})


def test_test_segment_rejects_non_object(client, authed, admin):
    assert client.post("/api/homehub/vacuum/vacuum.living_room/test_segment",
                       json="nope").status_code == 400
