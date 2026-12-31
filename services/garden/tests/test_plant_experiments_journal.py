"""Tests for plant experiments & plant journal entries (Phase 9 learning journal).

Covers the experiment CRUD/permissions/validation, the journal CRUD/filtering/
permissions, best-effort Open-Meteo weather stamping on entry creation, and the
garden_journal keyword-index build/query (RAG recall) endpoints.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from scripts.build_plants_seed import build_seed
from services.config import INTERNAL_SECRET
from services.garden.main import app
from services.garden.models import GardenProfile

ADMIN_HEADERS = {
    "X-Internal-Secret": INTERNAL_SECRET,
    "X-User-Id": "mother",
    "X-User-Role": "mother",
    "X-Is-Admin": "true",
    "X-Family-Manage": "true",
}

# A child is neither an adult (experiment create) nor a parent (experiment patch/delete).
CHILD_HEADERS = {
    "X-Internal-Secret": INTERNAL_SECRET,
    "X-User-Id": "child",
    "X-User-Role": "child",
    "X-Is-Admin": "false",
    "X-Family-Manage": "false",
}

FAKE_FORECAST = {
    "current_weather": {"temperature": 68.0, "windspeed": 5.0},
    "daily": {"temperature_2m_max": [70.0], "temperature_2m_min": [50.0]},
}


@pytest.fixture()
def tmp_seed_path(tmp_path):
    """Build a temporary botanical seed from the real catalog JSON."""
    seed_path = tmp_path / "plants-seed.db"
    build_seed(seed_path)
    return str(seed_path)


@pytest.fixture()
def db_url(tmp_path):
    """A temporary garden database URL."""
    db_path = tmp_path / "garden.db"
    return f"sqlite:///{db_path}"


@pytest.fixture()
def client(tmp_seed_path, db_url, monkeypatch):
    """TestClient with the garden service pointed at temp DB and seed."""
    import services.garden.main as main_module

    main_module.app.state.engine = None
    main_module._SEED = None

    monkeypatch.setenv("GARDEN_DATABASE_URL", db_url)
    monkeypatch.setenv("PLANT_SEED_PATH", tmp_seed_path)

    engine = main_module._engine()
    SQLModel.metadata.create_all(engine)
    main_module.app.state.engine = engine

    with Session(engine) as session:
        profile = GardenProfile(
            user_id="household",
            hardiness_zone="7b",
            last_spring_frost_mmdd="04-15",
            first_fall_frost_mmdd="10-15",
        )
        session.add(profile)
        session.commit()

    return TestClient(app)


# --------------------------------------------------------------------------- plant experiments


def test_experiment_create_list_get(client):
    """Create experiments, list them, and fetch one by id."""
    r1 = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={
            "title": "Tomato timing trial",
            "experiment_type": "timing",
            "status": "planned",
            "hypothesis": "Earlier sowing yields earlier fruit",
        },
    )
    assert r1.status_code == 201, r1.text
    exp_id = r1.json()["id"]

    r2 = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={
            "title": "Basil companion test",
            "experiment_type": "companion",
            "status": "active",
        },
    )
    assert r2.status_code == 201, r2.text

    listed = client.get("/plant-experiments", headers=ADMIN_HEADERS)
    assert listed.status_code == 200
    assert listed.json()["count"] == 2
    ids = {e["id"] for e in listed.json()["experiments"]}
    assert exp_id in ids

    got = client.get(f"/plant-experiments/{exp_id}", headers=ADMIN_HEADERS)
    assert got.status_code == 200
    assert got.json()["title"] == "Tomato timing trial"
    assert got.json()["experiment_type"] == "timing"


def test_experiment_patch_and_delete(client):
    """Patch an experiment (parent+) then delete it (parent+)."""
    create = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "To be concluded", "experiment_type": "soil_amendment"},
    )
    assert create.status_code == 201
    exp_id = create.json()["id"]

    patched = client.patch(
        f"/plant-experiments/{exp_id}",
        headers=ADMIN_HEADERS,
        json={"status": "concluded", "outcome": "grow_again", "lessons_learned": "Worked well"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["status"] == "concluded"
    assert patched.json()["outcome"] == "grow_again"

    deleted = client.delete(f"/plant-experiments/{exp_id}", headers=ADMIN_HEADERS)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == exp_id

    gone = client.get(f"/plant-experiments/{exp_id}", headers=ADMIN_HEADERS)
    assert gone.status_code == 404


def test_experiment_validation_errors(client):
    """Invalid experiment payloads are rejected."""
    bad_title = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "   ", "experiment_type": "timing"},
    )
    assert bad_title.status_code == 422

    bad_type = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "T", "experiment_type": "not_a_type"},
    )
    assert bad_type.status_code == 422

    bad_status = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "T", "experiment_type": "timing", "status": "forever"},
    )
    assert bad_status.status_code == 422

    bad_outcome = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "T", "experiment_type": "timing", "outcome": "maybe"},
    )
    assert bad_outcome.status_code == 422


def test_experiment_permissions(client):
    """Non-adults cannot create experiments; non-parents cannot patch/delete them."""
    # Child cannot create.
    create = client.post(
        "/plant-experiments",
        headers=CHILD_HEADERS,
        json={"title": "Child trial", "experiment_type": "timing"},
    )
    assert create.status_code == 403, create.text

    # Admin creates one the child then tries to patch/delete.
    admin = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "Owned trial", "experiment_type": "companion"},
    )
    assert admin.status_code == 201
    exp_id = admin.json()["id"]

    patch_resp = client.patch(
        f"/plant-experiments/{exp_id}",
        headers=CHILD_HEADERS,
        json={"status": "active"},
    )
    assert patch_resp.status_code == 403

    delete = client.delete(f"/plant-experiments/{exp_id}", headers=CHILD_HEADERS)
    assert delete.status_code == 403


def test_experiment_filters(client):
    """Filter experiments by type and status."""
    client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "A", "experiment_type": "timing", "status": "planned"},
    )
    client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "B", "experiment_type": "companion", "status": "active"},
    )

    by_type = client.get(
        "/plant-experiments", headers=ADMIN_HEADERS, params={"experiment_type": "companion"}
    )
    assert by_type.status_code == 200
    assert by_type.json()["count"] == 1
    assert by_type.json()["experiments"][0]["title"] == "B"

    by_status = client.get(
        "/plant-experiments", headers=ADMIN_HEADERS, params={"status": "planned"}
    )
    assert by_status.status_code == 200
    assert by_status.json()["count"] == 1


# --------------------------------------------------------------------------- plant journal entries


def _make_exp(client):
    """Helper: create an experiment and return its id."""
    r = client.post(
        "/plant-experiments",
        headers=ADMIN_HEADERS,
        json={"title": "Linked experiment", "experiment_type": "timing"},
    )
    assert r.status_code == 201
    return r.json()["id"]


def test_journal_crud(client):
    """Create, list, get, patch, and delete journal entries."""
    exp_id = _make_exp(client)

    r1 = client.post(
        "/plant-journal-entries",
        headers=ADMIN_HEADERS,
        json={
            "title": "First sprout",
            "entry_type": "germination",
            "body": "Cotyledons appeared",
            "metrics_json": '{"days": 5}',
            "experiment_id": exp_id,
        },
    )
    assert r1.status_code == 201, r1.text
    entry_id = r1.json()["id"]
    assert r1.json()["experiment_id"] == exp_id

    r2 = client.post(
        "/plant-journal-entries",
        headers=ADMIN_HEADERS,
        json={"title": "Later note", "entry_type": "observation"},
    )
    assert r2.status_code == 201

    listed = client.get("/plant-journal-entries", headers=ADMIN_HEADERS)
    assert listed.status_code == 200
    assert listed.json()["count"] == 2

    by_exp = client.get(
        "/plant-journal-entries",
        headers=ADMIN_HEADERS,
        params={"experiment_id": exp_id},
    )
    assert by_exp.status_code == 200
    assert by_exp.json()["count"] == 1
    assert by_exp.json()["entries"][0]["id"] == entry_id

    got = client.get(f"/plant-journal-entries/{entry_id}", headers=ADMIN_HEADERS)
    assert got.status_code == 200
    assert got.json()["title"] == "First sprout"

    patched = client.patch(
        f"/plant-journal-entries/{entry_id}",
        headers=ADMIN_HEADERS,
        json={"body": "Updated note", "entry_type": "milestone"},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["body"] == "Updated note"
    assert patched.json()["entry_type"] == "milestone"

    deleted = client.delete(f"/plant-journal-entries/{entry_id}", headers=ADMIN_HEADERS)
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] == entry_id

    gone = client.get(f"/plant-journal-entries/{entry_id}", headers=ADMIN_HEADERS)
    assert gone.status_code == 404


def test_journal_weather_stamp(client, monkeypatch):
    """A best-effort forecast is stamped; entry creation never fails on weather."""

    async def fake_forecast():
        return dict(FAKE_FORECAST)

    monkeypatch.setattr(
        "services.garden.main.weather_care._fetch_forecast", fake_forecast, raising=True
    )

    stamped = client.post(
        "/plant-journal-entries",
        headers=ADMIN_HEADERS,
        json={"title": "Weather day", "entry_type": "observation"},
    )
    assert stamped.status_code == 201, stamped.text
    snapshot = stamped.json().get("weather_snapshot_json")
    assert snapshot not in (None, "", "{}")
    assert "current_weather" in snapshot

    # Weather unavailable: entry still created, snapshot stays default.
    async def no_forecast():
        return None

    monkeypatch.setattr(
        "services.garden.main.weather_care._fetch_forecast", no_forecast, raising=True
    )

    clear = client.post(
        "/plant-journal-entries",
        headers=ADMIN_HEADERS,
        json={"title": "Clear day", "entry_type": "observation"},
    )
    assert clear.status_code == 201, clear.text
    assert clear.json().get("weather_snapshot_json") == "{}"


def test_journal_permissions(client):
    """Any authenticated user may create/list/get journal entries."""
    create = client.post(
        "/plant-journal-entries",
        headers=CHILD_HEADERS,
        json={"title": "Child note", "entry_type": "observation"},
    )
    assert create.status_code == 201, create.text
    entry_id = create.json()["id"]

    listed = client.get("/plant-journal-entries", headers=CHILD_HEADERS)
    assert listed.status_code == 200

    got = client.get(f"/plant-journal-entries/{entry_id}", headers=CHILD_HEADERS)
    assert got.status_code == 200


def test_garden_journal_rag_build_and_query(client):
    """Build the keyword index and query it (internal, admin-only)."""
    client.post(
        "/plant-journal-entries",
        headers=ADMIN_HEADERS,
        json={"title": "Bluetomato germination log", "body": "Sprouted under the lamp"},
    )
    client.post(
        "/plant-journal-entries",
        headers=ADMIN_HEADERS,
        json={"title": "Pepper harvest note", "body": "Good yield this year"},
    )

    build = client.post("/internal/garden-journal/build-index", headers=ADMIN_HEADERS)
    assert build.status_code == 200, build.text
    assert build.json()["garden_journal_index_size"] > 0

    query = client.get(
        "/internal/garden-journal/query",
        headers=ADMIN_HEADERS,
        params={"q": "bluetomato sprouted"},
    )
    assert query.status_code == 200
    assert query.json()["index_size"] > 0
    titles = {r["title"] for r in query.json()["results"]}
    assert "Bluetomato germination log" in titles

    # Non-admin cannot build/query the index.
    forbidden = client.post("/internal/garden-journal/build-index", headers=CHILD_HEADERS)
    assert forbidden.status_code == 403
