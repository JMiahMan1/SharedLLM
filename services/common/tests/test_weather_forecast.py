"""Open-Meteo forecast parsing and the wording every reader shares (docs/WEATHER.md)."""
from datetime import UTC, datetime

import pytest

from services.common import weather as wx

OFFSET = -6 * 3600  # America/Chicago in November


def local_ts(day: int, hour: int) -> float:
    """Epoch seconds for a local wall-clock hour at UTC-6."""
    return datetime(2026, 11, day, hour, tzinfo=UTC).timestamp() - OFFSET


def raw(hours=48):
    """An Open-Meteo answer shaped like the live one (2026-11-03, UTC-6)."""
    times = [f"2026-11-{3 + h // 24:02d}T{h % 24:02d}:00" for h in range(hours)]
    return {
        "latitude": 35.997, "longitude": -86.788, "elevation": 209.0,
        "utc_offset_seconds": OFFSET, "timezone": "America/Chicago",
        "current": {"time": "2026-11-03T07:15", "temperature_2m": 59.9, "apparent_temperature": 60.0,
                    "relative_humidity_2m": 83, "precipitation": 0.0, "weather_code": 2,
                    "wind_speed_10m": 3.5, "wind_gusts_10m": 14.1, "is_day": 1},
        "hourly": {
            "time": times,
            "temperature_2m": [50 + h % 24 for h in range(hours)],
            "precipitation_probability": [80 if h == 15 else 5 for h in range(hours)],
            "precipitation": [0.2 if h == 15 else 0.0 for h in range(hours)],
            "snowfall": [0.0] * hours,
            "weather_code": [63 if h == 15 else 1 for h in range(hours)],
            "wind_speed_10m": [5.0] * hours,
            "wind_gusts_10m": [12.0] * hours,
        },
        "daily": {
            "time": ["2026-11-03", "2026-11-04"],
            "weather_code": [63, 0], "temperature_2m_max": [78.0, 67.9], "temperature_2m_min": [57.2, 56.0],
            "precipitation_sum": [0.2, 0.0], "precipitation_probability_max": [80, 5], "snowfall_sum": [0, 0],
            "wind_gusts_10m_max": [39.6, 20.0], "sunrise": ["2026-11-03T06:11", "2026-11-04T06:12"],
            "sunset": ["2026-11-03T16:49", "2026-11-04T16:48"],
        },
    }


NOW = local_ts(3, 7) + 15 * 60  # 7:15 local


def test_parse_keeps_hours_from_the_current_one_and_converts_local_times():
    fc = wx.parse_forecast(raw(), units="imperial", now=NOW, name="Farm")
    assert fc["location"] == {"name": "Farm", "latitude": 35.997, "longitude": -86.788, "elevation": 209.0}
    assert fc["units"] == {"system": "imperial", "temp": "°F", "wind": "mph", "precip": "in", "snow": "in"}
    assert fc["hourly"][0]["time"] == "2026-11-03T07:00"
    assert fc["hourly"][0]["ts"] == local_ts(3, 7)
    assert len(fc["hourly"]) == 41  # 07:00 on the 3rd to the end of the 4th
    assert fc["current"]["label"] == "Partly cloudy" and fc["current"]["icon"] == "partly_cloudy"
    assert fc["current"]["temp"] == 59.9 and fc["current"]["is_day"] is True
    rain = next(h for h in fc["hourly"] if h["time"] == "2026-11-03T15:00")
    assert (rain["label"], rain["icon"], rain["precip_prob"]) == ("Rain", "rain", 80)
    assert fc["daily"][0]["high"] == 78.0 and fc["daily"][0]["label"] == "Rain"


def test_hourly_is_capped_at_48_hours():
    fc = wx.parse_forecast(raw(hours=96), now=local_ts(3, 0))
    assert len(fc["hourly"]) == wx.HOURLY_HOURS


def test_unknown_codes_and_units_fall_back():
    assert wx.describe(None) == ("Unknown", "cloudy")
    assert wx.describe(1234) == ("Unknown", "cloudy")
    assert wx.units_for("kelvin") == "imperial"
    assert wx.request_params(36.0, -86.8, "metric")["temperature_unit"] == "celsius"
    assert wx.request_params(36.0, -86.8)["precipitation_unit"] == "inch"


def test_degree_days_use_65F_or_18C():
    assert wx.degree_days(40) == (25.0, 0.0)
    assert wx.degree_days(80) == (0.0, 15.0)
    assert wx.degree_days(10, "metric") == (8.0, 0.0)
    assert wx.degree_days(None) == (0.0, 0.0)


def test_summary_line_names_the_coming_rain():
    fc = wx.parse_forecast(raw(), now=NOW)
    assert wx.summary_line(fc) == "Partly cloudy, 60°F. High 78°, low 57°. Rain likely from 3 PM (80%)."
    assert wx.summary_line({}) == ""


def test_context_text_carries_now_and_every_day():
    text = wx.context_text(wx.parse_forecast(raw(), now=NOW))
    assert "Open-Meteo" in text and "Now: Partly cloudy, 60°F" in text
    assert "2026-11-04: Clear, high 68°F, low 56°F" in text


def test_event_note_only_when_weather_is_worth_saying():
    fc = wx.parse_forecast(raw(), now=NOW)
    assert wx.event_note(fc, local_ts(3, 15) + 600) == "Rain likely (80%), 65°F."
    assert wx.event_note(fc, local_ts(3, 12)) == ""
    assert wx.event_note(fc, local_ts(9, 12)) == ""  # beyond the forecast


def test_each_night_carries_its_cloud_cover_for_stargazing():
    data = raw()
    # Overcast until 22:00 on the 3rd, clear from 23:00 on.
    data["hourly"]["cloud_cover"] = [100 if h < 23 else 0 for h in range(48)]
    data["daily"]["cloud_cover_mean"] = [90, 10]
    fc = wx.parse_forecast(data, now=NOW)
    third, fourth = fc["daily"]
    # The night of the 3rd: 21, 22 overcast; 23, 00, 01 clear.
    assert third["night_cloud"] == 40
    assert third["cloud"] == 90
    # The night of the 4th has 21:00-23:00 only (3 of 5 hours), all clear.
    assert fourth["night_cloud"] == 0
    assert fc["hourly"][0]["cloud"] == 100


def test_a_night_mostly_past_the_forecast_has_no_cloud_figure():
    data = raw(hours=46)  # ends at 21:00 on the 4th
    data["hourly"]["cloud_cover"] = [50] * 46
    fc = wx.parse_forecast(data, now=NOW)
    assert fc["daily"][1]["night_cloud"] is None
    assert fc["daily"][1]["cloud"] is None  # no daily mean was sent


# --- spoken weather questions ----------------------------------------------------------


@pytest.mark.parametrize("query, when, rain", [
    ("What's the weather going to be today?", "today", False),
    ("what's the forecast", "today", False),
    ("Will it rain tomorrow?", "tomorrow", True),
    ("how cold will it be tonight", "tonight", False),
    ("Do I need an umbrella on Friday?", "friday", True),
    ("what's the weather like this weekend", "weekend", False),
    ("Is it going to snow tomorrow night?", "tomorrow night", True),
    ("what's the weather in the morning", "today", False),
])
def test_plain_weather_questions_are_recognised(query, when, rain):
    assert wx.weather_question(query) == {"when": when, "rain": rain}


@pytest.mark.parametrize("query", [
    "What's the weather in Seattle?",
    "weather in denver tomorrow",
    "remind me to bring an umbrella if it rains",
    "turn on the fan, it's hot",
    "is the weather station battery low",
    "what was the weather yesterday",
    "turn off the piano lamp",
    "",
])
def test_other_requests_go_to_the_model(query):
    assert wx.weather_question(query) is None


def test_today_answers_from_the_forecast_with_now_and_the_rain_hour():
    fc = wx.parse_forecast(raw(), now=NOW)
    text = wx.answer_weather(fc, "What's the weather going to be today?", now=NOW)
    assert text.startswith("Right now it's partly cloudy and 60°F.")
    assert "Today: rain, high 78°F, low 57°F, 80% chance of rain." in text
    assert "Rain is likely from 3 PM." in text


def test_tomorrow_and_a_rain_question_lead_with_the_verdict():
    fc = wx.parse_forecast(raw(), now=NOW)
    assert wx.answer_weather(fc, "will it rain tomorrow", now=NOW) == \
        "Rain is unlikely. Tomorrow: clear, high 68°F, low 56°F, 5% chance of rain."


def test_tonight_uses_the_evening_hours():
    fc = wx.parse_forecast(raw(), now=NOW)
    text = wx.answer_weather(fc, "how cold will it be tonight", now=NOW)
    # 6 PM to 6 AM on the 3rd: temperatures 50 + hour of day, so the coldest is 50 at midnight.
    assert text == "Tonight: mostly clear, down to 50°F, 5% chance of rain."


def test_a_day_past_the_forecast_or_another_place_is_left_to_the_model():
    fc = wx.parse_forecast(raw(), now=NOW)
    assert wx.answer_weather(fc, "what's the weather on Saturday", now=NOW) == ""
    assert wx.answer_weather(fc, "what's the weather in Seattle", now=NOW) == ""
    assert wx.answer_weather({}, "what's the weather", now=NOW) == ""


@pytest.mark.parametrize("query, expected", [
    ("what tempature will it be at 11 am", {"when": "today", "rain": False, "hour": 11}),
    ("what will the temp be at 11", {"when": "today", "rain": False, "hour": 11, "ambiguous_ampm": True}),
    ("what's the chance of rain at 5", {"when": "today", "rain": True, "hour": 5, "ambiguous_ampm": True}),
    ("will it rain tomorrow at 11 am", {"when": "tomorrow", "rain": True, "hour": 11}),
    ("what's the weather at 5 in the afternoon", {"when": "today", "rain": False, "hour": 17}),
])
def test_hourly_weather_questions_parse_the_requested_hour(query, expected):
    assert wx.weather_question(query) == expected


def test_hourly_temperature_answer_uses_only_the_requested_hour():
    fc = wx.parse_forecast(raw(), now=NOW)
    assert wx.answer_weather(fc, "what tempature will it be at 11 am", now=NOW) == \
        "At 11 AM it will be 61°F, mostly clear, with a 5% chance of rain."
    assert wx.answer_weather(fc, "what's the weather at 5 in the afternoon", now=NOW) == \
        "At 5 PM it will be 67°F, mostly clear, with a 5% chance of rain."
    assert wx.answer_weather(fc, "what will the temp be tomorrow at 11 am", now=NOW) == \
        "Tomorrow at 11 AM it will be 61°F, mostly clear, with a 5% chance of rain."


def test_hourly_rain_answer_names_the_exact_hour_and_chance():
    fc = wx.parse_forecast(raw(), now=NOW)
    assert wx.answer_weather(fc, "what's the chance of rain at 3 pm", now=NOW) == \
        "At 3 PM the chance of rain is 80%, with a temperature of 65°F."
    assert wx.answer_weather(fc, "what's the chance of rain at 5", now=NOW) == \
        "At 5 PM the chance of rain is 5%, with a temperature of 67°F, and it will be mostly clear."
    assert wx.answer_weather(fc, "will it rain tomorrow at 11 am", now=NOW) == \
        "Tomorrow at 11 AM the chance of rain is 5%, with a temperature of 61°F, and it will be mostly clear."


def test_past_explicit_hour_moves_to_tomorrow_and_unknown_hour_is_empty():
    fc = wx.parse_forecast(raw(), now=NOW)
    assert wx.answer_weather(fc, "what will the temp be at 5 am", now=NOW) == \
        "Tomorrow at 5 AM it will be 55°F, mostly clear, with a 5% chance of rain."
    assert wx.answer_weather(fc, "what will the temp be at 11 pm on Saturday", now=NOW) == ""


def test_context_text_lists_every_forecast_hour():
    text = wx.context_text(wx.parse_forecast(raw(), now=NOW))
    assert "Hourly (local time):" in text
    assert "Next 24 h" not in text
    assert "2026-11-03T11:00: 61°F, Mostly clear, rain 5%" in text
    assert "2026-11-04T11:00: 61°F, Mostly clear, rain 5%" in text
    assert sum(1 for line in text.splitlines() if line.startswith("2026-11-0") and "T" in line) == 41


# --- moon phase & planning hints -------------------------------------------------------


@pytest.mark.parametrize("day, expected_phase, min_illum, max_illum", [
    # NASA/USNO 2026 lunar phases: New Moon 2026-11-09 07:02 UTC,
    # First Quarter 2026-11-17 11:48 UTC, Full Moon 2026-11-24 14:53 UTC.
    ("2026-11-09", "New Moon", 0.0, 5.0),
    ("2026-11-17", "First Quarter", 40.0, 65.0),
    ("2026-11-24", "Full Moon", 95.0, 100.0),
])
def test_moon_phase_matches_known_dates(day, expected_phase, min_illum, max_illum):
    m = wx.moon_phase(day)
    assert m["phase"] == expected_phase
    assert min_illum <= m["illumination"] <= max_illum
    assert 0.0 <= m["age_days"] < wx.MOON_SYNODIC


def test_parse_forecast_includes_moon_and_extra_fields_with_back_compat():
    data = raw()
    data["current"].update({"wind_direction_10m": 180, "surface_pressure": 1015.2, "uv_index": 4.2,
                            "cloud_cover": 35, "visibility": 10000, "dew_point_2m": 52.1})
    data["hourly"]["uv_index"] = [8.5 if h == 12 else 2.0 for h in range(48)]
    data["hourly"]["apparent_temperature"] = [48 + h % 24 for h in range(48)]
    data["daily"]["uv_index_max"] = [8.5, 5.0]
    data["daily"]["wind_direction_10m_dominant"] = [190, 210]
    data["daily"]["precipitation_hours"] = [2.0, 0.0]
    data["daily"]["daylight_duration"] = [38200.0, 38100.0]

    fc = wx.parse_forecast(data, now=NOW)
    assert fc["current"]["wind_dir"] == 180.0
    assert fc["current"]["pressure"] == 1015.2
    assert fc["current"]["uv"] == 4.2
    assert fc["daily"][0]["uv_max"] == 8.5
    assert fc["daily"][0]["moon_phase"] in wx._MOON_PHASES
    assert "moon_illumination" in fc["daily"][0]
    assert isinstance(fc["hints"], list)
    assert fc["daily"][0]["hints"] == fc["hints"]


def test_planning_hints_cover_rain_outdoor_uv_jacket_and_freeze():
    data = raw()
    # Rain 2-4 PM (hours 14, 15); UV >= 8 at 11 AM-1 PM (hours 11, 12); mild & dry 8-11 AM
    data["hourly"]["precipitation_probability"] = [80 if h in (14, 15) else 5 for h in range(48)]
    data["hourly"]["precipitation"] = [0.2 if h in (14, 15) else 0.0 for h in range(48)]
    data["hourly"]["uv_index"] = [9.0 if h in (11, 12) else 2.0 for h in range(48)]
    data["hourly"]["is_day"] = [1 if 7 <= (h % 24) <= 17 else 0 for h in range(48)]
    data["hourly"]["apparent_temperature"] = [38.0 if h == 7 else 60.0 for h in range(48)]
    data["daily"]["temperature_2m_min"] = [40.0, 28.0]

    fc = wx.parse_forecast(data, now=local_ts(3, 6))
    today_hints = fc["daily"][0]["hints"]
    assert "Rain likely 2 PM-4 PM." in today_hints
    assert "Best outdoor window 7 AM-11 AM." in today_hints
    assert "High UV 11 AM-1 PM." in today_hints
    assert "Bring a jacket tonight (feels like 38°F)." in today_hints

    tomorrow_hints = fc["daily"][1]["hints"]
    assert "Freeze (28°F)." in tomorrow_hints


def test_parse_forecast_sets_cache_version_and_old_cache_is_missed(monkeypatch):
    import asyncio
    import json
    import time
    from services.execution import weather as exec_weather

    fc = wx.parse_forecast(raw(), now=NOW)
    assert fc["cache_version"] == wx._CACHE_VERSION

    loc = {"name": "Home", "latitude": 39.7392, "longitude": -104.9903}
    key = exec_weather._forecast_key(loc, "imperial")
    assert f":v{wx._CACHE_VERSION}:" in key

    legacy_payload = dict(fc)
    legacy_payload.pop("cache_version", None)
    legacy_payload["fetched_at"] = time.time()
    fresh_payload = dict(fc)
    fresh_payload["fetched_at"] = time.time()

    class FakeRedis:
        def __init__(self):
            self.store = {key: json.dumps(legacy_payload)}

        async def get(self, k):
            return self.store.get(k)

        async def set(self, k, v, ex=None):
            self.store[k] = v

    fake_redis = FakeRedis()
    fetched = []

    async def fake_r():
        return fake_redis

    async def fake_fetch(lat, lon, *, units="imperial", base_url=None, name=None):
        fetched.append((lat, lon, units))
        return fresh_payload

    monkeypatch.setattr(exec_weather, "_r", fake_r)
    monkeypatch.setattr(exec_weather.wx, "fetch_forecast", fake_fetch)

    result = asyncio.run(exec_weather.forecast_for(loc, cfg={}, max_age_s=900, units="imperial"))
    assert len(fetched) == 1
    assert result["cache_version"] == wx._CACHE_VERSION
