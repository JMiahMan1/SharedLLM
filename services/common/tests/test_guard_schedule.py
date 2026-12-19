"""The offline schedule snapshot: deterministic content, sane windows, nothing extra."""
from datetime import datetime
from zoneinfo import ZoneInfo

from services.common import guard_schedule as gs

TZ = ZoneInfo("America/Denver")
# A Wednesday, 21:10 - inside a 21:00-06:30 bedtime, outside school hours.
WED_NIGHT = datetime(2026, 10, 21, 21, 10, tzinfo=TZ)

FULL_RULES = {
    "bedtime_start": "21:00",
    "bedtime_end": "06:30",
    "school_start": "08:00",
    "school_end": "15:30",
    "school_days": ["mon", "tue", "wed", "thu", "fri"],
    "daily_limit_min": 120,
    "weekend_limit_min": 180,
    "day_limits": {"fri": 90, "tue": "not-a-number", "xyz": 60},
    # Things that must NEVER ride along in the snapshot.
    "always_allowed": ["com.google.android.dialer"],
    "apps": {"com.example": 5},
}


def test_snapshot_has_exactly_the_documented_fields():
    snap = gs.schedule_snapshot(FULL_RULES, now=WED_NIGHT)
    assert set(snap) == {
        "version", "snapshot_id", "synced_at", "server_time",
        "timezone", "bedtime", "school", "limits",
    }
    assert snap["version"] == gs.SNAPSHOT_VERSION


def test_windows_and_limits_come_from_the_rules():
    snap = gs.schedule_snapshot(FULL_RULES, now=WED_NIGHT)
    assert snap["timezone"] == "America/Denver"
    assert snap["bedtime"] == {"start": "21:00", "end": "06:30"}
    assert snap["school"] == {"start": "08:00", "end": "15:30", "days": ["mon", "tue", "wed", "thu", "fri"]}
    assert snap["limits"] == {"daily_limit_min": 120, "weekend_limit_min": 180, "day_limits": {"fri": 90}}


def test_snapshot_is_deterministic_and_synced_at_is_the_only_changing_field():
    a = gs.schedule_snapshot(FULL_RULES, now=WED_NIGHT)
    b = gs.schedule_snapshot(dict(FULL_RULES), now=WED_NIGHT)
    assert a == b  # same rules and time -> byte-identical snapshot
    later = WED_NIGHT.replace(minute=11)
    c = gs.schedule_snapshot(FULL_RULES, now=later)
    assert c["snapshot_id"] == a["snapshot_id"]  # content hash ignores the sync moment
    assert c["synced_at"] == later.isoformat()
    assert c["server_time"] == later.astimezone(ZoneInfo("UTC")).isoformat()
    assert c["server_time"].endswith("+00:00")  # the trusted UTC time reference


def test_a_rule_change_changes_the_snapshot_id():
    a = gs.schedule_snapshot(FULL_RULES, now=WED_NIGHT)
    changed = {**FULL_RULES, "bedtime_end": "07:00"}
    b = gs.schedule_snapshot(changed, now=WED_NIGHT)
    assert a["snapshot_id"] != b["snapshot_id"]
    assert b["bedtime"] == {"start": "21:00", "end": "07:00"}


def test_no_usable_bedtime_window_is_no_bedtime_window():
    for rules in (
        {},
        {"bedtime_start": "21:00"},  # half a window
        {"bedtime_start": "21:00", "bedtime_end": "not-a-time"},
        {"bedtime_start": "21:00", "bedtime_end": "21:00"},  # start == end is not a window
    ):
        assert gs.schedule_snapshot(rules, now=WED_NIGHT)["bedtime"] is None


def test_school_defaults_to_weekdays_and_drops_nonsense_days():
    snap = gs.schedule_snapshot({"school_start": "08:00", "school_end": "15:00"}, now=WED_NIGHT)
    assert snap["school"]["days"] == ["mon", "tue", "wed", "thu", "fri"]
    snap = gs.schedule_snapshot(
        {"school_start": "08:00", "school_end": "15:00", "school_days": ["sat", "xyz", "sun", "sat"]},
        now=WED_NIGHT,
    )
    assert snap["school"]["days"] == ["sat", "sun"]  # valid days, sorted mon..sun
    assert gs.schedule_snapshot({"school_start": "", "school_end": "15:00"}, now=WED_NIGHT)["school"] is None


def test_limits_are_sane_minutes_or_absent():
    snap = gs.schedule_snapshot(
        {"daily_limit_min": "90", "weekend_limit_min": -5, "day_limits": {"mon": 1441, "tue": 60, "sun": None}},
        now=WED_NIGHT,
    )
    assert snap["limits"] == {"daily_limit_min": 90, "weekend_limit_min": None, "day_limits": {"tue": 60}}


def test_garbage_rules_still_make_a_valid_empty_snapshot():
    snap = gs.schedule_snapshot(None, now=WED_NIGHT)
    assert snap["bedtime"] is None and snap["school"] is None
    assert snap["limits"] == {"daily_limit_min": None, "weekend_limit_min": None, "day_limits": {}}
    assert snap["snapshot_id"]  # still hashable/comparable


def test_nothing_but_the_schedule_rides_along():
    snap = gs.schedule_snapshot(FULL_RULES, now=WED_NIGHT)
    text = repr(snap)
    assert "com.example" not in text and "dialer" not in text and "always_allowed" not in text


def test_utc_now_reports_utc():
    snap = gs.schedule_snapshot({}, now=datetime(2026, 10, 21, 21, 10, tzinfo=ZoneInfo("UTC")))
    assert snap["timezone"] == "UTC"
    assert snap["server_time"] == "2026-10-21T21:10:00+00:00"
