"""The root-cellar curing routes reach the garden service as the signed-in person."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.gateway import garden_routes
from services.gateway import main as gateway_main
from services.gateway.main import app

BASE = "/api/garden/curing"
ROUTES = [
    ("GET", ""),
    ("GET", "/profiles"),
    ("POST", ""),
    ("PATCH", "/abc123"),
    ("DELETE", "/abc123"),
]


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def acting_identity(request):
        if request.headers.get("Authorization") == "Bearer kid-key":
            return {"user": "child", "is_admin": False, "family_role": "child"}
        return None

    async def call(method, path, *, params=None, json=None, headers=None, request=None):
        seen.append((method, path, json, dict(headers or {})))
        return {"ok": True}

    monkeypatch.setattr(gateway_main, "_acting_identity", acting_identity)
    monkeypatch.setattr(garden_routes, "_call", call)
    return seen


@pytest.mark.parametrize("method,suffix", ROUTES)
def test_curing_routes_carry_the_real_person(calls, method, suffix):
    headers = {"Authorization": "Bearer kid-key", "X-User-Id": "imposter", "X-Is-Admin": "true"}
    body = {"crop": "Garlic"} if method in ("POST", "PATCH") else None
    resp = TestClient(app).request(method, BASE + suffix, json=body, headers=headers)
    assert resp.status_code == 200
    (sent_method, sent_path, _, sent), = calls
    assert (sent_method, sent_path) == (method, "/curing" + suffix)
    assert sent["X-User-Id"] == "child"
    assert sent.get("X-Is-Admin") != "true"


@pytest.mark.parametrize("method,suffix", ROUTES)
def test_curing_routes_need_a_signed_in_person(calls, method, suffix):
    body = {"crop": "Garlic"} if method in ("POST", "PATCH") else None
    resp = TestClient(app).request(method, BASE + suffix, json=body, headers=headers)
    assert resp.status_code == 401
    assert calls == []
