"""Timer notification buttons: Stop, Snooze, +1 min, acting as the caller."""
import pytest
from fastapi.responses import JSONResponse

from services.gateway import push_callbacks


@pytest.fixture
def execution(monkeypatch):
    """Stand in for the gateway's execution proxy; records what each button asks."""
    from services.gateway import main

    calls = []
    answer = {"status": "SUCCESS", "message": "ok"}

    async def proxy(request, endpoint, payload=None, **_):
        calls.append((request, endpoint, payload))
        return JSONResponse(content=dict(answer))

    monkeypatch.setattr(main, "_proxy_execution_with_identity", proxy)
    return calls, answer


def test_the_timer_buttons_are_registered():
    for name in ("timer_stop", "timer_snooze", "timer_add_minute"):
        assert name in push_callbacks.PUSH_CALLBACKS


async def test_snooze_adds_default_minutes_with_the_same_name_and_speaker(execution):
    calls, _ = execution
    request = object()
    params = {"title": "Pasta", "type": "timer", "target_device": "kitchen", "user": "someone_else"}
    assert (await push_callbacks.PUSH_CALLBACKS["timer_snooze"](request, params, None))["status"] == "SUCCESS"
    ((req, endpoint, payload),) = calls
    assert req is request and endpoint == "/execute/timer"
    # No snooze_minutes in the notice: fall back to the product default (9 min).
    assert payload == {"action": "add", "type": "timer", "duration_str": "9m", "title": "Pasta", "target_device": "kitchen"}


async def test_a_snoozed_note_reminder_keeps_its_link(execution):
    calls, _ = execution
    params = {"title": "📝 Trip ideas", "type": "timer", "url": "/notes?note=Notes%2FTrip%20ideas.md"}
    await push_callbacks.PUSH_CALLBACKS["timer_snooze"](object(), params, None)
    assert calls[0][2]["url"] == "/notes?note=Notes%2FTrip%20ideas.md"


async def test_one_more_minute_keeps_an_alarm_an_alarm(execution):
    calls, _ = execution
    await push_callbacks.PUSH_CALLBACKS["timer_add_minute"](object(), {"title": "Wake", "type": "alarm"}, None)
    assert calls[0][2] == {"action": "add", "type": "alarm", "duration_str": "1m", "title": "Wake"}


async def test_stop_always_calls_stop_with_id_and_occurrence(execution):
    calls, _answer = execution
    # One-off timer: stop with id (no occurrence in old notice)
    await push_callbacks.PUSH_CALLBACKS["timer_stop"](object(), {"id": "t1"}, None)
    assert calls[0][2] == {"action": "stop", "id": "t1"}
    calls.clear()
    # Recurring alarm with occurrence: stop with id and occurrence
    await push_callbacks.PUSH_CALLBACKS["timer_stop"](object(), {"id": "a1", "occurrence": "2026-10-15T18:00:00+00:00"}, None)
    assert calls[0][2] == {"action": "stop", "id": "a1", "occurrence": "2026-10-15T18:00:00+00:00"}
    calls.clear()
    # No id (legacy recurring alarm button): stop with no params
    assert (await push_callbacks.PUSH_CALLBACKS["timer_stop"](object(), {}, None))["status"] == "SUCCESS"
    assert calls[0][2] == {"action": "stop"}
    calls.clear()


async def test_stop_already_fired_timer_still_silences(monkeypatch):
    from services.gateway import main
    calls = []

    async def proxy(request, endpoint, payload=None, **_):
        calls.append((endpoint, payload))
        # Execution now handles "stop" for both one-off (deletes) and recurring (keeps)
        return JSONResponse(content={"status": "SUCCESS", "message": "Stopped."})

    monkeypatch.setattr(main, "_proxy_execution_with_identity", proxy)
    assert (await push_callbacks.PUSH_CALLBACKS["timer_stop"](object(), {"id": "t1"}, None))["status"] == "SUCCESS"
    assert calls[0][1] == {"action": "stop", "id": "t1"}


async def test_a_snooze_names_the_timer_it_snoozes_so_its_satellite_hears(execution):
    calls, _ = execution
    await push_callbacks.PUSH_CALLBACKS["timer_snooze"](object(), {"title": "Pasta", "again_of": "t5"}, None)
    assert calls[0][2]["again_of"] == "t5"


async def test_a_snoozed_alarm_set_for_a_child_stays_the_childs(execution):
    calls, _ = execution
    params = {"title": "School bus", "type": "alarm", "target_user": "kid_user", "target_device": "phone:kid_user"}
    await push_callbacks.PUSH_CALLBACKS["timer_snooze"](object(), params, None)
    assert calls[0][2]["target_user"] == "kid_user"
    assert calls[0][2]["target_device"] == "phone:kid_user"
    await push_callbacks.PUSH_CALLBACKS["timer_add_minute"](object(), params, None)
    assert calls[1][2]["target_user"] == "kid_user"
