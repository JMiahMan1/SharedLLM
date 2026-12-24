"""A timer set by a voice Jarvis did not recognise rings, and whoever stands at the device can handle it."""
import json
from fnmatch import fnmatch
from unittest.mock import AsyncMock

import pytest

from services.execution import main as execution
from services.execution import satellite_timers
from services.execution.handlers import timer as timer_mod
from services.execution.handlers.timer import handle_timer
from services.execution.schemas import TimerRequest
from services.execution.tests.test_timer_satellite_alarm import SAT, MockRedis, _ctx, _sent

pytestmark = pytest.mark.asyncio


class PatternRedis(MockRedis):
    async def keys(self, pattern):
        return [k for k in self.store if fnmatch(k, pattern)]


@pytest.fixture
def hub(monkeypatch):
    calls = AsyncMock(return_value={"ok": True, "status_code": 200})
    redis = PatternRedis()
    monkeypatch.setattr(satellite_timers.ha_client, "call_service", calls)
    monkeypatch.setattr(timer_mod, "get_redis", AsyncMock(return_value=redis))
    monkeypatch.setattr(timer_mod, "stop_ringing_devices", AsyncMock(return_value=[]))
    calls.redis = redis
    return calls


async def _add(user="household", satellite=SAT, **more):
    return await handle_timer(TimerRequest(
        action="add", type="timer", duration_str=more.pop("duration_str", "2 minutes"),
        user_context=_ctx(satellite, user), **more))


def _timers(hub):
    return [json.loads(v) for k, v in hub.redis.store.items() if k.startswith("timer:") and k.count(":") == 2]


def _identity(monkeypatch, household):
    person = AsyncMock(return_value=None)
    monkeypatch.setattr(execution, "resolve_internal_user", person)
    monkeypatch.setattr(execution, "resolve_household", AsyncMock(return_value=household))
    notice = AsyncMock(return_value=True)
    monkeypatch.setattr(timer_mod, "notify_timer_done", notice)
    return person, notice


@pytest.mark.parametrize("household", [
    {"user": "household", "is_admin": False, "ha_url": "http://hub.example.test:8123", "ha_token": "tok"},
    None,  # Identity does not answer either
])
async def test_a_timer_of_an_unknown_voice_rings_on_its_device(hub, monkeypatch, household):
    person, notice = _identity(monkeypatch, household)
    monkeypatch.setattr(execution.hardware_router, "hub_pair", lambda _c: ("http://hub.example.test:8123", "tok"))
    await _add()
    timer = _timers(hub)[0]
    hub.reset_mock()
    result = await execution.execute_trigger({"timer": timer})
    assert [(service, target, data["event"]) for service, _x, target, data in
            [(c[1], c[0], c[2], c[3]) for c in _sent(hub)]] == [("timer_event", SAT, "finished")]
    assert SAT in result.message
    notice.assert_not_awaited()  # the household has no phone
    assert all(call.kwargs.get("user_id") != 1 for call in person.await_args_list), "never the full default account"


async def test_a_failing_phone_notice_does_not_silence_the_timer(hub, monkeypatch):
    monkeypatch.setattr(execution, "resolve_internal_user", AsyncMock(return_value={
        "user": "sam", "ha_url": "http://hub.example.test:8123", "ha_token": "tok"}))
    monkeypatch.setattr(timer_mod, "notify_timer_done", AsyncMock(side_effect=RuntimeError("no push")))
    await _add("sam")
    hub.reset_mock()
    await execution.execute_trigger({"timer": _timers(hub)[0]})
    assert _sent(hub)[0][3]["event"] == "finished"


async def test_a_timer_set_at_night_rings_where_it_was_set(hub, monkeypatch):
    from services.common import quiet_hours

    _identity(monkeypatch, {"user": "household", "ha_url": "http://hub.example.test:8123", "ha_token": "tok"})
    monkeypatch.setattr(quiet_hours, "is_quiet_hours", lambda **kw: not kw["emergency_bypass"])
    await _add()
    hub.reset_mock()
    await execution.execute_trigger({"timer": _timers(hub)[0]})
    assert _sent(hub)[0][3]["event"] == "finished"


async def test_an_unnamed_timer_is_called_by_its_length(hub):
    assert (await _add()).message == "2 minute timer set."
    assert (await _add(duration_str="1 hour and 30 minutes")).message == "1 hour 30 minute timer set."
    assert (await _add(title="pasta", duration_str="8 minutes")).message == "Set timer 'pasta' for 8 minutes."
    assert [_sent(hub)[i][3]["name"] for i in range(2)] == ["2 minute timer", "1 hour 30 minute timer"]


@pytest.mark.parametrize("action", ["delete", "stop"])
async def test_the_same_person_recognised_a_minute_later_can_end_it(hub, action):
    await _add("household")
    hub.reset_mock()
    done = await handle_timer(TimerRequest(action=action, type="timer", user_context=_ctx(SAT, "sam")))
    assert done.status == "SUCCESS" and _timers(hub) == []
    assert _sent(hub)[0][3]["event"] == "cancelled"


async def test_two_timers_ask_which_one(hub):
    await _add()
    await _add(duration_str="5 minutes")
    answer = await handle_timer(TimerRequest(action="delete", type="timer", user_context=_ctx()))
    assert answer.status == "FAILURE" and "2 minute timer" in answer.message and "5 minute timer" in answer.message
    assert len(_timers(hub)) == 2


async def test_an_unknown_voice_reaches_no_timers_of_other_devices_and_no_alarms(hub):
    await _add("sam", "assist_satellite.bedroom")
    await handle_timer(TimerRequest(action="add", type="alarm", time_str="7:00", user_context=_ctx(SAT, "sam")))
    listed = await handle_timer(TimerRequest(action="list", user_context=_ctx()))
    assert listed.message == "No active timers."
    for action in ("delete", "stop"):
        await handle_timer(TimerRequest(action=action, type="timer", user_context=_ctx()))
    assert len(_timers(hub)) == 2
