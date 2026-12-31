"""Root-cellar curing tracker (Preserving tools, part 2).

Covers the data-driven curing profiles, entry CRUD, ready-date computation, and
the "one tap" pantry batch log path (minimal payload defaults).
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel

from scripts.build_plants_seed import build_seed
from services.config import INTERNAL_SECRET
from services.garden import preservation
from services.garden.main import app


def _headers(user: str, role: str) -> dict[str, str]:
    return {
        "X-Internal-Secret": INTERNAL_SECRET,
        "X-User-Id": user,
        "X-User-Role": role,
        "X-Is-Admin": "true" if role == "admin" else "false",
        "X-Family-Manage": "true" if role in ("mother", "father") else "false",
    }


PARENT = _headers("mother", "mother")
CHILD = _headers("jamie", "child")


@pytest.fixture()
def client(tmp_path, monkeypatch):
    import services.garden.main as main_module

    seed_path = tmp_path / "plants-seed.db"
    build_seed(seed_path)
    main_module.app.state.engine = None
    main_module._SEED = None
    monkeypatch.setenv("GARDEN_DATABASE_URL", f"sqlite:///{tmp_path / 'garden.db'}")
    monkeypatch.setenv("PLANT_SEED_PATH", str(seed_path))
    engine = main_module._engine()
    SQLModel.metadata.create_all(engine)
    main_module.app.state.engine = engine
    return TestClient(app)


def test_curing_profiles_are_data_driven_and_match_crop_names():
    profiles = preservation.curing_profiles()
    keys = {p["key"] for p in profiles}
    assert {"garlic", "onions", "potatoes", "sweet_potatoes", "winter_squash"}.issubset(keys)
    garlic = preservation.curing_profile_for("hardneck garlic")
    assert garlic is not None
    assert garlic["key"] == "garlic"
    assert garlic["target_days"] == 21


def test_curing_ready_date_computes_from_start_and_target_days():
    assert preservation.compute_ready_date("2026-07-01", 14) == "2026-07-15"
    assert preservation.compute_ready_date("", 14) is None
    assert preservation.compute_ready_date("2026-07-01", None) is None


def test_create_list_and_ready_status_for_curing_entry(client):
    started = (date.today() - timedelta(days=30)).isoformat()
    created = client.post(
        "/curing",
        headers=PARENT,
        json={
            "crop": "Garlic",
            "quantity": 12,
            "unit": "heads",
            "start_date": started,
            "target_days": 21,
            "location": "Garage rack",
            "conditions": "Warm, dry, airy shade",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["crop"] == "Garlic"
    assert body["ready_date"] == (date.today() - timedelta(days=9)).isoformat()
    assert body["is_ready"] is True
    assert body["effective_status"] == "ready"
    assert body["days_left"] == -9

    listed = client.get("/curing", headers=PARENT)
    assert listed.status_code == 200, listed.text
    view = listed.json()
    assert view["count"] == 1
    assert view["ready_count"] == 1
    assert view["entries"][0]["crop"] == "Garlic"
    assert any(p["key"] == "garlic" for p in view["profiles"])


def test_curing_patch_can_store_and_recompute_ready_date(client):
    started = date.today().isoformat()
    created = client.post(
        "/curing",
        headers=PARENT,
        json={"crop": "Potatoes", "quantity": 20, "unit": "lbs", "start_date": started, "target_days": 14},
    ).json()

    # changing target_days recomputes ready_date when ready_date not explicitly sent
    patched = client.patch(f"/curing/{created['id']}", headers=PARENT, json={"target_days": 10})
    assert patched.status_code == 200, patched.text
    assert patched.json()["target_days"] == 10
    assert patched.json()["ready_date"] == (date.today() + timedelta(days=10)).isoformat()

    stored = client.patch(f"/curing/{created['id']}", headers=PARENT, json={"status": "stored"})
    assert stored.status_code == 200, stored.text
    assert stored.json()["status"] == "stored"

    # stored entries hidden by default, visible with include_done
    default = client.get("/curing", headers=PARENT).json()
    assert default["count"] == 0
    with_done = client.get("/curing?include_done=true", headers=PARENT).json()
    assert with_done["count"] == 1


def test_curing_create_and_delete_require_adult(client):
    payload = {"crop": "Onions", "quantity": 5, "unit": "lbs", "start_date": date.today().isoformat(), "target_days": 14}
    denied = client.post("/curing", headers=CHILD, json=payload)
    assert denied.status_code == 403

    created = client.post("/curing", headers=PARENT, json=payload)
    assert created.status_code == 201, created.text
    entry_id = created.json()["id"]

    assert client.delete(f"/curing/{entry_id}", headers=CHILD).status_code == 403
    assert client.delete(f"/curing/{entry_id}", headers=PARENT).status_code == 204


def test_curing_profiles_endpoint_requires_auth_and_returns_profiles(client):
    no_auth = client.get("/curing/profiles", headers={"X-Internal-Secret": INTERNAL_SECRET})
    assert no_auth.status_code == 401

    resp = client.get("/curing/profiles", headers=PARENT)
    assert resp.status_code == 200, resp.text
    keys = {p["key"] for p in resp.json()["profiles"]}
    assert "winter_squash" in keys


def test_one_tap_pantry_batch_log_uses_minimal_payload_and_defaults(client):
    # Mirrors the Canning tool "Log to pantry" one-tap action: label + method +
    # qty + unit only. Server defaults batch_date to today and suggests use_by.
    created = client.post(
        "/pantry-batches",
        headers=PARENT,
        json={"label": "Crushed tomatoes", "method": "water_bath_canning", "qty_initial": 1, "unit": "quarts"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["label"] == "Crushed tomatoes"
    assert body["method"] == "water_bath_canning"
    assert body["qty_initial"] == 1.0
    assert body["qty_remaining"] == 1.0
    assert body["unit"] == "quarts"
    assert body["batch_date"] == date.today().isoformat()
    # water_bath_canning has an 18-month shelf life in the catalog
    assert body["use_by_date"] is not None
    assert body["use_by_date"] > body["batch_date"]
