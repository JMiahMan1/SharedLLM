"""Notification/weather-warning ledger: durable metadata, query filters,
delivery/failure visibility, and permission boundaries."""
import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fakes import FakeRedis
from fastapi.testclient import TestClient

from services.telemetry import notices, store
from services.telemetry.config import INTERNAL_SECRET as EXPECTED_SECRET
from services.telemetry.main import app

HEADERS = {"X-Internal-Secret": EXPECTED_SECRET}
BASE = datetime(2026, 10, 21, 12, 0, tzinfo=UTC)


def asyncio_run(coro):
    return asyncio.run(coro)


@pytest.fixture
def rc(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr("services.telemetry.main._redis", lambda: fake)
    return fake


@pytest.fixture
def client():
    return TestClient(app)


@pytest.fixture
def sent(monkeypatch):
    async def send(user, title, body, data=None, **kw):
        return {"webpush": 1}
    async def publish(session, topic, notice):
        return True
    monkeypatch.setattr("services.telemetry.main.push.send_to_user", send)
    monkeypatch.setattr(notices.ntfy, "publish", publish)


def _post_notice(client, **kw):
    body = {
        "user": "sam",
        "category": "weather_warning",
        "kind": "weather_alert",
        "title": "Freeze Watch for Northwest Pinal County",
        "body": "Freeze Watch: sub-freezing temperatures possible.",
        "data": {"url": "/weather?alert=urn:freeze", "alert": "urn:freeze", "severity": "Moderate", "area": "Northwest Pinal County"},
        "sender": "execution.weather",
    }
    body.update(kw)
    return client.post("/api/telemetry/notify", headers=HEADERS, json=body)


def _post_events(client, viewer="sam", **kw):
    return client.post("/api/telemetry/events", headers=HEADERS, json={"user": viewer, **kw})


def test_weather_warning_ledger_records_structured_metadata(client, rc, sent):
    resp = _post_notice(client)
    assert resp.status_code == 200, resp.text

    events = _post_events(client, "sam", kind="weather").json()["events"]
    assert len(events) == 1
    ev = events[0]
    assert ev["category"] == "weather_warning"
    assert ev["kind"] == "weather"  # normalized journal kind
    assert ev["source_kind"] == "weather_alert"
    assert ev["sender"] == "execution.weather"
    assert "Freeze Watch" in ev["title"]
    assert ev["data"]["area"] == "Northwest Pinal County"
    assert ev["data"]["severity"] == "Moderate"
    assert ev["data"]["alert"] == "urn:freeze"
    assert ev["delivery"]["outbox"] is True
    assert "sam" in ev["recipients"]


def test_query_by_text_finds_freeze_watch_area(client, rc, sent):
    _post_notice(client)
    _post_notice(client, title="Rain on the way", body="Light rain later.",
                 category="weather", kind="weather_event",
                 data={"url": "/weather?day=today"}, sender="execution.weather")

    out = _post_events(client, "sam", kind="weather", q="Freeze Watch Northwest Pinal County").json()["events"]
    assert len(out) == 1
    assert "Freeze Watch" in out[0]["title"]


def test_query_failed_only_surfaces_outbox_failure(client, rc, sent, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("redis down")
    monkeypatch.setattr(store, "push_notification", boom)

    with pytest.raises(RuntimeError):
        _post_notice(client)

    # The failed attempt is still in the ledger for troubleshooting.
    out = _post_events(client, "sam", kind="weather", failed_only=True).json()["events"]
    assert len(out) == 1
    ev = out[0]
    assert ev["delivery"]["outbox"] is False
    assert "RuntimeError" in ev["delivery"]["error"]
    assert "Freeze Watch" in ev["title"]


def test_delivery_failure_reason_visible_for_dropped_preference(client, rc, sent, monkeypatch):
    async def prefs(session, user):
        return {"weather_warning": False}
    monkeypatch.setattr(notices, "preferences", prefs)

    resp = _post_notice(client)
    assert resp.status_code == 200
    body = resp.json()
    assert body["dropped"] == "preference"

    # Dropped-preference record is personal (no leak to family feed).
    out = _post_events(client, "sam", kind="weather").json()["events"]
    assert len(out) == 1
    assert out[0]["delivery"]["dropped"] == "preference"
    assert out[0]["audience"] == "personal"


def test_admin_sees_admin_events_non_admin_does_not(client, rc, sent, monkeypatch):
    # Admin-only notice.
    async def fake_admins(session):
        return ["alex"]
    monkeypatch.setattr(notices, "admins", fake_admins)
    async def fake_role(session, user):
        return "father" if user.lower() == "alex" else "other"
    monkeypatch.setattr(notices, "family_role", fake_role)

    body = {
        "user": "alex",
        "category": "admin",
        "kind": "admin",
        "title": "Service down: rag",
        "body": "health check failed",
        "data": {"url": "/"},
        "sender": "telemetry.health",
    }
    r = client.post("/api/telemetry/notify", headers=HEADERS, json=body)
    assert r.status_code == 200

    admin_view = _post_events(client, "alex", kind="notices").json()["events"]
    assert any(e["title"] == "Service down: rag" for e in admin_view)

    # Non-admin viewer cannot see admin-audience rows (and cannot impersonate by asking).
    other_view = _post_events(client, "sam", kind="notices").json()["events"]
    assert not any(e["title"] == "Service down: rag" for e in other_view)


def test_person_filter_requires_admin_or_self(client, rc, sent):
    _post_notice(client, user="sam")
    # sam can see own
    assert len(_post_events(client, "sam", person="sam").json()["events"]) == 1
    # other user cannot query sam's personal rows
    assert _post_events(client, "leo", person="sam").json()["events"] == []


def test_category_filter(client, rc, sent):
    _post_notice(client)
    _post_notice(client, title="Game night", category="games", kind="game_score",
                 data={"url": "/family?tab=games&play=chess"}, sender="gateway.notices")
    out = _post_events(client, "sam", category="weather_warning").json()["events"]
    assert len(out) == 1
    assert out[0]["category"] == "weather_warning"
