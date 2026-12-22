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


def test_no_time_zone_fails_open(monkeypatch):
    # No usable zone means alerts are not silently lost.
    from services.common import household_tz

    def _no_zone():
        raise household_tz.HouseholdTimeZoneError("no zone")

    monkeypatch.setattr(household_tz, "zoneinfo", _no_zone)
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


def test_satellite_override_wins_over_person_and_household():
    settings = {
        qh.SETTING_WINDOW: '{"start": 22, "end": 7}',
        qh.SETTING_PERSON_PREFIX + "alex": '{"start": 23, "end": 5}',
        qh.SETTING_SATELLITE_PREFIX + "alex": '{"start": 19, "end": 8}',
    }
    # Satellite override wins: 19:00-08:00 (when satellite="alex" is passed)
    assert qh.is_quiet_hours(_ts(20), ZoneInfo("UTC"), settings=settings, satellite="alex") is True
    # Person override without satellite: 23:00-05:00, so 20:00 is NOT quiet
    assert qh.is_quiet_hours(_ts(20), ZoneInfo("UTC"), settings=settings, person="alex") is False
    # Household default: 22:00-07:00, so 20:00 is NOT quiet
    assert qh.is_quiet_hours(_ts(20), ZoneInfo("UTC"), settings=settings) is False
    # Person override at 22:00: person window is 23:00-05:00, so 22:00 is NOT quiet for alex
    assert qh.is_quiet_hours(_ts(22), ZoneInfo("UTC"), settings=settings, person="alex") is False
    # Household default at 22:00: 22:00-07:00, so 22:00 IS quiet
    assert qh.is_quiet_hours(_ts(22), ZoneInfo("UTC"), settings=settings) is True


def test_satellite_override_wins_over_room_override():
    settings = {
        qh.SETTING_ROOM_PREFIX + "nursery": '{"start": 19, "end": 8}',
        qh.SETTING_SATELLITE_PREFIX + "alex": '{"start": 20, "end": 6}',
    }
    # Satellite override wins over room
    assert qh.is_quiet_hours(_ts(19), ZoneInfo("UTC"), settings=settings, satellite="alex", room="nursery") is False
    assert qh.is_quiet_hours(_ts(21), ZoneInfo("UTC"), settings=settings, satellite="alex", room="nursery") is True


def test_satellite_in_resolve_window_precedence():
    settings = {
        qh.SETTING_WINDOW: '{"start": 22, "end": 7}',
        qh.SETTING_PERSON_PREFIX + "alex": '{"start": 20, "end": 6}',
        qh.SETTING_ROOM_PREFIX + "den": '{"start": 19, "end": 8}',
        qh.SETTING_SATELLITE_PREFIX + "alex": '{"start": 18, "end": 9}',
    }
    # Satellite wins over person, room, and household
    assert qh.resolve_window(settings, satellite="alex") == qh.QuietWindow(18, 9)
    assert qh.resolve_window(settings, person="alex") == qh.QuietWindow(20, 6)
    assert qh.resolve_window(settings, room="den") == qh.QuietWindow(19, 8)
    assert qh.resolve_window(settings) == qh.QuietWindow(22, 7)
    # With satellite, person, room - satellite wins
    assert qh.resolve_window(settings, person="alex", room="den", satellite="alex") == qh.QuietWindow(18, 9)


def test_missing_settings_use_default():
    assert qh.resolve_window(None) == qh.QuietWindow(22, 7)
    assert qh.resolve_window({}, person="alex", room="den") == qh.QuietWindow(22, 7)


def test_start_equals_end_is_disabled():
    # start == end means quiet hours are disabled (never quiet).
    window = qh.QuietWindow(22, 22)
    assert qh.is_quiet_hours(_ts(22), ZoneInfo("UTC"), window=window) is False
    assert qh.is_quiet_hours(_ts(3), ZoneInfo("UTC"), window=window) is False
    assert qh.is_quiet_hours(_ts(12), ZoneInfo("UTC"), window=window) is False


def test_fetch_settings_uses_passed_client():
    # fetch_settings(client=...) must use the provided client, not create a new one.
    qh.clear_cache()

    class FakeResp:
        status = 200
        async def json(self, content_type=None):
            return [{"key": qh.SETTING_WINDOW, "value": '{"start": 21, "end": 6}'}]

    class FakeClient:
        def __init__(self):
            self.calls = []
        async def get(self, url, headers=None, timeout=None):
            self.calls.append((url, headers))
            return FakeResp()

    client = FakeClient()

    import asyncio
    settings = asyncio.run(qh.fetch_settings(client))
    assert settings[qh.SETTING_WINDOW] == '{"start": 21, "end": 6}'
    assert len(client.calls) == 1
    # Cached: second call should not hit the client again.
    settings2 = asyncio.run(qh.fetch_settings(client))
    assert settings2 == settings
    assert len(client.calls) == 1
    qh.clear_cache()


def test_cached_settings_used_by_synchronous_callers():
    # When settings are not passed, resolve/is_quiet_hours use the fresh TTL cache.
    qh.clear_cache()
    # Simulate a prior fetch caching a custom window.
    qh._store_cache({qh.SETTING_WINDOW: '{"start": 20, "end": 6}'})
    try:
        # No settings arg: should honor cached household window.
        assert qh.is_quiet_hours(_ts(21), ZoneInfo("UTC")) is True
        assert qh.is_quiet_hours(_ts(8), ZoneInfo("UTC")) is False
        # Explicit settings still win over cache.
        assert qh.is_quiet_hours(_ts(21), ZoneInfo("UTC"), settings={}) is False
    finally:
        qh.clear_cache()


def test_fetch_settings_without_client_uses_cache_on_failure():
    qh.clear_cache()
    qh._store_cache({qh.SETTING_WINDOW: '{"start": 23, "end": 5}'})
    # Make cache stale.
    qh._cache["ts"] = 0.0

    class BadClient:
        async def get(self, *a, **k):
            raise RuntimeError("boom")

    # With provided client that fails, should fall back to stale cache.
    import asyncio
    settings = asyncio.run(qh.fetch_settings(BadClient()))
    assert settings.get(qh.SETTING_WINDOW) == '{"start": 23, "end": 5}'
    qh.clear_cache()
