"""Tests for Garden Phase 9 flavor profiles, taste ratings, and health/meal-plan integration."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from services.garden import flavor_health
from services.garden import main as garden_main
from services.garden.models import GardenPlan, HarvestLog, PlanCell, Plant

SECRET = "test-garden-flavor-secret"


def _headers(user: str = "dad", role: str = "admin") -> dict[str, str]:
    return {"X-Internal-Secret": SECRET, "X-User-Id": user, "X-User-Role": role}


@pytest.fixture
def garden_flavor_client(tmp_path, monkeypatch):
    db_file = tmp_path / "garden.db"
    seed_file = tmp_path / "plants-seed.db"
    # Build a real mini seed DB using scripts/build_plants_seed.py to validate catalog JSON + schema
    from scripts.build_plants_seed import build_seed

    build_seed(seed_file)
    monkeypatch.setenv("GARDEN_DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("PLANT_SEED_PATH", str(seed_file))
    monkeypatch.setenv("FDC_SEED_PATH", str(tmp_path / "missing-fdc.db"))
    monkeypatch.setattr(garden_main, "INTERNAL_SECRET", SECRET)
    garden_main.app.state.engine = None
    garden_main._SEED = None
    with TestClient(garden_main.app) as client:
        yield client
    garden_main.app.state.engine = None
    garden_main._SEED = None


def test_flavor_health_summary_includes_harvesting_status_and_naive_dates(garden_flavor_client):
    client = garden_flavor_client
    today = datetime.now(UTC).date().isoformat()
    with Session(garden_main._db()) as session:
        p1 = Plant(
            nickname="Backyard Tomato",
            species_ref="tomato_cherry",
            category="vegetable",
            status="harvesting",
            expected_harvest_start=today,
        )
        p2 = Plant(
            nickname="Kitchen Basil",
            species_ref="basil_sweet",
            category="herb",
            status="active",
        )
        session.add(p1)
        session.add(p2)
        session.commit()
        session.refresh(p1)
        session.add(HarvestLog(
            plant_id=p1.id,
            harvested_at=datetime.now(UTC).isoformat(),
            quantity=2.0,
            unit="lb",
            disposition="fresh",
            taste_rating=5,
            flavor_notes="Rich smoky sweetness",
        ))
        session.add(HarvestLog(
            plant_id=p1.id,
            harvested_at=(datetime.now(UTC) - timedelta(days=2)).isoformat(),
            quantity=1.5,
            unit="lb",
            disposition="fresh",
            taste_rating=4,
            flavor_notes="Great in salsa",
        ))
        session.commit()

    r = client.get("/flavor/health-summary", headers=_headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 2
    by_nick = {item["nickname"]: item for item in body["ready"]}
    assert "Backyard Tomato" in by_nick
    assert by_nick["Backyard Tomato"]["taste_rating_avg"] == 4.5
    assert "vitamin_c" in by_nick["Backyard Tomato"]["nutrient_highlights"]
    assert isinstance(by_nick["Backyard Tomato"]["flavor_profile"], list)


def test_meal_plan_feedback_and_nutrient_mapping_endpoints_work_end_to_end(garden_flavor_client):
    client = garden_flavor_client
    with Session(garden_flavor_client.app.state.engine if hasattr(garden_flavor_client.app.state, "engine") else garden_main._db()) as session:
        p = Plant(
            nickname="Brandys",
            species_ref="tomato_beefsteak",
            category="vegetable",
            status="active",
        )
        session.add(p)
        session.commit()
        session.refresh(p)
        for rating in (5, 5):
            session.add(HarvestLog(
                plant_id=p.id,
                harvested_at=datetime.now(UTC).isoformat(),
                quantity=500.0,
                unit="g",
                disposition="fresh",
                taste_rating=rating,
            ))
        plan = GardenPlan(name="Spring 2026", year=2026, season="spring", family_size=4, mode="bed", status="active")
        session.add(plan)
        session.commit()
        session.refresh(plan)
        session.add(PlanCell(plan_id=plan.id, location_id="bed-1", row=0, col=0, species_ref="basil_sweet"))
        session.commit()

    fb = client.get("/flavor/meal-plan-feedback", headers=_headers())
    assert fb.status_code == 200, fb.text
    fb_data = fb.json()
    assert fb_data["active_plans_count"] == 1
    assert fb_data["recent_harvests_count"] == 2
    assert len(fb_data["top_rated_cultivars"]) >= 1

    nm = client.get("/flavor/nutrient-mapping", headers=_headers())
    assert nm.status_code == 200, nm.text
    nm_data = nm.json()
    assert nm_data["harvest_count"] == 2
    assert nm_data["harvest_nutrients"][0]["quantity_grams"] == 500.0


def test_flavor_health_unit_helpers():
    assert flavor_health.parse_json_list('["sweet", "smoky"]') == ["sweet", "smoky"]
    assert flavor_health.parse_json_list("{not json") == []
    assert flavor_health.get_nutrient_highlights(None, None) == ["vitamins", "minerals", "fiber"]
    score = flavor_health.calculate_flavor_match_score(["sweet", "smoky"], ["sweet", "tangy"])
    assert score > 0
