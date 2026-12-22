"""Garden herbal proxy routes: proxies /api/garden/herbal* to
the Garden service, forwarding X-Internal-Secret and user/role headers.

Identity is resolved exclusively via gateway._acting_identity (Bearer token),
never from client-supplied headers, so clients cannot spoof admin or role
claims.
"""
from __future__ import annotations

import pytest
from fastapi.responses import Response
from fastapi.testclient import TestClient

from services.gateway import garden_routes
from services.gateway import main as gateway_main
from services.gateway.main import app

ADMIN_HEADERS = {
    "Authorization": "Bearer admin-key",
    # Client-supplied role headers are intentionally spoofed/wrong to verify
    # the proxy ignores them and resolves identity from the Bearer token only.
    "X-User-Id": "imposter",
    "X-User-Role": "child",
    "X-Is-Admin": "true",
    "X-Family-Manage": "false",
}
KID_HEADERS = {
    "Authorization": "Bearer kid-key",
    "X-User-Id": "child",
    "X-User-Role": "child",
    "X-Is-Admin": "false",
    "X-Family-Manage": "false",
}


@pytest.fixture
def calls(monkeypatch):
    class Seen(list):
        pass

    seen = Seen()

    # Resolve identity from Bearer token only (never from client headers).
    async def acting_identity(request):
        auth = request.headers.get("Authorization")
        if auth == "Bearer admin-key":
            return {"user": "mother", "is_admin": True, "family_role": "mother"}
        if auth == "Bearer kid-key":
            return {"user": "child", "is_admin": False, "family_role": "child"}
        return None

    # The mock _call: returns different responses based on path and method,
    # exercising 200, 201, 204, 403, 409 passthrough.
    async def call(method, path, *, params=None, json=None, headers=None, request=None):
        seen.append((method, path, params, json, dict(headers or {})))
        if path == "/health":
            return {"status": "ok", "service": "garden", "seed_present": True}
        if path == "/herbal-batches":
            if method == "POST":
                return Response(
                    content='{"id": "hb-new", "herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 1, "qty_remaining": 1, "unit": "cups", "batch_date": "2026-01-01", "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}',
                    status_code=201,
                    media_type="application/json",
                )
            return [{"id": "hb-1", "herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 1, "qty_remaining": 1, "unit": "cups", "batch_date": "2026-01-01", "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}]
        if path == "/herbal-batches/hb-1":
            if method == "PATCH":
                return {"id": "hb-1", "herb_key": "chamomile", "label": "Chamomile tea batch #1", "method": "tea", "qty_initial": 1, "qty_remaining": 1, "unit": "cups", "batch_date": "2026-01-01", "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}
            if method == "DELETE":
                return Response(status_code=204)
            return {"id": "hb-1", "herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 1, "qty_remaining": 1, "unit": "cups", "batch_date": "2026-01-01", "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z"}
        if path == "/herbal-batches/hb-1/use":
            return {"id": "hb-1", "herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 1, "qty_remaining": 0, "unit": "cups", "batch_date": "2026-01-01", "created_at": "2026-01-01T00:00:00Z", "updated_at": "2026-01-01T00:00:00Z", "used_by": "child", "qty_used": 1}
        # Herbal Guide endpoints
        if path == "/herbal/catalog":
            return {"herbs": {"chamomile": {"key": "chamomile", "common_name": "Chamomile"}}, "preparation_methods": {}, "seed_suggestions": []}
        if path == "/herbal/herbs/chamomile":
            return {"key": "chamomile", "common_name": "Chamomile", "preparations": []}
        if path == "/herbal/harvest-windows":
            return [{"herb_key": "chamomile", "common_name": "Chamomile", "status": "now", "part": "flowers", "peak_start": "06-15", "peak_end": "08-15", "description": "Harvest fully open flowers", "days_to_peak": 0}]
        if path == "/herbal/seed-suggestions":
            return [{"key": "chamomile", "common_name": "Chamomile", "why": "Easy from seed"}]
        if path == "/herbal/preparation-methods":
            return {"tea": {"label": "Tea", "steps": ["Steep in hot water"]}}
        if path == "/herbal/remedies/suggest":
            return [{"herb_key": "chamomile", "common_name": "Chamomile", "preparation": "tea", "label": "Chamomile tea", "steps": ["Steep"], "traditional_uses": "Calming", "safety": {}, "shelf_life_days": 365, "storage": "Airtight", "harvest_window": {}, "source": "growing"}]
        # 403/409 passthrough paths.
        if path == "/herbal-batches/hb-forbidden" and method == "PATCH":
            return Response(
                content='{"detail": "Forbidden"}',
                status_code=403,
                media_type="application/json",
            )
        if path == "/herbal-batches/hb-conflict" and method == "DELETE":
            return Response(
                content='{"detail": "Conflict"}',
                status_code=409,
                media_type="application/json",
            )
        # Fallthrough
        raise AssertionError(f"No mock for {method} {path}")

    monkeypatch.setattr(garden_routes, "_call", call)
    monkeypatch.setattr(gateway_main, "_acting_identity", acting_identity)

    return seen


@pytest.fixture
def client(calls):
    return TestClient(app)


# --------------------------------------------------------------------------- Herbal Batches CRUD


def test_garden_list_herbal_batches_proxy(client, calls):
    resp = client.get("/api/garden/herbal-batches", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    assert resp.json()[0]["herb_key"] == "chamomile"
    assert any(m == "GET" and p == "/herbal-batches" for m, p, _, _, _ in calls)
    forwarded = next(headers for m, p, _, _, headers in calls if p == "/herbal-batches")
    assert forwarded["X-User-Id"] == "mother"
    assert forwarded["X-User-Role"] == "mother"
    assert forwarded["X-Is-Admin"] == "true"


def test_garden_list_herbal_batches_proxy_with_params(client, calls):
    resp = client.get("/api/garden/herbal-batches?herb_key=lavender&include_empty=true", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    forwarded = next((m, p, params) for m, p, params, _, _ in calls if p == "/herbal-batches")
    assert forwarded[2] == {"herb_key": "lavender", "include_empty": "true"}


def test_garden_create_herbal_batch_proxy(client, calls):
    resp = client.post(
        "/api/garden/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 1, "unit": "cups"},
    )

    assert resp.status_code == 201, resp.text
    assert resp.json()["id"] == "hb-new"
    assert any(m == "POST" and p == "/herbal-batches" for m, p, _, _, _ in calls)
    forwarded = next(row for row in calls if row[0] == "POST" and row[1] == "/herbal-batches")
    assert forwarded[3] == {"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 1, "unit": "cups"}
    assert forwarded[4]["X-User-Id"] == "mother"


def test_garden_patch_herbal_batch_proxy(client, calls):
    resp = client.patch(
        "/api/garden/herbal-batches/hb-1",
        headers=ADMIN_HEADERS,
        json={"label": "Chamomile tea batch #1", "storage_location": "Pantry shelf A"},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["label"] == "Chamomile tea batch #1"
    assert any(m == "PATCH" and p == "/herbal-batches/hb-1" for m, p, _, _, _ in calls)
    forwarded = next(row for row in calls if row[0] == "PATCH" and row[1] == "/herbal-batches/hb-1")
    assert forwarded[3] == {"label": "Chamomile tea batch #1", "storage_location": "Pantry shelf A"}


def test_garden_use_herbal_batch_proxy_for_a_child(client, calls):
    # Taking from a herbal batch is open to every role, children included.
    resp = client.post("/api/garden/herbal-batches/hb-1/use", headers=KID_HEADERS, json={"qty_used": 1})

    assert resp.status_code == 200, resp.text
    assert resp.json()["qty_remaining"] == 0
    assert any(m == "POST" and p == "/herbal-batches/hb-1/use" for m, p, _, _, _ in calls)
    forwarded = next(headers for m, p, _, _, headers in calls if p == "/herbal-batches/hb-1/use")
    assert forwarded["X-User-Id"] == "child"


def test_garden_use_herbal_batch_proxy_without_body(client, calls):
    resp = client.post("/api/garden/herbal-batches/hb-1/use", headers=KID_HEADERS)

    assert resp.status_code == 200, resp.text
    forwarded = next(row for row in calls if row[1] == "/herbal-batches/hb-1/use")
    assert forwarded[3] == {}


def test_garden_delete_herbal_batch_proxy(client, calls):
    resp = client.delete("/api/garden/herbal-batches/hb-1", headers=ADMIN_HEADERS)

    assert resp.status_code == 204, resp.text
    assert any(m == "DELETE" and p == "/herbal-batches/hb-1" for m, p, _, _, _ in calls)


def test_garden_herbal_batches_needs_authentication(client):
    assert client.get("/api/garden/herbal-batches").status_code == 401
    assert client.post("/api/garden/herbal-batches", json={}).status_code == 401
    assert client.patch("/api/garden/herbal-batches/hb-1", json={}).status_code == 401
    assert client.post("/api/garden/herbal-batches/hb-1/use", json={}).status_code == 401
    assert client.delete("/api/garden/herbal-batches/hb-1").status_code == 401


# --------------------------------------------------------------------------- Herbal Guide endpoints


def test_garden_herbal_catalog_proxy(client, calls):
    resp = client.get("/api/garden/herbal/catalog", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    assert "herbs" in resp.json()
    assert any(m == "GET" and p == "/herbal/catalog" for m, p, _, _, _ in calls)


def test_garden_herbal_herb_get_proxy(client, calls):
    resp = client.get("/api/garden/herbal/herbs/chamomile", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    assert resp.json()["key"] == "chamomile"
    forwarded = next(row for row in calls if row[1] == "/herbal/herbs/chamomile")
    assert forwarded[4]["X-User-Id"] == "mother"


def test_garden_herbal_harvest_windows_proxy(client, calls):
    resp = client.get("/api/garden/herbal/harvest-windows", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data) == 1
    assert data[0]["herb_key"] == "chamomile"
    forwarded = next(row for row in calls if row[1] == "/herbal/harvest-windows")
    assert forwarded[4]["X-User-Id"] == "mother"


def test_garden_herbal_harvest_windows_proxy_with_params(client, calls):
    resp = client.get("/api/garden/herbal/harvest-windows?herb_keys=chamomile&herb_keys=lavender", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    forwarded = next((m, p, params) for m, p, params, _, _ in calls if p == "/herbal/harvest-windows")
    assert forwarded[2] == {"herb_keys": ["chamomile", "lavender"]}


def test_garden_herbal_seed_suggestions_proxy(client, calls):
    resp = client.get("/api/garden/herbal/seed-suggestions", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    assert resp.json()[0]["key"] == "chamomile"
    assert any(m == "GET" and p == "/herbal/seed-suggestions" for m, p, _, _, _ in calls)


def test_garden_herbal_preparation_methods_proxy(client, calls):
    resp = client.get("/api/garden/herbal/preparation-methods", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    assert "tea" in resp.json()
    assert any(m == "GET" and p == "/herbal/preparation-methods" for m, p, _, _, _ in calls)


def test_garden_herbal_remedies_suggest_proxy(client, calls):
    resp = client.get("/api/garden/herbal/remedies/suggest?max_results=5&include_stored=true", headers=ADMIN_HEADERS)

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert len(data) == 1
    assert data[0]["herb_key"] == "chamomile"
    assert data[0]["source"] == "growing"
    forwarded = next((m, p, params) for m, p, params, _, _ in calls if p == "/herbal/remedies/suggest")
    assert forwarded[2] == {"max_results": "5", "include_stored": "true"}


def test_garden_herbal_guide_needs_authentication(client):
    assert client.get("/api/garden/herbal/catalog").status_code == 401
    assert client.get("/api/garden/herbal/herbs/chamomile").status_code == 401
    assert client.get("/api/garden/herbal/harvest-windows").status_code == 401
    assert client.get("/api/garden/herbal/seed-suggestions").status_code == 401
    assert client.get("/api/garden/herbal/preparation-methods").status_code == 401
    assert client.get("/api/garden/herbal/remedies/suggest").status_code == 401

