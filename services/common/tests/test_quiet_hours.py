"""The shared quiet-hours rule: one window for every delivery path."""
from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from services.common import quiet_hours as qh


def _ts(hour: int) -> float:
    """A fixed-day UTC timestamp at the given hour."""
    return datetime(2026, 6, 15, hour, 0, 0, tzinfo=UTC).timestamp()


def test_default_window_is_ten_pm_to_seven_am():
    assert qh.default_window() == qh.QuietWindow(22, 7)


def test_parse_window_reads_dict_and_json_string():
    assert qh.parse_window({"start": 22, "end": 7}) == qh.QuietWindow(22, 7)
    assert qh.parse_window('{"start": 20, "end": 6}') == qh.QuietWindow(20, 6)
    assert qh.parse_window(None) is None
    assert qh.parse_window("") is None
    assert qh.parse_window("not json") is None
    assert qh.parse_window({"start": 99, "end": 7}) is None  # out of range


def test_overnight_wraparound_window():
    # 22:00-07:00 spans midnight: quiet from 22:00 through midnight to 07:00.
    assert qh.is_quiet_hours(_ts(23), ZoneInfo("UTC")) is True
    assert qh.is_quiet_hours(_ts(0), ZoneInfo("UTC")) is True
    assert qh.is_quiet_hours(_ts(6), ZoneInfo("UTC")) is True
    assert qh.is_quiet_hours(_ts(7), ZoneInfo("UTC")) is False
    assert qh.is_quiet_hours(_ts(21), ZoneInfo("UTC")) is False
    assert qh.is_quiet_hours(_ts(22), ZoneInfo("UTC")) is True


def test_same_day_window():
    window = qh.QuietWindow(8, 10)
    assert qh.is_quiet_hours(_ts(9), ZoneInfo("UTC"), window=window) is True
    assert qh.is_quiet_hours(_ts(7), ZoneInfo("UTC"), window=window) is False
    assert qh.is_quiet_hours(_ts(10), ZoneInfo("UTC"), window=window) is False


def test_emergency_bypass_always_passes_through():
    # Even at 3 AM, inside the quiet window, an emergency alert goes out.
    assert qh.is_quiet_hours(_ts(3), ZoneInfo("UTC"), emergency_bypass=True) is False
    assert qh.is_quiet_hours(_ts(3), ZoneInfo("UTC"), emergency_bypass=False) is True


def test_no_time_zone_fails_open():
    # No usable zone means alerts are not silently lost.
    assert qh.is_quiet_hours(_ts(3), None) is False


def test_household_setting_window():
    settings = {qh.SETTING_WINDOW: '{"start": 21, "end": 6}'}
    assert qh.is_quiet_hours(_ts(22), ZoneInfo("UTC"), settings=settings) is True
    assert qh.is_quiet_hours(_ts(8), ZoneInfo("UTC"), settings=settings) is False


def test_person_override_wins_over_household():
    settings = {
        qh.SETTING_WINDOW: '{"start": 22, "end": 7}',
        # Alex's window runs 23:00-05:00, so 22:00 is quiet for the household but not for Alex.
        qh.SETTING_PERSON_PREFIX + "alex": '{"start": 23, "end": 5}',
    }
    assert qh.is_quiet_hours(_ts(22), ZoneInfo("UTC"), settings=settings, person="alex") is False
    assert qh.is_quiet_hours(_ts(22), ZoneInfo("UTC"), settings=settings, person="sam") is True
    assert qh.is_quiet_hours(_ts(0), ZoneInfo("UTC"), settings=settings, person="alex") is True


def test_room_override_wins_over_household():
    settings = {
        qh.SETTING_WINDOW: '{"start": 22, "end": 7}',
        qh.SETTING_ROOM_PREFIX + "nursery": '{"start": 19, "end": 8}',
    }
    assert qh.is_quiet_hours(_ts(20), ZoneInfo("UTC"), settings=settings, room="nursery") is True
    assert qh.is_quiet_hours(_ts(20), ZoneInfo("UTC"), settings=settings, room="kitchen") is False


def test_person_override_wins_over_room_override():
    settings = {
        qh.SETTING_ROOM_PREFIX + "den": '{"start": 19, "end": 8}',
        qh.SETTING_PERSON_PREFIX + "alex": '{"start": 23, "end": 5}',
    }
    assert qh.is_quiet_hours(_ts(20), ZoneInfo("UTC"), settings=settings, person="alex", room="den") is False


def test_resolve_window_precedence():
    settings = {
        qh.SETTING_WINDOW: '{"start": 22, "end": 7}',
        qh.SETTING_PERSON_PREFIX + "alex": '{"start": 20, "end": 6}',
        qh.SETTING_ROOM_PREFIX + "den": '{"start": 19, "end": 8}',
    }
    assert qh.resolve_window(settings) == qh.QuietWindow(22, 7)
    assert qh.resolve_window(settings, person="alex") == qh.QuietWindow(20, 6)
    assert qh.resolve_window(settings, room="den") == qh.QuietWindow(19, 8)
    assert qh.resolve_window(settings, person="alex", room="den") == qh.QuietWindow(20, 6)


def test_missing_settings_use_default():
    assert qh.resolve_window(None) == qh.QuietWindow(22, 7)
    assert qh.resolve_window({}, person="alex", room="den") == qh.QuietWindow(22, 7)
