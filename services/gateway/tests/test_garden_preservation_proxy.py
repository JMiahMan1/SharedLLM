"""The canning and reminder routes reach the garden service as the signed-in person."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.gateway import garden_routes
from services.gateway import main as gateway_main
from services.gateway.main import app

BASE = "/api/garden/preservation"
ROUTES = [
    ("GET", "/altitude"),
    ("POST", "/canning/checklist"),
    ("POST", "/canning/checklist/start-timer"),
    ("POST", "/canning/seal-check"),
    ("POST", "/strain-reminder"),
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


@pytest.mark.parametrize("method,path", ROUTES)
def test_routes_carry_the_real_person(calls, method, path):
    headers = {"Authorization": "Bearer kid-key", "X-User-Id": "imposter", "X-Is-Admin": "true"}
    body = {"days": 28} if method == "POST" else None
    assert TestClient(app).request(method, BASE + path, json=body, headers=headers).status_code == 200
    (sent_method, sent_path, _, sent), = calls
    assert (sent_method, sent_path) == (method, "/preservation" + path)
    assert sent["X-User-Id"] == "child"
    assert sent.get("X-Is-Admin") != "true"


@pytest.mark.parametrize("method,path", ROUTES)
def test_routes_need_a_signed_in_person(calls, method, path):
    assert TestClient(app).request(method, BASE + path, json={} if method == "POST" else None).status_code == 401
    assert calls == []
