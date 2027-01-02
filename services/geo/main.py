# services/geo/main.py
"""SharedLLM `geo` service: Life360-style family location (wraps Home Assistant).

Backend: Home Assistant (e.g. https://ha.example.com:8095). Reads `person` /
`device_tracker` / `zone` entity states via the HA REST API (token resolved at
boot by services.config.resolve_runtime_config into HA_URL / HA_TOKEN), exposes
them as GeoJSON for a MapLibre client, and accepts location pushes via the HA
`device_tracker.see` service.

Design + rationale: see S26-Setup/geo-service/README.md and
docs/GEO_SERVICE.md. OSM = data, MapLibre = renderer. Traccar is the documented
upgrade path if HA's sharing/geofence UX proves insufficient.
"""
import asyncio
import contextlib
import json
import logging
import math
import os
import re
import time
import urllib.parse
from collections import OrderedDict
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import aiohttp
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import AliasChoices, BaseModel, Field

from services.common import device_noun, notify
from services.common import household_tz as _household_tz_mod
from services.common.http import get_client, get_client_insecure
from services.common.logging_utils import warn_periodically
from services.common.secrets import secret_matches
from services.config import (
    HA_TOKEN,
    HA_URL,
    IDENTITY_SVC_URL,
    INTERNAL_SECRET,
    NOMINATIM_URL,
    OSRM_FOOT_URL,
    OSRM_URL,
    REDIS_URL,
)
from services.geo import (
    achievements,
    allowances,
    day_history,
    directions,
    driving,
    event_feed,
    heading,
    health_notices,
    hub_places,
    map_match,
    map_regions,
    metric_history,
    nearby_places,
    person_watches,
    place_reminders,
    place_search,
    proximity,
    safety,
    step_history,
    vehicle_bluetooth,
    visits,
    workout_import,
    zip_state,
)
from services.geo.auto_workouts import detect_auto_workouts
from services.shared.info_endpoint import info_router

try:
    import redis.asyncio as aioredis
except ImportError:
    aioredis = None

_STATIC = Path(__file__).resolve().parent / "static"

#: Tasks started and not awaited; the loop holds only a weak reference, so an
#: unreferenced task can be collected mid-run.
_BACKGROUND_TASKS: set[asyncio.Task] = set()


def _spawn(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


def _verify_internal_secret(header_secret: str | None) -> bool:
    # Constant-time, and closed when the secret is unset. This used to return
    # True for every caller when INTERNAL_SECRET was empty, which made the
    # service open to anything that could reach its port.
    # Header only: the secret used to be accepted as a ?x_internal_secret= query
    # parameter too, which puts the household's master secret in access logs.
    return secret_matches(header_secret, INTERNAL_SECRET)

# Without this the root logger stays at WARNING and every trip start, finish,
# discarded phantom and dropped position jump was silently thrown away.
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
log = logging.getLogger(__name__)

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("geo")

_START_TIME = time.time()
_redis = None


async def get_redis():
    global _redis
    if _redis is None and REDIS_URL and aioredis is not None:
        try:
            _redis = aioredis.from_url(REDIS_URL, decode_responses=True)
            await _redis.ping()
            log.info("[Geo] Redis connected")
        except Exception as e:
            log.warning(f"[Geo] Redis connection failed: {e}")
            _redis = None
    return _redis


@asynccontextmanager
async def lifespan(app: FastAPI):
    from services import config as _config
    from services.config import resolve_runtime_config
    await resolve_runtime_config()
    # The names imported above hold the .env values; Identity's settings (ha_url,
    # ha_token, osrm_url, osrm_foot_url, nominatim_url) are only known now, once.
    global HA_URL, HA_TOKEN, OSRM_URL, OSRM_FOOT_URL, NOMINATIM_URL
    HA_URL, HA_TOKEN = _config.HA_URL, _config.HA_TOKEN
    if _config.OSRM_URL:
        OSRM_URL = _config.OSRM_URL
    if _config.OSRM_FOOT_URL:
        OSRM_FOOT_URL = _config.OSRM_FOOT_URL
    if _config.NOMINATIM_URL:
        NOMINATIM_URL = _config.NOMINATIM_URL
    log.info("[Geo] runtime config resolved (home hub: %s)", _hub_kind() or "none set up")
    global APP_TIMEZONE
    if not (os.environ.get("APP_TIMEZONE") or "").strip():
        resolved = await _household_tz_mod.startup("geo", required=True)
        if resolved:
            APP_TIMEZONE = resolved[0]
    else:
        log.info("geo: time zone %s (from APP_TIMEZONE, overriding the household zone)", APP_TIMEZONE)
    await get_redis()
    sweeper = asyncio.create_task(_idle_trip_sweeper())
    notices = asyncio.create_task(_notice_sweeper())
    fuel_prices = asyncio.create_task(_fuel_price_sweeper())
    auto_workouts = asyncio.create_task(_auto_workout_sweeper())
    places_move = asyncio.create_task(_move_places_to_homehub())
    yield
    places_move.cancel()
    sweeper.cancel()
    notices.cancel()
    fuel_prices.cancel()
    auto_workouts.cancel()
    with contextlib.suppress(Exception):
        await nearby_places.close()
    global _redis
    if _redis is not None:
        with contextlib.suppress(Exception):
            await _redis.aclose()


from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(title="SOA Geo Service", lifespan=lifespan)


@app.middleware("http")
async def require_internal_secret_middleware(request: Request, call_next):
    """Reject any request that is not service-to-service.

    Geo is published on its own host port as well as behind the gateway, so
    "the gateway checks auth" was never actually true: a handful of routes
    (``/trips``, ``/workouts``, ``/people``, ``/zones``, ``GET /vehicles``)
    verified nothing and handed back live household locations, trip histories
    and step data to anyone who could reach the port.

    This closes the whole class at the edge instead of per-route, so a route
    added later is protected by default rather than by remembering. Per-route
    consent (whose data, opt-in) is still enforced by ``_require_may_view``.

    Only ``/health`` is exempt -- it is the container healthcheck and carries
    no data.
    """
    if request.url.path.rstrip("/") == "/health":
        return await call_next(request)
    secret = request.headers.get("X-Internal-Secret")
    if not _verify_internal_secret(secret):
        return JSONResponse(
            status_code=403, content={"detail": "Forbidden"}
        )
    return await call_next(request)
app.include_router(info_router)


@app.get("/")
def index():
    """Serve the MapLibre family-location web client."""
    return FileResponse(_STATIC / "index.html")


def _hub_target() -> tuple[str, str] | None:
    """(base URL, token) for zones, people, history and location updates.

    The household HA token with HA_URL while one is configured; otherwise the
    hub's own login, which only ever goes to HOMEHUB_URL (never to HA_URL,
    which may be a real Home Assistant). Removing HA_TOKEN must not take
    zones, people and arrivals down with it.
    """
    from services.common.hub_login import hub_login

    login = hub_login({"ha_url": HA_URL, "ha_token": HA_TOKEN})
    return (login[0].rstrip("/"), login[1]) if login else None


def _hub_kind() -> str | None:
    """"home_assistant", "homehub", or None when neither integration is set up."""
    from services.common.hub_login import has_own_login, stack_login

    if has_own_login({"ha_url": HA_URL, "ha_token": HA_TOKEN}):
        return "home_assistant"
    return "homehub" if stack_login() is not None else None


def _require_hub() -> tuple[str, str]:
    """``_hub_target()``, or a clear 503 when no home hub is set up at all."""
    target = _hub_target()
    if not target:
        from services.common.hub_login import NO_HUB_MESSAGE

        raise HTTPException(status_code=503, detail=NO_HUB_MESSAGE)
    return target


def _hub_base() -> str:
    return _require_hub()[0]


def _ha_headers() -> dict:
    return {"Authorization": f"Bearer {_require_hub()[1]}", "Content-Type": "application/json"}


def _entity_to_feature(entity_id: str, state: dict) -> dict | None:
    """Convert an HA entity state dict into a GeoJSON Feature (or None)."""
    attrs = state.get("attributes", {})
    lat = attrs.get("latitude")
    lon = attrs.get("longitude")
    if lat is None or lon is None:
        return None
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {
            "entity_id": entity_id,
            "state": state.get("state"),
            "friendly_name": attrs.get("friendly_name", entity_id),
            "radius": attrs.get("radius", 100),
            "gps_accuracy": attrs.get("gps_accuracy"),
            "speed": attrs.get("speed"),
            "course": attrs.get("course") or attrs.get("bearing"),
            "battery": attrs.get("battery_level") or attrs.get("battery"),
            "source_type": attrs.get("source_type"),
            "in_zones": attrs.get("in_zones"),
            "activity": attrs.get("activity"),
            # The phone's charging state and next alarm (Jarvis's own fixes only).
            **{k: attrs.get(k) for k in PHONE_STATUS_ATTRS},
            # The hub's Bluetooth room detection (person.* only); the gateway keeps it only for
            # viewers who may see that person's room.
            **({k: attrs[k] for k in ("room", "room_area_id") if k in attrs}
               if entity_id.startswith("person.") else {}),
            "last_updated": state.get("last_updated") or state.get("last_changed"),
        },
    }


async def _ha_get_states() -> list:
    base, headers = _hub_base(), _ha_headers()
    async with get_client_insecure() as client, client.get(f"{base}/api/states", headers=headers) as resp:
        if resp.status != 200:
            raise HTTPException(status_code=502, detail=f"HA returned {resp.status}")
        return await resp.json()


def _filter_entities(states: list, domain: str) -> list:
    out = [s for s in states if s.get("entity_id", "").startswith(f"{domain}.")]
    if domain == "zone":
        # The hub mirrors the family's saved places as zones (``source: geo``) for its automations;
        # geo already knows those places as ``place.<id>``, so the mirror is not a second zone here.
        out = [s for s in out if (s.get("attributes") or {}).get("source") != "geo"]
    return out


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "geo",
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "start_time": _START_TIME,
        "ha_configured": _hub_target() is not None,
    }


@app.get("/people")
async def get_people(
    viewer: str | None = None,
    is_admin: str | None = None,
    source: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Person + device_tracker entities as a GeoJSON FeatureCollection.

    ``source=jarvis`` skips Home Assistant and answers from Jarvis's own fixes.
    homehub asks for that: it now plays HA's part, so reading its states back
    here would only echo its own trackers instead of the phones' positions.

    This returns the *live* position of everyone in the house. It previously had
    no authentication at all and geo is published on its own host port, so the
    whole family's live location was readable by anything that could reach the
    port. It now requires the internal secret, and drops any person whose
    entity does not map to a user who has opted into being visible.

    An entity with no matching user (``person.alex_phone``, say) is kept for
    admins and dropped otherwise: we cannot prove consent for a row we cannot
    attribute to a user.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    clean_viewer = (viewer or "").split(".")[-1].strip().lower()

    visible: set[str] | None = None
    if not _is_privileged_viewer(viewer, is_admin):
        visible = {clean_viewer}
        sharing = await _fetch_activity_sharing()
        for entry in sharing.get("users", []):
            name = str(entry.get("username", "")).strip().lower()
            if not name or not entry.get("enabled"):
                continue
            if entry.get("audience") == "circle":
                visible.add(name)
                continue
            allowed = [str(u).strip().lower() for u in entry.get("user_ids", [])]
            if clean_viewer in allowed:
                visible.add(name)

    # Adults who paused location sharing are hidden from everyone else,
    # admins included.
    paused = {
        str(e.get("username", "")).strip().lower()
        for e in (await _fetch_activity_sharing()).get("users", [])
        if e.get("paused")
    } - {clean_viewer}

    if (source or "").lower() == "jarvis":
        source = "jarvis"
        entities = await _people_from_history()
    else:
        source = "home_assistant"
        try:
            states = await _ha_get_states()
            entities = _filter_entities(states, "person") + _filter_entities(states, "device_tracker")
        except Exception as e:
            # Home Assistant down: everyone's phone still reports to geo first
            # (/record keeps the point before forwarding it to HA), so the people
            # map is built from Jarvis's own breadcrumbs instead of failing.
            log.warning(f"[Geo] /people: Home Assistant unavailable ({getattr(e, 'detail', e)}); using Jarvis's own fixes")
            entities = await _people_from_history()
            source = "jarvis"
    features = []
    for s in entities:
        if visible is not None and not _entity_belongs_to(s.get("entity_id") or "", visible):
            continue
        if paused and _entity_belongs_to(s.get("entity_id") or "", paused):
            continue
        f = _entity_to_feature(s["entity_id"], s)
        if f:
            features.append(f)
    return {"type": "FeatureCollection", "features": features, "source": source}


#: A breadcrumb older than this is not shown as where someone is.
PEOPLE_FALLBACK_MAX_AGE_S = 24 * 3600

#: The companion app's battery_state and charger_type values; anything else is dropped.
BATTERY_STATES = ("charging", "discharging", "full", "not_charging")
CHARGER_TYPES = ("ac", "usb", "wireless", "dock", "none")
#: What /people says about a phone's charging and next alarm, next to battery_level.
PHONE_STATUS_ATTRS = ("battery_state", "charger_type", "is_charging", "next_alarm", "next_alarm_ms",
                      "next_alarm_package")


def phone_status(
    charging: bool | None = None,
    battery_state: str | None = None,
    charger_type: str | None = None,
    next_alarm_ms: int | None = None,
    next_alarm_package: str | None = None,
) -> dict:
    """A phone's charging state and next alarm as stored on a breadcrumb (short keys).

    ``bst`` battery state, ``plg`` charger type, ``ich`` is charging, ``alm``
    the next alarm in epoch ms (0: none set) and ``alp`` the app that set it.
    A field the phone did not send is left out, so an older app (none of them)
    stores nothing and the sensors keep showing "unknown" rather than a guess.
    """
    out: dict = {}
    if battery_state is not None:
        state = str(battery_state).strip().lower()
        if state in BATTERY_STATES:
            out["bst"] = state
        else:
            log.warning(f"[Geo] Dropped battery_state {battery_state!r}: not one of {', '.join(BATTERY_STATES)}")
    if charger_type is not None:
        plug = str(charger_type).strip().lower()
        if plug in CHARGER_TYPES:
            out["plg"] = plug
        else:
            log.warning(f"[Geo] Dropped charger_type {charger_type!r}: not one of {', '.join(CHARGER_TYPES)}")
    if "bst" in out:
        # HA's is_charging: charging, or full while still on the charger.
        out["ich"] = out["bst"] in ("charging", "full")
    elif charging is not None:
        out["ich"] = bool(charging)
    if next_alarm_ms is not None:
        if next_alarm_ms >= 0:
            out["alm"] = int(next_alarm_ms)
            if next_alarm_ms > 0 and next_alarm_package:
                out["alp"] = str(next_alarm_package)[:200]
        else:
            log.warning(f"[Geo] Dropped next_alarm_ms {next_alarm_ms!r}: must be epoch ms, or 0 for no alarm")
    return out


def phone_status_attrs(status: dict) -> dict:
    """The stored short keys as /people's attributes (``next_alarm`` is ISO 8601, UTC)."""
    alarm_ms = status.get("alm")
    return {
        "battery_state": status.get("bst"),
        "charger_type": status.get("plg"),
        "is_charging": status.get("ich"),
        "next_alarm": datetime.fromtimestamp(alarm_ms / 1000, tz=UTC).isoformat() if alarm_ms else None,
        "next_alarm_ms": alarm_ms,
        "next_alarm_package": status.get("alp"),
    }


def _status_key(clean_id: str) -> str:
    return f"geo:phone_status:{clean_id}"


async def _save_phone_status(r, entity_id: str, status: dict, ts: float | None) -> None:
    """Keep the newest status per user, apart from the breadcrumbs.

    A status report rides whatever fix the phone holds, and that fix may not
    become a breadcrumb (too coarse, or a re-sent fix). Plugging in must still
    show, so the status is kept on its own; a report older than the one held
    (the phone's offline queue) does not overwrite it.
    """
    if not r or not status:
        return
    clean_id = entity_id.split(".")[-1].lower()
    t = float(ts or time.time())
    try:
        raw = await r.get(_status_key(clean_id))
        held = json.loads(raw) if raw else None
        if held and float(held.get("t") or 0) > t:
            return
        await r.set(_status_key(clean_id), json.dumps({**status, "t": t}), ex=30 * 86400)
    except Exception as e:
        log.warning(f"[Geo] Failed to save phone status ({clean_id}): {e}")


async def _people_from_history() -> list[dict]:
    """HA-shaped person states from the latest breadcrumb of each user (no HA needed)."""
    r = await get_redis()
    if not r:
        return []
    now = time.time()
    out: list[dict] = []
    async for key in r.scan_iter(match="geo:history:*"):
        user = key.split("geo:history:", 1)[1]
        if "." in user or ":" in user:
            continue  # the entity-id copy of the same history (geo:history:person.x)
        last = await r.zrevrange(key, 0, 0)
        if not last:
            continue
        try:
            point = json.loads(last[0])
        except (TypeError, ValueError):
            continue
        ts = float(point.get("t") or 0)
        if now - ts > PEOPLE_FALLBACK_MAX_AGE_S:
            continue
        zone = "not_home"
        raw_zone = await r.get(f"geo:zone_state:{user}")
        if raw_zone:
            with contextlib.suppress(TypeError, ValueError):
                # A private place is its owner's: everyone else just sees "away".
                zone = str(hub_places.public_zone_id(json.loads(raw_zone).get("zone")) or zone).split(".")[-1]
        when = datetime.fromtimestamp(ts, tz=UTC).isoformat()
        status = {k: point[k] for k in ("bst", "plg", "ich", "alm", "alp") if k in point}
        with contextlib.suppress(TypeError, ValueError):
            saved = await r.get(_status_key(user))
            if saved:
                status = json.loads(saved)
        out.append({
            "entity_id": f"person.{user}",
            "state": zone,
            "last_updated": when,
            "attributes": {
                "friendly_name": user.replace("_", " ").title(),
                "latitude": point.get("lat"),
                "longitude": point.get("lon"),
                "gps_accuracy": point.get("acc"),
                "speed": point.get("spd"),
                "course": point.get("brg"),
                "battery_level": point.get("bat"),
                "activity": point.get("act"),  # the phone's activity recognition; homehub's detected_activity
                **phone_status_attrs(status),
                "source_type": "jarvis",
            },
        })
    return out


def _entity_belongs_to(entity_id: str, usernames: set[str]) -> bool:
    """True when a HA person/device_tracker entity maps to one of `usernames`.

    Matches on any underscore-separated token of the object id so
    ``person.alex_phone``, ``device_tracker.alex`` and ``person.alex``
    all attribute to ``alex``. Deliberately does not substring-match, which
    would let ``person.michelle_phone`` match a user named ``mich``.
    """
    obj = entity_id.split(".", 1)[-1].lower()
    tokens = {t for t in obj.replace("-", "_").split("_") if t}
    return bool(tokens & usernames)


@app.get("/android_auto")
async def get_android_auto(
    user_id: str | None = None,
    viewer: str | None = None,
    is_admin: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Android Auto / detected-activity status from the HA companion sensors.

    Finds `binary_sensor.*_android_auto` (and optional `*detected_activity*`)
    for the given user (or every phone if user_id is omitted).

    These sensors reveal who is home and what they are doing, so this requires
    the internal secret and the same opt-in visibility as /people.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    if user_id:
        user_id = await _require_may_view(viewer, user_id, is_admin)
    elif not _is_privileged_viewer(viewer, is_admin):
        # "every phone" is an all-users view: scope it to the caller unless
        # they are privileged.
        user_id = (viewer or "").split(".")[-1].strip().lower()
        if not user_id:
            raise HTTPException(status_code=401, detail="Authentication required")
    try:
        states = await _ha_get_states()
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"HA error: {e}") from e

    needle = (user_id or "").split(".")[-1].lower().replace("-", "_")
    autos = []
    activities = []
    for s in states:
        eid = (s.get("entity_id") or "").lower()
        if eid.startswith("binary_sensor.") and "android_auto" in eid:
            # still include unnamed/ambiguous sensors when user omitted
            if needle and needle not in eid and needle.replace("_", "") not in eid.replace("_", "") and user_id:
                continue
            attrs = s.get("attributes") or {}
            autos.append({
                "entity_id": s.get("entity_id"),
                "state": s.get("state"),
                "connection_type": attrs.get("connection_type"),
                "friendly_name": attrs.get("friendly_name"),
                "last_updated": s.get("last_updated") or s.get("last_changed"),
            })
        elif eid.startswith("sensor.") and "detected_activity" in eid:
            if needle and needle not in eid and user_id:
                continue
            attrs = s.get("attributes") or {}
            activities.append({
                "entity_id": s.get("entity_id"),
                "state": s.get("state"),
                "friendly_name": attrs.get("friendly_name"),
                "last_updated": s.get("last_updated") or s.get("last_changed"),
            })
    return {
        "user_id": user_id,
        "android_auto": autos,
        "detected_activity": activities,
        "in_android_auto": any((a.get("state") or "").lower() == "on" for a in autos),
    }


@app.get("/zones")
async def get_zones(viewer: str | None = Query(None)):
    """The family's places as a GeoJSON FeatureCollection, from HomeHub (the only store of places):
    Home, the drawn zones and the places saved from Wander. With ``viewer`` (the gateway always passes
    the person) someone else's private place is left out; without it (a service) every place is.

    With no HomeHub set up there are no places: ``hub_zones: "unavailable"`` and the reason, nothing
    called. A HomeHub that is set up but failing still errors.
    """
    try:
        zones = await hub_places.fetch_all()
    except hub_places.PlacesUnavailable as exc:
        if hub_places.stack_login() is not None:
            raise HTTPException(status_code=exc.status, detail=str(exc)) from None
        return {"type": "FeatureCollection", "features": [], "hub_zones": "unavailable", "message": str(exc)}
    _remember_zones(zones)
    shown = hub_places.for_person(zones, viewer) if viewer else zones
    features = []
    for z in shown:
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [z["longitude"], z["latitude"]]},
            "properties": {
                "entity_id": z["entity_id"],
                "id": z["id"],
                "friendly_name": z["name"],
                "latitude": z["latitude"],
                "longitude": z["longitude"],
                "radius": z["radius"],
                "passive": z["passive"],
                "custom": z["custom"],
                "owner": z["owner"] or "",
                "scope": "user" if z["private"] else "family",
                "important": z["important"],
                "notify": z["notify"],
                **({"icon": z["pin"]} if z["pin"] else {}),
            },
        })
    return {"type": "FeatureCollection", "features": features, "hub_zones": "available"}


@app.post("/zones/refresh")
async def refresh_zones():
    """Read the places from HomeHub again now (the gateway calls this after a place changes)."""
    _zone_cache["at"] = 0.0
    return {"zones": len(await _zones_cached())}


async def _move_places_to_homehub() -> None:
    """Once, at start: the places geo used to keep move into HomeHub (``hub_places.migrate``).
    Tried again every few minutes while HomeHub cannot take them; geo's own copy is never touched."""
    from services.common.hub_login import stack_login

    while True:
        try:
            r = await get_redis()
            if r is not None:
                if stack_login() is None:
                    if await r.hlen(hub_places.LEGACY_PLACES_KEY) or await r.hlen(hub_places.LEGACY_SETTINGS_KEY):
                        log.warning("[Geo] saved places wait for HomeHub: it is not set up, so they are not "
                                    "moved and not in use (geo's copy is kept)")
                    return
                if await hub_places.migrate(r, time.time()) is not None:
                    _zone_cache["at"] = 0.0
                return
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.warning("[Geo] moving saved places to HomeHub failed, will try again: %s", exc)
        await asyncio.sleep(PLACES_MOVE_RETRY_S)


# Place reminders ("remind me when I get home"): personal, fired by the
# person's own arrivals and departures (services/geo/place_reminders.py).
# The gateway pins ``user`` to the caller; these routes trust only it.

def _place_reminder_user(user: str) -> str:
    clean = (user or "").strip().lower()
    if not re.fullmatch(r"[a-z0-9_.-]{1,64}", clean):
        raise HTTPException(status_code=422, detail="user is required")
    return clean


@app.get("/place-reminders")
async def get_place_reminders(
    user: str,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    return {"reminders": await place_reminders.list_for(r, _place_reminder_user(user))}


@app.post("/place-reminders")
async def post_place_reminder(
    user: str,
    body: dict,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    owner = _place_reminder_user(user)
    try:
        reminder = place_reminders.validate(body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    # Only a place the person has (the family's, or their own private one): a
    # reminder on a zone that does not exist would wait forever.
    try:
        zones = {z["entity_id"]: z for z in hub_places.for_person(await _zones(), owner)}
    except hub_places.PlacesUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    zone = zones.get(reminder["zone"])
    if not zone:
        raise HTTPException(status_code=422, detail="That place is not one of the family's places")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    try:
        entry = await place_reminders.add(r, owner, reminder, zone["name"])
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return {"reminder": entry}


@app.delete("/place-reminders/{reminder_id}")
async def delete_place_reminder(
    reminder_id: str,
    user: str,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    if not await place_reminders.remove(r, _place_reminder_user(user), reminder_id):
        raise HTTPException(status_code=404, detail="No such place reminder (it may have gone off already)")
    return {"removed": reminder_id}


# Person watches ("tell me when Ava gets home"): a viewer watches someone
# else's movements (services/geo/person_watches.py). The gateway pins ``user``
# to the caller; these routes trust only it.

@app.get("/person-watches")
async def get_person_watches(
    user: str,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    return {"watches": await person_watches.list_for(r, _place_reminder_user(user))}


@app.post("/person-watches")
async def post_person_watch(
    user: str,
    body: dict,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    watcher = _place_reminder_user(user)
    try:
        watch = person_watches.validate(body)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    # Only someone this viewer may see, and only a household zone: a watch on
    # a place that does not exist, or on a person they cannot see, would wait
    # forever or tell on someone it should not.
    if not await _viewer_may_see(watcher, watch["person"]):
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        zones = {z["entity_id"]: z for z in hub_places.family(await _zones())}
    except hub_places.PlacesUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from None
    zone = zones.get(watch["zone"])
    if not zone:
        raise HTTPException(status_code=422, detail="That place is not one of the family's places")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    try:
        entry = await person_watches.add(
            r, watcher, watch, zone["name"], ZoneInfo(APP_TIMEZONE), time.time(),
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    return {"watch": entry}


@app.delete("/person-watches/{watch_id}")
async def delete_person_watch(
    watch_id: str,
    user: str,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    if not await person_watches.remove(r, _place_reminder_user(user), watch_id):
        raise HTTPException(status_code=404, detail="No such person watch (it may have gone off already)")
    return {"removed": watch_id}


@app.get("/visit-suggestions")
async def get_visit_suggestions(
    user: str,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Spots this person has stayed at long enough, twice or more, to be worth saving."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    who = _place_reminder_user(user)
    named = []
    for spot in await visits.suggestions(r, who):
        named.append({**spot, "place": await _resolve_place_name_cached(spot["lat"], spot["lon"])})
    return {"suggestions": named}


@app.post("/visit-suggestions/dismiss")
async def dismiss_visit_suggestion(
    user: str,
    body: dict,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Stop suggesting this spot (the person said no)."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    lat, lon = body.get("lat"), body.get("lon")
    if not isinstance(lat, (int, float)) or isinstance(lat, bool) or not isinstance(lon, (int, float)) or isinstance(lon, bool):
        raise HTTPException(status_code=422, detail="lat and lon are required")
    if not await visits.dismiss(r, _place_reminder_user(user), float(lat), float(lon)):
        raise HTTPException(status_code=404, detail="No such place suggestion")
    return {"dismissed": True}


@app.get("/people/{entity_id:path}/history")
async def get_history(entity_id: str, samples: int = Query(200, ge=1, le=2000)):
    """Location history for a person/device_tracker from HA Recorder.

    HA returns a list of [state, attributes, last_changed] rows; we extract the
    lat/lon points for trip replay.
    """
    url = f"{_hub_base()}/api/history/period"
    # Not minimal_response: HA's REST answer then drops the attributes (the position) after the first row.
    params = {"filter_entity_id": entity_id, "significant_changes_only": "true"}
    async with get_client_insecure() as client, client.get(url, headers=_ha_headers(), params=params) as resp:
        if resp.status != 200:
            raise HTTPException(status_code=502, detail=f"HA returned {resp.status}")
        data = await resp.json()
    points = []
    for row in (data[0] if isinstance(data, list) and data else []):
        attrs = row.get("attributes") or row.get("a") or {}
        lat = attrs.get("latitude")
        lon = attrs.get("longitude")
        if lat is not None and lon is not None:
            points.append({"t": row.get("lu") or row.get("last_updated"), "lat": lat, "lon": lon})
        if len(points) >= samples:
            break
    return {"entity_id": entity_id, "points": points}


@app.post("/driving-events")
async def post_driving_event(body: dict):
    """One driving event from a person's phone (the gateway names the person)."""
    user = str(body.get("user") or "").split(".")[-1].strip().lower()
    entry = driving.clean_event(body.get("event"), body.get("detail"))
    if not user or entry is None:
        raise HTTPException(status_code=422, detail="Not a driving event")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Store unavailable")
    await driving.add(r, user, entry)
    return {"status": "SUCCESS"}


@app.get("/people/{user}/driving")
async def get_driver_report(
    user: str,
    days: int = Query(7, ge=1, le=90),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """The driver report: drives, miles, top speed and the phone's driving
    events (hard braking, rapid acceleration, over 80 mph, phone in use) over
    the last ``days``. Same consent as the person's location."""
    clean = await _require_may_view(viewer, user, is_admin)
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Store unavailable")
    end = time.time()
    start = end - days * 86400
    trips = []
    for tid in await r.zrangebyscore(f"geo:trips:user:{clean}", start, end):
        raw = await r.get(f"geo:trip:{tid}")
        if raw:
            with contextlib.suppress(ValueError):
                trip = json.loads(raw)
                if not _is_phantom_trip(trip):
                    trips.append(trip)
    return {"user": clean, **driving.report(trips, await driving.between(r, clean, start, end), days)}


#: How long a computed heading is cached per person in Redis: the answer
#: only changes when the person's fixes change.
HEADING_CACHE_S = 60


async def _heading_window_fixes(r, clean: str, now: float) -> list[dict]:
    """The person's fixes in the last ``heading.FIX_WINDOW_S``, oldest first.

    The zset score is the fix time; the member is the JSON fix, so the
    window is read from the scores and each fix is re-checked against it."""
    key = f"geo:history:{clean}"
    window_start = now - heading.FIX_WINDOW_S
    raw = await r.zrangebyscore(key, window_start, now)
    fixes = []
    for member in raw:
        try:
            fix = json.loads(member if isinstance(member, str) else member.decode())
        except (ValueError, AttributeError):
            continue
        t = float(fix.get("t", 0) or 0)
        if window_start <= t <= now:
            fixes.append(fix)
    fixes.sort(key=lambda f: float(f.get("t", 0) or 0))
    return fixes


async def _heading_places(clean: str, viewer: str | None, is_admin: str | None) -> tuple[list[dict], str]:
    """The places a heading may point at, home first, and the scope they
    were chosen under ("own" or "family"), which keys the cache.

    A private place is only usable when the viewer is the person or a
    privileged caller, so no private place is ever named on someone
    else's behalf."""
    zones = await _zones_cached()
    viewer_clean = (viewer or "").split(".")[-1].strip().lower()
    can_see_private = _is_privileged_viewer(viewer, is_admin) or viewer_clean == clean
    places = hub_places.for_person(zones, clean) if can_see_private else hub_places.family(zones)
    return heading.order_places(places), ("own" if can_see_private else "family")


async def _heading_route_between(a: tuple[float, float], b: tuple[float, float]) -> dict | None:
    """The road route from ``a`` to ``b``, or None when there is none."""
    server, profile, _ = eta_route(None)
    return await map_match.route(a, b, server, profile=profile)


#: At most this many places are checked by road per decision (two routes
#: each); home comes first, so the usual answer is found early.
HEADING_MAX_PLACES = 8


async def _heading_decision(r, clean: str, places: list[dict]) -> dict:
    """The heading decision for one person, from their fixes in the window.

    Places are checked in order and the first match wins, so routes are
    only asked for until one is found. Each checked place gets a route from
    the first fix and one from the last fix of the window, so the pure
    decision can compare the window's start against its end."""
    now = time.time()
    fixes = await _heading_window_fixes(r, clean, now)
    if len(fixes) < heading.MIN_FIXES or not heading.is_moving(fixes):
        return {"heading_to": None}
    first = (float(fixes[0]["lat"]), float(fixes[0]["lon"]))
    last = (float(fixes[-1]["lat"]), float(fixes[-1]["lon"]))
    for place in places[:HEADING_MAX_PLACES]:
        target = (float(place["latitude"]), float(place["longitude"]))
        eta = {
            "start": await _heading_route_between(first, target),
            "end": await _heading_route_between(last, target),
        }
        result = heading.heading_decision(fixes, [place], [eta], now=now)
        if result["heading_to"]:
            return result
    return {"heading_to": None}


@app.get("/people/{user}/heading")
async def get_person_heading(
    user: str,
    viewer: str | None = None,
    is_admin: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Is this person on the way to one of the family's places?

    From their fixes in the last ten minutes: moving, and the road ETA to a
    place (home first) has dropped by at least two minutes or the
    straight-line distance by at least 25 percent over that window. The
    decision is cached per person for a minute. The same consent as the
    person's location applies.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    clean = await _require_may_view(viewer, user, is_admin)
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Store unavailable")
    places, scope = await _heading_places(clean, viewer, is_admin)
    # Keyed by scope too: an answer naming the person's private place must
    # never be served from the cache to someone who may not see it.
    key = f"geo:heading:{clean}:{scope}"
    cached = await r.get(key)
    if cached is not None:
        return json.loads(cached)
    result = await _heading_decision(r, clean, places)
    await r.set(key, json.dumps(result), ex=HEADING_CACHE_S)
    return result


#: How many stops a day's history names by street address (each can be a
#: geocoder call); the rest are named by saved place only.
DAY_STOPS_NAMED = 12


@app.get("/people/{user}/day")
async def get_person_day(
    user: str,
    day: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """One person's day (local time): the path they took, where they stayed and
    for how long, and their trips, in order (Wander's location history; the
    breadcrumbs are kept 30 days). Same consent as their live location."""
    clean = await _require_may_view(viewer, user, is_admin)
    try:
        which = date.fromisoformat(day)
    except ValueError:
        raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD") from None
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Location history unavailable")
    start, end = day_history.day_bounds(which, APP_TIMEZONE)
    points = []
    for raw in await r.zrangebyscore(f"geo:history:{clean}", start, end):
        with contextlib.suppress(ValueError, TypeError):
            p = json.loads(raw)
            points.append({"t": float(p["t"]), "lat": float(p["lat"]), "lon": float(p["lon"]), "spd": p.get("spd") or 0})
    points.sort(key=lambda p: p["t"])

    # Someone else may be looking at this day: the family's places only, never a private one.
    zones = hub_places.family(await _zones_cached())
    day_stops = day_history.stops(points)
    for index, stop in enumerate(day_stops):
        zone = _zone_at(zones, stop["lat"], stop["lon"], margin=100.0)
        if zone:
            stop["place"] = zone["name"]
            stop["zone"] = zone["entity_id"]
        elif index < DAY_STOPS_NAMED:
            try:
                stop["place"] = await _resolve_place_name_cached(stop["lat"], stop["lon"])
            except Exception:
                stop["place"] = None

    trips = []
    for tid in await r.zrangebyscore(f"geo:trips:user:{clean}", start, end):
        raw = await r.get(f"geo:trip:{tid}")
        if raw:
            with contextlib.suppress(ValueError):
                trip = json.loads(raw)
                if not _is_phantom_trip(trip):
                    trips.append({k: trip.get(k) for k in (
                        "id", "start_time", "end_time", "distance_miles", "duration_seconds",
                        "top_speed_mph", "start_location", "end_location", "activity_type")})
    return {
        "user": clean,
        "day": day,
        "points": day_history.thin(points),
        "stops": day_stops,
        "timeline": day_history.timeline(day_stops, trips),
    }


def _haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points in meters."""
    R = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = math.sin(delta_phi / 2.0)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0)**2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return R * c


def _format_duration(seconds: float) -> str:
    secs = int(max(0, seconds))
    if secs < 60:
        return "less than a minute"
    mins = secs // 60
    if mins < 60:
        return f"{mins} min" if mins > 1 else "1 min"
    hours = mins // 60
    rem_mins = mins % 60
    if rem_mins == 0:
        return f"{hours} hr" if hours == 1 else f"{hours} hrs"
    return f"{hours} hr {rem_mins} min" if hours == 1 else f"{hours} hrs {rem_mins} min"


#: Fixes less accurate than this (metres) are not breadcrumbs. Phones mix
#: GPS fixes (a few metres) with network/cell fixes (100-1000 m, often a
#: fixed point well off the road), and a route drawn through both zig-zags
#: across the map; in production one drive alternated between a GPS cluster
#: and a network cluster 800 m away. The current position (Identity) still
#: takes every fix.
MAX_BREADCRUMB_ACCURACY_M = 100.0
#: A trip whose road match OSRM is less sure of than this is a phantom.
MIN_TRIP_MATCH_CONFIDENCE = 0.05
#: A workout trail must fit the foot network at least this well to be drawn
#: and measured along it (a loop around a field with no paths does not).
MIN_WORKOUT_MATCH_CONFIDENCE = 0.1
#: Fixes this far from the last one are checked against the road network: a
#: place you could not have driven to in the time since is a position jump.
JUMP_CHECK_M = 300.0
#: No vehicle here moves faster than this (m/s, ~157 mph); beyond it no
#: road check is needed.
MAX_GROUND_SPEED_MPS = 70.0


async def record_point(
    entity_id: str,
    lat: float,
    lon: float,
    accuracy: float | None = None,
    speed: float | None = None,
    bearing: float | None = None,
    battery: int | None = None,
    timestamp: float | None = None,
    activity: str | None = None,
    device: str | None = None,
    status: dict | None = None,
    bt: list[str] | None = None,
):
    r = await get_redis()
    if not r:
        return
    if accuracy is not None and accuracy > MAX_BREADCRUMB_ACCURACY_M:
        log.debug(f"[Geo] Not a breadcrumb: {accuracy:.0f} m fix for {entity_id}")
        return
    ts = timestamp or time.time()
    clean_id = entity_id.split(".")[-1].lower()
    if await _is_impossible_jump(r, clean_id, lat, lon, ts):
        return
    # Which linked vehicle the phone was connected to, by hardware address.
    vehicle_hint = await _vehicle_from_bluetooth(r, bt) if bt else None
    point = {
        "t": ts,
        "lat": lat,
        "lon": lon,
        "acc": accuracy or 0,
        "spd": speed if speed is not None else 0.0,
        "brg": bearing if bearing is not None else 0.0,
        "bat": battery,
        **({"act": activity} if activity else {}),
        **({"dev": device[:12]} if device else {}),
        **({"veh": vehicle_hint} if vehicle_hint else {}),
        **(status or {}),
    }
    encoded = json.dumps(point)
    if await _replace_resent_fix(r, entity_id, clean_id, point, encoded):
        return
    for k in {f"geo:history:{entity_id.lower()}", f"geo:history:{clean_id}"}:
        try:
            await r.zadd(k, {encoded: ts})
            await r.zremrangebyscore(k, 0, ts - 30 * 86400)
        except Exception as e:
            log.warning(f"[Geo] Failed to record point to Redis ({k}): {e}")

    try:
        await process_trip_point(clean_id, lat, lon, speed, ts, accuracy, activity, vehicle_hint=vehicle_hint)
    except Exception as e:
        log.warning(f"[Geo] Failed to process trip point: {e}")
    # Arrivals and departures, off the upload path (HA zones, ETAs, pushes).
    _spawn(_safe_presence_transition(r, clean_id, lat, lon, ts, accuracy or 0.0, speed, activity))


async def _replace_resent_fix(r, entity_id: str, clean_id: str, point: dict, encoded: str) -> bool:
    """A fix the phone sent again (same time and place) to report a status change.

    Plugging in or unplugging sends the fix the phone holds with the new
    charging state. It is not a new position: the breadcrumb is updated in
    place (so its status is current) and no trip, arrival or departure is
    worked out from it again.
    """
    ts = point["t"]
    replaced = False
    for k in {f"geo:history:{entity_id.lower()}", f"geo:history:{clean_id}"}:
        try:
            same_time = await r.zrangebyscore(k, ts, ts)
        except Exception:
            continue
        for raw in same_time:
            try:
                old = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if old.get("lat") == point["lat"] and old.get("lon") == point["lon"]:
                try:
                    await r.zrem(k, raw)
                    await r.zadd(k, {encoded: ts})
                    replaced = True
                except Exception as e:
                    log.warning(f"[Geo] Failed to update a re-sent fix ({k}): {e}")
                break
    return replaced


# Arrival / departure notices
#
# Each person's current HA zone is kept in geo:zone_state:{user}. Entering a
# zone, or leaving one (by ZONE_EXIT_MARGIN_M past its edge, so GPS jitter at
# the boundary does not flap), notifies the family members who may see them
# (sharing consent): "Alex left Work | home in about 22 min", "Sam
# arrived at Home". Whether someone wants these is their family_presence
# notification preference, which telemetry applies.

ZONE_EXIT_MARGIN_M = 50.0
PRESENCE_REPEAT_S = 600
PRESENCE_GROUP_WINDOW_S = float(os.getenv("PRESENCE_GROUP_WINDOW_S", "90"))
PRESENCE_GROUP_KEY_PREFIX = "geo:presence_group:"
#: An arrival counts once the person is still there this long after the
#: first fix inside: driving past a saved place puts one fix inside it, and
#: that used to tell the family they had arrived.
ARRIVE_DWELL_S = 120.0
#: A departure counts once every fix for this long has been outside. Phones
#: at rest produce short phantom trips: indoor GPS reflections parked 200 m
#: off with a 10-20 m accuracy claim, or the fused provider extrapolating a
#: stale motion estimate ("driving" 1 km east in 48 s, accuracy growing from
#: 40 to 93 m) before snapping home. In production one phone sitting at home
#: overnight made 27 of these, each back inside within 2.5 minutes, and each
#: told the family "Jordan left Home". A real departure keeps going.
DEPART_DWELL_S = 180.0
#: Faster than this (m/s, about 9 mph) and the person is still travelling.
ARRIVE_MAX_SPEED_MPS = 4.0
#: What the phone reports when its owner has plainly stopped.
STOPPED_ACTIVITIES = {"still", "walking", "on_foot", "running"}
#: A zone drawn tighter than a phone can resolve is not a usable geofence.
#: A ``zone.home`` drawn 40 m across, with an indoor fix that can sit 200 m out,
#: flaps "left Home" / "arrived at Home" all day.
PRESENCE_MIN_RADIUS_M = 150.0
#: Only a zone drawn tighter than this is widened to PRESENCE_MIN_RADIUS_M. A
#: zone someone deliberately drew roomy (100 m or more) is left alone, so this
#: never turns a real boundary into a vague one.
TIGHT_ZONE_RADIUS_M = 75.0
#: Zones drawn tighter than this are widened to PRESENCE_MIN_RADIUS_M for the
#: presence decision. A zone someone drew deliberately roomy keeps its size; a
#: 40 m one is smaller than a fix's own error, so every stray fix would read as
#: a departure.
TIGHT_ZONE_RADIUS_M = 75.0
#: The old per-person switch (hash viewer -> "off"), now the family_presence
#: preference in identity; ``_migrate_presence_switches`` moves it over.
LEGACY_PRESENCE_ALERTS_KEY = "geo:presence_alerts"
_zone_cache: dict = {"at": 0.0, "zones": []}
#: How long the places read from HomeHub are used before being read again.
ZONE_CACHE_S = 300.0
#: How soon a move of saved places to HomeHub that failed is tried again.
PLACES_MOVE_RETRY_S = 300.0


def _remember_zones(zones: list[dict]) -> None:
    _zone_cache["zones"] = list(zones)
    _zone_cache["at"] = time.time()


async def _zones_cached() -> list[dict]:
    """Every place on HomeHub (private ones too), refreshed every ``ZONE_CACHE_S`` and at once when
    the gateway says one changed (``POST /zones/refresh``). HomeHub not answering keeps the last
    places, so an outage never empties every place name; with no HomeHub there are none."""
    if time.time() - _zone_cache["at"] > ZONE_CACHE_S:
        try:
            _remember_zones(await _zones())
        except hub_places.PlacesUnavailable as e:
            warn_periodically(log, "geo.zones", "[Geo] Places unavailable: %s", e)
            if hub_places.stack_login() is None:
                _zone_cache["zones"] = []
            _zone_cache["at"] = time.time()
    return _zone_cache["zones"]


def _zone_at(zones: list[dict], lat: float, lon: float, margin: float = 0.0, only: str | None = None) -> dict | None:
    """The smallest zone containing the point (within radius + margin)."""
    best = None
    for z in zones:
        if only and z["entity_id"] != only:
            continue
        d = _haversine_distance(lat, lon, z["latitude"], z["longitude"])
        if d <= z["radius"] + margin and (best is None or z["radius"] < best["radius"]):
            best = z
    return best


async def _presence_transition(
    r, user: str, lat: float, lon: float, ts: float, acc: float = 0.0,
    speed: float | None = None, activity: str | None = None,
) -> list[dict]:
    """Detect a zone change for the user's new fix and notify; returns the events.

    Leaving takes a fix outside the zone by more than the margin or the fix's
    own uncertainty, whichever is larger: an indoor network fix 90 m off at
    the edge of home is not a departure. And it takes staying out: the first
    fix outside only starts a pending departure, which counts when a later
    fix is still outside DEPART_DWELL_S on. Any fix back inside cancels it
    quietly, so a phone's phantom trip while it sits on the nightstand says
    nothing. There is no timer for it: a phantom is often followed by minutes
    of silence, and a timer would read that silence as "still out" (a real
    trip keeps sending fixes).

    Arriving takes staying: the first fix inside a place only starts a pending
    arrival, which counts once the person is still there ARRIVE_DWELL_S later
    and not travelling (or at once when the phone says they are on foot or
    still). A fix outside first cancels it quietly, so driving past a saved
    place says nothing."""
    # The family's places and this person's own private ones (nobody else's).
    zones = hub_places.for_person(await _zones_cached(), user)
    if not zones or not r:
        return []
    key = f"geo:zone_state:{user}"
    raw = await r.get(key)
    state = json.loads(raw) if raw else None
    if state and float(state.get("t", 0)) > ts:
        return []  # a late fix
    current = state.get("zone") if state else None
    margin = max(ZONE_EXIT_MARGIN_M, float(acc or 0.0))
    # A zone drawn tighter than a phone can resolve is not a usable geofence:
    # a 40 m ``zone.home`` with an indoor fix that can sit 200 m out flaps
    # "left Home" / "arrived at Home" all day. Floor the radius
    # for the presence decision only; the drawn circle stays as it is.
    usable = [
        {
            **z,
            "radius": PRESENCE_MIN_RADIUS_M
            if float(z["radius"]) < TIGHT_ZONE_RADIUS_M
            else float(z["radius"]),
        }
        for z in zones
    ]
    still = _zone_at(usable, lat, lon, margin, only=current) if current else None
    inside = still or _zone_at(usable, lat, lon)
    new = inside["entity_id"] if inside else None
    if state is None or new == current:
        # First sighting (taken as where they are), or no change. Keep the
        # time they entered this zone (when it is known): ``t`` moves with
        # every fix, so it cannot tell a recent arrival from one hours old.
        record = {"zone": new, "t": ts}
        if state and new == current and state.get("entered_at") is not None:
            record["entered_at"] = state["entered_at"]
        await r.set(key, json.dumps(record))
        return []
    by_id = {z["entity_id"]: z for z in usable}
    if current and current in by_id:
        leaving_since = state.get("leaving_since")
        entered_at = state.get("entered_at")
        keep_entered = {"entered_at": entered_at} if entered_at is not None else {}
        if leaving_since is None:
            await r.set(key, json.dumps({"zone": current, "t": ts, "leaving_since": ts, **keep_entered}))
            return []
        if ts - float(leaving_since) < DEPART_DWELL_S:
            await r.set(key, json.dumps({"zone": current, "t": ts, "leaving_since": float(leaving_since), **keep_entered}))
            return []
    events = []
    if current and current in by_id:
        events.append({"kind": "departed", "zone": by_id[current]})
    record: dict = {"zone": None, "t": ts}
    if new:
        pending = state.get("pending")
        since = float(state.get("pending_since", ts)) if pending == new else ts
        stopped = (activity or "").lower() in STOPPED_ACTIVITIES and (speed is None or speed < ARRIVE_MAX_SPEED_MPS)
        stayed = pending == new and ts - since >= ARRIVE_DWELL_S and (speed is None or speed < ARRIVE_MAX_SPEED_MPS)
        if stopped or stayed:
            record = {"zone": new, "t": ts, "entered_at": ts}
            events.append({"kind": "arrived", "zone": inside})
        else:
            record = {"zone": None, "t": ts, "pending": new, "pending_since": since}
            if pending != new:
                # A phone that has stopped may send nothing more for a while:
                # look again once the dwell is up.
                _spawn(_confirm_arrival_later(r, user, new, since))
    await r.set(key, json.dumps(record))
    for ev in events:
        await _notify_presence(r, user, ev["kind"], ev["zone"])
        await _fire_place_reminders(r, user, ev["kind"], ev["zone"])
        await _fire_person_watches(r, user, ev["kind"], ev["zone"])
    return events


async def _confirm_pending_arrival(r, user: str, zone_id: str, since: float, now: float | None = None) -> bool:
    """Count a pending arrival if it is still pending: no fix since has put the
    person outside, and the newest fix (if any) is not at driving speed."""
    key = f"geo:zone_state:{user}"
    raw = await r.get(key)
    state = json.loads(raw) if raw else None
    if not state or state.get("pending") != zone_id or float(state.get("pending_since", -1)) != since:
        return False
    now = time.time() if now is None else now
    if now - since < ARRIVE_DWELL_S:
        return False
    latest = await _latest_fix(r, user)
    if latest and float(latest.get("t", 0)) >= since and float(latest.get("spd") or 0.0) >= ARRIVE_MAX_SPEED_MPS:
        return False
    zone = next((z for z in hub_places.for_person(await _zones_cached(), user) if z["entity_id"] == zone_id), None)
    if zone is None:
        return False
    await r.set(key, json.dumps({
        "zone": zone_id,
        "t": max(float(state.get("t", since)), since),
        "entered_at": since,
    }))
    await _notify_presence(r, user, "arrived", zone)
    await _fire_place_reminders(r, user, "arrived", zone)
    await _fire_person_watches(r, user, "arrived", zone)
    return True


async def _confirm_arrival_later(r, user: str, zone_id: str, since: float) -> None:
    try:
        await asyncio.sleep(ARRIVE_DWELL_S + 5)
        await _confirm_pending_arrival(r, user, zone_id, since)
    except Exception as e:
        log.warning(f"[Geo] Arrival check failed for {user}: {e}")


async def _fire_place_reminders(r, user: str, kind: str, zone: dict) -> None:
    """Ring the person's own "when I get home" reminders for this movement
    (services/geo/place_reminders.py): one notice each, to them alone."""
    for entry in await place_reminders.due(r, user, kind, zone["entity_id"]):
        title, body = place_reminders.notice_text(entry)
        # Place reminders belong to a note, so `url` normally points at that
        # note. The fallback used to be `/communication`, which redirects to
        # the Chat tab; the Notes list is where the reminder actually lives.
        try:
            url = notify.link_from_href(entry["url"]) if entry.get("url") else notify.link("notes")
        except notify.LinkError:
            url = notify.link("notes")  # a stored address no page reads any more
        await _send_notice(notify.notice(
            user, "timers", title, body, link=url, kind="timer", priority=4,
            tag=f"place-reminder:{entry['id']}", once=f"place-reminder:{entry['id']}",
            data={"zone": zone["entity_id"], "event": kind, "place_reminder": entry["id"]},
            actions=[notify.view_action(url)],
        ))


async def _fire_person_watches(r, user: str, kind: str, zone: dict) -> None:
    """Tell this movement's watchers (services/geo/person_watches.py): one
    notice each, to the watcher alone, and the watch is gone."""
    for entry in await person_watches.due(r, user, kind, zone["entity_id"]):
        watcher = entry["watcher"]
        # Re-check: permission may have been taken away since they asked.
        if not await _viewer_may_see(watcher, user):
            continue
        name = user.title()
        child_info = (await _guardian_children_cached()).get(user)
        if child_info and child_info.get("display_name"):
            name = child_info["display_name"]
        title, body = person_watches.fired_text(entry, name)
        if kind == "departed" and zone["entity_id"] != "zone.home":
            try:
                eta = await compute_eta(user, "home")
                if not eta.get("arrived"):
                    body = f"Home in about {max(1, round(eta['duration_s'] / 60))} min by road."
            except Exception:  # the notice matters more than the travel time
                pass
        link = notify.link("wander", person=user)
        await _send_notice(notify.notice(
            watcher, "timers", title, body, priority=4,
            tag=f"person-watch:{entry['id']}", once=f"person-watch:{entry['id']}",
            link=link,
            data={"zone": zone["entity_id"], "event": kind, "person_watch": entry["id"]},
            actions=[notify.view_action(link, "Map")],
        ))


async def _safe_presence_transition(r, user, lat, lon, ts, acc=0.0, speed=None, activity=None) -> None:
    try:
        await _presence_transition(r, user, lat, lon, ts, acc, speed, activity)
    except Exception as e:
        log.warning(f"[Geo] Presence check failed for {user}: {e}")
    try:
        await safety.note_fix(r, user, lat, lon, ts, _haversine_distance)
    except Exception as e:
        log.warning(f"[Geo] Stop tracking failed for {user}: {e}")


_guardian_children_cache: dict = {"at": 0.0, "children": {}}


async def _guardian_children_cached() -> dict[str, dict]:
    """Fetch minor children with their parents and geofence alerts from identity."""
    now = time.monotonic()
    if _guardian_children_cache["at"] > now:
        return _guardian_children_cache["children"]
    try:
        async with get_client_insecure() as client, client.get(
            f"{IDENTITY_SVC_URL.rstrip('/')}/api/internal/guardian/children",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=5.0),
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                by_name = {c["username"]: c for c in (data or {}).get("children") or [] if c.get("username")}
                _guardian_children_cache["at"] = now + 60.0
                _guardian_children_cache["children"] = by_name
                return by_name
    except Exception as e:
        log.warning(f"[Geo] Guardian children lookup failed: {e}")
    return _guardian_children_cache.get("children", {})


async def _place_alert(r, entity_id: str) -> dict:
    """Who to tell when someone arrives at or leaves this place: its ``important`` and ``notify``,
    kept with the place on HomeHub."""
    zone = next((z for z in await _zones_cached() if z["entity_id"] == entity_id), None)
    if zone is None:
        return {}
    return {"important": bool(zone.get("important")), "notify": list(zone.get("notify") or [])}


def _format_presence_names(names: list[str]) -> str:
    """Format an Oxford-comma-free natural list of people."""
    if not names:
        return ""
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _geofence_alert_on(child_info: dict | None, zone_id: str, kind: str) -> bool:
    if not child_info:
        return False
    zone_alert = (child_info.get("geofence_alerts") or {}).get(zone_id) or {}
    return bool((kind == "arrived" and zone_alert.get("arrive")) or (kind == "departed" and zone_alert.get("depart")))


def _presence_group_key(zone_id: str, kind: str) -> str:
    return f"{PRESENCE_GROUP_KEY_PREFIX}{zone_id}:{kind}"


async def _iter_presence_group_keys(r) -> list[str]:
    if hasattr(r, "scan_iter"):
        return [
            k.decode() if isinstance(k, bytes) else k
            async for k in r.scan_iter(match=f"{PRESENCE_GROUP_KEY_PREFIX}*")
        ]
    if hasattr(r, "keys"):
        return [
            k.decode() if isinstance(k, bytes) else k
            for k in (await r.keys(f"{PRESENCE_GROUP_KEY_PREFIX}*") or [])
        ]
    return []


async def _flush_presence_group(r, key: str, now: float | None = None, *, replace: bool = False) -> bool:
    """Send one grouped presence notice per eligible viewer for a (zone, kind) window."""
    raw = await r.get(key)
    if not raw:
        return False
    try:
        group = json.loads(raw)
    except (ValueError, TypeError):
        return False
    members = group.get("members") or []
    if group.get("flushed") or not members:
        return False

    ts = time.time() if now is None else float(now)
    zone = group["zone"]
    zone_id = zone["entity_id"]
    kind = group["kind"]
    window_id = str(group.get("window_id") or int(ts))
    window = max(0.0, float(PRESENCE_GROUP_WINDOW_S))
    ttl_s = max(int(window * 2), 60) if window > 0 else 60

    group["flushed"] = True
    group["flushed_at"] = ts
    await r.set(key, json.dumps(group), ex=ttl_s)

    children = await _guardian_children_cached()
    place = await _place_alert(r, zone_id)
    chosen = set(place.get("notify") or []) if place.get("important") else set()
    minors = set(children)

    candidates = set(await _alert_recipients(r))
    member_names = [m["person"] for m in members]
    for m in members:
        c_info = children.get(m["person"])
        if _geofence_alert_on(c_info, zone_id, kind):
            candidates.update(c_info.get("parents") or [])

    co_by_person: dict[str, set[str]] = {}
    for m in members:
        p = m["person"]
        co_by_person.setdefault(p, set()).update(m.get("co_travelers") or ())
        # Re-check at flush time: a second phone's trip may only have started
        # (or its departure dwell only have fired) after the first crossing.
        try:
            fresh = await _co_travelers_for_presence(
                r, p, kind, zone, ts, set(candidates) | set(member_names),
            )
            co_by_person[p].update(fresh)
        except Exception:
            pass
    # Everyone in this exact (place, movement) window moved together, even if
    # neither trip was detectable when the first phone crossed.
    for p in member_names:
        for o in member_names:
            if o != p:
                co_by_person.setdefault(p, set()).add(o)
    for p, others in list(co_by_person.items()):
        for o in others:
            co_by_person.setdefault(o, set()).add(p)

    tag = f"presence:{zone_id}:{kind}:{window_id}"
    for viewer in sorted(candidates):
        visible = []
        is_safety = False
        is_geofence = False
        for m in members:
            person = m["person"]
            if viewer == person or viewer in co_by_person.get(person, ()):
                continue
            c_info = children.get(person)
            geofence_parent = bool(
                _geofence_alert_on(c_info, zone_id, kind)
                and viewer in ((c_info or {}).get("parents") or [])
            )
            if geofence_parent:
                visible.append(m)
                is_safety = True
                is_geofence = True
                continue
            if viewer in minors and not (place.get("important") and viewer in chosen):
                continue
            if not await _viewer_may_see(viewer, person):
                continue
            visible.append(m)
            if place.get("important") and (not chosen or viewer in chosen):
                is_safety = True

        if not visible:
            continue

        who = _format_presence_names([m["name"] for m in visible])
        title = f"{who} arrived at {zone['name']}" if kind == "arrived" else f"{who} left {zone['name']}"
        body = ""
        if kind == "departed" and zone_id != "zone.home":
            etas = {m.get("eta_body", "") for m in visible}
            if len(etas) == 1:
                body = next(iter(etas))

        category = "family_safety" if is_safety else "family_presence"
        url = notify.link("wander", person=visible[0]["person"])
        data = {
            "person": visible[0]["person"],
            "people": [m["person"] for m in visible],
            "zone": zone_id,
            "event": kind,
        }
        if is_geofence:
            data["geofence"] = True
        kwargs: dict = {"priority": 4} if is_safety else {}
        if replace:
            kwargs["replace"] = True
        await _send_notice(notify.notice(
            viewer, category, title, body, link=url, data=data, tag=tag,
            actions=[notify.view_action(url, "Map")], **kwargs,
        ))
    return True


async def _flush_presence_group_later(r, key: str, delay_s: float) -> None:
    try:
        if delay_s > 0:
            await asyncio.sleep(delay_s)
        await _flush_presence_group(r, key)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.warning(f"[Geo] Presence group flush failed for {key}: {e}")


async def _sweep_presence_groups(r, now: float | None = None, *, reschedule: bool = False) -> int:
    """Flush any pending presence groups whose window elapsed (e.g. across a restart)."""
    ts = time.time() if now is None else float(now)
    flushed = 0
    for key in await _iter_presence_group_keys(r):
        raw = await r.get(key)
        if not raw:
            continue
        try:
            group = json.loads(raw)
        except (ValueError, TypeError):
            continue
        if group.get("flushed") or not group.get("members"):
            continue
        flush_at = float(group.get("flush_at") or 0)
        if ts >= flush_at:
            if await _flush_presence_group(r, key, now=ts):
                flushed += 1
        elif reschedule:
            _spawn(_flush_presence_group_later(r, key, flush_at - ts))
    return flushed


async def _notify_presence(r, person: str, kind: str, zone: dict, now: float | None = None) -> None:
    dedupe = f"geo:presence_notified:{person}:{zone['entity_id']}:{kind}"
    if not await r.set(dedupe, "1", ex=PRESENCE_REPEAT_S, nx=True):
        return
    ts = time.time() if now is None else float(now)
    name = person.title()
    child_info = (await _guardian_children_cached()).get(person)
    if child_info and child_info.get("display_name"):
        name = child_info["display_name"]
    # People sharing this drive do not need a per-person notice for the
    # arrival or departure they just experienced themselves.
    co_travelers = sorted(await _co_travelers_for_presence(r, person, kind, zone, ts))
    eta_body = ""
    if kind == "departed" and zone["entity_id"] != "zone.home":
        try:
            eta = await compute_eta(person, "home")
            if not eta.get("arrived"):
                eta_body = f"Home in about {max(1, round(eta['duration_s'] / 60))} min by road."
        except HTTPException:
            pass

    member = {
        "person": person,
        "name": name,
        "co_travelers": co_travelers,
        "eta_body": eta_body,
    }
    window = max(0.0, float(PRESENCE_GROUP_WINDOW_S))
    key = _presence_group_key(zone["entity_id"], kind)
    raw = await r.get(key)
    group = None
    if raw:
        with contextlib.suppress(ValueError, TypeError):
            candidate = json.loads(raw)
            opened_at = float(candidate.get("opened_at") or 0)
            if window > 0 and ts < opened_at + 2 * window:
                group = candidate

    is_new = group is None
    if is_new:
        group = {
            "zone": zone,
            "kind": kind,
            "window_id": str(int(ts)),
            "opened_at": ts,
            "flush_at": ts + window,
            "flushed": False,
            "members": [member],
        }
    else:
        if not any(m.get("person") == person for m in group.get("members") or []):
            group.setdefault("members", []).append(member)

    ttl_s = max(int(window * 2), 60) if window > 0 else 60
    if window <= 0 or group.get("flushed") or ts >= float(group.get("flush_at") or 0):
        was_flushed = bool(group.get("flushed"))
        group["flushed"] = False
        await r.set(key, json.dumps(group), ex=ttl_s)
        await _flush_presence_group(r, key, now=ts, replace=was_flushed)
    else:
        await r.set(key, json.dumps(group), ex=ttl_s)
        if is_new:
            _spawn(_flush_presence_group_later(r, key, window))


async def _send_notice(payload: dict) -> bool:
    """Geo's one way out to telemetry's notify (docs/PUSH.md)."""
    return await notify.send(payload)


async def _migrate_presence_switches(r) -> int:
    """Move anyone who had geo's own presence alerts switched off to
    family_presence=false in identity, then forget the old switch. Each entry
    is removed only once identity took it, so this is safe to run every
    sweep; returns how many moved."""
    moved = 0
    for viewer, value in (await r.hgetall(LEGACY_PRESENCE_ALERTS_KEY) or {}).items():
        viewer = viewer.decode() if isinstance(viewer, bytes) else viewer
        value = value.decode() if isinstance(value, bytes) else value
        if value == "off":
            try:
                async with get_client().put(
                    f"{IDENTITY_SVC_URL.rstrip('/')}/api/internal/push/preferences",
                    params={"username": viewer}, json={"family_presence": False},
                    headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status == 404:
                        pass  # that account is gone: nothing to carry over
                    elif resp.status != 200:
                        continue
            except Exception as e:
                log.warning(f"[Geo] Presence switch for {viewer} not moved yet: {e}")
                continue
            moved += 1
        await r.hdel(LEGACY_PRESENCE_ALERTS_KEY, viewer)
    return moved


async def _is_impossible_jump(r, clean_id: str, lat: float, lon: float, ts: float) -> bool:
    """True when the fix could not have been reached from the previous
    breadcrumb in the time between them: faster than any vehicle, or (for a
    jump of JUMP_CHECK_M or more) quicker than the road route allows. Such a
    fix is a position jump; drawn, it is a line across the map, and it read as
    a phantom drive. Late fixes, and an OSRM that cannot answer, pass."""
    try:
        last = await r.zrevrange(f"geo:history:{clean_id}", 0, 0)
        if not last:
            return False
        prev = json.loads(last[0])
        dt = ts - float(prev.get("t", 0))
        if dt <= 0:
            return False
        dist = _haversine_distance(prev["lat"], prev["lon"], lat, lon)
        if dist < JUMP_CHECK_M:
            return False
        if dist / dt > MAX_GROUND_SPEED_MPS:
            log.info(f"[Geo] Dropping jump for {clean_id}: {dist:.0f} m in {dt:.0f} s")
            return True
        route = await map_match.route((prev["lat"], prev["lon"]), (lat, lon), OSRM_URL, timeout_s=2.0)
        # half the fastest road time, with slack for fix-time error and a
        # fast driver: anything quicker is not a drive
        if route and route["duration_s"] * 0.5 > dt + 30:
            log.info(f"[Geo] Dropping jump for {clean_id}: {route['duration_s']:.0f} s by road in {dt:.0f} s")
            return True
    except Exception as e:
        log.debug(f"[Geo] Jump check skipped for {clean_id}: {e}")
    return False


STEP_SOURCES = ("phone", "watch", "ha", "health_connect", "intervals")

#: The household's local time zone, in one place. Every day-bucket boundary
#: resolves through this rather than repeating the literal -- a hardcoded zone
#: duplicated seven times is a bug waiting for the household to move.
#: Resolved by services/common/household_tz.py (setting, then TZ, then the
#: home location), so geo refuses to start without one rather than bucket a
#: day's data into the wrong day. APP_TIMEZONE in the environment overrides it
#: for geo alone (tests pin it). The lifespan re-resolves with the household
#: setting once Identity is reachable.
APP_TIMEZONE = (os.environ.get("APP_TIMEZONE") or "").strip() or _household_tz_mod.zone_name()
ZoneInfo(APP_TIMEZONE)  # an invalid override fails here, at startup


async def _source_hours(r, clean_id: str, day: str, source: str) -> dict[int, int]:
    """One source's hour buckets for `day` ({hour: steps}); {} when it sent none."""
    try:
        raw = await r.hgetall(f"geo:steps_hourly:{clean_id}:{source}")
    except Exception as e:
        log.warning(f"[Geo] Failed to read hourly steps for {clean_id}/{source}: {e}")
        return {}
    prefix = f"{day}:"
    hours: dict[int, int] = {}
    for field, value in raw.items():
        name = field.decode() if isinstance(field, bytes) else str(field)
        if not name.startswith(prefix):
            continue
        try:
            hour = int(name[len(prefix):])
            steps = int(value)
        except (TypeError, ValueError):
            continue
        if 0 <= hour <= 23 and steps >= 0:
            hours[hour] = steps
    return hours


async def _fused_hours(r, clean_id: str, day: str) -> dict[int, int]:
    """Each hour of `day` at the most any one source counted in it.

    Comparing hour by hour is what fills the blanks: the phone's morning and
    the watch's afternoon both count in full, while an hour both devices were
    carried for counts once (at whichever counted more), never twice.
    """
    fused: dict[int, int] = {}
    for source in STEP_SOURCES:
        for hour, steps in (await _source_hours(r, clean_id, day, source)).items():
            fused[hour] = max(fused.get(hour, 0), steps)
    return fused


async def _fuse_day(r, clean_id: str, day: str) -> int:
    """Fuse one day across sources.

    Hours first: the sum of each hour's best source (`_fused_hours`), so a day
    split between phone and watch adds up. A source that reports no hours (an
    older phone build, Home Assistant, Health Connect) or counted steps it
    could not place in an hour still has its day total, so the fused day is
    never below the best single source: summing day totals would double-count
    a shared walk, and that floor is the old max-of-sources answer.
    """
    best_source = 0
    for source in STEP_SOURCES:
        raw = await r.hget(f"geo:steps_src:{clean_id}:{source}", day)
        try:
            value = int(raw) if raw is not None else 0
        except (TypeError, ValueError):
            value = 0
        best_source = max(best_source, value)
    return max(best_source, sum((await _fused_hours(r, clean_id, day)).values()))


async def _deferred_notify_health_goal(clean_id: str, title: str, body: str, day: str) -> None:
    """Send the step-goal notification in the background.

    Notifications are best-effort: a failure here must not fail the request
    that recorded the steps, so any error is logged and swallowed.
    """
    try:
        await _send_notice(notify.notice(
            clean_id, "health", title, body, link=notify.link("health", tab="fitness"), tag=f"steps:{day}",
            once=f"step_goal:{day}", actions=[notify.view_action(notify.link("health", tab="fitness"))]))
    except Exception as e:
        log.warning(f"[Geo] Failed to send health goal notification: {e}")


async def _store_fused_day(r, clean_id: str, day: str) -> int:
    """Store the day's fused total and announce the step goal the first time
    today's total reaches it; returns the total.

    The goal notice is sent in a background task, never on the critical
    response path: a slow or failing notify must not delay the steps sync.
    """
    total = await _fuse_day(r, clean_id, day)
    await r.hset(f"geo:steps:{clean_id}", day, total)
    if day == _today_date().isoformat():
        goal = await _get_step_goal(r, clean_id)
        key = health_notices.GOAL_SENT_KEY.format(user=clean_id, day=day)
        if total >= goal and await r.set(key, "1", ex=2 * 86400, nx=True):
            title, body = health_notices.goal_text(total, goal)
            _spawn(_deferred_notify_health_goal(clean_id, title, body, day))
    return total


async def _sweep_weekly_summaries(r, now: float | None = None) -> int:
    """On Sunday from WEEKLY_SUMMARY_HOUR, each person with steps this week or
    last gets the week's total against last week's, once; returns how many."""
    local = datetime.fromtimestamp(now or time.time(), ZoneInfo(APP_TIMEZONE))
    if local.weekday() != 6 or local.hour < health_notices.WEEKLY_SUMMARY_HOUR:
        return 0
    today = local.date()
    week = health_notices.week_start(today).isoformat()
    sent = 0
    async for key in r.scan_iter(match="geo:steps:*"):
        user = (key.decode() if isinstance(key, bytes) else key).split(":", 2)[-1]
        if not user or "." in user:
            continue
        daily = {}
        for day, value in (await r.hgetall(key)).items():
            with contextlib.suppress(TypeError, ValueError):
                daily[day.decode() if isinstance(day, bytes) else day] = int(value)
        this_week, last_week, days = health_notices.week_totals(daily, today)
        if not this_week and not last_week:
            continue
        if not await r.set(health_notices.WEEK_SENT_KEY.format(user=user, week=week), "1", ex=8 * 86400, nx=True):
            continue
        title, body = health_notices.weekly_text(this_week, last_week, days)
        await _send_notice(notify.notice(
            user, "health", title, body, link=notify.link("health", tab="fitness"), tag="steps:week",
            once=f"step_week:{week}", actions=[notify.view_action(notify.link("health", tab="fitness"))]))
        sent += 1
    return sent


async def _record_daily_steps(
    r,
    clean_id: str,
    steps: int,
    timestamp: float | None = None,
    source: str = "phone",
    user_timezone: str | None = None,
):
    """Record a pedometer reading for one source (cumulative daily counter).

    Per-source buckets live in `geo:steps_src:{user}:{source}`; the fused view
    in `geo:steps:{user}` is recomputed as the max across sources so existing
    consumers (and the widgets) keep working unchanged.

    The day comes from the reading's own timestamp, never the arrival time, and
    each bucket keeps the max seen; the Android TYPE_STEP_COUNTER resets on
    reboot and can arrive late, neither of which may reduce a recorded day.

    The day is computed in the *phone's* zone (`user_timezone`), not the
    server's. The zone is stored per day so that a reading which lands on a
    different day than a previous upload can correct the old bucketing; without
    it, a user who travelled would keep a permanently wrong history.
    """
    try:
        steps = int(steps)
    except (TypeError, ValueError):
        return
    if steps < 0 or steps > 200000:
        return
    if source not in STEP_SOURCES:
        source = "phone"
    ts = timestamp or time.time()
    tz_name = _resolve_reporting_tz(user_timezone)
    day = datetime.fromtimestamp(ts, ZoneInfo(tz_name)).strftime("%Y-%m-%d")
    try:
        src_key = f"geo:steps_src:{clean_id}:{source}"
        existing_raw = await r.hget(src_key, day)
        try:
            existing = int(existing_raw) if existing_raw else 0
        except (TypeError, ValueError):
            existing = 0
        if steps >= existing or await _stored_day_differs(r, clean_id, source, day, tz_name):
            await r.hset(src_key, day, steps)
            # Remember which zone this day was filed under, so a corrected
            # reading can overwrite a day that was bucketed in the wrong one.
            await r.hset(f"geo:steps_tz:{clean_id}:{source}", day, tz_name)
        await _store_fused_day(r, clean_id, day)
        await r.hset(f"geo:steps_meta:{clean_id}", "updated_at", str(ts))
    except Exception as e:
        log.warning(f"[Geo] Failed to record daily steps for {clean_id}: {e}")


async def _record_hourly_steps(
    r,
    clean_id: str,
    hourly,
    day: str,
    source: str,
):
    """Record the phone's hour-by-hour breakdown for `day`.

    The phone owns the hour arithmetic: it accumulates deltas from the
    cumulative pedometer into `hours(day, hour, source)` and uploads the running
    hour totals. So each bucket here keeps the **max** seen, exactly like a day
    bucket -- a re-upload of the same hour is idempotent and can never lower an
    hour that was already credited.

    Hours are the phone's *local* hours and belong to the same day the phone
    computed it under, so `day` is passed in rather than re-derived here from a
    timestamp that would silently disagree with the phone's own midnight.
    """
    if not isinstance(hourly, (list, tuple)):
        log.warning("[Steps] Ignoring hourly steps for %s: not a list", clean_id)
        return 0
    key = f"geo:steps_hourly:{clean_id}:{source}"
    written = 0
    for entry in hourly:
        if not isinstance(entry, dict):
            continue
        try:
            hour = int(entry["hour"])
            steps = int(entry["steps"])
        except (KeyError, TypeError, ValueError):
            continue
        if hour < 0 or hour > 23 or steps <= 0 or steps > 200000:
            continue
        field = f"{day}:{hour:02d}"
        try:
            existing_raw = await r.hget(key, field)
            try:
                existing = int(existing_raw) if existing_raw else 0
            except (TypeError, ValueError):
                existing = 0
            if steps > existing:
                await r.hset(key, field, steps)
            written += 1
        except Exception as e:
            log.warning(f"[Geo] Failed to record hourly steps {clean_id} {field}: {e}")
    if written:
        await r.hset(f"geo:steps_hourly_meta:{clean_id}", "updated_at", str(time.time()))
    return written


async def _get_hourly_steps(r, clean_id: str, day: str) -> list[dict]:
    """Recorded hour buckets for one day, oldest hour first, fused across
    sources the same way the day total is (`_fused_hours`).

    Returns ``[]`` when the day has never been reported -- an honest absence,
    never a list of 24 zeros, because "no device has reported hourly steps
    yet" and "you sat still for 24 hours" are completely different facts.
    """
    hours = await _fused_hours(r, clean_id, day)
    return [
        {"hour": hour, "label": f"{hour:02d}:00", "steps": steps}
        for hour, steps in sorted(hours.items())
    ]


async def _get_daily_steps(r, clean_id: str, days: int = 30) -> dict:
    """Daily step history: {date: steps} for the last N days (oldest first).

    Prefers the hardware pedometer buckets in Redis. When empty, falls back to
    the HA companion daily_steps sensor so the UI is not blank while the phone
    app is being updated (real sensor data only, never fabricated).
    """
    tz = ZoneInfo(APP_TIMEZONE)
    result: dict[str, int] = {}
    raw = await r.hgetall(f"geo:steps:{clean_id}")
    for day_str, val in raw.items():
        try:
            result[day_str] = int(val)
        except (TypeError, ValueError):
            continue
    # Trim to the requested window. This used to trim only when there were
    # more recorded days than asked for, so a sparse history (a phone that
    # syncs now and then) handed back days from weeks ago as "the last 7".
    cutoff = (datetime.now(tz) - timedelta(days=max(1, days) - 1)).strftime("%Y-%m-%d")
    result = {d: v for d, v in result.items() if d >= cutoff}
    if result:
        return dict(sorted(result.items()))
    return await _steps_from_ha(clean_id, days)


async def _steps_from_ha(clean_id: str, days: int) -> dict[str, int]:
    """Read HA companion daily_steps (total_increasing) into per-day buckets."""
    try:
        states = await _ha_get_states()
    except Exception:
        return {}
    tz = ZoneInfo(APP_TIMEZONE)
    cutoff = (datetime.now(tz) - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    needle = clean_id.replace("-", "_")
    best: dict[str, int] = {}
    for s in states:
        eid = (s.get("entity_id") or "").lower()
        if not eid.startswith("sensor."):
            continue
        if "daily_steps" not in eid:
            continue
        if needle not in eid and clean_id not in eid:
            continue
        try:
            val = float(s.get("state"))
        except (TypeError, ValueError):
            continue
        if val < 0 or val != val:  # negative or NaN
            continue
        # Companion reports midnight-to-now total; bucket under today only when
        # the reading is fresh (state updates continuously through the day).
        last = s.get("last_updated") or s.get("last_changed") or ""
        day = cutoff
        if last:
            with contextlib.suppress(ValueError):
                day = datetime.fromisoformat(last.replace("Z", "+00:00")).astimezone(tz).strftime("%Y-%m-%d")
        steps = int(val)
        if steps > 0 and day >= cutoff:
            best[day] = max(best.get(day, 0), steps)
            # Persist so subsequent reads hit Redis without re-querying HA
            r = await get_redis()
            if r:
                await _record_daily_steps(r, clean_id, steps, None, source="ha")
    return dict(sorted(best.items()))


async def get_points_in_window(entity_id: str, hours: float = 24.0) -> list[dict]:
    r = await get_redis()
    if not r:
        return []
    clean_id = entity_id.split(".")[-1].lower()
    now = time.time()
    start_time = now - (hours * 3600)
    for k in (f"geo:history:{clean_id}", f"geo:history:{entity_id.lower()}"):
        try:
            raw_points = await r.zrangebyscore(k, start_time, "+inf")
            if raw_points:
                pts = []
                for p_str in raw_points:
                    with contextlib.suppress(Exception):
                        pts.append(json.loads(p_str))
                pts.sort(key=lambda x: x.get("t", 0))
                return pts
        except Exception as e:
            log.warning(f"[Geo] Error reading history from Redis ({k}): {e}")
    return []


class LocationUpdate(BaseModel):
    latitude: float
    longitude: float
    gps_accuracy: int | None = None
    battery: int | None = None
    source_type: str = "gps"
    speed: float | None = None
    bearing: float | None = None
    timestamp: float | None = None
    daily_steps: int | None = None  # hardware pedometer cumulative count (TYPE_STEP_COUNTER)
    #: The phone's activity recognition: driving, cycling, walking, still, unknown.
    activity: str | None = None
    #: Which device sent it (a short install id), kept on the breadcrumb so a
    #: person's fixes can be told apart when more than one device reports.
    device: str | None = None
    #: The phone's charging state and next alarm (newer app builds only; an
    #: older build sends none of them). battery_state: charging, discharging,
    #: full, not_charging; charger_type: ac, usb, wireless, dock, none;
    #: next_alarm_ms: epoch ms of the next alarm clock, 0 when none is set.
    charging: bool | None = None
    battery_state: str | None = None
    charger_type: str | None = None
    next_alarm_ms: int | None = None
    next_alarm_package: str | None = None
    #: The hardware addresses of linked vehicle Bluetooth devices the phone
    #: was connected to when it took the fix (newer app builds only; see
    #: vehicle_bluetooth). Never a name.
    bt: list[str] | None = None

    def status(self) -> dict:
        return phone_status(self.charging, self.battery_state, self.charger_type, self.next_alarm_ms,
                            self.next_alarm_package)


@app.post("/people/{entity_id:path}/see")
async def post_see(
    entity_id: str,
    update: LocationUpdate,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Push a location into HA via the device_tracker.see service and record telemetry breadcrumb."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    # Home Assistant when it is set up, else HomeHub; 503 only when there is no hub at all.
    _require_hub()

    r_steps = await get_redis()
    if update.daily_steps is not None and r_steps:
        await _record_daily_steps(
            r_steps,
            entity_id.split(".")[-1].lower(),
            update.daily_steps,
            update.timestamp,
            source="phone",
            user_timezone=getattr(update, "timezone", None),
        )

    await record_point(
        entity_id=entity_id,
        lat=update.latitude,
        lon=update.longitude,
        accuracy=update.gps_accuracy,
        speed=update.speed,
        bearing=update.bearing,
        battery=update.battery,
        timestamp=update.timestamp,
        activity=update.activity,
        device=update.device,
        status=update.status(),
        bt=update.bt,
    )
    await _save_phone_status(r_steps, entity_id, update.status(), update.timestamp)

    dev_id = entity_id.split(".")[-1]
    # device_tracker.see's own keys only (HA answers 400 to unknown ones); speed and course are attributes.
    payload: dict[str, object] = {
        "dev_id": dev_id,
        "gps": [update.latitude, update.longitude],
        "gps_accuracy": update.gps_accuracy or 0,
        "source_type": update.source_type,
    }
    if update.battery is not None:
        payload["battery"] = update.battery
    extra = {k: v for k, v in (("speed", update.speed), ("course", update.bearing)) if v is not None}
    if extra:
        payload["attributes"] = extra

    async with get_client_insecure() as client, client.post(
        f"{_hub_base()}/api/services/device_tracker/see", headers=_ha_headers(), json=payload
    ) as resp:
        if resp.status >= 300:
            body = await resp.text()
            raise HTTPException(status_code=502, detail=f"HA error {resp.status}: {body}")
        return {"status": "ok", "entity_id": entity_id}


@app.post("/people/{entity_id:path}/record")
async def post_record(
    entity_id: str,
    update: LocationUpdate,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Directly record a telemetry breadcrumb without requiring HA."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r_steps = await get_redis()
    if update.daily_steps is not None and r_steps:
        await _record_daily_steps(
            r_steps,
            entity_id.split(".")[-1].lower(),
            update.daily_steps,
            update.timestamp,
            source="phone",
            user_timezone=getattr(update, "timezone", None),
        )
    await record_point(
        entity_id=entity_id,
        lat=update.latitude,
        lon=update.longitude,
        accuracy=update.gps_accuracy,
        speed=update.speed,
        bearing=update.bearing,
        battery=update.battery,
        timestamp=update.timestamp,
        activity=update.activity,
        device=update.device,
        status=update.status(),
        bt=update.bt,
    )
    await _save_phone_status(r_steps, entity_id, update.status(), update.timestamp)
    return {"status": "ok", "entity_id": entity_id}


async def calculate_telemetry(entity_id: str, hours: float = 24.0) -> dict:
    clean_id = entity_id.split(".")[-1].lower()

    # 1. Fetch HA states for entities and zones
    ha_available = _hub_target() is not None
    states = []
    if ha_available:
        try:
            states = await _ha_get_states()
        except Exception as e:
            log.warning(f"[Geo] Failed to fetch HA states for telemetry: {e}")

    # Extract all zones
    zones = []
    for s in _filter_entities(states, "zone"):
        attrs = s.get("attributes", {})
        zlat = attrs.get("latitude")
        zlon = attrs.get("longitude")
        if zlat is not None and zlon is not None:
            zones.append({
                "entity_id": s.get("entity_id"),
                "name": attrs.get("friendly_name") or s.get("entity_id", "").replace("zone.", "").replace("_", " ").title(),
                "latitude": float(zlat),
                "longitude": float(zlon),
                "radius": float(attrs.get("radius", 100)),
            })

    # Find target entity state from HA
    target_state = None
    for s in _filter_entities(states, "person") + _filter_entities(states, "device_tracker"):
        eid = s.get("entity_id", "").lower()
        fname = s.get("attributes", {}).get("friendly_name", "").lower()
        if eid == f"person.{clean_id}" or eid == f"device_tracker.{clean_id}" or clean_id in eid or clean_id in fname:
            target_state = s
            break

    # 2. Fetch history points from Redis
    points = await get_points_in_window(entity_id, hours=hours)

    cur_lat = None
    cur_lon = None
    cur_acc = None
    cur_bat = None
    cur_speed_mps = 0.0
    cur_bearing = 0.0
    latest_t = time.time()

    if points:
        latest = points[-1]
        cur_lat = latest.get("lat")
        cur_lon = latest.get("lon")
        cur_acc = latest.get("acc")
        cur_bat = latest.get("bat")
        cur_speed_mps = latest.get("spd", 0.0)
        cur_bearing = latest.get("brg", 0.0)
        latest_t = latest.get("t", latest_t)
    elif target_state:
        attrs = target_state.get("attributes", {})
        cur_lat = attrs.get("latitude")
        cur_lon = attrs.get("longitude")
        cur_acc = attrs.get("gps_accuracy")
        cur_bat = attrs.get("battery_level") or attrs.get("battery")
        cur_speed_mps = attrs.get("speed") or 0.0

    if cur_lat is None or cur_lon is None:
        return {
            "entity_id": entity_id,
            "friendly_name": target_state.get("attributes", {}).get("friendly_name", clean_id.title()) if target_state else clean_id.title(),
            "status": "unknown",
            "message": f"No recent location data available for {clean_id.title()}.",
        }

    friendly_name = (
        target_state.get("attributes", {}).get("friendly_name")
        if target_state
        else clean_id.title()
    )

    # 3. Derive speed if GPS speed was 0 but points moved recently
    if cur_speed_mps == 0.0 and len(points) >= 2:
        dt = points[-1].get("t", 0) - points[-2].get("t", 0)
        if 2 < dt < 600:
            dist_m = _haversine_distance(points[-2]["lat"], points[-2]["lon"], points[-1]["lat"], points[-1]["lon"])
            derived = dist_m / dt
            if dist_m > 10 and derived < 45.0:
                cur_speed_mps = derived

    cur_speed_mph = round(cur_speed_mps * 2.23694, 1)
    is_moving = cur_speed_mph >= 3.0

    # 4. Find matching & closest zones
    matched_zone = None
    closest_zone = None
    closest_dist_m = float("inf")
    home_dist_m = None

    for z in zones:
        dist_m = _haversine_distance(cur_lat, cur_lon, z["latitude"], z["longitude"])
        if z["entity_id"] == "zone.home":
            home_dist_m = dist_m
        if dist_m <= z["radius"] and (matched_zone is None or dist_m < _haversine_distance(cur_lat, cur_lon, matched_zone["latitude"], matched_zone["longitude"])):
            matched_zone = z
        if dist_m < closest_dist_m:
            closest_dist_m = dist_m
            closest_zone = z

    # 5. Top speed in window
    max_mps = cur_speed_mps
    for p in points:
        spd = p.get("spd", 0.0)
        if spd and spd < 50.0 and spd > max_mps:
            max_mps = spd
    top_speed_mph = round(max_mps * 2.23694, 1)

    # 6. Dwell time / stationary duration
    dwell_start_t = latest_t
    if matched_zone:
        zlat, zlon = matched_zone["latitude"], matched_zone["longitude"]
        zr = max(matched_zone["radius"], 120.0)
        for p in reversed(points):
            if _haversine_distance(p["lat"], p["lon"], zlat, zlon) <= zr:
                dwell_start_t = p["t"]
            else:
                break
    else:
        for p in reversed(points):
            if _haversine_distance(p["lat"], p["lon"], cur_lat, cur_lon) <= 100.0 and p.get("spd", 0.0) * 2.23694 < 3.0:
                dwell_start_t = p["t"]
            else:
                break

    dwell_seconds = max(0.0, time.time() - dwell_start_t)
    dwell_formatted = _format_duration(dwell_seconds)

    # 7. Total distance traveled in window
    total_dist_meters = 0.0
    for i in range(1, len(points)):
        p1 = points[i - 1]
        p2 = points[i]
        dt = p2.get("t", 0) - p1.get("t", 0)
        if dt > 0:
            step_m = _haversine_distance(p1["lat"], p1["lon"], p2["lat"], p2["lon"])
            implied_spd = step_m / dt
            if step_m > 15 and 1.2 <= implied_spd <= 55.0:
                total_dist_meters += step_m

    distance_traveled_miles = round(total_dist_meters * 0.000621371, 1)

    # 8. Frequented locations
    zone_dwells: dict[str, dict] = {}
    if points:
        for i in range(len(points)):
            p = points[i]
            dt = 60.0
            if i < len(points) - 1:
                dt = max(10.0, min(1800.0, points[i + 1].get("t", 0) - p.get("t", 0)))
            z_hit = None
            for z in zones:
                if _haversine_distance(p["lat"], p["lon"], z["latitude"], z["longitude"]) <= z["radius"]:
                    z_hit = z["name"]
                    break
            if z_hit:
                if z_hit not in zone_dwells:
                    zone_dwells[z_hit] = {"name": z_hit, "seconds": 0.0, "visits": 0}
                zone_dwells[z_hit]["seconds"] += dt

    frequented_locations = sorted(
        [
            {
                "name": v["name"],
                "dwell_seconds": int(v["seconds"]),
                "dwell_formatted": _format_duration(v["seconds"]),
            }
            for v in zone_dwells.values()
        ],
        key=lambda x: x["dwell_seconds"],
        reverse=True,
    )

    # 9. Vehicle & travel cost (computed only if an actual vehicle has been assigned)
    r = await get_redis()
    vehicle_info = None
    if r:
        try:
            assigned_id = await r.get(f"geo:user_vehicle:{clean_id}")
            if assigned_id and assigned_id != "none":
                raw_veh = await r.hget("geo:vehicles", assigned_id)
                if raw_veh:
                    veh_dict = json.loads(raw_veh)
                    mpg = float(veh_dict.get("mpg", 0.0))
                    cost_per_unit = float(veh_dict.get("cost_per_gallon", 0.0))
                    gallons = (distance_traveled_miles / mpg) if mpg > 0 else 0.0
                    cost = round(gallons * cost_per_unit, 2)
                    vehicle_info = {
                        **veh_dict,
                        "gallons_used": round(gallons, 2),
                        "estimated_cost_usd": cost,
                    }
        except Exception as e:
            log.warning(f"[Geo] Redis vehicle read error: {e}")

    # 10. Natural speech human summary
    steps_today = None
    week_steps: dict[str, int] = {}
    recent_workouts: list[dict] = []
    if r:
        try:
            history = await _get_daily_steps(r, clean_id, 7)
            if history:
                tz = ZoneInfo(APP_TIMEZONE)
                today = datetime.now(tz).strftime("%Y-%m-%d")
                if today in history and history[today] > 0:
                    steps_today = history[today]
                week_steps = history
        except Exception as e:
            log.warning(f"[Geo] Telemetry steps read failed for {clean_id}: {e}")
        try:
            ids = await r.zrevrange(f"geo:workouts:user:{clean_id}", 0, 4)
            for wid in ids:
                raw = await r.get(f"geo:workout:{wid}")
                if raw:
                    w = json.loads(raw)
                    recent_workouts.append({
                        "id": w.get("id"),
                        "activity_type": w.get("activity_type"),
                        "label": WORKOUT_TYPES.get(w.get("activity_type"), {}).get("label", w.get("activity_type")),
                        "start_time": w.get("start_time"),
                        "duration_seconds": w.get("duration_seconds"),
                        "distance_miles": w.get("distance_miles"),
                        "steps": w.get("steps"),
                    })
        except Exception as e:
            log.warning(f"[Geo] Telemetry workouts read failed for {clean_id}: {e}")

    if is_moving:
        dir_txt = f" (heading {int(cur_bearing)}°)" if cur_bearing else ""
        if home_dist_m is not None:
            home_miles = round(home_dist_m * 0.000621371, 1)
            dist_txt = f", about {home_miles} miles from Home"
        elif closest_zone:
            c_miles = round(closest_dist_m * 0.000621371, 1)
            dist_txt = f", {c_miles} miles from {closest_zone['name']}"
        else:
            dist_txt = ""
        speech = f"{friendly_name} is currently traveling at {cur_speed_mph} mph{dir_txt}{dist_txt}. Top speed today was {top_speed_mph} mph."
    elif matched_zone:
        zname = matched_zone["name"]
        speech = f"{friendly_name} is at {zname}. Dwell time: {dwell_formatted}."
    else:
        if closest_zone:
            c_miles = round(closest_dist_m * 0.000621371, 1)
            loc_ref = f"{c_miles} miles from {closest_zone['name']}"
        else:
            loc_ref = f"coordinates ({round(cur_lat, 4)}, {round(cur_lon, 4)})"
        speech = f"{friendly_name} is currently still near {loc_ref} (still for {dwell_formatted})."

    if steps_today is not None:
        speech += f" {friendly_name} has taken {steps_today:,} steps today."
    if recent_workouts:
        w = recent_workouts[0]
        w_label = w.get("label") or "workout"
        w_dist = w.get("distance_miles") or 0
        speech += f" Last {w_label.lower()}: {w_dist} miles."

    if cur_bat is not None:
        # "Tablet battery" for a member who has only tablets; just "Battery"
        # when they have both or identity cannot say.
        device = device_noun.noun(await device_noun.kinds(clean_id))
        label = f"{device.capitalize()} battery" if device in device_noun.MOBILE_KINDS else "Battery"
        speech += f" {label} is at {cur_bat}%."

    return {
        "status": "ok",
        "entity_id": entity_id,
        "friendly_name": friendly_name,
        "latitude": cur_lat,
        "longitude": cur_lon,
        "accuracy": cur_acc,
        "battery": cur_bat,
        "is_moving": is_moving,
        "current_speed_mph": cur_speed_mph,
        "top_speed_mph": top_speed_mph,
        "current_zone": matched_zone["name"] if matched_zone else None,
        "closest_zone": closest_zone["name"] if closest_zone else None,
        "closest_zone_distance_miles": round(closest_dist_m * 0.000621371, 1) if closest_zone else None,
        "distance_to_home_miles": round(home_dist_m * 0.000621371, 1) if home_dist_m is not None else None,
        "dwell_time_seconds": int(dwell_seconds),
        "dwell_time_formatted": dwell_formatted,
        "distance_traveled_miles": distance_traveled_miles,
        "frequented_locations": frequented_locations,
        "vehicle": vehicle_info,
        "steps_today": steps_today,
        "daily_steps_week": week_steps,
        "recent_workouts": recent_workouts,
        "speech": speech,
    }


async def _zones() -> list[dict]:
    """Every place on HomeHub, private ones included (``hub_places.to_zone`` shape). Raises
    ``hub_places.PlacesUnavailable`` with no HomeHub or when it does not answer."""
    return await hub_places.fetch_all()


NOMINATIM_PUBLIC_URL = "https://nominatim.openstreetmap.org"


#: Request parameters that say where someone is; never sent to the public service.
_POSITION_PARAMS = frozenset({"lat", "lon", "viewbox", "bounded"})


async def _nominatim(path: str, params: dict, timeout_s: float = 6.0, *, allow_public: bool = False):
    """GET Nominatim's ``search`` or ``reverse`` from the self-hosted one
    (NOMINATIM_URL, docker-compose ``nominatim``). Raises when it does not answer.

    The public service (nominatim.openstreetmap.org) is asked only when the
    caller allows it (``allow_public``), only to ``search`` for text someone
    typed (an event's address, a fuel-price town), and never with a position:
    the bias box is dropped for it. Naming where a family member is
    (``reverse``) never leaves the house; outside the regions the household
    Nominatim covers (osrm/regions.txt) those callers fall back to coordinates.
    """
    bases = [b.rstrip("/") for b in (NOMINATIM_URL,) if b]
    if allow_public and path == "search":
        bases.append(NOMINATIM_PUBLIC_URL)
    answer, error = None, None
    for base in bases:
        query = {**params, "format": "json"}
        if base == NOMINATIM_PUBLIC_URL:
            query = {k: v for k, v in query.items() if k not in _POSITION_PARAMS}
        try:
            client = get_client_insecure()
            async with client.get(f"{base}/{path}", params=query,
                                  headers={"User-Agent": "SharedLLM/1.0"},
                                  timeout=aiohttp.ClientTimeout(total=timeout_s)) as resp:
                answer = await resp.json(content_type=None)
        except Exception as e:
            error = e
            continue
        if answer and not (isinstance(answer, dict) and answer.get("error")):
            return answer
    if answer is not None:
        return answer
    raise error or RuntimeError("no geocoder")


#: Forward-geocoded places are kept this long (misses for a day).
GEOCODE_TTL_S = 30 * 86400
GEOCODE_MISS_TTL_S = 86400
#: How far around the person a place name is looked for first (degrees).
GEOCODE_BIAS_DEG = 0.75


def _city_label_from_nominatim(data: dict) -> str | None:
    """A concise city and region label, or None when no locality is known."""
    if not isinstance(data, dict):
        return None
    addr = data.get("address") or {}
    if not isinstance(addr, dict):
        return None
    locality = None
    for field in ("city", "town", "village", "municipality", "hamlet", "city_town", "suburb", "county"):
        value = addr.get(field)
        if isinstance(value, str) and value.strip():
            locality = value.strip()
            break
    if locality is None:
        return None

    iso = str(addr.get("ISO3166-2-lvl4") or "").strip()
    cc = str(addr.get("country_code") or "").strip().lower()
    if cc in ("us", "ca", "au") and "-" in iso:
        region = iso.rsplit("-", 1)[1].strip().upper()
    else:
        region = str(addr.get("state") or "").strip()
        if not region and cc not in ("", "us"):
            region = str(addr.get("country") or "").strip()
    if region and region.lower() != locality.lower():
        return f"{locality}, {region}"
    return locality


async def _resolve_city_name(lat: float, lon: float) -> str | None:
    """Resolve a coordinate to a city label, using Redis and both geocoders."""
    try:
        rlat, rlon = round(lat, 2), round(lon, 2)
    except Exception:
        return None
    key = f"geo:city:{rlat:.2f},{rlon:.2f}"
    try:
        r = await get_redis()
    except Exception as e:
        log.debug("[Geo] Redis unavailable for city name: %s", e)
        r = None
    try:
        cached = await r.get(key) if r else None
    except Exception as e:
        log.debug("[Geo] City name cache read failed: %s", e)
        cached = None
    if cached is not None:
        return None if cached == "__miss__" else cached or None

    label = None
    # The household Nominatim only: this names where someone is (see _nominatim).
    bases = [b.rstrip("/") for b in (NOMINATIM_URL,) if b]
    for base in bases:
        try:
            client = get_client_insecure()
            async with client.get(
                f"{base}/reverse",
                params={"lat": rlat, "lon": rlon, "zoom": 10, "addressdetails": 1, "format": "json"},
                headers={"User-Agent": "SharedLLM/1.0"},
                timeout=aiohttp.ClientTimeout(total=4.0),
            ) as resp:
                answer = await resp.json(content_type=None)
        except Exception as e:
            log.debug("[Geo] City name lookup failed at %s: %s", base, e)
            continue
        label = _city_label_from_nominatim(answer)
        if label is not None:
            break

    if r:
        try:
            await r.set(key, label or "__miss__", ex=GEOCODE_TTL_S if label else 3600)
        except Exception as e:
            log.debug("[Geo] City name cache write failed: %s", e)
    return label


async def _geocode_place(text: str, near: tuple[float, float] | None = None) -> dict | None:
    """An address or place name ("Dr. Lee, 12 Oak St") to coordinates via
    Nominatim, preferring matches near ``near``; cached in Redis."""
    query = " ".join(text.split())[:200]
    if len(query) < 3:
        return None
    r = await get_redis()
    key = f"geo:geocode:{query.lower()}"
    cached = await r.get(key) if r else None
    if cached is not None:
        hit = json.loads(cached)
        return hit or None
    params = {"q": query, "limit": "1"}
    if near:
        lat, lon = near
        d = GEOCODE_BIAS_DEG
        params["viewbox"] = f"{lon - d},{lat + d},{lon + d},{lat - d}"
    try:
        data = await _nominatim("search", params, timeout_s=8, allow_public=True)
    except Exception as e:
        log.warning(f"[Geo] Nominatim search failed for {query!r}: {e}")
        return None  # not cached: try again next time
    hit = None
    if isinstance(data, list) and data:
        top = data[0]
        hit = {"name": query, "latitude": float(top["lat"]), "longitude": float(top["lon"]), "radius": 100.0}
    if r:
        await r.set(key, json.dumps(hit), ex=GEOCODE_TTL_S if hit else GEOCODE_MISS_TTL_S)
    return hit


#: Ways of asking for a walking ETA, from the LLM and from a phrase.
_WALKING_MODES = {"walking", "walk", "foot", "on foot", "on_foot"}


def eta_route(mode: str | None) -> tuple[str | None, str, str]:
    """(OSRM server, OSRM profile, canonical mode) for an ETA.

    The profile is part of the URL, not of the server, so the walking server
    (OSRM_FOOT_URL) must be asked for ``/route/v1/foot/``; asking a foot server
    for ``driving`` is a 400 that reads as "the road network is down"."""
    if (mode or "").strip().lower() in _WALKING_MODES:
        return OSRM_FOOT_URL, "foot", "walking"
    return OSRM_URL, "driving", "driving"


async def _destination(to: str, near: tuple[float, float] | None = None,
                       viewer: str | None = None) -> dict | None:
    """A destination by HA zone (entity id or name, "home" by default),
    "lat,lon", or else an address / place name (geocoded near ``near``):
    {"name", "latitude", "longitude", "radius"}.

    A name is matched against the places ``viewer`` may see: the household's
    zones plus that person's own private saved places. Without a viewer only
    the household's are considered, so naming someone else's private place
    finds nothing rather than silently routing there."""
    key = (to or "home").strip()
    if re.fullmatch(r"-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?", key):
        lat, lon = (float(v) for v in key.split(","))
        return {"name": f"{lat:.4f}, {lon:.4f}", "latitude": lat, "longitude": lon, "radius": 50.0}
    want = key.lower().removeprefix("zone.")
    try:
        zones = await _zones()
        known = hub_places.for_person(zones, viewer) if viewer else hub_places.family(zones)
    except hub_places.PlacesUnavailable:
        known = []
    for z in known:
        if want in (z["entity_id"].lower().removeprefix("zone."), z["name"].lower()):
            return z
    return await _geocode_place(key, near)


async def _latest_fix(r, clean: str) -> dict | None:
    if not r:
        return None
    zrevrange = getattr(r, "zrevrange", None)
    if zrevrange is None:
        return None
    try:
        raw = await zrevrange(f"geo:history:{clean}", 0, 0)
    except Exception:
        return None
    return json.loads(raw[0]) if raw else None


async def compute_eta(clean: str, to: str = "home", viewer: str | None = None,
                      mode: str | None = "driving") -> dict:
    """Travel time from someone's latest fix to a destination by road (OSRM).
    Raises HTTPException with the reason when it cannot be given.

    ``viewer`` is the person asking: it is only used to resolve their own
    private saved places, and only when they are asking about themselves, so
    no one's private place is ever named on someone else's behalf."""
    r = await get_redis()
    fix = await _latest_fix(r, clean)
    if not fix:
        raise HTTPException(status_code=404, detail=f"No location for {clean}")
    who = (viewer or "").strip().lower()
    dest = await _destination(to, (fix["lat"], fix["lon"]), who if who == clean else None)
    if not dest:
        raise HTTPException(status_code=404, detail=f"No place called '{to}' (a zone, an address or lat,lon)")
    server, profile, canonical = eta_route(mode)
    straight = _haversine_distance(fix["lat"], fix["lon"], dest["latitude"], dest["longitude"])
    out = {
        "user_id": clean,
        "to": dest["name"],
        "mode": canonical,
        "fix_time": fix.get("t"),
        "fix_age_s": round(time.time() - float(fix.get("t", time.time()))),
        "moving": float(fix.get("spd") or 0) >= 2.0,
    }
    if straight <= dest["radius"]:
        return {**out, "arrived": True, "duration_s": 0, "distance_m": 0, "eta": fix.get("t")}
    route = await map_match.route((fix["lat"], fix["lon"]), (dest["latitude"], dest["longitude"]),
                                  server, profile=profile)
    if not route:
        raise HTTPException(status_code=503, detail="The road network cannot give a travel time right now")
    return {
        **out,
        "arrived": False,
        "duration_s": round(route["duration_s"]),
        "distance_m": round(route["distance_m"]),
        "eta": round(time.time() + route["duration_s"]),
    }


async def compute_place_eta(origin: str, to: str, viewer: str | None = None,
                            mode: str | None = "driving") -> dict:
    """Travel time between two places, neither of which is a person: a saved
    place, a zone, an address or "lat,lon" at each end (OSRM route).

    "How long to drive from here to the auction house" has no person in it, so
    there is no GPS fix to read; both ends are resolved as places."""
    who = (viewer or "").strip().lower() or None
    start = await _destination(origin, viewer=who)
    if not start:
        raise HTTPException(status_code=404, detail=f"No place called '{origin}' (a zone, an address or lat,lon)")
    dest = await _destination(to, (start["latitude"], start["longitude"]), who)
    if not dest:
        raise HTTPException(status_code=404, detail=f"No place called '{to}' (a zone, an address or lat,lon)")
    server, profile, canonical = eta_route(mode)
    straight = _haversine_distance(start["latitude"], start["longitude"], dest["latitude"], dest["longitude"])
    out = {"from": start["name"], "to": dest["name"], "mode": canonical}
    if straight <= dest["radius"]:
        return {**out, "arrived": True, "duration_s": 0, "distance_m": 0, "eta": round(time.time())}
    route = await map_match.route((start["latitude"], start["longitude"]),
                                  (dest["latitude"], dest["longitude"]), server, profile=profile)
    if not route:
        raise HTTPException(status_code=503, detail="The road network cannot give a travel time right now")
    return {
        **out,
        "arrived": False,
        "duration_s": round(route["duration_s"]),
        "distance_m": round(route["distance_m"]),
        "eta": round(time.time() + route["duration_s"]),
    }


async def _alert_recipients(r) -> list[str]:
    """Who may hear about someone's movements (each still checked against
    ``_viewer_may_see``): the whole family, so a parent whose own phone does
    not share location still gets their child's arrivals; plus anyone with a
    breadcrumb history the family list missed. This used to be the tracked
    users alone, and even a person named on a place's notify list was
    skipped if they did not run tracking themselves."""
    return sorted(set(await notify.family()) | set(await _tracked_users(r)))


async def _tracked_users(r) -> list[str]:
    """Usernames with a breadcrumb history (entity-id copies left out)."""
    users = set()
    async for key in r.scan_iter(match="geo:history:*"):
        name = (key.decode() if isinstance(key, bytes) else key).split(":", 2)[-1]
        if name and "." not in name:
            users.add(name)
    return sorted(users)


#: A position older than this is not "where they are" for who-is-closest.
CLOSEST_MAX_FIX_AGE_S = 3600


@app.get("/closest")
async def get_closest(
    to: str = Query(..., description="An HA zone (name or entity id) or lat,lon"),
    mode: str = Query("driving", description="driving (default) or walking"),
    viewer: str | None = None,
    is_admin: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Who can get to a place soonest, by travel time on the roads (OSRM
    table), among the people the viewer may see. Nearest first."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    dest = await _destination(to)
    if not dest:
        raise HTTPException(status_code=404, detail=f"No place called '{to}' (a saved place, a home hub zone or lat,lon)")
    r = await get_redis()
    now = time.time()
    people = []
    for user in await _tracked_users(r):
        try:
            await _require_may_view(viewer, user, is_admin)
        except HTTPException:
            continue
        fix = await _latest_fix(r, user)
        if fix and now - float(fix.get("t", 0)) <= CLOSEST_MAX_FIX_AGE_S:
            people.append((user, fix))
    if not people:
        return {"to": dest["name"], "people": []}
    server, profile, canonical = eta_route(mode)
    durations = await map_match.table([(f["lat"], f["lon"]) for _, f in people],
                                      [(dest["latitude"], dest["longitude"])], server, profile=profile)
    if durations is None:
        raise HTTPException(status_code=503, detail="The road network cannot give travel times right now")
    ranked = sorted(
        ({"user_id": u, "duration_s": round(row[0]), "fix_age_s": round(now - float(f.get("t", now)))}
         for (u, f), row in zip(people, durations, strict=True) if row and row[0] is not None),
        key=lambda x: x["duration_s"],
    )
    return {"to": dest["name"], "mode": canonical, "people": ranked}


async def _meetup_candidates(candidates: str | None, usable: list[tuple[str, dict]],
                             kinds: str | None = None) -> tuple[list[dict], bool]:
    """The candidate places: given as ``name@lat,lon`` entries, else, with
    ``kinds``, real places of those kinds (restaurants, parks, gas stations,
    stores) near the middle of the group, read from the household's own
    Nominatim database so nothing leaves the house -- else the household's
    places (the saved places and home hub zones), limited to the 25 nearest
    the group's centroid. Returns the places and whether the nearby lookup,
    when it was used, had data to search (the older paths: True)."""
    if candidates is not None and candidates.strip():
        places: list[dict] = []
        for item in candidates.split("|"):
            item = item.strip()
            if not item:
                continue
            name, sep, coords = item.partition("@")
            if not sep or not name.strip():
                raise HTTPException(status_code=400, detail=f"Bad candidate {item!r}: name@lat,lon")
            lat, lon = _point(coords, "candidate")
            places.append({"name": name.strip(), "lat": lat, "lon": lon})
        return places, True
    cx = sum(f["lat"] for _, f in usable) / len(usable)
    cy = sum(f["lon"] for _, f in usable) / len(usable)
    if kinds and kinds.strip():
        # Search wide enough to cover the whole group (half the widest
        # spread), never narrower than a walk nor wider than a whole town.
        spread = max(_haversine_distance(cx, cy, f["lat"], f["lon"]) for _, f in usable)
        radius_m = min(25000, max(1500, spread / 2))
        # OSRM's default max table size is 100, so keep people x places inside it.
        limit = max(1, 100 // len(usable))
        try:
            found = await nearby_places.nearby(cx, cy, radius_m, kinds.strip(), limit)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        places = []
        for place in found.get("places", []):
            entry = {"name": place["name"], "lat": place["lat"], "lon": place["lon"],
                     "kind": place["kind"], "type": place["type"]}
            if place.get("brand"):
                entry["brand"] = place["brand"]
            if place.get("address"):
                entry["address"] = place["address"]
            places.append(entry)
        return places, bool(found.get("available"))
    try:
        zones = await _zones()
    except hub_places.PlacesUnavailable:
        return [], True
    known = hub_places.family(zones)
    known.sort(key=lambda z: _haversine_distance(cx, cy, z["latitude"], z["longitude"]))
    return [{"name": z["name"], "lat": z["latitude"], "lon": z["longitude"]} for z in known[:25]], True


@app.get("/meetup")
async def get_meetup(
    people: str = Query(..., description="Comma-separated usernames (2 to 6)"),
    candidates: str | None = Query(None, description="|-separated name@lat,lon entries; default: the household's places"),
    kinds: str | None = Query(None, description="food,park,fuel,shop: meet at real places of these kinds near the middle"),
    mode: str = Query("driving", description="driving (default) or walking"),
    viewer: str | None = None,
    is_admin: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Places where the named people can all get soonest (OSRM table): each
    place's time for every person, ranked fairest first (the slowest
    person's time, then the sum). A person is skipped when the viewer may
    not see them or they have no fresh position."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    # Through FastAPI these are strings or None; called directly (as the
    # tests do) the Query default objects leak through -- absent either way.
    candidates = candidates if isinstance(candidates, str) else None
    kinds = kinds if isinstance(kinds, str) else None
    wanted: list[str] = []
    for name in (people or "").split(","):
        # The same cleaning _require_may_view applies, so "AVA" finds ava's
        # fix and "ava,AVA" is one person, not two.
        name = name.strip().split(".")[-1].strip().lower()
        if name and name not in wanted:
            wanted.append(name)
    if not 2 <= len(wanted) <= 6:
        raise HTTPException(status_code=400, detail="Give 2 to 6 people")
    r = await get_redis()
    now = time.time()
    usable: list[tuple[str, dict]] = []
    skipped: list[dict] = []
    for user in wanted:
        try:
            user = await _require_may_view(viewer, user, is_admin)
        except HTTPException:
            skipped.append({"user_id": user, "reason": "not_shared"})
            continue
        fix = await _latest_fix(r, user)
        if not fix or now - float(fix.get("t") or 0) > CLOSEST_MAX_FIX_AGE_S:
            skipped.append({"user_id": user, "reason": "stale"})
            continue
        usable.append((user, fix))
    if len(usable) < 2:
        raise HTTPException(status_code=400, detail="Fewer than 2 usable people")
    # The middle of the group: only used to search/price the area, never returned.
    cx = sum(f["lat"] for _, f in usable) / len(usable)
    cy = sum(f["lon"] for _, f in usable) / len(usable)
    places, nearby_available = await _meetup_candidates(candidates, usable, kinds=kinds)
    # The people's own positions are origins, never meetup places.
    own = {(round(f["lat"], 6), round(f["lon"], 6)) for _, f in usable}
    places = [p for p in places
              if (round(p["lat"], 6), round(p["lon"], 6)) not in own]
    server, profile, canonical = eta_route(mode)
    if not places:
        answer = {"mode": canonical, "people": [u for u, _ in usable], "skipped": skipped,
                  "places": []}
        if not nearby_available:
            answer["nearby_available"] = False
        return answer
    # OSRM's default max table size is 100, so keep people x candidates inside it.
    places = places[: max(1, 100 // len(usable))]
    matrix = await map_match.table([(f["lat"], f["lon"]) for _, f in usable],
                                   [(p["lat"], p["lon"]) for p in places], server, profile=profile)
    if matrix is None:
        raise HTTPException(status_code=503, detail="The road network cannot give travel times right now")
    ranked: list[dict] = []
    for j, p in enumerate(places):
        per_person: dict[str, int] = {}
        for i, (user, _) in enumerate(usable):
            row = matrix[i] if i < len(matrix) else None
            d = row[j] if row and j < len(row) else None
            if d is None:
                # Without a time from every person, the place is not a meetup.
                break
            per_person[user] = round(d)
        else:
            entry = {"name": p["name"], "lat": p["lat"], "lon": p["lon"],
                     "max_s": max(per_person.values()), "per_person": per_person}
            for key in ("kind", "type", "brand", "address"):
                if key in p:
                    entry[key] = p[key]
            ranked.append(entry)
    ranked.sort(key=lambda x: (x["max_s"], sum(x["per_person"].values())))
    asked: list[str] = []
    if kinds and kinds.strip() and not (candidates is not None and candidates.strip()):
        for kind in kinds.split(","):
            kind = kind.strip()
            if kind and kind not in asked:
                asked.append(kind)
    if asked:
        # One good place of every asked kind first (even when another kind
        # ranks higher), then fill by rank; the list stays sorted by rank.
        picked: list[dict] = []
        for kind in asked:
            for entry in ranked:
                if entry.get("kind") == kind and not any(e is entry for e in picked):
                    picked.append(entry)
                    break
        for entry in ranked:
            if len(picked) >= max(5, len(asked)):
                break
            if not any(e is entry for e in picked):
                picked.append(entry)
        picked.sort(key=lambda x: (x["max_s"], sum(x["per_person"].values())))
        chosen = picked
    else:
        chosen = ranked[:5]
    answer = {"mode": canonical, "people": [u for u, _ in usable], "skipped": skipped,
              "places": chosen}
    if not nearby_available:
        answer["nearby_available"] = False
    if any(p.get("kind") == "fuel" for p in chosen):
        prices = await _area_fuel_prices(cx, cy, None)
        if prices is not None:
            answer["fuel_prices"] = prices
    return answer


@app.get("/eta")
async def get_place_eta(
    to: str = Query(..., description="Destination: a saved place, a zone, an address or lat,lon"),
    origin: str | None = Query(None, description="Origin place, address or lat,lon (place-to-place)"),
    from_place: str | None = Query(None, description="Alias of origin, for an LLM that says 'from'"),
    user: str | None = Query(None, description="Who is travelling: their latest fix is the origin"),
    person: str | None = Query(None, description="Alias of user"),
    mode: str = Query("driving", description="driving (default) or walking"),
    viewer: str | None = None,
    is_admin: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """How long until a person gets somewhere, or between two places.

    With a person, the origin is their latest fix (and the same sharing
    consent as their location applies). With an origin place, neither end is
    a person: both are resolved as places, so "how long from here to the
    auction house" works without reading anyone's position."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    start = (origin or from_place or "").strip()
    if start:
        return await compute_place_eta(start, to, viewer=viewer, mode=mode)
    who = (user or person or "").strip()
    if not who:
        raise HTTPException(status_code=400, detail="Give an origin place, or a user to travel from")
    clean = await _require_may_view(viewer, who, is_admin)
    return await compute_eta(clean, to, viewer=viewer, mode=mode)


def _point(text: str, what: str) -> tuple[float, float]:
    try:
        lat_s, lon_s = (p.strip() for p in (text or "").split(","))
        lat, lon = float(lat_s), float(lon_s)
    except ValueError:
        raise HTTPException(status_code=422, detail=f"{what} must be lat,lon") from None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise HTTPException(status_code=422, detail=f"{what} is out of range")
    return lat, lon


@app.get("/route")
async def get_route(
    from_: str = Query(..., alias="from", description="Start as lat,lon"),
    to: str = Query(..., description="End as lat,lon"),
    mode: str = Query("driving", description="driving (default) or walking"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """The route between two points to draw on a map: its line, up to two
    alternatives and turn-by-turn steps (services/geo/directions.py), from the
    household's OSRM. Both ends are points the caller already has (their own
    position, a pin, a family member they can see), so no position is read here.
    ``problem`` is ``outside_map``, ``no_route`` or ``unavailable`` when there is none."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    a, b = _point(from_, "from"), _point(to, "to")
    server, profile, canonical = eta_route(mode)
    out = await directions.directions(a, b, server, profile)
    return {"mode": canonical, **out}


async def _area_fuel_prices(lat: float, lon: float, fuel: str | None) -> dict | None:
    """The AAA area averages for a point as ``{"source", "regular", optional
    "diesel"}``, or None when they cannot be fetched. The point is rounded
    to 2 decimals (about 1 km) so lookups share the price cache, and diesel
    is included only when asked for or a household vehicle burns it."""
    try:
        prices = await _fuel_prices_for_location(f"{lat:.2f},{lon:.2f}")
    except Exception as exc:
        log.debug(f"[places] fuel prices unavailable for the nearby answer: {exc}")
        return None
    regular = (prices.get("prices") or {}).get("regular")
    if regular is None:
        return None
    area = {"source": prices["source"], "regular": regular}
    diesel = (prices.get("prices") or {}).get("diesel")
    if diesel is not None and (fuel == "diesel" or await _household_has_diesel()):
        area["diesel"] = diesel
    return area


@app.get("/places/nearby")
async def get_places_nearby(
    near: str = Query(..., description="Centre as lat,lon"),
    kinds: str = Query("food,park,fuel,shop"),
    radius_m: int = Query(3000),
    limit: int = Query(20),
    fuel: str | None = Query(None, description="diesel to include diesel prices"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Real places near a point (restaurants, parks, gas stations, stores),
    read from the household's own Nominatim database, so no position leaves
    the house.

    When a fuel station is in the answer, ``fuel_prices`` carries the AAA
    area averages for the point -- state or metro averages, never one
    station's price. The point resolves through the household's own
    Nominatim only (reverse, never the public service) and is rounded to
    2 decimals (about 1 km) so lookups share the price cache.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    lat, lon = _point(near, "near")
    try:
        out = await nearby_places.nearby(lat, lon, radius_m, kinds, limit)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if any(place.get("kind") == "fuel" for place in out.get("places", [])):
        area = await _area_fuel_prices(lat, lon, fuel)
        if area is not None:
            out["fuel_prices"] = area
    return out


@app.get("/people/{entity_id:path}/eta")
async def get_eta(
    entity_id: str,
    to: str = Query("home"),
    mode: str = Query("driving", description="driving (default) or walking"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """How long until someone reaches a place, by road from their latest fix.
    Subject to the same sharing consent as their location."""
    clean = await _require_may_view(viewer, entity_id, is_admin)
    return await compute_eta(clean, to, viewer=viewer, mode=mode)


@app.get("/people/{entity_id:path}/telemetry")
async def get_telemetry_endpoint(
    entity_id: str,
    hours: float = Query(24.0, ge=0.1, le=168.0),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Calculate rich Life360-style telemetry: speed, dwell time, zones, frequented places, vehicle cost.

    A ``viewer`` must be allowed to see the person (sharing consent); the
    assistant passes the asker, so "where is X?" respects X's opt-out."""
    await _require_may_view(viewer, entity_id, is_admin)
    return await calculate_telemetry(entity_id, hours=hours)


@app.get("/telemetry/{entity_id:path}")
async def get_telemetry_alias(entity_id: str, hours: float = Query(24.0, ge=0.1, le=168.0)):
    return await calculate_telemetry(entity_id, hours=hours)


class VehiclePayload(BaseModel):
    id: str
    name: str
    mpg: float
    cost_per_gallon: float
    fuel_type: str = "regular"
    # ZIP code or city used for the daily AAA price refresh. Empty means the
    # home zone is used.
    fuel_price_location: str = ""


class VehicleAssignPayload(BaseModel):
    user_id: str
    vehicle_id: str | None = None


class VehicleBluetoothPayload(BaseModel):
    """Link a Bluetooth device to a vehicle, by its hardware address.

    ``kind`` is what the phone saw: ``classic`` (a paired head unit),
    ``le_public`` or ``le_static``. ``name`` is shown only; it is never the key.
    """
    address: str
    kind: str = vehicle_bluetooth.KIND_CLASSIC
    name: str = ""
    user: str = ""


async def _all_vehicles(r) -> list[dict]:
    out: list[dict] = []
    for raw in (await r.hgetall("geo:vehicles") or {}).values():
        try:
            v = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(v, dict) and v.get("id"):
            out.append(v)
    return out


async def _vehicle_from_bluetooth(r, addresses: list[str] | None) -> str | None:
    """The vehicle whose linked device the phone was connected to, or None."""
    reported = vehicle_bluetooth.clean_reported(addresses)
    if not reported:
        return None
    try:
        return vehicle_bluetooth.vehicle_for(vehicle_bluetooth.address_index(await _all_vehicles(r)), reported)
    except Exception as e:
        log.warning(f"[Geo] Could not read the vehicles for a Bluetooth match: {e}")
        return None


@app.get("/vehicles")
async def get_vehicles():
    """List all user-configured vehicles (no mock data)."""
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Vehicle store unavailable")
    try:
        data = await r.hgetall("geo:vehicles")
    except Exception as e:
        # Returning [] here made a Redis outage look like "no vehicles
        # configured", which the panel then invited the person to fix by adding
        # one they already had.
        log.warning(f"[Geo] Error listing vehicles: {e}")
        raise HTTPException(status_code=503, detail="Could not read the vehicles") from e
    if not data:
        return {"vehicles": []}
    return {"vehicles": [json.loads(v) for v in data.values()]}


@app.post("/vehicles")
async def save_vehicle(
    vehicle: VehiclePayload,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    saved = vehicle.model_dump()
    # Bluetooth links are made and removed only through their own routes; an
    # edit from the vehicle form (which knows nothing of them) keeps them.
    raw = await r.hget("geo:vehicles", vehicle.id)
    if raw:
        with contextlib.suppress(TypeError, ValueError):
            saved["bluetooth"] = vehicle_bluetooth.links_of(json.loads(raw))
    await r.hset("geo:vehicles", vehicle.id, json.dumps(saved))
    return {"status": "ok", "vehicle": saved}


@app.post("/vehicles/{vehicle_id}/bluetooth")
async def link_vehicle_bluetooth(
    vehicle_id: str,
    body: VehicleBluetoothPayload,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Link a Bluetooth device to a vehicle by its hardware address (409 when
    another vehicle already has it, 422 when the address is not a stable one)."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    vehicles = await _all_vehicles(r)
    vehicle = next((v for v in vehicles if v.get("id") == vehicle_id), None)
    if vehicle is None:
        raise HTTPException(status_code=404, detail="No such vehicle")
    try:
        addr = vehicle_bluetooth.normalise_address(body.address)
        if vehicle_bluetooth.owner_of([v for v in vehicles if v.get("id") != vehicle_id], addr):
            other = vehicle_bluetooth.owner_of(vehicles, addr) or {}
            raise HTTPException(status_code=409,
                                detail=f"That device is already linked to {other.get('name') or 'another vehicle'}")
        updated = vehicle_bluetooth.add_link(vehicle, vehicles, body.address, body.kind, body.name,
                                             body.user.split(".")[-1].lower())
    except vehicle_bluetooth.LinkError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    await r.hset("geo:vehicles", vehicle_id, json.dumps(updated))
    return {"status": "ok", "vehicle": updated}


@app.delete("/vehicles/{vehicle_id}/bluetooth/{address}")
async def unlink_vehicle_bluetooth(
    vehicle_id: str,
    address: str,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    raw = await r.hget("geo:vehicles", vehicle_id)
    if not raw:
        raise HTTPException(status_code=404, detail="No such vehicle")
    try:
        updated, removed = vehicle_bluetooth.remove_link(json.loads(raw), address)
    except vehicle_bluetooth.LinkError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if not removed:
        raise HTTPException(status_code=404, detail="That device is not linked to this vehicle")
    await r.hset("geo:vehicles", vehicle_id, json.dumps(updated))
    return {"status": "ok", "vehicle": updated}


@app.delete("/vehicles/{vehicle_id}")
async def delete_vehicle(
    vehicle_id: str,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    await r.hdel("geo:vehicles", vehicle_id)
    return {"status": "ok", "deleted": vehicle_id}


@app.get("/vehicles/assigned/{user_id}")
async def get_assigned_vehicle(user_id: str):
    r = await get_redis()
    clean_user = user_id.split(".")[-1].lower()
    if not r:
        raise HTTPException(status_code=503, detail="Vehicle store unavailable")
    vehicle_id = await r.get(f"geo:user_vehicle:{clean_user}")
    vehicle = None
    if vehicle_id and vehicle_id != "none":
        raw_veh = await r.hget("geo:vehicles", vehicle_id)
        if raw_veh:
            try:
                vehicle = json.loads(raw_veh)
            except Exception:
                vehicle = None
    return {"user_id": clean_user, "vehicle_id": vehicle_id, "vehicle": vehicle}


@app.post("/vehicles/assign")
async def assign_vehicle(
    assign: VehicleAssignPayload,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    clean_user = assign.user_id.split(".")[-1].lower()
    if assign.vehicle_id and assign.vehicle_id != "none":
        await r.set(f"geo:user_vehicle:{clean_user}", assign.vehicle_id)
    else:
        await r.delete(f"geo:user_vehicle:{clean_user}")
    return {"status": "ok", "user_id": clean_user, "vehicle_id": assign.vehicle_id}


# ---------------------------------------------------------------------------
# Trip Recording, Storage & Management (> 10 MPH)
# ---------------------------------------------------------------------------

class TripUpdatePayload(BaseModel):
    #: True puts back the vehicle Bluetooth detected (undoing a manual choice).
    vehicle_auto: bool | None = None
    vehicle_id: str | None = None
    vehicle_name: str | None = None
    fuel_type: str | None = None
    mpg: float | None = None
    cost_per_gallon: float | None = None
    activity_type: str | None = None
    notes: str | None = None
    start_name: str | None = None
    end_name: str | None = None
    start_address: str | None = None
    end_address: str | None = None


class TripSharePayload(BaseModel):
    """Manually assign riders who shared a trip (family members who rode along).

    The app sent ``rider_ids`` while this expected ``shared_with``, so every
    save from the Share dialog failed with a 422; both names are taken, so an
    app bundle from before the fix works too.
    """
    shared_with: list[str] = Field(validation_alias=AliasChoices("shared_with", "rider_ids"))  # user names or person entity ids


async def get_user_default_vehicle(user_id: str) -> dict:
    """Resolve the assigned vehicle for user or fallback to family default vehicle."""
    r = await get_redis()
    clean_user = user_id.split(".")[-1].lower()
    if r:
        try:
            assigned_id = await r.get(f"geo:user_vehicle:{clean_user}")
            if not assigned_id or assigned_id == "none":
                assigned_id = await r.get("geo:user_vehicle:default")
            if assigned_id and assigned_id != "none":
                raw_veh = await r.hget("geo:vehicles", assigned_id)
                if raw_veh:
                    return json.loads(raw_veh)
            # Fallback to first vehicle in geo:vehicles
            all_veh = await r.hgetall("geo:vehicles")
            if all_veh:
                return json.loads(next(iter(all_veh.values())))
        except Exception as e:
            log.warning(f"[Geo] Error resolving default vehicle: {e}")
    return {
        "id": "default_car",
        "name": "Default Vehicle",
        "mpg": 24.0,
        "fuel_type": "gasoline",
        "cost_per_gallon": 3.65,
    }


def group_shared_trips(trips: list[dict]) -> list[dict]:
    """Group trips that occurred in the same timeframe and location as shared trips.

    Manually-assigned riders (shared_manually=True) are preserved as-is;
    auto-detection never overrides an explicit user assignment.
    """
    n = len(trips)
    for i in range(n):
        t1 = trips[i]
        if t1.get("shared_manually"):
            t1["is_shared"] = bool(t1.get("shared_with"))
            continue
        shared_with = []

        t1_start = float(t1.get("start_time") or 0)
        t1_end = _trip_end(t1) or t1_start
        for j in range(n):
            if i == j:
                continue
            t2 = trips[j]
            t2_start = float(t2.get("start_time") or 0)
            t2_end = _trip_end(t2) or t2_start
            # Cheap necessary condition for ``_trips_related``'s time closeness:
            # starts within 15 min, or the intervals overlap at all. Anything
            # else cannot be time_close, so skip the location checks.
            if abs(t1_start - t2_start) > 900 and min(t1_end, t2_end) - max(t1_start, t2_start) <= 0:
                continue
            if t1.get("user_id") == t2.get("user_id"):
                continue

            if _trips_related(t1, t2):
                shared_with.append({
                    "user_id": t2.get("user_id"),
                    "user_name": t2.get("user_name") or t2.get("user_id", "").title(),
                    "trip_id": t2.get("id"),
                    "vehicle_name": t2.get("vehicle_name"),
                })

        if shared_with:
            t1["is_shared"] = True
            t1["shared_with"] = shared_with
            all_ids = sorted([t1.get("id", "")] + [s["trip_id"] for s in shared_with])
            t1["shared_group_id"] = f"shared_{all_ids[0]}"
        else:
            t1["is_shared"] = False
            t1["shared_with"] = []

    return trips


# How far back a finished trip may reach and still count as "the trip we just
# made" when presence notices fire (they fire minutes after the stop).
RECENT_TRIP_WINDOW_S = 2 * 60 * 60


def _trip_end(t: dict) -> float:
    return float(t.get("end_time") or t.get("last_moving_time") or t.get("last_point_time") or t.get("start_time") or 0)


def _trips_related(t1: dict, t2: dict) -> bool:
    """Whether two trips are one drive: the pairwise criteria
    ``group_shared_trips`` uses (start together, end together -- or mostly
    overlapping -- and the same route)."""
    t1_start = float(t1.get("start_time", 0))
    t1_end = _trip_end(t1) or t1_start
    t2_start = float(t2.get("start_time", 0))
    t2_end = _trip_end(t2) or t2_start
    t1_s_loc = t1.get("start_location") or {}
    t1_e_loc = t1.get("end_location") or {}
    t2_s_loc = t2.get("start_location") or {}
    t2_e_loc = t2.get("end_location") or {}

    time_close = abs(t1_start - t2_start) <= 900 and abs(t1_end - t2_end) <= 900
    if not time_close:
        overlap = max(0.0, min(t1_end, t2_end) - max(t1_start, t2_start))
        dur = max(60.0, min(t1_end - t1_start, t2_end - t2_start))
        time_close = (overlap / dur) >= 0.4

    if not time_close:
        return False

    s_dist = _haversine_distance(
        t1_s_loc.get("latitude", 0), t1_s_loc.get("longitude", 0),
        t2_s_loc.get("latitude", 0), t2_s_loc.get("longitude", 0),
    )
    e_dist = _haversine_distance(
        t1_e_loc.get("latitude", 0), t1_e_loc.get("longitude", 0),
        t2_e_loc.get("latitude", 0), t2_e_loc.get("longitude", 0),
    )
    same_s_name = bool(t1_s_loc.get("name") and t1_s_loc.get("name") == t2_s_loc.get("name") and not str(t1_s_loc.get("name", "")).startswith("Location ("))
    same_e_name = bool(t1_e_loc.get("name") and t1_e_loc.get("name") == t2_e_loc.get("name") and not str(t1_e_loc.get("name", "")).startswith("Location ("))

    return (s_dist <= 800 or same_s_name) and (e_dist <= 800 or same_e_name)


def _trip_shared_ids(trip: dict) -> set[str]:
    return {str(s.get("user_id") or "") for s in (trip.get("shared_with") or []) if isinstance(s, dict)}


def _trip_together_ids(trip: dict) -> set[str]:
    """People ``annotate_together`` already marked as riding with this trip."""
    return {
        str(s.get("user_id") or "")
        for s in (trip.get("together") or [])
        if isinstance(s, dict) and s.get("user_id")
    }


async def _trip_being_made(r, username: str) -> dict | None:
    """The trip ``username`` is on right now, or the one they finished within
    the last two hours (presence notices fire minutes after the stop)."""
    raw = await r.get(f"geo:active_trip:{username}")
    if raw:
        try:
            trip = json.loads(raw)
            trip.setdefault("end_time", _trip_end(trip))
            return trip
        except ValueError:
            pass
    since = time.time() - RECENT_TRIP_WINDOW_S
    try:
        ids = await r.zrevrangebyscore(f"geo:trips:user:{username}", "+inf", since, start=0, num=1)
    except Exception:
        return None
    for tid in ids or []:
        raw = await r.get(f"geo:trip:{tid}")
        if raw:
            with contextlib.suppress(ValueError):
                return json.loads(raw)
    return None


async def _safe_zrevrangebyscore(r, key: str, since: float, count: int) -> list:
    """``zrevrangebyscore`` for minimal Redis fakes: absent or failing is empty."""
    fn = getattr(r, "zrevrangebyscore", None)
    if fn is None:
        return []
    try:
        return await fn(key, "+inf", since, start=0, num=count) or []
    except Exception:
        return []


def _place_close(a: dict, b: dict, limit_m: float) -> bool:
    """Two trip locations name the same place, or sit within ``limit_m``."""
    if not isinstance(a, dict) or not isinstance(b, dict):
        return False
    a_name = str(a.get("name") or "")
    b_name = str(b.get("name") or "")
    if a_name and a_name == b_name and not a_name.startswith("Location ("):
        return True
    a_lat, a_lon = a.get("latitude"), a.get("longitude")
    b_lat, b_lon = b.get("latitude"), b.get("longitude")
    if a_lat is None or a_lon is None or b_lat is None or b_lon is None:
        return False
    return _haversine_distance(
        float(a_lat), float(a_lon), float(b_lat), float(b_lon),
    ) <= limit_m


async def _trip_recent_position(r, trip: dict, now: float) -> dict | None:
    """Where the trip's phone is now: its latest fix when fresh, else the
    trip's recorded end location."""
    user = str(trip.get("user_id") or "")
    fix = None
    if user:
        try:
            fix = await _latest_fix(r, user)
        except Exception:
            fix = None
    if isinstance(fix, dict):
        lat, lon = fix.get("lat"), fix.get("lon")
        t = float(fix.get("t") or 0)
        if lat is not None and lon is not None and now - t <= 600:
            return {"lat": float(lat), "lon": float(lon), "t": t}
    end = trip.get("end_location") or {}
    lat, lon = end.get("latitude"), end.get("longitude")
    if lat is not None and lon is not None:
        return {"lat": float(lat), "lon": float(lon), "t": _trip_end(trip)}
    return None


async def _trips_same_drive_active(r, mine: dict, theirs: dict, now: float) -> bool:
    """Active trips whose recorded end points have drifted apart because the
    two phones reported GPS 30-60 s apart at highway speed, but which started
    together and are still clearly driving the same route."""
    s1 = float(mine.get("start_time") or 0)
    s2 = float(theirs.get("start_time") or 0)
    if not s1 or not s2:
        return False
    if abs(s1 - s2) > 900 and proximity.overlap(mine, theirs) is None:
        return False
    if not _place_close(mine.get("start_location") or {}, theirs.get("start_location") or {}, 800.0):
        return False
    p1 = await _trip_recent_position(r, mine, now)
    p2 = await _trip_recent_position(r, theirs, now)
    if not p1 or not p2:
        return False
    dist = _haversine_distance(p1["lat"], p1["lon"], p2["lat"], p2["lon"])
    if abs(p1["t"] - p2["t"]) <= 120:
        return dist <= 400
    return dist <= 2000


def _trip_live_or_recent(trip: dict, now: float) -> bool:
    """A trip still in progress, or one that ended within the last 15 minutes."""
    if str(trip.get("status") or "") in ("in_progress", "active"):
        return True
    end = _trip_end(trip)
    return bool(end) and now - end <= 900


async def _co_travelers(r, person: str) -> set[str]:
    """Everyone on the same trip as ``person`` right now (or who finished the
    same drive within the last two hours), plus riders named on that trip and
    people whose trips are one drive (same vehicle, Bluetooth, route overlap).
    Used to skip per-person arrival notices for people sharing the drive."""
    mine = await _trip_being_made(r, person)
    if mine is None:
        return set()
    co = {u for u in _trip_shared_ids(mine) if u and u != person}
    co.update(u for u in _trip_together_ids(mine) if u and u != person)

    now = time.time()
    related: list[dict] = []
    related_ids: set[str] = set()

    # People who are on an active trip alongside this person's.
    try:
        keys = await r.keys("geo:active_trip:*")
    except Exception:
        keys = []
    for key in keys or []:
        if isinstance(key, bytes):
            key = key.decode()
        other = key.split("geo:active_trip:")[-1]
        if not other or other == person:
            continue
        try:
            raw = await r.get(key)
        except Exception:
            raw = None
        if not raw:
            continue
        try:
            theirs = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(theirs, dict):
            continue
        theirs.setdefault("end_time", _trip_end(theirs))
        trip_id = str(theirs.get("id") or "")
        if trip_id and trip_id in related_ids:
            continue
        if trip_id:
            related_ids.add(trip_id)
        related.append(theirs)
        if other in co:
            continue
        if (_trips_related(mine, theirs)
                or person in _trip_shared_ids(theirs)
                or person in _trip_together_ids(theirs)
                or other in _trip_shared_ids(mine)):
            co.add(other)
            continue
        start_gap = abs(float(mine.get("start_time") or 0) - float(theirs.get("start_time") or 0))
        if proximity.same_vehicle(mine, theirs) and (
                proximity.overlap(mine, theirs) is not None or start_gap <= 900):
            co.add(other)
            continue
        if await _trips_same_drive_active(r, mine, theirs, now):
            co.add(other)

    # People whose drive already finalized inside the window.
    since = now - RECENT_TRIP_WINDOW_S
    ids = await _safe_zrevrangebyscore(r, "geo:trips:all", since, 200)
    for tid in ids or []:
        try:
            raw = await r.get(f"geo:trip:{tid}")
        except Exception:
            raw = None
        if not raw:
            continue
        try:
            trip = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(trip, dict):
            continue
        other = str(trip.get("user_id") or "")
        if not other or other == person:
            continue
        trip_id = str(trip.get("id") or tid)
        if trip_id and trip_id not in related_ids:
            related_ids.add(trip_id)
            related.append(trip)
        if other in co:
            continue
        if (_trips_related(mine, trip)
                or person in _trip_shared_ids(trip)
                or person in _trip_together_ids(trip)
                or other in _trip_shared_ids(mine)):
            co.add(other)
            continue
        # A trip that finalized while the companion's is still in progress is
        # the same common arrival race as above: the completed copy is not in
        # ``geo:active_trip:*`` any more, so check it here too.
        start_gap = abs(float(mine.get("start_time") or 0) - float(trip.get("start_time") or 0))
        if proximity.same_vehicle(mine, trip) and (
                proximity.overlap(mine, trip) is not None or start_gap <= 900):
            co.add(other)
            continue
        if (_trip_live_or_recent(mine, now) or _trip_live_or_recent(trip, now)) and (
                await _trips_same_drive_active(r, mine, trip, now)):
            co.add(other)

    # Bluetooth-close sightings during the shared stretch confirm a same drive
    # even when the trip shapes themselves do not quite line up.
    if related:
        try:
            events = await _proximity_events_for_trips(r, [mine, *related])
        except Exception:
            events = []
        for theirs in related:
            other = str(theirs.get("user_id") or "")
            if not other or other == person or other in co:
                continue
            try:
                if proximity.together(mine, theirs, events):
                    co.add(other)
            except Exception:
                continue
    return co


async def _zone_state_of(r, user: str) -> dict | None:
    try:
        raw = await r.get(f"geo:zone_state:{user}")
    except Exception:
        return None
    if not raw:
        return None
    try:
        state = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return state if isinstance(state, dict) else None


async def _fresh_fix(r, user: str, now: float, max_age: float = 600.0) -> dict | None:
    try:
        fix = await _latest_fix(r, user)
    except Exception:
        return None
    if not isinstance(fix, dict):
        return None
    try:
        t = float(fix.get("t") or 0)
    except (TypeError, ValueError):
        return None
    if now - t > max_age:
        return None
    lat, lon = fix.get("lat"), fix.get("lon")
    if lat is None or lon is None:
        return None
    return {"lat": float(lat), "lon": float(lon), "t": t}


def _outside_zone(fix: dict, zone: dict) -> bool:
    try:
        radius = max(float(zone.get("radius") or 0.0), PRESENCE_MIN_RADIUS_M)
        return _haversine_distance(
            fix["lat"], fix["lon"],
            float(zone["latitude"]), float(zone["longitude"]),
        ) > radius
    except (KeyError, TypeError, ValueError):
        return False


async def _presence_other_candidates(r, person: str, candidates: set[str] | None) -> set[str]:
    """The people to test for shared context, without trusting a minimal fake
    Redis to implement every command."""
    if candidates is not None:
        return {str(c) for c in candidates if c and str(c) != person}
    out: set[str] = set()
    with contextlib.suppress(Exception):
        out.update(await _tracked_users(r))
    try:
        keys = await r.keys("geo:proximity:*")
    except Exception:
        keys = []
    for key in keys or []:
        if isinstance(key, bytes):
            key = key.decode()
        # ``proximity.KEY_HASH`` is a hash of the household keys, not a user's
        # sightings set: treating it as a user adds a fake "keys" candidate and
        # every presence event then hits WRONGTYPE on it.
        if key == proximity.KEY_HASH:
            continue
        name = key.split("geo:proximity:", 1)[-1]
        if name and ":" not in name:
            out.add(name)
    out.discard(person)
    return out


async def _close_others_now(
    r, person: str, candidates: set[str], now: float,
    window_s: float = proximity.NEAR_NOW_S,
) -> set[str]:
    """People whose phone has been Bluetooth-close to ``person`` lately."""
    users = sorted(set(candidates) | {person})
    try:
        events = await _proximity_events(r, users, now - window_s, now)
    except Exception:
        return set()
    out: set[str] = set()
    try:
        near = proximity.near_now(events, person, now, window_s=window_s)
    except Exception:
        return out
    for item in near:
        if item.get("band") in proximity.CLOSE_BANDS:
            other = str(item.get("user_id") or "")
            if other and other != person:
                out.add(other)
    return out


async def _same_area_now(r, person: str, other: str, now: float) -> bool:
    """Both phones have fresh fixes, close in time and within 400 m."""
    mine = await _fresh_fix(r, person, now)
    theirs = await _fresh_fix(r, other, now)
    if not mine or not theirs:
        return False
    if abs(mine["t"] - theirs["t"]) > 180:
        return False
    return _haversine_distance(
        mine["lat"], mine["lon"], theirs["lat"], theirs["lon"],
    ) <= 400


async def _stayed_in_zone(r, other: str, zone: dict, now: float) -> bool:
    """Whether ``other`` is still sitting inside the place ``person`` left."""
    state = await _zone_state_of(r, other)
    fix = await _fresh_fix(r, other, now)
    if not state:
        # No zone state yet (e.g. a phone that just came online): a fresh fix
        # inside the place still proves they stayed.
        return bool(fix and not _outside_zone(fix, zone))
    zone_id = str(zone.get("entity_id") or "")
    if str(state.get("zone") or "") != zone_id:
        return False
    if state.get("leaving_since") is not None:
        return False
    return not (fix and _outside_zone(fix, zone))


async def _arrived_recently(r, other: str, zone_id: str, now: float) -> bool:
    """Whether ``other`` arrived at ``zone_id`` within the grouping window.

    ``geo:zone_state``'s ``t`` moves with every fix, so arrival time is read
    from ``entered_at`` (kept by ``_presence_transition``) or the per-person
    arrival dedupe key, never from ``t`` alone."""
    state = await _zone_state_of(r, other)
    if state and str(state.get("zone") or "") == zone_id:
        entered = state.get("entered_at")
        if entered is not None:
            try:
                return abs(now - float(entered)) <= max(300.0, 2 * PRESENCE_GROUP_WINDOW_S)
            except (TypeError, ValueError):
                pass
    if state and str(state.get("pending") or "") == zone_id:
        return True
    try:
        return bool(await r.get(f"geo:presence_notified:{other}:{zone_id}:arrived"))
    except Exception:
        return False


async def _co_travelers_for_presence(
    r, person: str, kind: str, zone: dict, now: float | None = None,
    candidates: set[str] | None = None,
) -> set[str]:
    """The people who should not get a notice about ``person``'s movement:
    same Wander trip, Bluetooth-close, or same-area phones that left together.

    For an arrival, someone already sitting at the destination is never
    suppressed: they only count when they arrived recently too."""
    now = time.time() if now is None else float(now)
    zone_id = str(zone.get("entity_id") or "")
    co = set(await _co_travelers(r, person))
    others = await _presence_other_candidates(r, person, candidates)
    # A departure only counts Bluetooth closeness during/after the dwell: a
    # sighting from before they left (same house, same office) must not hide
    # the notice from someone who stayed behind.
    window_s = proximity.NEAR_NOW_S
    if kind == "departed":
        window_s = min(proximity.NEAR_NOW_S, DEPART_DWELL_S)
    nearby = await _close_others_now(r, person, others, now, window_s=window_s)
    others.update(nearby)
    others.discard(person)
    for other in sorted(others):
        if other in co:
            continue
        same_area = await _same_area_now(r, person, other, now)
        if kind == "departed":
            if other in nearby and not await _stayed_in_zone(r, other, zone, now):
                co.add(other)
                continue
            if same_area:
                fix = await _fresh_fix(r, other, now)
                if fix and _outside_zone(fix, zone):
                    co.add(other)
        elif (other in nearby or same_area) and await _arrived_recently(r, other, zone_id, now):
            co.add(other)
    return co


# Address keys Nominatim uses for named places / businesses (not streets).
_POI_ADDRESS_KEYS = (
    "shop", "amenity", "tourism", "office", "craft", "leisure",
    "historic", "club", "healthcare", "place_of_worship", "railway",
    "public_transport", "aeroway", "boundary", "industrial", "building",
)
# How far (m) a POI / HA zone may be from the point and still label it.
_PLACE_RADIUS_M = 200.0


async def _nominatim_reverse_details(lat: float, lon: float) -> dict | None:
    """Reverse-geocode via OSM Nominatim. Returns raw dict (addressdetails on)."""
    try:
        data = await _nominatim("reverse", {"lat": lat, "lon": lon, "zoom": 18, "addressdetails": 1})
        if not isinstance(data, dict) or not data.get("display_name"):
            return None
        return data
    except Exception as e:
        log.warning(f"[Geo] Nominatim reverse geocode failed for ({lat}, {lon}): {e}")
        return None


def _poi_label_from_nominatim(data: dict) -> str | None:
    """Extract a business / place-of-interest name from a Nominatim reverse result."""
    if not isinstance(data, dict):
        return None
    # Top-level name is usually the POI (store, church, park...) when present.
    name = data.get("name")
    if name and isinstance(name, str) and name.strip():
        # Skip when name is just the street echoed back.
        addr = data.get("address") or {}
        road = addr.get("road") or ""
        if road and name.strip().lower() == road.strip().lower():
            return None
        return name.strip()
    addr = data.get("address") or {}
    for key in _POI_ADDRESS_KEYS:
        val = addr.get(key)
        if val and isinstance(val, str) and val.strip() and not val.strip().isdigit():
            # Nominatim sometimes puts the type slug here ("supermarket") and the
            # proper name in display_name's first segment, so prefer a titled form.
            display = (data.get("display_name") or "").split(",")[0].strip()
            if display and display.lower() != val.strip().lower():
                return display
            return val.strip().title() if val.strip().islower() else val.strip()
    return None


def _street_label_from_nominatim(data: dict) -> str | None:
    """Street / neighbourhood-only label, the last resort before coordinates."""
    if not isinstance(data, dict):
        return None
    addr = data.get("address") or {}
    label_parts = []
    for key in ("house_number", "road", "neighbourhood", "suburb", "city_town",
                "town", "village", "city", "county"):
        val = addr.get(key)
        if val and val not in label_parts:
            label_parts.append(str(val))
    if label_parts:
        return ", ".join(label_parts[:3])
    display = data.get("display_name")
    if display:
        return str(display).split(",")[0].strip()
    return None


async def _nominatim_reverse(lat: float, lon: float) -> str | None:
    """Reverse-geocode coordinates to a human-readable place name via OSM Nominatim."""
    data = await _nominatim_reverse_details(lat, lon)
    if not data:
        return None
    poi = _poi_label_from_nominatim(data)
    if poi:
        return poi
    return _street_label_from_nominatim(data)


async def _closest_ha_zone(lat: float, lon: float) -> str | None:
    """Nearest family place that contains the point: a hub zone or a saved place.

    From the same cached source as ``/place-name`` and presence
    (``_zones_cached``), not a read of every hub state per lookup: trip lists
    resolve many points, and each one used to ask the hub (or a Home Assistant
    that was down) first.
    """
    best_name = None
    best_dist = None
    for z in hub_places.family(await _zones_cached()):  # names other people see: never a private place
        dist = _haversine_distance(lat, lon, z["latitude"], z["longitude"])
        if dist <= z["radius"] and (best_dist is None or dist < best_dist):
            best_dist, best_name = dist, z["name"]
    return best_name


async def _resolve_place_name(lat: float, lon: float) -> str:
    """Resolve coordinates to a place name.

    Priority (user requirement):
      1. Closest defined HA zone that contains the point
      2. Closest place of business / POI within _PLACE_RADIUS_M (OSM)
      3. Street / neighbourhood name only when no place or zone is nearby
      4. Coordinates as a last resort
    """
    # 1. Home Assistant zones (authoritative for known family places)
    zone_name = await _closest_ha_zone(lat, lon)
    if zone_name:
        return zone_name

    # 2-3. Nominatim: prefer a named POI within the radius, else street.
    data = await _nominatim_reverse_details(lat, lon)
    if data:
        poi = _poi_label_from_nominatim(data)
        if poi:
            # Nominatim reverse returns the nearest feature; when it names a POI
            # it is almost always within a couple hundred metres of the point.
            # Confirm with the feature centroid when coordinates are present.
            try:
                plat = float(data.get("lat")) if data.get("lat") is not None else None
                plon = float(data.get("lon")) if data.get("lon") is not None else None
                if plat is not None and plon is not None and _haversine_distance(lat, lon, plat, plon) > _PLACE_RADIUS_M:
                    poi = None
            except (TypeError, ValueError):
                pass
        if poi:
            return poi
        street = _street_label_from_nominatim(data)
        if street:
            return street

    # 4. Coordinates fallback
    return f"Location ({round(lat, 3)}, {round(lon, 3)})"


# Back-compat alias: trips use the cached resolver to avoid Nominatim on every fix.
def _resolve_zone_name(lat: float, lon: float):
    return _resolve_place_name_cached(lat, lon)

# Short-lived cache so get_trips / trip locations don't hammer Nominatim + HA.
# Least recently used, and sized for a family's whole trip history: it used to
# hold 512 names and was wiped whole when full, and one family Wander view has
# more start and end points than that, so every view resolved them all again
# (one at a time, Nominatim allows one request a second) and took ~8 s, right
# at the gateway's limit.
_PLACE_NAME_CACHE: OrderedDict[str, tuple[float, str]] = OrderedDict()
_PLACE_NAME_CACHE_TTL = 600.0
_PLACE_NAME_CACHE_MAX = 8192


def _place_cache_key(lat: float, lon: float) -> str:
    return f"{round(float(lat), 4)}:{round(float(lon), 4)}"


def _cached_place_name(lat: float, lon: float, now: float | None = None) -> str | None:
    key = _place_cache_key(lat, lon)
    hit = _PLACE_NAME_CACHE.get(key)
    if hit and ((now or time.time()) - hit[0]) < _PLACE_NAME_CACHE_TTL:
        _PLACE_NAME_CACHE.move_to_end(key)
        return hit[1]
    return None


async def _resolve_place_name_cached(lat: float, lon: float) -> str:
    cached = _cached_place_name(lat, lon)
    if cached is not None:
        return cached
    name = await _resolve_place_name(lat, lon)
    key = _place_cache_key(lat, lon)
    _PLACE_NAME_CACHE[key] = (time.time(), name)
    _PLACE_NAME_CACHE.move_to_end(key)
    while len(_PLACE_NAME_CACHE) > _PLACE_NAME_CACHE_MAX:
        _PLACE_NAME_CACHE.popitem(last=False)
    return name


#: How long a trip list may spend improving place names before it answers.
#: Names not resolved in time keep their stored label for this answer and are
#: finished in the background, so the next view has them.
TRIP_NAME_BUDGET_S = 2.0
_TRIP_NAME_CONCURRENCY = 4
_background_name_tasks: set[asyncio.Task] = set()


async def _upgrade_trip_place_names(trips: list[dict], budget: float = TRIP_NAME_BUDGET_S) -> None:
    """Replace street-only stored labels with a better place name, within ``budget``.

    Each distinct point is resolved once, a few at a time; whatever is not done
    when the budget runs out keeps resolving in the background.
    """
    wanted: dict[str, list[tuple[dict, str | None, float, float]]] = {}
    for trip in trips:
        for loc_key in ("start_location", "end_location"):
            entry = trip.get(loc_key)
            if not isinstance(entry, dict):
                continue
            lat = entry.get("latitude", entry.get("lat"))
            lon = entry.get("longitude", entry.get("lon"))
            if lat is None or lon is None:
                continue
            stored_name = entry.get("name") or entry.get("zone")
            if stored_name and not _is_street_only_name(stored_name):
                continue
            try:
                flat, flon = float(lat), float(lon)
            except (TypeError, ValueError):
                continue
            wanted.setdefault(_place_cache_key(flat, flon), []).append((entry, stored_name, flat, flon))
    if not wanted:
        return

    gate = asyncio.Semaphore(_TRIP_NAME_CONCURRENCY)

    async def one(key: str) -> None:
        entries = wanted[key]
        _entry, stored, lat, lon = entries[0]
        async with gate:
            name, _src = await _resolve_place_if_better(stored, lat, lon)
        for entry, stored_name, _la, _lo in entries:
            if name and name != stored_name:
                entry["name"] = name

    tasks = [asyncio.create_task(one(key)) for key in wanted]
    _done, pending = await asyncio.wait(tasks, timeout=budget)
    for task in tasks:
        if task.done() and not task.cancelled() and task.exception() is not None:
            log.debug("[Geo] place name for a trip failed: %s", task.exception())
    if pending:
        log.info("[Geo] trip list answered with %s place names still resolving", len(pending))
        for task in pending:
            _background_name_tasks.add(task)
            task.add_done_callback(_background_name_tasks.discard)


async def _resolve_place_details(lat: float, lon: float) -> dict:
    """Resolve coordinates to {name, address, source}.

    Name follows the same priority as _resolve_place_name (HA zone -> POI ->
    street -> coords). Address is the full Nominatim display_name; HA zones
    carry no street address so it stays None there.
    """
    address = None
    zone_name = await _closest_ha_zone(lat, lon)
    if zone_name:
        return {"name": zone_name, "address": None, "source": "ha_zone"}

    data = await _nominatim_reverse_details(lat, lon)
    if data:
        display = data.get("display_name")
        if display and isinstance(display, str):
            address = display.strip()
        poi = _poi_label_from_nominatim(data)
        if poi:
            try:
                plat = float(data.get("lat")) if data.get("lat") is not None else None
                plon = float(data.get("lon")) if data.get("lon") is not None else None
                if plat is not None and plon is not None and _haversine_distance(lat, lon, plat, plon) > _PLACE_RADIUS_M:
                    poi = None
            except (TypeError, ValueError):
                pass
        if poi:
            return {"name": poi, "address": address, "source": "osm"}
        street = _street_label_from_nominatim(data)
        if street:
            return {"name": street, "address": address, "source": "osm"}

    return {
        "name": f"Location ({round(lat, 3)}, {round(lon, 3)})",
        "address": address,
        "source": "coords",
    }


_PLACE_DETAILS_CACHE: dict[str, tuple[float, dict]] = {}


async def _resolve_place_details_cached(lat: float, lon: float) -> dict:
    key = _place_cache_key(lat, lon)
    hit = _PLACE_DETAILS_CACHE.get(key)
    now = time.time()
    if hit and (now - hit[0]) < _PLACE_NAME_CACHE_TTL:
        return dict(hit[1])
    details = await _resolve_place_details(lat, lon)
    if len(_PLACE_DETAILS_CACHE) > 512:
        _PLACE_DETAILS_CACHE.clear()
    _PLACE_DETAILS_CACHE[key] = (now, details)
    return dict(details)


_NEARBY_POI_RADIUS_M = 250
_NEARBY_POI_LIMIT = 8
#: Kinds of place worth offering as a trip's name.
_NEARBY_POI_CLASSES = frozenset({"amenity", "shop", "leisure", "tourism"})
#: Not places anyone would call where they went.
_NEARBY_POI_SKIP = frozenset({
    "parking", "parking_space", "parking_entrance", "bicycle_parking", "motorcycle_parking",
    "bench", "waste_basket", "recycling", "toilets", "drinking_water", "atm", "vending_machine",
    "post_box", "telephone", "charging_station", "fountain", "shelter", "picnic_table",
})
#: Where around the point to ask (north/east metre offsets): the centre, then a
#: ring at about 120 m. Each reverse answer is the nearest place to that spot.
_NEARBY_POI_OFFSETS_M = ((0, 0), (120, 0), (-120, 0), (0, 120), (0, -120),
                         (85, 85), (85, -85), (-85, 85), (-85, -85))


async def _nearby_pois(lat: float, lon: float) -> list[dict]:
    """Named businesses / places within ~250 m, from the household Nominatim.

    Returns best-first [{name, kind, latitude, longitude, distance_m}], or []
    when Nominatim does not answer; callers fall back to the geocoded address.

    This used to ask the public Overpass API, which sent the point (where a
    family member's trip began or ended) to an outside server. Nominatim's
    reverse lookup limited to points of interest (``layer=poi``) answers with
    the nearest one, so it is asked at the point and at a ring around it.
    """
    base = (NOMINATIM_URL or "").rstrip("/")
    if not base:
        return []

    async def nearest(north_m: float, east_m: float):
        plat = lat + north_m / 111_320.0
        plon = lon + east_m / (111_320.0 * max(0.1, math.cos(math.radians(lat))))
        try:
            client = get_client_insecure()
            async with client.get(
                f"{base}/reverse",
                params={"lat": f"{plat:.6f}", "lon": f"{plon:.6f}", "zoom": 18, "layer": "poi",
                        "namedetails": 1, "format": "json"},
                timeout=aiohttp.ClientTimeout(total=4),
            ) as resp:
                return await resp.json(content_type=None)
        except Exception as e:
            log.debug(f"[Geo] Nearby place lookup failed: {e}")
            return None

    answers = await asyncio.gather(*(nearest(n, e) for n, e in _NEARBY_POI_OFFSETS_M))
    seen: set[str] = set()
    results: list[dict] = []
    for ans in answers:
        if not isinstance(ans, dict) or "lat" not in ans:
            continue
        cls = ans.get("category") or ans.get("class") or ""
        kind = ans.get("type") or "place"
        if cls not in _NEARBY_POI_CLASSES or kind in _NEARBY_POI_SKIP:
            continue
        name = ((ans.get("namedetails") or {}).get("name") or ans.get("name") or "").strip()
        # Skip unnamed places and bare OSM type slugs ("fast_food").
        if not name or re.fullmatch(r"[a-z]+(_[a-z]+)*", name) or name.lower() in seen:
            continue
        try:
            plat, plon = float(ans["lat"]), float(ans["lon"])
        except (TypeError, ValueError):
            continue
        dist = _haversine_distance(lat, lon, plat, plon)
        if dist > _NEARBY_POI_RADIUS_M:
            continue
        seen.add(name.lower())
        results.append({
            "name": name,
            "kind": str(kind),
            "latitude": round(plat, 6),
            "longitude": round(plon, 6),
            "distance_m": round(dist),
        })
    results.sort(key=lambda c: c["distance_m"])
    return results[:_NEARBY_POI_LIMIT]


async def _ha_zones_containing(lat: float, lon: float) -> list[dict]:
    """The hub's zones whose radius contains the point, nearest first (from the zone cache)."""
    out: list[dict] = []
    for z in hub_places.family(await _zones_cached()):
        if z.get("custom"):
            continue  # Home and the drawn zones only, as before (saved places are ``custom``)
        dist = _haversine_distance(lat, lon, z["latitude"], z["longitude"])
        if dist <= z["radius"]:
            out.append({
                "name": z["name"],
                "kind": "zone",
                "latitude": z["latitude"],
                "longitude": z["longitude"],
                "distance_m": round(dist),
            })
    out.sort(key=lambda c: c["distance_m"])
    return out


def _address_candidates_from_nominatim(data: dict | None) -> list[dict]:
    """Street / neighbourhood / city labels from a Nominatim reverse result."""
    if not isinstance(data, dict):
        return []
    addr = data.get("address") or {}
    out: list[dict] = []
    seen: set[str] = set()

    def add(label, kind: str) -> None:
        if not isinstance(label, str):
            return
        label = label.strip()
        key = label.lower()
        if not label or key in seen:
            return
        seen.add(key)
        out.append({"name": label, "kind": kind})

    road = addr.get("road")
    if road:
        house = addr.get("house_number")
        add(f"{house} {road}".strip() if house else road, "address")
    add(addr.get("neighbourhood"), "area")
    add(addr.get("suburb"), "area")
    add(addr.get("city") or addr.get("town") or addr.get("village"), "area")
    return out


async def _finalize_active_trip(r, clean_user: str, trip: dict, now_ts: float) -> dict | None:
    """Persist an active trip as completed. Returns the completed trip, or None
    if it was too short to keep (< 0.2 mi). Always clears the active-trip key
    when the caller asks via the returned dict semantics (the caller deletes it)."""
    dist = float(trip.get("distance_miles", 0.0))
    start_t = float(trip.get("start_time", now_ts))
    end_t = float(trip.get("last_moving_time", now_ts))
    # A single fast fix is not a drive. Without this guard a 10 MPH sample
    # followed by a stop finalised as a 60-second "trip" whose only distance
    # came from a later breadcrumb inside the road-match window.
    if end_t <= start_t + 1.0:
        return None
    dur = max(60, int(end_t - start_t))
    # Low-speed fixes while the car is stopped still tell us where it stopped;
    # they extend the breadcrumb window without extending the driving time.
    route_end = max(end_t, float(trip.get("last_point_time", end_t)))

    # The road path, when OSRM can match the trail: its length is the trip's
    # distance (breadcrumbs joined by straight lines cut every corner), and a
    # trail that fits no road at all is a phantom made of position jumps, not
    # a drive. OSRM unreachable (None) keeps the breadcrumb figure.
    road = None
    try:
        crumbs = [json.loads(p) for p in await r.zrangebyscore(
            f"geo:history:{clean_user}", start_t - 30, route_end + 30)]
        road = await map_match.match(crumbs, OSRM_URL)
    except Exception as e:
        log.warning(f"[Geo] Road match failed for {trip.get('id')}: {e}")
    if road is not None and not road.get("matched"):
        log.info(f"[Geo] Discarding phantom trip {trip.get('id')}: its fixes fit no road")
        return None
    if road and road.get("confidence", 1.0) < MIN_TRIP_MATCH_CONFIDENCE:
        log.info(f"[Geo] Discarding phantom trip {trip.get('id')}: road match confidence {road['confidence']:.2f}")
        return None
    if road:
        dist = round(road["distance_m"] * 0.000621371, 2)
    if dist < 0.2:
        return None
    mpg = max(1.0, float(trip.get("mpg", 25.0)))
    cpg = float(trip.get("cost_per_gallon", 3.65))
    gallons = round(dist / mpg, 2)
    cost = round(gallons * cpg, 2)
    completed = {
        "id": trip["id"],
        "user_id": clean_user,
        "user_name": trip.get("user_name", clean_user.title()),
        "start_time": trip["start_time"],
        "end_time": end_t,
        "duration_seconds": dur,
        "distance_miles": dist,
        "top_speed_mph": trip.get("top_speed_mph", 0.0),
        "activity_type": trip.get("activity_type", "driving"),
        "start_location": trip.get("start_location"),
        "end_location": trip.get("end_location"),
        "vehicle_id": trip.get("vehicle_id"),
        "vehicle_name": trip.get("vehicle_name"),
        "vehicle_source": trip.get("vehicle_source") or vehicle_bluetooth.SOURCE_DEFAULT,
        "fuel_type": trip.get("fuel_type", "gasoline"),
        "mpg": mpg,
        "cost_per_gallon": cpg,
        "fuel_used_gal": gallons,
        "trip_cost_usd": cost,
        "status": "completed",
        "created_at": trip["start_time"],
        "updated_at": now_ts,
        "updated_by": None,
    }
    if trip.get("bt_vehicle_id"):
        completed["bt_vehicle_id"] = trip["bt_vehicle_id"]
    if road:
        completed["distance_source"] = "road"
        completed["road_match_confidence"] = round(road["confidence"], 2)
    await r.set(f"geo:trip:{completed['id']}", json.dumps(completed))
    await r.zadd(f"geo:trips:user:{clean_user}", {completed["id"]: completed["start_time"]})
    await r.zadd("geo:trips:all", {completed["id"]: completed["start_time"]})
    # A trip outside the road map cannot be snapped: note its region so the
    # map can be extended (map_regions). In the background: it asks OSRM and,
    # the first time, fetches Geofabrik's index.
    for loc in (completed.get("start_location"), completed.get("end_location")):
        if loc and loc.get("latitude") is not None and loc.get("longitude") is not None:
            _spawn(_note_map_region(r, float(loc["latitude"]), float(loc["longitude"])))
    return completed


#: A drive is over once its phone has not moved for this long. Five minutes
#: split ordinary stops (a light, a school pickup, a phone in Doze) into
#: separate trips; a quarter of an hour keeps the drive whole while still
#: ending it before the next errand.
TRIP_IDLE_S = 900
#: How often the background sweeper looks for drives that have ended.
TRIP_SWEEP_S = 60


async def _finalize_if_idle(r, akey: str, act: dict, now_ts: float) -> tuple[bool, dict | None]:
    """Finish an active trip whose phone has not moved for TRIP_IDLE_S.

    Returns (finished, completed-trip-or-None). A trip shorter than the
    minimum finishes with no record."""
    if now_ts - float(act.get("last_moving_time", now_ts)) < TRIP_IDLE_S:
        return False, None
    user = act.get("user_id") or akey.split("geo:active_trip:")[-1]
    done = await _finalize_active_trip(r, user, act, now_ts)
    await r.delete(akey)
    if done:
        log.info(f"[Geo] Completed trip {done['id']} for {user}: {done['distance_miles']} miles")
    return True, done


async def _sweep_idle_trips(r, now_ts: float | None = None) -> int:
    """Finish every active trip that has gone idle; returns how many finished."""
    now_ts = now_ts or time.time()
    finished = 0
    for akey in await r.keys("geo:active_trip:*"):
        raw = await r.get(akey)
        if not raw:
            continue
        try:
            ended, _ = await _finalize_if_idle(r, akey, json.loads(raw), now_ts)
            finished += int(ended)
        except Exception as e:
            log.warning(f"[Geo] Could not finish idle trip {akey}: {e}")
    return finished


async def _idle_trip_sweeper() -> None:
    """Finish drives on the server's clock, not the phone's.

    A trip used to end only when that phone sent another fix (or someone
    opened Wander). A phone that parks and goes quiet -- Doze, no signal,
    app killed -- left its drive "in progress", and after a day the active
    record expired and the drive was lost."""
    while True:
        await asyncio.sleep(TRIP_SWEEP_S)
        try:
            r = await get_redis()
            if r:
                await _sweep_idle_trips(r)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"[Geo] Idle trip sweep failed: {e}")


#: How often long stops and the weekly step summary are checked.
NOTICE_SWEEP_S = 300


async def _notice_sweeper() -> None:
    """Notices that come from time passing rather than from a fix: long stops
    somewhere unknown, watches whose "isn't there by" time has passed, and the
    Sunday evening step summary."""
    try:
        r = await get_redis()
        if r:
            await _sweep_presence_groups(r, reschedule=True)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        log.warning(f"[Geo] _sweep_presence_groups startup failed: {e}")
    while True:
        await asyncio.sleep(NOTICE_SWEEP_S)
        r = await get_redis()
        if not r:
            continue
        for job in (
            _migrate_presence_switches,
            _sweep_presence_groups,
            _sweep_long_stops,
            _sweep_visit_stays,
            _sweep_weekly_summaries,
            _sweep_person_watches,
        ):
            try:
                await job(r)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"[Geo] {job.__name__} failed: {e}")


async def _sweep_person_watches(r, now: float | None = None) -> int:
    """Tell the watcher whose "isn't there by" time has passed that the person
    is not at the watched zone yet; returns how many watchers were told."""
    now = time.time() if now is None else now
    told = 0
    for entry in await person_watches.overdue(r, now):
        if not entry.get("notify"):
            continue  # they made it in time; the watch went quietly
        watcher = entry["watcher"]
        person = entry.get("person")
        # Re-check: permission may have been taken away since they asked.
        if not await _viewer_may_see(watcher, person):
            continue
        name = person.title()
        child_info = (await _guardian_children_cached()).get(person)
        if child_info and child_info.get("display_name"):
            name = child_info["display_name"]
        title, body = person_watches.overdue_text(entry, name, APP_TIMEZONE)
        try:
            eta = await compute_eta(person, entry.get("zone"))
            if not eta.get("arrived"):
                body = f"{body} About {max(1, round(eta['duration_s'] / 60))} min away by road."
        except Exception:  # the notice matters more than the travel time
            pass
        link = notify.link("wander", person=person)
        await _send_notice(notify.notice(
            watcher, "timers", title, body, priority=4,
            tag=f"person-watch:{entry['id']}", once=f"person-watch:{entry['id']}",
            link=link,
            data={"zone": entry.get("zone"), "event": "not_there_by", "person_watch": entry["id"]},
            actions=[notify.view_action(link, "Map")],
        ))
        told += 1
    return told


async def _sweep_visit_stays(r, now: float | None = None) -> int:
    """Remember long stays somewhere that is not a saved place, so Wander can
    offer to save one once it happens a few times.

    A stay counts once it has lasted ``visits.MIN_STAY_S``; ``note_stay`` keys
    on the stop's start time, so repeated sweeps of one stay never double count.
    """
    now = now or time.time()
    zones = await _zones_cached()
    recorded = 0
    for person, stop in (await safety.stops(r)).items():
        since = float(stop.get("since") or 0)
        if not since or now - since < visits.MIN_STAY_S:
            continue
        lat, lon = float(stop["lat"]), float(stop["lon"])
        if _zone_at(hub_places.for_person(zones, person), lat, lon):
            continue
        if await visits.note_stay(r, person, lat, lon, now - since, since, now):
            recorded += 1
    return recorded


async def _sweep_long_stops(r, now: float | None = None) -> int:
    """Tell the family's adults once when someone has stayed put for LONG_STOP_S
    somewhere that is not a zone (a known place); returns how many stops
    were announced. Only in LONG_STOP_ACTIVE_HOURS, so a sleepover is not a
    midnight alarm."""
    now = now or time.time()
    if not safety.in_active_hours(datetime.fromtimestamp(now, ZoneInfo(APP_TIMEZONE)).hour):
        return 0
    zones = await _zones_cached()
    announced = 0
    for person, stop in (await safety.stops(r)).items():
        if not safety.stop_is_due(stop, now):
            continue
        # Mark first: a place that cannot be named or a notice that fails is
        # not worth a second alarm about the same stop.
        await safety.mark_stop_notified(r, person, stop)
        if _zone_at(hub_places.for_person(zones, person), stop["lat"], stop["lon"]):
            continue
        place = await _resolve_place_name_cached(stop["lat"], stop["lon"])
        hours = (now - float(stop["since"])) / 3600
        title = f"{person.title()} has been stopped for {hours:.0f} h"
        body = f"At {place}, which is not a saved place."
        url = notify.link("wander", person=person)
        # A long stop is for the grown-ups: children and teens are not told.
        minors = set(await _guardian_children_cached())
        for viewer in await _alert_recipients(r):
            if viewer == person or viewer in minors or not await _viewer_may_see(viewer, person):
                continue
            await _send_notice(notify.notice(
                viewer, "family_safety", title, body, link=url, priority=4,
                tag=f"stop:{person}", once=f"stop:{person}:{int(stop['since'])}",
                data={"person": person, "lat": stop["lat"], "lon": stop["lon"], "since": stop["since"]},
                actions=[notify.view_action(url, "Map")]))
        announced += 1
    return announced


async def _note_map_region(r, lat: float, lon: float) -> None:
    try:
        await map_regions.note_if_off_map(r, lat, lon, OSRM_URL)
    except Exception as e:
        log.warning(f"[Geo] Map region check failed: {e}")


@app.get("/map/regions")
async def get_map_regions(
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Regions trips have been in that the road map (OSRM) lacks."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    # The driving URL and the cached index, as note_if_off_map uses them,
    # so stale entries are pruned instead of being committed again.
    return {"needed": await map_regions.needed(r, OSRM_URL, await map_regions._index(r))}


#: The shortest gap between two fixes a speed is worked out over: closer
#: together, a few metres of GPS wobble reads as highway speed.
MIN_DERIVED_SPEED_GAP_S = 10.0


def derived_speed(prev: dict, lat: float, lon: float, ts: float, accuracy: float | None) -> float | None:
    """m/s between two fixes, counting only the movement beyond both fixes'
    uncertainty; None when it cannot be told.

    The phone mixes GPS fixes (a few metres) with network fixes (50-100 m off),
    and a network fix carries no speed. Dividing the raw distance by the gap
    read 68 mph for two fixes 6 s apart while parked, 160-550 mph a second or
    two apart, and 12 mph for a parked phone's network fixes drifting 200 m:
    each could start a phantom trip or set a top speed nobody drove."""
    dt = ts - float(prev.get("t", 0))
    # Queued breadcrumbs are flushed with identical timestamps; dividing a
    # position jump by ~0 s produced 400+ mph readings (and bogus trips).
    if dt < MIN_DERIVED_SPEED_GAP_S or dt > 120:
        return None
    dist_m = _haversine_distance(float(prev.get("lat", lat)), float(prev.get("lon", lon)), lat, lon)
    # A stated accuracy is one standard deviation: a network fix is often
    # further off than it says, so twice it before anything counts as moving.
    # That can under-read a drive on network fixes alone; it never invents one.
    slack = 2.0 * (float(prev.get("acc") or 0) + float(accuracy or 0))
    return max(0.0, dist_m - slack) / dt


async def _estimate_speed_from_history(r, clean_user: str, lat: float, lon: float, ts: float,
                                       accuracy: float | None = None) -> float | None:
    """Derive m/s from the previous breadcrumb when the fix carries no speed.

    record_point() writes the current fix to history *before* calling
    process_trip_point(), so index 0 of a descending zrange is this fix and
    index 1 is the previous one."""
    try:
        pts = await r.zrevrange(f"geo:history:{clean_user}", 0, 1)
        if len(pts) < 2:
            return None
        return derived_speed(json.loads(pts[1]), lat, lon, ts, accuracy)
    except Exception:
        return None


def is_stationary_speed_spike(prev: dict, lat: float, lon: float, ts: float,
                              spd_mps: float, accuracy: float | None) -> bool:
    """A fast speed reading that did not actually move anywhere.

    Indoor GNSS can report a Doppler speed spike while the phone sits still.
    When the previous breadcrumb is close in time but the two fixes are
    near each other, the claimed speed is impossible and must not start a
    trip."""
    if spd_mps < 6.7:  # about 15 mph
        return False
    try:
        prev_t = float(prev.get("t", 0))
    except (TypeError, ValueError):
        return False
    dt = ts - prev_t
    if not 10.0 <= dt <= 120.0:
        return False
    try:
        dist_m = _haversine_distance(
            float(prev.get("lat", lat)), float(prev.get("lon", lon)), lat, lon)
    except (TypeError, ValueError):
        return False
    if dist_m >= 60.0:
        return False
    implied = (dist_m + float(prev.get("acc") or 0) + float(accuracy or 0)) / dt
    return implied < 3.0


#: A phone that says it is driving starts a trip from this speed, not 10 mph:
#: its activity recognition (motion sensors) already ruled out a parked
#: phone's drifting fixes, which is what the higher bar is for.
DRIVING_TRIP_START_MPH = 5.0


async def _bt_vote(r, trip: dict, vehicle_hint: str | None) -> dict:
    """Count this fix's linked vehicle on the trip and settle the trip's vehicle.

    A fix with no linked device connected changes nothing (the phone may be
    a passenger's, or Bluetooth may be off): only a connection says anything."""
    if not vehicle_hint:
        return trip
    vehicle_bluetooth.vote(trip, vehicle_hint)
    try:
        by_id = {v["id"]: v for v in await _all_vehicles(r)}
    except Exception as e:
        log.warning(f"[Geo] Could not read the vehicles to settle a trip's vehicle: {e}")
        return trip
    return vehicle_bluetooth.settle(trip, by_id)


async def process_trip_point(user_id: str, lat: float, lon: float, speed_mps: float | None, timestamp: float,
                             accuracy: float | None = None, activity: str | None = None,
                             vehicle_hint: str | None = None):
    """Detect and record trips when speeds over 10 MPH are reached.

    ``speed_mps`` None means the fix had no speed (a network fix); one is then
    worked out from the previous fix where that can be trusted. A reported 0
    from an older app means the same thing.

    ``vehicle_hint`` is the vehicle whose linked Bluetooth device the phone was
    connected to for this fix (vehicle_bluetooth); the trip takes the vehicle
    seen on most of its fixes, unless its owner chose one by hand."""
    r = await get_redis()
    if not r:
        return

    clean_user = user_id.split(".")[-1].lower()
    ts = timestamp or time.time()
    spd_mps = speed_mps if (speed_mps is not None and speed_mps >= 0) else 0.0
    # A phone that knows it is standing still is not driving, whatever its
    # network fixes drift by.
    if spd_mps == 0.0 and activity != "still":
        derived = await _estimate_speed_from_history(r, clean_user, lat, lon, ts, accuracy)
        if derived is not None:
            spd_mps = derived
    spd_mph = spd_mps * 2.23694

    # GPS teleports and junk speed attributes must never start or inflate a trip.
    if spd_mph > 130.0:
        log.warning(f"[Geo] Ignoring implausible speed sample {spd_mph:.1f} mph for {clean_user}")
        spd_mph = 0.0
        spd_mps = 0.0

    active_key = f"geo:active_trip:{clean_user}"
    active_raw = await r.get(active_key)

    # A fix older than the trip's newest one arrived late (phones flush a
    # backlog of fixes at once); it must not move the trip backwards or be
    # measured against a newer position.
    if active_raw:
        try:
            if ts < float(json.loads(active_raw).get("last_point_time", 0)) - 1.0:
                return
        except (ValueError, TypeError):
            pass

    # 0. An active trip that went idle (>= 5 min) belongs to the previous
    #    drive. Finalize it before considering new movement, otherwise a
    #    later drive keeps advancing the stale trip.
    if active_raw:
        try:
            ended, _ = await _finalize_if_idle(r, active_key, json.loads(active_raw), ts)
            if ended:
                active_raw = None
        except Exception as e:
            log.warning(f"[Geo] Error finalizing stale active trip: {e}")

    # 0b. A fast fix that did not move since the previous breadcrumb is an
    #     indoor GNSS speed spike. It must not start a trip or inflate a
    #     just-started one; the phone's own drive confirmation normally has
    #     already filtered these, but a stale or older client may not.
    if spd_mph >= 15.0:
        check_spike = not active_raw
        if active_raw:
            try:
                check_spike = float(json.loads(active_raw).get("distance_miles") or 0.0) < 0.05
            except (TypeError, ValueError):
                check_spike = True
        if check_spike:
            try:
                pts = await r.zrevrange(f"geo:history:{clean_user}", 0, 1)
                prev_pt = None
                if len(pts) >= 2:
                    prev_pt = json.loads(pts[1])
                elif len(pts) == 1:
                    only = json.loads(pts[0])
                    if float(only.get("t") or 0) < ts - 1.0:
                        prev_pt = only
                if prev_pt and is_stationary_speed_spike(prev_pt, lat, lon, ts, spd_mps, accuracy):
                    log.warning(
                        f"[Geo] Ignoring stationary speed spike {spd_mph:.1f} mph for {clean_user}")
                    spd_mph = 0.0
                    spd_mps = 0.0
            except Exception as e:
                log.warning(f"[Geo] Could not check a speed spike: {e}")

    # 1. Start or advance a trip when speed >= 10 MPH (5 when the phone says
    #    it is driving)
    if spd_mph >= (DRIVING_TRIP_START_MPH if activity == "driving" else 10.0):
        if not active_raw:
            veh = await get_user_default_vehicle(clean_user)
            start_details = await _resolve_place_details_cached(lat, lon)
            start_loc = {"name": start_details["name"], "latitude": lat, "longitude": lon}
            if start_details.get("address"):
                start_loc["address"] = start_details["address"]
            trip_id = f"trip_{clean_user}_{int(ts)}"
            active_trip = {
                "id": trip_id,
                "user_id": clean_user,
                "user_name": clean_user.title(),
                "start_time": ts,
                "last_moving_time": ts,
                "last_point_time": ts,
                "last_lat": lat,
                "last_lon": lon,
                "start_location": dict(start_loc),
                "end_location": dict(start_loc),
                "distance_miles": 0.0,
                "top_speed_mph": round(spd_mph, 1),
                "activity_type": "driving",
                "vehicle_id": veh.get("id"),
                "vehicle_name": veh.get("name", "Default Vehicle"),
                "fuel_type": veh.get("fuel_type", "gasoline"),
                "mpg": float(veh.get("mpg", 25.0)),
                "cost_per_gallon": float(veh.get("cost_per_gallon", 3.65)),
                "vehicle_source": vehicle_bluetooth.SOURCE_DEFAULT,
                "status": "in_progress",
            }
            active_trip = await _bt_vote(r, active_trip, vehicle_hint)
            veh = {"name": active_trip.get("vehicle_name")}
            await r.set(active_key, json.dumps(active_trip), ex=86400)
            log.info(f"[Geo] Started new trip for {clean_user} at {spd_mph} mph (Vehicle: {veh.get('name')})")
        else:
            try:
                trip = json.loads(active_raw)
                step_m = _haversine_distance(trip.get("last_lat", lat), trip.get("last_lon", lon), lat, lon)
                if 10.0 <= step_m <= 10000.0:
                    trip["distance_miles"] = round(trip.get("distance_miles", 0.0) + (step_m * 0.000621371), 2)
                    trip["last_lat"] = lat
                    trip["last_lon"] = lon
                trip["top_speed_mph"] = max(trip.get("top_speed_mph", 0.0), round(spd_mph, 1))
                trip["last_moving_time"] = ts
                trip["last_point_time"] = ts
                # Only re-resolve destination when the point moves ~50 m+ so we
                # don't call Nominatim on every breadcrumb.
                prev_end = trip.get("end_location") or {}
                need_name = True
                if prev_end.get("latitude") is not None and prev_end.get("longitude") is not None:
                    moved = _haversine_distance(
                        float(prev_end["latitude"]), float(prev_end["longitude"]), lat, lon
                    )
                    need_name = moved >= 50.0 or _is_street_only_name(prev_end.get("name"))
                if need_name:
                    end_details = await _resolve_place_details_cached(lat, lon)
                    trip["end_location"] = {
                        "name": end_details["name"],
                        "latitude": lat,
                        "longitude": lon,
                    }
                    if end_details.get("address"):
                        trip["end_location"]["address"] = end_details["address"]
                else:
                    end_loc = {
                        "name": prev_end.get("name"),
                        "latitude": lat,
                        "longitude": lon,
                    }
                    if prev_end.get("address"):
                        end_loc["address"] = prev_end["address"]
                    trip["end_location"] = end_loc
                trip = await _bt_vote(r, trip, vehicle_hint)
                await r.set(active_key, json.dumps(trip), ex=86400)
            except Exception as e:
                log.warning(f"[Geo] Error updating active trip: {e}")

    # 2. A stop is not the end of the drive. Record where the phone is while
    #    it is slow so the destination and the road-match window reach the
    #    place the car actually stopped; the driving clock stays on the last
    #    moving fix, so a long stop still becomes idle and finishes the trip.
    elif active_raw:
        try:
            trip = json.loads(active_raw)
            trip["last_point_time"] = ts
            last_lat = float(trip.get("last_lat", lat))
            last_lon = float(trip.get("last_lon", lon))
            if _haversine_distance(last_lat, last_lon, lat, lon) <= 250.0:
                prev_end = trip.get("end_location") or {}
                moved = 0.0
                if prev_end.get("latitude") is not None and prev_end.get("longitude") is not None:
                    moved = _haversine_distance(
                        float(prev_end["latitude"]), float(prev_end["longitude"]), lat, lon
                    )
                if moved >= 50.0 or _is_street_only_name(prev_end.get("name")):
                    end_details = await _resolve_place_details_cached(lat, lon)
                    trip["end_location"] = {
                        "name": end_details["name"],
                        "latitude": lat,
                        "longitude": lon,
                    }
                    if end_details.get("address"):
                        trip["end_location"]["address"] = end_details["address"]
                else:
                    end_loc = {
                        "name": prev_end.get("name"),
                        "latitude": lat,
                        "longitude": lon,
                    }
                    if prev_end.get("address"):
                        end_loc["address"] = prev_end["address"]
                    trip["end_location"] = end_loc
                trip = await _bt_vote(r, trip, vehicle_hint)
                await r.set(active_key, json.dumps(trip), ex=86400)
        except Exception as e:
            log.warning(f"[Geo] Error recording a stopped trip point: {e}")



def _drop_contained_trips(trips: list[dict]) -> list[dict]:
    """Hide a completed record whose whole drive is inside a longer one.

    Concurrent location requests used to start a second active trip while the
    first was still running; both were persisted, so Wander showed a 3-minute
    slice of a 42-minute drive as its own trip. The longer record is the one
    that represents the drive.
    """
    completed: dict[str, list[dict]] = {}
    for trip in trips:
        if trip.get("status") != "completed":
            continue
        try:
            start = float(trip.get("start_time") or 0)
            end = float(trip.get("end_time") or 0)
        except (TypeError, ValueError):
            continue
        completed.setdefault(str(trip.get("user_id") or ""), []).append(trip)
        trip["_span"] = (start, end)
    hidden: set[int] = set()
    for group in completed.values():
        for trip in group:
            start, end = trip["_span"]
            for other in group:
                if other is trip:
                    continue
                other_start, other_end = other["_span"]
                if (
                    other_start <= start
                    and other_end >= end
                    and other_end - other_start > end - start
                    and float(other.get("distance_miles") or 0) > float(trip.get("distance_miles") or 0)
                ):
                    hidden.add(id(trip))
                    break
    for trip in trips:
        trip.pop("_span", None)
    return [trip for trip in trips if id(trip) not in hidden]


MAX_TRIPS_PER_REQUEST = 1000


def _is_phantom_trip(trip: dict) -> bool:
    """A completed record with no moving time is a fix that started a trip and
    immediately stopped. Older versions stored these (sometimes with a road
    distance attached); hide them from every list without deleting history."""
    if trip.get("status") != "completed":
        return False
    try:
        start = float(trip.get("start_time") or 0)
        end = float(trip.get("end_time") or 0)
    except (TypeError, ValueError):
        return False
    return end <= start + 1.0


@app.get("/trips")
async def get_trips(
    user_id: str | None = None,
    limit: int = 50,
    viewer: str | None = None,
    is_admin: str | None = None,
    scope: str | None = None,
):
    """Trips for one user, for the viewer's family, or (admin only) everyone.

    ``scope=family`` is the viewer's own trips plus those of everyone who
    shares their activity with them -- what Wander lists, and what shared-ride
    detection needs (it can only pair trips that are in the same list).
    Previously any caller could omit ``user_id`` and receive ``geo:trips:all``,
    i.e. every user's trips; the ``all`` bucket is still admin-only.
    """
    r = await get_redis()
    if not r:
        # An empty list reads as "no trips yet" and Wander says so. The store
        # being down is not the same thing, and the client already knows how to
        # show this (its load-error banner).
        raise HTTPException(status_code=503, detail="Trip store unavailable")

    admin = str(is_admin or "").lower() in {"1", "true", "yes"}
    # Bounded: the client asks for the whole history (Wander groups it by
    # day/week/month/year), but no request may walk an unbounded index.
    limit = max(1, min(int(limit), MAX_TRIPS_PER_REQUEST))

    if scope == "family":
        clean_viewer = (viewer or "").split(".")[-1].strip().lower()
        if not clean_viewer and not admin:
            raise HTTPException(status_code=401, detail="Authentication required")
        owners = await _trip_owners(r)
        if admin:
            users = owners
        else:
            sharing = await _fetch_activity_sharing()
            users = _visible_targets(clean_viewer, owners, sharing)
            if clean_viewer not in users:
                users.append(clean_viewer)
    else:
        wants_all = not user_id or user_id == "all"
        if wants_all and not admin:
            raise HTTPException(status_code=401, detail="Authentication required")
        users = None if wants_all else [await _require_may_view(viewer, user_id, is_admin)]

    index_keys = [f"geo:trips:user:{u}" for u in users] if users is not None else ["geo:trips:all"]
    trips = []
    seen: set[str] = set()
    for key in index_keys:
        ids = [tid for tid in await r.zrevrange(key, 0, limit - 1) if tid not in seen]
        seen.update(ids)
        # One round trip per index, not one per trip (a family view reads hundreds).
        for raw in (await r.mget([f"geo:trip:{tid}" for tid in ids]) if ids else []):
            if raw:
                with contextlib.suppress(ValueError):
                    trip = json.loads(raw)
                    if not _is_phantom_trip(trip):
                        trips.append(trip)
    trips.sort(key=lambda t: float(t.get("start_time") or 0), reverse=True)
    trips = _drop_contained_trips(trips)[:limit]

    # Upgrade street-only stored labels (e.g. "North Maple Trail") to the
    # closest family place or business so the card Destination is useful.
    await _upgrade_trip_place_names(trips)

    # Also check active trips in progress
    active_keys = (
        [f"geo:active_trip:{u}" for u in users] if users is not None else await r.keys("geo:active_trip:*")
    )
    for akey in active_keys:
        act_raw = await r.get(akey)
        if act_raw:
            try:
                act = json.loads(act_raw)
                now_t = time.time()
                # Idle: the drive is over (the sweeper may not have run yet).
                ended, done = await _finalize_if_idle(r, akey, act, now_t)
                if ended:
                    if done:
                        trips.append(done)
                    continue
                dist = float(act.get("distance_miles", 0.0))
                # A single fix that has not moved the trip yet is not a drive:
                # keep it in Redis for the next fix to confirm or the idle
                # sweeper to clear, but do not show a 0-mile live trip.
                if dist < 0.05 and float(act.get("last_moving_time") or 0) \
                        <= float(act.get("start_time") or 0) + 1.0:
                    continue
                enriched = {
                    **act,
                    "end_time": now_t,
                    "duration_seconds": max(60, int(now_t - float(act.get("start_time", now_t)))),
                    "status": "in_progress",
                }
                # Fuel/cost only applies to driving activity
                if enriched.get("activity_type", "driving") == "driving":
                    mpg = max(1.0, float(act.get("mpg", 25.0)))
                    cpg = float(act.get("cost_per_gallon", 3.65))
                    gallons = round(dist / mpg, 2)
                    enriched["fuel_used_gal"] = gallons
                    enriched["trip_cost_usd"] = round(gallons * cpg, 2)
                trips.insert(0, enriched)
            except Exception:
                pass

    # Group shared trips
    trips = group_shared_trips(trips)
    # Who each trip was taken with (family phones near each other, or the same
    # linked car), only among trips this viewer may see.
    try:
        trips = proximity.annotate_together(trips, await _proximity_events_for_trips(r, trips))
    except Exception as e:
        log.warning(f"[Geo] Could not work out who travelled together: {e}")
    return {"trips": trips, "total_trips": len(trips)}


# ---------------------------------------------------------------------------
# Family phones near each other (Bluetooth LE, no network needed); see proximity.py
# ---------------------------------------------------------------------------

def _proximity_key(user: str) -> str:
    return f"geo:proximity:{user}"


async def _proximity_keys(r) -> dict:
    """The household's proximity key, made the first time it is asked for."""
    stored = dict(await r.hgetall(proximity.KEY_HASH) or {})
    for field in ("key", "chat_key"):
        if not stored.get(field):
            stored[field] = proximity.new_key()
            await r.hset(proximity.KEY_HASH, field, stored[field])
    if not stored.get("created_at"):
        stored["created_at"] = str(time.time())
        await r.hset(proximity.KEY_HASH, "created_at", stored["created_at"])
    return stored


async def _proximity_events(r, users: list[str], lo: float, hi: float) -> list[dict]:
    zrangebyscore = getattr(r, "zrangebyscore", None)
    if zrangebyscore is None:
        return []
    out: list[dict] = []
    for u in users:
        try:
            raws = await zrangebyscore(_proximity_key(u), lo, hi + proximity.FUTURE_SLACK_S)
        except Exception:
            continue
        for raw in raws or []:
            with contextlib.suppress(TypeError, ValueError):
                event = json.loads(raw)
                if isinstance(event, dict):
                    out.append(event)
    return out


async def _proximity_events_for_trips(r, trips: list[dict]) -> list[dict]:
    users = sorted({str(t.get("user_id") or "") for t in trips if t.get("user_id")})
    if len(users) < 2:
        return []
    starts = [float(t.get("start_time") or 0) for t in trips]
    ends = [float(t.get("end_time") or t.get("start_time") or 0) for t in trips]
    return await _proximity_events(r, users, min(starts) - 3600, max(ends) + 3600)


@app.get("/proximity/config")
async def get_proximity_config(user: str = Query(...)):
    """What a family phone needs to advertise and recognise the household:
    the key, how long an identifier lives, and the members' usernames (the
    phone resolves an identifier to one of them on the device)."""
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    me = (user or "").split(".")[-1].strip().lower()
    keys = await _proximity_keys(r)
    sharing = await _fetch_activity_sharing()
    members = sorted({str(e.get("username") or "").strip().lower() for e in sharing.get("users", [])} - {""})
    if me and me not in members:
        members.append(me)
    return {
        "key": keys["key"],
        "key_id": proximity.key_id(keys["key"]),
        # The household chat key (a separate random key, never derived): a parent's
        # offline commands to a child's phone, and offline chat messages held from
        # before each room had its own key (services/gateway/family_mesh.py).
        "chat_key": keys["chat_key"],
        "chat_key_id": proximity.key_id(keys["chat_key"]),
        "period_s": proximity.PERIOD_S,
        "members": members,
        "me": me,
    }


@app.post("/proximity/key/rotate")
async def rotate_proximity_key():
    """A new household key (a lost phone, someone leaving): old identifiers stop resolving."""
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    key = proximity.new_key()
    await r.hset(proximity.KEY_HASH, "key", key)
    await r.hset(proximity.KEY_HASH, "created_at", str(time.time()))
    return {"status": "ok", "key_id": proximity.key_id(key)}


@app.post("/proximity/{user}")
async def post_proximity(user: str, body: dict):
    """Sightings a phone made of other family phones (sent when it is online)."""
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    observer = (user or "").split(".")[-1].strip().lower()
    events_in = body.get("events") if isinstance(body, dict) else None
    if not isinstance(events_in, list):
        raise HTTPException(status_code=422, detail="events must be a list")
    now = time.time()
    sharing = await _fetch_activity_sharing()
    paused = {str(e.get("username") or "").strip().lower() for e in sharing.get("users", []) if e.get("paused")}
    if observer in paused:
        return {"status": "ok", "kept": 0, "reason": "location sharing is paused"}
    kept = 0
    key = _proximity_key(observer)
    for raw in events_in[: proximity.MAX_EVENTS]:
        event = proximity.clean_event(raw, observer, now)
        if event is None or event["person"] in paused:
            continue
        await r.zadd(key, {json.dumps(event, sort_keys=True): event["last_seen"]})
        kept += 1
    await r.zremrangebyscore(key, 0, now - proximity.RETENTION_S)
    return {"status": "ok", "kept": kept}


@app.get("/proximity/near")
async def get_proximity_near(viewer: str = Query(...)):
    """Who has been near ``viewer`` in the last few minutes, by band, among
    the people whose location the viewer may see."""
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    me = (viewer or "").split(".")[-1].strip().lower()
    now = time.time()
    sharing = await _fetch_activity_sharing()
    members = sorted({str(e.get("username") or "").strip().lower() for e in sharing.get("users", [])} | {me})
    events = await _proximity_events(r, [m for m in members if m], now - proximity.NEAR_NOW_S, now)
    near = [n for n in proximity.near_now(events, me, now) if await _viewer_may_see(me, n["user_id"], sharing)]
    return {"viewer": me, "near": near}


async def _trip_owners(r) -> list[str]:
    """Usernames with a trip index or a drive in progress."""
    owners = set()
    for pattern in ("geo:trips:user:*", "geo:active_trip:*"):
        for key in await r.keys(pattern):
            name = (key.decode() if isinstance(key, bytes) else key).rsplit(":", 1)[-1]
            if name:
                owners.add(name)
    return sorted(owners)


async def _trip_by_id(r, trip_id: str) -> dict | None:
    """A finished trip, or someone's trip in progress, by its exact id."""
    raw = await r.get(f"geo:trip:{trip_id}")
    if raw:
        return json.loads(raw)
    for k in await r.keys("geo:active_trip:*"):
        ar = await r.get(k)
        if not ar:
            continue
        with contextlib.suppress(ValueError):
            trip = json.loads(ar)
            # Compared whole: a substring test of the raw JSON matched any
            # short id ("a") to someone's live trip.
            if isinstance(trip, dict) and str(trip.get("id")) == trip_id:
                return trip
    return None


@app.get("/trips/{trip_id}")
async def get_trip(trip_id: str, viewer: str | None = None, is_admin: str | None = None):
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    trip = await _trip_by_id(r, trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    await _require_may_view(viewer, trip.get("user_id"), is_admin)
    return trip


@app.patch("/trips/{trip_id}")
async def update_trip(
    trip_id: str,
    update: TripUpdatePayload,
    x_user_id: str | None = Header(None, alias="X-User-Id"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Update a trip's vehicle, MPG, fuel price, notes, or place names.

    Only the trip's owner may update it. Coordinates are immutable GPS
    telemetry, but the display name and stored address for the start/end
    points can be edited (e.g. pick "Fry's" instead of the street address).
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    raw = await r.get(f"geo:trip:{trip_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="Trip not found")

    trip = json.loads(raw)

    # Permission check: Only the user on the trip can update it
    request_user = (x_user_id or "").split(".")[-1].lower()
    trip_user = trip.get("user_id", "").split(".")[-1].lower()
    if request_user and request_user != trip_user:
        raise HTTPException(
            status_code=403,
            detail=f"Only the user who took this trip ({trip_user.title()}) can update its vehicle and fuel data.",
        )

    # Allowed updates: vehicle, vehicle_name, fuel_type, mpg, cost_per_gallon, activity, notes
    # A vehicle chosen by hand is never replaced by the Bluetooth match; the
    # edit sheet sends the vehicle with every save, so only a change counts.
    if update.vehicle_auto:
        detected = trip.get("bt_vehicle_id")
        raw_veh = await r.hget("geo:vehicles", detected) if detected else None
        if not raw_veh:
            raise HTTPException(status_code=409, detail="No vehicle was detected by Bluetooth on this trip")
        vehicle_bluetooth.apply_vehicle(trip, json.loads(raw_veh), vehicle_bluetooth.SOURCE_BLUETOOTH)
    elif (update.vehicle_id is not None and update.vehicle_id != trip.get("vehicle_id")) or (
            update.vehicle_name is not None and update.vehicle_name != trip.get("vehicle_name")):
        trip["vehicle_source"] = vehicle_bluetooth.SOURCE_MANUAL
    if update.vehicle_id is not None and not update.vehicle_auto:
        trip["vehicle_id"] = update.vehicle_id
    if update.vehicle_name is not None and not update.vehicle_auto:
        trip["vehicle_name"] = update.vehicle_name
    if update.fuel_type is not None:
        trip["fuel_type"] = update.fuel_type
    if update.mpg is not None:
        trip["mpg"] = max(1.0, float(update.mpg))
    if update.cost_per_gallon is not None:
        trip["cost_per_gallon"] = max(0.0, float(update.cost_per_gallon))
    if update.activity_type is not None:
        allowed = {"driving", "walking", "running", "cycling", "mountain_biking", "dirtbiking", "horseback_riding"}
        if update.activity_type not in allowed:
            raise HTTPException(status_code=422, detail=f"activity_type must be one of: {', '.join(sorted(allowed))}")
        trip["activity_type"] = update.activity_type
    if update.notes is not None:
        trip["notes"] = update.notes

    # Editable place names / addresses; coordinates stay untouched.
    for field, key in (("start_name", "start_location"), ("end_name", "end_location")):
        value = getattr(update, field)
        if value is None:
            continue
        value = value.strip()
        if not value or len(value) > 120:
            raise HTTPException(status_code=422, detail=f"{field} must be 1-120 characters")
        loc = trip.get(key)
        if not isinstance(loc, dict):
            loc = {}
        loc["name"] = value
        trip[key] = loc
    for field, key in (("start_address", "start_location"), ("end_address", "end_location")):
        value = getattr(update, field)
        if value is None:
            continue
        value = value.strip()
        if len(value) > 240:
            raise HTTPException(status_code=422, detail=f"{field} must be 240 characters or fewer")
        loc = trip.get(key)
        if not isinstance(loc, dict):
            loc = {}
        if value:
            loc["address"] = value
        else:
            loc.pop("address", None)
        trip[key] = loc

    # Recompute fuel used and cost (only meaningful for driving).
    dist = float(trip.get("distance_miles", 0.0))
    if trip.get("activity_type", "driving") == "driving":
        mpg = float(trip.get("mpg", 25.0))
        cpg = float(trip.get("cost_per_gallon", 3.65))
        gallons = round(dist / mpg, 2) if mpg > 0 else 0.0
        cost = round(gallons * cpg, 2)
        trip["fuel_used_gal"] = gallons
        trip["trip_cost_usd"] = cost
    else:
        # Non-drive activities burn no fuel, so zero out any stale fuel data
        trip["fuel_used_gal"] = 0.0
        trip["trip_cost_usd"] = 0.0
        trip.pop("vehicle_id", None)
    trip["updated_at"] = time.time()
    trip["updated_by"] = request_user or trip_user

    await r.set(f"geo:trip:{trip_id}", json.dumps(trip))
    return trip


@app.patch("/trips/{trip_id}/share")
async def update_trip_share(
    trip_id: str,
    update: TripSharePayload,
    x_user_id: str | None = Header(None, alias="X-User-Id"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Manually assign (or clear) the riders who shared this trip.

    Auto-detection groups trips by time+place; this endpoint lets the owner
    explicitly tag family members who rode along when detection missed them.
    Pass an empty list to clear shared riders.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    raw = await r.get(f"geo:trip:{trip_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="Trip not found")
    trip = json.loads(raw)

    request_user = (x_user_id or "").split(".")[-1].lower()
    trip_user = trip.get("user_id", "").split(".")[-1].lower()
    if request_user and request_user != trip_user:
        raise HTTPException(
            status_code=403,
            detail=f"Only the user who took this trip ({trip_user.title()}) can update shared riders.",
        )

    riders = []
    for name in update.shared_with:
        clean = str(name).strip()
        if not clean:
            continue
        # Accept either "person.x" entity ids or display names
        riders.append({
            "user_id": clean.replace("person.", "").lower(),
            "user_name": clean.replace("person.", "").replace("_", " ").title(),
        })

    if riders:
        trip["is_shared"] = True
        trip["shared_with"] = riders
        trip["shared_manually"] = True
        all_ids = sorted([trip.get("id", "")] + [s["user_id"] for s in riders])
        trip["shared_group_id"] = f"shared_{all_ids[0]}"
    else:
        trip["is_shared"] = False
        trip["shared_with"] = []
        trip["shared_manually"] = False
        trip.pop("shared_group_id", None)

    trip["updated_at"] = time.time()
    trip["updated_by"] = request_user or trip_user
    await r.set(f"geo:trip:{trip_id}", json.dumps(trip))
    return trip


@app.get("/trips/{trip_id}/route")
async def get_trip_route(trip_id: str, viewer: str | None = None, is_admin: str | None = None):
    """GPS breadcrumb route for a trip, reconstructed from the Redis history trail.

    Returns points between trip start and end (plus a small buffer) so the UI
    can draw the actual path on a map.
    """
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    raw = await r.get(f"geo:trip:{trip_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="Trip not found")
    trip = json.loads(raw)

    user_id = trip.get("user_id", "")
    await _require_may_view(viewer, user_id, is_admin)  # same consent as their location
    start_t = float(trip.get("start_time", 0)) - 60
    end_t = float(trip.get("end_time", 0)) + 60

    points = []
    for key in (f"geo:history:{str(user_id).lower()}", f"geo:history:{str(user_id).split('.')[-1].lower()}"):
        try:
            raw_points = await r.zrangebyscore(key, start_t, end_t)
            if raw_points:
                for p_str in raw_points:
                    with contextlib.suppress(Exception):
                        points.append(json.loads(p_str))
                if points:
                    break
        except Exception as e:
            log.warning(f"[Geo] Route reconstruction failed for {trip_id}: {e}")

    points.sort(key=lambda x: x.get("t", 0))

    # Along the roads when OSRM can match the trail: sparse or noisy fixes
    # joined by straight lines cut corners and cross fields, and a gap in the
    # trail drew as a straight shot. Raw points (snapped: false) otherwise.
    matched = await map_match.match(points, OSRM_URL) if trip.get("activity_type", "driving") == "driving" else None
    if matched and matched.get("matched"):
        coords = matched["coordinates"]
        t0 = float(points[0].get("t", trip.get("start_time", 0)))
        t1 = float(points[-1].get("t", trip.get("end_time", t0)))
        span = (t1 - t0) / max(1, len(coords) - 1)
        return {
            "trip_id": trip_id,
            "activity_type": trip.get("activity_type", "driving"),
            "distance_miles": trip.get("distance_miles"),
            "snapped": True,
            "matched_distance_miles": round(matched["distance_m"] * 0.000621371, 2),
            "points": [{"t": t0 + i * span, "lat": lat, "lon": lon, "spd": 0} for i, (lat, lon) in enumerate(coords)],
        }

    # Downsample very long routes for the UI
    if len(points) > 500:
        step = math.ceil(len(points) / 500)
        points = points[::step]

    return {
        "trip_id": trip_id,
        "activity_type": trip.get("activity_type", "driving"),
        "distance_miles": trip.get("distance_miles"),
        "snapped": False,
        "points": [
            {"t": p.get("t"), "lat": p.get("lat"), "lon": p.get("lon"), "spd": p.get("spd", 0)}
            for p in points
        ],
    }


def _is_street_only_name(name: str | None) -> bool:
    """True when a stored label is just a road/neighbourhood (re-resolve-worthy)."""
    if not name or not name.strip():
        return False
    if name.startswith("Location ("):
        return True
    n = name.strip()
    # Multi-token street patterns without a proper business/place title.
    streetish = re.search(
        r"\b(road|street|st|avenue|ave|drive|dr|lane|ln|trail|way|boulevard|blvd|"
        r"circle|court|ct|place|pl|highway|hwy|parkway|pkwy)\b",
        n,
        re.I,
    )
    if not streetish:
        return False
    # "Home", "Grandma's", "Robin Work - Acme Hardware" are not street-only.
    if n.lower() in {"home", "work", "school", "church"}:
        return False
    # Has a place-ish qualifier (business words, apostrophe possessives with & etc.)
    # Single capitalized words that aren't street suffixes alone: keep.
    # Otherwise: pure "North Maple Trail" / "12345, North Maple Trail" -> street.
    return not re.search(r"\b(store|market|walmart|target|costco|starbucks|subway|"
                         r"pharmacy|clinic|bank|church|school|park|restaurant|cafe|"
                         r"dollar|gas|fuel|auto|tire|dental|vet|gym|salon)\b", n, re.I)


async def _resolve_place_if_better(stored: str | None, lat: float, lon: float) -> tuple[str, str]:
    """Return (name, source). Prefer a re-resolved place over a street-only stored label."""
    if stored and not _is_street_only_name(stored):
        return stored, "stored"
    resolved = await _resolve_place_name_cached(lat, lon)
    resolved_is_street = _is_street_only_name(resolved) or resolved.startswith("Location (")
    if not resolved_is_street:
        # Re-resolve found an HA zone or business, so always prefer it.
        source = "coords" if resolved.startswith("Location (") else (
            "osm" if ", " in resolved else "ha_zone"
        )
        # Single-token non-street (zone / POI) -> ha_zone-ish; multi-part OSM POI -> osm.
        if not resolved.startswith("Location ("):
            source = "osm" if ", " in resolved else "ha_zone"
        return resolved, source
    # Resolved is street or coords: keep a non-street stored name if we had one
    # (already returned above). Street stored + street resolved -> use fresh resolve.
    if resolved.startswith("Location ("):
        if stored:
            return stored, "stored"
        return resolved, "coords"
    return resolved, "osm"


@app.get("/place-name")
async def get_place_name(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    """What to call a spot in one line: the family place it is in (Home
    Assistant zone or saved place), else its street address. For a check-in."""
    zone = _zone_at(hub_places.family(await _zones_cached()), lat, lon, margin=50.0)
    if zone:
        return {"name": zone["name"], "zone": zone["entity_id"]}
    try:
        name = await _resolve_place_name_cached(lat, lon)
    except Exception:
        name = None
    return {"name": name or None, "zone": None}


@app.get("/city-name")
async def get_city_name(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    """City (and region, when available) for a coordinate, e.g. 'El Paso, TX'. For weather."""
    try:
        name = await _resolve_city_name(lat, lon)
    except Exception:
        name = None
    return {"name": name or None}


@app.get("/search")
async def search_places(
    q: str = Query("", max_length=200),
    lat: float | None = Query(None, ge=-90, le=90),
    lon: float | None = Query(None, ge=-180, le=180),
    limit: int = Query(place_search.MAX_RESULTS, ge=1, le=place_search.MAX_RESULTS),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Addresses, businesses and places matching ``q`` (the maps' search box),
    nearest ``lat``/``lon`` first when given. Only the household's Nominatim is
    asked (services/geo/place_search.py says why)."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    near = (lat, lon) if lat is not None and lon is not None else None
    return await place_search.search(q, near, NOMINATIM_URL, get_client_insecure(), await get_redis(), limit)


@app.get("/locations/suggestions")
async def get_location_suggestions(
    lat: float | None = Query(None),
    lon: float | None = Query(None),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Nearby name suggestions for a coordinate (used when editing trips).

    Returns the current resolved place plus candidate labels: HA zones the
    point falls inside, named businesses/POIs within ~250 m (the household Nominatim),
    and address components (street / area / city). Coordinates themselves are
    GPS telemetry and are never edited by clients; only the display name and
    stored address change.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    if lat is None or lon is None:
        raise HTTPException(status_code=422, detail="lat and lon are required")
    if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        raise HTTPException(status_code=422, detail="lat/lon out of range")

    current = await _resolve_place_details_cached(lat, lon)
    data = await _nominatim_reverse_details(lat, lon)

    candidates: list[dict] = []
    seen: set[str] = set()

    def add(cand: dict) -> None:
        name = cand.get("name")
        if not isinstance(name, str):
            return
        key = name.strip().lower()
        if not key or key in seen:
            return
        seen.add(key)
        candidates.append(cand)

    for zone in await _ha_zones_containing(lat, lon):
        add(zone)
    for poi in await _nearby_pois(lat, lon):
        add(poi)
    for label in _address_candidates_from_nominatim(data):
        add(label)

    return {
        "status": "ok",
        "latitude": lat,
        "longitude": lon,
        "current": current,
        "candidates": candidates,
    }


@app.get("/trips/{trip_id}/locations")
async def get_trip_locations(trip_id: str, viewer: str | None = None, is_admin: str | None = None):
    """Resolved start/end locations for a trip: coordinates plus a human-readable
    place name (HA zone -> nearby business -> street -> coords)."""
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    trip = await _trip_by_id(r, trip_id)
    if not trip:
        raise HTTPException(status_code=404, detail="Trip not found")
    await _require_may_view(viewer, trip.get("user_id"), is_admin)

    async def _loc(entry: dict | None, default_label: str) -> dict:
        if not entry:
            return {"name": default_label, "lat": None, "lon": None, "source": None}
        lat = entry.get("latitude", entry.get("lat"))
        lon = entry.get("longitude", entry.get("lon"))
        if lat is None or lon is None:
            return {"name": default_label, "lat": None, "lon": None, "source": None}
        stored_name = entry.get("name") or entry.get("zone")
        name, source = await _resolve_place_if_better(stored_name, float(lat), float(lon))
        if not name:
            name = default_label
            source = None
        return {"name": name, "lat": float(lat), "lon": float(lon), "source": source}

    start = await _loc(trip.get("start_location"), "Starting Point")
    end = await _loc(trip.get("end_location"), "Destination")
    return {
        "trip_id": trip_id,
        "start": start,
        "end": end,
    }


# ---------------------------------------------------------------------------
# Workouts (walks, runs, cycling, dirtbiking, horseback riding)
# ---------------------------------------------------------------------------

WORKOUT_TYPES = {
    "walking": {"label": "Walk", "mpg": None},
    "running": {"label": "Run", "mpg": None},
    "cycling": {"label": "Bike Ride", "mpg": None},
    "mountain_biking": {"label": "Mountain Bike", "mpg": None},
    "dirtbiking": {"label": "Dirtbike Ride", "mpg": 45.0},
    "horseback_riding": {"label": "Horseback Ride", "mpg": None},
}


class WorkoutStartPayload(BaseModel):
    activity_type: str
    notes: str | None = None


class WorkoutStopPayload(BaseModel):
    notes: str | None = None
    distance_miles: float | None = None
    steps: int | None = None  # hardware pedometer count from the device (wins over estimate)


def _activity_speed_range(activity_type: str) -> tuple[float, float]:
    """Plausible (min, max) avg speed in mph for filtering GPS noise, per activity."""
    ranges = {
        "walking": (0.5, 6.0),
        "running": (2.0, 15.0),
        "cycling": (2.0, 30.0),
        "mountain_biking": (2.0, 25.0),
        "dirtbiking": (3.0, 60.0),
        "horseback_riding": (1.0, 25.0),
    }
    return ranges.get(activity_type, (0.5, 70.0))


#: How often the background detector looks at recent breadcrumbs, and how far
#: back it looks. A 12-hour window catches a workout completed while the phone
#: was out of signal, without rescanning a month of history every five minutes.
AUTO_WORKOUT_SWEEP_S = 300
AUTO_WORKOUT_LOOKBACK_S = 12 * 3600
AUTO_WORKOUT_DISMISSED_KEY = "geo:auto_workout_dismissed"


async def _auto_workout_users(r) -> list[str]:
    try:
        keys = await r.keys("geo:history:*")
    except Exception:
        return []
    users: set[str] = set()
    for key in keys:
        raw = str(key).split("geo:history:", 1)[-1]
        user = raw.split(".")[-1].lower()
        if user and not user.startswith("_"):
            users.add(user)
    return sorted(users)


async def _auto_workout_sweep(r=None, *, now: float | None = None) -> dict:
    """Turn recent walking/running/cycling breadcrumbs into pending workouts.

    Detection is intentionally separate from the manual buttons: nothing is
    written while a drive or a manual workout is active, and a candidate that
    overlaps any existing workout or trip is ignored.
    """
    r = r or await get_redis()
    if not r:
        return {"users": 0, "created": 0, "skipped": 0, "errors": ["redis unavailable"]}
    now = now or time.time()
    summary = {"users": 0, "created": 0, "skipped": 0, "errors": []}
    for user in await _auto_workout_users(r):
        summary["users"] += 1
        try:
            if await r.get(f"geo:active_workout:{user}") or await r.get(f"geo:active_trip:{user}"):
                summary["skipped"] += 1
                continue

            raw_points = await r.zrangebyscore(
                f"geo:history:{user}", now - AUTO_WORKOUT_LOOKBACK_S, now
            )
            points = []
            for raw in raw_points or []:
                try:
                    point = json.loads(raw)
                except (TypeError, ValueError):
                    continue
                if point.get("lat") is not None and point.get("lon") is not None:
                    points.append(point)
            if len(points) < 2:
                continue

            workouts = []
            for workout_id in await r.zrevrange(f"geo:workouts:user:{user}", 0, 49):
                raw = await r.get(f"geo:workout:{workout_id}")
                if raw:
                    with contextlib.suppress(ValueError, TypeError):
                        workouts.append(json.loads(raw))
            trips = []
            for trip_id in await r.zrevrange(f"geo:trips:user:{user}", 0, 49):
                raw = await r.get(f"geo:trip:{trip_id}")
                if raw:
                    with contextlib.suppress(ValueError, TypeError):
                        trips.append(json.loads(raw))
            dismissed = await r.zrangebyscore(
                f"{AUTO_WORKOUT_DISMISSED_KEY}:{user}", now - 30 * 86400, now
            )

            for candidate in detect_auto_workouts(
                points,
                existing_workouts=workouts,
                recent_trips=trips,
                dismissed_starts=dismissed,
            ):
                workout_id = f"auto_workout_{user}_{int(candidate['start_time'])}"
                if await r.get(f"geo:workout:{workout_id}"):
                    continue
                start_t = float(candidate["start_time"])
                end_t = float(candidate["end_time"])
                activity = candidate["activity_type"]
                route_points = [p for p in points if start_t - 5 <= p.get("t", 0) <= end_t + 5]
                steps = _estimate_steps_from_gps(activity, route_points)
                workout = {
                    "id": workout_id,
                    "user_id": user,
                    "user_name": user.title(),
                    "activity_type": activity,
                    "start_time": start_t,
                    "end_time": end_t,
                    "duration_seconds": candidate["duration_seconds"],
                    "distance_miles": candidate["distance_miles"],
                    "top_speed_mph": candidate["top_speed_mph"],
                    "avg_speed_mph": candidate["avg_speed_mph"],
                    "steps": steps,
                    "steps_source": "gps_estimate" if steps is not None else None,
                    "elevation_gain_ft": 0,
                    "calories_burned": None,
                    "notes": "Detected automatically from your location history",
                    "status": "completed",
                    "auto_detected": True,
                    "confirmed": False,
                    "source": "auto_gps",
                    "created_at": now,
                    "updated_at": now,
                }
                await r.set(f"geo:workout:{workout_id}", json.dumps(workout))
                await r.zadd(f"geo:workouts:user:{user}", {workout_id: start_t})
                await r.zadd("geo:workouts:all", {workout_id: start_t})
                summary["created"] += 1
                log.info(
                    f"[Geo] Auto-detected {activity} workout {workout_id}: "
                    f"{candidate['distance_miles']} mi in {candidate['duration_seconds']}s"
                )
        except Exception as e:
            log.warning(f"[Geo] Auto workout sweep failed for {user}: {e}")
            summary["errors"].append(f"{user}: {str(e)[:120]}")
    return summary


async def _auto_workout_sweeper() -> None:
    # Let the trip sweeper settle first; no need to scan during startup.
    await asyncio.sleep(120)
    while True:
        try:
            result = await _auto_workout_sweep()
            if result.get("created"):
                log.info(f"[Geo] Auto workouts: {result['created']} new")
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning(f"[Geo] Auto workout sweeper error: {e}")
        await asyncio.sleep(AUTO_WORKOUT_SWEEP_S)


# Stride-length model for the GPS-estimated pedometer (step counts for activities
# without a hardware step counter). Cadence-aware: stride lengthens with speed
# following real biomechanics (walking ~0.65-0.85 m, running ~0.9-1.6 m).
_STRIDE_MODEL = {
    "walking": {
        # (speed_mps, stride_meters) anchor points
        "anchors": [(0.5, 0.50), (1.0, 0.62), (1.4, 0.72), (2.0, 0.83), (2.7, 0.95)],
        "cadence": 1.8,  # steps/sec at anchor mid-range
    },
    "running": {
        "anchors": [(2.0, 0.90), (3.0, 1.10), (4.0, 1.30), (5.0, 1.50), (6.0, 1.70)],
        "cadence": 2.8,
    },
    "horseback_riding": {"anchors": [], "cadence": 0.0},  # no bipedal stride, so no steps
}
_STRIDE_MODEL.setdefault("mountain_biking", {"anchors": [], "cadence": 0.0})
_STRIDE_MODEL.setdefault("cycling", {"anchors": [], "cadence": 0.0})
_STRIDE_MODEL.setdefault("dirtbiking", {"anchors": [], "cadence": 0.0})


def _estimate_steps_from_gps(activity_type: str, points: list[dict]) -> int | None:
    """Smart pedometer: derive step count from GPS breadcrumbs via a
    cadence-aware, speed-adaptive stride model. Returns None for wheeled/
    mounted activities (no steps) or when there isn't enough data.

    Uses BOTH independent estimates and cross-validates them:
      1. distance / stride(speed)   (stride-length model)
      2. duration * cadence(speed)  (cadence model)
    Blending them by speed proximity to the model's calibrated mid-range
    gives better accuracy than either alone (~±8% vs pure stride models).
    """
    model = _STRIDE_MODEL.get(activity_type)
    if not model or not model.get("anchors"):
        return None
    if len(points) < 3:
        return None

    min_spd, max_spd = _activity_speed_range(activity_type)
    total_m = 0.0
    moving_t = 0.0
    speed_samples: list[float] = []
    for i in range(1, len(points)):
        p1, p2 = points[i - 1], points[i]
        dt = p2.get("t", 0) - p1.get("t", 0)
        if dt <= 0 or dt > 600:
            continue
        step_m = _haversine_distance(p1["lat"], p1["lon"], p2["lat"], p2["lon"])
        implied_mps = step_m / dt
        if step_m > 3 and min_spd * 0.447 <= implied_mps <= max_spd * 0.447:
            total_m += step_m
            moving_t += dt
            speed_samples.append(implied_mps)

    if total_m < 20 or moving_t < 30 or not speed_samples:
        return None

    anchors = model["anchors"]
    speeds = [a[0] for a in anchors]
    strides = [a[1] for a in anchors]

    def _stride_at(s: float) -> float:
        # Linear interpolation between anchors; clamp at ends.
        if s <= speeds[0]:
            return strides[0]
        if s >= speeds[-1]:
            return strides[-1]
        for i in range(1, len(speeds)):
            if s <= speeds[i]:
                f = (s - speeds[i - 1]) / (speeds[i] - speeds[i - 1])
                return strides[i - 1] + f * (strides[i] - strides[i - 1])
        return strides[-1]

    # Weighted-mean stride using the moving speed distribution
    weights = speed_samples
    stride_est = sum(_stride_at(s) * w for s, w in zip(speed_samples, weights, strict=True)) / sum(weights)

    # Cadence estimate: cadence scales sub-linearly with speed (humans first
    # lengthen stride, then increase cadence). Empirical exponent ~0.4.
    base_cadence = model["cadence"]
    mid_speed = (speeds[0] + speeds[-1]) / 2.0
    mean_speed = sum(speed_samples) / len(speed_samples)
    cadence_est = base_cadence * (mean_speed / mid_speed) ** 0.4 if mid_speed > 0 else base_cadence

    # Cross-validate: blend the two independent estimates. Cadence model is
    # trusted more at steady mid-range speeds; stride model at the extremes.
    dist_est = total_m / max(0.1, stride_est)
    cadence_steps = cadence_est * moving_t
    mid_lo, mid_hi = speeds[len(speeds) // 2 - 1], speeds[-2]
    cadence_weight = 0.6 if mid_lo <= mean_speed <= mid_hi else 0.3
    steps = round(cadence_weight * cadence_steps + (1 - cadence_weight) * dist_est)

    # Sanity bounds: steps imply a stride within ±35% of model stride
    if steps > 0:
        implied_stride = total_m / steps
        if implied_stride < strides[0] * 0.65 or implied_stride > strides[-1] * 1.35:
            steps = round(dist_est)
    return max(0, steps)


def _resolve_reporting_tz(reported: str | None) -> str:
    """The zone a step reading should be filed under.

    The phone knows its own zone and the app sends it. Filing every user's steps
    in the server's zone is wrong for anyone travelling or living elsewhere:
    their 11pm walk lands on the wrong day, and because stored days keep the
    maximum, a later correction is silently discarded.

    Falls back to APP_TIMEZONE only when nothing valid was reported, rather
    than trusting an arbitrary string (which would raise from ZoneInfo).
    """
    if reported:
        name = str(reported).strip()
        if name:
            try:
                ZoneInfo(name)
                return name
            except Exception:
                log.warning("[Steps] Ignoring unusable timezone %r; using %s", name, APP_TIMEZONE)
    return APP_TIMEZONE


async def _stored_day_differs(r, clean_id: str, source: str, day: str, tz_name: str) -> bool:
    """True when a day was previously filed under a different zone.

    The per-day max means a corrected reading cannot lower a stored total, which
    is the right guard against a stale upload but also means a day bucketed in
    the wrong zone can never be corrected. Recording the zone per day lets a
    genuine re-bucketing overwrite, while a same-zone duplicate still cannot.
    """
    try:
        previous = await r.hget(f"geo:steps_tz:{clean_id}:{source}", day)
    except Exception:
        return False
    return bool(previous) and str(previous) != tz_name


#: A pace no one sustains: a device report for today with more steps than
#: this many per minute since local midnight cannot be today's.
MAX_STEPS_PER_MINUTE = 200
#: Clock slack before a report timestamped in the future is refused.
FUTURE_SLACK_S = 600


def stale_device_report(update: dict, now: float | None = None) -> str | None:
    """Why a device's step report cannot belong to the day it claims, or None.

    A watch that was off across midnight can send its old day's counter with
    today's timestamp before it has rolled the day over, which filed days-old
    steps under today (2,429 on 2026-10-16). Two things give it away, checked
    for devices other than the phone: steps in hours that have not happened yet
    today, or more steps than anyone could take since midnight. The phone's
    own pedometer is left alone, as it resets the counter itself.
    """
    if str(update.get("source") or "phone").lower() == "phone":
        return None
    now = time.time() if now is None else now
    ts = update.get("timestamp") or now
    try:
        ts = float(ts)
    except (TypeError, ValueError):
        return None
    if ts > now + FUTURE_SLACK_S:
        return "the report is timestamped in the future"
    tz = ZoneInfo(_resolve_reporting_tz(update.get("timezone")))
    local_now = datetime.fromtimestamp(now, tz)
    if datetime.fromtimestamp(ts, tz).date() != local_now.date():
        return None  # an earlier day: filed under that day as before
    for entry in update.get("hourly") or []:
        try:
            if int(entry.get("hour", -1)) > local_now.hour and int(entry.get("steps") or 0) > 0:
                return f"it has steps for {int(entry['hour']):02d}:00, which has not come yet today"
        except (TypeError, ValueError, AttributeError):
            continue
    minutes = local_now.hour * 60 + local_now.minute + 1
    try:
        steps = int(update.get("steps") or 0)
    except (TypeError, ValueError):
        return None
    if steps > minutes * MAX_STEPS_PER_MINUTE:
        return f"{steps} steps is more than possible in the {minutes} minutes since midnight"
    return None


@app.post("/steps")
async def post_daily_steps(
    update: dict,
    x_user_id: str | None = Header(None, alias="X-User-Id"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Ingest a hardware pedometer reading (cumulative daily step counter).

    Body: {"user_id": "...", "steps": 12345, "timestamp": 1690000000 (optional),
           "timezone": "America/Denver" (optional; the phone's own zone),
           "hourly": [{"hour": 9, "steps": 840}, ...] (optional)}
    Also accepted via location updates (`daily_steps` field) so the phone can
    piggyback on breadcrumb posts.

    `hourly` is the device's own hour-by-hour breakdown (phone or watch) for
    the day that `timestamp` resolves to in `timezone` -- the day the device
    itself filed the reading under, so the hours land in the same bucket the
    total does. The day total is then fused hour by hour across devices. Builds
    that predate the hourly ledger simply omit it, and a day with no hourly
    detail stays absent rather than becoming 24 fabricated zeros.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    user = (update.get("user_id") or x_user_id or "").split(".")[-1].lower()
    if not user:
        raise HTTPException(status_code=400, detail="user_id or X-User-Id required")
    steps = update.get("steps")
    if steps is None:
        raise HTTPException(status_code=422, detail="steps is required")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    source = str(update.get("source") or "phone").lower()
    stale = stale_device_report(update)
    if stale:
        # 200, not an error: the device's day rollover sends the count again
        # under its own date, and an error would only show as a failed sync.
        log.warning(f"[steps] Ignored a {source} report for {user}: {stale}")
        return {"status": "ignored", "user_id": user, "source": source, "reason": stale}
    await _record_daily_steps(
        r,
        user,
        steps,
        update.get("timestamp"),
        source=source,
        user_timezone=update.get("timezone"),
    )
    hours_written = 0
    if update.get("hourly") is not None:
        tz_name = _resolve_reporting_tz(update.get("timezone"))
        day = datetime.fromtimestamp(
            update.get("timestamp") or time.time(), ZoneInfo(tz_name)
        ).strftime("%Y-%m-%d")
        hours_written = await _record_hourly_steps(
            r, user, update.get("hourly"), day, source if source in STEP_SOURCES else "phone"
        )
        if hours_written:
            # The day was fused above, before these hours were stored.
            await _store_fused_day(r, user, day)
    return {
        "status": "ok",
        "user_id": user,
        "steps": int(steps),
        "source": source,
        "hours_recorded": hours_written,
    }


@app.get("/steps")
async def get_daily_steps(
    user_id: str | None = None,
    days: int = Query(7, ge=1, le=30),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Daily step history: {date: steps} buckets, subject to opt-in consent."""
    r = await get_redis()
    if not r:
        return {"user_id": user_id, "days": days, "daily_steps": {}, "today": 0}
    clean = await _require_may_view(viewer, user_id, is_admin)
    history = await _get_daily_steps(r, clean, days)
    tz = ZoneInfo(APP_TIMEZONE)
    today = datetime.now(tz).strftime("%Y-%m-%d")
    # Per-source breakdown for today, so the UI can show why a fused number
    # differs from the phone (e.g. a watch contributed more on a walk).
    sources: dict[str, int] = {}
    for source in STEP_SOURCES:
        raw = await r.hget(f"geo:steps_src:{clean}:{source}", today)
        try:
            if raw is not None:
                sources[source] = int(raw)
        except (TypeError, ValueError):
            continue
    # When the phone last successfully uploaded. Without this the UI cannot
    # tell a fresh number from one frozen since the phone went to sleep, which
    # is exactly the "is this even updating?" doubt the dashboard card has to
    # answer. Absent (never synced) is reported as null, not omitted.
    last_synced: float | None = None
    try:
        raw_meta = await r.hget(f"geo:steps_meta:{clean}", "updated_at")
        if raw_meta is not None:
            last_synced = float(raw_meta)
    except (TypeError, ValueError):
        last_synced = None
    return {
        "user_id": clean,
        "days": days,
        "daily_steps": history,
        "today": history.get(today, 0),
        "goal": await _get_step_goal(r, clean),
        "sources": sources,
        "last_synced": last_synced,
    }


@app.get("/steps/sources")
async def get_step_sources(
    user_id: str | None = None,
    days: int = Query(7, ge=1, le=90),
    hourly: bool = False,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Per-device step history: {source: {day: steps}}, subject to consent.

    A fused daily total hides which device produced it, so a phone left in a
    drawer and a watch that walked all afternoon look identical. This keeps
    them apart, keyed exactly as they were recorded, so a device's own page can
    show what that device contributed and the difference is explainable.

    A source with nothing recorded is **absent** rather than zero: no report
    and a reported zero are different facts, and only one of them means the
    device is working.
    """
    r = await get_redis()
    if not r:
        return {"user_id": user_id, "days": days, "sources": {}, "hourly": {}}
    clean = await _require_may_view(viewer, user_id, is_admin)
    tz = ZoneInfo(APP_TIMEZONE)
    cutoff = (datetime.now(tz) - timedelta(days=days - 1)).strftime("%Y-%m-%d")

    sources: dict[str, dict[str, int]] = {}
    hours: dict[str, dict[str, int]] = {}
    for source in STEP_SOURCES:
        raw = await r.hgetall(f"geo:steps_src:{clean}:{source}")
        days_for_source: dict[str, int] = {}
        for day_str, value in raw.items():
            if day_str < cutoff:
                continue
            try:
                days_for_source[day_str] = int(value)
            except (TypeError, ValueError):
                continue
        if days_for_source:
            sources[source] = dict(sorted(days_for_source.items()))
        if not hourly:
            continue
        raw_hours = await r.hgetall(f"geo:steps_hourly:{clean}:{source}")
        hours_for_source: dict[str, int] = {}
        for field, value in raw_hours.items():
            day_str = field.split(":", 1)[0]
            if day_str < cutoff:
                continue
            try:
                hours_for_source[field] = int(value)
            except (TypeError, ValueError):
                continue
        if hours_for_source:
            hours[source] = dict(sorted(hours_for_source.items()))

    last_synced: float | None = None
    try:
        raw_meta = await r.hget(f"geo:steps_meta:{clean}", "updated_at")
        if raw_meta is not None:
            last_synced = float(raw_meta)
    except (TypeError, ValueError):
        last_synced = None

    return {
        "user_id": clean,
        "days": days,
        "sources": sources,
        "hourly": hours if hourly else {},
        "last_synced": last_synced,
    }


@app.get("/steps/ranges")
async def get_step_ranges(
    range: str = Query("W", alias="range"),
    user_id: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Pre-aggregated step history for one range, subject to opt-in consent.

    The older /steps route caps at 30 days because it returns raw daily
    buckets. A year view therefore has nowhere to come from, and the only way
    to get one would be to ship 365 buckets to the client and fold them in the
    browser -- per surface, per range, forever.

    So aggregation lives here, once, and the buckets are coarse for long ranges
    (a year is months, not days) because 365 bars is unreadable on a phone
    regardless of how cheaply they arrive.

    The response states its own data requirements: ``thin`` when there is not
    enough history for the personal baseline to mean anything, ``has_gaps``
    when days are missing. Those are omitted silently by most fitness apps,
    which is how a broken sensor ends up looking like a sedentary week.
    """
    if range not in step_history.RANGE_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"range must be one of {', '.join(step_history.RANGE_DAYS)}",
        )
    r = await get_redis()
    if not r:
        return {"user_id": user_id, **step_history.to_payload(
            step_history.build_series({}, _today_date(), range))}
    clean = await _require_may_view(viewer, user_id, is_admin)
    # Read the widest window any range needs, then let the aggregator slice it.
    span = max(step_history.RANGE_DAYS.values())
    history = await _get_daily_steps(r, clean, span)
    goal = await _get_step_goal(r, clean)
    series = step_history.build_series(history, _today_date(), range, goal=goal)
    payload = {"user_id": clean, **step_history.to_payload(series, goal=goal)}
    if range == "D":
        # A day view is the one range where the hourly shape is the point, so
        # it rides along with the same response rather than becoming a second
        # round trip the dashboard has to coordinate. `hourly` stays absent
        # until the phone actually reports hours -- never an empty list that
        # reads as "24 hours, all zero".
        buckets = await _get_hourly_steps(r, clean, _today_date().strftime("%Y-%m-%d"))
        if buckets:
            payload["hourly"] = buckets
            payload["peak"] = max(buckets, key=lambda b: b["steps"])
    return payload


def _today_date():
    """The user's "today", in the configured local zone.

    Deliberately routed through one helper so the day boundary is defined in a
    single place rather than being inlined at each call site.
    """
    return datetime.now(ZoneInfo(APP_TIMEZONE)).date()


@app.get("/metrics/ranges")
async def get_metric_ranges(
    metric: str = Query("workouts"),
    range: str = Query("W", alias="range"),
    user_id: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Pre-aggregated history for an event metric (workouts, distances).

    Same shape and same consent gate as /steps/ranges, but a different rule
    about empty days: steps are a daily sensor reading, so a missing day and a
    zero day are different facts, whereas a day with no workout is simply a day
    with no workout. The response therefore carries ``active_days`` and
    ``empty`` rather than ``days_missing`` and ``has_gaps``.

    A metric nobody records is refused by name with the reason, rather than
    answered with a confident zero -- ``calories_burned`` is written as a
    hardcoded None, so a calories card would be drawing a number from nothing.
    """
    if range not in step_history.RANGE_DAYS:
        raise HTTPException(
            status_code=422,
            detail=f"range must be one of {', '.join(step_history.RANGE_DAYS)}",
        )
    if metric in metric_history.UNAVAILABLE_METRICS:
        raise HTTPException(
            status_code=422,
            detail=f"{metric} is not tracked: {metric_history.UNAVAILABLE_METRICS[metric]}",
        )
    if metric not in metric_history.AVAILABLE_METRICS:
        raise HTTPException(
            status_code=422,
            detail=f"metric must be one of {', '.join(metric_history.AVAILABLE_METRICS)}",
        )

    r = await get_redis()
    if not r:
        return {
            "user_id": user_id,
            **metric_history.to_payload(
                metric_history.build_metric_series({}, _today_date(), range, metric)
            ),
        }
    clean = await _require_may_view(viewer, user_id, is_admin)
    tz = ZoneInfo(APP_TIMEZONE)
    span = max(step_history.RANGE_DAYS.values())
    since = time.time() - span * 86400

    workouts, trips = await _load_events_for_window(r, clean, since)
    daily = _daily_for_metric(metric, workouts, trips, tz)
    series = metric_history.build_metric_series(daily, _today_date(), range, metric)
    return {"user_id": clean, **metric_history.to_payload(series)}


@app.get("/metrics/catalog")
async def get_metric_catalog():
    """Which metrics the panel can show, and why the others are absent."""
    return metric_history.metric_catalog()


@app.get("/events")
async def get_events(
    user_id: str | None = None,
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(60, ge=1, le=200),
    domain: str = Query("health"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """A dated timeline of things that actually happened.

    Deliberately not another chart. The aggregates answer "how much"; this
    answers "what did I do last week", which is the question a person actually
    has of their own history.

    ``domain`` picks which page's view you get -- "health" (workouts,
    achievements, goals, personal bests) or "wander" (drives). Both are drawn
    from the same stored events; only the mix differs. A drive is not a fitness
    event, so it has no business appearing under Health.

    Reads only events geo already stores -- no new writes, so nothing here can
    invent a fact. An event with no usable timestamp is dropped rather than
    dated as now, which would float it to the top of the list.
    """
    # Validate the domain before any Redis work, so a bad request never depends
    # on whether the user happens to have data.
    try:
        event_feed.events_for_domain([], domain)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    clean = await _require_may_view(viewer, user_id, is_admin)
    r = await get_redis()
    if not r:
        return {"user_id": clean, **event_feed.timeline_payload([], time.time())}

    now = time.time()
    since = now - days * 86400
    workouts, trips = await _load_events_for_window(r, clean, since)

    ledger = await achievements.load_points_ledger(r, clean)
    definitions = {d.id: d for d in achievements.load_definitions()}

    events = (
        event_feed.events_from_workouts(workouts, ZoneInfo(APP_TIMEZONE))
        + event_feed.events_from_trips(trips, ZoneInfo(APP_TIMEZONE))
        + event_feed.events_from_achievements(ledger, definitions)
    )
    events = event_feed.dedupe(events)
    events = event_feed.events_for_domain(events, domain)
    groups = event_feed.build_timeline(events, now, ZoneInfo(APP_TIMEZONE), limit=limit)
    return {
        "user_id": clean,
        "domain": domain,
        # Named window_days, not days: the payload's day_count is how many
        # day groups came back, and one key cannot mean both.
        "window_days": days,
        **event_feed.timeline_payload(groups, now),
    }


async def _load_events_for_window(r, clean_user: str, since: float):
    """Workouts and driving trips for a user since `since`.

    The workout list is windowed by score rather than by a fixed ``limit``, so a
    year of activity is not silently truncated to the most recent N rows.
    """
    workouts = []
    try:
        workout_ids = await r.zrevrangebyscore(f"geo:workouts:user:{clean_user}", "+inf", since)
    except AttributeError:  # fake/limited clients without the scored variant
        workout_ids = await r.zrevrange(f"geo:workouts:user:{clean_user}", 0, 499)
    for wid in workout_ids or []:
        raw = await r.get(f"geo:workout:{wid}")
        if not raw:
            continue
        try:
            w = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if float(w.get("start_time") or 0) >= since:
            workouts.append(w)

    trips = []
    try:
        trip_ids = await r.zrevrangebyscore(f"geo:trips:user:{clean_user}", "+inf", since)
    except AttributeError:
        trip_ids = await r.zrevrange(f"geo:trips:user:{clean_user}", 0, 499)
    for tid in trip_ids or []:
        raw = await r.get(f"geo:trip:{tid}")
        if not raw:
            continue
        try:
            t = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if float(t.get("start_time") or 0) >= since and t.get("activity_type", "driving") == "driving":
            trips.append(t)
    return workouts, trips


def _daily_for_metric(metric: str, workouts: list, trips: list, tz) -> dict:
    """Per-day values for one metric name, from the loaded events."""
    if metric == "workouts":
        return metric_history.count_workouts_by_day(workouts, tz)
    if metric == "workout_minutes":
        folded = metric_history.daily_from_workouts(
            workouts, tz, fields={"workout_minutes": "duration_seconds"}
        )
        # Stored in seconds; minutes is what a person reads.
        return {day: secs / 60.0 for day, secs in folded["workout_minutes"].items()}
    if metric == "workout_miles":
        folded = metric_history.daily_from_workouts(
            workouts, tz, fields={"workout_miles": "distance_miles"}
        )
        return folded["workout_miles"]
    if metric == "drive_miles":
        return metric_history.daily_from_trips(trips, tz)
    return {}


DEFAULT_STEP_GOAL = 10000
MIN_STEP_GOAL = 1000
MAX_STEP_GOAL = 100000


async def _get_step_goal(r, user: str) -> int:
    """Per-user daily step goal, defaulting to 10k until the user sets one."""
    try:
        raw = await r.get(f"geo:steps_goal:{user}")
        if raw is not None:
            goal = int(float(raw))
            if MIN_STEP_GOAL <= goal <= MAX_STEP_GOAL:
                return goal
    except Exception as e:
        log.warning(f"[Geo] Step goal read failed for {user}: {e}")
    return DEFAULT_STEP_GOAL


async def _list_recent_workouts(r, clean_id: str, limit: int = 200) -> list[dict]:
    """Workouts for one user, newest first, capped for the rules engine."""
    ids = await r.zrevrange(f"geo:workouts:user:{clean_id}", 0, max(0, limit - 1))
    out: list[dict] = []
    for workout_id in ids:
        raw = await r.get(f"geo:workout:{workout_id}")
        if not raw:
            continue
        try:
            out.append(json.loads(raw))
        except Exception:
            continue
    return out

@app.get("/goals")
async def get_goals(
    user_id: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """The user's goal set, subject to opt-in consent."""
    clean = await _require_may_view(viewer, user_id, is_admin)
    r = await get_redis()
    if not r:
        return {"user_id": clean, "goals": dict(achievements.DEFAULT_GOALS)}
    return {"user_id": clean, "goals": await achievements.load_goals(r, clean)}


@app.put("/goals")
async def put_goals(
    payload: dict,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Update any subset of goals; unknown/out-of-range keys are ignored.

    Like PUT /steps/goal, this declared the internal secret but never verified
    it -- an unauthenticated write hole on geo's own port.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    clean = (str(payload.get("user_id") or "")).split(".")[-1].lower()
    if not clean:
        raise HTTPException(status_code=400, detail="user_id required")
    updates = payload.get("goals") if isinstance(payload.get("goals"), dict) else {
        k: v for k, v in payload.items() if k in achievements.GOAL_BOUNDS
    }
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    goals = await achievements.save_goals(r, clean, updates or {})
    # Keep the classic daily goal key in sync for existing step consumers.
    with contextlib.suppress(Exception):
        await r.set(f"geo:steps_goal:{clean}", goals["daily_steps"])
    return {"user_id": clean, "goals": goals}


@app.get("/achievements")
async def get_achievements(
    user_id: str | None = None,
    days: int = Query(30, ge=1, le=120),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Unlocked achievements (stable dates), next-up progress, and points.

    Derived on read from the same buckets the widgets use; awards are banked in
    `geo:points:{user}` so a badge keeps the date it was first earned.
    """
    clean = await _require_may_view(viewer, user_id, is_admin)
    r = await get_redis()
    definitions = achievements.load_definitions()
    if not r:
        return {
            "user_id": clean,
            "earned": [],
            "next_up": [],
            "points": 0,
            "goals": dict(achievements.DEFAULT_GOALS),
        }

    daily_steps = await _get_daily_steps(r, clean, days)
    goals = await achievements.load_goals(r, clean)
    workouts = await _list_recent_workouts(r, clean, limit=200)
    ledger = await achievements.load_points_ledger(r, clean)

    evaluation = achievements.evaluate(
        definitions, daily_steps, workouts, goals, previously_earned=ledger
    )
    newly_earned = [e for e in evaluation.earned if e.achievement.id not in ledger]
    await achievements.record_awards(r, clean, newly_earned)
    if newly_earned:
        # Announced after banking, so a Talk outage can never cost the badge.
        await achievements.announce_awards(newly_earned)

    return {
        "user_id": clean,
        "earned": [
            {
                "id": e.achievement.id,
                "name": e.achievement.name,
                "description": e.achievement.description,
                "points": e.points,
                "earned_on": e.earned_on,
            }
            for e in sorted(evaluation.earned, key=lambda e: e.earned_on, reverse=True)
        ],
        "next_up": [
            {
                "id": p.achievement.id,
                "name": p.achievement.name,
                "description": p.achievement.description,
                "points": p.achievement.points,
                "current": p.current,
                "target": p.target,
                "remaining": p.remaining,
                "percent": p.percent,
            }
            for p in evaluation.next_up[:5]
        ],
        "points": achievements.total_points(await achievements.load_points_ledger(r, clean), definitions),
        "goals": goals,
    }


@app.get("/points")
async def get_points(
    user_id: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Points ledger: total plus each award with the date it was earned."""
    clean = await _require_may_view(viewer, user_id, is_admin)
    r = await get_redis()
    definitions = achievements.load_definitions()
    by_id = {d.id: d for d in definitions}
    ledger = await achievements.load_points_ledger(r, clean) if r else {}
    awards = [
        {
            "id": achievement_id,
            "name": by_id[achievement_id].name,
            "points": by_id[achievement_id].points,
            "earned_on": earned_on,
        }
        for achievement_id, earned_on in ledger.items()
        if achievement_id in by_id
    ]
    awards.sort(key=lambda a: a["earned_on"], reverse=True)
    return {
        "user_id": clean,
        "points": sum(a["points"] for a in awards),
        "awards": awards,
    }


STAR_REASONS = ("bonus", "achievement", "game", "chore", "manual", "allowance")

MAX_STARS_PER_GRANT = 100


async def _record_star_grant(
    r,
    *,
    user_id: str,
    amount: int,
    reason: str,
    note: str = "",
    granted_by: str = "admin",
) -> dict:
    """Apply a star delta to the ledger (source of truth) and return the entry.

    Caller validates inputs. Raises HTTPException(422) when the delta would make
    the balance negative.
    """
    key = f"geo:stars:{user_id}"
    balance = int(await r.get(key) or 0)
    new_balance = balance + amount
    if new_balance < 0:
        raise HTTPException(
            status_code=422,
            detail=f"{user_id} only has {balance} star(s); cannot remove {abs(amount)}",
        )
    await r.set(key, new_balance)
    entry = {
        "stars": amount,
        "balance": new_balance,
        "reason": reason,
        "note": note,
        "granted_by": granted_by,
        "at": time.time(),
    }
    await r.lpush(f"geo:stars_ledger:{user_id}", json.dumps(entry))
    return {"user_id": user_id, **entry}


@app.get("/api/geo/stars")
async def get_stars(
    user_id: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Bonus-star balance and the ledger of who granted what, and why."""
    clean = (user_id or "").split(".")[-1].lower()
    if not clean:
        raise HTTPException(status_code=400, detail="user_id required")
    r = await get_redis()
    if not r:
        return {"user_id": clean, "stars": 0, "grants": []}
    grants_raw = await r.lrange(f"geo:stars_ledger:{clean}", 0, -1) or []
    grants: list[dict] = []
    for raw in grants_raw:
        try:
            grants.append(json.loads(raw))
        except (TypeError, ValueError):
            log.warning("[stars] skipping unreadable ledger entry for %s", clean)
    return {
        "user_id": clean,
        "stars": int(await r.get(f"geo:stars:{clean}") or 0),
        "grants": grants,
    }


@app.post("/api/geo/stars")
async def grant_stars(
    payload: dict,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Grant (or deduct) bonus stars. An admin or internal caller only.

    Stars are recorded in Jarvis regardless of Skylight: the write-through is
    reported back, never assumed, so a Skylight outage cannot silently lose a
    grant the family was told about.
    """
    user_id = payload.get("user_id")
    clean = (str(user_id) if user_id else "").split(".")[-1].lower()
    if not clean:
        raise HTTPException(status_code=400, detail="user_id required")
    try:
        amount = int(payload.get("stars"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="stars must be a whole number") from None
    if amount == 0 or abs(amount) > MAX_STARS_PER_GRANT:
        raise HTTPException(
            status_code=422,
            detail=f"stars must be between -{MAX_STARS_PER_GRANT} and {MAX_STARS_PER_GRANT}, not 0",
        )
    reason = str(payload.get("reason") or "manual")
    if reason not in STAR_REASONS:
        raise HTTPException(
            status_code=422,
            detail=f"reason must be one of: {', '.join(STAR_REASONS)}",
        )
    note = str(payload.get("note") or "").strip()[:200]
    granted_by = str(payload.get("granted_by") or "admin")[:64]

    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    return await _record_star_grant(
        r,
        user_id=clean,
        amount=amount,
        reason=reason,
        note=note,
        granted_by=granted_by,
    )


# ---------------------------------------------------------------------------
# Recurring allowance rules (stars economy)
# ---------------------------------------------------------------------------


def _parse_allowance_date(value: str | None) -> date:
    if value:
        try:
            return date.fromisoformat(str(value))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail="date must be YYYY-MM-DD") from exc
    return _today_date()


@app.get("/api/geo/allowances")
async def list_allowance_rules(
    user_id: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        return {"rules": []}
    clean = allowances.clean_user_id(user_id) if user_id else None
    today = _today_date()
    rules = [allowances.rule_to_response(rule, today=today) for rule in await allowances.list_rules(r, user_id=clean)]
    return {"rules": rules, "today": today.isoformat()}


@app.post("/api/geo/allowances")
async def create_allowance_rule(
    payload: dict,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    try:
        rule = allowances.normalize_rule(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await allowances.save_rule(r, rule)
    return {"rule": allowances.rule_to_response(rule, today=_today_date())}


@app.put("/api/geo/allowances/{rule_id}")
async def update_allowance_rule(
    rule_id: str,
    payload: dict,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    existing = await allowances.load_rule(r, rule_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Allowance rule not found")
    try:
        rule = allowances.normalize_rule(payload, existing=existing)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    rule["id"] = rule_id
    rule["created_at"] = existing.get("created_at", rule["created_at"])
    await allowances.save_rule(r, rule)
    return {"rule": allowances.rule_to_response(rule, today=_today_date())}


@app.delete("/api/geo/allowances/{rule_id}")
async def delete_allowance_rule(
    rule_id: str,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    deleted = await allowances.delete_rule(r, rule_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Allowance rule not found")
    return {"deleted": True, "id": rule_id}


@app.post("/api/geo/allowances/apply-due")
async def apply_due_allowances(
    request: Request,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Apply due recurring allowance rules to the stars ledger.

    Idempotent per (rule, period): a rule fires at most once per scheduled
    period. The ledger is the source of truth; callers may mirror applied
    grants to Skylight after this returns.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    today = _parse_allowance_date(body.get("date"))
    user_id = allowances.clean_user_id(body.get("user_id")) if body.get("user_id") else None

    async def _grant(redis, uid, stars, reason, note, granted_by):
        return await _record_star_grant(
            redis,
            user_id=uid,
            amount=stars,
            reason=reason,
            note=note,
            granted_by=granted_by,
        )

    applied = await allowances.apply_due_rules(r, today=today, user_id=user_id, grant_fn=_grant)
    return {"applied": applied, "count": len(applied), "date": today.isoformat()}


@app.get("/api/geo/awards")
async def get_awards(
    user_id: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Family awards from the stars ledger: every star grant, newest first.

    This is the family-facing view of the same ledger that /api/geo/stars
    exposes. Each entry records who granted the stars, why, and when.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    clean = (user_id or "").split(".")[-1].lower()
    if not clean:
        raise HTTPException(status_code=400, detail="user_id required")
    r = await get_redis()
    if not r:
        return {"user_id": clean, "stars": 0, "awards": []}
    grants_raw = await r.lrange(f"geo:stars_ledger:{clean}", 0, -1) or []
    awards: list[dict] = []
    for raw in grants_raw:
        try:
            entry = json.loads(raw)
        except (TypeError, ValueError):
            log.warning("[awards] skipping unreadable ledger entry for %s", clean)
            continue
        if isinstance(entry, dict):
            awards.append(entry)
    return {
        "user_id": clean,
        "stars": int(await r.get(f"geo:stars:{clean}") or 0),
        "awards": awards,
    }


@app.get("/steps/goal")
async def get_step_goal(
    user_id: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    clean = await _require_may_view(viewer, user_id, is_admin)
    r = await get_redis()
    if not r:
        return {"user_id": clean, "goal": DEFAULT_STEP_GOAL}
    return {"user_id": clean, "goal": await _get_step_goal(r, clean)}


@app.put("/steps/goal")
async def set_step_goal(
    payload: dict,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Set the user's daily step goal (1000 to 100000).

    This route accepted ``x_internal_secret`` but never called
    ``_verify_internal_secret``, so with geo published on its own port anyone
    could rewrite anyone's step goal. It is now verified at the source rather
    than relying on the gateway to be the only path in.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    user_id = payload.get("user_id")
    clean = (str(user_id) if user_id else "").split(".")[-1].lower()
    if not clean:
        raise HTTPException(status_code=400, detail="user_id required")
    try:
        goal = int(payload.get("goal"))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="goal must be a number") from None
    if not (MIN_STEP_GOAL <= goal <= MAX_STEP_GOAL):
        raise HTTPException(
            status_code=422,
            detail=f"goal must be between {MIN_STEP_GOAL} and {MAX_STEP_GOAL}",
        )
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    await r.set(f"geo:steps_goal:{clean}", goal)
    return {"user_id": clean, "goal": goal}


@app.get("/workouts")
async def get_workouts(
    user_id: str | None = None,
    limit: int = 50,
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """List recorded workouts (non-driving outdoor activities).

    Same defect as /trips: omitting ``user_id`` served ``geo:workouts:all``.
    """
    r = await get_redis()
    if not r:
        return {"workouts": [], "total_workouts": 0}

    wants_all = not user_id or user_id == "all"
    admin = str(is_admin or "").lower() in {"1", "true", "yes"}
    if wants_all and not admin:
        raise HTTPException(status_code=401, detail="Authentication required")
    clean_user = None if wants_all else await _require_may_view(viewer, user_id, is_admin)
    key = f"geo:workouts:user:{clean_user}" if clean_user else "geo:workouts:all"

    ids = await r.zrevrange(key, 0, limit - 1)
    workouts = []
    for wid in ids:
        raw = await r.get(f"geo:workout:{wid}")
        if raw:
            with contextlib.suppress(Exception):
                workouts.append(json.loads(raw))
    return {"workouts": workouts, "total_workouts": len(workouts)}


@app.post("/workouts/start")
async def start_workout(
    update: WorkoutStartPayload,
    x_user_id: str | None = Header(None, alias="X-User-Id"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Start a manual workout session. GPS breadcrumbs flow through the normal /see|/record pipeline."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    if update.activity_type not in WORKOUT_TYPES:
        raise HTTPException(status_code=422, detail=f"activity_type must be one of: {', '.join(sorted(WORKOUT_TYPES))}")

    user = (x_user_id or "").split(".")[-1].lower()
    if not user:
        raise HTTPException(status_code=400, detail="X-User-Id header required")

    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    existing = await r.get(f"geo:active_workout:{user}")
    if existing:
        old = json.loads(existing)
        return {"status": "already_active", "workout_id": old.get("id"), "activity_type": old.get("activity_type")}

    wid = f"workout_{user}_{int(time.time())}"
    workout = {
        "id": wid,
        "user_id": user,
        "user_name": user.title(),
        "activity_type": update.activity_type,
        "start_time": time.time(),
        "end_time": None,
        "duration_seconds": 0,
        "distance_miles": 0.0,
        "top_speed_mph": 0.0,
        "avg_speed_mph": 0.0,
        "steps": None,
        "steps_source": None,  # "pedometer" | "gps_estimate"
        "elevation_gain_ft": None,
        "calories_burned": None,
        "notes": update.notes,
        "status": "in_progress",
        "created_at": time.time(),
    }
    await r.set(f"geo:active_workout:{user}", json.dumps(workout), ex=86400 * 2)
    log.info(f"[Geo] Started {update.activity_type} workout {wid} for {user}")
    return {"status": "ok", "workout": workout}


@app.get("/workouts/active")
async def get_active_workout(
    x_user_id: str | None = Header(None, alias="X-User-Id"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = Query(None),
    is_admin: str | bool | None = Query(None),
):
    """The caller's in-progress workout, or 404 when there is none.

    This exists because an active workout is *not* in `geo:workouts:user:{u}`:
    a session only enters that index when it is stopped, so it is saved to the
    history at the end. The client therefore cannot find one by listing
    workouts -- it was reduced to matching a `status` string that this service
    never emits, so "Stop & Save" could never be rediscovered after a reload.

    404 (rather than a null field) keeps the "is one running?" answer
    unambiguous and matches the shape of a plain missing resource.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    user = (x_user_id or "").split(".")[-1].lower()
    if not user:
        raise HTTPException(status_code=400, detail="X-User-Id header required")

    # Same consent rule as the rest of the per-user reads: you may only ask
    # about yourself unless you are an admin.
    clean_user = None if (user == "all") else await _require_may_view(viewer, user, is_admin)

    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    target = clean_user or "all"
    raw = await r.get(f"geo:active_workout:{target}")
    if not raw:
        raise HTTPException(status_code=404, detail="No active workout")
    return {"workout": json.loads(raw)}


@app.post("/workouts/stop")
async def stop_workout(
    update: WorkoutStopPayload,
    x_user_id: str | None = Header(None, alias="X-User-Id"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Stop the active workout, compute distance/speeds from the breadcrumb trail, and save it."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    user = (x_user_id or "").split(".")[-1].lower()
    if not user:
        raise HTTPException(status_code=400, detail="X-User-Id header required")

    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    active_raw = await r.get(f"geo:active_workout:{user}")
    if not active_raw:
        raise HTTPException(status_code=404, detail="No active workout for this user")
    workout = json.loads(active_raw)

    end_t = time.time()
    start_t = float(workout.get("start_time", end_t))
    activity = workout.get("activity_type", "walking")
    min_spd, max_spd = _activity_speed_range(activity)

    # Pull breadcrumbs recorded during the workout window
    points = []
    for key in (f"geo:history:{user}", f"geo:history:{user.split('.')[-1]}"):
        try:
            raw_points = await r.zrangebyscore(key, start_t - 5, end_t + 5)
            if raw_points:
                for p_str in raw_points:
                    with contextlib.suppress(Exception):
                        points.append(json.loads(p_str))
                if points:
                    break
        except Exception as e:
            log.warning(f"[Geo] Workout route read failed for {user}: {e}")
    points.sort(key=lambda x: x.get("t", 0))

    # Compute distance from plausible movement only (filters GPS jitter)
    total_m = 0.0
    top_mps = 0.0
    for i in range(1, len(points)):
        p1, p2 = points[i - 1], points[i]
        dt = p2.get("t", 0) - p1.get("t", 0)
        if dt <= 0 or dt > 600:
            continue
        step_m = _haversine_distance(p1["lat"], p1["lon"], p2["lat"], p2["lon"])
        implied_mps = step_m / dt
        if step_m > 3 and min_spd * 0.447 <= implied_mps <= max_spd * 0.447:
            total_m += step_m
            top_mps = max(top_mps, implied_mps)

    duration = max(1, int(end_t - start_t))
    distance_miles = update.distance_miles if update.distance_miles else round(total_m * 0.000621371, 2)
    # The path length along the foot network, when it fits: the fix-to-fix sum
    # cuts corners on sparse fixes and adds GPS jitter on dense ones.
    if not update.distance_miles:
        matched = await map_match.match(points, OSRM_FOOT_URL, profile="foot")
        if matched and matched.get("matched") and matched.get("confidence", 0) >= MIN_WORKOUT_MATCH_CONFIDENCE:
            distance_miles = round(matched["distance_m"] * 0.000621371, 2)
            workout["distance_source"] = "foot_network"

    # Steps: hardware pedometer wins; otherwise GPS stride-model estimate for foot activities
    steps: int | None = None
    steps_source: str | None = None
    if update.steps is not None and update.steps > 0:
        steps = int(update.steps)
        steps_source = "pedometer"
    elif activity in ("walking", "running") and points:
        estimated = _estimate_steps_from_gps(activity, points)
        if estimated is not None:
            steps = estimated
            steps_source = "gps_estimate"

    workout.update({
        "end_time": end_t,
        "duration_seconds": duration,
        "distance_miles": distance_miles,
        "top_speed_mph": round(top_mps * 2.23694, 1),
        "avg_speed_mph": round(distance_miles / (duration / 3600.0), 1) if duration >= 60 else 0.0,
        "steps": steps,
        "steps_source": steps_source,
        "status": "completed",
        "updated_at": end_t,
    })
    if update.notes:
        workout["notes"] = update.notes

    await r.set(f"geo:workout:{workout['id']}", json.dumps(workout))
    await r.zadd(f"geo:workouts:user:{user}", {workout["id"]: start_t})
    await r.zadd("geo:workouts:all", {workout["id"]: start_t})
    await r.delete(f"geo:active_workout:{user}")
    log.info(f"[Geo] Completed {activity} workout {workout['id']}: {distance_miles} mi in {duration}s")
    return {"status": "ok", "workout": workout}


class ImportedWorkoutIn(BaseModel):
    external_id: str = Field(min_length=1, max_length=128)
    activity_type: str
    start_time: float
    end_time: float
    distance_meters: float | None = None
    title: str | None = Field(default=None, max_length=200)
    origin: str | None = Field(default=None, max_length=200)


class WorkoutImportPayload(BaseModel):
    source: str
    workouts: list[ImportedWorkoutIn] = Field(min_length=1, max_length=200)


@app.post("/workouts/import")
async def import_workouts(
    body: WorkoutImportPayload,
    x_user_id: str | None = Header(None, alias="X-User-Id"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Workouts recorded elsewhere (Health Connect), idempotent per external_id.

    See ``workout_import``: unsupported types are refused with a reason, a
    session that repeats a workout geo already has from another source is
    skipped, and steps are never set (the pedometer counts them per day).
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    user = (x_user_id or "").split(".")[-1].lower()
    if not user:
        raise HTTPException(status_code=400, detail="X-User-Id header required")
    source = body.source.strip().lower()
    if not workout_import.SOURCE_RE.match(source) or source in {"manual", "auto"}:
        raise HTTPException(status_code=422, detail="source must be a device or app name")

    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    existing = await _list_recent_workouts(r, user)
    now = time.time()
    imported: list[dict] = []
    duplicates = 0
    skipped: list[dict] = []
    for item in body.workouts:
        wid = workout_import.workout_id(user, source, item.external_id)
        if await r.get(f"geo:workout:{wid}"):
            duplicates += 1
            continue
        workout, reason = workout_import.build(
            item.model_dump(), user=user, source=source, allowed_types=WORKOUT_TYPES, now=now
        )
        if workout is None:
            skipped.append({"external_id": item.external_id, "reason": reason})
            continue
        same = workout_import.duplicate_of(workout["start_time"], workout["end_time"], source, existing)
        if same is not None:
            skipped.append({"external_id": item.external_id, "reason": "overlaps", "workout_id": same.get("id")})
            continue
        await r.set(f"geo:workout:{wid}", json.dumps(workout))
        await r.zadd(f"geo:workouts:user:{user}", {wid: workout["start_time"]})
        await r.zadd("geo:workouts:all", {wid: workout["start_time"]})
        existing.append(workout)
        imported.append(workout)
    if imported:
        log.info(f"[Geo] Imported {len(imported)} {source} workout(s) for {user}")
    return {"imported": len(imported), "duplicates": duplicates, "skipped": skipped, "workouts": imported}


@app.post("/workouts/{workout_id}/dismiss")
async def dismiss_workout(
    workout_id: str,
    x_user_id: str | None = Header(None, alias="X-User-Id"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Hide an automatically detected workout the person says they did not do."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    user = (x_user_id or "").split(".")[-1].lower()
    if not user:
        raise HTTPException(status_code=400, detail="X-User-Id header required")

    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    raw = await r.get(f"geo:workout:{workout_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="Workout not found")
    try:
        workout = json.loads(raw)
    except ValueError:
        raise HTTPException(status_code=500, detail="Workout is unreadable") from None
    if workout.get("user_id") != user:
        raise HTTPException(status_code=403, detail="You can only dismiss your own workout")
    if not workout.get("auto_detected"):
        raise HTTPException(status_code=400, detail="Only automatically detected workouts can be dismissed")

    start_t = float(workout.get("start_time") or 0)
    dismissed_key = f"{AUTO_WORKOUT_DISMISSED_KEY}:{user}"
    await r.zadd(dismissed_key, {str(start_t): start_t})
    await r.zremrangebyscore(dismissed_key, 0, time.time() - 30 * 86400)
    await r.zrem(f"geo:workouts:user:{user}", workout_id)
    await r.zrem("geo:workouts:all", workout_id)
    await r.delete(f"geo:workout:{workout_id}")
    log.info(f"[Geo] Dismissed auto workout {workout_id} for {user}")
    return {"status": "dismissed", "id": workout_id}


@app.get("/workouts/{workout_id}/route")
async def get_workout_route(workout_id: str, viewer: str | None = None, is_admin: str | None = None):
    """GPS breadcrumb route for a completed workout (for map rendering)."""
    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")
    raw = await r.get(f"geo:workout:{workout_id}")
    if not raw:
        raise HTTPException(status_code=404, detail="Workout not found")
    workout = json.loads(raw)

    user = workout.get("user_id", "")
    await _require_may_view(viewer, user, is_admin)  # same consent as their location
    start_t = float(workout.get("start_time", 0)) - 30
    end_t = float(workout.get("end_time") or time.time()) + 30

    points = []
    for key in (f"geo:history:{user}", f"geo:history:{user.split('.')[-1]}"):
        try:
            raw_points = await r.zrangebyscore(key, start_t, end_t)
            if raw_points:
                for p_str in raw_points:
                    with contextlib.suppress(Exception):
                        points.append(json.loads(p_str))
                if points:
                    break
        except Exception as e:
            log.warning(f"[Geo] Workout route read failed for {workout_id}: {e}")

    points.sort(key=lambda x: x.get("t", 0))

    # Along paths, trails and sidewalks when the foot network fits the trail
    # (OSRM_FOOT_URL); the raw fixes otherwise.
    matched = await map_match.match(points, OSRM_FOOT_URL, profile="foot")
    if matched and matched.get("matched") and matched.get("confidence", 0) >= MIN_WORKOUT_MATCH_CONFIDENCE:
        coords = matched["coordinates"]
        t0 = float(points[0].get("t", workout.get("start_time", 0)))
        t1 = float(points[-1].get("t", t0))
        span = (t1 - t0) / max(1, len(coords) - 1)
        return {
            "workout_id": workout_id,
            "activity_type": workout.get("activity_type"),
            "distance_miles": workout.get("distance_miles"),
            "snapped": True,
            "matched_distance_miles": round(matched["distance_m"] * 0.000621371, 2),
            "points": [{"t": t0 + i * span, "lat": lat, "lon": lon, "spd": 0} for i, (lat, lon) in enumerate(coords)],
        }

    if len(points) > 500:
        step = math.ceil(len(points) / 500)
        points = points[::step]

    return {
        "workout_id": workout_id,
        "activity_type": workout.get("activity_type"),
        "distance_miles": workout.get("distance_miles"),
        "snapped": False,
        "points": [
            {"t": p.get("t"), "lat": p.get("lat"), "lon": p.get("lon"), "spd": p.get("spd", 0)}
            for p in points
        ],
    }


# ---------------------------------------------------------------------------
# Activity Trends (LLM analysis of steps + workouts + trips)
# ---------------------------------------------------------------------------

TRENDS_CACHE_TTL = 3600  # 1 hour
TRENDS_FAILURE_CACHE_TTL = 120  # retry analysis quickly after a failure
TRENDS_ANALYSIS_LOCK_TTL = 300  # only one generation per user/window at a time
TRENDS_LLM_TIMEOUT = 300.0  # cold model load + RAG context can exceed 2 minutes


async def _llm_trends_analysis(prompt: str, user: str) -> str | None:
    """Ask the LLM gateway to analyze activity data. Uses rag_user identity
    resolution (same path OpenWebUI clients take). Returns None on any failure
    so trends degrade gracefully to raw stats."""
    try:
        from services.config import GATEWAY_INTERNAL_URL
        from services.gateway.llm_providers import strip_thinking_blocks
        gateway_url = GATEWAY_INTERNAL_URL or "http://gateway:11435"
        body = {
            "model": "assistant",
            "messages": [{"role": "user", "content": prompt}],
            "rag_user": user,
            "grounded": True,
            # A trends insight is a system AI assist: it can wait behind people
            # and benchmark work instead of failing while the slots are full.
            "background": True,
            "queue_timeout": 180.0,
            # Reasoning models blend their trace into `content` unless the
            # caller opts out; that put the model's thinking straight into the
            # Wander AI Insight card. We want the conclusion only.
            "think": False,
            "enable_thinking": False,
        }
        async with get_client_insecure() as client, client.post(
            f"{gateway_url.rstrip('/')}/v1/chat/completions",
            json=body,
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=TRENDS_LLM_TIMEOUT),
        ) as resp:
            if resp.status != 200:
                log.warning(f"[Geo] LLM trends gateway status {resp.status}")
                return None
            data = await resp.json()
            choices = data.get("choices") or []
            if not choices:
                # Non-OpenAI response shape (gateway native format)
                content = data.get("response") or data.get("answer") or data.get("message")
                if isinstance(content, dict):
                    content = content.get("content")
                if not isinstance(content, str) or not content.strip():
                    return None
                return strip_thinking_blocks(content) or None
            msg = choices[0].get("message", {})
            # Never surface chain-of-thought as the insight itself.
            raw = msg.get("content") or ""
            if not isinstance(raw, str) or not raw.strip():
                return None
            return strip_thinking_blocks(raw) or None
    except Exception as e:
        log.warning(f"[Geo] LLM trends analysis failed: {e}")
        return None


def _build_trends_context(user: str, days: int, daily_steps: dict, workouts: list[dict], trips: list[dict]) -> str:
    import statistics
    lines = [f"Family member: {user.title()}", f"Analysis window: last {days} days", ""]

    if daily_steps:
        values = list(daily_steps.values())
        avg = int(statistics.mean(values))
        lines.append("Daily steps (hardware pedometer, by date):")
        for d, v in daily_steps.items():
            marker = " <- today" if d == datetime.now(ZoneInfo(APP_TIMEZONE)).strftime("%Y-%m-%d") else ""
            lines.append(f"  {d}: {v:,}{marker}")
        best_day = max(daily_steps, key=daily_steps.get)
        lines.append(f"  Average: {avg:,}/day | Best: {best_day} ({max(values):,})")
    else:
        lines.append("Daily steps: no pedometer data available yet.")
    lines.append("")

    if workouts:
        lines.append(f"Recorded workouts ({len(workouts)} in window):")
        for w in workouts[:15]:
            label = WORKOUT_TYPES.get(w.get("activity_type"), {}).get("label", w.get("activity_type", "activity"))
            dist = w.get("distance_miles") or 0
            dur_min = int((w.get("duration_seconds") or 0) / 60)
            steps_txt = f", {w['steps']:,} steps" if w.get("steps") else ""
            when = datetime.fromtimestamp(w.get("start_time", 0), ZoneInfo(APP_TIMEZONE)).strftime("%b %d")
            lines.append(f"  {when}: {label}, {dist} mi, {dur_min} min{steps_txt}")
    else:
        lines.append("Recorded workouts: none in this window.")
    lines.append("")

    if trips:
        total_drive = sum(t.get("distance_miles") or 0 for t in trips)
        lines.append(f"Driving trips ({len(trips)} in window, {total_drive:.0f} total miles).")

    lines.append("")
    if daily_steps:
        lines.append(
            "Analyze this family member's activity. In 3-5 sentences: note the trend in daily steps "
            "(rising/falling/steady, vs the common 10,000-step goal), highlight notable workouts, and give "
            "one specific, encouraging, actionable suggestion. Be warm and concrete: no generic advice, "
            "no bullet points, no headings. Reference actual numbers from the data. Use ONLY the numbers "
            "provided above; never invent or assume values."
        )
    else:
        lines.append(
            "This family member has no pedometer or workout data recorded yet. In 2-3 sentences, "
            "acknowledge that activity tracking hasn't started and encourage them to open the app "
            "on their phone or tablet to begin syncing steps and recording their first workout. Do NOT invent "
            "any statistics, because no data exists yet."
        )
    return "\n".join(lines)


async def _collect_activity_stats(r, clean: str, days: int) -> dict:
    """Gather raw activity stats for a window. No LLM call happens here."""
    tz = ZoneInfo(APP_TIMEZONE)
    today = datetime.now(tz).strftime("%Y-%m-%d")
    daily_steps = await _get_daily_steps(r, clean, days)

    # Workouts in window
    since = time.time() - days * 86400
    workout_ids = await r.zrevrangebyscore(f"geo:workouts:user:{clean}", "+inf", since) if hasattr(r, "zrevrangebyscore") else await r.zrevrange(f"geo:workouts:user:{clean}", 0, 99)
    workouts = []
    for wid in workout_ids:
        raw = await r.get(f"geo:workout:{wid}")
        if raw:
            try:
                w = json.loads(raw)
                if float(w.get("start_time", 0)) >= since:
                    workouts.append(w)
            except Exception:
                pass
    workouts.sort(key=lambda w: w.get("start_time", 0), reverse=True)

    # Trips in window (driving context for contrast)
    trips = []
    trip_ids = await r.zrevrange(f"geo:trips:user:{clean}", 0, 199)
    for tid in trip_ids:
        raw = await r.get(f"geo:trip:{tid}")
        if raw:
            try:
                t = json.loads(raw)
                if float(t.get("start_time", 0)) >= since and t.get("activity_type", "driving") == "driving":
                    trips.append(t)
            except Exception:
                pass

    steps_sum = sum(daily_steps.values())
    step_days = len(daily_steps)
    workout_distance = round(sum(w.get("distance_miles") or 0 for w in workouts), 2)
    drive_distance = round(sum(t.get("distance_miles") or 0 for t in trips), 1)

    return {
        "user_id": clean,
        "days": days,
        "window_start": (datetime.now(tz) - timedelta(days=days - 1)).strftime("%Y-%m-%d"),
        "daily_steps": daily_steps,
        "steps_today": daily_steps.get(today) if daily_steps.get(today, 0) > 0 else None,
        "steps_average": int(steps_sum / step_days) if step_days else None,
        "steps_total": steps_sum,
        "workout_count": len(workouts),
        "workout_distance_miles": workout_distance,
        "drive_distance_miles": drive_distance,
        "recent_workouts": [
            {
                "id": w.get("id"),
                "activity_type": w.get("activity_type"),
                "label": WORKOUT_TYPES.get(w.get("activity_type"), {}).get("label", w.get("activity_type")),
                "start_time": w.get("start_time"),
                "duration_seconds": w.get("duration_seconds"),
                "distance_miles": w.get("distance_miles"),
                "steps": w.get("steps"),
                "steps_source": w.get("steps_source"),
            }
            for w in workouts[:10]
        ],
        "_workouts": workouts,
        "_trips": trips,
    }


# Opt-in activity sharing (private by default)

ACTIVITY_WINDOWS = {"today": 1, "week": 7, "month": 30, "all": 365}


_activity_sharing_cache: dict = {"at": 0.0, "data": None}
ACTIVITY_SHARING_CACHE_TTL_S = 30.0


async def _fetch_activity_sharing() -> dict:
    """Read every user's sharing preference from Identity (internal).

    Failure returns an empty set; the safe default is "nobody shares".
    Successful reads are cached for a few seconds so a page that checks
    several people does not pay an Identity round trip per person.
    """
    now = time.monotonic()
    if _activity_sharing_cache["at"] > now:
        return _activity_sharing_cache["data"]
    data = None
    try:
        async with get_client_insecure() as client, client.get(
            f"{IDENTITY_SVC_URL.rstrip('/')}/api/internal/activity-sharing",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=5.0),
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
    except Exception as e:
        log.warning(f"[Geo] Activity sharing lookup failed: {e}")
    if data is None:
        return {"users": []}
    _activity_sharing_cache["at"] = now + ACTIVITY_SHARING_CACHE_TTL_S
    _activity_sharing_cache["data"] = data
    return data


async def _is_paused(target: str) -> bool:
    """Whether ``target`` has paused location sharing (Identity's feed says)."""
    for entry in (await _fetch_activity_sharing()).get("users", []):
        if str(entry.get("username", "")).strip().lower() == target:
            return bool(entry.get("paused"))
    return False


def _find_sharing_entry(sharing: dict, target: str) -> dict | None:
    for entry in sharing.get("users", []):
        if str(entry.get("username", "")).strip().lower() == target:
            return entry
    return None


def _viewer_may_see_entry(viewer: str, target: str, entry: dict | None) -> bool:
    if not viewer:
        return False
    if viewer == target:
        return True
    if entry is None:
        return False
    if not entry.get("enabled") or entry.get("paused"):
        return False
    if entry.get("audience") == "circle":
        return True
    allowed = [str(u).strip().lower() for u in entry.get("user_ids", [])]
    return viewer in allowed


def _visible_targets(viewer: str, targets, sharing: dict) -> list[str]:
    """One-pass visibility check for many targets (sharing indexed once)."""
    if not viewer:
        return []
    sharing = sharing or {"users": []}
    index = {}
    for entry in sharing.get("users", []):
        name = str(entry.get("username", "")).strip().lower()
        if name:
            index[name] = entry
    return [t for t in targets if t == viewer or _viewer_may_see_entry(viewer, t, index.get(t))]


async def _viewer_may_see(viewer: str, target: str, sharing: dict | None = None) -> bool:
    """True when `viewer` is allowed to read `target`'s activity.

    Owners always see their own data. Everyone else requires the target to
    have opted in and the viewer to be inside the chosen audience. `sharing`
    lets a caller checking several targets fetch the preferences once.
    """
    if not viewer:
        return False
    if viewer == target:
        return True
    if sharing is None:
        sharing = await _fetch_activity_sharing()
    for entry in sharing.get("users", []):
        if str(entry.get("username", "")).strip().lower() != target:
            continue
        if not entry.get("enabled") or entry.get("paused"):
            return False
        if entry.get("audience") == "circle":
            return True
        allowed = [str(u).strip().lower() for u in entry.get("user_ids", [])]
        return viewer in allowed
    return False


def _is_privileged_viewer(viewer: str | None, is_admin: str | bool | None) -> bool:
    """True when the request may bypass per-user opt-in filtering.

    Two cases, both already proven trusted upstream:

    * an admin -- the family-circle admin view is a deliberate feature;
    * **no viewer at all** -- ``require_internal_secret_middleware`` rejects
      every request without the internal secret, and the gateway 401s before it
      forwards, so a missing viewer can only be another service calling geo
      directly.

    Anything else is an ordinary user and is filtered by their own opt-in.
    """
    if str(is_admin or "").strip().lower() in {"1", "true", "yes"}:
        return True
    return not (viewer or "").split(".")[-1].strip()


async def _require_may_view(
    viewer: str | None,
    target: str | None,
    is_admin: str | bool | None = None,
) -> str:
    """Authorize a read of `target`'s data on behalf of `viewer`.

    Returns the normalized target username, or raises 404. The single consent
    authority is ``_viewer_may_see``; this adds only the admin carve-out and
    the HTTP shape, so the policy still exists in exactly one place.

    * 404 (not 403) on refusal, so a probe cannot distinguish "no such user"
      from "not shared with you".

    Admins may read anyone's data: the admin view of the family circle is a
    deliberate feature, so it is an explicit carve-out rather than an accident
    of who happens to be a member of the audience.

    An **absent** ``viewer`` is treated as a trusted internal caller and allowed.
    That is safe because ``require_internal_secret_middleware`` rejects every
    request that does not carry the internal secret, and the gateway always
    populates ``viewer`` (it 401s first). So a missing viewer can only mean
    another service talking to geo directly -- not an unauthenticated caller.
    """
    clean_target = (target or "").split(".")[-1].strip().lower()
    clean_viewer = (viewer or "").split(".")[-1].strip().lower()
    if _is_privileged_viewer(viewer, is_admin):
        # An adult who paused location sharing is hidden from admins too
        # (a service with no viewer still reads it, e.g. for an SOS).
        if clean_viewer and clean_viewer != clean_target and await _is_paused(clean_target):
            raise HTTPException(status_code=404, detail="location sharing is paused")
        return clean_target
    if not clean_target:
        raise HTTPException(status_code=400, detail="user_id is required")
    if not await _viewer_may_see(clean_viewer, clean_target):
        raise HTTPException(status_code=404, detail="activity not shared")
    return clean_target


async def _activity_points(r, clean: str) -> tuple[int, int]:
    """(points, achievements_earned) from the ledger: exact, not estimated."""
    definitions = achievements.load_definitions()
    ledger = await achievements.load_points_ledger(r, clean)
    return achievements.total_points(ledger, definitions), len(ledger)


def _shared_scopes(stats: dict, scopes: list[str], points: int, earned: int) -> dict:
    """Project a stats dict down to the scopes a user agreed to share."""
    item: dict = {}
    if "totals" in scopes:
        item.update(
            steps_total=stats["steps_total"],
            steps_average=stats["steps_average"],
            steps_today=stats["steps_today"],
            workout_distance_miles=stats["workout_distance_miles"],
            drive_distance_miles=stats["drive_distance_miles"],
        )
    if "workouts" in scopes:
        item.update(
            workout_count=stats["workout_count"],
            recent_workouts=stats["recent_workouts"],
        )
    if "achievements" in scopes:
        item.update(points=points, achievements_earned=earned)
    return item


@app.get("/activity/summary")
async def get_activity_summary(
    user_id: str | None = None,
    window: str = Query("week"),
    viewer: str | None = None,
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Running totals for one user over a window. Cross-user reads require opt-in."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    clean = (user_id or "").split(".")[-1].lower()
    if not clean:
        raise HTTPException(status_code=400, detail="user_id is required")
    if window not in ACTIVITY_WINDOWS:
        raise HTTPException(status_code=422, detail=f"window must be one of {sorted(ACTIVITY_WINDOWS)}")
    viewer_clean = (viewer or "").split(".")[-1].lower()
    if not await _viewer_may_see(viewer_clean, clean):
        raise HTTPException(status_code=404, detail="activity not shared")

    r = await get_redis()
    days = ACTIVITY_WINDOWS[window]
    stats = await _collect_activity_stats(r, clean, days)
    points, earned = await _activity_points(r, clean)
    return {
        "status": "SUCCESS",
        "user_id": clean,
        "window": window,
        "days": days,
        "steps_total": stats["steps_total"],
        "steps_average": stats["steps_average"],
        "steps_today": stats["steps_today"],
        "workout_count": stats["workout_count"],
        "workout_distance_miles": stats["workout_distance_miles"],
        "drive_distance_miles": stats["drive_distance_miles"],
        "points": points,
        "achievements_earned": earned,
    }


@app.get("/activity/feed")
async def get_activity_feed(
    viewer: str | None = None,
    window: str = Query("week"),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Opt-in activity of others the viewer may see. Never errors when empty."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    clean = (viewer or "").split(".")[-1].lower()
    if not clean:
        raise HTTPException(status_code=400, detail="viewer is required")
    if window not in ACTIVITY_WINDOWS:
        raise HTTPException(status_code=422, detail=f"window must be one of {sorted(ACTIVITY_WINDOWS)}")

    r = await get_redis()
    days = ACTIVITY_WINDOWS[window]
    sharing = await _fetch_activity_sharing()
    entries = []
    for entry in sharing.get("users", []):
        target = str(entry.get("username", "")).strip().lower()
        if not target or target == clean or not entry.get("enabled"):
            continue
        if entry.get("audience") != "circle":
            allowed = [str(u).strip().lower() for u in entry.get("user_ids", [])]
            if clean not in allowed:
                continue
        scopes = entry.get("share") or ["totals"]
        stats = await _collect_activity_stats(r, target, days)
        points, earned = await _activity_points(r, target)
        entries.append(
            {"username": target, "window": window, **_shared_scopes(stats, scopes, points, earned)}
        )
    return {"status": "SUCCESS", "viewer": clean, "window": window, "users": entries}


@app.get("/trends/activity")
async def get_activity_trends(
    user_id: str | None = None,
    days: int = Query(7, ge=1, le=30),
    refresh: bool = Query(False),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Real activity data for one family member: steps, workouts, driving.

    Read-only: this endpoint never calls the LLM. A previously generated
    analysis is attached when one is already cached, but generating a new
    narrative is an explicit action (``POST /trends/activity/analyze``) so a
    page load can never spend model time.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    clean = await _require_may_view(viewer, user_id, is_admin)

    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    cache_key = f"geo:trends:{clean}:{days}"
    if not refresh:
        cached = await r.get(cache_key)
        if cached:
            try:
                return json.loads(cached)
            except Exception:
                pass

    stats = await _collect_activity_stats(r, clean, days)
    result = {
        **{k: v for k, v in stats.items() if not k.startswith("_")},
        "analysis": None,
        "analysis_available": False,
        "generated_at": time.time(),
    }

    # Keep any previously generated analysis visible without regenerating one.
    try:
        analysis_cache = await r.get(f"geo:trends_analysis:{clean}:{days}")
        if analysis_cache:
            payload = json.loads(analysis_cache)
            result["analysis"] = payload.get("analysis")
            result["analysis_available"] = payload.get("analysis") is not None
            result["analysis_generated_at"] = payload.get("generated_at")
    except Exception as e:
        log.warning(f"[Geo] Trends analysis cache read failed: {e}")

    return result


@app.post("/trends/activity/analyze")
async def analyze_activity_trends(
    user_id: str | None = None,
    days: int = Query(7, ge=1, le=30),
    refresh: bool = Query(False),
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
    viewer: str | None = None,
    is_admin: str | None = None,
):
    """Explicitly generate (or re-generate) the LLM activity narrative.

    Guarded by a per-user lock so concurrent callers share one generation
    instead of stampeding the model.
    """
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    clean = await _require_may_view(viewer, user_id, is_admin)

    r = await get_redis()
    if not r:
        raise HTTPException(status_code=503, detail="Redis unavailable")

    analysis_cache_key = f"geo:trends_analysis:{clean}:{days}"
    if not refresh:
        cached = await r.get(analysis_cache_key)
        if cached:
            try:
                return json.loads(cached)
            except Exception:
                pass

    lock_key = f"geo:trends_analysis:lock:{clean}:{days}"
    lock_acquired = False
    try:
        lock_acquired = bool(await r.set(lock_key, "1", nx=True, ex=TRENDS_ANALYSIS_LOCK_TTL))
        if not lock_acquired:
            # Another caller is already generating; return what we have.
            cached = await r.get(analysis_cache_key)
            if cached:
                try:
                    return json.loads(cached)
                except Exception:
                    pass
            raise HTTPException(status_code=409, detail="Analysis already in progress")

        stats = await _collect_activity_stats(r, clean, days)
        workouts = stats.pop("_workouts", [])
        trips = stats.pop("_trips", [])
        prompt = _build_trends_context(clean, days, stats.get("daily_steps", {}), workouts, trips)
        analysis = await _llm_trends_analysis(prompt, clean)
        result = {
            **{k: v for k, v in stats.items() if not k.startswith("_")},
            "analysis": analysis,
            "analysis_available": analysis is not None,
            "generated_at": time.time(),
        }
        try:
            await r.set(
                analysis_cache_key,
                json.dumps(result),
                ex=TRENDS_CACHE_TTL if analysis is not None else TRENDS_FAILURE_CACHE_TTL,
            )
        except Exception as e:
            log.warning(f"[Geo] Trends analysis cache write failed: {e}")
        return result
    finally:
        if lock_acquired:
            with contextlib.suppress(Exception):
                await r.delete(lock_key)


# ---------------------------------------------------------------------------
# Fuel Price Lookup & Vehicle MPG Lookup
# ---------------------------------------------------------------------------

_US_STATE_MAP = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
    "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC",
    "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC",
}

_ABBR_TO_NAME = {v: k.title() for k, v in _US_STATE_MAP.items()}
_FUEL_PRICE_CACHE_TTL = 43200   # 12 hours
_VEHICLE_CACHE_TTL = 86400      # 24 hours
_FUELECONOMY_BASE = "https://www.fueleconomy.gov/ws/rest"


async def _nominatim_resolve(location: str) -> dict:
    """Resolve a location string to city + state via Nominatim."""
    location = location.strip()
    if re.match(r"^\d{5}$", location):
        data = await _nominatim("search", {"postalcode": location, "country": "us"}, allow_public=True)
    elif re.match(r"^-?\d+(\.\d+)?\s*,\s*-?\d+(\.\d+)?$", location):
        lat, lon = [p.strip() for p in location.split(",")]
        data = await _nominatim("reverse", {"lat": lat, "lon": lon})
    else:
        data = await _nominatim("search", {"q": location, "countrycodes": "us"}, allow_public=True)

    if isinstance(data, list):
        if not data:
            return {}
        data = data[0]

    display_name = data.get("display_name", "")
    parts = [p.strip() for p in display_name.split(",")]

    state_code = None
    for p in parts:
        pl = p.lower()
        if pl in _US_STATE_MAP:
            state_code = _US_STATE_MAP[pl]
            break
        if len(p) == 2 and p.upper() in _ABBR_TO_NAME:
            state_code = p.upper()
            break

    # The household Nominatim has no state boundary data, so its display
    # names never name the state ("Tempe, Maricopa County, 85281, United
    # States"). First take a state the caller already typed (the "AZ" in
    # "Tempe, AZ"), then the USPS 3-digit prefix of the first ZIP around.
    if not state_code:
        tail = location.split(",")[-1].strip()
        code = tail.upper()
        # "Tempe, AZ" ends in the code, "Mesa, Arizona" in the state name.
        state_code = code if len(tail) == 2 and code in _ABBR_TO_NAME else _US_STATE_MAP.get(tail.lower())
    if not state_code:
        zip5 = next((p for p in parts if re.match(r"^\d{5}$", p)), None)
        if zip5 is None and re.match(r"^\d{5}$", location):
            zip5 = location
        if zip5:
            state_code = zip_state.state_for_zip(zip5)

    # The town sits just before its county in a US display name ("Tempe,
    # Maricopa County, ..."); scanning forward from the start picks the
    # street or venue in front of the town, so walk back from the county
    # (or from the end when the county is missing) past the ZIP, state and
    # country parts.
    city = None
    county_at = next((i for i, p in enumerate(parts) if "county" in p.lower()), len(parts))
    for p in reversed(parts[:county_at]):
        if (not re.match(r"^\d+$", p) and "county" not in p.lower()
                and p.lower() not in _US_STATE_MAP
                and not (len(p) == 2 and p.upper() in _ABBR_TO_NAME)
                and p != "United States"):
            city = p
            break

    return {"display_name": display_name, "city": city, "state_code": state_code}


def _clean_price(val: str) -> float | None:
    cleaned = re.sub(r"[^\d.]", "", val)
    return float(cleaned) if cleaned else None


async def _fetch_aaa_prices(state_code: str) -> dict:
    """Scrape AAA state page for state + metro fuel price averages."""
    url = f"https://gasprices.aaa.com/?state={state_code}"
    client = get_client_insecure()
    async with client.get(
        url,
        headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"},
        timeout=aiohttp.ClientTimeout(total=10),
    ) as resp:
        html = await resp.text()

    # State-level: first table
    state_prices: dict = {}
    tables = re.findall(r"<table[^>]*>(.*?)</table>", html, re.DOTALL)
    if tables:
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", tables[0], re.DOTALL)
        for r in rows:
            cols = [re.sub(r"<[^>]+>", "", c).strip()
                    for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.DOTALL)]
            if cols and "Current Avg." in cols[0] and len(cols) >= 5:
                state_prices = {
                    "regular": _clean_price(cols[1]),
                    "midgrade": _clean_price(cols[2]),
                    "premium": _clean_price(cols[3]),
                    "diesel": _clean_price(cols[4]),
                }
                break

    # Metro-level
    metros: dict[str, dict] = {}
    # Match <h3>Metro Name</h3> ... <table>...</table>  (skipping "highest recorded")
    h3_pattern = re.compile(
        r"<h3[^>]*>(.*?)</h3>.*?<table[^>]*>(.*?)</table>", re.DOTALL
    )
    for m in h3_pattern.finditer(html):
        metro_name = re.sub(r"<[^>]+>", "", m.group(1)).strip()
        if not metro_name or "highest" in metro_name.lower():
            continue
        tbl = m.group(2)
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", tbl, re.DOTALL)
        for r in rows:
            cols = [re.sub(r"<[^>]+>", "", c).strip()
                    for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", r, re.DOTALL)]
            if cols and "Current Avg." in cols[0] and len(cols) >= 5:
                metros[metro_name] = {
                    "regular": _clean_price(cols[1]),
                    "midgrade": _clean_price(cols[2]),
                    "premium": _clean_price(cols[3]),
                    "diesel": _clean_price(cols[4]),
                }
                break

    return {"state_prices": state_prices, "metros": metros}


async def _fuel_prices_for_location(location: str, *, use_cache: bool = True) -> dict:
    """Resolve a location and return AAA state/metro prices.

    ``use_cache=False`` is for the daily vehicle refresh: it must ask AAA
    once a day even when a browser looked up the same ZIP hours earlier.
    """
    location = location.strip()
    cache_key = f"geo:fuel_prices:{location.lower()}"
    r = await get_redis()

    if use_cache and r:
        try:
            cached = await r.get(cache_key)
            if cached:
                return json.loads(cached)
        except Exception:
            pass

    # 1. Resolve location
    try:
        loc = await _nominatim_resolve(location)
    except Exception as exc:
        log.warning(f"[fuel-prices] Nominatim resolve failed for '{location}': {exc}")
        raise HTTPException(status_code=400, detail=f"Could not resolve location: {location}") from exc

    state_code = loc.get("state_code")
    city = loc.get("city")
    if not state_code:
        raise HTTPException(status_code=400, detail=f"Could not determine US state for: {location}")

    # 2. Fetch AAA prices
    try:
        aaa = await _fetch_aaa_prices(state_code)
    except Exception as exc:
        log.warning(f"[fuel-prices] AAA fetch failed for {state_code}: {exc}")
        raise HTTPException(status_code=502, detail="Unable to fetch fuel prices from upstream source") from exc

    # 3. Match metro
    matched_prices = aaa.get("state_prices", {})
    source_label = f"{_ABBR_TO_NAME.get(state_code, state_code)} state average"

    if city:
        city_lower = city.lower()
        for metro_name, metro_prices in aaa.get("metros", {}).items():
            metro_lower = metro_name.lower()
            if city_lower in metro_lower or metro_lower.split("-")[0].strip() in city_lower:
                matched_prices = metro_prices
                source_label = f"{metro_name} metro daily average"
                break

    result = {
        "location": loc.get("display_name", location),
        "source": source_label,
        "prices": matched_prices,
    }

    if use_cache and r:
        with contextlib.suppress(Exception):
            await r.set(cache_key, json.dumps(result), ex=_FUEL_PRICE_CACHE_TTL)

    return result


@app.get("/fuel-prices")
async def get_fuel_prices(location: str = Query(..., min_length=1)):
    """Look up current fuel prices by ZIP code, city/state, or lat,lon."""
    return await _fuel_prices_for_location(location)


_FUEL_PRICE_DAILY_KEY = "geo:fuel_prices:daily"
_FUEL_PRICE_CHECK_S = 3600


def _vehicle_fuel_key(fuel_type: str | None) -> str | None:
    """AAA only publishes gasoline grades and diesel; electric is skipped."""
    kind = (fuel_type or "gasoline").lower()
    if "electric" in kind:
        return None
    if "diesel" in kind:
        return "diesel"
    return "regular"


async def _household_has_diesel() -> bool:
    """True when any household vehicle burns diesel (AAA sells it per area)."""
    try:
        r = await get_redis()
        if r is None:
            return False
        return any(_vehicle_fuel_key(v.get("fuel_type")) == "diesel" for v in await _all_vehicles(r))
    except Exception:
        return False


async def _home_fuel_location() -> str:
    """Home zone coordinates, used when a vehicle has no saved ZIP."""
    try:
        zones = await _zones_cached()
        home = next((z for z in zones if z.get("entity_id") == "zone.home"), None)
        if home:
            return f"{home['latitude']},{home['longitude']}"
    except Exception as exc:
        log.debug(f"[fuel-prices] Home zone unavailable: {exc}")
    return ""


async def _refresh_fuel_prices(r=None, *, now=None, force: bool = False) -> dict:
    """Refresh every vehicle's cost_per_gallon from AAA once per day.

    A vehicle with ``fuel_price_location`` (ZIP or city) refreshes from that
    place; otherwise it uses the home zone. A failed upstream lookup leaves
    the existing price untouched rather than replacing it with a guess.
    """
    r = r or await get_redis()
    stamp = (now or datetime.now()).date().isoformat()
    if not r:
        return {"date": stamp, "updated": 0, "skipped": 0, "errors": ["Redis unavailable"]}

    if not force:
        try:
            if await r.get(_FUEL_PRICE_DAILY_KEY) == stamp:
                return {"date": stamp, "updated": 0, "skipped": 0, "errors": [], "already_ran": True}
        except Exception:
            pass

    try:
        raw_vehicles = await r.hgetall("geo:vehicles")
    except Exception as exc:
        return {"date": stamp, "updated": 0, "skipped": 0, "errors": [str(exc)]}

    if not raw_vehicles:
        with contextlib.suppress(Exception):
            await r.set(_FUEL_PRICE_DAILY_KEY, stamp)
        return {"date": stamp, "updated": 0, "skipped": 0, "errors": []}

    home_location = ""
    lookups: dict[str, dict] = {}
    updated = 0
    skipped = 0
    errors: list[str] = []

    for vehicle_id, raw in raw_vehicles.items():
        try:
            vehicle = json.loads(raw)
        except (TypeError, ValueError):
            skipped += 1
            continue
        price_key = _vehicle_fuel_key(vehicle.get("fuel_type"))
        if price_key is None:
            skipped += 1
            continue
        location = str(vehicle.get("fuel_price_location") or "").strip()
        if not location:
            if not home_location:
                home_location = await _home_fuel_location()
            location = home_location
        if not location:
            skipped += 1
            continue
        try:
            if location not in lookups:
                lookups[location] = await _fuel_prices_for_location(location, use_cache=False)
            result = lookups[location]
            price = (result.get("prices") or {}).get(price_key)
            if price is None:
                errors.append(f"{vehicle_id}: no {price_key} price")
                skipped += 1
                continue
            vehicle["cost_per_gallon"] = round(float(price), 2)
            vehicle["fuel_price_source"] = result.get("source") or ""
            vehicle["fuel_price_updated_at"] = (now or datetime.now()).isoformat(timespec="seconds")
            await r.hset("geo:vehicles", vehicle_id, json.dumps(vehicle))
            updated += 1
        except Exception as exc:
            errors.append(f"{vehicle_id}: {exc}")
            skipped += 1

    if updated:
        with contextlib.suppress(Exception):
            await r.set(_FUEL_PRICE_DAILY_KEY, stamp)
        log.info(f"[fuel-prices] Daily refresh updated {updated} vehicle(s), skipped {skipped}")

    return {"date": stamp, "updated": updated, "skipped": skipped, "errors": errors}


@app.post("/fuel-prices/refresh")
async def refresh_fuel_prices(
    x_internal_secret: str | None = Header(None, alias="X-Internal-Secret"),
):
    """Force the daily vehicle price refresh (service-to-service)."""
    if not _verify_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")
    return await _refresh_fuel_prices(force=True)


async def _fuel_price_sweeper() -> None:
    """Refresh vehicle gas prices once per day, checked hourly."""
    await asyncio.sleep(60)
    while True:
        try:
            await _refresh_fuel_prices()
        except Exception as exc:
            log.warning(f"[fuel-prices] Daily refresh failed: {exc}")
        await asyncio.sleep(_FUEL_PRICE_CHECK_S)


# ---------------------------------------------------------------------------
# FuelEconomy.gov vehicle lookup proxies
# ---------------------------------------------------------------------------

async def _fueleconomy_get(path: str, params: dict | None = None, cache_ttl: int = _VEHICLE_CACHE_TTL) -> dict:
    """Proxy a GET to FuelEconomy.gov with Redis caching."""
    query = ""
    if params:
        query = "?" + urllib.parse.urlencode(params)
    full_url = f"{_FUELECONOMY_BASE}{path}{query}"

    cache_key = f"geo:fueleconomy:{path}{query}"
    r = await get_redis()
    if r:
        try:
            cached = await r.get(cache_key)
            if cached:
                return json.loads(cached)
        except Exception:
            pass

    client = get_client_insecure()
    async with client.get(
        full_url,
        headers={"Accept": "application/json", "User-Agent": "SharedLLM/1.0"},
        timeout=aiohttp.ClientTimeout(total=8),
    ) as resp:
        if resp.status != 200:
            raise HTTPException(status_code=502, detail="FuelEconomy.gov lookup failed")
        data = await resp.json(content_type=None)

    if r and data:
        with contextlib.suppress(Exception):
            await r.set(cache_key, json.dumps(data), ex=cache_ttl)

    return data


@app.get("/vehicle-lookup/years")
async def vehicle_lookup_years():
    """Available model years from FuelEconomy.gov."""
    return await _fueleconomy_get("/vehicle/menu/year", cache_ttl=86400 * 7)


@app.get("/vehicle-lookup/makes")
async def vehicle_lookup_makes(year: int = Query(...)):
    """Makes available for a given model year."""
    return await _fueleconomy_get("/vehicle/menu/make", {"year": year}, cache_ttl=86400 * 7)


# ---------------------------------------------------------------------------
# Heavy-Duty & Diesel Truck Specifications Database (Class 2b/3, GVWR >= 8500 lbs)
# Real-world verified fuel economy averages for vehicles exempt from EPA testing
# ---------------------------------------------------------------------------

_HEAVY_DUTY_VEHICLES: dict[str, dict[str, list[dict]]] = {
    "Ford": {
        "F-250 Super Duty": [
            {
                "years": (2020, 2026),
                "option_id": "hd-ford-f250-67-diesel-gen3",
                "text": "6.7L Power Stroke V8 Turbo Diesel (10-spd Auto) - 15.0 MPG",
                "comb08": 15.0, "city08": 13.0, "highway08": 18.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.7", "trany": "Automatic 10-spd"
            },
            {
                "years": (2011, 2019),
                "option_id": "hd-ford-f250-67-diesel-gen1",
                "text": "6.7L Power Stroke V8 Turbo Diesel (6-spd Auto) - 15.0 MPG",
                "comb08": 15.0, "city08": 13.0, "highway08": 17.5,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.7", "trany": "Automatic 6-spd"
            },
            {
                "years": (2008, 2010),
                "option_id": "hd-ford-f250-64-diesel",
                "text": "6.4L Power Stroke V8 Twin-Turbo Diesel - 13.5 MPG",
                "comb08": 13.5, "city08": 11.0, "highway08": 16.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.4", "trany": "Automatic 5-spd"
            },
            {
                "years": (2003, 2007),
                "option_id": "hd-ford-f250-60-diesel",
                "text": "6.0L Power Stroke V8 Turbo Diesel - 14.5 MPG",
                "comb08": 14.5, "city08": 12.0, "highway08": 17.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.0", "trany": "Automatic 5-spd"
            },
            {
                "years": (1999, 2003),
                "option_id": "hd-ford-f250-73-diesel",
                "text": "7.3L Power Stroke V8 Turbo Diesel - 15.5 MPG",
                "comb08": 15.5, "city08": 13.0, "highway08": 18.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "7.3", "trany": "Automatic 4-spd"
            },
            {
                "years": (2020, 2026),
                "option_id": "hd-ford-f250-73-gas",
                "text": "7.3L Godzilla V8 Gasoline (10-spd Auto) - 13.0 MPG",
                "comb08": 13.0, "city08": 11.0, "highway08": 15.0,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "7.3", "trany": "Automatic 10-spd"
            },
            {
                "years": (2011, 2022),
                "option_id": "hd-ford-f250-62-gas",
                "text": "6.2L Boss V8 Gasoline (6-spd Auto) - 12.0 MPG",
                "comb08": 12.0, "city08": 10.0, "highway08": 14.0,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "6.2", "trany": "Automatic 6-spd"
            },
            {
                "years": (1999, 2010),
                "option_id": "hd-ford-f250-68-gas",
                "text": "6.8L Triton V10 Gasoline - 10.5 MPG",
                "comb08": 10.5, "city08": 9.0, "highway08": 12.0,
                "fuelType1": "Regular Gasoline", "cylinders": "10", "displ": "6.8", "trany": "Automatic"
            },
            {
                "years": (1999, 2010),
                "option_id": "hd-ford-f250-54-gas",
                "text": "5.4L Triton V8 Gasoline - 12.0 MPG",
                "comb08": 12.0, "city08": 10.0, "highway08": 14.0,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "5.4", "trany": "Automatic"
            },
        ],
        "F-350 Super Duty": [
            {
                "years": (2020, 2026),
                "option_id": "hd-ford-f350-67-diesel-gen3",
                "text": "6.7L Power Stroke V8 Turbo Diesel (10-spd Auto) - 14.5 MPG",
                "comb08": 14.5, "city08": 12.5, "highway08": 17.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.7", "trany": "Automatic 10-spd"
            },
            {
                "years": (2011, 2019),
                "option_id": "hd-ford-f350-67-diesel-gen1",
                "text": "6.7L Power Stroke V8 Turbo Diesel (6-spd Auto) - 14.5 MPG",
                "comb08": 14.5, "city08": 12.5, "highway08": 17.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.7", "trany": "Automatic 6-spd"
            },
            {
                "years": (2008, 2010),
                "option_id": "hd-ford-f350-64-diesel",
                "text": "6.4L Power Stroke V8 Turbo Diesel - 13.0 MPG",
                "comb08": 13.0, "city08": 10.5, "highway08": 15.5,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.4", "trany": "Automatic 5-spd"
            },
            {
                "years": (2003, 2007),
                "option_id": "hd-ford-f350-60-diesel",
                "text": "6.0L Power Stroke V8 Turbo Diesel - 14.0 MPG",
                "comb08": 14.0, "city08": 11.5, "highway08": 16.5,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.0", "trany": "Automatic 5-spd"
            },
            {
                "years": (1999, 2003),
                "option_id": "hd-ford-f350-73-diesel",
                "text": "7.3L Power Stroke V8 Turbo Diesel - 15.0 MPG",
                "comb08": 15.0, "city08": 12.5, "highway08": 17.5,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "7.3", "trany": "Automatic 4-spd"
            },
            {
                "years": (2011, 2022),
                "option_id": "hd-ford-f350-62-gas",
                "text": "6.2L Boss V8 Gasoline - 11.5 MPG",
                "comb08": 11.5, "city08": 9.5, "highway08": 13.5,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "6.2", "trany": "Automatic 6-spd"
            },
        ],
        "F-450 Super Duty": [
            {
                "years": (2011, 2026),
                "option_id": "hd-ford-f450-67-diesel",
                "text": "6.7L Power Stroke V8 Turbo Diesel (Commercial/Dually) - 12.5 MPG",
                "comb08": 12.5, "city08": 10.5, "highway08": 15.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.7", "trany": "Automatic"
            },
        ],
        "Excursion": [
            {
                "years": (2000, 2003),
                "option_id": "hd-ford-excursion-73-diesel",
                "text": "7.3L Power Stroke V8 Turbo Diesel - 15.5 MPG",
                "comb08": 15.5, "city08": 13.0, "highway08": 18.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "7.3", "trany": "Automatic 4-spd"
            },
            {
                "years": (2003, 2005),
                "option_id": "hd-ford-excursion-60-diesel",
                "text": "6.0L Power Stroke V8 Turbo Diesel - 14.5 MPG",
                "comb08": 14.5, "city08": 12.0, "highway08": 17.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.0", "trany": "Automatic 5-spd"
            },
            {
                "years": (2000, 2005),
                "option_id": "hd-ford-excursion-68-gas",
                "text": "6.8L Triton V10 Gasoline - 11.0 MPG",
                "comb08": 11.0, "city08": 9.0, "highway08": 13.0,
                "fuelType1": "Regular Gasoline", "cylinders": "10", "displ": "6.8", "trany": "Automatic 4-spd"
            },
        ],
    },
    "Chevrolet": {
        "Silverado 2500HD": [
            {
                "years": (2020, 2026),
                "option_id": "hd-chevy-2500-66-duramax-l5p",
                "text": "6.6L Duramax V8 Turbo Diesel (10-spd Allison) - 16.0 MPG",
                "comb08": 16.0, "city08": 13.5, "highway08": 19.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.6", "trany": "Automatic 10-spd"
            },
            {
                "years": (2011, 2019),
                "option_id": "hd-chevy-2500-66-duramax-lml",
                "text": "6.6L Duramax V8 Turbo Diesel (6-spd Allison) - 15.5 MPG",
                "comb08": 15.5, "city08": 13.0, "highway08": 18.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.6", "trany": "Automatic 6-spd"
            },
            {
                "years": (2001, 2010),
                "option_id": "hd-chevy-2500-66-duramax-classic",
                "text": "6.6L Duramax V8 Turbo Diesel (LB7/LLY/LBZ/LMM) - 16.5 MPG",
                "comb08": 16.5, "city08": 14.0, "highway08": 19.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.6", "trany": "Automatic"
            },
            {
                "years": (2020, 2026),
                "option_id": "hd-chevy-2500-66-gas",
                "text": "6.6L V8 Gasoline - 12.5 MPG",
                "comb08": 12.5, "city08": 10.5, "highway08": 14.5,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "6.6", "trany": "Automatic"
            },
            {
                "years": (1999, 2019),
                "option_id": "hd-chevy-2500-60-gas",
                "text": "6.0L Vortec V8 Gasoline - 12.0 MPG",
                "comb08": 12.0, "city08": 10.0, "highway08": 14.0,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "6.0", "trany": "Automatic"
            },
        ],
        "Silverado 3500HD": [
            {
                "years": (2011, 2026),
                "option_id": "hd-chevy-3500-66-duramax",
                "text": "6.6L Duramax V8 Turbo Diesel (Allison) - 14.5 MPG",
                "comb08": 14.5, "city08": 12.5, "highway08": 17.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.6", "trany": "Automatic"
            },
        ],
    },
    "GMC": {
        "Sierra 2500HD": [
            {
                "years": (2020, 2026),
                "option_id": "hd-gmc-2500-66-duramax-l5p",
                "text": "6.6L Duramax V8 Turbo Diesel (10-spd Allison) - 16.0 MPG",
                "comb08": 16.0, "city08": 13.5, "highway08": 19.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.6", "trany": "Automatic 10-spd"
            },
            {
                "years": (2011, 2019),
                "option_id": "hd-gmc-2500-66-duramax-lml",
                "text": "6.6L Duramax V8 Turbo Diesel (6-spd Allison) - 15.5 MPG",
                "comb08": 15.5, "city08": 13.0, "highway08": 18.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.6", "trany": "Automatic 6-spd"
            },
            {
                "years": (2001, 2010),
                "option_id": "hd-gmc-2500-66-duramax-classic",
                "text": "6.6L Duramax V8 Turbo Diesel (LB7/LLY/LBZ/LMM) - 16.5 MPG",
                "comb08": 16.5, "city08": 14.0, "highway08": 19.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.6", "trany": "Automatic"
            },
            {
                "years": (1999, 2019),
                "option_id": "hd-gmc-2500-60-gas",
                "text": "6.0L Vortec V8 Gasoline - 12.0 MPG",
                "comb08": 12.0, "city08": 10.0, "highway08": 14.0,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "6.0", "trany": "Automatic"
            },
        ],
        "Sierra 3500HD": [
            {
                "years": (2011, 2026),
                "option_id": "hd-gmc-3500-66-duramax",
                "text": "6.6L Duramax V8 Turbo Diesel (Allison) - 14.5 MPG",
                "comb08": 14.5, "city08": 12.5, "highway08": 17.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "6.6", "trany": "Automatic"
            },
        ],
    },
    "RAM": {
        "2500": [
            {
                "years": (2013, 2026),
                "option_id": "hd-ram-2500-67-cummins-gen4",
                "text": "6.7L Cummins I6 Turbo Diesel (6-spd Auto) - 16.5 MPG",
                "comb08": 16.5, "city08": 14.0, "highway08": 19.5,
                "fuelType1": "Diesel", "cylinders": "6", "displ": "6.7", "trany": "Automatic 6-spd"
            },
            {
                "years": (2007, 2012),
                "option_id": "hd-ram-2500-67-cummins-gen3",
                "text": "6.7L Cummins I6 Turbo Diesel (6-spd Auto/Man) - 16.0 MPG",
                "comb08": 16.0, "city08": 13.5, "highway08": 19.0,
                "fuelType1": "Diesel", "cylinders": "6", "displ": "6.7", "trany": "Automatic 6-spd"
            },
            {
                "years": (1998, 2007),
                "option_id": "hd-ram-2500-59-cummins-24v",
                "text": "5.9L Cummins 24V I6 Turbo Diesel - 18.0 MPG",
                "comb08": 18.0, "city08": 15.5, "highway08": 21.0,
                "fuelType1": "Diesel", "cylinders": "6", "displ": "5.9", "trany": "Automatic/Manual"
            },
            {
                "years": (2014, 2026),
                "option_id": "hd-ram-2500-64-hemi",
                "text": "6.4L Heavy Duty HEMI V8 Gasoline - 12.5 MPG",
                "comb08": 12.5, "city08": 10.5, "highway08": 15.0,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "6.4", "trany": "Automatic"
            },
            {
                "years": (2003, 2018),
                "option_id": "hd-ram-2500-57-hemi",
                "text": "5.7L HEMI V8 Gasoline - 12.0 MPG",
                "comb08": 12.0, "city08": 10.0, "highway08": 14.0,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "5.7", "trany": "Automatic"
            },
        ],
        "3500": [
            {
                "years": (2013, 2026),
                "option_id": "hd-ram-3500-67-cummins-ho",
                "text": "6.7L High Output Cummins I6 Turbo Diesel (Aisin 6-spd) - 15.0 MPG",
                "comb08": 15.0, "city08": 12.5, "highway08": 17.5,
                "fuelType1": "Diesel", "cylinders": "6", "displ": "6.7", "trany": "Automatic 6-spd"
            },
            {
                "years": (2007, 2012),
                "option_id": "hd-ram-3500-67-cummins",
                "text": "6.7L Cummins I6 Turbo Diesel - 15.0 MPG",
                "comb08": 15.0, "city08": 12.5, "highway08": 17.5,
                "fuelType1": "Diesel", "cylinders": "6", "displ": "6.7", "trany": "Automatic"
            },
            {
                "years": (1998, 2007),
                "option_id": "hd-ram-3500-59-cummins",
                "text": "5.9L Cummins 24V I6 Turbo Diesel - 17.0 MPG",
                "comb08": 17.0, "city08": 14.5, "highway08": 19.5,
                "fuelType1": "Diesel", "cylinders": "6", "displ": "5.9", "trany": "Automatic/Manual"
            },
        ],
    },
    "Dodge": {
        "Ram 2500": [
            {
                "years": (1998, 2010),
                "option_id": "hd-dodge-2500-cummins",
                "text": "5.9L / 6.7L Cummins Turbo Diesel - 17.0 MPG",
                "comb08": 17.0, "city08": 14.5, "highway08": 20.0,
                "fuelType1": "Diesel", "cylinders": "6", "displ": "5.9", "trany": "Automatic/Manual"
            },
            {
                "years": (2003, 2010),
                "option_id": "hd-dodge-2500-57-hemi",
                "text": "5.7L HEMI V8 Gasoline - 12.0 MPG",
                "comb08": 12.0, "city08": 10.0, "highway08": 14.0,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "5.7", "trany": "Automatic"
            },
        ],
        "Ram 3500": [
            {
                "years": (1998, 2010),
                "option_id": "hd-dodge-3500-cummins",
                "text": "5.9L / 6.7L Cummins Turbo Diesel - 15.5 MPG",
                "comb08": 15.5, "city08": 13.0, "highway08": 18.0,
                "fuelType1": "Diesel", "cylinders": "6", "displ": "5.9", "trany": "Automatic/Manual"
            },
        ],
    },
    "Nissan": {
        "Titan XD": [
            {
                "years": (2016, 2019),
                "option_id": "hd-nissan-titan-xd-50-cummins",
                "text": "5.0L Cummins V8 Turbo Diesel (6-spd Aisin) - 15.5 MPG",
                "comb08": 15.5, "city08": 13.5, "highway08": 18.0,
                "fuelType1": "Diesel", "cylinders": "8", "displ": "5.0", "trany": "Automatic 6-spd"
            },
            {
                "years": (2016, 2024),
                "option_id": "hd-nissan-titan-xd-56-gas",
                "text": "5.6L Endurance V8 Gasoline - 14.0 MPG",
                "comb08": 14.0, "city08": 12.0, "highway08": 16.5,
                "fuelType1": "Regular Gasoline", "cylinders": "8", "displ": "5.6", "trany": "Automatic"
            },
        ],
    },
}


def _find_heavy_duty_option(option_id: str) -> dict | None:
    """Find a heavy-duty vehicle option by ID across all makes and models."""
    for make_name, models in _HEAVY_DUTY_VEHICLES.items():
        for model_name, options in models.items():
            for opt in options:
                if opt.get("option_id") == option_id:
                    res = dict(opt)
                    res["make"] = make_name
                    res["model"] = model_name
                    return res
    return None


@app.get("/vehicle-lookup/models")
async def vehicle_lookup_models(year: int = Query(...), make: str = Query(...)):
    """Models for a given year + make, merging EPA models with heavy-duty diesel/gas trucks."""
    data = await _fueleconomy_get("/vehicle/menu/model", {"year": year, "make": make})
    raw_items = data.get("menuItem", [])
    if isinstance(raw_items, dict):
        raw_items = [raw_items]
    items = list(raw_items)

    # Check heavy duty vehicles
    hd_make = None
    for k in _HEAVY_DUTY_VEHICLES:
        if k.lower() == make.lower():
            hd_make = k
            break

    existing_models = {i.get("value", "").lower() for i in items}
    if hd_make:
        for model_name, options in _HEAVY_DUTY_VEHICLES[hd_make].items():
            # Check if this model is active in the requested year
            has_year = any(opt["years"][0] <= year <= opt["years"][1] for opt in options)
            if has_year and model_name.lower() not in existing_models:
                items.append({"text": model_name, "value": model_name})
                existing_models.add(model_name.lower())

    items.sort(key=lambda x: x.get("text", "").lower())
    return {"menuItem": items}


@app.get("/vehicle-lookup/options")
async def vehicle_lookup_options(
    year: int = Query(...), make: str = Query(...), model: str = Query(...)
):
    """Trim / engine options for a year + make + model."""
    # Check heavy duty vehicles first
    hd_make = None
    for k in _HEAVY_DUTY_VEHICLES:
        if k.lower() == make.lower():
            hd_make = k
            break

    if hd_make:
        for m_name, options in _HEAVY_DUTY_VEHICLES[hd_make].items():
            if m_name.lower() == model.lower():
                matching = []
                for opt in options:
                    if opt["years"][0] <= year <= opt["years"][1]:
                        matching.append({"text": opt["text"], "value": opt["option_id"]})
                if matching:
                    return {"menuItem": matching}

    # Otherwise proxy to FuelEconomy.gov
    return await _fueleconomy_get("/vehicle/menu/options", {"year": year, "make": make, "model": model})


@app.get("/vehicle-lookup/{vehicle_id}")
async def vehicle_lookup_detail(vehicle_id: str):
    """Full vehicle specs from FuelEconomy.gov or Heavy-Duty database by ID."""
    if vehicle_id.startswith("hd-"):
        opt = _find_heavy_duty_option(vehicle_id)
        if opt:
            return {
                "year": opt.get("years", (2014, 2014))[0],
                "make": opt.get("make"),
                "model": opt.get("model"),
                "comb08": opt.get("comb08"),
                "city08": opt.get("city08"),
                "highway08": opt.get("highway08"),
                "fuelType1": opt.get("fuelType1"),
                "fuelType2": "",
                "cylinders": opt.get("cylinders"),
                "displ": opt.get("displ"),
                "trany": opt.get("trany"),
                "drive": "4WD",
            }
        raise HTTPException(status_code=404, detail="Heavy-duty vehicle option not found")

    data = await _fueleconomy_get(f"/vehicle/{vehicle_id}")
    return {
        "year": data.get("year"),
        "make": data.get("make"),
        "model": data.get("model"),
        "comb08": data.get("comb08"),
        "city08": data.get("city08"),
        "highway08": data.get("highway08"),
        "fuelType1": data.get("fuelType1"),
        "fuelType2": data.get("fuelType2"),
        "cylinders": data.get("cylinders"),
        "displ": data.get("displ"),
        "trany": data.get("trany"),
        "drive": data.get("drive"),
    }


@app.get("/vehicle-lookup/vin/{vin}")
async def vehicle_lookup_vin(vin: str):
    """Decode a 17-digit VIN using NHTSA vPIC with automated MPG matching."""
    clean_vin = vin.strip().upper()
    if len(clean_vin) != 17:
        raise HTTPException(status_code=400, detail="A valid 17-character VIN is required")

    cache_key = f"geo:vin:{clean_vin}"
    r = await get_redis()
    if r:
        try:
            cached = await r.get(cache_key)
            if cached:
                return json.loads(cached)
        except Exception:
            pass

    client = get_client_insecure()
    url = f"https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{clean_vin}?format=json"
    async with client.get(
        url,
        headers={"User-Agent": "SharedLLM/1.0"},
        timeout=aiohttp.ClientTimeout(total=8),
    ) as resp:
        if resp.status != 200:
            raise HTTPException(status_code=502, detail="NHTSA VIN service unavailable")
        data = await resp.json(content_type=None)

    results = data.get("Results", [])
    if not results:
        raise HTTPException(status_code=404, detail="VIN could not be decoded")
    res = results[0]

    make = res.get("Make", "").title()
    model = res.get("Model", "")
    year_str = res.get("ModelYear", "")
    try:
        year = int(year_str)
    except (ValueError, TypeError):
        year = 0

    fuel_raw = res.get("FuelTypePrimary", "").title()
    displ_str = res.get("DisplacementL", "")
    cylinders = res.get("EngineCylinders", "")

    # Normalize fuel type
    if "Diesel" in fuel_raw:
        fuel_type = "Diesel"
    elif "Electric" in fuel_raw:
        fuel_type = "Electric"
    elif "Hybrid" in fuel_raw or "Flexible" in fuel_raw:
        fuel_type = "Hybrid"
    else:
        fuel_type = "Regular Gasoline"

    comb_mpg = None
    city_mpg = None
    hwy_mpg = None

    # Check heavy-duty database first
    for hd_make, models in _HEAVY_DUTY_VEHICLES.items():
        if hd_make.lower() == make.lower():
            for m_name, options in models.items():
                if m_name.lower() in model.lower() or model.lower() in m_name.lower():
                    for opt in options:
                        if opt["years"][0] <= year <= opt["years"][1] and (
                            (fuel_type == "Diesel" and "diesel" in opt.get("fuelType1", "").lower())
                            or (fuel_type != "Diesel" and "diesel" not in opt.get("fuelType1", "").lower())
                        ):
                            comb_mpg = opt.get("comb08")
                            city_mpg = opt.get("city08")
                            hwy_mpg = opt.get("highway08")
                            break
                    if comb_mpg:
                        break

    # If still not found, try to find matching EPA vehicle
    if not comb_mpg and year and make and model:
        try:
            epa_models = await _fueleconomy_get("/vehicle/menu/model", {"year": year, "make": make})
            items = epa_models.get("menuItem", [])
            if isinstance(items, dict):
                items = [items]
            matched_model = None
            for it in items:
                if it.get("value", "").lower() in model.lower() or model.lower() in it.get("value", "").lower():
                    matched_model = it.get("value")
                    break
            if matched_model:
                opts = await _fueleconomy_get("/vehicle/menu/options", {"year": year, "make": make, "model": matched_model})
                opt_items = opts.get("menuItem", [])
                if isinstance(opt_items, dict):
                    opt_items = [opt_items]
                if opt_items:
                    v_id = opt_items[0].get("value")
                    detail = await _fueleconomy_get(f"/vehicle/{v_id}")
                    comb_mpg = detail.get("comb08")
                    city_mpg = detail.get("city08")
                    hwy_mpg = detail.get("highway08")
                    fuel_type = detail.get("fuelType1") or fuel_type
        except Exception:
            pass

    out = {
        "vin": clean_vin,
        "year": year,
        "make": make,
        "model": model,
        "trim": res.get("Trim", "") or res.get("Series", ""),
        "comb08": comb_mpg,
        "city08": city_mpg,
        "highway08": hwy_mpg,
        "fuelType1": fuel_type,
        "displ": displ_str,
        "cylinders": cylinders,
        "drive": res.get("DriveType", ""),
    }

    if r:
        with contextlib.suppress(Exception):
            await r.set(cache_key, json.dumps(out), ex=86400 * 30)

    return out


# The account export and restore (docs/ACCOUNT_EXPORT.md), behind the middleware above.
# get_redis is looked up at call time, so tests can swap it.
from services.geo import account_export as _account_export  # noqa: E402

app.include_router(_account_export.build_router(lambda: get_redis()))


# --- Deleting a person, and finding keys they left behind --------------------
# Geo keeps no SQL database: the person *is* their Redis keys plus the trip and
# workout records those indexes point at. Protected by the middleware above.

class OrphanRequest(BaseModel):
    usernames: list[str] = []
    clean: bool = False


#: Keys shaped ``<prefix><username>`` or ``<prefix><username>:...``.
_GEO_USER_PREFIXES = (
    "geo:history:", "geo:zone_state:", "geo:phone_status:", "geo:stop:",
    "geo:driving:", "geo:visits:", "geo:place_reminders:", "geo:proximity:",
    "geo:goals:", "geo:points:", "geo:steps:", "geo:steps_goal:",
    "geo:steps_meta:", "geo:steps_hourly_meta:", "geo:steps_src:",
    "geo:steps_tz:", "geo:steps_hourly:", "geo:notice:step_goal:",
    "geo:notice:week:", "geo:presence_notified:", "geo:active_trip:",
    "geo:active_workout:", "geo:auto_workout_dismissed:", "geo:user_vehicle:",
    "geo:stars:", "geo:stars_ledger:", "geo:trends:", "geo:trends_analysis:",
    "geo:trends_analysis:lock:",
)


async def purge_geo_user(r, username: str) -> dict[str, int]:
    name = (username or "").strip().lower()
    counts: dict[str, int] = {}
    if not name:
        return counts

    async def delete_keys(keys: list[str]) -> None:
        if keys:
            counts["keys"] = counts.get("keys", 0) + int(await r.delete(*keys) or 0)

    keys: list[str] = []
    for prefix in _GEO_USER_PREFIXES:
        keys.append(f"{prefix}{name}")
        async for key in r.scan_iter(match=f"{prefix}{name}:*", count=500):
            keys.append(key)
    await delete_keys(sorted(set(keys)))

    # Trips and workouts: the record itself plus its place in the global index.
    for kind, index_template, record_template in (
        ("trips", "geo:trips:user:{user}", "geo:trip:{id}"),
        ("workouts", "geo:workouts:user:{user}", "geo:workout:{id}"),
    ):
        index = index_template.format(user=name)
        ids = await r.zrange(index, 0, -1)
        if ids:
            await delete_keys([record_template.format(id=item) for item in ids])
            await r.delete(index)
            for item in ids:
                await r.zrem(f"geo:{kind}:all", item)
            counts[kind] = len(ids)

    await r.hdel("geo:presence_alerts", name)
    return counts


def _geo_usernames_from_key(key: str) -> str | None:
    for prefix in sorted(_GEO_USER_PREFIXES, key=len, reverse=True):
        if key.startswith(prefix):
            return key[len(prefix):].split(":", 1)[0] or None
    return None


async def geo_orphans(r, known: set[str]) -> dict[str, list[str]]:
    found: dict[str, set[str]] = {}
    for prefix in _GEO_USER_PREFIXES:
        async for key in r.scan_iter(match=f"{prefix}*", count=1000):
            name = _geo_usernames_from_key(key)
            if name and name not in known:
                found.setdefault(prefix.rstrip(":"), set()).add(name)
    legacy = await r.hkeys("geo:presence_alerts")
    stale = {name for name in legacy if name and name not in known}
    if stale:
        found["geo:presence_alerts"] = stale
    return {key: sorted(values) for key, values in found.items()}


@app.post("/internal/users/{username}/purge")
async def internal_purge_user(username: str):
    return {"service": "geo", "username": username, "removed": await purge_geo_user(await get_redis(), username)}


@app.post("/internal/orphans")
async def internal_orphans(body: OrphanRequest):
    known = {name.strip().lower() for name in body.usernames if name and name.strip()}
    r = await get_redis()
    orphans = await geo_orphans(r, known)
    cleaned = 0
    if body.clean:
        for names in orphans.values():
            for name in names:
                if name.lower() not in known:
                    await purge_geo_user(r, name)
                    cleaned += 1
    return {"service": "geo", "orphans": orphans, "cleaned": cleaned}
