"""Household weather: the forecast, weather reminders and weather-vs-energy.

The forecast comes from Open-Meteo (``services/common/weather.py``); this
module decides *where* (the home hub's Home, ``zone.home``, which an admin
moves on Devices > Rooms & places; the ``weather_location`` setting only on a
setup with no home hub), caches it in Redis, and runs one loop every
15 minutes that does three things:

1. **Refreshes the home forecast** (``weather:forecast:*``, fresh for 15 min,
   kept 6 h so the dashboard still has something while Open-Meteo is away).
2. **Weather reminders.** The ``weather_reminders`` setting (Admin > Users >
   Weather reminders) is a JSON list of rules such as

       {"id": "hay", "kind": "rain", "title": "Cover the hay",
        "note": "Tarp is in the barn.", "people": ["alex"],
        "hours": 12, "threshold": 60,
        "location": {"name": "Barn", "latitude": 36.0, "longitude": -86.8}}

   ``kind`` is rain, snow, freeze, heat or wind (see ``KINDS``); ``people``
   empty means everyone; ``hours`` is how far ahead to look; ``threshold`` is
   in the household's units; ``location`` empty means home. A rule sends one
   ``weather`` notice per *episode*: rain that keeps showing up in the window,
   or comes back within ``gap_h`` hours of the last wet hour, is the same rain
   and is not announced twice (state in Redis ``weather:rule_state``).
   A rule may also run ``actions`` (a Home Assistant service, or a call to
   another service) and may be action-only (``"notify": false``).
3. **Weather against everything else.** Each pass records the observed
   weather and every tracked metric (energy, heating and cooling hours, any
   Home Assistant sensor in ``weather_metrics``, and whatever other services
   push) in the day's store, so any metric can be analysed against the
   weather (``weather_metrics.py``).
4. **Events.** ``forecast.updated``, ``condition.changed``, ``alert.started``
   and ``day.completed`` go to the ``weather:events`` stream and to the
   ``weather_hooks`` that ask for them (``weather_bus.py``).
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import aiohttp
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from services.common import notice_links
from services.common import weather as wx
from services.execution import weather_metrics as metrics
from services.execution.weather_bus import parse_actions

log = logging.getLogger("execution.weather")

INTERVAL_S = 15 * 60
#: First pass this long after start, so a restart loop does not hammer Open-Meteo.
FIRST_PASS_S = 60
#: A cached forecast younger than this is used as is.
FRESH_S = 15 * 60
#: A cached forecast is kept this long as a fallback while Open-Meteo is away.
STALE_KEEP_S = 6 * 3600
#: Settings are re-read this often, so an admin's edit applies without a restart.
SETTINGS_TTL_S = 60

SETTING_RULES = "weather_reminders"
SETTING_LOCATION = "weather_location"
SETTING_UNITS = "weather_units"
SETTING_API_URL = "weather_api_url"
SETTING_METRICS = "weather_metrics"
SETTING_HOOKS = "weather_hooks"

_RULE_STATE = "weather:rule_state"
_LAST_FORECAST = "weather:published:forecast"
_LAST_CONDITION = "weather:published:condition"
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")

#: Each kind: how far ahead it looks by default, its threshold in each unit
#: system, what the threshold means, and how many dry hours separate two
#: episodes.
KINDS: dict[str, dict[str, Any]] = {
    "rain": {"title": "Rain on the way", "hours": 12, "gap_h": 6,
             "threshold": {"imperial": 60, "metric": 60}, "unit": "%"},
    "snow": {"title": "Snow on the way", "hours": 24, "gap_h": 12,
             "threshold": {"imperial": 0.5, "metric": 1.0}, "unit": "snow"},
    "freeze": {"title": "Freeze coming", "hours": 24, "gap_h": 12,
               "threshold": {"imperial": 32, "metric": 0}, "unit": "temp"},
    "heat": {"title": "Heat coming", "hours": 24, "gap_h": 12,
             "threshold": {"imperial": 95, "metric": 35}, "unit": "temp"},
    "wind": {"title": "High winds coming", "hours": 12, "gap_h": 6,
             "threshold": {"imperial": 40, "metric": 65}, "unit": "wind"},
    # The built-in event kinds (``EVENT_KINDS``): a rule may watch any of them
    # with its own message, recipients and actions. The thresholds match the
    # built-in detection, so a rule fires on the same spells the notices do.
    "thunderstorm": {"title": "Thunderstorms", "hours": 12, "gap_h": 3,
                     "threshold": {"imperial": 1, "metric": 1}, "unit": "count"},
    "heavy_rain": {"title": "Heavy rain", "hours": 12, "gap_h": 6,
                   "threshold": {"imperial": 0.2, "metric": 5.0}, "unit": "rate"},
    "freezing_rain": {"title": "Freezing rain", "hours": 12, "gap_h": 6,
                      "threshold": {"imperial": 0.1, "metric": 2.5}, "unit": "amount"},
    "cold": {"title": "Extreme cold", "hours": 24, "gap_h": 12,
             "threshold": {"imperial": 10, "metric": -12}, "unit": "temp"},
    "temperature_drop": {"title": "Turning much colder", "hours": 24, "gap_h": 6,
                         "threshold": {"imperial": 20, "metric": 11}, "unit": "drop"},
    # Combined: any weather event through ``conditions`` (all of / any of),
    # e.g. gusts 30 mph and a 60% rain chance. It needs conditions to fire.
    "combined": {"title": "Weather conditions", "hours": 12, "gap_h": 6,
                 "threshold": {"imperial": 0, "metric": 0}, "unit": "count"},
    # Official NWS warnings (US). Filter by event type and/or minimum severity;
    # with no filter it fires on any Moderate-or-higher warning.
    "warning": {"title": "Weather warning", "hours": 24, "gap_h": 0,
                "threshold": {"imperial": 2, "metric": 2}, "unit": "severity"},
}

#: A combined condition reads one forecast field on an hour. The first name of
#: each group is the canonical one the admin screen writes.
CONDITION_FIELDS: dict[str, str] = {
    "temp": "temp", "temperature": "temp",
    "gust": "gust", "gusts": "gust", "wind": "gust", "wind_gusts": "gust",
    "chance": "precip_prob", "precip_prob": "precip_prob", "rain_chance": "precip_prob",
    "precip": "precip", "rain": "precip", "amount": "precip",
    "snow": "snow", "code": "code", "uv": "uv", "humidity": "humidity", "cloud": "cloud",
}
#: A condition may test a weather fact that has no number: is it a storm?
CONDITION_FLAGS: tuple[str, ...] = ("thunderstorm", "raining", "snowing", "windy", "freezing")
CONDITION_OPS: tuple[str, ...] = (">=", "<=", "==", "!=", ">", "<", "is", "is_not")
#: Recipient roles a rule may name instead of people (docs/WEATHER.md).
RECIPIENT_ROLES: tuple[str, ...] = ("parents", "adults", "everyone", "kids")


def _flags(hour: dict, system: str) -> dict[str, bool]:
    """The weather facts a condition may name, for one forecast hour."""
    code = hour.get("code")
    temp = hour.get("temp")
    freezing_point = 32 if system == "imperial" else 0
    return {
        "thunderstorm": code in _STORM_CODES or hour.get("icon") == "storm",
        "raining": (hour.get("precip") or 0) > 0 or (hour.get("precip_prob") or 0) >= 50,
        "snowing": (hour.get("snow") or 0) > 0 or hour.get("icon") == "snow",
        "windy": (hour.get("gust") or 0) >= _EVENT_GUST[system],
        "freezing": temp is not None and temp <= freezing_point,
    }


def parse_conditions(raw: Any) -> dict | None:
    """A rule's ``conditions`` as ``{"match": "all"|"any", "items": [...]}``.

    ``raw`` is ``{"match": "all", "items": [{"field": "gust", "op": ">=", "value": 30}]}``,
    or a bare list (``all`` of them). Malformed items are dropped.
    """
    if isinstance(raw, list):
        match, items = "all", raw
    elif isinstance(raw, dict):
        match = "any" if str(raw.get("match") or "").strip().lower() == "any" else "all"
        items = raw.get("items")
    else:
        return None
    out = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        field = str(item.get("field") or "").strip().lower()
        op = str(item.get("op") or "").strip()
        if field not in CONDITION_FIELDS and field not in CONDITION_FLAGS:
            continue
        if op not in CONDITION_OPS:
            continue
        value = item.get("value")
        if field in CONDITION_FLAGS:
            if op not in ("is", "is_not", "==", "!="):
                continue
            value = bool(value)
        else:
            try:
                value = float(value)
            except (TypeError, ValueError):
                continue
        out.append({"field": field, "op": op, "value": value})
    if not out:
        return None
    return {"match": match, "items": out}


def conditions_match(conditions: dict | None, hour: dict, system: str) -> bool:
    """Whether one forecast hour meets a parsed ``conditions``."""
    if not conditions or not conditions.get("items"):
        return False
    checks = [_condition_match(item, hour, system) for item in conditions["items"]]
    return any(checks) if conditions.get("match") == "any" else all(checks)


def _condition_match(item: dict, hour: dict, system: str) -> bool:
    field, op, want = item["field"], item["op"], item["value"]
    if field in CONDITION_FLAGS:
        got = _flags(hour, system)[field]
        return got if op in ("is", "==") else not got
    actual = hour.get(CONDITION_FIELDS[field])
    if actual is None:
        return False
    try:
        actual = float(actual)
    except (TypeError, ValueError):
        return False
    want = float(want)
    return {">=": actual >= want, "<=": actual <= want, ">": actual > want, "<": actual < want,
            "==": actual == want, "!=": actual != want}.get(op, False)
#: Measurable rain in an hour counts as wet even when the probability is low.
_WET_AMOUNT = {"imperial": 0.04, "metric": 1.0}
MAX_HOURS = wx.HOURLY_HOURS

#: Built-in events, detected from the forecast already fetched. Each is a
#: separate notice per spell, with the same shift and all-clear rules.
EVENT_KINDS: dict[str, dict[str, Any]] = {
    "thunderstorm": {"label": "Thunderstorms", "priority": 3, "gap_h": 3},
    "heavy_rain": {"label": "Heavy rain", "priority": 3, "gap_h": 6},
    "snow": {"label": "Snow", "priority": 3, "gap_h": 12},
    "freezing_rain": {"label": "Freezing rain", "priority": 3, "gap_h": 6},
    "wind": {"label": "High winds", "priority": 4, "gap_h": 6},
    "heat": {"label": "Extreme heat", "priority": 4, "gap_h": 12},
    "cold": {"label": "Extreme cold", "priority": 4, "gap_h": 12},
    "temperature_drop": {"label": "A big temperature drop", "priority": 4, "gap_h": 6},
}
#: The event thresholds, in each unit system. Rain is an hourly rate and a
#: daily total; snow is the total in a spell; the drop is over six hours.
_EVENT_RAIN_RATE = {"imperial": 0.2, "metric": 5.0}
_EVENT_RAIN_TOTAL = {"imperial": 1.0, "metric": 25.0}
_EVENT_SNOW_TOTAL = {"imperial": 0.5, "metric": 1.0}
_EVENT_GUST = {"imperial": 40.0, "metric": 65.0}
_EVENT_HEAT = {"imperial": 95.0, "metric": 35.0}
_EVENT_COLD = {"imperial": 10.0, "metric": -12.0}
_EVENT_DROP = {"imperial": 20.0, "metric": 11.0}
_STORM_CODES = frozenset({95, 96, 99})
_FREEZING_CODES = frozenset({56, 57, 66, 67})

_EVENT_STATE = "weather:event_state"
_ALERT_STATE = "weather:alert_state"
_OUTLOOK_SENT = "weather:outlook_sent"
#: How far ahead built-in events look, and how much a spell may move before a
#: changed notice goes out instead of staying quiet.
EVENT_HOURS = 24
EVENT_SHIFT_S = 2 * 3600

#: Active weather alerts from the US National Weather Service. A provider seam
#: keeps a second source (MeteoAlarm, say) a small addition later.
NWS_ALERTS_URL = "https://api.weather.gov/alerts/active"
NWS_HEADERS = {
    "User-Agent": "JarvisWeather/1.0 (household weather notices; contact: weather@localhost)",
    "Accept": "application/geo+json",
}
_SEVERITY_RANK = {"Unknown": 0, "Minor": 1, "Moderate": 2, "Severe": 3, "Extreme": 4}
_SEVERITY_PRIORITY = {"Extreme": 5, "Severe": 4, "Moderate": 3, "Minor": 2, "Unknown": 2}


# --------------------------------------------------------------------------
# Settings
# --------------------------------------------------------------------------

_settings_cache: tuple[float, dict] = (0.0, {})


async def _read_setting(key: str) -> str | None:
    from services.common.http import get_client
    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET

    async with get_client().get(
        f"{IDENTITY_SVC_URL.rstrip('/')}/api/settings/{key}", headers={"X-Internal-Secret": INTERNAL_SECRET},
        timeout=aiohttp.ClientTimeout(total=5),
    ) as resp:
        if resp.status == 404:
            return None
        resp.raise_for_status()
        return (await resp.json(content_type=None) or {}).get("value")


async def settings() -> dict:
    """The weather settings, re-read at most once a minute."""
    global _settings_cache
    if time.time() - _settings_cache[0] < SETTINGS_TTL_S:
        return _settings_cache[1]
    out = dict(_settings_cache[1])
    keys = (SETTING_RULES, SETTING_LOCATION, SETTING_UNITS, SETTING_API_URL, SETTING_METRICS, SETTING_HOOKS)
    # Side by side, so a slow identity costs one timeout, not six. (Not the
    # bulk /api/settings: it carries every telemetry history row too.)
    got = await asyncio.gather(*(_read_setting(k) for k in keys), return_exceptions=True)
    for key, value in zip(keys, got, strict=True):
        if isinstance(value, BaseException):  # identity briefly away: keep what we had
            log.warning(f"[weather] could not read {key}: {type(value).__name__}: {value}")
        else:
            out[key] = value
    _settings_cache = (time.time(), out)
    return out


def units_of(cfg: dict) -> str:
    return wx.units_for(str(cfg.get(SETTING_UNITS) or "").strip().lower())


def parse_location(raw: Any) -> dict | None:
    """``{"name", "latitude", "longitude"}`` from JSON text or a dict, else None."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else None
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    try:
        lat, lon = float(raw.get("latitude")), float(raw.get("longitude"))
    except (TypeError, ValueError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    name = str(raw.get("name") or "").strip()[:60] or None
    return {"name": name, "latitude": lat, "longitude": lon}


def _rule_id(item: dict) -> str:
    raw = str(item.get("id") or "").strip().lower()
    if _ID.match(raw):
        return raw
    seed = f"{item.get('kind')}:{item.get('title')}:{item.get('location')}"
    return hashlib.sha1(seed.encode()).hexdigest()[:12]


def _clean_names(raw: Any) -> list[str]:
    return sorted({str(p).strip().lower() for p in (raw if isinstance(raw, list) else []) if str(p).strip()})


#: How a recipient role expands, once Identity has told us each person's role.
ROLE_MATCH = {
    "parents": lambda person: bool(person.get("is_admin")) or person.get("family_role") in ("father", "mother"),
    "adults": lambda person: not person.get("is_minor"),
    "kids": lambda person: bool(person.get("is_minor")),
    "everyone": lambda person: True,
}


def parse_recipients(item: dict) -> dict:
    """``{"people": [...], "roles": [...]}`` for a rule.

    The older top-level ``people`` list still names people; ``recipients`` adds
    roles (parents, adults, everyone, kids) next to names.
    """
    raw = item.get("recipients")
    people = _clean_names(item.get("people"))
    roles = [r for r in _clean_names(item.get("roles")) if r in ROLE_MATCH]
    if isinstance(raw, dict):
        people = _clean_names([*people, *(raw.get("people") or [])])
        roles = sorted(set(roles + [r for r in _clean_names(raw.get("roles")) if r in ROLE_MATCH]))
    elif isinstance(raw, list):
        for value in raw:
            name = str(value or "").strip().lower()
            if name in ROLE_MATCH:
                roles.append(name)
            elif name:
                people.append(name)
        people = sorted(set(people))
        roles = sorted(set(roles))
    return {"people": people, "roles": roles}


def parse_rules(raw: str | None, units: str = "imperial") -> list[dict]:
    """The setting as clean rules; malformed ones are dropped and logged."""
    try:
        data = json.loads(raw or "[]")
    except ValueError:
        log.warning(f"[weather] {SETTING_RULES} is not valid JSON; no weather reminders")
        return []
    out, seen = [], set()
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict) or item.get("kind") not in KINDS:
            log.warning(f"[weather] ignoring reminder {item!r}")
            continue
        kind = KINDS[item["kind"]]
        rid = _rule_id(item)
        if rid in seen:
            continue
        seen.add(rid)
        try:
            hours = int(item.get("hours") or kind["hours"])
        except (TypeError, ValueError):
            hours = kind["hours"]
        try:
            threshold = float(item["threshold"]) if item.get("threshold") not in (None, "") else None
        except (TypeError, ValueError):
            threshold = None
        if threshold is not None and item.get("units") in wx.UNITS:
            # Set in other units than the household's now: compare like with like.
            measure = kind["unit"]
            if measure in ("drop", "severity", "count"):
                if measure == "drop":
                    src, dst = wx.units_for(item["units"]), wx.units_for(units)
                    if src != dst:
                        threshold = round(threshold * (5 / 9 if dst == "metric" else 9 / 5), 1)
            elif measure in ("rate", "amount"):
                threshold = wx.convert("precip", threshold, item["units"], units)
            else:
                threshold = wx.convert(measure, threshold, item["units"], units)
        try:
            lead_h = int(item["lead_time"]) if item.get("lead_time") not in (None, "") else None
        except (TypeError, ValueError):
            lead_h = None
        recipients = parse_recipients(item)
        followup = item.get("followup")
        if isinstance(followup, dict):
            try:
                follow_h = float(followup.get("hours") or 3)
            except (TypeError, ValueError):
                follow_h = 3.0
            followup = {"hours": max(0.25, min(follow_h, 72)),
                        "title": str(followup.get("title") or "").strip()[:80],
                        "note": str(followup.get("note") or "").strip()[:200]}
        else:
            followup = None
        try:
            priority = int(item["priority"]) if item.get("priority") not in (None, "") else None
        except (TypeError, ValueError):
            priority = None
        warning_event = str(item.get("warning_event") or item.get("event_type") or "").strip()[:120]
        warning_severity = str(item.get("warning_severity") or item.get("min_severity") or "").strip().title()
        if warning_severity and warning_severity not in _SEVERITY_RANK:
            warning_severity = ""
        out.append({
            "id": rid,
            "kind": item["kind"],
            "title": str(item.get("title") or "").strip()[:80] or kind["title"],
            "note": str(item.get("note") or "").strip()[:200],
            "people": recipients["people"],
            "roles": recipients["roles"],
            "recipients": recipients,
            "hours": max(1, min(hours, MAX_HOURS)),
            "threshold": threshold if threshold is not None else kind["threshold"][wx.units_for(units)],
            "location": parse_location(item.get("location")),
            "enabled": item.get("enabled", True) is not False,
            "notify": item.get("notify", True) is not False,
            "actions": parse_actions(item.get("actions")),
            "conditions": parse_conditions(item.get("conditions")),
            "lead_time": None if lead_h is None else max(0, min(lead_h, MAX_HOURS)),
            "when_started": item.get("when_started") is True or item.get("when") == "start",
            "priority": None if priority is None else max(1, min(priority, 5)),
            "quiet_hours": item.get("quiet_hours") is True,
            "acknowledge": item.get("acknowledge") is True,
            "followup": followup,
            "warning_event": warning_event,
            "warning_severity": warning_severity,
        })
    return out


# --------------------------------------------------------------------------
# Location and forecast
# --------------------------------------------------------------------------

_home_cache: tuple[float, dict | None] = (0.0, None)
#: How long Home's location is reused; moving Home shows in the forecast within this.
HOME_TTL_S = 300


async def home_location(cfg: dict | None = None) -> dict | None:
    """Where the household is: the home hub's Home (``zone.home``), the one home location.

    The ``weather_location`` setting is only for a setup with no home hub at all; with a hub it is not
    a second home (moving Home on Devices > Rooms & places moves the forecast too).
    """
    global _home_cache
    cfg = cfg if cfg is not None else await settings()
    from services import config

    if not config.any_home_hub():
        chosen = parse_location(cfg.get(SETTING_LOCATION))
        return {**chosen, "name": chosen["name"] or "Home"} if chosen else None
    if time.time() - _home_cache[0] < HOME_TTL_S and _home_cache[1]:
        return _home_cache[1]
    from services.execution import ha_client, hardware_router
    from services.execution.main import resolve_first_user

    hub_url, hub_token = hardware_router.hub_pair(await resolve_first_user() or {})
    if not hub_url or not hub_token:
        log.warning("[weather] no weather_location set and %s", hardware_router.NO_HUB_MESSAGE)
        return _home_cache[1]
    state = await ha_client.get_state(hub_url, hub_token, "zone.home", account="system account")
    attrs = (state or {}).get("attributes") or {}
    loc = parse_location({"name": attrs.get("friendly_name") or "Home", "latitude": attrs.get("latitude"),
                          "longitude": attrs.get("longitude")})
    if loc:
        _home_cache = (time.time(), loc)
    return loc or _home_cache[1]


_redis = None


async def _r():
    global _redis
    if _redis is None:
        import redis.asyncio as aioredis

        from services.config import REDIS_URL

        _redis = aioredis.from_url(REDIS_URL, decode_responses=True)
    return _redis


def _forecast_key(loc: dict, units: str) -> str:
    return f"weather:forecast:v{wx._CACHE_VERSION}:{loc['latitude']:.3f},{loc['longitude']:.3f}:{units}"


def _needs_city_name(name: str | None) -> bool:
    """True when the location name is generic and should be replaced with an actual city."""
    if not name:
        return True
    return str(name).strip().lower() in ("", "where you are")


async def _city_name_for(lat: float, lon: float) -> str | None:
    """Resolve a city name for coordinates via the geo service."""
    from services.common.http import get_client
    from services.config import GEO_SVC_URL, INTERNAL_SECRET

    rlat = round(lat, 2)
    rlon = round(lon, 2)
    try:
        async with get_client().get(
            f"{GEO_SVC_URL.rstrip('/')}/city-name",
            params={"lat": rlat, "lon": rlon},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=3),
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json(content_type=None)
            name = (data or {}).get("name")
            if isinstance(name, str):
                name = name.strip()
                if name:
                    return name
    except Exception as e:
        log.debug(f"[weather] geo city-name lookup failed: {type(e).__name__}: {e}")
    return None


async def forecast_for(loc: dict, cfg: dict | None = None, *, max_age_s: float = FRESH_S,
                       units: str | None = None) -> dict | None:
    """The forecast at ``loc``: from the cache when fresh, else from Open-Meteo.

    When Open-Meteo fails the last cached forecast (up to 6 h old) comes back
    marked ``stale``; None only when there has never been one.
    """
    if _needs_city_name(loc.get("name")):
        city = await _city_name_for(loc["latitude"], loc["longitude"])
        if city:
            loc = {**loc, "name": city}
    cfg = cfg if cfg is not None else await settings()
    units = wx.units_for(units) if units else units_of(cfg)
    key = _forecast_key(loc, units)
    r = await _r()
    cached = None
    try:
        text = await r.get(key)
        cached = json.loads(text) if text else None
    except Exception as e:
        log.warning(f"[weather] cache read failed: {type(e).__name__}: {e}")
    if cached and cached.get("cache_version") == wx._CACHE_VERSION and time.time() - float(cached.get("fetched_at") or 0) < max_age_s:
        cached["location"]["name"] = loc.get("name") or cached["location"].get("name")
        return cached
    try:
        fresh = await wx.fetch_forecast(loc["latitude"], loc["longitude"], units=units,
                                        base_url=(cfg.get(SETTING_API_URL) or "").strip() or None,
                                        name=loc.get("name"))
    except Exception as e:
        log.warning(f"[weather] Open-Meteo failed for {loc.get('name') or 'a location'}: {type(e).__name__}: {e}")
        if cached:
            cached["stale"] = True
            cached["location"]["name"] = loc.get("name") or cached["location"].get("name")
            return cached
        return None
    try:
        await r.set(key, json.dumps(fresh), ex=STALE_KEEP_S)
    except Exception as e:
        log.warning(f"[weather] cache write failed: {type(e).__name__}: {e}")
    return fresh


async def home_forecast(*, max_age_s: float = FRESH_S) -> dict | None:
    cfg = await settings()
    loc = await home_location(cfg)
    if not loc:
        return None
    return await forecast_for(loc, cfg, max_age_s=max_age_s)


async def person_prefs(user: str) -> dict:
    """A person's own weather place and units (Settings > Weather); {} on any failure."""
    from services.common.http import get_client
    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET

    try:
        async with get_client().get(
            f"{IDENTITY_SVC_URL.rstrip('/')}/api/internal/weather/prefs", params={"username": user},
            headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=5),
        ) as resp:
            if resp.status == 200:
                return await resp.json(content_type=None) or {}
    except Exception as e:
        log.info(f"[weather] no weather prefs for {user}: {type(e).__name__}: {e}")
    return {}


async def own_forecast(user: str, cfg: dict | None = None, *,
                       max_age_s: float = FRESH_S) -> tuple[dict | None, bool]:
    """(forecast, is_their_own_place) for ``user``'s own place and units.

    (None, False) when they keep the household default or their place cannot
    be forecast; the caller then uses the household's. The one rule for "a
    person's forecast": the app (``/weather/forecast?user=``) and calendar
    reminder notes both come here, so they always agree.
    """
    prefs = await person_prefs(user)
    loc = parse_location(prefs.get("location"))
    units = prefs.get("units") if prefs.get("units") in wx.UNITS else None
    if not (loc or units):
        return None, False
    cfg = cfg if cfg is not None else await settings()
    target = loc or await home_location(cfg)
    if not target:
        return None, False
    fc = await forecast_for(target, cfg, max_age_s=max_age_s, units=units)
    return fc, bool(fc and loc)



# --------------------------------------------------------------------------
# Reminder rules
# --------------------------------------------------------------------------


def _clock(ts: float, offset_s: int, now: float) -> str:
    tz = timezone(timedelta(seconds=offset_s))
    t, today = datetime.fromtimestamp(ts, tz), datetime.fromtimestamp(now, tz).date()
    hour = t.strftime("%I %p").lstrip("0")
    if t.date() == today:
        return hour
    if t.date() == today + timedelta(days=1):
        return f"{hour} tomorrow"
    return f"{hour} {t.strftime('%a')}"


def _hits(rule: dict, forecast: dict, now: float) -> list[dict]:
    """Forecast hours inside the rule's window that meet its condition."""
    system = wx.units_for(str((forecast.get("units") or {}).get("system") or "imperial"))
    thr = rule["threshold"]
    kind = rule["kind"]
    hour_start = now - (now % 3600)
    window = [h for h in forecast.get("hourly") or [] if hour_start <= h["ts"] < now + rule["hours"] * 3600]
    if kind == "rain":
        wet = _WET_AMOUNT[system]
        hits = [h for h in window
                if (h.get("precip_prob") or 0) >= thr or ((h.get("precip") or 0) >= wet and h.get("icon") != "snow")]
    elif kind == "snow":
        total = sum(h.get("snow") or 0 for h in window)
        hits = [h for h in window if (h.get("snow") or 0) > 0] if total >= thr else []
    elif kind == "freeze":
        hits = [h for h in window if h.get("temp") is not None and h["temp"] <= thr]
    elif kind == "heat":
        hits = [h for h in window if h.get("temp") is not None and h["temp"] >= thr]
    elif kind == "wind":
        hits = [h for h in window if (h.get("gust") or 0) >= thr]
    elif kind == "thunderstorm":
        hits = [h for h in window if h.get("code") in _STORM_CODES or h.get("icon") == "storm"]
    elif kind == "heavy_rain":
        hits = [h for h in window if (h.get("precip") or 0) >= thr]
        if not hits:
            # A wet day whose hours are spread thin: the daily total still counts.
            daily = (forecast.get("daily") or [{}])[0]
            rate_hours = [h for h in window if (h.get("precip") or 0) > 0]
            if (daily.get("precip") or 0) >= thr * 5 and rate_hours:
                hits = rate_hours
    elif kind == "freezing_rain":
        hits = [h for h in window if h.get("code") in _FREEZING_CODES
                or (h.get("icon") == "sleet" and (h.get("precip") or 0) > 0)]
    elif kind == "cold":
        hits = [h for h in window if h.get("temp") is not None and h["temp"] <= thr]
    elif kind == "temperature_drop":
        hits = []
        for i, h in enumerate(window):
            temp = h.get("temp")
            if temp is None:
                continue
            later = [x for x in window[i + 1:] if x["ts"] <= h["ts"] + 6 * 3600 and x.get("temp") is not None]
            if later:
                low = min(later, key=lambda x: x["temp"])
                if temp - low["temp"] >= thr:
                    hits = [h, low]
                    break
    elif kind == "combined":
        hits = list(window)
    else:
        hits = []
    conditions = rule.get("conditions")
    if conditions:
        hits = [h for h in hits if conditions_match(conditions, h, system)]
    return hits


def _render(text: str, fields: dict[str, str]) -> str:
    """Fill ``{name}`` placeholders; an unknown name becomes empty."""
    return re.sub(r"\{(\w+)\}", lambda m: fields.get(m.group(1), ""), text)


def _message_fields(rule: dict, hits: list[dict], forecast: dict, now: float) -> dict[str, str]:
    """The values a custom title or note may name, as plain text."""
    u = forecast.get("units") or {}
    off = forecast.get("utc_offset_seconds") or 0
    first, last = hits[0], hits[-1]
    system = wx.units_for(str(u.get("system") or ""))
    temps = [h["temp"] for h in hits if h.get("temp") is not None]
    amount = sum(h.get("precip") or 0 for h in hits)
    snow = sum(h.get("snow") or 0 for h in hits)
    gust = max((h.get("gust") or 0) for h in hits)
    chance = max((h.get("precip_prob") or 0) for h in hits)
    threshold = rule.get("threshold")
    start = "now" if first["ts"] <= now else _clock(first["ts"], off, now)
    return {
        "start_time": start,
        "end_time": _clock(last["ts"] + 3600, off, now),
        "amount": f"{amount:.2f}",
        "precip": f"{amount:.2f}",
        "rain": f"{amount:.2f}",
        "snow": f"{snow:.1f}",
        "gust": f"{round(gust)}",
        "wind": f"{round(gust)}",
        "chance": f"{round(chance)}",
        "temp": f"{round(temps[0])}" if temps else "",
        "high": f"{round(max(temps))}" if temps else "",
        "low": f"{round(min(temps))}" if temps else "",
        "threshold": "" if threshold is None else f"{threshold:g}",
        "location": (rule.get("location") or {}).get("name") or "Home",
        "rule": rule.get("title") or "",
        "temp_unit": u.get("temp") or "°",
        "wind_unit": u.get("wind") or "",
        "precip_unit": u.get("precip") or "",
        "system": system,
    }


def _body(rule: dict, hits: list[dict], forecast: dict, now: float) -> str:
    u = forecast.get("units") or {}
    off = forecast.get("utc_offset_seconds") or 0
    first, kind = hits[0], rule["kind"]
    when = "now" if first["ts"] <= now else f"from {_clock(first['ts'], off, now)}"
    if kind == "rain":
        amount = sum(h.get("precip") or 0 for h in hits)
        peak = max(hits, key=lambda h: h.get("precip_prob") or 0)
        raining = (first.get("precip") or 0) >= _WET_AMOUNT[wx.units_for(str(u.get("system") or ""))]
        start = ("Raining now" if raining else "Rain likely now") if when == "now" else f"Rain likely {when}"
        text = f"{start} ({round(peak.get('precip_prob') or 0)}% chance"
        text += f", about {amount:.2f} {u.get('precip', '')})." if amount >= 0.01 else ")."
    elif kind == "snow":
        amount = sum(h.get("snow") or 0 for h in hits)
        text = f"Snow {when}, about {amount:.1f} {u.get('snow') or u.get('precip', '')} in the next {rule['hours']} h."
    elif kind == "freeze":
        low = min(hits, key=lambda h: h["temp"])
        text = f"Down to {round(low['temp'])}{u.get('temp', '°')} around {_clock(low['ts'], off, now)}."
    elif kind == "heat":
        high = max(hits, key=lambda h: h["temp"])
        text = f"Up to {round(high['temp'])}{u.get('temp', '°')} around {_clock(high['ts'], off, now)}."
    elif kind == "wind":
        peak = max(hits, key=lambda h: h.get("gust") or 0)
        text = f"Gusts to {round(peak.get('gust') or 0)} {u.get('wind', '')} around {_clock(peak['ts'], off, now)}."
    elif kind == "thunderstorm":
        text = f"Thunderstorms likely {when}."
        if any(h.get("code") in (96, 99) for h in hits):
            text += " Hail possible."
        gust = max((h.get("gust") or 0) for h in hits)
        if gust:
            text += f" Gusts to {round(gust)} {u.get('wind', '')} possible."
    elif kind == "heavy_rain":
        amount = sum(h.get("precip") or 0 for h in hits)
        if amount < 0.01:
            amount = (forecast.get("daily") or [{}])[0].get("precip") or 0
        text = f"Heavy rain {when}, about {amount:.1f} {u.get('precip', '')}."
    elif kind == "freezing_rain":
        text = f"Freezing rain {when}. Icy roads and walkways possible."
    elif kind == "cold":
        low = min(hits, key=lambda h: h["temp"])
        text = f"Down to {round(low['temp'])}{u.get('temp', '°')} around {_clock(low['ts'], off, now)}."
    elif kind == "temperature_drop":
        start_temp = first.get("temp")
        later = [h for h in hits if h.get("temp") is not None]
        low = min(later, key=lambda h: h["temp"]) if later else first
        drop = (start_temp - low["temp"]) if start_temp is not None else rule["threshold"]
        text = f"Down {round(drop)}{u.get('temp', '°')} by {_clock(low['ts'], off, now)}."
    elif kind == "warning":
        alert = (hits[0] if hits else {}).get("alert") or {}
        event = alert.get("event") or "Weather warning"
        sev = alert.get("severity") or "Unknown"
        head = alert.get("headline") or ""
        text = f"{event}: {sev}."
        if head:
            text = f"{event}: {head}"
        if alert.get("ends"):
            with contextlib.suppress(Exception):
                text += f" Until {_clock(float(alert['ends']), off, now)}."
    else:
        # combined (or a kind with no wording of its own)
        parts = []
        if first.get("temp") is not None:
            parts.append(f"{round(first['temp'])}{u.get('temp', '°')}")
        if (first.get("gust") or 0) >= 1:
            parts.append(f"gusts {round(first['gust'])} {u.get('wind', '')}".strip())
        if (first.get("precip_prob") or 0) >= 1:
            parts.append(f"{round(first['precip_prob'])}% rain")
        detail = ", ".join(parts) or "the conditions you set"
        text = f"{rule['title']} {when} ({detail})."
    where = (rule.get("location") or {}).get("name")
    if where:
        text = f"{where}: {text}"
    note = rule.get("note") or ""
    if note:
        fields = _message_fields(rule, hits, forecast, now)
        if "{" in note:
            # A custom message (with {placeholders}) is the whole body.
            return _render(note, fields).strip()
        text = f"{text} {note}"
    return text.strip()


def _first_spell(hits: list[dict], gap_s: float) -> list[dict]:
    """The leading run of ``hits`` with no break longer than ``gap_s``."""
    out = hits[:1]
    for h in hits[1:]:
        if h["ts"] - out[-1]["ts"] > gap_s:
            break
        out.append(h)
    return out


def _ack_action(rule: dict, episode: float) -> dict:
    return {"label": "Acknowledge", "type": "callback", "callback": "weather_ack",
            "params": {"rule": rule["id"], "episode": int(episode)}}


def _warning_hits(rule: dict, alerts: list[dict], now: float) -> list[dict]:
    """Active NWS alerts that match a warning rule's filters."""
    min_rank = int(rule.get("threshold") or 2)
    want_event = str(rule.get("warning_event") or "").strip().lower()
    want_severity = str(rule.get("warning_severity") or "").strip().title()
    if want_severity in _SEVERITY_RANK:
        min_rank = max(min_rank, _SEVERITY_RANK[want_severity])
    out = []
    for alert in alerts if isinstance(alerts, list) else []:
        if not isinstance(alert, dict) or alert.get("cancelled"):
            continue
        if int(alert.get("rank") or 0) < min_rank:
            continue
        event = str(alert.get("event") or "")
        if want_event and want_event not in event.lower():
            continue
        ts = alert.get("onset") or now
        try:
            ts = float(ts)
        except (TypeError, ValueError):
            ts = now
        out.append({"ts": ts, "alert": alert})
    return sorted(out, key=lambda h: h["ts"])


def evaluate(rule: dict, forecast: dict, now: float, state: dict | None = None,
             alerts: list[dict] | None = None) -> tuple[dict | None, dict]:
    """(notice or None, new state) for one rule against one forecast.

    ``state`` is ``{"last_hit_ts": epoch}`` from the last pass. Only the
    first spell in the window counts (hits more than ``gap_h`` apart are
    separate spells), so tonight's freeze and tomorrow night's each get a
    notice. A spell starting within ``gap_h`` of the last hit seen is the same
    episode and sends nothing; the state still follows that spell's end.

    ``lead_time`` (hours) makes a rule wait until the event is that close;
    ``when_started`` makes it wait until the first spell has begun.

    Warning rules match active NWS alerts (``alerts``) instead of forecast hours.
    """
    state = dict(state or {})
    if not rule.get("enabled", True):
        return None, state
    if rule["kind"] == "warning":
        hits = _warning_hits(rule, alerts or [], now)
        if not hits:
            return None, state
        # Each alert is its own episode; remember which alert ids we've notified.
        seen_ids = state.get("alert_ids")
        seen_ids = set(seen_ids) if isinstance(seen_ids, list) else set()
        new_hits = [h for h in hits if str((h.get("alert") or {}).get("id") or "") not in seen_ids]
        if not new_hits:
            # Keep state but refresh remembered ids to current active matches.
            state["alert_ids"] = sorted({str((h.get("alert") or {}).get("id") or "") for h in hits if (h.get("alert") or {}).get("id")})
            return None, state
        hit = new_hits[0]
        alert = hit.get("alert") or {}
        first = hit["ts"]
        seen_ids.add(str(alert.get("id") or ""))
        fields = _message_fields(rule, [hit], forecast or {}, now)
        fields.update({
            "warning_event": str(alert.get("event") or ""),
            "severity": str(alert.get("severity") or ""),
            "headline": str(alert.get("headline") or ""),
            "area": str(alert.get("area") or ""),
        })
        title = _render(rule["title"], fields).strip() or rule["title"]
        note = {
            "category": "weather",
            "kind": "weather_warning",
            "title": title[:120],
            "body": _body(rule, [hit], forecast or {}, now)[:400],
            "priority": rule.get("priority") or int(alert.get("priority") or 3),
            "tag": f"weather:{rule['id']}",
            "once": f"weather:{rule['id']}:{alert.get('id') or int(first)}",
            "data": {"link": notice_links.link("weather", alert=str(alert.get("id") or "")),
                     "rule": rule["id"], "starts_at": first, "episode": first,
                     "alert": alert.get("id"), "acknowledge": bool(rule.get("acknowledge"))},
        }
        if rule.get("acknowledge"):
            note["actions"] = [_ack_action(rule, first)]
        new_state = {"last_hit_ts": first, "notified_for": first,
                     "alert_ids": sorted({str((h.get("alert") or {}).get("id") or "") for h in hits if (h.get("alert") or {}).get("id")})}
        followup = rule.get("followup")
        if followup and rule.get("notify") is not False:
            new_state["followup_due"] = now + float(followup["hours"]) * 3600
            new_state["followup_sent"] = False
        return note, new_state

    if not forecast:
        return None, state
    if rule["kind"] == "combined" and not rule.get("conditions"):
        return None, state
    hits = _hits(rule, forecast, now)
    if not hits:
        return None, state
    gap = KINDS[rule["kind"]]["gap_h"] * 3600
    hits = _first_spell(hits, gap)
    first, last = hits[0]["ts"], hits[-1]["ts"]
    if rule.get("when_started") and first > now:
        return None, state
    lead = rule.get("lead_time")
    if lead is not None and first - now > lead * 3600:
        return None, state
    prev = state.get("last_hit_ts")
    if prev is not None and first - float(prev) <= gap:
        state["last_hit_ts"] = max(float(prev), last)
        return None, state
    fields = _message_fields(rule, hits, forecast, now)
    title = _render(rule["title"], fields).strip() or rule["title"]
    note = {
        "category": "weather",
        "kind": f"weather_{rule['kind']}",
        "title": title[:120],
        "body": _body(rule, hits, forecast, now)[:400],
        "priority": rule.get("priority") or (3 if rule["kind"] in ("rain", "thunderstorm", "heavy_rain") else 4),
        "tag": f"weather:{rule['id']}",
        "once": f"weather:{rule['id']}:{int(first)}",
        "data": {"link": notice_links.link("weather", day="today"), "rule": rule["id"], "starts_at": first,
                 "episode": first, "acknowledge": bool(rule.get("acknowledge"))},
    }
    if rule.get("acknowledge"):
        note["actions"] = [_ack_action(rule, first)]
    new_state = {"last_hit_ts": last, "notified_for": first}
    followup = rule.get("followup")
    if followup and rule.get("notify") is not False:
        new_state["followup_due"] = first + float(followup["hours"]) * 3600
        new_state["followup_sent"] = False
    return note, new_state


# --------------------------------------------------------------------------
# Built-in events: storms, rain, snow, wind, heat, cold and big drops
# --------------------------------------------------------------------------


def _system(forecast: dict) -> str:
    return wx.units_for(str((forecast.get("units") or {}).get("system") or ""))


def _offset(forecast: dict) -> int:
    return int(forecast.get("utc_offset_seconds") or 0)


def _forecast_hours(forecast: dict, now: float, hours: int = EVENT_HOURS) -> list[dict]:
    start = now - (now % 3600)
    return [h for h in forecast.get("hourly") or [] if h.get("ts") is not None
            and start <= h["ts"] < now + hours * 3600]


def _first_event_run(hours: list[dict], match, gap_h: int) -> list[dict]:
    """The first run of matching hours, with no break longer than ``gap_h``."""
    picked = [h for h in hours if match(h)]
    if not picked:
        return []
    run = [picked[0]]
    for h in picked[1:]:
        if h["ts"] - run[-1]["ts"] > gap_h * 3600:
            break
        run.append(h)
    return run


def _span_label(run: list[dict], offset: int, now: float) -> str:
    start, end = run[0]["ts"], run[-1]["ts"] + 3600
    if len(run) == 1:
        return _clock(start, offset, now)
    return f"{_clock(start, offset, now)} to {_clock(end, offset, now)}"


def _make_event(kind: str, run: list[dict], offset: int, now: float, body: str,
                title: str | None = None, peak: float | None = None) -> dict:
    spec = EVENT_KINDS[kind]
    return {
        "kind": kind,
        "start": run[0]["ts"],
        "end": run[-1]["ts"] + 3600,
        "peak": peak,
        "title": (title or f"{spec['label']} {_span_label(run, offset, now)}")[:120],
        "body": body[:400],
        "priority": spec["priority"],
        "tag": f"weather:event:{kind}",
    }


def detect_events(forecast: dict, now: float | None = None, *, hours: int = EVENT_HOURS) -> list[dict]:
    """The built-in events in the forecast's next ``hours``, earliest first.

    One event per kind: the first spell in the window. The next pass catches a
    later spell after the first has ended, exactly as ``evaluate`` does for the
    admin's reminder rules. Pure, so a fixture forecast tests every kind.
    """
    now = now if now is not None else time.time()
    hours_list = _forecast_hours(forecast, now, hours)
    if not hours_list:
        return []
    system = _system(forecast)
    offset = _offset(forecast)
    u = forecast.get("units") or {}
    temp_u = u.get("temp") or "°"
    wind_u = u.get("wind") or ""
    precip_u = u.get("precip") or ""
    snow_u = u.get("snow") or precip_u
    out: list[dict] = []

    run = _first_event_run(hours_list, lambda h: h.get("code") in _STORM_CODES or h.get("icon") == "storm", 3)
    if run:
        span = _span_label(run, offset, now)
        body = f"Thunderstorms likely {span}."
        if any(h.get("code") in (96, 99) for h in run):
            body += " Hail possible."
        gust = max((h.get("gust") or 0) for h in run)
        if gust:
            body += f" Gusts to {round(gust)} {wind_u} possible."
        out.append(_make_event("thunderstorm", run, offset, now, body, title=f"Thunderstorms likely {span}"))

    rate = _EVENT_RAIN_RATE[system]
    run = _first_event_run(hours_list, lambda h: (h.get("precip") or 0) >= rate, 6)
    if not run:
        daily = (forecast.get("daily") or [{}])[0]
        if (daily.get("precip") or 0) >= _EVENT_RAIN_TOTAL[system]:
            run = _first_event_run(hours_list, lambda h: (h.get("precip") or 0) > 0, 6)
            if not run:
                ts = daily.get("ts")
                if ts is not None:
                    run = [{"ts": ts}]
    if run:
        span = _span_label(run, offset, now)
        total = sum(h.get("precip") or 0 for h in run)
        if total < 0.01:
            total = ((forecast.get("daily") or [{}])[0].get("precip") or 0)
        body = f"Heavy rain {span}, about {total:.1f} {precip_u}."
        out.append(_make_event("heavy_rain", run, offset, now, body, title=f"Heavy rain {span}"))

    run = _first_event_run(hours_list, lambda h: (h.get("snow") or 0) > 0, 12)
    if run:
        total = sum(h.get("snow") or 0 for h in run)
        if total >= _EVENT_SNOW_TOTAL[system]:
            span = _span_label(run, offset, now)
            body = f"Snow {span}, about {total:.1f} {snow_u}."
            out.append(_make_event("snow", run, offset, now, body, title=f"Snow {span}"))

    run = _first_event_run(hours_list, lambda h: h.get("code") in _FREEZING_CODES
                           or (h.get("icon") == "sleet" and (h.get("precip") or 0) > 0), 6)
    if run:
        span = _span_label(run, offset, now)
        body = f"Freezing rain {span}. Icy roads and walkways possible."
        out.append(_make_event("freezing_rain", run, offset, now, body, title=f"Freezing rain {span}"))

    run = _first_event_run(hours_list, lambda h: (h.get("gust") or 0) >= _EVENT_GUST[system], 6)
    if run:
        peak = max((h.get("gust") or 0) for h in run)
        span = _span_label(run, offset, now)
        body = f"Gusts to {round(peak)} {wind_u} {span}."
        out.append(_make_event("wind", run, offset, now, body, title=f"High winds {span}", peak=peak))

    run = _first_event_run(hours_list, lambda h: h.get("temp") is not None and h["temp"] >= _EVENT_HEAT[system], 12)
    if run:
        peak = max(h["temp"] for h in run)
        span = _span_label(run, offset, now)
        body = f"Up to {round(peak)}{temp_u} {span}. Stay cool and drink water."
        out.append(_make_event("heat", run, offset, now, body, title=f"Extreme heat {span}", peak=peak))

    run = _first_event_run(hours_list, lambda h: h.get("temp") is not None and h["temp"] <= _EVENT_COLD[system], 12)
    if run:
        peak = min(h["temp"] for h in run)
        span = _span_label(run, offset, now)
        body = f"Down to {round(peak)}{temp_u} {span}. Protect pipes and pets."
        out.append(_make_event("cold", run, offset, now, body, title=f"Extreme cold {span}", peak=peak))

    for i, h in enumerate(hours_list):
        temp = h.get("temp")
        if temp is None:
            continue
        later = [x for x in hours_list[i + 1:] if x["ts"] <= h["ts"] + 6 * 3600 and x.get("temp") is not None]
        if not later:
            continue
        low = min(later, key=lambda x: x["temp"])
        drop = temp - low["temp"]
        if drop >= _EVENT_DROP[system]:
            # Anchor to the onset hour (i), not the sliding "now" window start.
            end = [x for x in hours_list[i:] if x["ts"] <= low["ts"]]
            body = f"Down {round(drop)}{temp_u} by {_clock(low['ts'], offset, now)}."
            out.append(_make_event("temperature_drop", end, offset, now, body,
                                   title="Turning much colder", peak=round(drop)))
            break

    return sorted(out, key=lambda e: e["start"])


def _event_state(event: dict) -> dict:
    return {"start": event["start"], "end": event["end"], "peak": event.get("peak"), "title": event["title"]}


def _event_note(event: dict, previous: dict | None = None, cancel: bool = False) -> dict:
    """One notice for a new, changed or cancelled built-in event."""
    label = EVENT_KINDS[event["kind"]]["label"]
    if cancel:
        title = f"All clear: {label}"
        body = f"The forecast no longer shows {label.lower()}."
        priority = 2
        once = f"weather:event:{event['kind']}:cancel:{int(previous.get('notified_start') or event.get('start') or 0)}"
    elif previous is not None:
        title = f"Update: {event['title']}"
        body = event["body"]
        priority = event["priority"]
        once = f"weather:event:{event['kind']}:{int(event['start'])}:change:{int(previous.get('notified_start') or 0)}"
    else:
        title = event["title"]
        body = event["body"]
        priority = event["priority"]
        once = f"weather:event:{event['kind']}:{int(event['start'])}"
    return {
        "category": "weather",
        "kind": "weather_event",
        "title": title[:120],
        "body": body[:400],
        "priority": priority,
        "tag": event["tag"],
        "once": once,
        "data": {"link": notice_links.link("weather", day="today"), "event": event["kind"],
                 "starts_at": event["start"]},
    }


def evaluate_events(events: list[dict], now: float, state: dict | None = None) -> tuple[list[dict], dict]:
    """(notices, new state) for the detected events against the last pass.

    A spell is announced once. It stays quiet while it moves by two hours or
    less; a bigger shift sends one changed notice, and a spell that disappears
    before it ends sends one quiet all-clear.
    """
    state = dict(state or {})
    by_kind = {e["kind"]: e for e in events}
    notes: list[dict] = []
    for kind in sorted(set(state) | set(by_kind)):
        event, prev = by_kind.get(kind), state.get(kind)
        if event and not prev:
            notes.append(_event_note(event))
            state[kind] = {**_event_state(event), "notified_start": event["start"],
                           "notified_end": event["end"], "cleared": False}
        elif event and prev:
            base = float(prev.get("notified_start") or prev.get("start") or event["start"])
            start_shift = abs(event["start"] - base)
            end_shift = abs(float(event.get("end") or 0) - float(prev.get("notified_end") or prev.get("end") or event.get("end") or 0))
            # A temperature drop that is already underway should not flap as the
            # forecast window slides forward hour-by-hour.
            underway_drop = (
                kind == "temperature_drop"
                and not prev.get("cleared")
                and now >= base
                and end_shift <= EVENT_SHIFT_S
            )
            if prev.get("cleared") or (start_shift > EVENT_SHIFT_S and not underway_drop):
                notes.append(_event_note(event, previous=prev))
                prev.update(_event_state(event), notified_start=event["start"], notified_end=event["end"],
                            cleared=False)
            else:
                prev.update(_event_state(event))
            state[kind] = prev
        elif prev:
            end = float(prev.get("end") or 0)
            if now < end and not prev.get("cleared"):
                # Temperature-drop forecasts wobble hour-to-hour; do not flap
                # cancel/re-notify loops before the drop has actually ended.
                if kind == "temperature_drop":
                    prev.update(_event_state(prev))
                    state[kind] = prev
                else:
                    notes.append(_event_note({**prev, "kind": kind, "tag": f"weather:event:{kind}"},
                                             previous=prev, cancel=True))
                    prev["cleared"] = True
                    state[kind] = prev
            elif now >= end:
                state.pop(kind, None)
    return notes, state


# --------------------------------------------------------------------------
# Official warnings: the US National Weather Service
# --------------------------------------------------------------------------


def _iso_ts(value: Any) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


_DOT_RUN = re.compile(r"\.{3,}")
_WS = re.compile(r"\s+")
_NWS_TZ = (
    r"AKST|AKDT|AST|ADT|CHST|CST|CDT|EST|EDT|HST|HDT|MST|MDT|PST|PDT|SST|UTC|GMT"
)
# NWS writes clock times without a colon ("At 256 PM MST", "At 1145 AM MST").
_NWS_COMPACT_TIME = re.compile(
    rf"\b(\d{{3,4}})\s*(AM|PM)\b(?:\s+(?:{_NWS_TZ}))?\b", re.I
)
_BULLET = re.compile(r"^\s*[*-]\s+(.*)$")
_NWS_LABEL = re.compile(
    r"^\s*(WHAT|WHERE|WHEN|IMPACTS?|HAZARD|SOURCE|ADDITIONAL DETAILS?|"
    r"[A-Z][A-Za-z]+(?: [A-Z][A-Za-z]+){0,3} (?:Warning|Watch|Advisory|Statement) for)"
    r"\s*\.{2,}\s*",
    re.I,
)
_PRODUCT_CODE = re.compile(r"^[A-Z]{4,8}[A-Z0-9]{0,4}$")
_NWS_BOILERPLATE = re.compile(
    r"The National Weather Service in [^.]+? has "
    r"(?:issued|extended|continued|upgraded|reissued|allowed to expire)\b[^.]*\.?",
    re.I,
)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
_COUNTY = re.compile(r"([A-Z][A-Za-z.'-]*(?: [A-Z][A-Za-z.'-]*)?) County\b")
_STATES = frozenset({
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut",
    "Delaware", "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa",
    "Kansas", "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan",
    "Minnesota", "Mississippi", "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire",
    "New Jersey", "New Mexico", "New York", "North Carolina", "North Dakota", "Ohio",
    "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island", "South Carolina", "South Dakota",
    "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington", "West Virginia",
    "Wisconsin", "Wyoming",
})


def _plain_clock(m: re.Match[str]) -> str:
    """Compact NWS time ("256 PM", "1145 AM") as "2:56 PM", "11:45 AM"."""
    hour = int(m.group(1)[:-2]) % 12 or 12
    minute = int(m.group(1)[-2:])
    return f"{hour}:{minute:02d} {m.group(2).upper()}"


def _clean_nws_text(text: Any) -> str:
    """NWS alert text as plain, readable text: no "..." runs, no line breaks."""
    if not isinstance(text, str):
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = _DOT_RUN.sub(" ", text)
    text = text.replace("\n", " ")
    text = _WS.sub(" ", text).strip()
    return _NWS_COMPACT_TIME.sub(_plain_clock, text)


def _de_all_caps(text: str) -> str:
    """Lower-case ALL-CAPS NWS text, keeping the first letter and obvious names."""
    letters = [ch for ch in text if ch.isalpha()]
    if len(letters) < 12:
        return text
    upper = sum(1 for ch in letters if ch.isupper())
    lower = sum(1 for ch in letters if ch.islower())
    if lower > 0 or upper / len(letters) < 0.85:
        return text

    def repl(m: re.Match[str]) -> str:
        word = m.group(0)
        if len(word) <= 3:
            return word
        return word[0] + word[1:].lower()

    return re.sub(r"[A-Za-z][A-Za-z']*", repl, text)


def _nws_items(description: str) -> list[tuple[str, str]]:
    """(label, text) items from an NWS description, boilerplate removed.

    Handles both the WHAT/WHERE/WHEN/IMPACTS form and the older bullet form
    used by flash flood warnings ("* At 252 PM MST, ...", "* Until ...",
    "* Some locations that will experience flooding include ...").
    """
    lines = str(description or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    items: list[list[str]] = []
    first = True
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if first and _PRODUCT_CODE.match(line) and line not in {
                "WHAT", "WHERE", "WHEN", "HAZARD", "SOURCE", "IMPACT", "IMPACTS"}:
            first = False
            continue
        first = False
        m = _BULLET.match(raw)
        if m:
            body = m.group(1).strip()
            label = ""
            lm = _NWS_LABEL.match(body)
            if lm:
                label, body = lm.group(1).strip(), body[lm.end():].strip()
            items.append([label, body])
            continue
        lm = _NWS_LABEL.match(raw)
        if lm:
            items.append([lm.group(1).strip(), raw[lm.end():].strip()])
            continue
        if re.match(r"^some locations\b", line, re.I):
            items.append(["", line])
            continue
        if items:
            items[-1][1] = f"{items[-1][1]} {line}".strip()
        else:
            items.append(["", line])
    out: list[tuple[str, str]] = []
    for label, body in items:
        body = _clean_nws_text(_NWS_BOILERPLATE.sub("", body))
        if label or body:
            out.append((label, body))
    return out


def _sentences(text: str) -> list[str]:
    """Sentences of ``text``; a decimal point is not a sentence boundary."""
    text = _clean_nws_text(text)
    if not text:
        return []
    return [s.strip() for s in _SENTENCE.split(text) if s.strip()]


def _fit_text(text: str, limit: int) -> str:
    """Whole sentences of ``text`` that fit ``limit``.

    When not even the first sentence fits, trim it at a clause boundary and
    drop the trailing partial clause rather than cutting a phrase in half.
    """
    text = _clean_nws_text(text)
    if not text:
        return ""
    if len(text) <= limit:
        return text
    out = ""
    for sent in _sentences(text):
        cand = f"{out} {sent}".strip()
        if len(cand) > limit:
            break
        out = cand
    if out:
        return out
    first = _sentences(text)[0]
    cut = first[:limit].rstrip()
    for sep in ("; ", ", but ", " but "):
        idx = cut.rfind(sep)
        if idx >= 30:
            return cut[:idx].rstrip(" ,;:") + "."
    return ""


def _compose(parts: list[str], limit: int) -> str:
    """Join ``parts`` with whole sentences, trimming the last one to fit."""
    out = ""
    for part in parts:
        part = _clean_nws_text(part)
        if not part:
            continue
        room = limit - len(out) - (1 if out else 0)
        if room <= 0:
            break
        if len(part) <= room:
            out = f"{out} {part}".strip()
        else:
            trimmed = _fit_text(part, room)
            if trimmed:
                out = f"{out} {trimmed}".strip()
            break
    return out


def _counties(text: str) -> list[str]:
    """County names in ``text``, keeping the word County."""
    found: list[str] = []
    for m in _COUNTY.finditer(text):
        words = m.group(1).split()
        while len(words) > 1 and words[0] in _STATES:
            words.pop(0)
        name = f"{' '.join(words)} County"
        if name not in found:
            found.append(name)
    return found


def _area_label(areas: list[str]) -> str:
    """Up to two areas, then "and N more"."""
    if not areas:
        return ""
    if len(areas) <= 2:
        return " and ".join(areas)
    return f"{areas[0]}, {areas[1]} and {len(areas) - 2} more"


def _alert_detail(alert: dict) -> dict:
    """The useful parts of an NWS alert: what, hazard, impact, places, areas."""
    items = _nws_items(str(alert.get("description") or ""))
    what = hazard = impact = places = ""
    areas: list[str] = []
    structured = False
    for label, text in items:
        lab = label.upper()
        low = text.lower()
        if lab in ("WHAT", "HAZARD"):
            if not what:
                what = text
        elif lab in ("IMPACT", "IMPACTS"):
            if not impact:
                impact = text
        elif lab.endswith(" FOR"):
            for name in _counties(text):
                if name not in areas:
                    areas.append(name)
        elif lab == "WHERE":
            if re.match(r"^[A-Z][A-Za-z.'-]*(?: [A-Z][A-Za-z.'-]*)? County\b", text):
                for name in _counties(text):
                    if name not in areas:
                        areas.append(name)
        elif lab in ("WHEN", "SOURCE") or not text or low.startswith("until "):
            continue
        elif low.startswith("some locations") or ("will experience" in low and "include" in low):
            if not places:
                places = text
        elif (re.match(r"^(At|As of)\b", text) or "doppler radar" in low
              or "gauge" in low) and not hazard:
            hazard = text
        if lab in ("WHAT", "WHERE", "WHEN"):
            structured = True
    if not areas:
        desc = _clean_nws_text(str(alert.get("description") or ""))
        for part in str(alert.get("area") or "").split(";"):
            name = part.split(",")[0].strip()
            if not name or name in areas:
                continue
            if re.search(rf"\b{re.escape(name)} County\b", desc, re.I):
                name = f"{name} County"
            areas.append(name)
    return {"what": what, "hazard": hazard, "impact": impact,
            "places": places, "areas": areas, "structured": structured}


def _clock_minutes(ts: float, offset_s: int, now: float) -> str:
    """A local clock time with minutes, e.g. "6:45 PM"."""
    tz = timezone(timedelta(seconds=offset_s))
    t = datetime.fromtimestamp(ts, tz)
    today = datetime.fromtimestamp(now, tz).date()
    hour = t.strftime("%I:%M %p").lstrip("0")
    if t.date() == today:
        return hour
    if t.date() == today + timedelta(days=1):
        return f"{hour} tomorrow"
    return f"{hour} {t.strftime('%a')}"


def _clip_words(text: str, limit: int) -> str:
    text = _WS.sub(" ", str(text or "")).strip()
    if len(text) <= limit:
        return text
    cut = text[: max(0, limit - 1)].rstrip()
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0].rstrip(" ,;:-")
    return (cut or text[:limit]).rstrip() + "."


def _alert_title(alert: dict) -> str:
    """Event and up to two named areas; never NWS boilerplate."""
    event = str(alert.get("event") or "Weather alert").strip() or "Weather alert"
    areas = _alert_detail(alert)["areas"]
    label = _area_label(areas)
    if label:
        title = f"{event} for {label}"
        if len(title) <= 120:
            return title
        short = f"{event} for {areas[0]}"
        if len(short) <= 120:
            return short
    return event[:120]


def _alert_body(alert: dict, *, offset: int, now: float, include_until: bool = True) -> str:
    """What is happening, where, what to do and when it ends, in that order."""
    detail = _alert_detail(alert)
    instruction = _de_all_caps(_clean_nws_text(str(alert.get("instruction") or "")))
    until = ""
    if include_until and alert.get("ends"):
        until = f"Until {_clock_minutes(float(alert['ends']), offset, now)}."
    parts: list[str] = []
    if detail["structured"]:
        if detail["what"]:
            parts.append(f"What: {_fit_text(detail['what'], 110)}")
        if detail["areas"]:
            parts.append(f"Where: {_area_label(detail['areas'])}.")
        if detail["impact"]:
            parts.append(f"Impacts: {_fit_text(detail['impact'], 120)}")
        if instruction:
            parts.append(_fit_text(instruction, 120))
    else:
        summary = detail["hazard"] or detail["what"] or detail["impact"]
        if summary:
            parts.append(_fit_text(summary, 200))
        if instruction:
            parts.append(instruction)
        if detail["impact"] and detail["impact"] != summary:
            parts.append(detail["impact"])
        if detail["places"]:
            parts.append(detail["places"])
    if not parts:
        headline = _de_all_caps(_clean_nws_text(str(alert.get("headline") or "")))
        parts.append(headline or str(alert.get("event") or "Weather alert"))
    budget = 300 - (len(until) + 1 if until else 0)
    body = _compose(parts, budget)
    if until:
        body = f"{body} {until}".strip()
    sender = _clean_nws_text(str(alert.get("sender") or ""))
    extra = f"Source: {sender}." if sender and sender.lower() not in body.lower() else ""
    if extra and len(body) + len(extra) + 1 <= 300:
        body = f"{body} {extra}".strip()
    return body


_CAP_SEGMENT_RE = re.compile(r"^(urn:oid:.*\.\d+)\.\d+$", re.I)


def _alert_stem(alert_id: str) -> str:
    """CAP bulletin stem shared by multi-segment alerts, else the raw id."""
    aid = str(alert_id or "").strip()
    m = _CAP_SEGMENT_RE.match(aid)
    return m.group(1) if m else aid


def _norm_text(value: Any) -> str:
    return " ".join(str(value or "").lower().split())


def _alert_logical_key(alert: dict) -> str:
    """Stable logical identity for an alert: CAP stem when segmented, else event+area."""
    aid = str(alert.get("id") or "").strip()
    stem = _alert_stem(aid)
    if stem and stem != aid:
        return f"stem:{stem}"
    return f"ea:{_norm_text(alert.get('event'))}|{_norm_text(alert.get('area'))}"


def _parse_nws_references(raw: Any) -> list[str]:
    """Referenced alert IDs from NWS CAP ``references`` (list of dicts or strings)."""
    refs: list[str] = []
    if isinstance(raw, str):
        # Legacy CAP string form: "sender,sent,identifier ..." (space-separated triples)
        for part in raw.replace(",", " ").split():
            part = part.strip()
            if part.startswith("urn:") or part.startswith("http"):
                refs.append(part.rsplit("/", 1)[-1] if part.startswith("http") else part)
        return refs
    for item in raw or []:
        if isinstance(item, str):
            val = item.strip()
        elif isinstance(item, dict):
            val = str(item.get("identifier") or item.get("@id") or item.get("id") or "").strip()
        else:
            continue
        if not val:
            continue
        if val.startswith("http"):
            val = val.rsplit("/", 1)[-1]
        refs.append(val)
    # preserve order, drop empties/dupes
    seen: set[str] = set()
    out: list[str] = []
    for ref in refs:
        if ref and ref not in seen:
            seen.add(ref)
            out.append(ref)
    return out


def parse_nws_alerts(raw: Any) -> list[dict]:
    """The NWS GeoJSON answer as plain alerts, one per feature.

    Severity is kept as NWS names it; the priority and digest rules are applied
    by ``alert_updates``. Pure, so a fixture JSON tests the mapping.
    """
    features = raw.get("features") if isinstance(raw, dict) else raw
    out = []
    for feature in features or []:
        if not isinstance(feature, dict):
            continue
        p = feature.get("properties") or {}
        event = str(p.get("event") or p.get("headline") or "Weather alert").strip()
        severity = str(p.get("severity") or "Unknown").strip().title()
        if severity not in _SEVERITY_RANK:
            severity = "Unknown"
        message_type = str(p.get("messageType") or "").strip().lower()
        status = str(p.get("status") or "").strip().lower()
        cancelled = message_type == "cancel" or status in ("cancel", "cancelled")
        aid = str(p.get("id") or feature.get("id") or "").strip()
        if not aid:
            aid = hashlib.sha1(f"{event}:{p.get('onset')}:{p.get('areaDesc')}".encode()).hexdigest()[:20]
        refs = _parse_nws_references(p.get("references"))
        out.append({
            "id": aid,
            "ids": [aid],
            "event": event[:120],
            "severity": severity,
            "rank": _SEVERITY_RANK[severity],
            "priority": _SEVERITY_PRIORITY[severity],
            "urgency": str(p.get("urgency") or "").strip(),
            "headline": str(p.get("headline") or "").strip(),
            "description": str(p.get("description") or "").strip(),
            "instruction": str(p.get("instruction") or "").strip(),
            "area": str(p.get("areaDesc") or "").strip(),
            "sender": str(p.get("senderName") or p.get("sender") or "").strip(),
            "onset": _iso_ts(p.get("onset") or p.get("effective")),
            "ends": _iso_ts(p.get("ends") or p.get("expires")),
            "cancelled": cancelled,
            "message_type": message_type,
            "references": refs,
        })
    return coalesce_nws_alerts(out)


def coalesce_nws_alerts(alerts: list[dict]) -> list[dict]:
    """Merge multi-segment NWS alerts (same CAP bulletin stem) into one logical alert.

    Spans min(onset)..max(ends), keeps highest rank/priority, and preserves all
    raw IDs. Non-segmented alerts pass through unchanged.
    """
    groups: dict[str, dict] = {}
    order: list[str] = []
    for alert in alerts or []:
        if not isinstance(alert, dict):
            continue
        aid = str(alert.get("id") or "").strip()
        stem = _alert_stem(aid)
        key = f"stem:{stem}" if stem and stem != aid else None
        if key is None:
            # Non-segmented: do not coalesce by event+area here (different alerts may share it).
            key = f"id:{aid or hashlib.sha1(json.dumps(alert, sort_keys=True, default=str).encode()).hexdigest()[:20]}"
        if key not in groups:
            merged = dict(alert)
            merged["id"] = stem if stem and stem != aid else aid
            merged["ids"] = list(dict.fromkeys(alert.get("ids") or [aid]))
            merged["references"] = list(dict.fromkeys(alert.get("references") or []))
            groups[key] = merged
            order.append(key)
            continue
        g = groups[key]
        for raw_id in (alert.get("ids") or [aid]):
            if raw_id and raw_id not in g["ids"]:
                g["ids"].append(raw_id)
        for ref in (alert.get("references") or []):
            if ref and ref not in g["references"]:
                g["references"].append(ref)
        onsets = [v for v in (g.get("onset"), alert.get("onset")) if isinstance(v, (int, float))]
        ends = [v for v in (g.get("ends"), alert.get("ends")) if isinstance(v, (int, float))]
        if onsets:
            g["onset"] = min(onsets)
        if ends:
            g["ends"] = max(ends)
        if int(alert.get("rank") or 0) > int(g.get("rank") or 0):
            for field in ("severity", "rank", "priority", "urgency", "headline", "description",
                          "instruction", "event", "sender"):
                if alert.get(field) not in (None, ""):
                    g[field] = alert[field]
        # A logical alert is cancelled only if every segment is cancelled.
        if not alert.get("cancelled"):
            g["cancelled"] = False
        else:
            g["cancelled"] = bool(g.get("cancelled")) and True
        if not g.get("message_type") and alert.get("message_type"):
            g["message_type"] = alert["message_type"]
        # Preserve the most informative area text.
        if len(str(alert.get("area") or "")) > len(str(g.get("area") or "")):
            g["area"] = alert["area"]
    return [groups[k] for k in order]


def _alert_note(alert: dict, change: str, offset: int, now: float) -> dict:
    """One notice for a new, upgraded or ended official warning."""
    label = str(alert.get("event") or "Weather alert").strip() or "Weather alert"
    detail = _alert_title(alert)
    if change == "cancel":
        title = f"{label} ended"
        body = f"{label} has ended."
        priority = 2
        once = f"weather:alert:{alert['id']}:cancel"
    elif change == "update":
        title = f"Update: {label}"
        if detail.lower() != label.lower():
            title = f"Update: {detail}"
        body = _alert_body(alert, offset=offset, now=now)
        body = f"Now {str(alert.get('severity') or 'Unknown').lower()}. {body}".strip()
        priority = int(alert.get("priority") or 3)
        once = f"weather:alert:{alert['id']}:upgrade:{int(alert.get('rank') or 0)}"
    else:
        title = detail
        body = _alert_body(alert, offset=offset, now=now)
        priority = int(alert.get("priority") or 3)
        once = f"weather:alert:{alert['id']}:new"
    data = {"link": notice_links.link("weather", alert=str(alert["id"])), "alert": alert["id"]}
    if alert.get("event"):
        data["event"] = str(alert.get("event"))[:120]
    if alert.get("severity"):
        data["severity"] = str(alert.get("severity"))[:40]
    if alert.get("area"):
        data["area"] = str(alert.get("area"))[:200]
    return {
        "category": "weather_warning",
        "kind": "weather_alert",
        "title": _clip_words(title, 120),
        "body": _clip_words(body, 300),
        "priority": priority,
        "tag": f"weather:alert:{alert['id']}",
        "once": once,
        "data": data,
    }


def _alert_all_ids(alert: dict) -> list[str]:
    ids: list[str] = []
    for value in [alert.get("id"), *(alert.get("ids") or []), *(alert.get("references") or [])]:
        val = str(value or "").strip()
        if val and val not in ids:
            ids.append(val)
    return ids


def _same_alert_event_area(left: dict, right: dict) -> bool:
    le, re_ = _norm_text(left.get("event")), _norm_text(right.get("event"))
    la, ra = _norm_text(left.get("area")), _norm_text(right.get("area"))
    return bool(le and re_ and la and ra and le == re_ and la == ra)


def _coalesce_for_updates(alerts: list[dict]) -> list[dict]:
    """Coalesce segments and same-logical NWS updates within one poll.

    Multi-segment bulletins (same CAP stem) become one alert. If multiple alerts
    share the same logical event+area in the same poll, keep one logical alert so
    a refresh/update cannot produce duplicate notifications.
    """
    alerts = coalesce_nws_alerts(alerts)
    groups: dict[str, dict] = {}
    order: list[str] = []
    for alert in alerts:
        key = f"ea:{_norm_text(alert.get('event'))}|{_norm_text(alert.get('area'))}"
        if not _norm_text(alert.get("event")) or not _norm_text(alert.get("area")):
            key = f"id:{alert.get('id')}"
        if key not in groups:
            groups[key] = dict(alert)
            groups[key]["ids"] = list(dict.fromkeys(alert.get("ids") or [alert.get("id")]))
            groups[key]["references"] = list(dict.fromkeys(alert.get("references") or []))
            order.append(key)
            continue
        g = groups[key]
        g["ids"] = list(dict.fromkeys([*g.get("ids", []), *(alert.get("ids") or [alert.get("id")])]))
        g["references"] = list(dict.fromkeys([*g.get("references", []), *(alert.get("references") or [])]))
        onsets = [v for v in (g.get("onset"), alert.get("onset")) if isinstance(v, (int, float))]
        ends = [v for v in (g.get("ends"), alert.get("ends")) if isinstance(v, (int, float))]
        if onsets:
            g["onset"] = min(onsets)
        if ends:
            g["ends"] = max(ends)
        # Prefer the alert that is not cancelled; among active ones prefer newest/highest info.
        take = False
        if g.get("cancelled") and not alert.get("cancelled"):
            take = True
        elif not g.get("cancelled") and alert.get("cancelled"):
            take = False
        else:
            a_new = alert.get("onset") or 0
            g_new = g.get("onset") or 0
            if int(alert.get("rank") or 0) > int(g.get("rank") or 0) or a_new >= g_new:
                take = True
        if take:
            keep_ids = list(g.get("ids") or [])
            keep_refs = list(g.get("references") or [])
            newer = dict(alert)
            newer["ids"] = list(dict.fromkeys([*keep_ids, *(newer.get("ids") or [newer.get("id")])]))
            newer["references"] = list(dict.fromkeys([*keep_refs, *(newer.get("references") or [])]))
            # Keep canonical id stable when we already have one.
            if g.get("id"):
                newer.setdefault("_canonical", g["id"])
            groups[key] = newer
        if g.get("cancelled") and not alert.get("cancelled"):
            groups[key]["cancelled"] = False
    # Normalize canonical IDs: prefer existing key id if we set one.
    out = []
    for key in order:
        g = groups[key]
        if g.get("_canonical"):
            g["id"] = g.pop("_canonical")
        else:
            g.pop("_canonical", None)
        out.append(g)
    return out


def alert_updates(alerts: list[dict], now: float, state: dict | None = None, *,
                  offset: int = 0, cancel_missing: bool = True) -> tuple[list[dict], dict]:
    """(notices, new state) for the active alerts against the ones already seen.

    A new Moderate, Severe or Extreme alert is announced once; Minor and
    Unknown are held for the morning outlook. An alert whose severity rises is
    announced again; one that is cancelled, expires or drops out of the active
    list gets one quiet ended note.
    """
    state = dict(state or {})
    alerts = _coalesce_for_updates(list(alerts or []))
    seen: set[str] = set()
    notes: list[dict] = []

    def _find_prev(alert: dict) -> tuple[str | None, dict | None, list[str]]:
        # Collect all matching state keys (segments/old ids/refs/logical matches).
        matches: list[str] = []
        alert_ids = set(_alert_all_ids(alert))
        refs = set(str(r).strip() for r in (alert.get("references") or []) if str(r).strip())
        for key, prev in state.items():
            prev_ids = {str(key).strip(), *[str(x).strip() for x in (prev.get("ids") or []) if str(x).strip()]}
            if prev_ids & alert_ids:
                matches.append(key)
                continue
            if refs and (prev_ids & refs):
                matches.append(key)
                continue
            if _same_alert_event_area(alert, prev):
                matches.append(key)
        if not matches:
            return None, None, []
        # Prefer canonical/direct key; merge state from all matches.
        primary_key = matches[0]
        for key in matches:
            if key == str(alert.get("id") or ""):
                primary_key = key
                break
        merged_prev: dict = {}
        for key in matches:
            prev = state.get(key) or {}
            if not merged_prev:
                merged_prev = dict(prev)
            else:
                # carry forward "sticky" flags and highest rank
                merged_prev["announced"] = bool(merged_prev.get("announced")) or bool(prev.get("announced"))
                merged_prev["cancel_sent"] = bool(merged_prev.get("cancel_sent")) and bool(prev.get("cancel_sent"))
                if int(prev.get("rank") or 0) > int(merged_prev.get("rank") or 0):
                    merged_prev["rank"] = prev.get("rank")
                    merged_prev["severity"] = prev.get("severity")
                    merged_prev["priority"] = prev.get("priority")
                merged_prev["ids"] = list(dict.fromkeys([*(merged_prev.get("ids") or []), *(prev.get("ids") or []), key]))
                merged_prev["references"] = list(dict.fromkeys([*(merged_prev.get("references") or []), *(prev.get("references") or [])]))
        merged_prev["ids"] = list(dict.fromkeys([*(merged_prev.get("ids") or []), *matches]))
        return primary_key, merged_prev, matches

    def _state_fields(alert: dict) -> dict:
        return {
            "severity": alert["severity"], "rank": alert["rank"], "priority": alert["priority"],
            "event": alert["event"], "headline": alert.get("headline") or "",
            "description": alert.get("description") or "",
            "instruction": alert.get("instruction") or "",
            "area": alert.get("area") or "",
            "sender": alert.get("sender") or "",
            "onset": alert.get("onset"),
            "ends": alert.get("ends"),
            "ids": list(dict.fromkeys(alert.get("ids") or [alert.get("id")])),
            "references": list(dict.fromkeys(alert.get("references") or [])),
            "message_type": alert.get("message_type") or "",
        }

    for alert in alerts:
        aid = str(alert["id"])
        seen.add(aid)
        _prev_key, prev, matched_keys = _find_prev(alert)
        # Claim any referenced/old ids as seen so we don't emit false "ended" for them.
        for ref in (alert.get("references") or []):
            ref = str(ref).strip()
            if ref:
                seen.add(ref)
        for key in matched_keys:
            seen.add(str(key).strip())
            if key != aid:
                state.pop(key, None)
        for old_id in (prev or {}).get("ids") or []:
            old_id = str(old_id).strip()
            if old_id:
                seen.add(old_id)
        for old_id in alert.get("ids") or []:
            old_id = str(old_id).strip()
            if old_id:
                seen.add(old_id)

        if alert.get("cancelled"):
            if prev and prev.get("announced") and not prev.get("cancel_sent"):
                notes.append(_alert_note({**prev, **alert, "id": aid}, "cancel", offset, now))
            state.pop(aid, None)
            continue

        fields = _state_fields(alert)
        if prev is None:
            prev = {**fields, "announced": False, "cancel_sent": False}
            if alert["rank"] >= 2:
                notes.append(_alert_note(alert, "new", offset, now))
                prev["announced"] = True
            state[aid] = prev
            continue

        old_rank = int(prev.get("rank") or 0)
        merged = {**prev, **fields, "id": aid}
        if alert["rank"] > old_rank and alert["rank"] >= 2:
            notes.append(_alert_note(merged, "update", offset, now))
            prev["announced"] = True
        elif alert["rank"] >= 2 and not prev.get("announced"):
            notes.append(_alert_note(merged, "new", offset, now))
            prev["announced"] = True
        # Severity unchanged or lower: carry forward announced, no duplicate notice.
        prev.update(fields)
        prev.setdefault("announced", False)
        prev.setdefault("cancel_sent", False)
        state[aid] = prev

    if cancel_missing:
        for aid in list(state):
            if aid in seen:
                continue
            prev = state.pop(aid)
            if prev.get("announced") and not prev.get("cancel_sent"):
                notes.append(_alert_note({**prev, "id": aid, "event": prev.get("event") or "Weather alert"},
                                         "cancel", offset, now))
    return notes, state


async def fetch_nws_alerts(loc: dict, *, client=None) -> list[dict] | None:
    """Active NWS alerts at ``loc``, or None when the service cannot answer.

    Outside the US the point is not covered and the answer is a 404; that and
    any other failure are logged at info and skipped silently, never retried in
    a tight loop.
    """
    if client is None:
        from services.common.http import get_client

        client = get_client()
    try:
        async with client.get(NWS_ALERTS_URL, params={"point": f"{loc['latitude']:.4f},{loc['longitude']:.4f}"},
                              headers=NWS_HEADERS, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status == 404:
                log.info("[weather] no NWS alert area at %s (outside the US or none active)", loc.get("name"))
                return None
            if resp.status >= 400:
                log.info("[weather] NWS alerts answered HTTP %s for %s", resp.status, loc.get("name"))
                return None
            raw = await resp.json(content_type=None)
    except Exception as e:
        log.info("[weather] NWS alerts unavailable for %s: %s: %s", loc.get("name"), type(e).__name__, e)
        return None
    return parse_nws_alerts(raw)


#: Alert providers by name. A second source only adds a function here.
ALERT_PROVIDERS = {"nws": fetch_nws_alerts}


async def fetch_alerts(loc: dict, *, provider: str = "nws", client=None) -> list[dict] | None:
    fetch = ALERT_PROVIDERS.get(provider)
    if fetch is None:
        log.warning(f"[weather] unknown alert provider {provider!r}")
        return None
    return await fetch(loc, client=client)


def in_quiet_hours(now: float | None = None, tz=None) -> bool:
    """Household quiet hours: the shared quiet-hours rule (docs/WEATHER.md).

    Reads the household window (and any per-person/per-room override) from
    Identity settings via :mod:`services.common.quiet_hours`, defaulting to
    10 PM to 7 AM. Extreme warnings still pass through in quiet hours via
    :func:`visible_alerts` (the emergency bypass for safety alerts).
    """
    from services.common import quiet_hours

    return quiet_hours.is_quiet_hours(now=now, tz=tz)


def visible_alerts(alerts: list[dict], now: float, tz=None) -> list[dict]:
    """The alerts that may be sent now: all by day, only Extreme in quiet hours."""
    if in_quiet_hours(now, tz):
        return [a for a in alerts if int(a.get("rank") or 0) >= 4]
    return list(alerts)


async def _opted_in(users: list[str], setting: str) -> list[str]:
    """``users`` who have not switched this kind of weather notice off."""
    if not users:
        return []
    prefs = await asyncio.gather(*(person_prefs(u) for u in users), return_exceptions=True)
    out = []
    for user, pref in zip(users, prefs, strict=True):
        if isinstance(pref, BaseException):
            pref = {}
        if (pref.get("notifications") or {}).get(setting, True):
            out.append(user)
    return out


async def check_events(now: float | None = None, forecast: dict | None = None) -> int:
    """One round of built-in storm and event notices; returns how many were sent."""
    from services.common import notify

    now = now or time.time()
    forecast = forecast or await home_forecast()
    if not forecast or forecast.get("stale"):
        return 0
    if in_quiet_hours(now):
        return 0
    events = detect_events(forecast, now)
    r = await _r()
    try:
        raw_state = await r.hgetall(_EVENT_STATE) or {}
        state = {kind: json.loads(value) for kind, value in raw_state.items()}
    except Exception as e:
        log.warning(f"[weather] event state unreadable; skipping this round: {type(e).__name__}: {e}")
        return 0
    notes, new_state = evaluate_events(events, now, state)
    people = await _opted_in(await notify.family(), "storms")
    sent = 0
    for note in notes:
        took = await notify.send_many(people, lambda user, note=note: {"user": user, "sender": "execution.weather", **note})
        sent += took
        log.info(f"[weather] event {note['kind']} to {len(people)}: {note['body']}")
    for kind, value in new_state.items():
        await r.hset(_EVENT_STATE, kind, json.dumps(value))
    for kind in set(state) - set(new_state):
        await r.hdel(_EVENT_STATE, kind)
    return sent


async def check_alerts(now: float | None = None, alerts: list[dict] | None = None, *,
                       cfg: dict | None = None) -> int:
    """One round of official warning notices; returns how many were sent.

    ``alerts`` is the fetched list when the caller already has it; otherwise it
    is fetched here. During quiet hours only an Extreme warning goes out; the
    rest wait for the next pass.
    """
    from services.common import notify

    now = now or time.time()
    cfg = cfg if cfg is not None else await settings()
    if alerts is None:
        loc = await home_location(cfg)
        if not loc:
            return 0
        alerts = await fetch_alerts(loc)
        if alerts is None:
            return 0
    offset = 0
    forecast = await home_forecast(max_age_s=STALE_KEEP_S)
    if forecast:
        offset = _offset(forecast)
    quiet = in_quiet_hours(now)
    visible = visible_alerts(alerts, now)
    r = await _r()
    try:
        raw_state = await r.hgetall(_ALERT_STATE) or {}
        state = {aid: json.loads(value) for aid, value in raw_state.items()}
    except Exception as e:
        log.warning(f"[weather] alert state unreadable; skipping this round: {type(e).__name__}: {e}")
        return 0
    notes, new_state = alert_updates(visible, now, state, offset=offset, cancel_missing=not quiet)
    if quiet:
        # Only Extreme alerts moved; keep the rest exactly as they were, and
        # forget an Extreme that has dropped out without waking anyone.
        merged = dict(state)
        # Drop original keys that were migrated/superseded by alert_updates.
        covered: set[str] = set()
        for aid, val in new_state.items():
            covered.add(str(aid))
            for ref in (val.get("references") or []):
                covered.add(str(ref).strip())
            for old_id in (val.get("ids") or []):
                covered.add(str(old_id).strip())
        for aid, prev in list(merged.items()):
            prev_ids = {str(aid), *[str(x).strip() for x in (prev.get("ids") or [])]}
            if prev_ids & covered and aid not in new_state:
                # Superseded/migrated by a new_state entry.
                merged.pop(aid, None)
            elif any(_same_alert_event_area(prev, val) for val in new_state.values()) and aid not in new_state:
                merged.pop(aid, None)
        merged.update(new_state)
        new_state = merged
        visible_ids = {a["id"] for a in visible}
        for aid, prev in state.items():
            if int(prev.get("rank") or 0) >= 4 and aid not in visible_ids:
                new_state.pop(aid, None)
    people = await _opted_in(await notify.family(), "warnings")
    sent = 0
    for note in notes:
        took = await notify.send_many(people, lambda user, note=note: {"user": user, "sender": "execution.weather", **note})
        sent += took
        log.info(f"[weather] alert {note['tag']} to {len(people)}: {note['title']}")
    for aid, value in new_state.items():
        await r.hset(_ALERT_STATE, aid, json.dumps(value))
    for aid in set(state) - set(new_state):
        await r.hdel(_ALERT_STATE, aid)
    return sent


# --------------------------------------------------------------------------
# The morning outlook
# --------------------------------------------------------------------------


def _periods(forecast: dict, day: dict, offset: int) -> dict[str, list[dict]]:
    start = day.get("ts") or 0
    end = start + 86400
    groups: dict[str, list[dict]] = {"morning": [], "afternoon": [], "evening": []}
    for h in forecast.get("hourly") or []:
        ts = h.get("ts")
        if ts is None or not start <= ts < end:
            continue
        hour = datetime.fromtimestamp(ts, timezone(timedelta(seconds=offset))).hour
        if 6 <= hour < 12:
            groups["morning"].append(h)
        elif 12 <= hour < 18:
            groups["afternoon"].append(h)
        elif 18 <= hour < 23:
            groups["evening"].append(h)
    return groups


def _period_label(hours: list[dict]) -> str:
    if not hours:
        return "unknown"
    if any(h.get("icon") == "storm" or h.get("code") in _STORM_CODES for h in hours):
        return "storms"
    if any(h.get("icon") == "snow" or (h.get("snow") or 0) > 0 for h in hours):
        return "snow"
    if any((h.get("precip_prob") or 0) >= 50 or (h.get("precip") or 0) > 0 for h in hours):
        return "rain"
    labels = [str(h.get("label") or "").lower() for h in hours if h.get("label")]
    return max(set(labels), key=labels.count) if labels else "unknown"


def _sun_time(value: Any) -> str:
    if not isinstance(value, str) or "T" not in value:
        return "?"
    try:
        return datetime.fromisoformat(value).strftime("%I:%M %p").lstrip("0")
    except ValueError:
        return "?"


def outlook_text(forecast: dict, now: float | None = None, alerts: list[dict] | None = None) -> tuple[str, str]:
    """(short title, full body) for one morning outlook.

    High and low, the sky by morning, afternoon and evening, rain chance and
    timing, wind, peak UV, sunrise and sunset, any active warning, and one
    planning hint. Pure, so the wording is tested without a clock or network.
    """
    now = now if now is not None else time.time()
    offset = _offset(forecast)
    day = (forecast.get("daily") or [{}])[0]
    u = forecast.get("units") or {}
    temp_u = u.get("temp") or "°"
    wind_u = u.get("wind") or ""
    high, low = day.get("high"), day.get("low")
    label = str(day.get("label") or "unknown").lower()
    groups = _periods(forecast, day, offset)
    today_hours = groups["morning"] + groups["afternoon"] + groups["evening"]
    wet = [h for h in today_hours if (h.get("precip_prob") or 0) >= 50 or (h.get("precip") or 0) > 0]
    rain_after = _clock(wet[0]["ts"], offset, now) if wet else ""

    title = f"Today: {round(high)}{temp_u} and {label}" if high is not None else f"Today: {label}"
    if rain_after:
        title += f", rain after {rain_after}"
    title = title[:120]

    parts = []
    if high is not None and low is not None:
        parts.append(f"High {round(high)}{temp_u}, low {round(low)}{temp_u}.")
    elif high is not None:
        parts.append(f"High {round(high)}{temp_u}.")
    elif low is not None:
        parts.append(f"Low {round(low)}{temp_u}.")
    periods = {name: _period_label(hours) if hours else label for name, hours in groups.items()}
    parts.append(f"Morning {periods['morning']}, afternoon {periods['afternoon']}, "
                 f"evening {periods['evening']}.")
    if wet:
        peak = max((h.get("precip_prob") or 0) for h in wet)
        parts.append(f"Rain after {rain_after} ({round(peak)}%).")
    else:
        parts.append("No rain expected.")
    gust = max((h.get("gust") or 0) for h in today_hours) if today_hours else day.get("gust")
    if gust:
        parts.append(f"Wind {round(gust)} {wind_u}.")
    uv = day.get("uv_max")
    if uv is not None:
        parts.append(f"UV {round(uv)}.")
    sunrise, sunset = _sun_time(day.get("sunrise")), _sun_time(day.get("sunset"))
    if sunrise != "?" or sunset != "?":
        parts.append(f"Sunrise {sunrise}, sunset {sunset}.")
    if alerts:
        names = ", ".join(str(a.get("event") or "Weather alert") for a in alerts[:3])
        parts.append(f"Warnings: {names}.")
    hints = day.get("hints") or forecast.get("hints") or []
    if hints:
        parts.append(str(hints[0]))
    body = " ".join(parts)[:400]
    return title, body


def _outlook_minutes(value: Any) -> int:
    try:
        hour, minute = (int(part) for part in str(value or "06:30").split(":", 1))
    except (TypeError, ValueError):
        hour, minute = 6, 30
    return max(0, min(23, hour)) * 60 + max(0, min(59, minute))


def outlook_due(prefs: dict, local_now: datetime, sent_date: str | None = None) -> bool:
    """Whether this person's outlook is due now and has not gone out today."""
    if not (prefs.get("notifications") or {}).get("outlook", True):
        return False
    if sent_date == local_now.date().isoformat():
        return False
    chosen = _outlook_minutes(prefs.get("outlook_time"))
    now_minutes = local_now.hour * 60 + local_now.minute
    if chosen < 12 * 60:
        return chosen <= now_minutes < 12 * 60
    return chosen <= now_minutes < min(24 * 60, chosen + 4 * 60)


async def check_outlook(now: float | None = None, forecast: dict | None = None,
                        alerts: list[dict] | None = None) -> int:
    """Send each person's morning outlook once a day; returns how many went out."""
    from services.common import household_tz, notify

    now = now or time.time()
    forecast = forecast or await home_forecast()
    if not forecast or forecast.get("stale"):
        return 0
    try:
        local_now = datetime.fromtimestamp(now, household_tz.zoneinfo())
    except Exception as e:
        log.info(f"[weather] outlook skipped: {type(e).__name__}: {e}")
        return 0
    title, body = outlook_text(forecast, now, alerts)
    people = await notify.family()
    if not people:
        return 0
    prefs = await asyncio.gather(*(person_prefs(user) for user in people), return_exceptions=True)
    r = await _r()
    try:
        sent_dates = await r.hgetall(_OUTLOOK_SENT) or {}
    except Exception as e:
        log.warning(f"[weather] outlook state unreadable: {type(e).__name__}: {e}")
        return 0
    today = local_now.date().isoformat()
    sent = 0
    for user, pref in zip(people, prefs, strict=True):
        if isinstance(pref, BaseException):
            pref = {}
        if not outlook_due(pref, local_now, sent_dates.get(user)):
            continue
        ok = await notify.send({
            "user": user, "category": "weather", "kind": "weather_outlook",
            "title": title, "body": body, "priority": 3,
            "tag": "weather:outlook", "once": f"weather:outlook:{today}",
            "data": {"link": notice_links.link("weather", day="today")},
            "sender": "execution.weather",
        })
        if ok:
            await r.hset(_OUTLOOK_SENT, user, today)
            sent += 1
            log.info(f"[weather] outlook to {user}: {title}")
    return sent


_meta_cache: tuple[float, list[dict]] = (0.0, [])


async def household_meta() -> list[dict]:
    """Everyone with their family role (Identity ``/api/users``), cached a minute.

    The roles a recipient may name (parents, adults, everyone, kids) and each
    person's own reminders come from here. An Identity that is away returns
    the last list, or empty: a rule naming only people still works.
    """
    global _meta_cache
    if time.time() - _meta_cache[0] < 60 and _meta_cache[1]:
        return _meta_cache[1]
    from services.common.http import get_client
    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET

    try:
        async with get_client().get(f"{IDENTITY_SVC_URL.rstrip('/')}/api/users",
                                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                                    timeout=aiohttp.ClientTimeout(total=5)) as resp:
            if resp.status != 200:
                return _meta_cache[1]
            users = await resp.json(content_type=None)
    except Exception as e:
        log.info(f"[weather] household roles unavailable: {type(e).__name__}: {e}")
        return _meta_cache[1]
    out = [{"username": str(u.get("username") or "").lower(),
            "family_role": u.get("family_role") or "other",
            "is_admin": bool(u.get("is_admin")),
            "is_minor": bool(u.get("is_minor")),
            "notifications": u.get("notifications") or {}}
           for u in users or [] if isinstance(u, dict) and u.get("username") and not u.get("is_system_default")]
    if out:
        _meta_cache = (time.time(), out)
    return out


def rule_recipients(rule: dict, meta: list[dict], family: list[str]) -> list[str]:
    """Who a rule notifies: the people named plus the roles, or everyone.

    A personal rule (``_owner``) only ever notifies its owner.
    """
    owner = rule.get("_owner")
    if owner:
        return [owner]
    people = set(rule.get("people") or [])
    roles = rule.get("roles") or []
    if not people and not roles:
        return sorted(family)
    for role in roles:
        match = ROLE_MATCH.get(role)
        if match is None:
            continue
        people |= {p["username"] for p in meta if match(p)}
        if role == "everyone" and not meta:
            people |= set(family)
    return sorted(people)


def personal_rules(meta: list[dict], units: str) -> list[dict]:
    """Each person's own reminders (Settings > Weather), owned by them.

    They only notify their owner and never run actions: a personal reminder is
    a note to oneself, not a household automation.
    """
    out = []
    for person in meta:
        raw = person.get("reminders")
        if not isinstance(raw, list) or not raw:
            continue
        for i, item in enumerate(raw):
            if not isinstance(item, dict):
                continue
            seed = str(person.get("username") or "") + ":" + str(item.get("id") or i)
            rid = "personal-" + hashlib.sha1(seed.encode()).hexdigest()[:10]
            parsed = parse_rules(json.dumps([{**item, "id": rid, "actions": [], "notify": True}]), units)
            if not parsed:
                continue
            rule = parsed[0]
            rule["_owner"] = person["username"]
            out.append(rule)
    return out


def heads_up(rules: list[dict], forecasts: dict[str, dict], user: str | None, now: float,
             meta: list[dict] | None = None) -> list[dict]:
    """What each rule that concerns ``user`` sees in the forecast right now.

    The dashboard's "heads up" list: no episode state, nothing sent.
    """
    out = []
    for rule in rules:
        if not rule.get("enabled", True):
            continue
        if user:
            if rule.get("_owner") and rule["_owner"] != user.lower():
                continue
            if not rule.get("_owner") and rule["people"] and user.lower() not in rule["people"]:
                continue
        forecast = forecasts.get(_loc_key(rule.get("location")))
        if not forecast:
            continue
        hits = _hits(rule, forecast, now)
        if hits:
            fields = _message_fields(rule, hits, forecast, now)
            out.append({"id": rule["id"], "kind": rule["kind"],
                        "title": _render(rule["title"], fields) or rule["title"],
                        "body": _body(rule, hits, forecast, now), "starts_at": hits[0]["ts"]})
    return sorted(out, key=lambda x: x["starts_at"])


def _loc_key(loc: dict | None) -> str:
    return "home" if not loc else f"{loc['latitude']:.3f},{loc['longitude']:.3f}"


async def _forecasts_for(rules: list[dict], cfg: dict) -> dict[str, dict]:
    """One forecast per distinct rule location (home included)."""
    out: dict[str, dict] = {}
    home = await home_location(cfg)
    for rule in rules:
        key = _loc_key(rule.get("location"))
        if key in out:
            continue
        loc = rule.get("location") or home
        if not loc:
            continue
        fc = await forecast_for(loc, cfg)
        if fc:
            out[key] = fc
    return out


def _followup_note(rule: dict, episode: int = 0) -> dict:
    """The "did you handle it?" notice a rule sends when nobody acknowledged."""
    followup = rule.get("followup") or {}
    title = followup.get("title") or f"Did you handle: {rule['title']}"
    body = followup.get("note") or f"Did you handle this? {rule['title']}."
    fields = {"rule": rule["title"], "location": (rule.get("location") or {}).get("name") or "Home"}
    note = {
        "category": "weather",
        "kind": f"weather_{rule['kind']}",
        "title": _render(title, fields)[:120],
        "body": _render(body, fields)[:400],
        "priority": 3,
        "tag": f"weather:{rule['id']}:followup",
        "data": {"link": notice_links.link("weather", day="today"), "rule": rule["id"],
                 "followup": True},
    }
    if rule.get("acknowledge"):
        note["actions"] = [_ack_action(rule, episode)]
    return note


async def check_reminders(now: float | None = None) -> int:
    """One round of weather reminders; returns how many notices were sent."""
    from services.common import notify
    from services.execution import weather_bus as bus

    now = now or time.time()
    cfg = await settings()
    units = units_of(cfg)
    rules = [r for r in parse_rules(cfg.get(SETTING_RULES), units) if r["enabled"]]
    meta = await household_meta()
    rules += personal_rules(meta, units)
    if not rules:
        return 0
    forecasts = await _forecasts_for(rules, cfg)
    alerts_by_loc: dict[str, list[dict]] = {}
    warning_locs = {_loc_key(r.get("location")) for r in rules if r.get("kind") == "warning"}
    for key in warning_locs:
        loc = None
        for r in rules:
            if r.get("kind") == "warning" and _loc_key(r.get("location")) == key:
                loc = r.get("location")
                break
        if loc is None:
            loc = await home_location(cfg)
        if loc:
            fetched = await fetch_alerts(loc)
            alerts_by_loc[key] = fetched if isinstance(fetched, list) else []
    r = await _r()
    try:
        raw_state = await r.hgetall(_RULE_STATE) or {}
    except Exception as e:
        log.warning(f"[weather] rule state unreadable; skipping this round: {type(e).__name__}: {e}")
        return 0
    family = await notify.family()
    sent = 0
    original: dict[str, dict] = {}
    current: dict[str, dict] = {}
    for rule in rules:
        key = _loc_key(rule.get("location"))
        forecast = forecasts.get(key)
        if rule.get("kind") != "warning" and (not forecast or forecast.get("stale")):
            continue
        try:
            prev = json.loads(raw_state.get(rule["id"]) or "{}")
        except ValueError:
            prev = {}
        original[rule["id"]] = prev
        note, state = evaluate(rule, forecast, now, prev, alerts=alerts_by_loc.get(key))
        if note and rule.get("quiet_hours") and in_quiet_hours(now):
            # Held, not dropped: the state is left as it was and the next pass
            # outside quiet hours sends it.
            current[rule["id"]] = prev
            continue
        if note:
            people: list[str] = []
            if rule["notify"]:
                people = await _opted_in(rule_recipients(rule, meta, family), "reminders")
                took = await notify.send_many(people, lambda user, note=note: {"user": user, "sender": "execution.weather", **note})
                sent += took
                log.info(f"[weather] {rule['id']} ({rule['kind']}) to {len(people)}: {note['body']}")
                if people and not took:
                    current[rule["id"]] = prev
                    continue  # telemetry took none: leave the state so the next round retries
                state["notified"] = people
            event = {"rule": rule["id"], "kind": rule["kind"], "title": rule["title"], "body": note["body"],
                     "starts_at": note["data"]["starts_at"], "people": people,
                     "origin": f"weather rule {rule['title']}",
                     "location": rule.get("location") or {"name": "Home"}}
            if rule["actions"]:
                await bus.run_actions(rule["actions"], event)
            await bus.publish("alert.started", event)
        current[rule["id"]] = state
    # A rule with a follow-up asks once more when nobody acknowledged.
    for rule in rules:
        state = current.get(rule["id"])
        if state is None or not rule.get("followup") or not rule.get("notify"):
            continue
        due = state.get("followup_due")
        if not due or state.get("followup_sent") or now < float(due):
            continue
        people = state.get("notified") or []
        acked = state.get("acked") or {}
        episode = int(state.get("notified_for") or 0)
        if people and all(int(acked.get(p) or 0) >= episode for p in people):
            state["followup_sent"] = True  # everyone acknowledged
            continue
        note = _followup_note(rule, episode)
        took = await notify.send_many(people, lambda user, note=note: {"user": user, "sender": "execution.weather", **note})
        sent += took
        state["followup_sent"] = True
        log.info(f"[weather] {rule['id']} follow-up to {len(people)}: {note['body']}")
    for rule in rules:
        state = current.get(rule["id"])
        if state is None:
            continue
        if state != original.get(rule["id"]):
            await r.hset(_RULE_STATE, rule["id"], json.dumps(state))
    return sent


# --------------------------------------------------------------------------
# Sampling: the weather and every tracked metric
# --------------------------------------------------------------------------


async def _household_power(states: dict[str, dict]) -> float | None:
    """Total watts of the devices enrolled for power tracking, or None if none report."""
    from services.common.http import get_client
    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET
    from services.execution.handlers.telemetry import power_watts

    async with get_client().get(f"{IDENTITY_SVC_URL.rstrip('/')}/api/telemetry/enroll",
                                headers={"X-Internal-Secret": INTERNAL_SECRET},
                                timeout=aiohttp.ClientTimeout(total=10)) as resp:
        if resp.status != 200:
            return None
        data = await resp.json(content_type=None)
    rows = data.get("enrollments", []) if isinstance(data, dict) else data or []
    total, any_reading = 0.0, False
    for e in rows:
        if not e.get("power_tracking"):
            continue
        watts = power_watts(states.get(e.get("entity_id")), e.get("power_attribute"))
        if watts is not None:
            total += watts
            any_reading = True
    return total if any_reading else None


async def sample(now: float | None = None, forecast: dict | None = None) -> bool:
    """Record one pass in the day store; publishes ``day.completed`` when a day ends."""
    from services.execution import ha_client
    from services.execution import weather_bus as bus
    from services.execution.main import resolve_first_user

    now = now or time.time()
    forecast = forecast or await home_forecast()
    if not forecast:
        return False
    cfg = await settings()
    states: dict[str, dict] = {}
    power: float | None = None
    from services.execution import hardware_router

    hub_url, hub_token = hardware_router.hub_pair(await resolve_first_user() or {})
    if hub_url and hub_token:
        all_states = await ha_client.get_all_states(hub_url, hub_token, account="system account") or []
        states = {s.get("entity_id"): s for s in all_states if isinstance(s, dict)}
        try:
            power = await _household_power(states)
        except Exception as e:
            log.info(f"[weather] household power unavailable: {type(e).__name__}: {e}")
    r = await _r()
    closed = await metrics.sample(r, now=now, forecast=forecast, states=states, power_w=power,
                                  cfg=cfg, interval_s=INTERVAL_S)
    if closed:
        rep = await metrics.report(r, cfg, forecast, units_of(cfg), days=3, now=now)
        row = next((d for d in rep["days"] if d["date"] == closed), None)
        if row:
            await bus.publish("day.completed", row)
    return True


async def energy_report(days: int = 30, now: float | None = None) -> dict:
    """The dashboard's weather-and-energy card (``weather_metrics.energy_view``)."""
    cfg = await settings()
    forecast = await home_forecast(max_age_s=STALE_KEEP_S)
    rep = await metrics.report(await _r(), cfg, forecast, units_of(cfg), days=days, now=now)
    return metrics.energy_view(rep)


# --------------------------------------------------------------------------
# Loop
# --------------------------------------------------------------------------


async def publish_forecast(forecast: dict) -> None:
    """``forecast.updated`` once per fresh fetch, ``condition.changed`` when it changes."""
    from services.execution import weather_bus as bus

    r = await _r()
    fetched = str(forecast.get("fetched_at"))
    if forecast.get("stale") or await r.get(_LAST_FORECAST) == fetched:
        return
    await r.set(_LAST_FORECAST, fetched)
    cur = forecast.get("current") or {}
    today = (forecast.get("daily") or [{}])[0]
    await bus.publish("forecast.updated", {
        "location": forecast.get("location"), "units": forecast.get("units"),
        "temp": cur.get("temp"), "label": cur.get("label"), "icon": cur.get("icon"),
        "high": today.get("high"), "low": today.get("low"), "precip_prob": today.get("precip_prob"),
        "summary": wx.summary_line(forecast),
    })
    previous = await r.get(_LAST_CONDITION)
    if cur.get("icon") and cur["icon"] != previous:
        await r.set(_LAST_CONDITION, cur["icon"])
        if previous:
            await bus.publish("condition.changed", {"from": previous, "to": cur["icon"], "label": cur.get("label"),
                                                    "temp": cur.get("temp"), "kind": cur["icon"]})


async def run_once(now: float | None = None) -> dict:
    forecast = await home_forecast()
    result = {"forecast": bool(forecast), "reminders": 0, "events": 0, "alerts": 0, "outlook": 0,
              "sampled": False}
    if forecast:
        try:
            await publish_forecast(forecast)
        except Exception as e:
            log.warning(f"[weather] forecast events failed: {type(e).__name__}: {e}")
    try:
        result["reminders"] = await check_reminders(now)
    except Exception as e:
        log.warning(f"[weather] reminders failed: {type(e).__name__}: {e}")
    try:
        result["events"] = await check_events(now, forecast)
    except Exception as e:
        log.warning(f"[weather] event notices failed: {type(e).__name__}: {e}")
    alerts = None
    try:
        cfg = await settings()
        loc = await home_location(cfg)
        if loc:
            alerts = await fetch_alerts(loc)
            if alerts is not None:
                result["alerts"] = await check_alerts(now, alerts, cfg=cfg)
    except Exception as e:
        log.warning(f"[weather] warning notices failed: {type(e).__name__}: {e}")
    try:
        result["outlook"] = await check_outlook(now, forecast, alerts)
    except Exception as e:
        log.warning(f"[weather] morning outlook failed: {type(e).__name__}: {e}")
    try:
        result["sampled"] = await sample(now, forecast)
    except Exception as e:
        log.warning(f"[weather] sample failed: {type(e).__name__}: {e}")
    return result


async def weather_loop() -> None:
    await asyncio.sleep(FIRST_PASS_S)
    while True:
        try:
            await run_once()
        except Exception as e:  # keep looping, but never fail silently
            log.warning(f"[weather] pass failed: {type(e).__name__}: {e}")
        await asyncio.sleep(INTERVAL_S)


# --------------------------------------------------------------------------
# HTTP (internal; the app's X-Internal-Secret dependency covers these)
# --------------------------------------------------------------------------

router = APIRouter(prefix="/weather")


@router.get("/forecast")
async def forecast_route(latitude: float | None = None, longitude: float | None = None, name: str | None = None,
                         units: str | None = None, user: str | None = None):
    """The household forecast, one at ``latitude``/``longitude``, or ``user``'s own.

    ``personal`` says whether it is for the person's own place; their place
    failing falls back to the household's.
    """
    cfg = await settings()
    if user and latitude is None:
        fc, personal = await own_forecast(user, cfg)
        if fc:
            return {**fc, "personal": personal}
    if latitude is not None and longitude is not None:
        loc = parse_location({"name": name, "latitude": latitude, "longitude": longitude})
        if not loc:
            raise HTTPException(status_code=422, detail="latitude/longitude out of range")
    else:
        loc = await home_location(cfg)
        if not loc:
            # 404, not 503: nothing to retry until an admin sets a location (the app
            # retries 503s), and the widget explains this case by its status.
            raise HTTPException(status_code=404, detail="No home location: an admin sets Home on Devices > Rooms & places (or, with no home hub, in Admin > Weather reminders)")
    fc = await forecast_for(loc, cfg, units=units if units in wx.UNITS else None)
    if not fc:
        raise HTTPException(status_code=502, detail="The weather service did not answer")
    return {**fc, "personal": False}


@router.get("/heads-up")
async def heads_up_route(user: str | None = None):
    cfg = await settings()
    units = units_of(cfg)
    rules = parse_rules(cfg.get(SETTING_RULES), units)
    meta = await household_meta()
    if user:
        rules += [r for r in personal_rules(meta, units) if r.get("_owner") == user.lower()]
    if not rules:
        return {"items": []}
    forecasts = await _forecasts_for(rules, cfg)
    return {"items": heads_up(rules, forecasts, user, time.time(), meta)}


class WeatherAck(BaseModel):
    rule: str
    episode: int = 0
    user: str


@router.post("/ack")
async def ack_route(body: WeatherAck):
    """A person tapped Acknowledge on a weather reminder.

    The follow-up is suppressed once everyone notified has acknowledged this
    episode. Returns ``{"acknowledged": bool}``.
    """
    rid = str(body.rule or "").strip()[:80]
    user = str(body.user or "").strip().lower()
    if not rid or not user:
        raise HTTPException(status_code=422, detail="rule and user are required")
    r = await _r()
    try:
        state = json.loads(await r.hget(_RULE_STATE, rid) or "{}")
    except (ValueError, TypeError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    acked = state.get("acked")
    acked = dict(acked) if isinstance(acked, dict) else {}
    acked[user] = max(int(acked.get(user) or 0), int(body.episode or 0))
    state["acked"] = acked
    await r.hset(_RULE_STATE, rid, json.dumps(state))
    return {"acknowledged": True}


def _alert_api_shape(alert: dict, *, offset: int, now: float) -> dict:
    label = str(alert.get("event") or "Weather alert").strip() or "Weather alert"
    return {
        "id": str(alert.get("id") or ""),
        "event": label,
        "severity": str(alert.get("severity") or "Unknown"),
        "urgency": str(alert.get("urgency") or ""),
        "headline": str(alert.get("headline") or ""),
        "description": str(alert.get("description") or ""),
        "instruction": str(alert.get("instruction") or ""),
        "area": str(alert.get("area") or ""),
        "onset": alert.get("onset"),
        "ends": alert.get("ends"),
        "title": _alert_title(alert),
        "body": _alert_body(alert, offset=offset, now=now),
        "cancelled": bool(alert.get("cancelled")),
        "link": notice_links.link("weather", alert=str(alert.get("id") or "")).get("href"),
    }


@router.get("/alerts")
async def alerts_route(user: str | None = None):
    """Active official weather alerts for the home location, with full detail."""
    now = time.time()
    cfg = await settings()
    loc = await home_location(cfg)
    if not loc:
        return {"items": []}
    alerts = await fetch_alerts(loc)
    if alerts is None:
        return {"items": [], "unavailable": True}
    forecast = await home_forecast(max_age_s=STALE_KEEP_S)
    offset = _offset(forecast) if forecast else 0
    items = [_alert_api_shape(a, offset=offset, now=now) for a in alerts if not a.get("cancelled")]
    items.sort(key=lambda a: (-_SEVERITY_RANK.get(str(a.get("severity")), 0), str(a.get("event") or "")))
    return {"items": items}


@router.get("/context")
async def context_route():
    fc = await home_forecast()
    if not fc:
        return {"text": "", "summary": ""}
    return {"text": wx.context_text(fc), "summary": wx.summary_line(fc), "stale": bool(fc.get("stale"))}


@router.get("/answer")
async def answer_route(q: str, user: str | None = None):
    """A spoken answer to a plain weather question, from the cached forecast:
    the person's own place when they set one, else the household's.
    ``{"text": ""}`` means "not one to answer here" and the caller asks the model."""
    if not wx.weather_question(q):
        return {"text": ""}
    fc = None
    if user and user != "household":
        cfg = await settings()
        fc, _personal = await own_forecast(user, cfg)
    if not fc:
        fc = await home_forecast()
    return {"text": wx.answer_weather(fc or {}, q)}


@router.get("/energy")
async def energy_route(days: int = 30):
    return await energy_report(days)


@router.get("/correlations")
async def correlations_route(days: int = 60, metric: str | None = None):
    """Every metric (or one) against the weather: daily rows, fits, insights, projections."""
    cfg = await settings()
    forecast = await home_forecast(max_age_s=STALE_KEEP_S)
    try:
        return await metrics.report(await _r(), cfg, forecast, units_of(cfg), days=days, metric=metric)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"No metric named {metric!r}") from None


@router.get("/day/{date}")
async def day_route(date: str):
    """One day's observed weather and every metric recorded that day."""
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
        raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD")
    cfg = await settings()
    r = await _r()
    h = await r.hgetall(f"{metrics.DAY_PREFIX}{date}")
    if not h:
        raise HTTPException(status_code=404, detail="Nothing recorded that day")
    return metrics.day_row(date, h, units_of(cfg), await metrics.definitions(cfg, r))


class MetricPush(BaseModel):
    name: str
    value: float
    ts: float | None = None
    agg: str = "sum"
    label: str | None = None
    unit: str | None = None
    span_s: float | None = None


@router.post("/metrics")
async def push_metric_route(body: MetricPush):
    """Any service records a value to be analysed against the weather."""
    try:
        day = await metrics.push(await _r(), body.name, body.value, ts=body.ts, agg=body.agg,
                                 label=body.label, unit=body.unit, span_s=body.span_s)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return {"ok": True, "day": day}


@router.get("/metrics")
async def metrics_route():
    return {"metrics": list((await metrics.definitions(await settings(), await _r())).values())}


@router.get("/events")
async def events_route(after: str = "-", count: int = 100):
    """Events after a stream id, oldest first (for services without Redis access)."""
    from services.execution import weather_bus as bus

    return {"events": await bus.read(after, count)}


@router.get("/integrations")
async def integrations_route():
    """What a hook, an action or a metric may name, for the admin screen."""
    from services.execution import weather_bus as bus

    return {
        "events": list(bus.EVENTS),
        "services": sorted(bus.known_services()),
        "metric_modes": list(metrics.MODES),
        "metric_aggs": list(metrics.AGGS),
        "kinds": list(KINDS),
        "event_kinds": list(EVENT_KINDS),
        "alert_providers": list(ALERT_PROVIDERS),
        "stream": bus.STREAM,
    }


class TestReminder(BaseModel):
    rule: dict
    user: str


@router.post("/reminders/test")
async def test_reminder(body: TestReminder):
    """Send one rule's notice to one person now, as if it had triggered.

    When the forecast has nothing for the rule, the notice says so, so the
    admin still sees how it arrives.
    """
    from services.common import notify

    cfg = await settings()
    rules = parse_rules(json.dumps([body.rule]), units_of(cfg))
    if not rules:
        raise HTTPException(status_code=422, detail="Not a valid weather reminder")
    rule = {**rules[0], "enabled": True}
    loc = rule.get("location") or await home_location(cfg)
    forecast = await forecast_for(loc, cfg) if loc else None
    if not forecast:
        raise HTTPException(status_code=502, detail="The weather service did not answer")
    now = time.time()
    hits = _hits(rule, forecast, now)
    body_text = _body(rule, hits, forecast, now) if hits else f"Nothing in the next {rule['hours']} h would send this right now."
    ok = await notify.send({
        "user": body.user.strip().lower(), "category": "weather", "kind": f"weather_{rule['kind']}",
        "title": f"Test: {rule['title']}"[:120], "body": body_text[:400], "priority": 3,
        "tag": f"weather:test:{rule['id']}", "data": {"link": notice_links.link("weather", day="today")},
        "sender": "execution.weather",
    })
    return {"sent": ok, "would_trigger": bool(hits), "body": body_text}
