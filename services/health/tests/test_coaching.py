"""The health coach: coaching rules, their tick, and the bus timer that drives it.

Every nudge is checked against the shared quiet-hours helper, and a held nudge
never writes state -- the tests below pin both promises, plus the API's
validation and the idempotent bus timer.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from sqlmodel import Session

from services.common import notify
from services.health import coaching
from services.health.models import CoachingRule, HealthProfile

LOCAL_TZ = ZoneInfo("Etc/GMT+7")
#: A quiet window that covers the tick times the hold test uses. Window
#: values are Identity dicts (or JSON strings of one) -- see parse_window.
QUIET_14_15 = {"quiet_hours_window": {"start": 14, "end": 15}}


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Nudges the coach sends, recorded instead of delivered."""
    out: list[dict] = []

    async def send_result(payload, **kw):
        out.append(payload)
        return notify.NotifySendResult("sent")

    monkeypatch.setattr(coaching.notify, "send_result", send_result)
    return out


@pytest.fixture(autouse=True)
def quiet_settings(monkeypatch):
    """Pin the quiet-hours settings source so no test reaches for Identity."""

    async def fetch(client=None):
        return {}

    monkeypatch.setattr(coaching.quiet_hours, "fetch_settings", fetch)


def local_at(day: int, hour: int, minute: int = 0) -> datetime:
    """A tick instant in the tests' own time zone."""
    return datetime(2026, 11, day, hour, minute, tzinfo=LOCAL_TZ)


def add_rule(engine, user: str, **fields) -> CoachingRule:
    rule = CoachingRule(user_id=user, **fields)
    with Session(engine) as session:
        session.add(rule)
        session.commit()
        session.refresh(rule)
    return rule


def get_rule(engine, rule_id: int) -> CoachingRule:
    with Session(engine) as session:
        row = session.get(CoachingRule, rule_id)
        assert row is not None
        session.refresh(row)
        return row


async def tick(engine, now, *, settings: dict | None = None):
    """One tick against the test engine, reporting only what mattered."""
    report = await coaching.tick_once(lambda: engine, lambda: LOCAL_TZ, now, settings=settings or {})
    return report


# --- validation --------------------------------------------------------------


def test_validate_rules_accepts_daily_and_interval():
    clean = coaching.validate_rules([
        {"kind": "hydration", "cadence": "daily", "at_hour": 9, "at_minute": 30},
        {"kind": "movement", "cadence": "interval", "interval_minutes": 90, "start_hour": 9, "end_hour": 21},
        {"kind": "sleep", "cadence": "daily", "at_hour": 21, "enabled": False},
    ])
    assert clean == [
        {"kind": "hydration", "cadence": "daily", "enabled": True, "at_hour": 9, "at_minute": 30},
        {"kind": "movement", "cadence": "interval", "enabled": True, "interval_minutes": 90, "start_hour": 9, "end_hour": 21},
        {"kind": "sleep", "cadence": "daily", "enabled": False, "at_hour": 21, "at_minute": 0},
    ]


@pytest.mark.parametrize("row,expected_in", [
    ({"kind": "sunshine", "cadence": "daily", "at_hour": 9}, "coaching kind"),
    ({"kind": "hydration", "cadence": "hourly", "at_hour": 9}, "cadence must be one of"),
    ({"kind": "hydration", "cadence": "daily", "at_hour": 24}, "at_hour must be between"),
    ({"kind": "hydration", "cadence": "daily", "at_hour": 9, "at_minute": 61}, "at_minute must be between"),
    ({"kind": "hydration", "cadence": "daily"}, "at_hour must be a whole number"),
    ({"kind": "hydration", "cadence": "interval", "interval_minutes": 10, "start_hour": 9, "end_hour": 21}, "interval_minutes must be between"),
    ({"kind": "hydration", "cadence": "interval", "interval_minutes": 361, "start_hour": 9, "end_hour": 21}, "interval_minutes must be between"),
    ({"kind": "hydration", "cadence": "interval", "interval_minutes": 60, "start_hour": 21, "end_hour": 9}, "later than start_hour"),
    ({"kind": "hydration", "cadence": "interval", "interval_minutes": 60, "start_hour": 9, "end_hour": 9}, "later than start_hour"),
    ({"kind": "hydration", "cadence": "interval", "interval_minutes": 60}, "start_hour must be a whole number"),
])
def test_validate_rules_rejects_with_a_plain_reason(row, expected_in):
    with pytest.raises(ValueError) as caught:
        coaching.validate_rules([row])
    assert expected_in in str(caught.value)


def test_validate_rules_rejects_two_rules_of_one_kind_and_a_bare_list():
    with pytest.raises(ValueError) as caught:
        coaching.validate_rules([
            {"kind": "hydration", "cadence": "daily", "at_hour": 9},
            {"kind": "hydration", "cadence": "daily", "at_hour": 10},
        ])
    assert "at most one per kind" in str(caught.value)
    with pytest.raises(ValueError):
        coaching.validate_rules({"kind": "hydration"})  # not a list


# --- the API: rules a person keeps -------------------------------------------


def test_put_and_get_rules_round_trip(client):
    put = client.put("/coaching/rules", json={"rules": [
        {"kind": "hydration", "cadence": "daily", "at_hour": 9, "at_minute": 30},
        {"kind": "movement", "cadence": "interval", "interval_minutes": 60, "start_hour": 9, "end_hour": 21},
    ]})
    assert put.status_code == 200
    body = put.json()
    assert [r["kind"] for r in body["rules"]] == ["hydration", "movement"]
    assert body["rules"][0]["at_minute"] == 30 and body["rules"][0]["enabled"] is True
    assert [k["kind"] for k in body["catalog"]] == ["hydration", "sleep", "movement"]
    got = client.get("/coaching/rules").json()
    assert got["rules"] == body["rules"]
    # Replacing the set drops the kinds that went away, and updates the kept one.
    put2 = client.put("/coaching/rules", json={"rules": [
        {"kind": "hydration", "cadence": "daily", "at_hour": 8},
    ]})
    assert put2.status_code == 200
    rules = client.get("/coaching/rules").json()["rules"]
    assert [r["kind"] for r in rules] == ["hydration"]
    assert rules[0]["at_hour"] == 8


def test_put_rules_rejects_a_bad_rule_with_the_reason(client):
    resp = client.put("/coaching/rules", json={"rules": [{"kind": "hydration", "cadence": "daily", "at_hour": 99}]})
    assert resp.status_code == 400
    assert "at_hour" in resp.json()["detail"]


# --- the tick: daily nudges ----------------------------------------------------


async def test_daily_rule_sends_once_and_records_the_day(engine, sent):
    rule = add_rule(engine, "alex", kind="hydration", cadence="daily", at_hour=14)
    sent.clear()
    report = await tick(engine, local_at(16, 14, 5))
    assert report["sent"] == 1
    payload = sent[0]
    assert payload["user"] == "alex" and payload["kind"] == "coach_hydration"
    assert payload["category"] == "health" and "water" in payload["body"].lower()
    assert payload["once"] == "coach:hydration:alex:2026-11-16"
    assert payload["data"]["link"]["route"] == "health" and payload["data"]["link"]["query"]["tab"] == "today"
    assert get_rule(engine, rule.id).last_sent_local_day == "2026-11-16"
    assert get_rule(engine, rule.id).last_sent_at is not None
    # A second tick the same day sends nothing more, whatever the clock says.
    assert (await tick(engine, local_at(16, 14, 25)))["sent"] == 0
    assert (await tick(engine, local_at(16, 23, 0)))["sent"] == 0
    # The next day it is due again at the same time.
    sent.clear()
    assert (await tick(engine, local_at(17, 14, 5)))["sent"] == 1
    assert sent[0]["once"].endswith("2026-11-17")


async def test_daily_rule_outside_its_window_never_sends(engine):
    add_rule(engine, "alex", kind="sleep", cadence="daily", at_hour=14)
    # Before the strike, after the 30-minute window, and on another day's hours.
    for now in (local_at(16, 13, 59), local_at(16, 14, 31), local_at(16, 20, 0)):
        assert (await tick(engine, now))["sent"] == 0


async def test_daily_rule_missed_because_of_quiet_hours_is_skipped_not_caught_up(engine, sent):
    rule = add_rule(engine, "alex", kind="hydration", cadence="daily", at_hour=14)
    # The household sleeps through the nudge: held, and nothing written.
    report = await tick(engine, local_at(16, 14, 5), settings=QUIET_14_15)
    assert report["held"] == 1 and report["sent"] == 0
    entry = report["rules"][0]
    assert entry["status"] == "held_quiet_hours"
    assert get_rule(engine, rule.id).last_sent_at is None
    # Later that day the window is long gone: skipped for today, no backlog.
    assert (await tick(engine, local_at(16, 15, 30)))["sent"] == 0
    assert get_rule(engine, rule.id).last_sent_at is None
    # The next day, awake, it goes out.
    sent.clear()
    assert (await tick(engine, local_at(17, 14, 5)))["sent"] == 1


async def test_person_quiet_hours_override_beats_the_household_window(engine):
    add_rule(engine, "alex", kind="hydration", cadence="daily", at_hour=14)
    # Household wide awake at 14:00, but Alex personally naps 13-15.
    report = await tick(
        engine, local_at(16, 14, 5),
        settings={"quiet_hours:person:alex": {"start": 13, "end": 15}},
    )
    assert report["held"] == 1 and report["sent"] == 0


# --- the tick: interval nudges -------------------------------------------------


async def test_interval_rule_anchors_at_window_start_plus_interval(engine, sent):
    rule = add_rule(
        engine, "alex", kind="movement", cadence="interval",
        interval_minutes=120, start_hour=9, end_hour=21,
    )
    # The first nudge of the day waits for the window plus one interval...
    assert (await tick(engine, local_at(16, 9, 30)))["sent"] == 0
    sent.clear()
    assert (await tick(engine, local_at(16, 11, 0)))["sent"] == 1
    assert sent[0]["kind"] == "coach_movement"
    once_first = sent[0]["once"]
    # ...then keeps the interval, anchored on the send.
    assert (await tick(engine, local_at(16, 12, 59)))["sent"] == 0
    sent.clear()
    assert (await tick(engine, local_at(16, 13, 0)))["sent"] == 1
    assert sent[0]["once"] != once_first  # a new slot, its own once key
    row = get_rule(engine, rule.id)
    assert row.last_sent_at is not None
    # Outside the waking window: nothing, whatever the interval says.
    for now in (local_at(16, 8, 59), local_at(16, 21, 0), local_at(17, 6, 0)):
        assert (await tick(engine, now))["sent"] == 0


async def test_interval_rule_starts_fresh_each_morning(engine, sent):
    rule = add_rule(engine, "alex", kind="hydration", cadence="interval", interval_minutes=60, start_hour=9, end_hour=21)
    yesterday_evening = local_at(15, 20, 0).astimezone(UTC).isoformat()
    with Session(engine) as session:
        row = session.get(CoachingRule, rule.id)
        row.last_sent_at = yesterday_evening
        session.add(row)
        session.commit()
    # Yesterday's last send does not carry into today's window: the day's
    # first nudge is interval minutes after the window opens, not overdue.
    assert (await tick(engine, local_at(16, 9, 30)))["sent"] == 0
    sent.clear()
    assert (await tick(engine, local_at(16, 10, 0)))["sent"] == 1
    assert sent[0]["once"].startswith("coach:hydration:alex:2026-11-16T10:0")


# --- the coach switch and quiet hours ------------------------------------------


async def test_coach_switch_off_silences_nudges_without_touching_state(engine, sent):

    from services.health.models import HealthPreferences

    add_rule(engine, "alex", kind="hydration", cadence="daily", at_hour=14)
    with Session(engine) as session:
        session.add(HealthPreferences(user_id="alex", metrics_json=json.dumps({"coach": False})))
        session.commit()
    report = await tick(engine, local_at(16, 14, 5))
    assert report["sent"] == 0 and report["rules"][0]["status"] == "off"
    assert sent == []


async def test_minor_profiles_get_their_own_nudges(engine, sent):
    add_rule(engine, "kay", kind="movement", cadence="daily", at_hour=14)
    with Session(engine) as session:
        session.add(HealthProfile(user_id="kay", kid_mode=True))
        session.commit()
    sent.clear()
    report = await tick(engine, local_at(16, 14, 5))
    assert report["sent"] == 1
    assert sent[0]["user"] == "kay"  # the nudge goes to the person themselves


# --- the endpoint the bus calls -------------------------------------------------


def test_tick_endpoint_runs_one_pass(client, sent):
    body = client.put("/coaching/rules", json={"rules": [
        {"kind": "hydration", "cadence": "daily", "at_hour": 12},  # frozen clock is local noon
    ]}).json()
    assert body["rules"][0]["user_id"] == "alex"
    sent.clear()
    report = client.post("/coaching/tick").json()
    assert report["sent"] == 1 and report["rules"][0]["status"] == "sent"
    assert sent[0]["user"] == "alex"
    rules = client.get("/coaching/rules").json()["rules"]
    assert rules[0]["last_sent_local_day"] == "2026-11-15"


# --- the bus timer ---------------------------------------------------------------


class FakeRC:
    def __init__(self):
        self.data: dict[str, str] = {}
        self.down = False

    async def get(self, key: str):
        if self.down:
            raise RuntimeError("redis is down")
        return self.data.get(key)

    async def set(self, key: str, value: str):
        if self.down:
            raise RuntimeError("redis is down")
        self.data[key] = value


async def test_ensure_bus_tick_writes_the_timer_once(fake_rc):
    rc = fake_rc
    now = datetime(2026, 11, 16, 17, 0, tzinfo=UTC)
    assert await coaching.ensure_bus_tick(rc, now=now) is True
    record = json.loads(rc.data[coaching.TICK_KEY])
    assert coaching.TICK_KEY == "timer:__health__:health-coaching-tick"
    assert record["id"] == "health-coaching-tick" and record["user_id"] == "__health__"
    assert record["active"] is True and record["recurrence"] == "every 5 minutes"
    assert record["target"] == {"service": "health", "path": "/coaching/tick", "method": "POST"}
    assert datetime.fromisoformat(record["expires_at"]) - now == timedelta(seconds=coaching.INTERVAL_S)
    # Idempotent: a still-active timer is left alone.
    assert await coaching.ensure_bus_tick(rc, now=now) is False
    assert len(rc.data) == 1
    # An inactive or gone timer is written again (someone deleted/paused it).
    rc.data[coaching.TICK_KEY] = json.dumps({**record, "active": False})
    assert await coaching.ensure_bus_tick(rc, now=now) is True
    assert json.loads(rc.data[coaching.TICK_KEY])["active"] is True


async def test_ensure_bus_tick_survives_a_down_bus(fake_rc):
    fake_rc.down = True
    assert await coaching.ensure_bus_tick(fake_rc) is False  # never raises


async def test_bus_loop_accepts_sync_redis_factory(fake_rc):
    import asyncio

    task = asyncio.create_task(coaching.bus_loop(lambda: fake_rc, interval_s=60))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert coaching.TICK_KEY in fake_rc.data


@pytest.fixture
def fake_rc():
    return FakeRC()
