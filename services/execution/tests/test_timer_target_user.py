# services/execution/tests/test_timer_target_user.py
"""Alarms and reminders set *for* another member (a parent's alarm on a child's phone).

A timer may name whose device it is for (``target_user``): only parents, guardians
and admins may set one for someone else; the target member sees it in their list and
gets the fired notice on their own phone; the creator keeps managing it. Household
scope rules are untouched.
"""
import json

import pytest

from services.execution.handlers.timer import handle_timer
from services.execution.schemas import TimerRequest, UserContext

PARENT = UserContext(user="parent_user", family_role="mother")
FATHER = UserContext(user="dad_user", family_role="father")
ADMIN = UserContext(user="admin_user", is_admin=True)
KID = UserContext(user="kid_user", family_role="child")
SIBLING = UserContext(user="sib_user", family_role="child")
ADULT_CHILD = UserContext(user="teen_user", family_role="adult_child")


class MockRedis:
    def __init__(self):
        self.store = {}

    async def set(self, key, val):
        self.store[key] = val

    async def get(self, key):
        return self.store.get(key)

    async def keys(self, pattern):
        # Everything before the first wildcard: "timer:*:*" matches "timer:" prefixes,
        # which a plain star-strip would turn into the unmatchable "timer::".
        prefix = pattern.split("*", 1)[0]
        return [k for k in self.store if k.startswith(prefix)]

    async def delete(self, key):
        if key in self.store:
            del self.store[key]
            return 1
        return 0


@pytest.fixture
def mock_redis_conn(mocker):
    mr = MockRedis()
    mocker.patch("services.execution.handlers.timer.get_redis", return_value=mr)
    return mr


async def _add_parent_alarm_for_kid(redis_conn, **overrides):
    req = TimerRequest(
        user_context=PARENT,
        action="add",
        type="alarm",
        title="School bus",
        duration_str="20m",
        target_user="kid_user",
        target_device="phone:kid_user",
        target_devices=["phone:kid_user"],
        **overrides,
    )
    return await handle_timer(req)


@pytest.mark.asyncio
async def test_a_parent_can_set_an_alarm_for_a_child_and_both_see_it(mock_redis_conn):
    created = await _add_parent_alarm_for_kid(mock_redis_conn)
    assert created.status == "SUCCESS"
    timer_id = created.detail["timer_id"]
    assert created.detail["target_user"] == "kid_user"

    stored = json.loads(mock_redis_conn.store[f"timer:parent_user:{timer_id}"])
    assert stored["target_user"] == "kid_user"
    assert stored["created_by"] == "parent_user"
    assert stored["target_devices"] == ["phone:kid_user"]

    # The child sees it in their list, and so does the creator.
    from services.execution.handlers.timer import get_active_timers

    kid_timers = await get_active_timers("kid_user")
    assert [t["title"] for t in kid_timers] == ["School bus"]
    assert kid_timers[0]["target_user"] == "kid_user"
    assert kid_timers[0]["created_by"] == "parent_user"
    parent_timers = await get_active_timers("parent_user")
    assert [t["title"] for t in parent_timers] == ["School bus"]

    # A sibling does not: someone else's personal alarm stays private.
    assert await get_active_timers("sib_user") == []

    # The creator manages it; an admin sees and manages every timer.
    assert (await handle_timer(TimerRequest(user_context=PARENT, action="pause", id=timer_id))).status == "SUCCESS"
    assert (await handle_timer(TimerRequest(user_context=ADMIN, action="resume", id=timer_id))).status == "SUCCESS"
    # The child may not change the schedule of an alarm set for them...
    denied = await handle_timer(TimerRequest(user_context=KID, action="pause", id=timer_id))
    assert denied.status == "FAILURE"
    # ...nor may another parent who did not create it manage it.
    assert (await handle_timer(TimerRequest(user_context=FATHER, action="pause", id=timer_id))).status == "FAILURE"


@pytest.mark.asyncio
async def test_a_child_cannot_set_an_alarm_for_another_member(mock_redis_conn):
    for target in ("parent_user", "sib_user", "dad_user"):
        denied = await handle_timer(
            TimerRequest(
                user_context=KID, action="add", type="alarm", title="Sneaky",
                duration_str="10m", target_user=target,
            )
        )
        assert denied.status == "FAILURE"
        assert "parent" in denied.message.lower()
    assert mock_redis_conn.store == {}

    # Targeting yourself is harmless and allowed.
    ok = await handle_timer(
        TimerRequest(user_context=KID, action="add", type="alarm", title="Mine", duration_str="10m", target_user="kid_user")
    )
    assert ok.status == "SUCCESS"
    stored = json.loads(next(iter(mock_redis_conn.store.values())))
    assert stored["created_by"] == "kid_user"
    assert stored["target_user"] == "kid_user"


@pytest.mark.asyncio
async def test_household_rules_are_untouched_by_target_user(mock_redis_conn):
    denied = await handle_timer(
        TimerRequest(
            user_context=KID, action="add", type="alarm", scope="household",
            title="Chore Check", duration_str="15m",
        )
    )
    assert denied.status == "FAILURE"
    assert "admin" in denied.message.lower()

    mixed = await handle_timer(
        TimerRequest(
            user_context=ADMIN, action="add", type="alarm", scope="household",
            title="Both", duration_str="15m", target_user="kid_user",
        )
    )
    assert mixed.status == "FAILURE"
    assert "household" in mixed.message.lower()

    # An adult child is not a guardian.
    denied_adult = await handle_timer(
        TimerRequest(
            user_context=ADULT_CHILD, action="add", type="alarm", title="For kid",
            duration_str="10m", target_user="kid_user",
        )
    )
    assert denied_adult.status == "FAILURE"


@pytest.mark.asyncio
async def test_the_child_cannot_delete_an_alarm_set_for_them_but_can_stop_and_snooze(mock_redis_conn):
    created = await _add_parent_alarm_for_kid(mock_redis_conn, recurrence="daily")
    timer_id = created.detail["timer_id"]

    denied = await handle_timer(TimerRequest(user_context=KID, action="delete", id=timer_id))
    assert denied.status == "FAILURE"
    assert f"timer:parent_user:{timer_id}" in mock_redis_conn.store

    # Stop clears this ring; a recurring alarm stays scheduled.
    stopped = await handle_timer(TimerRequest(user_context=KID, action="stop", id=timer_id))
    assert stopped.status == "SUCCESS"
    assert f"timer:parent_user:{timer_id}" in mock_redis_conn.store

    # Snooze is a new timer as the tapper: the child's own, still for them.
    snoozed = await handle_timer(
        TimerRequest(
            user_context=KID, action="add", type="alarm", title="School bus",
            duration_str="5m", target_user="kid_user", again_of=None,
        )
    )
    assert snoozed.status == "SUCCESS"

    # The creator can delete what they set for the child.
    deleted = await handle_timer(TimerRequest(user_context=PARENT, action="delete", id=timer_id))
    assert deleted.status == "SUCCESS"


class _FakeSession:
    calls: list = []  # noqa: RUF012 - reset by each test
    fail = False

    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def post(self, url, json=None, **kwargs):
        if _FakeSession.fail:
            raise OSError("telemetry down")
        _FakeSession.calls.append((url, json))
        return _FakeResp()


class _FakeResp:
    status = 200

    async def json(self, **kwargs):
        return {"status": "SUCCESS"}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


@pytest.mark.asyncio
async def test_a_child_targeted_alarm_rings_on_the_childs_phone_and_the_parents(monkeypatch):
    from services.common import http
    from services.execution.handlers.timer import notify_timer_done

    _FakeSession.calls, _FakeSession.fail = [], False
    monkeypatch.setattr(http, "get_client", _FakeSession)

    ok = await notify_timer_done(
        "parent_user",
        {
            "id": "bus-1",
            "title": "School bus",
            "type": "alarm",
            "target_user": "kid_user",
            "created_by": "parent_user",
            "target_device": "phone:kid_user",
            "target_devices": ["phone:kid_user"],
            "emoji": "🚌",
            "expires_at": "2026-10-19T07:30:00+00:00",
        },
    )
    assert ok is True
    users_notified = [body["user"] for _, body in _FakeSession.calls]
    assert users_notified == ["kid_user", "parent_user"]
    for _, body in _FakeSession.calls:
        assert body["data"]["ring_phone"] is True
        assert body["data"]["target_user"] == "kid_user"
        # One notice per member per firing, however often the scheduler retries.
        assert body["once"].startswith("timer:bus-1:2026-10-19T07:30:00+00:00:")
        stop, snooze, more = body["actions"]
        assert stop["callback"] == "timer_stop"
        assert stop["params"]["id"] == "bus-1"
        assert "occurrence" in stop["params"]
        # A snooze or +1 min from either phone stays the child's alarm.
        assert snooze["params"]["target_user"] == "kid_user"
        assert more["params"]["target_user"] == "kid_user"


@pytest.mark.asyncio
async def test_device_listing_offers_member_phones_to_parents_only(monkeypatch):
    from services.execution import main as execution_main

    async def fake_resolve(user_id=None, rag_user=None):
        who = rag_user or str(user_id)
        roles = {
            "parent_user": {"is_admin": False, "family_role": "mother"},
            "kid_user": {"is_admin": False, "family_role": "child"},
            "admin_user": {"is_admin": True, "family_role": "father"},
            "teen_user": {"is_admin": False, "family_role": "adult_child"},
        }
        role = roles.get(who, {"is_admin": False, "family_role": "other"})
        return {"user": who, **role}

    async def fake_esphome_devices():
        return {
            "kitchen_display": {"friendly_name": "Kitchen Display", "owner": "kid_user", "kind": "display"},
            "hall_speaker": {"friendly_name": "Hall Speaker"},
        }

    async def fake_directory():
        return [
            {"username": "parent_user", "display_name": "Parent User", "family_role": "mother", "is_minor": False, "is_admin": False},
            {"username": "dad_user", "display_name": "Dad User", "family_role": "father", "is_minor": False, "is_admin": False},
            {"username": "kid_user", "display_name": "Kid User", "family_role": "child", "is_minor": True, "is_admin": False},
        ]

    monkeypatch.setattr(execution_main, "resolve_internal_user", fake_resolve)
    monkeypatch.setattr("services.execution.esphome_client.get_devices", fake_esphome_devices)
    monkeypatch.setattr("services.common.notify.family_directory", fake_directory)
    monkeypatch.setattr("services.execution.hardware_router.hub_pair", lambda creds: (None, None))

    # A parent sees the child's phone and the child's ESPHome display, with member info.
    parent_view = await execution_main.list_timer_devices(user_id="parent_user")
    by_id = {d["id"]: d for d in parent_view["devices"]}
    assert "phone" in by_id  # the generic target stays "my phone"
    assert "phone:kid_user" in by_id and "phone:dad_user" in by_id
    assert "phone:parent_user" not in by_id  # never your own target twice
    assert by_id["phone:kid_user"]["member"] == "kid_user"
    assert by_id["phone:kid_user"]["member_name"] == "Kid User"
    assert by_id["phone:kid_user"]["is_minor"] is True
    assert by_id["esphome:kitchen_display"]["member"] == "kid_user"
    assert "esphome:hall_speaker" in by_id

    # A child sees neither a sibling's/parent's phone nor anyone else's devices.
    kid_view = await execution_main.list_timer_devices(user_id="kid_user")
    kid_ids = {d["id"] for d in kid_view["devices"]}
    assert kid_ids == {"phone", "esphome:kitchen_display", "esphome:hall_speaker"}

    # An adult child is not a guardian either.
    teen_view = await execution_main.list_timer_devices(user_id="teen_user")
    assert not any(d["id"].startswith("phone:") for d in teen_view["devices"])

    # An admin sees everyone's phones.
    admin_view = await execution_main.list_timer_devices(user_id="admin_user")
    admin_ids = {d["id"] for d in admin_view["devices"]}
    assert {"phone:kid_user", "phone:parent_user", "phone:dad_user"} <= admin_ids
