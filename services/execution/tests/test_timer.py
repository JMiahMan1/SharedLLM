# services/execution/tests/test_timer.py
import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from services.execution.handlers.timer import (
    _parse_time_str,
    _parse_wall_time,
    _resolve_timer_zone,
    handle_timer,
)
from services.execution.schemas import TimerRequest, UserContext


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

mock_context = UserContext(
    user="test_user",
    ha_url="http://ha.local",
    ha_token="mock-token"
)

@pytest.fixture
def mock_redis_conn(mocker):
    mr = MockRedis()
    mocker.patch("services.execution.handlers.timer.get_redis", return_value=mr)
    return mr

@pytest.mark.asyncio
async def test_timer_add_and_list(mock_redis_conn):
    # Add a timer
    add_req = TimerRequest(
        user_context=mock_context,
        action="add",
        type="timer",
        duration_str="10m",
        title="Kitchen Timer"
    )

    res = await handle_timer(add_req)
    assert res.status == "SUCCESS"
    assert "Set timer" in res.message

    # List timers
    list_req = TimerRequest(
        user_context=mock_context,
        action="list"
    )

    list_res = await handle_timer(list_req)
    assert list_res.status == "SUCCESS"
    assert "Kitchen Timer" in list_res.message

@pytest.mark.asyncio
async def test_timer_delete(mock_redis_conn):
    # Add a timer first
    add_req = TimerRequest(
        user_context=mock_context,
        action="add",
        type="timer",
        duration_str="10m",
        title="Delete Me Timer"
    )
    await handle_timer(add_req)

    # Delete the timer
    del_req = TimerRequest(
        user_context=mock_context,
        action="delete",
        title="Delete Me"
    )

    res = await handle_timer(del_req)
    assert res.status == "SUCCESS"
    assert res.message == "Delete Me Timer cancelled."

    # Verify it is deleted
    list_req = TimerRequest(
        user_context=mock_context,
        action="list"
    )
    list_res = await handle_timer(list_req)
    assert "Delete Me Timer" not in list_res.message

@pytest.mark.asyncio
async def test_timer_pause_and_resume(mock_redis_conn, mocker):
    # Add a timer
    add_req = TimerRequest(
        user_context=mock_context,
        action="add",
        type="timer",
        duration_str="10m",
        title="Workout Timer"
    )
    add_res = await handle_timer(add_req)
    assert add_res.detail is not None
    timer_id = add_res.detail["timer_id"]

    # Pause it
    pause_req = TimerRequest(
        user_context=mock_context,
        action="pause",
        title="Workout"
    )
    pause_res = await handle_timer(pause_req)
    assert pause_res.status == "SUCCESS"

    # Verify in DB that it is paused
    db_val = await mock_redis_conn.get(f"timer:test_user:{timer_id}")
    t = json.loads(db_val)
    assert t["active"] is False
    assert "paused_at" in t

    # Mock system time for resume to be 5 minutes later
    original_expiry = datetime.fromisoformat(t["expires_at"])
    paused_at_time = datetime.fromisoformat(t["paused_at"])
    resume_time = paused_at_time + timedelta(minutes=5)

    mocker.patch("services.execution.handlers.timer.datetime", mocker.Mock(
        now=lambda *args, **kwargs: resume_time,
        fromisoformat=datetime.fromisoformat
    ))

    # Resume it
    resume_req = TimerRequest(
        user_context=mock_context,
        action="resume",
        title="Workout"
    )
    resume_res = await handle_timer(resume_req)
    assert resume_res.status == "SUCCESS"

    # Verify in DB that it is active and expires_at was pushed by 5 minutes
    db_val_res = await mock_redis_conn.get(f"timer:test_user:{timer_id}")
    t_res = json.loads(db_val_res)
    assert t_res["active"] is True
    assert "paused_at" not in t_res

    new_expiry = datetime.fromisoformat(t_res["expires_at"])
    if new_expiry.tzinfo:
        new_expiry = new_expiry.replace(tzinfo=None)
    expected_expiry = original_expiry + timedelta(minutes=5)
    if expected_expiry.tzinfo:
        expected_expiry = expected_expiry.replace(tzinfo=None)
    assert abs((new_expiry - expected_expiry).total_seconds()) < 1.0


@pytest.mark.asyncio
async def test_pause_and_resume_target_the_timer_by_id(mock_redis_conn):
    """Pausing "Timer 1" must not pause "Timer 10", and resume must wake the
    timer it was asked about rather than whichever paused one comes first."""
    for title in ("Timer 10", "Timer 1"):
        await handle_timer(TimerRequest(user_context=mock_context, action="add", duration_str="10m", title=title))
    timers = {json.loads(v)["title"]: json.loads(v) for v in mock_redis_conn.store.values()}
    one, ten = timers["Timer 1"], timers["Timer 10"]

    for timer in (ten, one):
        res = await handle_timer(TimerRequest(user_context=mock_context, action="pause", title=timer["title"], id=timer["id"]))
        assert res.detail["timer_id"] == timer["id"]

    res = await handle_timer(TimerRequest(user_context=mock_context, action="resume", title="Timer 1", id=one["id"]))
    assert res.status == "SUCCESS"
    assert res.detail["timer_id"] == one["id"]
    after = {json.loads(v)["id"]: json.loads(v) for v in mock_redis_conn.store.values()}
    assert after[one["id"]]["active"] is True
    assert after[ten["id"]]["active"] is False


def test_duration_parsing_counts_every_part_and_leaves_clock_times_alone():
    from datetime import timedelta

    from services.execution.handlers.timer import _parse_duration

    assert _parse_duration("10m") == timedelta(minutes=10)
    assert _parse_duration("1h30m") == timedelta(minutes=90)
    assert _parse_duration("1 hour 20 minutes") == timedelta(minutes=80)
    assert _parse_duration("90 sec") == timedelta(seconds=90)
    assert _parse_duration("15") == timedelta(minutes=15)
    # A clock time is not a duration: the handler parses it as one instead.
    assert _parse_duration("3pm") is None
    assert _parse_duration("7:30") is None
    assert _parse_duration("tomorrow at 9") is None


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


async def test_a_fired_timer_puts_a_notice_on_the_phone(monkeypatch):
    from services.common import http
    from services.execution.handlers.timer import notify_timer_done

    _FakeSession.calls, _FakeSession.fail = [], False
    monkeypatch.setattr(http, "get_client", _FakeSession)
    assert await notify_timer_done("sam", {"id": "t1", "title": "Pasta", "expires_at": "2026-10-15T18:00:00+00:00"})
    (url, body), = _FakeSession.calls
    assert url.endswith("/api/telemetry/notify")
    assert body["user"] == "sam"
    assert body["title"] == "Timer: Pasta" and body["body"] == "Pasta is done"
    # once key now includes user for personal timers (per-user deduplication)
    assert body["once"] == "timer:t1:2026-10-15T18:00:00+00:00:sam"
    assert body["category"] == "timers" and body["tag"] == "timer:t1"
    stop, snooze, more = body["actions"]
    # Every button names the ring it answers.
    ring = "2026-10-15T18:00:00+00:00"
    assert (stop["callback"], stop["params"]) == ("timer_stop", {"id": "t1", "occurrence": ring})
    assert snooze["callback"] == "timer_snooze" and more["callback"] == "timer_add_minute"
    assert snooze["params"] == {
        "title": "Pasta", "type": "timer", "target_device": None, "again_of": "t1", "occurrence": ring,
    }


async def test_stop_leaves_a_recurring_alarm_scheduled(monkeypatch):
    from services.common import http
    from services.execution.handlers.timer import notify_timer_done

    _FakeSession.calls, _FakeSession.fail = [], False
    monkeypatch.setattr(http, "get_client", _FakeSession)
    await notify_timer_done("sam", {"id": "a1", "title": "Wake up", "type": "alarm", "recurrence": "daily", "expires_at": "2026-10-15T18:00:00+00:00"})
    (_, body), = _FakeSession.calls
    assert body["title"] == "Alarm: Wake up" and body["kind"] == "alarm"
    assert body["actions"][0]["params"] == {"id": "a1", "occurrence": "2026-10-15T18:00:00+00:00"}


async def test_a_notice_failure_does_not_raise(monkeypatch):
    from services.common import http
    from services.execution.handlers.timer import notify_timer_done

    _FakeSession.fail = True
    monkeypatch.setattr(http, "get_client", _FakeSession)
    assert await notify_timer_done("sam", {"title": "Pasta"}) is False


async def test_a_note_reminder_opens_its_note_and_a_snooze_keeps_the_link(monkeypatch):
    from services.common import http
    from services.execution.handlers.timer import notify_timer_done

    _FakeSession.calls, _FakeSession.fail = [], False
    monkeypatch.setattr(http, "get_client", _FakeSession)
    link = "/notes?note=Notes%2FTrip%20ideas.md"
    await notify_timer_done(
        "sam", {"id": "r1", "title": "📝 Trip ideas", "type": "reminder", "url": link, "expires_at": "x"}
    )
    (_, body), = _FakeSession.calls
    assert body["data"]["url"] == link
    assert body["title"] == "Reminder: 📝 Trip ideas"
    assert body["body"] == "📝 Trip ideas"
    assert body["actions"][1]["params"]["url"] == link


async def test_a_stored_link_off_the_app_falls_back_to_the_timer_list(monkeypatch):
    from services.common import http
    from services.execution.handlers.timer import notify_timer_done

    _FakeSession.calls, _FakeSession.fail = [], False
    monkeypatch.setattr(http, "get_client", _FakeSession)
    await notify_timer_done("sam", {"id": "r2", "title": "x", "type": "reminder", "url": "https://evil.test/"})
    (_, body), = _FakeSession.calls
    # The Family page's Announcements tab lists the timers. This used to point
    # at `/communication`, which redirects to the Chat tab.
    assert body["data"]["url"] == "/family?tab=announce"
    assert "url" not in body["actions"][1]["params"]


def test_app_link_keeps_only_in_app_paths():
    from services.execution.handlers.timer import app_link

    assert app_link("/notes?note=Notes%2FA.md") == "/notes?note=Notes%2FA.md"
    assert app_link("/notes?note=a:b") == "/notes?note=a:b"
    for bad in ("https://x.test/", "//x.test/a", "javascript:alert(1)", "/\\x.test", "notes", "/a\nb", None, 3, "/" + "a" * 600):
        assert app_link(bad) is None


@pytest.mark.asyncio
async def test_a_reminder_stores_its_link_and_reports_when_it_fires(mock_redis_conn):
    req = TimerRequest(
        user_context=mock_context, action="add", type="reminder", title="📝 Trip ideas",
        time_str="2099-01-01T09:00:00+00:00", url="/notes?note=Notes%2FTrip%20ideas.md",
    )
    res = await handle_timer(req)
    assert res.status == "SUCCESS"
    stored = json.loads(next(iter(mock_redis_conn.store.values())))
    assert stored["url"] == "/notes?note=Notes%2FTrip%20ideas.md"
    assert stored["type"] == "reminder"
    assert res.detail["expires_at"].startswith("2099-01-01T09:00:00")

    bad = TimerRequest(
        user_context=mock_context, action="add", type="reminder", title="x",
        duration_str="10m", url="https://evil.test/",
    )
    await handle_timer(bad)
    assert all("evil" not in value for value in mock_redis_conn.store.values())


class HistoryList(list):
    """A Redis list value: reading it with GET is a WRONGTYPE error."""


class RedisWithHistory(MockRedis):
    async def get(self, key):
        val = self.store.get(key)
        if isinstance(val, HistoryList):
            raise RuntimeError("WRONGTYPE Operation against a key holding the wrong kind of value")
        return val


@pytest.mark.asyncio
async def test_run_history_beside_a_timer_is_not_read_as_a_timer(mocker):
    """Automation keeps timer:<user>:<id>:history lists next to the timers."""
    from services.execution.handlers.timer import get_active_timers

    r = RedisWithHistory()
    mocker.patch("services.execution.handlers.timer.get_redis", return_value=r)
    await handle_timer(TimerRequest(user_context=mock_context, action="add", type="timer", duration_str="10m", title="Pasta"))
    timer_key = next(iter(r.store))
    r.store[f"{timer_key}:history"] = HistoryList(["fired"])

    assert [t["title"] for t in await get_active_timers("test_user")] == ["Pasta"]
    listed = await handle_timer(TimerRequest(user_context=mock_context, action="list"))
    assert "Pasta" in listed.message
    paused = await handle_timer(TimerRequest(user_context=mock_context, action="pause", title="Pasta"))
    assert paused.status == "SUCCESS"
    resumed = await handle_timer(TimerRequest(user_context=mock_context, action="resume", title="Pasta"))
    assert resumed.status == "SUCCESS"
    deleted = await handle_timer(TimerRequest(user_context=mock_context, action="delete", title="Pasta"))
    assert deleted.status == "SUCCESS"
    assert list(r.store) == [f"{timer_key}:history"]


@pytest.mark.asyncio
async def test_household_timer_requires_admin_and_is_visible_to_family(mock_redis_conn):
    from services.execution.handlers.timer import get_active_timers

    non_admin = UserContext(user="kid_user", is_admin=False)
    admin_user = UserContext(user="admin_user", is_admin=True)

    # Non-admin cannot create a household reminder
    denied = await handle_timer(
        TimerRequest(
            user_context=non_admin,
            action="add",
            type="reminder",
            scope="household",
            duration_str="15m",
            title="Chore Check",
        )
    )
    assert denied.status == "FAILURE"
    assert "admin" in denied.message.lower()

    # Admin creates a household alarm across multiple devices with emoji & sound
    created = await handle_timer(
        TimerRequest(
            user_context=admin_user,
            action="add",
            type="alarm",
            scope="household",
            duration_str="20m",
            title="Family Dinner",
            emoji="🍕",
            sound="classic_alarm",
            target_devices=["phone", "esphome:kitchen_display", "media_player.living_room"],
            flash_screen=True,
            esphome_script="flash_screen",
        )
    )
    assert created.status == "SUCCESS"
    assert "household" in created.message
    timer_id = created.detail["timer_id"]

    # Visible to both admin and non-admin family member
    kid_timers = await get_active_timers("kid_user")
    assert len(kid_timers) == 1
    assert kid_timers[0]["title"] == "Family Dinner"
    assert kid_timers[0]["scope"] == "household"
    assert kid_timers[0]["emoji"] == "🍕"
    assert kid_timers[0]["sound"] == "classic_alarm"
    assert kid_timers[0]["target_devices"] == ["phone", "esphome:kitchen_display", "media_player.living_room"]
    assert kid_timers[0]["flash_screen"] is True

    # Non-admin cannot delete a household alarm
    del_denied = await handle_timer(
        TimerRequest(user_context=non_admin, action="delete", id=timer_id, title="Family Dinner")
    )
    assert del_denied.status == "FAILURE"

    # Admin can reset and delete it
    reset_res = await handle_timer(
        TimerRequest(user_context=admin_user, action="reset", id=timer_id, title="Family Dinner")
    )
    assert reset_res.status == "SUCCESS"

    del_ok = await handle_timer(
        TimerRequest(user_context=admin_user, action="delete", id=timer_id, title="Family Dinner")
    )
    assert del_ok.status == "SUCCESS"
    assert await get_active_timers("kid_user") == []


@pytest.mark.asyncio
async def test_household_timer_notification_fans_out_to_family_and_sets_ring_phone(monkeypatch):
    from services.common import http, notify
    from services.execution.handlers.timer import notify_timer_done

    _FakeSession.calls, _FakeSession.fail = [], False
    monkeypatch.setattr(http, "get_client", _FakeSession)

    async def _fake_family():
        return ["alex", "sam"]

    monkeypatch.setattr(notify, "family", _fake_family)

    ok = await notify_timer_done(
        "__household__",
        {
            "id": "fam-1",
            "title": "Eggs Ready",
            "type": "timer",
            "scope": "household",
            "created_by": "alex",
            "emoji": "🥚",
            "sound": "egg_timer",
            "target_devices": ["phone", "esphome:kitchen_display"],
            "expires_at": "2026-10-18T18:00:00+00:00",
        },
    )
    assert ok is True
    assert len(_FakeSession.calls) == 2
    users_notified = [body["user"] for _, body in _FakeSession.calls]
    assert users_notified == ["alex", "sam"]
    _, body = _FakeSession.calls[0]
    assert "🥚" in body["title"]
    assert body["data"]["ring_phone"] is True
    assert body["data"]["sound"] == "egg_timer"
    assert body["data"]["emoji"] == "🥚"


def test_synthesize_and_combine_alarm_wav_bytes():
    from services.execution.handlers.timer import combine_wav_bytes, get_rtttl_for_timer, synthesize_alarm_wav

    egg_wav = synthesize_alarm_wav(sound="egg_timer", emoji="🥚")
    assert egg_wav[:4] == b"RIFF"
    assert len(egg_wav) > 1000

    classic_wav = synthesize_alarm_wav(sound="classic_alarm")
    combined = combine_wav_bytes(egg_wav, classic_wav)
    assert combined[:4] == b"RIFF"
    assert len(combined) > len(egg_wav)

    rtttl = get_rtttl_for_timer(sound="egg_timer", emoji="🥚")
    assert "egg:" in rtttl


# --- Next-occurrence wall-clock parsing (the timezone/date-boundary fix) -------
#
# The bug: at 22:06 local - 05:06 UTC already the NEXT day - "Set an alarm for
# 10:10 PM" stored the following night, because dateparser anchored the date
# from the container's UTC clock. The rules are documented in
# handlers/timer.py ("Wall-clock times" section); these tests pin them.

PHOENIX = ZoneInfo("America/Phoenix")  # UTC-7 year-round: the brief's scenario
NEW_YORK = ZoneInfo("America/New_York")
LOS_ANGELES = ZoneInfo("America/Los_Angeles")


def _utc(y, mo, d, h, mi=0, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=UTC)


class TestNextOccurrenceParsing:
    def test_regression_2206_local_0506z_next_day_1010_pm(self):
        # 22:06 in Phoenix is 05:06 UTC already the NEXT day (2026-12-19).
        # "10:10 PM" must be 22:10 the same LOCAL night (4 minutes later),
        # not the following night (2026-12-20T05:10Z, the stored bug).
        now = _utc(2026, 12, 19, 5, 6)
        got = _parse_wall_time("10:10 PM", now, PHOENIX)
        assert got is not None
        assert got == datetime(2026, 12, 18, 22, 10, tzinfo=PHOENIX)
        assert got.astimezone(UTC) == _utc(2026, 12, 19, 5, 10)

    def test_bare_time_0930_gives_same_morning(self):
        # 09:30 local: the next 10:10 is 10:10 AM the same morning.
        now = _utc(2026, 12, 18, 16, 30)
        got = _parse_wall_time("10:10", now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 18, 10, 10, tzinfo=PHOENIX)

    def test_bare_time_2206_gives_same_night_pm(self):
        # 22:06 local: the next 10:10 is 10:10 PM the same night.
        now = _utc(2026, 12, 19, 5, 6)
        got = _parse_wall_time("10:10", now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 18, 22, 10, tzinfo=PHOENIX)

    def test_bare_time_1100_gives_nearest_1010_pm(self):
        # 11:00 local: 10:10 AM has passed, so the nearest is 10:10 PM.
        now = _utc(2026, 12, 18, 18, 0)
        got = _parse_wall_time("10:10", now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 18, 22, 10, tzinfo=PHOENIX)

    def test_bare_time_2330_gives_next_day_1010_am(self):
        # 23:30 local: both of today's are past; the nearest is tomorrow's
        # 10:10 AM (11h40m away) - not +24h and not tomorrow's PM.
        now = _utc(2026, 12, 19, 6, 30)
        got = _parse_wall_time("10:10", now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 19, 10, 10, tzinfo=PHOENIX)

    @pytest.mark.parametrize("phrase", ["10:10 PM", "10:10 p.m.", "10:10 this evening", "10:10 tonight"])
    def test_evening_phrases_mean_pm_not_morning_or_noon(self, phrase):
        now = _utc(2026, 12, 18, 16, 0)  # 09:00 Phoenix
        got = _parse_wall_time(phrase, now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 18, 22, 10, tzinfo=PHOENIX)

    def test_evening_phrase_passed_today_rolls_to_tomorrow(self):
        # "tonight" at 23:30: today's PM is past, so it is tomorrow's PM.
        now = _utc(2026, 12, 19, 6, 30)
        got = _parse_wall_time("10:10 tonight", now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 19, 22, 10, tzinfo=PHOENIX)

    def test_tomorrow_night_is_tomorrows_pm_not_todays(self):
        now = _utc(2026, 12, 19, 5, 6)  # 22:06 Phoenix Dec 18
        got = _parse_wall_time("10:10 tomorrow night", now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 19, 22, 10, tzinfo=PHOENIX)

    @pytest.mark.parametrize("phrase", ["10:10 AM", "10:10 in the morning", "10:10 this morning"])
    def test_morning_phrases_mean_am(self, phrase):
        now = _utc(2026, 12, 18, 16, 30)  # 09:30 Phoenix
        got = _parse_wall_time(phrase, now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 18, 10, 10, tzinfo=PHOENIX)

    def test_morning_phrase_passed_today_rolls_to_tomorrow(self):
        now = _utc(2026, 12, 18, 21, 0)  # 14:00 Phoenix
        got = _parse_wall_time("10:10 in the morning", now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 19, 10, 10, tzinfo=PHOENIX)

    def test_bare_time_with_tomorrow_takes_earliest_on_that_date(self):
        # Documented rule: "tomorrow" without a period word takes the earliest
        # occurrence on tomorrow's date - the AM one.
        now = _utc(2026, 12, 19, 5, 6)
        got = _parse_wall_time("10:10 tomorrow", now, PHOENIX)
        assert got.astimezone(PHOENIX) == datetime(2026, 12, 19, 10, 10, tzinfo=PHOENIX)

    def test_24_hour_time_is_unambiguous(self):
        now = _utc(2026, 12, 18, 16, 30)  # 09:30 Phoenix: 17:30 is still ahead
        assert _parse_wall_time("17:30", now, PHOENIX).astimezone(PHOENIX) == datetime(
            2026, 12, 18, 17, 30, tzinfo=PHOENIX
        )
        now2 = _utc(2026, 12, 19, 3, 0)  # 20:00 Phoenix Dec 18: 17:30 has passed
        assert _parse_wall_time("17:30", now2, PHOENIX).astimezone(PHOENIX) == datetime(
            2026, 12, 19, 17, 30, tzinfo=PHOENIX
        )

    def test_utc_date_boundary_crossing(self):
        # 23:00 in Los_Angeles is 07:00 UTC the next day: the local date and
        # the UTC date differ, and the next 10:10 is tomorrow local morning.
        now = _utc(2026, 12, 19, 7, 0)
        got = _parse_wall_time("10:10", now, LOS_ANGELES)
        assert got.astimezone(LOS_ANGELES) == datetime(2026, 12, 19, 10, 10, tzinfo=LOS_ANGELES)
        assert got.astimezone(UTC) == _utc(2026, 12, 19, 18, 10)

    def test_dst_spring_forward_skipped_hour_still_yields_a_future_instant(self):
        # 2026-03-08 02:30 does not exist in New_York (clocks jump 02:00 ->
        # 03:00). The result must be a real instant after "now", never a crash
        # or a time in the past.
        now = _utc(2026, 3, 8, 6, 30)  # 01:30 EST
        got = _parse_wall_time("2:30 AM", now, NEW_YORK)
        assert got is not None
        assert got > now

    def test_dst_fall_back_repeated_hour_second_pass(self):
        # 2026-11-01 01:30 happens twice in New_York. Said during the first
        # pass (01:30 EDT), the next 1:30 AM is the second pass an hour later,
        # not tomorrow. Compared as instants: CPython's == between a fold=1
        # zoneinfo datetime and a UTC one is unreliable (a - b == 0 yet ==
        # False), while astimezone(UTC) and ordering are exact.
        now = _utc(2026, 11, 1, 5, 30)  # 01:30 EDT
        got = _parse_wall_time("1:30 AM", now, NEW_YORK)
        assert got.astimezone(UTC) == _utc(2026, 11, 1, 6, 30)  # 01:30 EST, same night

    def test_calendar_date_strings_are_left_to_dateparser(self):
        now = _utc(2026, 12, 19, 5, 6)
        assert _parse_wall_time("December 25", now, PHOENIX) is None
        assert _parse_wall_time("next friday at 3", now, PHOENIX) is None
        assert _parse_wall_time("2099-01-01T09:00:00+00:00", now, PHOENIX) is None
        assert _parse_wall_time("", now, PHOENIX) is None


class TestDateparserFallback:
    def test_explicit_iso_datetime_is_kept(self):
        now = _utc(2026, 12, 18, 16, 30)
        got = _parse_time_str("2099-01-01T09:00:00+00:00", now, PHOENIX)
        assert got == _utc(2099, 1, 1, 9, 0)

    def test_naive_full_datetime_localizes_to_the_users_zone(self):
        now = _utc(2026, 12, 18, 16, 30)
        got = _parse_time_str("2099-01-01 09:00", now, PHOENIX)
        # 09:00 Phoenix == 16:00 UTC, not the container's 09:00.
        assert got == _utc(2099, 1, 1, 16, 0)

    def test_relative_words_anchor_to_the_users_today(self):
        # 22:06 Phoenix Dec 18 == 05:06 UTC Dec 19: the server's "tomorrow"
        # is Dec 20, the user's is Dec 19. dateparser reads a bare "tomorrow"
        # as the same wall time the next day (its previous behaviour too);
        # RELATIVE_BASE anchors that to the user's today (the date-boundary
        # bug, fallback path): Dec 19 22:06 Phoenix, not the server's Dec 20.
        now = _utc(2026, 12, 19, 5, 6)
        got = _parse_time_str("tomorrow", now, PHOENIX)
        assert got == _utc(2026, 12, 20, 5, 6)  # Dec 19 22:06 Phoenix == 05:06Z Dec 20

    def test_explicit_past_date_rolls_to_the_next_day(self):
        # Previous behaviour kept: a date in the past rolls forward a day.
        now = _utc(2026, 12, 18, 16, 30)
        got = _parse_time_str("2000-01-01", now, PHOENIX)
        assert got == _utc(2000, 1, 2, 7, 0)  # 00:00 Phoenix Jan 1 -> Jan 2


class TestZoneResolution:
    def test_request_timezone_wins(self):
        req = TimerRequest(
            user_context=UserContext(user="u", timezone="Asia/Bangkok"), action="add"
        )
        zone, source = _resolve_timer_zone(req)
        assert getattr(zone, "key", None) == "Asia/Bangkok"
        assert source == "request timezone"

    def test_invalid_request_timezone_falls_back_to_household(self, monkeypatch):
        from services.common import household_tz

        monkeypatch.setattr(household_tz, "zoneinfo", lambda: ZoneInfo("America/Denver"))
        req = TimerRequest(
            user_context=UserContext(user="u", timezone="Not/AZone"), action="add"
        )
        zone, source = _resolve_timer_zone(req)
        assert getattr(zone, "key", None) == "America/Denver"
        assert source == "household"

    def test_household_zone_used_when_no_request_timezone(self, monkeypatch):
        from services.common import household_tz

        monkeypatch.setattr(household_tz, "zoneinfo", lambda: ZoneInfo("Europe/Oslo"))
        req = TimerRequest(user_context=UserContext(user="u"), action="add")
        zone, source = _resolve_timer_zone(req)
        assert getattr(zone, "key", None) == "Europe/Oslo"
        assert source == "household"

    def test_server_local_zone_is_the_documented_last_fallback(self, monkeypatch):
        # A box with no zone configured anywhere still sets timers on its own
        # wall clock instead of failing (household_tz itself has no default).
        from services.common import household_tz

        def _boom():
            raise household_tz.HouseholdTimeZoneError("No household time zone is configured")

        monkeypatch.setattr(household_tz, "zoneinfo", _boom)
        req = TimerRequest(user_context=UserContext(user="u"), action="add")
        zone, source = _resolve_timer_zone(req)
        assert source == "server local"
        assert zone is not None


class _FrozenDatetime(datetime):
    """``datetime`` whose ``now()`` is pinned, for end-to-end add tests."""

    fixed: datetime = None

    @classmethod
    def now(cls, tz=None):
        if tz is None:
            return cls.fixed.replace(tzinfo=None)
        return cls.fixed.astimezone(tz)


@pytest.mark.asyncio
async def test_alarm_add_regression_stores_next_occurrence_in_user_zone(mock_redis_conn, mocker):
    from services.execution.handlers import timer as timer_mod

    # The reported bug: 22:06 Phoenix == 05:06 UTC the next day; "10:10 PM"
    # stored 2026-12-20T05:10Z (the following night) instead of 4 minutes
    # later.
    _FrozenDatetime.fixed = _utc(2026, 12, 19, 5, 6)
    mocker.patch.object(timer_mod, "datetime", _FrozenDatetime)

    req = TimerRequest(
        user_context=UserContext(user="test_user", timezone="America/Phoenix"),
        action="add",
        type="alarm",
        title="Alarm",
        time_str="10:10 PM",
    )
    res = await handle_timer(req)
    assert res.status == "SUCCESS"
    stored = json.loads(next(iter(mock_redis_conn.store.values())))
    assert stored["expires_at"] == "2026-12-19T05:10:00+00:00"
    # The reply is the person's wall clock, not the container's.
    assert "10:10 PM" in res.message
    assert res.detail["expires_at"] == "2026-12-19T05:10:00+00:00"


@pytest.mark.asyncio
async def test_alarm_add_bare_time_uses_nearest_occurrence(mock_redis_conn, mocker):
    from services.execution.handlers import timer as timer_mod

    _FrozenDatetime.fixed = _utc(2026, 12, 18, 16, 30)  # 09:30 Phoenix
    mocker.patch.object(timer_mod, "datetime", _FrozenDatetime)

    req = TimerRequest(
        user_context=UserContext(user="test_user", timezone="America/Phoenix"),
        action="add",
        type="alarm",
        title="Standup prep",
        time_str="10:10",
    )
    res = await handle_timer(req)
    assert res.status == "SUCCESS"
    stored = json.loads(next(iter(mock_redis_conn.store.values())))
    assert stored["expires_at"] == "2026-12-18T17:10:00+00:00"  # 10:10 AM same morning
    assert "10:10 AM" in res.message


@pytest.mark.asyncio
async def test_duration_timer_is_unaffected_by_the_timezone_fix(mock_redis_conn, mocker):
    from services.execution.handlers import timer as timer_mod

    _FrozenDatetime.fixed = _utc(2026, 12, 19, 5, 6)
    mocker.patch.object(timer_mod, "datetime", _FrozenDatetime)

    req = TimerRequest(
        user_context=UserContext(user="test_user", timezone="America/Phoenix"),
        action="add",
        type="timer",
        title="Pasta",
        duration_str="10m",
    )
    res = await handle_timer(req)
    assert res.status == "SUCCESS"
    stored = json.loads(next(iter(mock_redis_conn.store.values())))
    assert stored["expires_at"] == "2026-12-19T05:16:00+00:00"
    assert stored["duration_sec"] == 600


@pytest.mark.asyncio
async def test_timezone_context_persists_correct_utc_and_local_reply(mock_redis_conn, mocker):
    from services.execution.handlers import timer as timer_mod

    # Asia/Bangkok (UTC+7): 22:06 local == 15:06 UTC the same day. Bare
    # "10:10" -> 22:10 Bangkok == 15:10 UTC, and the reply says 10:10 PM.
    _FrozenDatetime.fixed = _utc(2026, 12, 18, 15, 6)
    mocker.patch.object(timer_mod, "datetime", _FrozenDatetime)

    req = TimerRequest(
        user_context=UserContext(user="test_user", timezone="Asia/Bangkok"),
        action="add",
        type="alarm",
        title="Wind down",
        time_str="10:10",
    )
    res = await handle_timer(req)
    assert res.status == "SUCCESS"
    stored = json.loads(next(iter(mock_redis_conn.store.values())))
    assert stored["expires_at"] == "2026-12-18T15:10:00+00:00"
    assert "10:10 PM" in res.message

