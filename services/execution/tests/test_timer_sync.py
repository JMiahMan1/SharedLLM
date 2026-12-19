# services/execution/tests/test_timer_sync.py
"""Device-local timer sync.

Every timer change sends a data-only ``timer_sync`` signal carrying one
compact record, so Android devices can keep a local alarm schedule and still
ring when the hub or the network is down. These tests cover the signal's
shape, its audience, the record's fields, version monotonicity, and that a
failed signal never fails the timer change itself.
"""
import json
from typing import ClassVar

import pytest

from services.execution.handlers.timer import TIMER_SYNC_KIND, handle_timer
from services.execution.schemas import TimerRequest, UserContext


class MockRedis:
    def __init__(self):
        self.store = {}

    async def set(self, key, val):
        self.store[key] = val

    async def get(self, key):
        return self.store.get(key)

    async def keys(self, pattern):
        prefix = pattern.replace("*", "")
        return [k for k in self.store if k.startswith(prefix)]

    async def delete(self, key):
        if key in self.store:
            del self.store[key]
            return 1
        return 0


class CountingRedis(MockRedis):
    """A Redis whose ``incr`` works, so versions come from the counter."""

    async def incr(self, key):
        val = int(self.store.get(key) or 0) + 1
        self.store[key] = str(val)
        return val


mock_context = UserContext(user="test_user", ha_url="http://ha.local", ha_token="mock-token")
admin_context = UserContext(user="parent_user", ha_url="http://ha.local", ha_token="mock-token", is_admin=True)


@pytest.fixture
def mock_redis_conn(mocker):
    mr = MockRedis()
    mocker.patch("services.execution.handlers.timer.get_redis", return_value=mr)
    return mr


@pytest.fixture
def counting_redis(mocker):
    mr = CountingRedis()
    mocker.patch("services.execution.handlers.timer.get_redis", return_value=mr)
    return mr


class _FakeSession:
    calls: ClassVar[list] = []
    fail = False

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


@pytest.fixture
def sent(monkeypatch):
    from services.common import http

    _FakeSession.calls, _FakeSession.fail = [], False
    monkeypatch.setattr(http, "get_client", _FakeSession)
    return _FakeSession


def _signals(sent):
    """The signal bodies sent, in order; every one must be a data-only signal."""
    out = []
    for url, body in sent.calls:
        assert url.endswith("/api/telemetry/notify")
        assert body.get("signal") is True
        out.append(body)
    return out


def _record(body):
    return body["data"]["timer"]


@pytest.mark.asyncio
async def test_add_sends_a_timer_sync_signal_to_the_owner(mock_redis_conn, sent):
    add = TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="10m", title="Pasta")
    res = await handle_timer(add)
    assert res.status == "SUCCESS"

    signals = _signals(sent)
    assert len(signals) == 1
    body = signals[0]
    # The signal's shape: an app too old to know the kind shows a quiet,
    # readable notice instead (docs/PUSH.md).
    assert body["user"] == "test_user"
    assert body["category"] == "timers"
    assert body["kind"] == TIMER_SYNC_KIND == "timer_sync"
    assert body["title"] == "Timer updated"
    assert "Pasta" in body["body"]
    assert body["priority"] == 2
    assert body["tag"] == f"timer-sync:{res.detail['timer_id']}"
    assert body["replace"] is True
    assert body["data"]["link"]  # a tap target, so the notice is well formed

    record = _record(body)
    assert record["timer_id"] == res.detail["timer_id"]
    assert record["type"] == "timer"
    assert record["title"] == "Pasta"
    assert record["expires_at"].endswith("+00:00")  # always UTC
    assert record["duration_sec"] == 600
    assert record["status"] == "active"
    assert record["scope"] == "user"
    assert record["target_devices"] == []
    assert record["recurrence"] is None
    assert record["sound"] is None
    assert record["satellite"] is None
    assert isinstance(record["version"], int) and record["version"] > 0
    # Nothing beyond what a device needs: no ids of people, no hub credentials.
    assert "user_id" not in record
    assert "ha_token" not in record


@pytest.mark.asyncio
async def test_delete_sends_a_cancelled_record(mock_redis_conn, sent):
    add = await handle_timer(TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="10m", title="Laundry"))
    timer_id = add.detail["timer_id"]
    res = await handle_timer(TimerRequest(user_context=mock_context, action="delete", id=timer_id))
    assert res.status == "SUCCESS"

    signals = _signals(sent)
    assert len(signals) == 2
    record = _record(signals[1])
    assert record["timer_id"] == timer_id
    assert record["status"] == "cancelled"
    assert record["title"] == "Laundry"
    assert "cancelled" in signals[1]["body"]


@pytest.mark.asyncio
async def test_pause_resume_reset_each_sync_their_change(mock_redis_conn, sent):
    add = await handle_timer(TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="10m", title="Workout"))
    timer_id = add.detail["timer_id"]

    pause = await handle_timer(TimerRequest(user_context=mock_context, action="pause", id=timer_id))
    assert pause.status == "SUCCESS"
    resume = await handle_timer(TimerRequest(user_context=mock_context, action="resume", id=timer_id))
    assert resume.status == "SUCCESS"
    reset = await handle_timer(TimerRequest(user_context=mock_context, action="reset", id=timer_id))
    assert reset.status == "SUCCESS"

    statuses = [_record(b)["status"] for b in _signals(sent)]
    assert statuses == ["active", "paused", "active", "active"]
    versions = [_record(b)["version"] for b in _signals(sent)]
    assert versions == sorted(versions)  # never goes backwards for one owner
    # Reset moves the deadline; the device re-arms at the new expires_at.
    reset_record = _record(_signals(sent)[-1])
    assert reset_record["expires_at"] == reset.detail["expires_at"]
    assert reset_record["duration_sec"] == 600


@pytest.mark.asyncio
async def test_stop_deletes_a_one_off_and_syncs_cancelled(mock_redis_conn, sent):
    add = await handle_timer(TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="10m", title="Eggs"))
    timer_id = add.detail["timer_id"]
    stop = await handle_timer(TimerRequest(user_context=mock_context, action="stop", id=timer_id))
    assert stop.status == "SUCCESS"

    signals = _signals(sent)
    assert len(signals) == 2
    assert _record(signals[1])["status"] == "cancelled"
    assert _record(signals[1])["timer_id"] == timer_id


@pytest.mark.asyncio
async def test_stop_leaves_a_recurring_alarm_scheduled_and_unsynced(mock_redis_conn, sent):
    add = await handle_timer(
        TimerRequest(user_context=mock_context, action="add", type="alarm", duration_str="7am", title="Wake up", recurrence="daily")
    )
    assert add.status == "SUCCESS"
    timer_id = add.detail["timer_id"]
    stop = await handle_timer(TimerRequest(user_context=mock_context, action="stop", id=timer_id))
    assert stop.status == "SUCCESS"

    # Stop only clears this ring: the recurring alarm stays scheduled, so no
    # cancellation goes out and the device keeps its local schedule.
    signals = _signals(sent)
    assert len(signals) == 1
    assert _record(signals[0])["status"] == "active"
    assert _record(signals[0])["recurrence"] == "daily"


@pytest.mark.asyncio
async def test_stop_after_firing_syncs_cancelled_even_when_the_record_is_gone(mock_redis_conn, sent):
    # The scheduler deletes a fired one-off from Redis; the phone's Stop then
    # arrives with no record to find. A device that rang it locally must still
    # be told to stop.
    stop = await handle_timer(TimerRequest(user_context=mock_context, action="delete", id="already-gone"))
    assert stop.status == "FAILURE"  # no matching timer, as before

    signals = _signals(sent)
    assert len(signals) == 1
    record = _record(signals[0])
    assert record["timer_id"] == "already-gone"
    assert record["status"] == "cancelled"
    assert signals[0]["user"] == "test_user"


@pytest.mark.asyncio
async def test_household_add_fans_out_to_every_member(mock_redis_conn, sent, monkeypatch):
    from services.common import notify

    async def _fake_family():
        return ["alex", "sam"]

    monkeypatch.setattr(notify, "family", _fake_family)

    add = TimerRequest(
        user_context=admin_context, action="add", type="timer", duration_str="20m", title="Eggs Ready", scope="household"
    )
    res = await handle_timer(add)
    assert res.status == "SUCCESS"

    signals = _signals(sent)
    users = {b["user"] for b in signals}
    # Every member, plus the admin who set it (the same audience the firing
    # notice uses); the household bucket itself is never a recipient.
    assert users == {"alex", "sam", "parent_user"}
    for body in signals:
        record = _record(body)
        assert record["scope"] == "household"
        assert record["status"] == "active"
        assert record["title"] == "Eggs Ready"


@pytest.mark.asyncio
async def test_versions_come_from_a_monotonic_counter(counting_redis, sent):
    first = await handle_timer(TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="5m", title="One"))
    second = await handle_timer(TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="5m", title="Two"))
    assert first.status == "SUCCESS" and second.status == "SUCCESS"

    versions = [_record(b)["version"] for b in _signals(sent)]
    assert versions == [1, 2]
    assert versions[1] > versions[0]


@pytest.mark.asyncio
async def test_a_version_falls_back_to_the_wall_clock_without_redis_counters(mock_redis_conn, sent):
    # MockRedis has no incr: the stamp still orders changes and is a plausible
    # millisecond timestamp, never a small counter that could collide.
    res = await handle_timer(TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="5m", title="One"))
    assert res.status == "SUCCESS"
    version = _record(_signals(sent)[0])["version"]
    assert version > 1_000_000_000_000


@pytest.mark.asyncio
async def test_a_failed_signal_never_fails_the_timer_change(mock_redis_conn, sent):
    sent.fail = True
    res = await handle_timer(TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="10m", title="Pasta"))
    assert res.status == "SUCCESS"
    assert "Pasta" in res.message

    # The record is still in Redis: a device re-reads its timer list on wake
    # and on reconnect, so one lost signal self-heals.
    stored = [json.loads(v) for k, v in mock_redis_conn.store.items() if k.startswith("timer:test_user:")]
    assert len(stored) == 1
    assert stored[0]["title"] == "Pasta"


@pytest.mark.asyncio
async def test_a_note_reminders_signal_keeps_its_link(mock_redis_conn, sent):
    link = "/notes?note=Notes%2FTrip%20ideas.md"
    res = await handle_timer(
        TimerRequest(
            user_context=mock_context, action="add", type="reminder", title="📝 Trip ideas",
            time_str="2099-01-01T09:00:00+00:00", url=link,
        )
    )
    assert res.status == "SUCCESS"
    body = _signals(sent)[0]
    # The signal's tap target opens the note the reminder came from, like the
    # firing notice does.
    assert body["data"]["url"] == link
