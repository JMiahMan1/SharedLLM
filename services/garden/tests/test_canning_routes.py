"""The canning guide over HTTP: refusals are readable, altitude is never guessed, timers use looked-up minutes."""
from __future__ import annotations

import pytest

from services.garden import weather_care
from services.garden.tests.test_phase6 import CHILD, PARENT, client, tmp_seed_path  # noqa: F401 - fixtures

BEANS = {"method": "pressure_canning", "food": "green_beans", "jar_size": "pint", "gauge_type": "dial"}


@pytest.fixture()
def timers(monkeypatch):
    import services.garden.main as main_module

    sent = []

    async def schedule(**kw):
        sent.append(kw)
        return True

    monkeypatch.setattr(main_module, "_schedule_timer", schedule)
    return sent


@pytest.fixture(autouse=True)
def weather(monkeypatch):
    async def forecast(**_kw):
        return {"location": {"latitude": 33.4, "longitude": -112.0, "elevation": 331.0}}

    monkeypatch.setattr(weather_care, "_home_elevation_m", None)
    monkeypatch.setattr(weather_care.weather, "forecast", forecast)


def test_no_altitude_means_a_question_and_not_sea_level(client):  # noqa: F811
    answer = client.post("/preservation/canning/checklist", json=BEANS, headers=PARENT)
    assert answer.status_code == 422
    assert "altitude" in answer.json()["detail"]


def test_the_weather_location_suggests_a_height_rounded_up(client):  # noqa: F811
    # 331 m is 1086 ft: just above the edge of the first band.
    assert client.get("/preservation/altitude", headers=CHILD).json() == {"altitude_ft": None, "suggested_ft": 1100}


def test_the_household_altitude_is_used_for_everyone(client):  # noqa: F811
    assert client.put("/profile", json={"altitude_ft": 2500}, headers=PARENT).json()["altitude_ft"] == 2500
    assert client.put("/profile", json={"altitude_ft": -1}, headers=PARENT).status_code == 422
    assert client.get("/preservation/altitude", headers=CHILD).json() == {"altitude_ft": 2500, "suggested_ft": None}
    answer = client.post("/preservation/canning/checklist", json=BEANS, headers=CHILD).json()
    assert (answer["altitude_ft"], answer["pressure_psi"], answer["processing_min"]) == (2500, 12, 20)


@pytest.mark.parametrize(("change", "words"), [
    ({"method": "water_bath_canning"}, "NOT safe"),
    ({"food": "banana_bread"}, "Refusing to estimate"),
    ({"altitude_ft": 9000}, "altitude band"),
])
def test_a_refusal_reaches_the_person_with_its_reason(client, change, words):  # noqa: F811
    answer = client.post("/preservation/canning/checklist", json={**BEANS, "altitude_ft": 500, **change}, headers=CHILD)
    assert answer.status_code == 422
    assert words in answer.json()["detail"]


def test_a_step_timer_uses_the_looked_up_minutes(client, timers):  # noqa: F811
    body = {**BEANS, "altitude_ft": 500}
    steps = client.post("/preservation/canning/checklist", json=body, headers=CHILD).json()["steps"]
    assert timers == []
    step = next(s for s in steps if s["timer_title"] == "Process the jars")
    path = "/preservation/canning/checklist/start-timer"
    answer = client.post(path, json={**body, "step_number": step["step_number"], "timer_minutes": 1}, headers=CHILD)
    assert answer.json() == {"scheduled": True, "timer_minutes": 20}
    assert (timers[0]["user"], timers[0]["title"], timers[0]["duration_str"]) == ("jamie", "Canning: Process the jars", "20m")
    assert client.post(path, json={**body, "step_number": 3}, headers=CHILD).status_code == 422


def test_the_seal_reminder_comes_a_day_later(client, timers):  # noqa: F811
    assert client.post("/preservation/canning/seal-check", headers=CHILD).json() == {"scheduled": True}
    assert (timers[0]["duration_str"], timers[0]["timer_type"]) == ("1440m", "reminder")


def test_a_strain_reminder_names_the_jar(client, timers):  # noqa: F811
    path = "/preservation/strain-reminder"
    assert client.post(path, json={"name": "Echinacea Tincture", "days": 28}, headers=CHILD).json() == {"scheduled": True}
    assert (timers[0]["title"], timers[0]["duration_str"]) == ("Ready to strain: Echinacea Tincture", "40320m")
    assert client.post(path, json={"days": 0}, headers=CHILD).status_code == 422
