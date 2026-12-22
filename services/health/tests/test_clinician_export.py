"""Tests for the clinician export/print summary.

The export is consent-gated and read-only, so most of these tests pin the
refusals and the omissions: no export without consent, no free-text notes
anywhere, no cycle data without a second switch (and never for a minor), and
no calorie or weight framing for a profile in kid mode.
"""
from __future__ import annotations

import json

from sqlmodel import Session, select

from services.health.models import ClinicianConsent, SleepSession
from services.health.tests.frozen_clock import FROZEN_TODAY

TODAY = FROZEN_TODAY


def _turn_consent_on(client, **changes):
    body = {"consented": True, "include_cycle": False, **changes}
    return client.put("/clinician-export/consent", json=body)


class TestConsentGate:
    def test_the_export_is_refused_until_the_member_consented(self, client):
        assert client.get("/clinician-export").status_code == 403
        state = client.get("/clinician-export/consent").json()
        assert state == {
            "consented": False,
            "consented_at": None,
            "include_cycle": False,
            "cycle_allowed": False,
        }

    def test_consented_export_says_when_consent_was_given(self, client):
        assert _turn_consent_on(client).status_code == 200
        state = client.get("/clinician-export/consent").json()
        assert state["consented"] is True
        assert state["consented_at"] is not None
        assert state["consented_at"].startswith(TODAY)
        assert client.get("/clinician-export").status_code == 200

    def test_turning_consent_off_leaves_nothing_to_honour(self, client):
        _turn_consent_on(client)
        off = client.put("/clinician-export/consent", json={"consented": False})
        assert off.status_code == 200
        state = client.get("/clinician-export/consent").json()
        assert state["consented"] is False and state["consented_at"] is None
        assert client.get("/clinician-export").status_code == 403

    def test_the_window_is_bounded(self, client):
        _turn_consent_on(client)
        assert client.get("/clinician-export", params={"days": 6}).status_code == 422
        assert client.get("/clinician-export", params={"days": 366}).status_code == 422
        assert client.get("/clinician-export", params={"days": 90}).status_code == 200


class TestPrivacy:
    def _consented_member(self, client, **profile):
        client.put(
            "/profile",
            json={"display_name": "Alex", "birth_year": 1990, "sex": "male", **profile},
        )
        _turn_consent_on(client)

    def test_no_free_text_note_reaches_the_summary(self, client):
        self._consented_member(client)
        client.post(
            "/sleep",
            json={"night": TODAY, "duration_minutes": 420, "note": "slept badly after the party"},
        )
        client.put(f"/checkins/{TODAY}", json={"energy": 3, "note": "headache since morning"})
        body = client.get("/clinician-export").json()
        dumped = json.dumps(body)
        assert '"note"' not in dumped
        assert "slept badly after the party" not in dumped
        assert "headache since morning" not in dumped
        assert body["sleep"]["nights"][0]["night"] == TODAY
        assert body["checkins"]["days_logged"] == 1
        assert body["checkins"]["average_energy"] == 3.0

    def test_fasting_and_sharing_are_never_exported(self, client):
        self._consented_member(client)
        client.post("/metrics", json={"samples": [{"metric": "water", "value": 250, "unit": "ml"}]})
        client.put("/shares", json={"viewer": "sam", "scope": "sleep", "enabled": True})
        body = client.get("/clinician-export").json()
        assert "fasting" in body["excluded"]
        assert "family sharing grants" in body["excluded"]
        assert "shares" not in json.dumps(body)

    def test_sleep_nights_carry_no_stage_data(self, client):
        self._consented_member(client)
        client.post(
            "/sleep",
            json={"night": TODAY, "duration_minutes": 420, "stages": {"deep": 90}},
        )
        body = client.get("/clinician-export").json()
        assert "stages" not in json.dumps(body["sleep"])
        assert body["sleep"]["nights"][0]["duration_minutes"] == 420


class TestCycle:
    def _adult_female(self, client):
        client.put(
            "/profile",
            json={"display_name": "May", "birth_year": 1990, "sex": "female", "kid_mode": False},
        )

    def test_cycle_stays_out_until_its_own_switch(self, client):
        self._adult_female(client)
        client.put("/cycle/settings", json={"enabled": True})
        client.post("/cycle/periods", json={"start_day": TODAY, "flow": "medium"})
        _turn_consent_on(client)
        body = client.get("/clinician-export").json()
        assert body["cycle"] is None
        assert "cycle" in body["excluded"]

    def test_cycle_data_when_explicitly_included(self, client):
        self._adult_female(client)
        client.put("/cycle/settings", json={"enabled": True})
        client.post("/cycle/periods", json={"start_day": TODAY, "flow": "medium"})
        client.put(f"/cycle/logs/{TODAY}", json={"symptoms": ["cramps"], "note": "private detail"})
        _turn_consent_on(client, include_cycle=True)
        body = client.get("/clinician-export").json()
        section = body["cycle"]
        assert section is not None
        assert section["periods"][0]["start_day"] == TODAY
        assert section["logs"][0]["symptoms"] == ["cramps"]
        # The owner's words stay home, even inside the cycle section.
        assert "note" not in json.dumps(section)

    def test_a_minor_may_not_include_cycle_data(self, client):
        client.put(
            "/profile",
            json={"display_name": "Kit", "birth_year": 2012, "sex": "female", "kid_mode": True},
        )
        client.put("/cycle/settings", json={"enabled": True})
        response = _turn_consent_on(client, include_cycle=True)
        assert response.status_code == 422
        body = client.get("/clinician-export").json()
        assert body["cycle"] is None

    def test_cycle_allowed_flag_follows_the_profile(self, client):
        self._adult_female(client)
        assert client.get("/clinician-export/consent").json()["cycle_allowed"] is True
        client.put("/profile", json={"sex": "male"})
        assert client.get("/clinician-export/consent").json()["cycle_allowed"] is False

    def test_tracking_off_says_so_instead_of_exporting_nothing(self, client):
        self._adult_female(client)
        # Periods are recorded even when the panel is off, but the export
        # honours the exposure switch like every sharing surface does.
        client.post("/cycle/periods", json={"start_day": TODAY, "flow": "medium"})
        _turn_consent_on(client, include_cycle=True)
        body = client.get("/clinician-export").json()
        assert body["cycle"] is None
        assert any(entry.startswith("cycle") for entry in body["excluded"])


class TestKidMode:
    def _kid(self, client):
        client.put(
            "/profile",
            json={"display_name": "Kit", "birth_year": 2012, "sex": "male", "kid_mode": True},
        )

    def test_no_weight_or_calorie_framing_for_a_child(self, client):
        self._kid(client)
        client.post(
            "/metrics",
            json={
                "samples": [
                    {"metric": "weight", "value": 40, "unit": "kg"},
                    {"metric": "resting_hr", "value": 80, "unit": "bpm"},
                ]
            },
        )
        client.post(
            "/food",
            json={"day": TODAY, "meal": "lunch", "name": "Sandwich", "calories": 350},
        )
        _turn_consent_on(client)
        body = client.get("/clinician-export").json()
        assert "weight" not in body["measurements"]
        assert "body_fat" not in body["measurements"]
        assert body["measurements"]["resting_hr"]["latest"]["value"] == 80.0
        assert body["nutrition"]["average_calories"] is None
        for name in ("weight", "body_fat", "calories"):
            assert name in body["excluded"]

    def test_an_adult_export_carries_the_numbers(self, client):
        client.put(
            "/profile",
            json={"display_name": "Alex", "birth_year": 1990, "sex": "male"},
        )
        client.post(
            "/metrics",
            json={"samples": [{"metric": "weight", "value": 70, "unit": "kg"}]},
        )
        client.post(
            "/food",
            json={"day": TODAY, "meal": "lunch", "name": "Sandwich", "calories": 350},
        )
        _turn_consent_on(client)
        body = client.get("/clinician-export").json()
        assert body["measurements"]["weight"]["latest"]["value"] == 70.0
        assert body["nutrition"]["average_calories"] == 350.0


class TestSummaryShape:
    def _adult(self, client):
        client.put(
            "/profile",
            json={
                "display_name": "Alex",
                "birth_year": 1990,
                "height_cm": 180,
                "sex": "male",
                "sleep_need_minutes": 450,
                "water_goal_ml": 2000,
            },
        )

    def test_measurements_summarise_the_window(self, client):
        self._adult(client)
        samples = [
            {"metric": "resting_hr", "value": value, "unit": "bpm", "recorded_at": f"{TODAY[:8]}{day:02d}T08:00:00"}
            for day, value in ((10, 60), (11, 62), (12, 64))
        ]
        client.post("/metrics", json={"samples": samples})
        _turn_consent_on(client)
        body = client.get("/clinician-export").json()
        hr = body["measurements"]["resting_hr"]
        assert hr["count"] == 3
        assert hr["min"] == 60.0 and hr["max"] == 64.0
        assert hr["latest"]["value"] == 64.0
        assert hr["unit"] == "bpm"
        assert len(hr["trend"]) >= 1

    def test_sleep_and_water_averages(self, client):
        self._adult(client)
        client.post(
            "/sleep",
            json={"night": TODAY, "duration_minutes": 420, "efficiency": 90, "quality": 4},
        )
        client.post(
            "/metrics",
            json={
                "samples": [
                    {"metric": "water", "value": 250, "unit": "ml", "recorded_at": f"{TODAY}T08:00:00"},
                    {"metric": "water", "value": 250, "unit": "ml", "recorded_at": f"{TODAY}T14:00:00"},
                ]
            },
        )
        _turn_consent_on(client)
        body = client.get("/clinician-export").json()
        assert body["sleep"]["average_minutes"] == 420.0
        assert body["sleep"]["average_efficiency"] == 90.0
        assert body["sleep"]["need_minutes"] == 450
        assert body["nutrition"]["average_water_ml"] == 500.0
        assert body["nutrition"]["water_goal_ml"] == 2000

    def test_missing_data_stays_missing(self, client):
        self._adult(client)
        _turn_consent_on(client)
        body = client.get("/clinician-export").json()
        assert body["measurements"]["weight"]["latest"] is None
        assert body["sleep"]["average_minutes"] is None
        assert body["nutrition"]["average_calories"] is None
        assert body["checkins"]["days_logged"] == 0

    def test_the_export_changes_nothing(self, client, engine):
        self._adult(client)
        client.post(
            "/sleep",
            json={"night": TODAY, "duration_minutes": 420},
        )
        with Session(engine) as session:
            before = session.exec(select(SleepSession)).all()
        _turn_consent_on(client)
        client.get("/clinician-export")
        client.get("/clinician-export")
        with Session(engine) as session:
            after = session.exec(select(SleepSession)).all()
            consents = session.exec(select(ClinicianConsent)).all()
        assert len(before) == len(after) == 1
        assert len(consents) == 1 and consents[0].consented is True
