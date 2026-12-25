"""Household celebration cards: seasonal/birthday/anniversary prompts extended to
calendar + announce + decoration scenes (gateway-owned)."""
from datetime import date

import pytest
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from services.gateway import celebrations
from services.gateway import main as gateway_main
from services.gateway.main import app

ADMIN = {"Authorization": "Bearer admin-key"}
USER = {"Authorization": "Bearer user-key"}


@pytest.fixture
def auth(monkeypatch):
    async def authed(request):
        auth = request.headers.get("Authorization")
        if auth in ("Bearer admin-key", "Bearer user-key"):
            return "alex" if "admin" in auth else "jordan"
        raise HTTPException(status_code=401, detail="Authentication required")

    monkeypatch.setattr(gateway_main, "_require_authenticated", authed)
    return authed


@pytest.fixture
def fixed_today(monkeypatch):
    monkeypatch.setattr(celebrations, "_today", lambda: date(2026, 12, 20))
    monkeypatch.setattr(celebrations, "_today_or_http_error", lambda: date(2026, 12, 20))
    return date(2026, 12, 20)


def _execution(monkeypatch, answer=None):
    """Execution's door: refuses what the real one refuses, and answers in its shape."""
    from services.execution import schemas

    doors = {
        "/execute/announce": schemas.AnnouncementRequest,
        "/execute/ha_service": schemas.HAServiceRequest,
        "/execute/calendar": schemas.CalendarRequest,
    }
    calls = []

    async def proxy(request, path, payload=None, **_):
        doors[path](user_context={"user": "jordan"}, **payload)
        calls.append((path, payload))
        return JSONResponse(answer or {"status": "SUCCESS", "message": "Done", "service": "test"})

    monkeypatch.setattr(gateway_main, "_proxy_execution_with_identity", proxy)
    return calls


def test_load_celebrations_catalog_has_seasonal_entries():
    items = celebrations.load_celebrations()
    ids = {i["id"] for i in items}
    assert "new-year" in ids
    assert "christmas-day" in ids
    # Every entry has the required card fields.
    for item in items:
        assert item["id"]
        assert item["name"]
        assert item["kind"] in celebrations.KINDS
        assert isinstance(item["decoration_scenes"], list)
        assert isinstance(item["calendar_keywords"], list)


def test_next_occurrence_rolls_to_next_year():
    assert celebrations.next_occurrence(1, 1, date(2026, 12, 20)) == date(2027, 1, 1)
    assert celebrations.next_occurrence(12, 25, date(2026, 12, 20)) == date(2026, 12, 25)
    # Feb 29 is observed on Feb 28 in non-leap years (stable, no silent skip).
    assert celebrations.next_occurrence(2, 29, date(2025, 3, 1)) == date(2026, 2, 28)
    assert celebrations.next_occurrence(2, 29, date(2024, 2, 28)) == date(2024, 2, 29)


def test_build_card_contains_calendar_announce_and_decoration_scenes():
    item = {
        "id": "birthday-sam",
        "name": "Sam's Birthday",
        "kind": "birthday",
        "month": 12,
        "day": 21,
        "announcement_template": "Happy Birthday, Sam!",
        "prompt": "Wish Sam a happy birthday.",
        "decoration_scenes": [
            {"domain": "scene", "service": "turn_on", "service_data": {"entity_id": "scene.party"}}
        ],
        "calendar_keywords": ["birthday"],
        "active": True,
        "source": "config",
    }
    card = celebrations.build_card(item, date(2026, 12, 20))
    assert card["id"] == "birthday-sam"
    assert card["kind"] == "birthday"
    assert card["date"] == "2026-12-21"
    assert card["days_until"] == 1
    # announce
    assert card["announcement"]["text"] == "Happy Birthday, Sam!"
    assert card["announcement"]["prompt"] == "Wish Sam a happy birthday."
    assert card["announce"]["text"] == "Happy Birthday, Sam!"
    # decoration scenes
    assert card["decoration_scenes"] == [
        {"domain": "scene", "service": "turn_on", "service_data": {"entity_id": "scene.party"}}
    ]
    # calendar
    assert card["calendar"]["suggested_event"]["summary"] == "Sam's Birthday"
    assert card["calendar"]["suggested_event"]["start_time"] == "2026-12-21T00:00:00"
    assert card["calendar"]["suggested_event"]["all_day"] is True


def test_upcoming_cards_filters_by_window_and_sorts():
    items = [
        {"id": "a", "name": "Soon", "kind": "seasonal", "month": 12, "day": 21, "announcement_template": "Soon!", "prompt": "", "decoration_scenes": [], "calendar_keywords": [], "active": True},
        {"id": "b", "name": "Later", "kind": "seasonal", "month": 1, "day": 5, "announcement_template": "Later!", "prompt": "", "decoration_scenes": [], "calendar_keywords": [], "active": True},
        {"id": "c", "name": "Too far", "kind": "seasonal", "month": 6, "day": 1, "announcement_template": "Far", "prompt": "", "decoration_scenes": [], "calendar_keywords": [], "active": True},
    ]
    cards = celebrations.upcoming_cards(items, date(2026, 12, 20), days_ahead=30)
    assert [c["id"] for c in cards] == ["a", "b"]
    assert cards[0]["days_until"] == 1
    assert cards[1]["days_until"] == 16


def test_birthday_and_anniversary_prompts_are_generated():
    b = celebrations.announcement_text({"kind": "birthday", "name": "Alex", "announcement_template": ""}, person="Alex")
    assert "Happy Birthday" in b
    assert "Alex" in b
    p = celebrations.prompt_text({"kind": "anniversary", "name": "Sam & Pat", "prompt": ""}, person="Sam & Pat")
    assert "anniversary" in p.lower()
    assert "Sam & Pat" in p


def test_card_from_calendar_event_detects_birthday():
    event = {
        "id": "ev1",
        "summary": "Alex's Birthday",
        "start_time": "2026-12-22T00:00:00",
        "end_time": "2026-12-22T23:59:59",
        "all_day": True,
        "calendar_name": "Family",
    }
    card = celebrations.card_from_calendar_event(event, date(2026, 12, 20))
    assert card is not None
    assert card["kind"] == "birthday"
    assert card["source"] == "calendar"
    assert card["date"] == "2026-12-22"
    assert card["days_until"] == 2
    assert card["person"] == "Alex"
    assert "Alex" in card["announcement"]["text"]
    assert card["calendar"]["event_id"] == "ev1"
    assert card["calendar"]["calendar_name"] == "Family"


def test_card_from_calendar_event_ignores_non_celebration():
    event = {"id": "ev2", "summary": "Dentist appointment", "start_time": "2026-12-22T10:00:00"}
    assert celebrations.card_from_calendar_event(event, date(2026, 12, 20)) is None


def test_merge_cards_dedupes_preferring_config():
    config = [{"id": "new-year", "name": "New Year", "kind": "seasonal", "date": "2027-01-01", "days_until": 12, "source": "config"}]
    cal = [{"id": "calendar-1", "name": "New Year", "kind": "seasonal", "date": "2027-01-01", "days_until": 12, "source": "calendar"}]
    merged = celebrations.merge_cards(config, cal)
    assert len(merged) == 1
    assert merged[0]["source"] == "config"


def test_prompts_endpoint(auth):
    client = TestClient(app)
    resp = client.get("/api/celebrations/prompts", params={"kind": "birthday", "name": "Alex"}, headers=USER)
    assert resp.status_code == 200
    body = resp.json()
    assert body["kind"] == "birthday"
    assert "Alex" in body["announcement"]
    assert "Alex" in body["prompt"]


def test_cards_endpoint_returns_upcoming_cards(auth, fixed_today, monkeypatch):
    monkeypatch.setattr(celebrations, "load_celebrations", lambda path=None: [
        {"id": "xmas", "name": "Christmas Day", "kind": "seasonal", "month": 12, "day": 25,
         "announcement_template": "Merry Christmas!", "prompt": "Christmas prompt",
         "decoration_scenes": [{"domain": "scene", "service": "turn_on", "service_data": {"entity_id": "scene.xmas"}}],
         "calendar_keywords": ["christmas"], "active": True, "source": "config", "person": None},
        {"id": "far", "name": "Far Away", "kind": "seasonal", "month": 6, "day": 1,
         "announcement_template": "Far", "prompt": "", "decoration_scenes": [], "calendar_keywords": [], "active": True, "source": "config"},
    ])
    client = TestClient(app)
    resp = client.get("/api/celebrations/cards", params={"days_ahead": 30}, headers=USER)
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    card = body["cards"][0]
    assert card["id"] == "xmas"
    assert card["announce"]["text"] == "Merry Christmas!"
    assert card["decoration_scenes"][0]["service_data"]["entity_id"] == "scene.xmas"
    assert card["calendar"]["suggested_event"]["summary"] == "Christmas Day"


def test_cards_endpoint_includes_calendar_matches(auth, fixed_today, monkeypatch):
    monkeypatch.setattr(celebrations, "load_celebrations", lambda path=None: [])
    async def fake_events(request, days_ahead, today=None):
        return [{"id": "ev1", "summary": "Pat's Birthday", "start_time": "2026-12-24T00:00:00"}]
    monkeypatch.setattr(celebrations, "_calendar_events", fake_events)
    client = TestClient(app)
    resp = client.get("/api/celebrations/cards", params={"days_ahead": 30, "include_calendar": True}, headers=USER)
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    assert body["cards"][0]["kind"] == "birthday"
    assert body["cards"][0]["source"] == "calendar"


def test_announce_endpoint_dispatches_to_execution(auth, fixed_today, monkeypatch):
    monkeypatch.setattr(celebrations, "load_celebrations", lambda path=None: [
        {"id": "xmas", "name": "Christmas Day", "kind": "seasonal", "month": 12, "day": 25,
         "announcement_template": "Merry Christmas!", "prompt": "", "decoration_scenes": [], "calendar_keywords": [], "active": True, "source": "config"},
    ])
    calls = _execution(monkeypatch)
    client = TestClient(app)
    resp = client.post("/api/celebrations/cards/xmas/announce", params={"days_ahead": 30}, headers=USER)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["announcement"]["text"] == "Merry Christmas!"
    assert calls == [("/execute/announce", {"message": "Merry Christmas!"})]


def test_decorate_endpoint_triggers_scene_actions(auth, fixed_today, monkeypatch):
    monkeypatch.setattr(celebrations, "load_celebrations", lambda path=None: [
        {"id": "xmas", "name": "Christmas Day", "kind": "seasonal", "month": 12, "day": 25,
         "announcement_template": "Merry Christmas!", "prompt": "",
         "decoration_scenes": [
             {"domain": "scene", "service": "turn_on", "service_data": {"entity_id": "scene.christmas"}},
             {"domain": "light", "service": "turn_on", "service_data": {"entity_id": "light.tree", "brightness_pct": 80}},
         ],
         "calendar_keywords": [], "active": True, "source": "config"},
    ])
    calls = _execution(monkeypatch)
    client = TestClient(app)
    resp = client.post("/api/celebrations/cards/xmas/decorate", params={"days_ahead": 30}, headers=USER)
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["applied"] == 2
    assert calls[0] == ("/execute/ha_service", {"domain": "scene", "service": "turn_on", "entity_id": "scene.christmas", "service_data": {"entity_id": "scene.christmas"}})
    assert calls[1][1]["service_data"]["entity_id"] == "light.tree"


def test_decorate_endpoint_fails_clearly_when_no_scenes(auth, fixed_today, monkeypatch):
    monkeypatch.setattr(celebrations, "load_celebrations", lambda path=None: [
        {"id": "plain", "name": "Plain Day", "kind": "seasonal", "month": 12, "day": 25,
         "announcement_template": "Hi", "prompt": "", "decoration_scenes": [], "calendar_keywords": [], "active": True, "source": "config"},
    ])
    client = TestClient(app)
    resp = client.post("/api/celebrations/cards/plain/decorate", params={"days_ahead": 30}, headers=USER)
    assert resp.status_code == 422
    assert "no decoration scenes configured" in resp.json()["detail"].lower()


def test_the_calendar_is_read_as_the_person_who_asked(auth, fixed_today, monkeypatch):
    monkeypatch.setattr(celebrations, "load_celebrations", lambda path=None: [])
    calls = _execution(monkeypatch, {
        "status": "SUCCESS", "message": "1 event", "service": "calendar",
        "events": [{"id": "ev1", "summary": "Pat's Birthday", "start_time": "2026-12-24T00:00:00"}],
    })
    resp = TestClient(app).get("/api/celebrations/cards", params={"include_calendar": True}, headers=USER)
    assert [card["name"] for card in resp.json()["cards"]] == ["Pat's Birthday"]
    assert [path for path, _ in calls] == ["/execute/calendar"]


def test_an_announcement_that_failed_is_not_reported_as_made(auth, fixed_today, monkeypatch):
    monkeypatch.setattr(celebrations, "load_celebrations", lambda path=None: [
        {"id": "xmas", "name": "Christmas Day", "kind": "seasonal", "month": 12, "day": 25,
         "announcement_template": "Merry Christmas!", "active": True, "source": "config"},
    ])
    _execution(monkeypatch, {"status": "FAILURE", "message": "No speaker could be reached", "service": "announce"})
    resp = TestClient(app).post("/api/celebrations/cards/xmas/announce", headers=USER)
    assert resp.status_code == 502
    assert resp.json()["detail"] == "No speaker could be reached"


def test_a_decoration_without_a_device_is_refused_when_the_config_is_read():
    with pytest.raises(ValueError, match="entity_id"):
        celebrations.normalize_celebration({
            "id": "xmas", "name": "Christmas", "kind": "seasonal", "month": 12, "day": 25,
            "decoration_scenes": [{"domain": "scene", "service": "turn_on"}],
        })
