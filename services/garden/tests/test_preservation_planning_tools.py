"""Tests for Preservation Phase 9 planning tools: shelf-life dates, jars-needed, blanching guide/timer.

These are data-driven calculators (catalog-sourced). They refuse unknown foods/methods
instead of guessing. Food-safety relevant: no invented times or yields.
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from scripts.build_plants_seed import build_seed
from services.config import INTERNAL_SECRET
from services.garden.main import app
from services.garden.models import GardenProfile

HEADERS = {
    "X-Internal-Secret": INTERNAL_SECRET,
    "X-User-Id": "parent",
    "X-User-Role": "parent",
    "X-Is-Admin": "false",
    "X-Family-Manage": "true",
}


@pytest.fixture()
def tmp_seed_path(tmp_path):
    seed_path = tmp_path / "plants-seed.db"
    build_seed(seed_path)
    return str(seed_path)


@pytest.fixture()
def db_url(tmp_path):
    db_path = tmp_path / "garden.db"
    return f"sqlite:///{db_path}"


@pytest.fixture()
def client(tmp_seed_path, db_url, monkeypatch):
    import services.garden.main as main_module

    main_module.app.state.engine = None
    main_module._SEED = None
    monkeypatch.setenv("GARDEN_DATABASE_URL", db_url)
    monkeypatch.setenv("PLANT_SEED_PATH", tmp_seed_path)

    engine = main_module._engine()
    SQLModel.metadata.create_all(engine)
    main_module.app.state.engine = engine
    with Session(engine) as session:
        session.add(GardenProfile(user_id="household", hardiness_zone="7b"))
        session.commit()
    return TestClient(app)


@pytest.fixture()
def timers(monkeypatch):
    import services.garden.main as main_module

    sent = []

    async def schedule(**kw):
        sent.append(kw)
        return True

    monkeypatch.setattr(main_module, "_schedule_timer", schedule)
    return sent


# --------------------------------------------------------------------------- shelf-life

def test_shelf_life_returns_catalog_window_and_use_by_date(client):
    r = client.post(
        "/preservation/shelf-life",
        headers=HEADERS,
        json={"method": "water_bath_canning", "packed_date": "2026-07-15", "food": "tomato_sauce"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["method"] == "water_bath_canning"
    assert body["use_by_months"] == 15
    assert body["use_by_date"] == "2027-10-15"
    assert body["storage"] == "Cool, dark shelf"
    assert body["food"] == "tomato_sauce"
    assert "source" in body


def test_shelf_life_accepts_alias_and_clamps_month_end(client):
    # "canning" is an alias for water_bath_canning; Jan 31 + 15 months lands on a
    # month shorter than 31 days? 2026-01-31 + 15 months = 2027-04-30 (Apr has 30).
    r = client.post(
        "/preservation/shelf-life",
        headers=HEADERS,
        json={"method": "canning", "packed_date": "2026-01-31"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["method"] == "water_bath_canning"
    assert body["use_by_date"] == "2027-04-30"


def test_shelf_life_rejects_unknown_method_and_bad_date(client):
    bad_method = client.post("/preservation/shelf-life", headers=HEADERS, json={"method": "smokehouse"})
    assert bad_method.status_code == 422
    assert "Unknown preservation method" in bad_method.json()["detail"]

    bad_date = client.post(
        "/preservation/shelf-life",
        headers=HEADERS,
        json={"method": "freezing", "packed_date": "2026-2-1"},
    )
    assert bad_date.status_code == 422
    assert "ISO YYYY-MM-DD" in bad_date.json()["detail"]


def test_shelf_life_no_quality_window_does_not_compute_use_by(client, monkeypatch):
    # A method with no catalog use_by_months must not invent a use-by date.
    import services.garden.preservation_tools as pt

    real = pt._preservation_catalog()

    def fake_catalog():
        data = json.loads(json.dumps(real))
        data["methods"]["test_no_window"] = {
            "label": "Test no window",
            "acidity": None,
            "use_by_months": None,
            "storage": "Cool shelf",
            "supplies": [],
        }
        return data

    monkeypatch.setattr(pt, "_preservation_catalog", fake_catalog)
    r = client.post(
        "/preservation/shelf-life",
        headers=HEADERS,
        json={"method": "test_no_window", "packed_date": "2026-07-15"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["use_by_months"] is None
    assert body["use_by_date"] is None
    assert "use_by_date_note" in body
    assert "cannot be computed" in body["use_by_date_note"].lower()


# --------------------------------------------------------------------------- jars needed

def test_jars_needed_computes_from_usda_yield(client):
    # green beans: 2.0 lb per quart (USDA). 10 lb => 5 quarts.
    r = client.post(
        "/preservation/jars-needed",
        headers=HEADERS,
        json={"food": "green_beans", "jar_size": "quart", "harvest_weight_lb": 10},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["food"] == "green_beans"
    assert body["lb_per_jar"] == 2.0
    assert body["jars_needed"] == 5
    assert "USDA" in body["source"]

    # pints: 1.0 lb per pint => 10 pints.
    p = client.post(
        "/preservation/jars-needed",
        headers=HEADERS,
        json={"food": "green_beans", "jar_size": "pint", "harvest_weight_lb": 10},
    )
    assert p.status_code == 200
    assert p.json()["jars_needed"] == 10


def test_jars_needed_rounds_up_and_refuses_unknown(client):
    # 2.1 lb green beans in quarts (2 lb/quart) => ceil 2.
    r = client.post(
        "/preservation/jars-needed",
        headers=HEADERS,
        json={"food": "green_beans", "jar_size": "quart", "harvest_weight_lb": 2.1},
    )
    assert r.status_code == 200
    assert r.json()["jars_needed"] == 2

    unknown = client.post(
        "/preservation/jars-needed",
        headers=HEADERS,
        json={"food": "mystery_veg", "jar_size": "quart", "harvest_weight_lb": 5},
    )
    assert unknown.status_code == 422
    assert "Refusing to estimate" in unknown.json()["detail"]

    bad_weight = client.post(
        "/preservation/jars-needed",
        headers=HEADERS,
        json={"food": "green_beans", "jar_size": "quart", "harvest_weight_lb": 0},
    )
    assert bad_weight.status_code == 422


# --------------------------------------------------------------------------- blanching

def test_blanching_guide_returns_nchfp_time(client):
    r = client.post("/preservation/blanching", headers=HEADERS, json={"vegetable": "green_beans"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["vegetable"] == "green_beans"
    assert body["minutes"] == 3.0
    assert body["method"] == "boiling_water"
    assert "ice water" in body["cooling"].lower()
    assert "NCHFP" in body["source"]


def test_blanching_refuses_unknown_and_handles_no_blanch_tomato(client):
    unknown = client.post("/preservation/blanching", headers=HEADERS, json={"vegetable": "dragonfruit"})
    assert unknown.status_code == 422
    assert "Refusing to estimate" in unknown.json()["detail"]

    tomato = client.post("/preservation/blanching", headers=HEADERS, json={"vegetable": "tomatoes"})
    assert tomato.status_code == 200
    assert tomato.json()["minutes"] == 0.0
    assert tomato.json()["method"] == "none"


def test_blanching_start_timer_uses_looked_up_minutes(client, timers):
    r = client.post("/preservation/blanching/start-timer", headers=HEADERS, json={"vegetable": "broccoli"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["scheduled"] is True
    assert body["timer_minutes"] == 3.0
    assert len(timers) == 1
    assert timers[0]["title"] == "Blanching: Broccoli (florets)"
    assert timers[0]["duration_str"] == "3m"
    assert timers[0]["user"] == "parent"

    # A 0-minute vegetable has no timer to start.
    no_timer = client.post("/preservation/blanching/start-timer", headers=HEADERS, json={"vegetable": "tomatoes"})
    assert no_timer.status_code == 422
    assert "does not need a blanching timer" in no_timer.json()["detail"]


def test_new_preservation_endpoints_require_user(client):
    # Auth guard: missing X-User-Id is rejected (internal secret is present).
    secret_only = {"X-Internal-Secret": INTERNAL_SECRET}
    cases = [
        ("/preservation/shelf-life", {"method": "freezing"}),
        ("/preservation/jars-needed", {"food": "green_beans", "jar_size": "quart", "harvest_weight_lb": 1}),
        ("/preservation/blanching", {"vegetable": "green_beans"}),
        ("/preservation/blanching/start-timer", {"vegetable": "green_beans"}),
    ]
    for path, payload in cases:
        r = client.post(path, headers=secret_only, json=payload)
        assert r.status_code == 401, (path, r.status_code, r.text)
