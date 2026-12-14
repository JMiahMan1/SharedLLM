"""Alarms set on a voice satellite (e.g. ``assist_satellite.jarvis_show`` on the Echo Show)
store and ring that satellite: add-time satellite resolution and fire-time reliability.
"""
import json
from unittest.mock import AsyncMock

import pytest

from services.execution import capability_index, ha_client, satellite_timers
from services.execution.handlers import timer as timer_mod
from services.execution.handlers.timer import handle_timer
from services.execution.schemas import TimerRequest, UserContext

HUB = "http://hub.example.test:8123"
SAT = "assist_satellite.jarvis_show"


class MockRedis:
    def __init__(self):
        self.store = {}

    async def set(self, key, val, **_):
        self.store[key] = val

    async def get(self, key):
        return self.store.get(key)

    async def keys(self, pattern):
        prefix = pattern.replace("*", "")
        return [k for k in self.store if k.startswith(prefix)]

    async def delete(self, key):
        return 1 if self.store.pop(key, None) is not None else 0


@pytest.fixture
def hub_calls(monkeypatch):
    calls = AsyncMock(return_value={"ok": True, "status_code": 200})
    monkeypatch.setattr(satellite_timers.ha_client, "call_service", calls)
    monkeypatch.setattr(timer_mod, "get_redis", AsyncMock(return_value=MockRedis()))
    monkeypatch.setattr(timer_mod, "stop_ringing_devices", AsyncMock(return_value=[]))
    return calls


def _ctx(satellite=SAT, user="household"):
    return UserContext(user=user, ha_url=HUB, ha_token="tok", voice_satellite=satellite)


def _sent(calls):
    return [(c.args[2], c.args[3], c.kwargs["entity_id"], c.kwargs["service_data"]) for c in calls.await_args_list]


def _stored(r):
    return json.loads(next(iter(r.store.values())))


@pytest.mark.asyncio
async def test_clock_alarm_set_from_jarvis_show_stores_satellite_and_starts_it(hub_calls):
    # household user who spoke from the Echo Show, no explicit target: voice satellite wins.
    add = await handle_timer(
        TimerRequest(user_context=_ctx(user="household"), action="add", type="alarm",
                     time_str="6:48", title="Morning")
    )
    assert add.status == "SUCCESS"
    assert add.detail["satellite"] == {"satellite": SAT, "event": "started", "ok": True}
    r = await timer_mod.get_redis()
    assert _stored(r)["satellite"] == SAT

    started = next(d for *_x, d in _sent(hub_calls) if d["event"] == "started")
    assert started["timer_id"] == add.detail["timer_id"]
    assert started["name"] == "Morning"
    assert isinstance(started["total_seconds"], int) and started["total_seconds"] >= 1
    assert isinstance(started["seconds_left"], int) and started["seconds_left"] >= 1
    assert started["is_active"] is True


@pytest.mark.asyncio
async def test_clock_alarm_named_by_friendly_name_resolves_the_satellite(hub_calls, monkeypatch):
    # jeremiah asks "set an alarm on Jarvis Show for 7am" from chat (no voice satellite):
    # the friendly name must still resolve to assist_satellite.jarvis_show.
    monkeypatch.setattr(ha_client, "get_states", AsyncMock(return_value=[
        {"entity_id": "assist_satellite.jarvis_show", "attributes": {"friendly_name": "Jarvis Show"}},
    ]))
    monkeypatch.setattr(capability_index, "routing_index", AsyncMock(return_value=None))

    add = await handle_timer(
        TimerRequest(user_context=_ctx(satellite=None, user="jeremiah"), action="add", type="alarm",
                     time_str="7am", title="Wake", target_device="Jarvis Show")
    )
    assert add.status == "SUCCESS"
    assert add.detail["satellite"] == {"satellite": SAT, "event": "started", "ok": True}
    r = await timer_mod.get_redis()
    assert _stored(r)["satellite"] == SAT


@pytest.mark.asyncio
async def test_explicit_phone_only_alarm_sets_no_satellite(hub_calls):
    add = await handle_timer(
        TimerRequest(user_context=_ctx(user="jeremiah"), action="add", type="alarm",
                     time_str="6:48", title="Phone Alarm", target_device="phone")
    )
    assert add.status == "SUCCESS"
    assert "satellite" not in add.detail
    hub_calls.assert_not_awaited()
    r = await timer_mod.get_redis()
    assert "satellite" not in _stored(r)


@pytest.mark.asyncio
async def test_fired_alarm_rings_via_timer_event_even_for_household(monkeypatch):
    import services.execution.main as m

    monkeypatch.setattr(m, "resolve_internal_user", AsyncMock(return_value={
        "user": "admin", "ha_url": HUB, "ha_token": "tok"}))
    monkeypatch.setattr(m.timer, "notify_timer_done", AsyncMock())
    monkeypatch.setattr(timer_mod, "get_redis", AsyncMock(return_value=MockRedis()))
    calls = AsyncMock(return_value={"ok": True})
    monkeypatch.setattr(satellite_timers.ha_client, "call_service", calls)

    await m.execute_trigger({"user_id": "__household__", "timer": {
        "id": "a1", "title": "Morning", "type": "alarm", "duration_sec": 0,
        "satellite": SAT, "target_device": None, "scope": "household",
    }})

    assert _sent(calls) == [("assist_satellite", "timer_event", SAT, {
        "event": "finished", "timer_id": "a1", "name": "Morning",
        "total_seconds": 1, "seconds_left": 0, "is_active": False})]


@pytest.mark.asyncio
async def test_failed_timer_event_falls_back_to_announce_on_the_satellite(monkeypatch):
    import services.execution.main as m

    monkeypatch.setattr(m, "resolve_internal_user", AsyncMock(return_value={
        "user": "admin", "ha_url": HUB, "ha_token": "tok"}))
    monkeypatch.setattr(m.timer, "notify_timer_done", AsyncMock())
    monkeypatch.setattr(timer_mod, "get_redis", AsyncMock(return_value=MockRedis()))
    calls = AsyncMock(return_value={"ok": False, "error": "the hub refused it"})
    monkeypatch.setattr(satellite_timers.ha_client, "call_service", calls)

    await m.execute_trigger({"user_id": "__household__", "timer": {
        "id": "a2", "title": "Morning", "type": "alarm", "duration_sec": 0,
        "satellite": SAT, "target_device": None, "scope": "household",
    }})

    announce = [c for c in calls.await_args_list if len(c.args) > 3 and c.args[3] == "announce"]
    assert announce, "assist_satellite.announce was not used as a fallback"
    assert announce[0].args[2] == "assist_satellite"
    assert announce[0].kwargs["entity_id"] == SAT
    assert announce[0].kwargs["service_data"]["message"] == "Alarm: Morning"
