"""Weather from Open-Meteo: one forecast shape for every reader.

Open-Meteo (https://open-meteo.com, AGPL-3.0 server, CC BY 4.0 data) needs no
API key and can be self-hosted; the ``weather_api_url`` setting points at a
self-hosted copy instead of the public ``api.open-meteo.com``. This module only
talks to it and turns the answer into plain dicts; caching, the household's
location, reminders and the energy rollup live in ``services/execution/weather.py``.

Everything here except ``fetch_forecast`` is pure, so it is tested without a
network.

Units are the household's choice (``weather_units``): ``imperial`` asks for
°F, mph and inches, ``metric`` for °C, km/h and millimetres. Open-Meteo does
the conversion, so a threshold in a reminder is always in the units shown.
"""
from __future__ import annotations

import logging
import math
import re
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import aiohttp

log = logging.getLogger("weather")

DEFAULT_API_URL = "https://api.open-meteo.com"
#: Bump when the parsed forecast payload shape changes so older cached entries are treated as misses.
_CACHE_VERSION = 2
#: Hours of hourly forecast kept (reminders look at most this far ahead).
HOURLY_HOURS = 48
FORECAST_DAYS = 7
_TIMEOUT = aiohttp.ClientTimeout(total=15)

UNITS = {
    "imperial": {"temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
                 "temp": "°F", "wind": "mph", "precip": "in", "snow": "in"},
    "metric": {"temperature_unit": "celsius", "wind_speed_unit": "kmh", "precipitation_unit": "mm",
               "temp": "°C", "wind": "km/h", "precip": "mm", "snow": "cm"},
}
# Open-Meteo gives snowfall in cm with metric units (not mm like rain), and in
# inches with imperial ones.

#: metric value = imperial value * factor (temperature is handled on its own).
_TO_METRIC = {"wind": 1.609344, "precip": 25.4, "snow": 2.54}


def convert(measure: str, value: float, src: str, dst: str) -> float:
    """``value`` of ``measure`` (temp, wind, precip, snow, %) from ``src`` units to ``dst``."""
    src, dst = units_for(src), units_for(dst)
    if src == dst or measure not in ("temp", *_TO_METRIC):
        return value
    if measure == "temp":
        out = (value - 32) * 5 / 9 if dst == "metric" else value * 9 / 5 + 32
    else:
        out = value * _TO_METRIC[measure] if dst == "metric" else value / _TO_METRIC[measure]
    return round(out, 1)

#: What Open-Meteo is asked for, and what each reader finds in the answer. The
#: extra fields are the ones the planning UI reads: humidity, the apparent
#: temperature, wind from, the UV index, the daylight flag, visibility, the dew
#: point and the pressure now; the UV high, the dominant wind and how much of a
#: day actually rained, the daylight duration, from the daily answer. The old
#: readers only ever used the first columns, which is why the first entries keep
#: their names.
_CURRENT = ("temperature_2m", "apparent_temperature", "relative_humidity_2m", "precipitation",
            "weather_code", "wind_speed_10m", "wind_gusts_10m", "is_day", "wind_direction_10m",
            "surface_pressure", "uv_index", "cloud_cover", "visibility", "dew_point_2m")
_HOURLY = ("temperature_2m", "precipitation_probability", "precipitation", "snowfall",
           "weather_code", "wind_speed_10m", "wind_gusts_10m", "cloud_cover", "relative_humidity_2m",
           "apparent_temperature", "wind_direction_10m", "uv_index", "is_day", "visibility", "dew_point_2m",
           "surface_pressure")
_DAILY = ("weather_code", "temperature_2m_max", "temperature_2m_min", "precipitation_sum",
          "precipitation_probability_max", "snowfall_sum", "wind_gusts_10m_max", "sunrise", "sunset",
          "cloud_cover_mean", "uv_index_max", "wind_direction_10m_dominant", "precipitation_hours",
          "daylight_duration")

#: The night a day's ``night_cloud`` describes: 9 PM that evening to 2 AM the
#: next morning, local time (the hours someone would be out under the stars).
NIGHT_HOURS = (21, 22, 23, 0, 1)

#: WMO weather interpretation codes (Open-Meteo's ``weather_code``) as a short
#: label and an icon key the clients map to their own icon set.
WMO: dict[int, tuple[str, str]] = {
    0: ("Clear", "clear"),
    1: ("Mostly clear", "clear"),
    2: ("Partly cloudy", "partly_cloudy"),
    3: ("Overcast", "cloudy"),
    45: ("Fog", "fog"),
    48: ("Freezing fog", "fog"),
    51: ("Light drizzle", "drizzle"),
    53: ("Drizzle", "drizzle"),
    55: ("Heavy drizzle", "drizzle"),
    56: ("Freezing drizzle", "sleet"),
    57: ("Freezing drizzle", "sleet"),
    61: ("Light rain", "rain"),
    63: ("Rain", "rain"),
    65: ("Heavy rain", "rain"),
    66: ("Freezing rain", "sleet"),
    67: ("Freezing rain", "sleet"),
    71: ("Light snow", "snow"),
    73: ("Snow", "snow"),
    75: ("Heavy snow", "snow"),
    77: ("Snow grains", "snow"),
    80: ("Light showers", "rain"),
    81: ("Showers", "rain"),
    82: ("Heavy showers", "rain"),
    85: ("Snow showers", "snow"),
    86: ("Heavy snow showers", "snow"),
    95: ("Thunderstorm", "storm"),
    96: ("Thunderstorm with hail", "storm"),
    99: ("Thunderstorm with hail", "storm"),
}
#: Codes that mean something is falling from the sky.
WET_CODES = frozenset(c for c, (_, icon) in WMO.items() if icon in {"drizzle", "rain", "sleet", "snow", "storm"})


def describe(code: Any) -> tuple[str, str]:
    """(label, icon) for a WMO code; unknown codes read as "Unknown"."""
    try:
        return WMO.get(int(code), ("Unknown", "cloudy"))
    except (TypeError, ValueError):
        return ("Unknown", "cloudy")


def units_for(name: str | None) -> str:
    return name if name in UNITS else "imperial"


def _num(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _epoch(local_iso: str, offset_s: int) -> float | None:
    """Open-Meteo's local wall-clock time (no offset) as epoch seconds."""
    try:
        naive = datetime.fromisoformat(str(local_iso))
    except (TypeError, ValueError):
        return None
    return naive.replace(tzinfo=timezone(timedelta(seconds=offset_s))).timestamp()


def _night_cloud(hourly: dict, day: str) -> float | None:
    """Mean cloud cover (%) over ``NIGHT_HOURS`` of the night starting on
    ``day``, from the whole hourly answer (not the 48 hours kept), or None
    when fewer than half of those hours are in the forecast."""
    try:
        evening = datetime.strptime(day, "%Y-%m-%d")
    except (TypeError, ValueError):
        return None
    wanted = set()
    for hour in NIGHT_HOURS:
        when = evening + timedelta(days=1 if hour < 12 else 0, hours=hour)
        wanted.add(when.strftime("%Y-%m-%dT%H:%M"))
    cover = hourly.get("cloud_cover") or []
    values = [v for i, t in enumerate(hourly.get("time") or [])
              if t in wanted and i < len(cover) and (v := _num(cover[i])) is not None]
    if len(values) * 2 < len(NIGHT_HOURS):
        return None
    return round(sum(values) / len(values))


# --- Moon phase (computed locally, no extra API) ----------------------------------


#: Synodic month, new moon to new moon, in days.
MOON_SYNODIC = 29.530588853
#: A known new moon: 2000-01-06 18:14 UTC (JD 2451550.1).
MOON_NEW_MOON = datetime(2000, 1, 6, 18, 14, tzinfo=UTC)
#: Phase names by quarter of the cycle (0 = new, 4 = full).
_MOON_PHASES = (
    "New Moon", "Waxing Crescent", "First Quarter", "Waxing Gibbous",
    "Full Moon", "Waning Gibbous", "Last Quarter", "Waning Crescent",
)


def _moon_day(day: Any) -> datetime:
    if isinstance(day, str):
        return datetime.strptime(day, "%Y-%m-%d")
    if isinstance(day, datetime):
        return day
    if isinstance(day, date):
        return datetime(day.year, day.month, day.day)
    return datetime(1970, 1, 1)


def moon_phase(day: Any) -> dict:
    """The moon for a forecast day: ``{"phase", "illumination", "age_days"}``.

    The standard astronomical approximation (phase = days since the known new
    moon over the 29.53-day synodic month; illumination from the cosine of that
    phase), evaluated at 12:00 UTC for the calendar date so it stays within
    ±1 day of published tables (e.g., NASA/USNO 2026: New Moon 2026-11-09
    07:02 UTC, Full Moon 2026-11-24 14:53 UTC).
    """
    d = _moon_day(day)
    ts = datetime(d.year, d.month, d.day, 12, tzinfo=UTC).timestamp()
    age = (ts - MOON_NEW_MOON.timestamp()) / 86400
    age %= MOON_SYNODIC
    frac = age / MOON_SYNODIC
    index = int(frac * 8 + 0.5) % 8
    return {
        "phase": _MOON_PHASES[index],
        "illumination": round(100 * (1 - math.cos(2 * math.pi * frac)) / 2, 1),
        "age_days": round(age, 2),
    }


# --- Planning hints (deterministic, no LLM) --------------------------------------


#: "Bring a jacket tonight" under this low; "Freeze tonight" at or below it.
JACKET_TEMP = {"imperial": 45.0, "metric": 7.0}
FREEZE_TEMP = {"imperial": 32.0, "metric": 0.0}
#: Dry, mild, calm enough and not extreme-UV hours make a good outdoor window.
MILD_TEMP = {"imperial": (45.0, 85.0), "metric": (7.0, 29.0)}
WINDY_TEMP = {"imperial": 12.0, "metric": 19.0}
UV_HIGH = 8


def _hours_of_day(forecast: dict, day: dict) -> list[dict]:
    start = day.get("ts") or 0
    end = start + 86400
    return [h for h in (forecast.get("hourly") or []) if start <= (h.get("ts") or 0) < end]


def _wet(h: dict) -> bool:
    return (h.get("precip_prob") or 0) >= 50 or (h.get("precip") or 0) > 0


def _longest_run(hours: list[dict], pred) -> list[dict]:
    """Longest contiguous run of hourly slots satisfying ``pred``."""
    best: list[dict] = []
    cur: list[dict] = []
    for h in hours:
        if pred(h):
            if cur and (h.get("ts") or 0) - (cur[-1].get("ts") or 0) > 3600:
                if len(cur) > len(best):
                    best = cur
                cur = []
            cur.append(h)
        else:
            if len(cur) > len(best):
                best = cur
            cur = []
    return cur if len(cur) > len(best) else best


def _window_label(seq: list[dict], offset: int) -> str:
    if len(seq) == 1:
        return _clock(seq[0]["ts"], offset)
    return f"{_clock(seq[0]['ts'], offset)}-{_clock(seq[-1]['ts'] + 3600, offset)}"


def _is_daytime_hour(h: dict, offset: int) -> bool:
    if h.get("is_day") is not None:
        return bool(h["is_day"])
    hour = datetime.fromtimestamp(h["ts"], timezone(timedelta(seconds=offset))).hour
    return 6 <= hour < 21


def planning_hints(forecast: dict, day_index: int = 0) -> list[str]:
    """Plain planning lines for one day of the forecast, today being day 0.

    Rain window, best outdoor window, high-UV window and the jacket/freeze
    advice, from the forecast's own numbers. No model, no network, so the same
    answer comes back every reader and the cache can hold it.
    """
    daily = forecast.get("daily") or []
    if not daily:
        return []
    day = daily[day_index] if 0 <= day_index < len(daily) else daily[0]
    if not day:
        return []
    system = units_for((forecast.get("units") or {}).get("system"))
    unit = (forecast.get("units") or {}).get("temp", "°")
    offset = int(forecast.get("utc_offset_seconds") or 0)
    hours = _hours_of_day(forecast, day)
    hints: list[str] = []

    wet = _longest_run(hours, _wet)
    if wet:
        if len(wet) == 1:
            prob = wet[0].get("precip_prob")
            tail = f" ({round(prob)}%)" if prob is not None else ""
            hints.append(f"Rain likely {_clock(wet[0]['ts'], offset)}{tail}.")
        else:
            hints.append(f"Rain likely {_window_label(wet, offset)}.")

    mild_low, mild_high = MILD_TEMP[system]
    wind_max = WINDY_TEMP[system]
    best = _longest_run(
        hours,
        lambda h: (
            not _wet(h)
            and _is_daytime_hour(h, offset)
            and (t := h.get("temp")) is not None
            and mild_low <= t <= mild_high
            and (h.get("wind") or 0) <= wind_max
            and (h.get("uv") or 0) < UV_HIGH
        ),
    )
    if len(best) >= 2:
        hints.append(f"Best outdoor window {_window_label(best, offset)}.")

    uv_hours = _longest_run(hours, lambda h: (h.get("uv") or 0) >= UV_HIGH)
    if uv_hours:
        hints.append(f"High UV {_window_label(uv_hours, offset)}.")
    elif (day.get("uv_max") or 0) >= UV_HIGH:
        hints.append(f"High UV (max {round(day['uv_max'])}).")

    low = day.get("low")
    if low is not None and low <= FREEZE_TEMP[system]:
        hints.append("Freeze tonight." if day_index == 0 else f"Freeze ({round(low)}{unit}).")
    elif low is not None and low <= JACKET_TEMP[system]:
        feels_vals = [h["feels_like"] for h in hours if h.get("feels_like") is not None]
        feels = min(feels_vals) if feels_vals else low
        if day_index == 0:
            hints.append(f"Bring a jacket tonight (feels like {round(feels)}{unit}).")
        else:
            hints.append(f"Bring a jacket (low {round(low)}{unit}).")

    return hints


def parse_forecast(raw: dict, *, units: str = "imperial", now: float | None = None,
                   name: str | None = None) -> dict:
    """Open-Meteo's answer as the forecast shape every reader uses.

    ``hourly`` starts at the current hour and runs ``HOURLY_HOURS``; each
    hour and day carries ``ts`` (epoch seconds) next to its local time, so a
    reader never has to know the offset.
    """
    offset = int(raw.get("utc_offset_seconds") or 0)
    now = now if now is not None else datetime.now(UTC).timestamp()
    cur = raw.get("current") or {}
    label, icon = describe(cur.get("weather_code"))
    current = {
        "time": cur.get("time"),
        "ts": _epoch(cur.get("time"), offset) if cur.get("time") else None,
        "temp": _num(cur.get("temperature_2m")),
        "feels_like": _num(cur.get("apparent_temperature")),
        "humidity": _num(cur.get("relative_humidity_2m")),
        "precip": _num(cur.get("precipitation")),
        "code": cur.get("weather_code"),
        "label": label,
        "icon": icon,
        "wind": _num(cur.get("wind_speed_10m")),
        "gust": _num(cur.get("wind_gusts_10m")),
        "is_day": bool(cur.get("is_day", 1)),
        # Extra fields the planning UI reads; None when Open-Meteo left them out.
        "wind_dir": _num(cur.get("wind_direction_10m")),
        "pressure": _num(cur.get("surface_pressure")),
        "uv": _num(cur.get("uv_index")),
        "cloud": _num(cur.get("cloud_cover")),
        "visibility": _num(cur.get("visibility")),
        "dew_point": _num(cur.get("dew_point_2m")),
    }

    hourly = []
    h = raw.get("hourly") or {}
    hour_start = now - (now % 3600)
    for i, t in enumerate(h.get("time") or []):
        ts = _epoch(t, offset)
        if ts is None or ts < hour_start or ts >= hour_start + HOURLY_HOURS * 3600:
            continue

        def col(key, i=i):
            values = h.get(key) or []
            return values[i] if i < len(values) else None

        hl, hi = describe(col("weather_code"))
        hourly.append({
            "time": t,
            "ts": ts,
            "temp": _num(col("temperature_2m")),
            "precip_prob": _num(col("precipitation_probability")),
            "precip": _num(col("precipitation")),
            "snow": _num(col("snowfall")),
            "code": col("weather_code"),
            "label": hl,
            "icon": hi,
            "wind": _num(col("wind_speed_10m")),
            "gust": _num(col("wind_gusts_10m")),
            "cloud": _num(col("cloud_cover")),
            "visibility": _num(col("visibility")),
            "dew_point": _num(col("dew_point_2m")),
            "surface_pressure": _num(col("surface_pressure")),
            # The extra fields the planning UI reads; None when Open-Meteo left them out.
            "feels_like": _num(col("apparent_temperature")),
            "humidity": _num(col("relative_humidity_2m")),
            "wind_dir": _num(col("wind_direction_10m")),
            "uv": _num(col("uv_index")),
            "is_day": _num(col("is_day")),
        })

    daily = []
    d = raw.get("daily") or {}
    for i, day in enumerate(d.get("time") or []):

        def dcol(key, i=i):
            values = d.get(key) or []
            return values[i] if i < len(values) else None

        dl, di = describe(dcol("weather_code"))
        # Compute moon phase for this day
        moon = moon_phase(day)
        daily.append({
            "date": day,
            "ts": _epoch(f"{day}T00:00", offset),
            "high": _num(dcol("temperature_2m_max")),
            "low": _num(dcol("temperature_2m_min")),
            "precip": _num(dcol("precipitation_sum")),
            "precip_prob": _num(dcol("precipitation_probability_max")),
            "snow": _num(dcol("snowfall_sum")),
            "gust": _num(dcol("wind_gusts_10m_max")),
            "code": dcol("weather_code"),
            "label": dl,
            "icon": di,
            "sunrise": dcol("sunrise"),
            "sunset": dcol("sunset"),
            "cloud": _num(dcol("cloud_cover_mean")),
            "night_cloud": _night_cloud(h, day),
            "moon_phase": moon["phase"],
            "moon_illumination": moon["illumination"],
            "moon_age_days": moon["age_days"],
            # The extra fields the planning UI reads; None when Open-Meteo left them out.
            "uv_max": _num(dcol("uv_index_max")),
            "wind_dir_dominant": _num(dcol("wind_direction_10m_dominant")),
            "precip_hours": _num(dcol("precipitation_hours")),
            "daylight": _num(dcol("daylight_duration")),
            "dew_point_2m_max": _num(dcol("dew_point_2m_max")),
            "surface_pressure_max": _num(dcol("surface_pressure_max")),
        })

    u = UNITS[units_for(units)]
    out = {
        "cache_version": _CACHE_VERSION,
        "source": "open-meteo",
        "location": {
            "name": name or "Home",
            "latitude": _num(raw.get("latitude")),
            "longitude": _num(raw.get("longitude")),
            "elevation": _num(raw.get("elevation")),
        },
        "timezone": raw.get("timezone"),
        "utc_offset_seconds": offset,
        "units": {"system": units_for(units), "temp": u["temp"], "wind": u["wind"], "precip": u["precip"],
                  "snow": u["snow"]},
        "current": current,
        "hourly": hourly,
        "daily": daily,
        "fetched_at": now,
    }
    for idx, day_item in enumerate(daily):
        day_item["hints"] = planning_hints(out, idx)
    out["hints"] = daily[0]["hints"] if daily else []
    return out


def request_params(lat: float, lon: float, units: str = "imperial") -> dict:
    u = UNITS[units_for(units)]
    return {
        "latitude": round(float(lat), 4),
        "longitude": round(float(lon), 4),
        "current": ",".join(_CURRENT),
        "hourly": ",".join(_HOURLY),
        "daily": ",".join(_DAILY),
        "temperature_unit": u["temperature_unit"],
        "wind_speed_unit": u["wind_speed_unit"],
        "precipitation_unit": u["precipitation_unit"],
        "timezone": "auto",
        "forecast_days": FORECAST_DAYS,
    }


async def fetch_forecast(lat: float, lon: float, *, units: str = "imperial", base_url: str | None = None,
                         name: str | None = None, client=None) -> dict:
    """Ask Open-Meteo for the forecast at ``lat``, ``lon``; raises on failure."""
    base = (base_url or DEFAULT_API_URL).rstrip("/")
    if client is None:
        from services.common.http import get_client

        client = get_client()
    async with client.get(f"{base}/v1/forecast", params=request_params(lat, lon, units), timeout=_TIMEOUT) as resp:
        if resp.status != 200:
            text = (await resp.text())[:200]
            raise RuntimeError(f"Open-Meteo answered HTTP {resp.status}: {text}")
        raw = await resp.json(content_type=None)
    if not isinstance(raw, dict) or raw.get("error"):
        raise RuntimeError(f"Open-Meteo refused the request: {(raw or {}).get('reason') if isinstance(raw, dict) else raw}")
    return parse_forecast(raw, units=units, name=name)


def degree_days(mean_temp: float | None, units: str = "imperial") -> tuple[float, float]:
    """(heating, cooling) degree days for one day's mean outdoor temperature.

    Base 65 °F, or 18 °C in metric: the usual balance point below which a
    house needs heat and above which it needs cooling.
    """
    if mean_temp is None:
        return (0.0, 0.0)
    base = 18.0 if units_for(units) == "metric" else 65.0
    return (round(max(0.0, base - mean_temp), 2), round(max(0.0, mean_temp - base), 2))


def _clock(ts: float, offset_s: int) -> str:
    t = datetime.fromtimestamp(ts, timezone(timedelta(seconds=offset_s)))
    return t.strftime("%I %p").lstrip("0") if t.minute == 0 else t.strftime("%I:%M %p").lstrip("0")


def _r(value: float | None) -> str:
    return "?" if value is None else str(round(value))


def summary_line(forecast: dict) -> str:
    """"Partly cloudy, 61°F. High 78°, low 57°. Rain likely from 3 PM (70%)." """
    if not forecast:
        return ""
    cur = forecast.get("current") or {}
    unit = (forecast.get("units") or {}).get("temp", "°")
    parts = [f"{cur.get('label') or 'Unknown'}, {_r(cur.get('temp'))}{unit}."]
    today = (forecast.get("daily") or [None])[0]
    if today:
        parts.append(f"High {_r(today.get('high'))}°, low {_r(today.get('low'))}°.")
    wet = next((h for h in (forecast.get("hourly") or [])[:12]
                if (h.get("precip_prob") or 0) >= 50 or (h.get("code") in WET_CODES and (h.get("precip") or 0) > 0)), None)
    if wet:
        when = "now" if wet["ts"] <= (forecast.get("fetched_at") or 0) else f"from {_clock(wet['ts'], forecast.get('utc_offset_seconds') or 0)}"
        what = "Snow" if wet.get("icon") == "snow" else "Rain"
        prob = f" ({_r(wet.get('precip_prob'))}%)" if wet.get("precip_prob") is not None else ""
        parts.append(f"{what} likely {when}{prob}.")
    return " ".join(parts)


def context_text(forecast: dict) -> str:
    """The forecast as compact text for the assistant's prompt."""
    if not forecast:
        return ""
    u = forecast.get("units") or {}
    t, w, p = u.get("temp", ""), u.get("wind", ""), u.get("precip", "")
    offset = forecast.get("utc_offset_seconds") or 0
    cur = forecast.get("current") or {}
    loc = (forecast.get("location") or {}).get("name") or "Home"
    lines = [
        f"Source: Open-Meteo forecast for {loc} ({forecast.get('timezone') or 'local time'}).",
        f"Now: {cur.get('label')}, {_r(cur.get('temp'))}{t} (feels like {_r(cur.get('feels_like'))}{t}), "
        f"humidity {_r(cur.get('humidity'))}%, wind {_r(cur.get('wind'))} {w} gusting {_r(cur.get('gust'))} {w}.",
    ]
    hours = forecast.get("hourly") or []
    if hours:
        lines.append("Hourly (local time):")
        for h in hours:
            line = (
                f"{h.get('time', _clock(h['ts'], offset))}: {_r(h.get('temp'))}{t}"
            )
            if h.get("feels_like") is not None:
                line += f" (feels {_r(h.get('feels_like'))}{t})"
            line += (
                f", {h.get('label') or 'Unknown'}, rain {_r(h.get('precip_prob'))}%"
            )
            if h.get("precip"):
                line += f" ({h['precip']} {p})"
            if h.get("wind") is not None:
                line += f", wind {_r(h.get('wind'))} {w}"
                if h.get("gust") is not None:
                    line += f" gust {_r(h.get('gust'))} {w}"
            lines.append(line)
    for day in forecast.get("daily") or []:
        lines.append(
            f"{day.get('date')}: {day.get('label')}, high {_r(day.get('high'))}{t}, low {_r(day.get('low'))}{t}, "
            f"rain chance {_r(day.get('precip_prob'))}%, precipitation {day.get('precip') or 0} {p}, "
            f"gusts {_r(day.get('gust'))} {w}.")
    return "\n".join(lines)


def hour_at(forecast: dict, ts: float) -> dict | None:
    """The forecast hour containing ``ts``, if the forecast reaches it."""
    for h in (forecast or {}).get("hourly") or []:
        if h["ts"] <= ts < h["ts"] + 3600:
            return h
    return None


def event_note(forecast: dict, ts: float) -> str:
    """A short weather note for something happening at ``ts`` ("" when nothing worth saying)."""
    h = hour_at(forecast, ts)
    if not h:
        return ""
    unit = ((forecast.get("units") or {}).get("temp") or "°")
    prob = h.get("precip_prob") or 0
    if h.get("icon") == "snow" and (h.get("snow") or 0) > 0:
        return f"Snow likely ({round(prob)}%), {_r(h.get('temp'))}{unit}."
    if prob >= 50 or h.get("icon") == "storm":
        return f"{'Storms' if h.get('icon') == 'storm' else 'Rain'} likely ({round(prob)}%), {_r(h.get('temp'))}{unit}."
    return ""


# --- Answering a spoken weather question ----------------------------------------------
#
# "What's the weather going to be today?" is answered from the cached forecast,
# without the language model: given the question, the model searched the web,
# read weather.com and was refused by AccuWeather while the forecast sat in its
# own context. Only plain questions about the weather here are answered; one
# about another place, or a request to do something ("remind me if it rains"),
# goes to the model as before.

_WEATHER_WORDS = re.compile(
    r"\b(weather|forecast|temperature|tempature|temperatur|chances? of (rain|snow)|"
    r"temp(?: outside)?\b|umbrella|jacket|coat|hourly|"
    r"(will|is|does|did) it (be )?(going to )?(rain|snow|storm|drizzle|hail|freeze|be (hot|cold|warm|windy|sunny|cloudy|nice|chilly))|"
    r"(going|gonna) to (rain|snow)|raining|snowing|"
    r"how (hot|cold|warm|windy|chilly) (is it|will it|was it|it is|it'?s)|"
    r"(high|low) (today|tonight|tomorrow))\b",
    re.IGNORECASE,
)
#: Asking for something to be done, not asked about: left to the model.
_NOT_A_QUESTION = re.compile(
    r"\b(remind|reminder|alert|notify|tell me when|let me know|turn|switch|set|schedule|add|create|"
    r"automation|play|open|close|lock|unlock|start|stop|thermostat|station|sensor|battery|widget|history|yesterday|last (week|month|year))\b",
    re.IGNORECASE,
)
#: "weather in Seattle", "forecast for denver": somewhere else, which the cached
#: forecast is not. Only times and near words may follow ("in the morning", "in
#: an hour", "for tomorrow", "at home"); transcripts are often lower case, so
#: capitals cannot be the test.
_ELSEWHERE = re.compile(
    r"\b(in|for|at|near|around) (?!(the|a|an|this|next|today|tonight|tomorrow|here|home|our|my|about|"
    r"morning|afternoon|evening|night|weekend|\d)\b)[a-z]",
    re.IGNORECASE,
)
_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_CLOCK_AMPM = re.compile(
    r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(a\.?m\.?|p\.?m\.?)\b", re.IGNORECASE
)
_CLOCK_AT = re.compile(r"\b(?:at|by|around)\s+(\d{1,2})(?::(\d{2}))?\b", re.IGNORECASE)
_CLOCK_COLON = re.compile(r"(?<![\d:])([01]?\d|2[0-3]):([0-5]\d)\b")
_CLOCK_PERIOD = re.compile(r"\b(?:in the|this)\s+(morning|afternoon|evening|night)\b", re.IGNORECASE)


def _parse_clock(low: str) -> dict | None:
    """Parse a clock time from a weather question.

    Explicit am/pm and 24-hour times become 0-23. A bare hour ("at 5") stays
    1-12 with ``ambiguous=True`` so the answer can choose its next occurrence.
    """
    m = _CLOCK_AMPM.search(low)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2) or 0)
        marker = m.group(3).lower()
        if not 1 <= hour <= 12 or minute > 59:
            return None
        hour = hour % 12 + (12 if marker.startswith("p") else 0)
        return {"hour": hour, "minute": minute, "ambiguous": False}

    m = _CLOCK_AT.search(low) or _CLOCK_COLON.search(low)
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2) or 0)
    if hour > 23 or minute > 59:
        return None
    period = _CLOCK_PERIOD.search(low)
    if period:
        label = period.group(1).lower()
        if label in ("afternoon", "evening", "night") and 1 <= hour <= 11:
            hour += 12
        elif label == "morning" and hour == 12:
            hour = 0
        return {"hour": hour, "minute": minute, "ambiguous": False}
    if hour > 12 or hour == 0:
        return {"hour": hour, "minute": minute, "ambiguous": False}
    return {"hour": hour, "minute": minute, "ambiguous": True}


def weather_question(query: str) -> dict | None:
    """Answer metadata for a plain weather question here, else None.

    Always carries ``when`` and ``rain``. An hour-specific question also carries
    ``hour`` (0-23), optional ``minute``, and ``ambiguous_ampm`` when a bare
    hour needs resolving to its next occurrence.
    """
    q = (query or "").strip()
    if not q or len(q) > 160 or not _WEATHER_WORDS.search(q) or _NOT_A_QUESTION.search(q) or _ELSEWHERE.search(q):
        return None
    low = q.lower()
    when = "today"
    if "tomorrow night" in low:
        when = "tomorrow night"
    elif "tonight" in low or "this evening" in low:
        when = "tonight"
    elif "tomorrow" in low:
        when = "tomorrow"
    elif "weekend" in low:
        when = "weekend"
    else:
        for day in _WEEKDAYS:
            if re.search(rf"\b{day}\b", low):
                when = day
                break
    rain = bool(re.search(r"\b(rain|raining|snow|snowing|storm|drizzle|umbrella|wet|precipitation)\b", low))
    asked = {"when": when, "rain": rain}
    clock = _parse_clock(low)
    if clock:
        asked["hour"] = clock["hour"]
        if clock["minute"]:
            asked["minute"] = clock["minute"]
        if clock["ambiguous"]:
            asked["ambiguous_ampm"] = True
    return asked


def _day_sentence(day: dict, unit: str, name: str) -> str:
    prob = day.get("precip_prob")
    rain = f", {_r(prob)}% chance of rain" if prob is not None else ""
    return f"{name}: {(day.get('label') or 'Unknown').lower()}, high {_r(day.get('high'))}{unit}, low {_r(day.get('low'))}{unit}{rain}."


def _night(forecast: dict, start_ts: float) -> dict | None:
    """6 PM to 6 AM from ``start_ts`` (that evening's 6 PM): the low, the wettest hour and the sky."""
    hours = [h for h in forecast.get("hourly") or [] if start_ts <= (h.get("ts") or 0) < start_ts + 12 * 3600]
    if not hours:
        return None
    temps = [h["temp"] for h in hours if h.get("temp") is not None]
    probs = [h["precip_prob"] for h in hours if h.get("precip_prob") is not None]
    labels = [h.get("label") for h in hours if h.get("label")]
    return {
        "low": min(temps) if temps else None,
        "precip_prob": max(probs) if probs else None,
        "label": max(set(labels), key=labels.count) if labels else "Unknown",
    }


def _answer_weather_hour(
    forecast: dict,
    asked: dict,
    query: str,
    now: float,
    offset: int,
    tz: timezone,
    today,
    unit: str,
) -> str:
    """Answer a question about one specific local wall-clock hour."""
    when = asked["when"]
    if when in ("today", "tonight"):
        base_day = today
        day_offset = 0
    elif when in ("tomorrow", "tomorrow night"):
        base_day = today + timedelta(days=1)
        day_offset = 1
    elif when == "weekend":
        base_day = today + timedelta(days=(5 - today.weekday()) % 7)
        day_offset = (base_day - today).days
    else:
        day_offset = (_WEEKDAYS.index(when) - today.weekday()) % 7
        base_day = today + timedelta(days=day_offset)
    minute = int(asked.get("minute") or 0)
    raw_hour = int(asked["hour"])

    def at(day, hour: int):
        return datetime(day.year, day.month, day.day, hour, minute, tzinfo=tz)

    if asked.get("ambiguous_ampm"):
        candidates = []
        for h in sorted({raw_hour % 12, (raw_hour % 12) + 12}):
            candidates.append(at(base_day, h))
            candidates.append(at(base_day + timedelta(days=1), h))
        upcoming = [dt for dt in candidates if dt.timestamp() >= now - 1800]
        if not upcoming:
            return ""
        target = min(upcoming, key=lambda dt: dt.timestamp())
    else:
        target = at(base_day, raw_hour)
        if target.timestamp() < now - 1800 and day_offset == 0 and when in ("today", "tonight"):
            target = at(base_day + timedelta(days=1), raw_hour)

    target_date = target.date()
    target_hour = target.hour
    slot = None
    for h in forecast.get("hourly") or []:
        local = datetime.fromtimestamp(h["ts"], tz)
        if local.date() == target_date and local.hour == target_hour:
            slot = h
            break
    if not slot:
        return ""

    if target_date == today:
        prefix = "At"
    elif target_date == today + timedelta(days=1):
        prefix = "Tomorrow at"
    else:
        prefix = target_date.strftime("%A") + " at"
    clock = _clock(slot["ts"], offset)
    temp = slot.get("temp")
    feels = slot.get("feels_like")
    prob = slot.get("precip_prob")
    label = (slot.get("label") or "").strip().lower()
    low = query.lower()
    wet_word = "snow" if re.search(r"\b(snow|snowing)\b", low) else "rain"

    if asked.get("rain"):
        if prob is not None:
            core = f"{prefix} {clock} the chance of {wet_word} is {_r(prob)}%"
        elif temp is not None:
            core = f"{prefix} {clock} it will be {_r(temp)}{unit}"
        else:
            return ""
        if temp is not None and prob is not None:
            core += f", with a temperature of {_r(temp)}{unit}"
    else:
        if temp is None:
            return ""
        core = f"{prefix} {clock} it will be {_r(temp)}{unit}"
        if feels is not None and abs(float(feels) - float(temp)) >= 2:
            core += f" (feels like {_r(feels)}{unit})"
        if label and label != "unknown":
            core += f", {label}"
        if prob is not None:
            pct = round(float(prob))
            article = "an" if (pct in (8, 11, 18) or 80 <= pct <= 89) else "a"
            core += f", with {article} {_r(prob)}% chance of {wet_word}"

    extras: list[str] = []
    if re.search(r"\b(wind|windy|gust|gusts)\b", low) and slot.get("wind") is not None:
        wind_unit = (forecast.get("units") or {}).get("wind", "")
        extra = f"wind {_r(slot.get('wind'))} {wind_unit}".strip()
        if slot.get("gust") is not None:
            extra += f" gusting {_r(slot.get('gust'))} {wind_unit}".rstrip()
        extras.append(extra)
    if "humidity" in low and slot.get("humidity") is not None:
        extras.append(f"humidity {_r(slot.get('humidity'))}%")
    if re.search(r"\b(uv|ultraviolet)\b", low) and slot.get("uv") is not None:
        extras.append(f"UV index {_r(slot.get('uv'))}")
    if extras:
        core += ", " + ", ".join(extras)
    if asked.get("rain") and label and label != "unknown" and label not in ("rain", "snow", "storm", "drizzle"):
        core += f", and it will be {label}"
    return core + "."


def answer_weather(forecast: dict, query: str, now: float | None = None) -> str:
    """A spoken answer from the forecast, or "" when the question is not one it can
    answer (see ``weather_question``) or the day is past the forecast."""
    asked = weather_question(query)
    if not asked or not forecast:
        return ""
    now = now if now is not None else datetime.now(UTC).timestamp()
    offset = int(forecast.get("utc_offset_seconds") or 0)
    tz = timezone(timedelta(seconds=offset))
    today = datetime.fromtimestamp(now, tz).date()
    unit = (forecast.get("units") or {}).get("temp", "°")
    daily = {d.get("date"): d for d in forecast.get("daily") or [] if d.get("date")}

    def day_at(n: int) -> dict | None:
        return daily.get((today + timedelta(days=n)).isoformat())

    def evening(n: int) -> float:
        d = today + timedelta(days=n)
        return datetime(d.year, d.month, d.day, 18, tzinfo=tz).timestamp()

    if "hour" in asked:
        return _answer_weather_hour(forecast, asked, query, now, offset, tz, today, unit)

    when = asked["when"]
    parts: list[str] = []
    if when in ("tonight", "tomorrow night"):
        night = _night(forecast, evening(0 if when == "tonight" else 1))
        if not night:
            return ""
        name = "Tonight" if when == "tonight" else "Tomorrow night"
        prob = night["precip_prob"]
        rain = f", {_r(prob)}% chance of rain" if prob is not None else ""
        parts.append(f"{name}: {night['label'].lower()}, down to {_r(night['low'])}{unit}{rain}.")
        chance = prob
    elif when == "weekend":
        ahead = (5 - today.weekday()) % 7  # Saturday
        days = [(ahead + i, day_at(ahead + i)) for i in (0, 1)] if today.weekday() < 5 else \
            [(0, day_at(0)), (1, day_at(1))] if today.weekday() == 5 else [(0, day_at(0))]
        found = [(n, d) for n, d in days if d]
        if not found:
            return ""
        for n, d in found:
            parts.append(_day_sentence(d, unit, (today + timedelta(days=n)).strftime("%A")))
        chance = max((d.get("precip_prob") or 0) for _, d in found)
    else:
        if when == "today":
            n = 0
        elif when == "tomorrow":
            n = 1
        else:
            n = (_WEEKDAYS.index(when) - today.weekday()) % 7
        day = day_at(n)
        if not day:
            return ""
        if n == 0:
            cur = forecast.get("current") or {}
            if cur.get("temp") is not None:
                parts.append(f"Right now it's {(cur.get('label') or 'unknown').lower()} and {_r(cur.get('temp'))}{unit}.")
            name = "Today"
        elif n == 1:
            name = "Tomorrow"
        else:
            name = (today + timedelta(days=n)).strftime("%A")
        parts.append(_day_sentence(day, unit, name))
        chance = day.get("precip_prob")
        if n == 0:
            wet = next((h for h in (forecast.get("hourly") or [])[:18]
                        if (h.get("precip_prob") or 0) >= 50 and (h.get("ts") or 0) >= now - 3600), None)
            if wet:
                parts.append(f"Rain is likely from {_clock(wet['ts'], offset)}.")
    if asked["rain"] and chance is not None:
        verdict = "likely" if chance >= 50 else "possible" if chance >= 25 else "unlikely"
        parts.insert(0, f"Rain is {verdict}.")
    return " ".join(parts)
