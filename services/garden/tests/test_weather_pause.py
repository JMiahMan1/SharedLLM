"""A weather rule pauses watering, logs why, and the schedule resumes by itself."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, select

from scripts.build_plants_seed import build_seed
from services.config import INTERNAL_SECRET
from services.garden import weather_care
from services.garden.main import app
from services.garden.models import CareLog, CareRule

PARENT = {
    "X-Internal-Secret": INTERNAL_SECRET,
    "X-User-Id": "mother",
    "X-User-Role": "mother",
    "X-Family-Manage": "true",
}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    seed = tmp_path / "plants-seed.db"
    build_seed(seed)
    import services.garden.main as main_module

    main_module.app.state.engine = None
    main_module._SEED = None
    monkeypatch.setenv("GARDEN_DATABASE_URL", f"sqlite:///{tmp_path / 'garden.db'}")
    monkeypatch.setenv("PLANT_SEED_PATH", str(seed))
    monkeypatch.setenv("GARDEN_THUMB_DIR", str(tmp_path / "thumbs"))
    engine = main_module._engine()
    SQLModel.metadata.create_all(engine)
    main_module.app.state.engine = engine
    return TestClient(app)


@pytest.fixture()
def session(client):
    import services.garden.main as main_module

    with Session(main_module.app.state.engine) as db:
        yield db


def _rules(session: Session) -> dict[str, CareRule]:
    return {rule.plant_id: rule for rule in session.exec(select(CareRule)).all()}


async def test_pause_watering_snoozes_only_watering_rules_and_logs_who_asked(session: Session):
    session.add(CareRule(plant_id="herbs", action="water"))
    session.add(CareRule(plant_id="tomatoes", action="fertilize"))
    session.add(CareRule(plant_id="fern", action="water", paused=True))
    session.commit()

    result = await weather_care.pause_watering(
        session, hours=12, reason="Rain is coming", performed_by="weather rule Pause watering")

    assert result["paused"] == 1 and result["hours"] == 12
    assert [r["plant_id"] for r in result["rules"]] == ["herbs"]
    rules = _rules(session)
    assert rules["herbs"].snoozed_until is not None
    assert rules["tomatoes"].snoozed_until is None
    assert rules["fern"].snoozed_until is None  # a paused rule is not touched

    log = session.exec(select(CareLog).where(CareLog.action == "weather_pause")).one()
    assert log.plant_id == "herbs"
    assert log.source == "weather_rule"
    assert log.performed_by == "weather rule Pause watering"
    assert "Rain is coming" in (log.notes or "")


async def test_watering_resumes_when_the_pause_window_ends(client: TestClient, session: Session):
    plant = client.post("/plants", headers=PARENT, json={
        "nickname": "Basil", "species_ref": "basil", "category": "herb"}).json()
    created = client.post(f"/plants/{plant['id']}/care-rules", headers=PARENT, json={
        "plant_id": plant["id"], "action": "water", "interval_days": 2})
    assert created.status_code in (200, 201), created.text
    rule = session.exec(select(CareRule).where(
        CareRule.plant_id == plant["id"], CareRule.action == "water")).first()
    rule.next_due_at = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    session.add(rule)
    session.commit()

    due_before = client.get("/today", headers=PARENT).json()
    assert any(t.get("plant_id") == plant["id"] for t in due_before["all"])

    await weather_care.pause_watering(
        session, hours=24, reason="Rain", performed_by="weather rule Pause watering")
    paused = client.get("/today", headers=PARENT).json()
    assert not any(t.get("plant_id") == plant["id"] for t in paused["all"])

    # The window passes on its own: the rule is due again with nobody resuming it.
    session.refresh(rule)
    rule.snoozed_until = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
    session.add(rule)
    session.commit()
    resumed = client.get("/today", headers=PARENT).json()
    assert any(t.get("plant_id") == plant["id"] for t in resumed["all"])


async def test_an_already_longer_snooze_is_left_alone(session: Session):
    far = (datetime.now(UTC) + timedelta(days=3)).isoformat()
    session.add(CareRule(plant_id="herbs", action="water", snoozed_until=far))
    session.commit()
    result = await weather_care.pause_watering(
        session, hours=12, reason="Rain", performed_by="weather rule Pause")
    assert result["paused"] == 0
    assert _rules(session)["herbs"].snoozed_until == far


async def test_the_internal_route_requires_the_secret_and_pauses(client: TestClient, session: Session):
    session.add(CareRule(plant_id="herbs", action="water"))
    session.commit()
    assert client.post("/internal/weather/pause", json={"hours": 6}).status_code == 403

    resp = client.post("/internal/weather/pause", headers={"X-Internal-Secret": INTERNAL_SECRET}, json={
        "hours": 6, "reason": "Rain", "origin": "weather rule Pause watering", "actions": ["water"]})
    assert resp.status_code == 200, resp.text
    assert resp.json()["paused"] == 1
    assert _rules(session)["herbs"].snoozed_until is not None
    assert resp.json()["until"] > datetime.now(UTC).isoformat()
