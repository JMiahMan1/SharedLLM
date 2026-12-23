"""One alarm on every device: whoever may stop it ends it everywhere, and only this ring."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from services.execution.handlers import timer
from services.execution.schemas import TimerRequest, UserContext

RANG = (datetime.now(UTC) - timedelta(seconds=20)).isoformat()
TOMORROW = (datetime.now(UTC) + timedelta(days=1)).isoformat()


class FakeRedis:
    def __init__(self):
        self.store = {}

    async def set(self, key, val, ex=None, nx=False):
        if nx and key in self.store:
            return None
        self.store[key] = val
        return True

    async def get(self, key):
        return self.store.get(key)

    async def keys(self, pattern):
        prefix = pattern.split("*", 1)[0]
        return [k for k in self.store if k.startswith(prefix)]

    async def delete(self, *keys):
        return sum(self.store.pop(k, None) is not None for k in keys)

    async def incr(self, key):
        self.store[key] = int(self.store.get(key) or 0) + 1
        return self.store[key]


@pytest.fixture
def world(monkeypatch):
    r, sent, loops = FakeRedis(), [], []

    async def get_redis():
        return r

    async def send(notice, *a, **k):
        sent.append(notice)
        return True

    async def family():
        return ["parent", "child", "other"]

    async def mark_stopped(_r, tid, occurrence=None):
        loops.append((tid, occurrence))

    async def none(*a, **k):
        return []

    from services.common import notify

    monkeypatch.setattr(timer, "get_redis", get_redis)
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(notify, "family", family)
    monkeypatch.setattr(timer.alarm_loops, "mark_stopped", mark_stopped)
    monkeypatch.setattr(timer.alarm_loops, "user_active_timer_ids", none)
    monkeypatch.setattr(timer, "stop_ringing_devices", none)
    return r, sent, loops


def ended(sent):
    return sorted(
        (n["user"], n["data"]["timer_id"], n["data"]["occurrence"])
        for n in sent if n.get("kind") == timer.TIMER_RING_ENDED_KIND
    )


async def ask(user, action, **fields):
    ctx = UserContext(user=user, ha_url="http://hub.test", ha_token="t")
    return await timer.handle_timer(TimerRequest(user_context=ctx, action=action, type="alarm", **fields))


async def rang(record):
    """The alarm fired: a one-off has left Redis, only its ring is remembered."""
    await timer.store_ring_record(record, record["expires_at"])


@pytest.mark.asyncio
async def test_stop_on_a_repeating_alarm_keeps_it_and_ends_only_todays_ring(world):
    r, sent, loops = world
    stored = {"id": "a1", "user_id": "parent", "type": "alarm", "title": "Wake", "recurrence": "weekdays",
              "expires_at": TOMORROW, "scope": "user"}
    r.store["timer:parent:a1"] = json.dumps(stored)
    await rang({**stored, "expires_at": RANG})

    res = await ask("parent", "stop", id="a1", occurrence=RANG)

    assert res.status == "SUCCESS"
    assert json.loads(r.store["timer:parent:a1"])["expires_at"] == TOMORROW
    assert ended(sent) == [("parent", "a1", RANG)]
    assert set(loops) == {("a1", RANG)}


@pytest.mark.asyncio
@pytest.mark.parametrize("presser", ["parent", "child"])
async def test_a_fired_one_off_goes_quiet_for_everyone_it_rang_for(world, presser):
    _r, sent, loops = world
    await rang({"id": "a2", "user_id": "parent", "created_by": "parent", "target_user": "child", "type": "alarm",
                "expires_at": RANG, "scope": "user"})

    res = await ask(presser, "stop", id="a2", occurrence=RANG)

    assert res.status == "SUCCESS"
    assert {m for m, _, _ in ended(sent)} == {"parent", "child"}
    assert ("a2", RANG) in loops


@pytest.mark.asyncio
@pytest.mark.parametrize("fields", [{"occurrence": RANG}, {}])
async def test_nobody_else_can_stop_or_snooze_it(world, fields):
    r, sent, loops = world
    await rang({"id": "a3", "user_id": "parent", "type": "alarm", "expires_at": RANG, "scope": "user"})
    before = dict(r.store)

    assert (await ask("other", "stop", id="a3", **fields)).status == "FAILURE"
    assert (await ask("other", "add", again_of="a3", duration_str="9m", **fields)).status == "FAILURE"
    assert (await ask("other", "stop", id="no-such-timer", **fields)).status == "FAILURE"
    assert (r.store, sent, loops) == (before, [], [])


@pytest.mark.asyncio
async def test_a_notice_from_before_the_update_still_stops_the_ring(world):
    _r, sent, _ = world
    await rang({"id": "a4", "user_id": "parent", "type": "alarm", "expires_at": RANG, "scope": "user"})

    assert (await ask("parent", "stop", id="a4")).status == "SUCCESS"
    assert ended(sent) == [("parent", "a4", RANG)]


@pytest.mark.asyncio
async def test_snooze_ends_the_ring_everywhere_and_a_repeat_makes_no_second_timer(world):
    r, sent, _ = world
    await rang({"id": "a5", "user_id": "parent", "type": "alarm", "expires_at": RANG, "scope": "user"})

    first = await ask("parent", "add", again_of="a5", occurrence=RANG, duration_str="9m", title="Wake")
    again = await ask("parent", "add", again_of="a5", occurrence=RANG, duration_str="9m", title="Wake")

    assert first.status == again.status == "SUCCESS"
    assert ended(sent) == [("parent", "a5", RANG)]
    timers = [k for k in r.store if k.startswith("timer:parent:")]
    assert len(timers) == 1
    assert again.detail["timer_id"] == timers[0].split(":")[2]


@pytest.mark.asyncio
async def test_a_late_stop_does_not_delete_a_timer_moved_to_later(world):
    r, _, _ = world
    r.store["timer:parent:a6"] = json.dumps({"id": "a6", "user_id": "parent", "type": "alarm", "expires_at": TOMORROW})

    await ask("parent", "stop", id="a6", occurrence=RANG)

    assert "timer:parent:a6" in r.store


@pytest.mark.asyncio
@pytest.mark.parametrize("recurrence", [None, "weekdays"])
async def test_the_notice_names_this_ring_in_every_button(world, recurrence):
    _r, sent, _ = world
    await timer.notify_timer_done("parent", {"id": "a7", "user_id": "parent", "type": "alarm", "title": "Wake",
                                             "expires_at": RANG, "recurrence": recurrence, "snooze_minutes": 7})
    notice = sent[0]
    assert (notice["data"]["occurrence"], notice["data"]["snooze_minutes"]) == (RANG, 7)
    params = [a["params"] for a in notice["actions"]]
    assert params[0] == {"id": "a7", "occurrence": RANG}
    assert all((p["again_of"], p["occurrence"]) == ("a7", RANG) for p in params[1:])
