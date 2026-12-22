"""Tests for Phase 9 Plant Experiments & Structured Learning Journal."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.config import INTERNAL_SECRET
from services.garden import main as garden_main


@pytest.fixture
def garden_client(tmp_path, monkeypatch):
    monkeypatch.setenv("GARDEN_DATABASE_URL", f"sqlite:///{tmp_path / 'garden.db'}")
    monkeypatch.setenv("PLANT_SEED_PATH", str(tmp_path / "missing-seed.db"))
    garden_main.app.state.engine = None
    garden_main._SEED = None
    with TestClient(
        garden_main.app,
        headers={
            "X-Internal-Secret": INTERNAL_SECRET,
            "X-User-Id": "dad",
            "X-User-Role": "father",
            "X-Is-Admin": "true",
        },
    ) as client:
        yield client
    garden_main.app.state.engine = None
    garden_main._SEED = None


def test_plant_experiments_crud_and_validation(garden_client: TestClient):
    bad = garden_client.post(
        "/plant-experiments",
        json={"title": "Bad type", "experiment_type": "magic"},
    )
    assert bad.status_code == 422

    created = garden_client.post(
        "/plant-experiments",
        json={
            "title": "Black Krim vs Cherokee Purple",
            "experiment_type": "new_cultivar",
            "hypothesis": "Black Krim sets earlier in cool nights",
            "status": "active",
        },
    )
    assert created.status_code == 201, created.text
    exp = created.json()
    assert exp["status"] == "active"

    listed = garden_client.get("/plant-experiments", params={"experiment_type": "new_cultivar"})
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    patched = garden_client.patch(
        f"/plant-experiments/{exp['id']}",
        json={"status": "concluded", "outcome": "grow_again", "lessons_learned": "Started fruiting 10 days earlier"},
    )
    assert patched.status_code == 200
    assert patched.json()["outcome"] == "grow_again"

    assert garden_client.delete(f"/plant-experiments/{exp['id']}").status_code == 200
    assert garden_client.get(f"/plant-experiments/{exp['id']}").status_code == 404


def test_plant_journal_entries_and_rag_recall_index(garden_client: TestClient):
    exp = garden_client.post(
        "/plant-experiments",
        json={"title": "South Wall Microclimate", "experiment_type": "microclimate"},
    ).json()

    e1 = garden_client.post(
        "/plant-journal-entries",
        json={
            "experiment_id": exp["id"],
            "entry_type": "taste_test",
            "title": "First ripe Cherokee Purple",
            "body": "Sweet smoky tomato flavor, zero cracking after heavy rain",
            "metrics_json": '{"taste_rating": 5, "brix": 7.4}',
        },
    )
    assert e1.status_code == 201, e1.text
    entry = e1.json()
    assert entry["logged_by"] == "dad"
    assert entry["entry_date"] is not None

    filtered = garden_client.get("/plant-journal-entries", params={"experiment_id": exp["id"]})
    assert filtered.status_code == 200
    assert filtered.json()["count"] == 1

    # Internal RAG recall index + query (verifies request parameter & dedupe work cleanly)
    built = garden_client.post("/internal/garden-journal/build-index")
    assert built.status_code == 200
    assert built.json()["garden_journal_index_size"] > 0

    queried = garden_client.get("/internal/garden-journal/query", params={"q": "smoky cherokee"})
    assert queried.status_code == 200
    results = queried.json()["results"]
    assert len(results) == 1
    assert results[0]["id"] == entry["id"]

    # Non-admin denied on internal journal query
    denied = garden_client.get(
        "/internal/garden-journal/query",
        params={"q": "smoky"},
        headers={"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": "kid", "X-User-Role": "child", "X-Is-Admin": "false"},
    )
    assert denied.status_code == 403
