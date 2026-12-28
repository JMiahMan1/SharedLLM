"""Home Assistant's REST and WebSocket API, served from the hub.

Only what Jarvis (and HA-speaking tools) actually use is implemented, with
HA's request and response shapes, status codes and error bodies, so a client
written for HA cannot tell the difference.
"""
from __future__ import annotations

import asyncio
import contextlib
import csv
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import os
import re
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse

from services.common.secrets import secret_matches
from services.homehub import (  # HA companion apps: login, webhooks, pushes
    archive_api,  # /hub/archive: devices archived after going without contact
    automation_api,  # automation editor, scheduler, thermostat schedules
    bluetooth_api,  # /hub/bluetooth: scanners, devices heard, the room map
    camera_recording,
    camera_recording_api,
    camera_state_sensor_api,  # /hub/camera-state-sensors: open/closed from a camera picture
    capabilities_api,  # the capability index: which devices can do what
    conversation,  # /hub/conversation/triggers: HA sentence triggers, asked by Jarvis first
    dashboard_api,
    discovery_api,
    echo_ota,
    entries_api,  # integrations: reconfigure, remove/unpair, add by address
    esphome_logs_api,  # /hub/devices/{id}/logs: an ESPHome node's live logs
    esphome_restarts,  # ESPHome restarts and drops, for /health
    firmware,  # /hub/firmware: every device's version, what is offered, and installing it
    ha_auth_api,
    ha_ws_compat,
    hardware_api,  # the hardware list: integrations, devices, entities, disable, sync
    hassmic_health_api,  # /hub/devices/{id}/hassmic: an Echo's health and diagnostics
    helpers_api,  # /hub/helpers: HA's helpers (input_*, counter, timer)
    light_groups_api,  # /hub/light_groups: light groups (the group helper)
    live_video,
    live_video_api,
    ma_users,  # /hub/music-assistant/users/reconcile: a member's own MA account and ABS view
    matter_ble,  # new Wi-Fi Matter devices over Bluetooth, and their household Wi-Fi
    mobile_app_api,
    prune_api,  # dry-run and apply pruning of stale imported HA data
    recorder,  # /hub/recorder: what history keeps, purges, the size report
    registries_api,  # floors, labels, categories, zones, persons, tags
    restarts_api,  # /hub/devices/{id}/restarts: an ESPHome node's restarts and their causes
    service_logins_api,
    statistics_api,
    tasmota_templates_api,  # /hub/tasmota: device templates (GPIO maps), suggested and loaded
    users_api,  # the hub's users and its login providers (local, Jarvis)
    voice_api,  # /hub/voice: the voice satellites and their runs
    wake_calibration_api,  # /hub/echoes/{id}/wake_calibration: sensitivity previews and bounded calibration tests
)
from services.homehub.auth import Auth, Principal, bearer
from services.homehub.core import DeviceUnavailable, HubError, Origin, State, camera_rotation
from services.homehub.mobile_app_webhook import registry_view  # hides phones' webhook ids from non-admins
from services.homehub.runtime import Runtime
from services.homehub.vacuum_rooms import VacuumRoomManager

log = logging.getLogger("homehub.api")

HA_VERSION = "2026.11.0"
#: The longest span one recordings request may cover.
MAX_RECORDING_RANGE = timedelta(days=7)
_BOUNDARY = "frame"
_NO_STORE = {"Cache-Control": "no-store"}
_ECHO_TUNNEL_NODE_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
#: Where the hub keeps each Echo's own tunnel token, stored as ``{node: sha256hex}`` (never the token itself).
ECHO_TUNNEL_TOKENS_KV = "echo_tunnel_tokens"


def _echo_tunnel_token_hash(token: str) -> str:
    """The sha256 hex the hub stores for a device tunnel token, so the token itself never sits in the store."""
    return hashlib.sha256(token.encode()).hexdigest()
#: HA's history SIGNIFICANT_DOMAINS: attribute-only changes count as significant for these.
SIGNIFICANT_DOMAINS = frozenset({"climate", "device_tracker", "humidifier", "thermostat", "water_heater"})
#: HA's logbook leaves these domains out entirely: they change all the time and none of it reads as an event.
LOGBOOK_ALWAYS_CONTINUOUS = frozenset({"counter", "proximity"})
#: Set ("true") on a history or logbook answer whose window held more rows than one answer carries: the oldest
#: rows were left out. A header, so HA clients reading the body see HA's shape unchanged.
TRUNCATED_HEADER = "X-HomeHub-History-Truncated"
#: A snapshot stream gives up after this many failed frames in a row (a camera gone to sleep for good).
SNAPSHOT_STREAM_MAX_FAILURES = 5
#: WebSocket commands other modules add (``async fn(conn, id, msg)``), e.g. mobile_app's push channel.
WS_COMMANDS: dict[str, Any] = dict(ha_ws_compat.COMMANDS)  # HA commands other HA clients ask for


def jsonable(value: Any) -> Any:
    if isinstance(value, State):
        return value.as_dict()
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [jsonable(v) for v in value]
    return value


def parse_time(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00").replace(" ", "+"))
    except ValueError:
        raise HTTPException(400, detail="Invalid datetime") from None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"message": message}, status_code=status)


def _origin_from_request(request: Request, p: Principal) -> Origin:
    """Who asked and from where: the forwarded ``X-Jarvis-Origin`` header,
    falling back to the authenticated user and a best-guess client family."""
    header = request.headers.get("x-jarvis-origin")
    parsed = Origin.parse(header) if header else Origin()
    # ``Origin()`` defaults to kind "unknown", so treat an unset/explicit "unknown"
    # as "no kind forwarded" and fall back to the authenticated caller.
    kind = parsed.kind if parsed.kind and parsed.kind != "unknown" else ("user" if p is not None else "api")
    client = parsed.client or _client_kind(request)
    user_id = parsed.user_id or (p.user_id if p is not None else None)
    user_name = parsed.user_name or (p.name if p is not None else None)
    return Origin(kind=kind, client=client, user_id=user_id, user_name=user_name,
                  detail=parsed.detail, automation_id=parsed.automation_id,
                  automation_name=parsed.automation_name, trigger=parsed.trigger)


def _client_kind(request: Request) -> str:
    """Best-guess client family from the User-Agent when nothing forwards one."""
    ua = (request.headers.get("user-agent") or "").lower()
    if "homekit" in ua or "siri" in ua:
        return "homekit"
    if "android" in ua:
        return "android-app"
    if any(token in ua for token in ("iphone", "ipad", "ios", "cfnetwork")):
        return "ios-app"
    if any(token in ua for token in ("mozilla", "chrome", "safari", "firefox", "edge")):
        return "web"
    return "unknown"


def _is_lan_client(request: Request) -> bool:
    """True when the direct peer is a private or loopback address."""
    client = request.client
    host = client.host if client else ""
    if not host:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return addr.is_private or addr.is_loopback


#: What a user whose login provider limits their entities may call (everything else is the admins').
#: Each of these filters or checks by entity (``Principal.may_view`` / ``may_control``).
LIMITED_PATHS = ("/api/", "/api/config", "/api/states", "/api/services", "/api/events", "/api/history/period",
                 "/api/logbook", "/api/camera_proxy/", "/api/image_proxy/", "/api/camera_proxy_stream/",
                 "/api/config/entity_registry", "/api/mobile_app/registrations", "/api/tts_proxy/", "/api/tts_stream/", "/api/wake_models/", "/api/webhook/",
                 "/api/websocket", "/auth/")
#: WebSocket commands a limited user may send besides the core ones api.py checks itself.
LIMITED_WS = {"auth/current_user", "mobile_app/push_notification_channel", "mobile_app/push_notification_confirm",
              "network/url", "config/entity_registry/list_for_display", "config/entity_registry/get_entries"}


def limited_path_ok(path: str) -> bool:
    for allowed in LIMITED_PATHS:
        if allowed.endswith("/") and allowed != "/api/":
            if path.startswith(allowed):
                return True
        elif path == allowed or path.startswith(allowed + "/"):
            return True
    return False


def call_allowed(hub: Any, p: Principal | None, domain: str, service: str, data: dict[str, Any]) -> str | None:
    """None when this caller may make this call, else why not. Only limited users are checked.

    A limited user's call must name entities, and every one of them must be theirs to control. A script is
    named by its service (``script.<name>``) as often as by an entity. Admin services (``hub.admin_services``,
    the recorder's purges) are refused to everyone but admins.
    """
    if p is not None and not p.is_admin and (domain, service) in getattr(hub, "admin_services", ()):
        return f"{domain}.{service} is for admins only"
    if p is None or not p.restricted:
        return None
    targets = hub.resolve_targets(data, domain)
    if not targets and domain == "script" and service not in ("turn_on", "turn_off", "toggle", "reload"):
        targets = [f"script.{service}"]
    if not targets:
        return f"{domain}.{service} needs an entity this account may use"
    denied = [t for t in targets if not p.may_control(t)]
    if denied:
        return f"This account may not use {denied[0]}"
    return None


def _event_visible(p: Principal | None, data: dict[str, Any]) -> bool:
    if p is None or not p.restricted:
        return True
    eid = data.get("entity_id")
    if isinstance(eid, str) and eid and not p.may_view(eid):
        return False
    ids = data.get("entity_ids")
    return not (isinstance(ids, list) and any(not p.may_view(str(i)) for i in ids))


def _frame(img: bytes) -> bytes:
    return (f"--{_BOUNDARY}\r\nContent-Type: image/jpeg\r\nContent-Length: {len(img)}\r\n\r\n").encode() \
        + img + b"\r\n"


async def _snapshot_frames(request: Request, driver: Any, ent: Any, first: bytes, interval: float):
    """``multipart/x-mixed-replace`` from repeated snapshots, the way HA serves a camera with no MJPEG."""
    loop = asyncio.get_running_loop()
    yield _frame(first)
    failures = 0
    while failures < SNAPSHOT_STREAM_MAX_FAILURES:
        started = loop.time()
        if await request.is_disconnected():
            return  # every frame may wake a battery camera: stop as soon as nobody watches
        try:
            img = await driver.async_camera_image(ent)
        except Exception:
            img = b""
        if img:
            failures = 0
            yield _frame(img)
        else:
            failures += 1
        await asyncio.sleep(max(0.05, interval - (loop.time() - started)))


def config_payload(runtime: Runtime) -> dict[str, Any]:
    hub = runtime.hub
    loc = hub.location or {}
    us = (loc.get("unit_system") or "us_customary") != "metric"
    components = sorted({e.domain for e in hub.config_entries.values()} | {d for d, _ in hub.services}
                        | {"homeassistant", "api", "websocket_api", "history", "logbook", "template"})
    return {
        "latitude": loc.get("latitude"), "longitude": loc.get("longitude"), "elevation": loc.get("elevation", 0),
        "radius": loc.get("radius", 100),
        "unit_system": {
            "length": "mi" if us else "km", "accumulated_precipitation": "in" if us else "mm",
            "area": "ft²" if us else "m²", "mass": "lb" if us else "g", "pressure": "psi" if us else "Pa",
            "temperature": "°F" if us else "°C", "volume": "gal" if us else "L", "wind_speed": "mph" if us else "m/s",
        },
        "location_name": loc.get("location_name", "Home"), "time_zone": hub.time_zone,
        "components": components, "config_dir": "/config", "allowlist_external_dirs": [],
        "allowlist_external_urls": [], "version": HA_VERSION, "config_source": "storage", "recovery_mode": False,
        "state": "RUNNING", "external_url": loc.get("external_url"), "internal_url": loc.get("internal_url"),
        "currency": loc.get("currency", "USD"), "country": loc.get("country"), "language": loc.get("language", "en"),
        "safe_mode": False, "debug": False, "homehub": True,
    }


def _entity_device_name(hub: Any, entity_id: str) -> str | None:
    """The device a hub entity belongs to, by the name people use (one phone, one garage opener)."""
    ent = hub.entities.get(entity_id)
    if ent is None or not ent.device_id:
        return None
    dev = hub.devices.get(ent.device_id)
    if dev is None:
        return None
    return dev.display_name or None


def _entity_ids_for_device(hub: Any, entity_or_device: str) -> list[str]:
    """All entity_ids for a device id, or [entity_id] if it is an entity."""
    if entity_or_device in hub.entities:
        ent = hub.entities.get(entity_or_device)
        if ent is not None and ent.device_id and ent.device_id in hub.devices:
            return [e.entity_id for e in hub.entities.values() if e.device_id == ent.device_id]
        return [entity_or_device]
    if entity_or_device in hub.devices:
        return [e.entity_id for e in hub.entities.values() if e.device_id == entity_or_device]
    return [entity_or_device]


def _resolve_query_entities(hub: Any, entity: str | None, device: str | None, area: str | None) -> list[str]:
    out: list[str] = []
    if entity:
        if entity in hub.entities:
            out.extend(_entity_ids_for_device(hub, entity))
        else:
            out.extend(_fuzzy_entities(hub, entity))
    if device:
        dev = hub.devices.get(device)
        if dev is not None:
            out.extend([e.entity_id for e in hub.entities.values() if e.device_id == device])
        else:
            # fuzzy device name: match against name_by_user, name and every alias
            q = device.lower()
            for d in hub.devices.values():
                names = [(d.name_by_user or ""), (d.name or "")] + [str(a) for a in d.aliases]
                if any(q in n.lower() or n.lower() in q for n in names):
                    out.extend([e.entity_id for e in hub.entities.values() if e.device_id == d.id])
    if area:
        aid = area
        if aid not in hub.areas:
            q = area.lower()
            for a in hub.areas.values():
                if q in (a.name or "").lower() or (a.name or "").lower() in q:
                    aid = a.area_id
                    break
        out.extend([e.entity_id for e in hub.entities.values() if e.area_id == aid])
    # dedupe, keep order
    seen: set[str] = set()
    res = []
    for e in out:
        if e not in seen:
            seen.add(e)
            res.append(e)
    return res


def _fuzzy_entities(hub: Any, query: str) -> list[str]:
    q = query.lower().strip()
    if not q:
        return []
    scored: list[tuple[int, str]] = []
    for eid, ent in hub.entities.items():
        # Match against the entity's own name, original name, entity id and every alias.
        candidates = [ent.name or "", ent.original_name or "", eid] + [str(a) for a in ent.aliases]
        names = [c.lower() for c in candidates if c]
        score = 0
        if q == eid.lower() or q in names:
            score = 100
        elif any(q in n or n in q for n in names):
            score = 50
        elif any(tok and tok in n for n in names for tok in q.replace("_", " ").split()):
            score = 10
        if score:
            scored.append((score, eid))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [eid for _, eid in scored[:20]]


def _query_caveats(runtime: Any, entity_ids: list[str], start: datetime) -> list[str]:
    caveats: list[str] = []
    store = runtime.store
    for eid in entity_ids:
        h = store.sensor_health(eid)
        if h and h.get("status") in {"stuck", "reconnect_only"}:
            name = eid
            ent = runtime.hub.entities.get(eid)
            if ent is not None:
                name = ent.name or eid
            caveats.append(h.get("reason") or f"{name} may be stuck; its state may not be reliable.")
    # unknown origin before journal existed: if there are history rows before earliest journal row
    try:
        rows, _ = store.device_events_page(limit=1, offset=0)
        if rows:
            pass  # journal exists; pre-journal history may have unknown origin
    except Exception:
        pass
    return caveats


def _query_timeline(runtime: Any, entity_ids: list[str], start: datetime, end: datetime,
                    user: str | None, kind: str | None, limit: int) -> list[dict[str, Any]]:
    store = runtime.store
    start_s = start.isoformat()
    end_s = end.isoformat()
    # Command journal rows for these entities
    cmd_rows = store.device_events_for_entities(entity_ids, start=start_s, end=end_s, limit=limit)
    if user:
        cmd_rows = [r for r in cmd_rows if (r.get("user") or "").lower() == user.lower()]
    if kind:
        k = kind.lower()
        cmd_rows = [r for r in cmd_rows if k in (r.get("service") or "").lower() or k in (r.get("kind") or "").lower()]
    # History state changes
    try:
        hist_rows, _ = store.history_page(entity_ids, start, end, significant_only=True, limit=limit)
    except Exception:
        hist_rows = []
    # Build timeline items
    items: list[dict[str, Any]] = []
    seen_ctx: set[str] = set()
    for r in cmd_rows:
        ctx = r.get("context_id")
        if ctx:
            seen_ctx.add(ctx)
        items.append({
            "time": r.get("time"), "type": "command", "entity_ids": r.get("entity_ids"),
            "service": f"{r.get('domain')}.{r.get('service')}", "user": r.get("user"),
            "origin": r.get("origin"), "client": r.get("client"), "source_device": r.get("source_device"),
            "kind": r.get("kind"), "automation_name": r.get("automation_name"),
            "trigger": r.get("trigger"), "data_summary": r.get("data_summary"), "context_id": ctx,
        })
    for h in hist_rows:
        ctx = h.get("context_id")
        if ctx and ctx in seen_ctx:
            continue
        eid = h.get("entity_id")
        name = (h.get("attributes") or {}).get("friendly_name") or eid
        items.append({
            "time": h.get("last_changed"), "type": "state", "entity_id": eid, "name": name,
            "state": h.get("state"), "context_id": ctx,
        })
    # sort desc
    items.sort(key=lambda r: str(r.get("time") or ""), reverse=True)
    # durations for on/off/open/closed pairs in ascending order
    asc = list(reversed(items[:limit]))
    last_on: dict[str, str] = {}
    for it in asc:
        eid = it.get("entity_id") or (it.get("entity_ids") or [None])[0]
        st = str(it.get("state") or "").lower()
        if not eid:
            continue
        if st in {"on", "open", "unlocked", "playing", "home"}:
            last_on[eid] = it.get("time")
        if st in {"off", "closed", "locked", "idle", "not_home"} and eid in last_on:
            try:
                t1 = datetime.fromisoformat(last_on[eid].replace("Z", "+00:00"))
                t2 = datetime.fromisoformat(str(it.get("time")).replace("Z", "+00:00"))
                dur = int((t2 - t1).total_seconds())
                if dur >= 0:
                    it["duration_s"] = dur
            except Exception:
                pass
            last_on.pop(eid, None)
    # re-sort desc
    asc.sort(key=lambda r: str(r.get("time") or ""), reverse=True)
    # attach caveats for stuck sensors
    caveats_by_entity = {}
    for eid in entity_ids:
        h = store.sensor_health(eid)
        if h and h.get("status") in {"stuck", "reconnect_only"}:
            caveats_by_entity[eid] = h.get("reason")
    for it in asc:
        eids = it.get("entity_ids") or ([it.get("entity_id")] if it.get("entity_id") else [])
        for eid in eids:
            if eid in caveats_by_entity:
                it.setdefault("caveats", []).append(caveats_by_entity[eid])
    return asc[:limit]


def logbook_continuous(entity_id: str, attributes: dict[str, Any] | None) -> bool:
    """HA's logbook filter: counters, proximity, and sensors with a unit or a state class are measurements."""
    domain = entity_id.split(".", 1)[0]
    if domain in LOGBOOK_ALWAYS_CONTINUOUS:
        return True
    attrs = attributes or {}
    return domain == "sensor" and ("unit_of_measurement" in attrs or "state_class" in attrs)


async def history_by_entity(runtime: Runtime, ids: list[str] | None, start: datetime, end: datetime | None, *,
                            changes_only: bool, start_state: bool) -> tuple[dict[str, list[dict[str, Any]]], bool]:
    """Recorded rows per entity (oldest first) and whether older rows were left out.

    With ``changes_only``, attribute-only changes are still kept for HA's SIGNIFICANT_DOMAINS (a tracker moving
    while it stays "not_home" is a change of position). With ``start_state``, each entity's series begins with
    its state at ``start`` (HA's include_start_time_state), timed at ``start``. That state is left out when the
    window was truncated: it would claim to last until the oldest row kept, across the rows left out.
    """
    store = runtime.store
    keep_all = [i for i in ids or [] if i.split(".", 1)[0] in SIGNIFICANT_DOMAINS] if changes_only else []
    rest = [i for i in ids or [] if i not in keep_all]
    rows: list[dict[str, Any]] = []
    truncated = False
    if keep_all:
        got, cut = await asyncio.to_thread(store.history_page, keep_all, start, end, changes_only=False)
        rows += got
        truncated |= cut
    if rest or not ids:
        got, cut = await asyncio.to_thread(store.history_page, rest or None, start, end, changes_only=changes_only)
        rows += got
        truncated |= cut
    by_entity: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_entity.setdefault(r["entity_id"], []).append(r)
    if start_state and not truncated:
        known = [s.entity_id for s in runtime.hub.states.all()]
        wanted = list(ids) if ids else list(dict.fromkeys([*by_entity, *known]))
        at = await asyncio.to_thread(store.states_at, wanted, start)
        when = start.astimezone(UTC).isoformat()
        merged: dict[str, list[dict[str, Any]]] = {}
        for eid in wanted:
            series = by_entity.get(eid, [])
            if eid in at:
                series = [{**at[eid], "last_changed": when, "last_updated": when}, *series]
            if series:
                merged[eid] = series
        by_entity = merged
    return by_entity, truncated


def build_app(runtime: Runtime, auth: Auth, *, admin_hooks: dict[str, Any] | None = None) -> FastAPI:
    app = FastAPI(title="homehub", docs_url=None, redoc_url=None, openapi_url=None)
    hub = runtime.hub
    vacuum_rooms = VacuumRoomManager(hub)
    vacuum_rooms.attach()
    hub.vacuum_rooms = vacuum_rooms
    app.state.vacuum_rooms = vacuum_rooms
    hooks = admin_hooks or {}
    api = APIRouter()

    def principal(request: Request) -> Principal:
        token = bearer(request.headers.get("authorization")) or request.headers.get("x-internal-secret")
        p = auth.authenticate(token)
        if p is None:
            raise HTTPException(401, detail="Unauthorized")
        return p

    def admin(request: Request) -> Principal:
        p = principal(request)
        if not p.is_admin:
            raise HTTPException(401, detail="Unauthorized")
        return p

    def _stable_ids_for_entity(ent: Any) -> set[str]:
        """Stable ids that identify the physical device (never a name)."""
        ids: set[str] = set()
        uid = str(getattr(ent, "unique_id", "") or "").strip()
        if uid:
            ids.add(uid.lower())
            ids.add(uid.lower().replace("-", "").replace(":", "").replace(" ", ""))
        dev = runtime.hub.devices.get(getattr(ent, "device_id", "") or "")
        if dev is not None:
            for ident in (dev.identifiers or []):
                if isinstance(ident, (list, tuple)) and len(ident) >= 2:
                    val = str(ident[1] or "").strip().lower()
                    if val:
                        ids.add(val)
                        ids.add(val.replace("-", "").replace(":", "").replace(" ", ""))
            serial = str(getattr(dev, "serial_number", "") or "").strip().lower()
            if serial:
                ids.add(serial)
        return {i for i in ids if i}

    def _finding_matches_entity(finding: dict[str, Any], stable_ids: set[str]) -> bool:
        """True when an SSDP/discovery finding belongs to the same device (by stable id, never name)."""
        if not stable_ids:
            return False
        candidates: list[str] = []
        for key in ("id",):
            v = str(finding.get(key) or "").strip().lower()
            if v:
                candidates.append(v)
        for v in (finding.get("ids") or []):
            s = str(v or "").strip().lower()
            if s:
                candidates.append(s)
        props = finding.get("props") or {}
        for key in ("uuid", "serial"):
            s = str(props.get(key) or "").strip().lower()
            if s:
                candidates.append(s)
        for cand in candidates:
            norm = cand.replace("-", "").replace(":", "").replace(" ", "")
            if cand in stable_ids or norm in stable_ids:
                return True
        return False

    async def get_entry_address(request: Request, entity_id: str) -> dict[str, Any]:
        """Internal, authenticated way to ask the hub for the current address of an entity's entry.
        Looks first at ``entry.data["host"]`` or ``entry.options["host"]`` (the LG driver keeps
        ``options["mac"]`` for Wake-on-LAN), without sending any key or secret in the answer.
        Returns ``{"host": "<ip>", "id": "<stable id>"}``.
        """
        p = principal(request)
        if not p.is_admin:
            raise HTTPException(403, detail="Admin required")
        hub = runtime.hub
        ent = hub.entities.get(entity_id)
        if not ent or ent.config_entry_id is None:
            raise HTTPException(404, detail=f"entity '{entity_id}' not found")
        entry = hub.config_entries.get(ent.config_entry_id or "")
        if not entry or entry.disabled_by:
            raise HTTPException(404, detail=f"entry '{ent.config_entry_id}' not found or disabled")
        stable_id = str(getattr(ent, "unique_id", "") or "")
        for source_key in ("data", "options"):
            src = getattr(entry, source_key, None) or {}
            host = str(src.get("host") or "")
            if host:
                return {"host": host, "id": stable_id}
        raise HTTPException(404, detail=f"no host known for entry '{ent.config_entry_id}'")

    @app.get("/hub/entry_address/{entity_id}")
    async def entry_address_get(entity_id: str, request: Request) -> dict[str, Any]:
        return await get_entry_address(request, entity_id)

    @app.post("/hub/rescan_entry_address/{entity_id}")
    async def rescan_entry_address(entity_id: str, request: Request) -> dict[str, Any]:
        """Trigger the existing SSDP discovery and return the current address for
        the entity's device, matched by stable id only (never by name).

        Internal, authenticated. Returns ``{"host": "<ip>", "id": "<stable id>"}``
        when a discovered device with a matching stable id is found.
        """
        p = principal(request)
        if not p.is_admin:
            raise HTTPException(403, detail="Admin required")
        hub = runtime.hub
        ent = hub.entities.get(entity_id)
        if not ent or ent.config_entry_id is None:
            raise HTTPException(404, detail=f"entity '{entity_id}' not found")
        stable_ids = _stable_ids_for_entity(ent)
        stable_id = str(getattr(ent, "unique_id", "") or "")
        discovery = getattr(runtime, "discovery", None)
        if discovery is None:
            raise HTTPException(503, detail="discovery not available")
        # Run the existing SSDP discovery now (every network the hub reaches).
        await discovery.scan(reason=f"rescan for {entity_id}")
        for finding in (discovery.findings or {}).values():
            if not _finding_matches_entity(finding, stable_ids):
                continue
            host = str(finding.get("host") or "").strip()
            if host:
                return {"host": host, "id": stable_id}
        raise HTTPException(404, detail=f"no discovered device matching '{entity_id}'")

    @app.middleware("http")
    async def _limited_users(request: Request, call_next: Any) -> Response:
        """A user with entity limits reaches only the routes that apply them (``LIMITED_PATHS``)."""
        token = bearer(request.headers.get("authorization"))
        if token and not limited_path_ok(request.url.path):
            p = auth.authenticate(token)
            if p is not None and p.restricted:
                return PlainTextResponse("401: Unauthorized", status_code=401)
        return await call_next(request)

    @app.exception_handler(HTTPException)
    async def _http_exc(_request: Request, exc: HTTPException) -> Response:
        if exc.status_code == 401:
            return PlainTextResponse("401: Unauthorized", status_code=401)
        return _error(exc.status_code, str(exc.detail))

    @app.get("/health")
    async def health() -> dict[str, Any]:
        entries = runtime.entry_status()
        out = {"status": "ok", "service": "homehub", "entries": len(entries),
               "loaded": sum(1 for e in entries if e["state"] == "loaded"),
               "entities": len(hub.states.all()), "started_at": hub.started_at.isoformat()}
        monitor = getattr(runtime, "loop_monitor", None)
        if monitor is not None:
            out["loop"] = monitor.snapshot()  # stalls and thread-pool waits since start (loop_monitor.py)
        with contextlib.suppress(Exception):  # a summary must never fail the health check
            out["esphome_restarts"] = esphome_restarts.health_summary(hub)
        rec = getattr(runtime, "recorder", None)
        if rec is not None:
            with contextlib.suppress(Exception):  # size and backlog; the full report is GET /hub/recorder/size
                out["recorder"] = rec.health()
        return out

    # ---- vacuum room mapping ------------------------------------------------
    @app.get("/hub/vacuum/rooms")
    async def vacuum_rooms_list(request: Request) -> dict[str, Any]:
        principal(request)
        vr = app.state.vacuum_rooms
        return vr.list_vacuums() if vr is not None else {"vacuums": [], "areas": []}

    @app.get("/hub/vacuum/rooms/{entity_id}")
    async def vacuum_rooms_get(entity_id: str, request: Request) -> dict[str, Any]:
        principal(request)
        vr = app.state.vacuum_rooms
        if vr is None:
            raise HTTPException(404, detail="unknown vacuum")
        view = vr.get_vacuum(entity_id)
        if view is None:
            raise HTTPException(404, detail="unknown vacuum")
        return view

    @app.put("/hub/vacuum/rooms/{entity_id}")
    async def vacuum_rooms_update(entity_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        vr = app.state.vacuum_rooms
        if vr is None:
            raise HTTPException(404, detail="unknown vacuum")
        raw = await request.body()
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            raise HTTPException(400, detail="Data should be valid JSON.") from None
        if not isinstance(data, dict):
            raise HTTPException(400, detail="Data should be a JSON object.")
        view = vr.update_vacuum(
            entity_id,
            area_map=data.get("area_map"),
            ble_tracker=data.get("ble_tracker"),
            ble_auto_learn=data.get("ble_auto_learn"),
            floor=data.get("floor"),
            area_floors=data.get("area_floors"),
        )
        if view is None:
            raise HTTPException(404, detail="unknown vacuum")
        return view

    @app.put("/hub/vacuum/floors")
    async def vacuum_floors_update(request: Request) -> dict[str, Any]:
        """Set per-area floor overrides: ``{"area_id": "downstairs"|"upstairs"|"basement"|None, ...}``."""
        admin(request)
        vr = app.state.vacuum_rooms
        if vr is None:
            raise HTTPException(404, detail="vacuum room mapping is not available on this hub")
        raw = await request.body()
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            raise HTTPException(400, detail="Data should be valid JSON.") from None
        if not isinstance(data, dict):
            raise HTTPException(400, detail="Data should be a JSON object.")
        vr.set_area_floors(data)
        return {"ok": True, "area_floors": data}

    @app.post("/hub/vacuum/rooms/{entity_id}/test_segment")
    async def vacuum_rooms_test_segment(entity_id: str, request: Request) -> dict[str, Any]:
        p = principal(request)
        if not p.is_admin:
            raise HTTPException(403, detail="Admin required")
        hub = runtime.hub
        raw = await request.body()
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            raise HTTPException(400, detail="Data should be valid JSON.") from None
        if not isinstance(data, dict):
            raise HTTPException(400, detail="Data should be a JSON object.")
        segment_id = data.get("segment_id")
        try:
            segment_id = int(segment_id)
        except (TypeError, ValueError):
            raise HTTPException(400, detail="segment_id must be an integer") from None
        origin = _origin_from_request(request, p)
        await hub.call_service(
            "vacuum", "clean_area",
            {"entity_id": entity_id, "segments": [segment_id]},
            origin=origin,
            source_device=(request.headers.get("x-jarvis-source-device")
                           or p.detail or None),
            caller_address=(request.client.host if request.client else None),
            caller_token=bearer(request.headers.get("authorization")),
        )
        return {"ok": True}

    @api.get("/api/")
    async def root(request: Request) -> dict[str, str]:
        principal(request)
        return {"message": "API running."}

    @api.get("/api/config")
    async def get_config(request: Request) -> dict[str, Any]:
        principal(request)
        return config_payload(runtime)

    @api.get("/api/states")
    async def get_states(request: Request) -> list[dict[str, Any]]:
        p = principal(request)
        return [s.as_dict() for s in hub.states.all() if p.may_view(s.entity_id)]

    @api.get("/api/states/{entity_id}")
    async def get_state(entity_id: str, request: Request) -> Response:
        p = principal(request)
        st = hub.states.get(entity_id)
        if st is None or not p.may_view(entity_id):
            return _error(404, "Entity not found.")
        return JSONResponse(st.as_dict())

    @api.post("/api/states/{entity_id}")
    async def set_state(entity_id: str, request: Request) -> Response:
        admin(request)
        body = await request.json()
        if not isinstance(body, dict) or "state" not in body:
            return _error(400, "No state specified.")
        existed = hub.states.get(entity_id) is not None
        st = hub.states.set(entity_id, body["state"], body.get("attributes") or {},
                            force=bool(body.get("force_update")))
        return JSONResponse(st.as_dict(), status_code=200 if existed else 201,
                            headers={"Location": f"/api/states/{entity_id}"})

    @api.get("/api/services")
    async def get_services(request: Request) -> list[dict[str, Any]]:
        principal(request)
        return hub.list_services()

    @api.post("/api/services/{domain}/{service}")
    async def call_service(domain: str, service: str, request: Request) -> Response:
        p = principal(request)
        raw = await request.body()
        try:
            data = json.loads(raw) if raw else {}
        except ValueError:
            return _error(400, "Data should be valid JSON.")
        if not isinstance(data, dict):
            return _error(400, "Data should be a JSON object.")
        refused = call_allowed(hub, p, domain, service, data)
        if refused:
            return _error(403, refused)
        want_response = "return_response" in request.query_params
        origin = _origin_from_request(request, p)
        source_device = (request.headers.get("x-jarvis-source-device")
                         or origin.detail or None)
        try:
            result = await hub.call_service(domain, service, data, return_response=want_response,
                                            origin=origin, source_device=source_device,
                                            caller_address=(request.client.host if request.client else None),
                                            caller_token=bearer(request.headers.get("authorization")))
        except DeviceUnavailable as exc:
            return _error(500, str(exc))
        except HubError as exc:
            return _error(exc.status, str(exc))
        except Exception as exc:
            log.exception("%s.%s failed", domain, service)
            return _error(500, f"{type(exc).__name__}: {exc}")
        changed = [s.as_dict() for s in result["changed_states"]]
        if want_response:
            return JSONResponse({"changed_states": changed, "service_response": jsonable(result["response"])})
        return JSONResponse(changed)

    @api.get("/api/events")
    async def list_events(request: Request) -> list[dict[str, Any]]:
        principal(request)
        return [{"event": "state_changed", "listener_count": 1}, {"event": "call_service", "listener_count": 1}]

    @api.get("/api/hub/journal")
    async def get_journal(request: Request, limit: int = 50) -> list[dict[str, Any]]:
        """The most recent service calls, newest first, with who asked for each.

        The origin comes from ``X-Jarvis-Origin`` (a person, a routine, a
        weather rule); the hub's own calls carry none.
        """
        admin(request)
        return list(reversed(hub.journal[-max(1, min(limit, 200)):]))

    @api.post("/api/events/{event_type}")
    async def fire_event(event_type: str, request: Request) -> dict[str, str]:
        admin(request)
        raw = await request.body()
        data = json.loads(raw) if raw else {}
        hub.bus.fire(event_type, data if isinstance(data, dict) else {})
        return {"message": f"Event {event_type} fired."}

    @api.get("/api/config/config_entries/entry")
    async def config_entries(request: Request, domain: str | None = None) -> list[dict[str, Any]]:
        principal(request)
        return [e.public() for e in hub.config_entries.values() if not domain or e.domain == domain]

    # HA serves its registries over the WebSocket only; Jarvis's older lookups ask for them over REST.
    @api.get("/api/config/device_registry/list")
    async def device_registry_rest(request: Request) -> list[dict[str, Any]]:
        principal(request)
        return [d.public() for d in hub.devices.values()]

    @api.get("/api/config/entity_registry")
    @api.get("/api/config/entity_registry/list")
    async def entity_registry_rest(request: Request) -> list[dict[str, Any]]:
        p = principal(request)
        return [registry_view(e, p) for e in hub.entities.values() if p.may_view(e.entity_id)]

    @api.post("/api/template")
    async def template(request: Request) -> Response:
        admin(request)
        body = await request.json()
        from services.homehub import templating

        try:
            out = templating.render(hub, body.get("template", ""), body.get("variables") or {})
        except Exception as exc:
            return _error(400, f"Error rendering template: {exc}")
        return PlainTextResponse(out)

    @api.get("/api/history/period")
    @api.get("/api/history/period/{start}")
    async def history(request: Request, start: str | None = None) -> Response:
        p = principal(request)
        q = request.query_params
        start_dt = parse_time(start) or datetime.now(UTC) - timedelta(days=1)
        end_dt = parse_time(q.get("end_time"))
        ids = [x.strip() for x in (q.get("filter_entity_id") or "").split(",") if x.strip()]
        minimal = "minimal_response" in q
        no_attrs = "no_attributes" in q
        changes_only = "significant_changes_only" in q and q.get("significant_changes_only") not in ("0", "false")
        found, truncated = await history_by_entity(runtime, ids or None, start_dt, end_dt, changes_only=changes_only,
                                                   start_state="skip_initial_state" not in q)
        by_entity = {eid: items for eid, items in found.items() if p.may_view(eid)}
        for eid in ids:
            if eid not in by_entity and p.may_view(eid) and (st := hub.states.get(eid)) is not None:
                by_entity[eid] = [st.as_dict()]
        out = []
        for _eid, items in by_entity.items():
            series = []
            for i, r in enumerate(items):
                if no_attrs:
                    r = {**r, "attributes": {}}
                if minimal and i > 0:
                    r = {"state": r["state"], "last_changed": r["last_changed"]}
                series.append(r)
            out.append(series)
        return JSONResponse(jsonable_encoder(out), headers={TRUNCATED_HEADER: "true"} if truncated else None)

    @api.get("/api/logbook")
    @api.get("/api/logbook/{start}")
    async def logbook(request: Request, start: str | None = None) -> Response:
        p = principal(request)
        q = request.query_params
        start_dt = parse_time(start) or datetime.now(UTC) - timedelta(days=1)
        end_dt = parse_time(q.get("end_time"))
        # Parse entity filter from entity_ids (comma-separated) or entity (single)
        raw_ids = q.get("entity_ids") or q.get("entity") or ""
        ids = [e.strip() for e in raw_ids.split(",") if e.strip()] or None
        rows, truncated = await asyncio.to_thread(runtime.store.history_page, ids, start_dt, end_dt,
                                                  changes_only=True)
        # Filter rows by visibility and logbook_continuous FIRST, then collect context_ids
        filtered_rows = []
        context_ids: set[str] = set()
        for r in rows:
            eid = r["entity_id"]
            if not p.may_view(eid):
                continue
            cur = hub.states.get(eid)
            if logbook_continuous(eid, r["attributes"]) or (cur is not None and logbook_continuous(eid, cur.attributes)):
                continue
            filtered_rows.append(r)
            cid = r.get("context_id")
            if cid:
                context_ids.add(cid)
        # One batched lookup for all context_ids
        by_context: dict[str, dict[str, Any] | None] = {}
        if context_ids:
            by_context = await asyncio.to_thread(
                runtime.store.device_events_for_contexts, context_ids)
        out = []
        for r in filtered_rows:
            eid = r["entity_id"]
            evt = by_context.get(r.get("context_id")) if r.get("context_id") else None
            row = {"when": r["last_changed"], "state": r["state"], "entity_id": eid,
                   "name": r["attributes"].get("friendly_name") or eid}
            if evt:
                row["context_user_id"] = evt.get("user")
                row["context_origin"] = evt.get("origin")
                row["context_kind"] = evt.get("kind")
                row["context_client"] = evt.get("client")
                row["context_source_device"] = evt.get("source_device")
                row["source_device"] = evt.get("source_device")
                row["context_automation_name"] = evt.get("automation_name")
                row["context_event_type"] = "call_service"
                row["context_domain"] = evt.get("domain")
                row["context_service"] = evt.get("service")
                targets = evt.get("entity_ids") or []
                row["context_entity_id"] = targets[0] if targets else eid
                row["context_name"] = r["attributes"].get("friendly_name") or eid
            else:
                # No command caused this change: someone used the device itself (a wall switch,
                # the garage remote, the lock's keypad). Say so, with the device it was.
                row["context_origin"] = "device"
                row["context_kind"] = "device"
                row["context_event_type"] = "state_changed"
                row["context_entity_id"] = eid
                row["context_name"] = r["attributes"].get("friendly_name") or eid
                if device_name := _entity_device_name(hub, eid):
                    row["context_source_device"] = device_name
                    row["source_device"] = device_name
            out.append(row)
        return JSONResponse(out, headers={TRUNCATED_HEADER: "true"} if truncated else None)

    @api.get("/hub/device_events")
    async def list_device_events(request: Request) -> Response:
        """Paged command-journal rows (newest first), filtered to devices the caller may view."""
        p = principal(request)
        q = request.query_params
        entity_id = q.get("entity_id") or None
        if entity_id is not None and not p.may_view(entity_id):
            return _error(403, "You cannot see that device.")
        try:
            limit = min(int(q.get("limit") or "100"), 1000)
            offset = int(q.get("offset") or "0")
        except ValueError:
            return _error(400, "limit and offset must be integers.")
        rows, truncated = await asyncio.to_thread(
            runtime.store.device_events_page,
            entity_id=entity_id, domain=q.get("domain") or None,
            service=q.get("service") or None, user=q.get("user") or None,
            kind=q.get("kind") or None, origin=q.get("origin") or None,
            start=q.get("start") or None, end=q.get("end") or None,
            limit=limit, offset=offset)
        rows = [r for r in rows
                if not r["entity_ids"] or all(p.may_view(e) for e in r["entity_ids"])]
        return JSONResponse({"events": rows, "truncated": truncated})

    @api.get("/hub/devices/{entity_id}/usage")
    async def device_usage_endpoint(entity_id: str, request: Request) -> Response:
        """Per-device usage summary from the same journal (who, how, when)."""
        p = principal(request)
        if not p.may_view(entity_id):
            return _error(403, "You cannot see that device.")
        q = request.query_params
        start = q.get("start") or None
        end = q.get("end") or None
        user = q.get("user") or None
        means = q.get("means") or q.get("client") or None
        ids = _entity_ids_for_device(hub, entity_id)
        summary = await asyncio.to_thread(runtime.store.device_usage, ids or [entity_id],
                                          user=user, means=means, start=start, end=end)
        summary["entity_id"] = entity_id
        return JSONResponse(summary)

    @api.get("/hub/device_events/query")
    async def device_events_query(request: Request) -> Response:
        """Merged timeline for Jarvis: command journal + history + camera evidence, with caveats."""
        p = principal(request)
        q = request.query_params
        entity = q.get("entity_id") or q.get("entity") or None
        device = q.get("device") or q.get("device_id") or None
        area = q.get("area") or None
        user = q.get("user") or q.get("who") or None
        kind = q.get("kind") or None
        start = parse_time(q.get("start"))
        end = parse_time(q.get("end"))
        if end is None:
            end = datetime.now(UTC)
        if start is None:
            start = end - timedelta(hours=24)
        limit = min(int(q.get("limit") or "200"), 500)
        entity_ids = await asyncio.to_thread(_resolve_query_entities, hub, entity, device, area)
        entity_ids = [eid for eid in entity_ids if p.may_view(eid)]
        if not entity_ids:
            return JSONResponse({"events": [], "caveats": ["No matching device was found or visible."], "start": start.isoformat(), "end": end.isoformat()})
        events = await asyncio.to_thread(_query_timeline, runtime, entity_ids, start, end, user, kind, limit)
        caveats = await asyncio.to_thread(_query_caveats, runtime, entity_ids, start)
        return JSONResponse({"events": events, "caveats": caveats, "start": start.isoformat(), "end": end.isoformat(), "entity_ids": entity_ids[:50]})

    @api.post("/hub/device_events/export")
    async def export_device_events(request: Request) -> Response:
        """Admin export of the command journal (JSON or CSV)."""
        p = admin(request)  # noqa: F841 (intentional auth side effect)
        raw = await request.body()
        body = json.loads(raw) if raw else {}
        if not isinstance(body, dict):
            body = {}
        q = request.query_params
        entity_id = body.get("entity_id") or q.get("entity_id") or None
        start = body.get("start") or q.get("start") or None
        end = body.get("end") or q.get("end") or None
        fmt = (body.get("format") or q.get("format") or "json").lower()
        rows = await asyncio.to_thread(runtime.store.device_events_export,
                                       entity_id=entity_id, start=start, end=end)
        if fmt == "csv":
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=[
                "id", "time", "domain", "service", "entity_ids", "data_summary", "context_id",
                "origin", "user", "source_device", "client", "kind", "automation_id",
                "automation_name", "trigger", "caller_address", "token"])
            writer.writeheader()
            for r in rows:
                rw = dict(r)
                rw["entity_ids"] = ",".join(rw.get("entity_ids") or [])
                writer.writerow(rw)
            return StreamingResponse(iter([buf.getvalue().encode()]), media_type="text/csv",
                                     headers={"Content-Disposition": 'attachment; filename="device_events.csv"'})
        return JSONResponse({"events": rows})

    @api.post("/hub/device_events/prune")
    async def prune_device_events_endpoint(request: Request) -> Response:
        """Admin-only explicit prune of journal rows older than ``before`` (ISO time). Nothing is automatic."""
        p = admin(request)  # noqa: F841 (intentional auth side effect)
        raw = await request.body()
        body = json.loads(raw) if raw else {}
        if not isinstance(body, dict):
            return _error(400, "Body should be a JSON object.")
        before = body.get("before")
        if not before:
            return _error(400, "before (ISO time) is required.")
        n = await asyncio.to_thread(runtime.store.prune_device_events, before)
        return JSONResponse({"pruned": n})

    async def _camera_driver(entity_id: str) -> tuple[Any, Any]:
        ent = hub.entities.get(entity_id)
        if ent is None or ent.domain != "camera":
            raise HTTPException(404, detail="Entity not found.")
        driver = hub.drivers.get(ent.config_entry_id or "")
        if driver is None or not hasattr(driver, "async_camera_image"):
            raise HTTPException(503, detail="Camera is not available")
        return driver, ent

    def _camera_auth(request: Request, entity_id: str) -> None:
        token = request.query_params.get("token")
        if token:
            ent = hub.entities.get(entity_id)
            driver = hub.drivers.get(ent.config_entry_id or "") if ent is not None else None
            valid = set(driver.access_tokens(entity_id)) if driver is not None and hasattr(driver, "access_tokens") \
                else set()
            st = hub.states.get(entity_id)
            if st is not None and st.attributes.get("access_token"):
                valid.add(st.attributes["access_token"])
            if any(secret_matches(token, v) for v in valid):
                return
        if not principal(request).may_view(entity_id):
            raise HTTPException(404, detail="Entity not found.")

    @api.api_route("/api/tts_proxy/{name}", methods=["GET", "HEAD"])
    async def tts_proxy(name: str, request: Request) -> Response:
        """Spoken audio for a speaker; the unguessable token is the credential, as in HA.

        Speakers probe with HEAD and fetch in pieces with ``Range``, so both are answered properly.
        """
        from services.common.audio_clip import clip_response
        from services.homehub import tts

        audio = tts.clip(name.rsplit(".", 1)[0])
        if audio is None:
            return _error(404, "Not found")
        return clip_response(audio, "audio/wav", request.headers.get("range"), head=request.method == "HEAD",
                             headers={"Cache-Control": "no-store"})

    @api.api_route("/api/tts_stream/{name}", methods=["GET", "HEAD"])
    async def tts_stream(name: str, request: Request) -> Response:
        """A spoken reply that grows a sentence at a time (``tts.ClipStream``), as one WAV.

        A voice satellite starts playing it while the rest of the answer is still being written. The
        unguessable token is the credential, as for ``/api/tts_proxy/``. No ``Range``: the length is
        not known until the reply ends.
        """
        from services.homehub import tts

        clip_stream = tts.stream(name.rsplit(".", 1)[0])
        if clip_stream is None or (clip_stream.closed and clip_stream.empty):
            return _error(404, "Not found")
        headers = {"Cache-Control": "no-store"}
        if request.method == "HEAD":
            return Response(b"", media_type="audio/wav", headers=headers)
        return StreamingResponse(clip_stream.body(), media_type="audio/wav", headers=headers)

    @api.api_route("/api/wake_models/{token}/{filename}", methods=["GET", "HEAD"])
    async def wake_model_file(token: str, filename: str, request: Request) -> Response:
        """A household wake word model for ESPHome satellites; the unguessable token is the credential."""
        import secrets

        from services.homehub import hassmic

        if not _is_lan_client(request):
            return _error(404, "Not found")
        m = re.fullmatch(r"([a-z0-9][a-z0-9_-]{0,39})\.(json|tflite)", filename)
        if not m or not secrets.compare_digest(token, hassmic.wake_models_token(hub)):
            return _error(404, "Not found")
        model_id, ext = m.group(1), m.group(2)
        local_dir = hassmic.local_wake_models_dir(hub)
        if not local_dir:
            return _error(404, "Not found")
        jpath = os.path.join(local_dir, f"{model_id}.json")
        if not os.path.isfile(jpath):
            return _error(404, "Not found")
        try:
            manifest = await asyncio.to_thread(hassmic._read, jpath)
            doc = hassmic.validate_manifest(model_id, manifest)
            model_name = hassmic.validate_model_filename(doc.get("model") or f"{model_id}.tflite")
            if ext == "json":
                # Keep the manifest self-contained in this folder (ESPHome resolves the model relative to it).
                out = {**doc, "model": model_name}
                body = json.dumps(out, separators=(",", ":")).encode()
                media_type = "application/json"
            else:
                if filename != model_name:
                    return _error(404, "Not found")
                mpath = os.path.join(local_dir, model_name)
                if not os.path.isfile(mpath):
                    return _error(404, "Not found")
                body = await asyncio.to_thread(hassmic._read, mpath)
                if not hassmic.is_tflite(body) or len(body) > hassmic.MODEL_MAX_BYTES:
                    return _error(404, "Not found")
                media_type = "application/octet-stream"
        except hassmic.HassmicError:
            return _error(404, "Not found")
        headers = {"Cache-Control": "no-store"}
        if request.method == "HEAD":
            return Response(b"", media_type=media_type, headers=headers)
        return Response(body, media_type=media_type, headers=headers)

    @api.api_route("/api/esphome/ffmpeg_proxy/{device}/{name}", methods=["GET", "HEAD"])
    async def esphome_ffmpeg_proxy(device: str, name: str, request: Request) -> Response:
        """Audio converted to the format an ESPHome media player asked for (``esphome_audio.py``).

        The unguessable token is the credential, as for ``/api/tts_proxy/`` and in HA.
        """
        from services.homehub import esphome_audio

        conv = esphome_audio.PROXY.lookup(device, name)
        if conv is None:
            return _error(404, "Not found")
        headers = {"Cache-Control": "no-store"}
        media_type = conv.fmt.content_type
        if request.method == "HEAD":
            return Response(b"", media_type=media_type, headers=headers)
        try:
            if conv.source_url is None:
                return Response(await esphome_audio.PROXY.clip_audio(conv), media_type=media_type, headers=headers)
            stream = await esphome_audio.PROXY.open_stream(conv)
        except esphome_audio.ProxyError as exc:
            return _error(exc.status, exc.message)
        return esphome_audio.stream_response(stream, media_type, headers)

    @api.post("/hub/esphome/audio_url")
    async def esphome_audio_url(request: Request) -> Response:
        """A proxy URL for a node the caller talks to itself (execution's alarm and timer alerts).

        ``{"device", "url", "formats": [MediaPlayerSupportedFormat fields], "announcement"}`` ->
        ``{"url", "proxied"}``; the URL comes back unchanged when no format applies. Admins only.
        """
        admin(request)
        from services.homehub import esphome_audio

        try:
            body = await request.json()
        except ValueError:
            return _error(400, "Data should be valid JSON.")
        if not isinstance(body, dict) or not str(body.get("url") or ""):
            return _error(400, "url is required")
        device = str(body.get("device") or "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", device):
            return _error(400, "device must be 1 to 64 letters, digits, '-' or '_'")
        try:
            formats = [esphome_audio.AudioFormat.from_dict(f) for f in body.get("formats") or []]
        except (TypeError, ValueError, AttributeError):
            return _error(400, "formats must be a list of {format, sample_rate, num_channels, sample_bytes, purpose}")
        url = str(body["url"])
        out = esphome_audio.proxied_url(device, url, formats, announcement=bool(body.get("announcement")))
        return JSONResponse({"url": out, "proxied": out != url})

    @api.post("/api/tts_get_url")
    async def tts_get_url(request: Request) -> Response:
        """HA's "speak this and hand me a URL" (Music Assistant's text announcements use it)."""
        principal(request)
        from services.homehub import tts

        try:
            body = await request.json()
        except ValueError:
            return _error(400, "Data should be valid JSON.")
        if not isinstance(body, dict) or not str(body.get("message") or "").strip():
            return _error(400, "message is required")
        if not (body.get("engine_id") or body.get("platform")):
            return _error(400, "Must specify 'engine_id'")
        options = body.get("options") if isinstance(body.get("options"), dict) else {}
        try:
            url = await tts.make_clip(str(body["message"]), options.get("voice"))
        except HubError as exc:
            return _error(exc.status, str(exc))
        return JSONResponse({"url": url, "path": "/api/tts_proxy/" + url.rsplit("/api/tts_proxy/", 1)[1]})

    @api.get("/api/camera_proxy/{entity_id}")
    async def camera_proxy(entity_id: str, request: Request) -> Response:
        _camera_auth(request, entity_id)
        driver, ent = await _camera_driver(entity_id)
        try:
            image = await driver.async_camera_image(ent)
        except Exception as exc:
            return _error(500, f"Error getting image: {exc}")
        if not image:
            return _error(500, "Camera returned no image")
        return Response(image, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @api.get("/api/image_proxy/{entity_id}")
    async def image_proxy(entity_id: str, request: Request) -> Response:
        """HA's image entity picture: the state's rotating ``access_token`` or a signed-in caller."""
        _camera_auth(request, entity_id)
        ent = hub.entities.get(entity_id)
        if ent is None or ent.domain != "image" or ent.disabled_by:
            return _error(404, "Entity not found.")
        driver = hub.drivers.get(ent.config_entry_id or "")
        if driver is None or not hasattr(driver, "async_image"):
            return _error(503, "Image is not available")
        try:
            body, content_type = await driver.async_image(ent)
        except HubError as exc:
            return _error(exc.status, str(exc))
        return Response(body, media_type=content_type, headers={"Cache-Control": "no-store"})

    @api.get("/api/camera_proxy_stream/{entity_id}")
    async def camera_stream(entity_id: str, request: Request) -> Response:
        _camera_auth(request, entity_id)
        driver, ent = await _camera_driver(entity_id)
        if hasattr(driver, "async_open_mjpeg_stream"):
            # The camera's own MJPEG, relayed: its full frame rate, not one snapshot a second.
            try:
                ctype, chunks = await driver.async_open_mjpeg_stream(ent)
            except Exception as exc:
                log.info("%s: relaying the camera's stream failed, sending snapshots instead: %s", entity_id, exc)
            else:
                return StreamingResponse(chunks, media_type=ctype, headers=_NO_STORE)
        try:
            first = await driver.async_camera_image(ent)
        except Exception as exc:
            return _error(503, f"Camera is not available: {exc}")
        if not first:
            return _error(503, "Camera returned no image")
        interval = float(getattr(driver, "snapshot_interval", 1.0) or 1.0)
        return StreamingResponse(_snapshot_frames(request, driver, ent, first, interval),
                                 media_type=f"multipart/x-mixed-replace; boundary={_BOUNDARY}", headers=_NO_STORE)

    # -- the hub's own camera API (Jarvis's Cameras page, through the gateway) --------
    def _camera_entities() -> list[Any]:
        return sorted((e for e in hub.entities.values() if e.domain == "camera" and not e.disabled_by),
                      key=lambda e: e.entity_id)

    def _supports_recordings(driver: Any, ent: Any) -> bool:
        if driver is None or not hasattr(driver, "async_list_recordings") \
                or not hasattr(driver, "async_open_recording"):
            return False
        check = getattr(driver, "supports_recordings", None)
        return bool(check(ent)) if callable(check) else True

    def _recordings_of(ent: Any) -> Any:
        """Who keeps this camera's recordings: the camera itself (Reolink), or the hub's motion recorder."""
        driver = hub.drivers.get(ent.config_entry_id or "")
        if _supports_recordings(driver, ent):
            return driver
        return camera_recording.recorder_for(hub, ent.entity_id)

    def _camera_summary(ent: Any) -> dict[str, Any]:
        driver = hub.drivers.get(ent.config_entry_id or "")
        st = hub.states.get(ent.entity_id)
        live: list[str] = []
        if driver is not None and hasattr(driver, "async_camera_image"):
            live = ["snapshot", "mjpeg"]
        out: dict[str, Any] = {
            "entity_id": ent.entity_id,
            "name": (st.attributes.get("friendly_name") if st is not None else None) or hub.friendly_name(ent),
            "area": hub.area_name(ent.entity_id),
            "platform": ent.platform,
            "state": st.state if st is not None else "unavailable",
            "recordings": _recordings_of(ent) is not None,
            "live": live,
            # "camera" when the stream is the camera's own video, "snapshots" when it is built from stills.
            "stream": "camera" if driver is not None and hasattr(driver, "async_open_mjpeg_stream") else "snapshots",
            "snapshot_interval": float(getattr(driver, "snapshot_interval", 1.0) or 1.0) if driver else None,
            # Clockwise degrees to turn the picture by, for a camera mounted on its side or upside down.
            "rotation": camera_rotation(ent),
        }
        out.update(live_video.camera_summary(hub, ent.entity_id))  # "realtime" when go2rtc can play it
        info = getattr(driver, "camera_info", None)
        if callable(info):
            with contextlib.suppress(Exception):
                out.update({k: v for k, v in (info(ent) or {}).items() if k not in out})
        return out

    @api.get("/api/homehub/cameras")
    async def homehub_cameras(request: Request) -> list[dict[str, Any]]:
        principal(request)
        return [_camera_summary(e) for e in _camera_entities()]

    @api.get("/api/homehub/hidden_entities")
    async def homehub_hidden(request: Request) -> dict[str, Any]:
        """Entities left out of what people and Jarvis browse (hidden, or on a hidden device; duplicates.py).

        They still work: Jarvis drops them from its lists, caches and pickers, never from a command naming one.
        """
        principal(request)
        return {"entity_ids": hub.hidden_entity_ids()}

    @api.get("/api/homehub/exposed_entities")
    async def homehub_exposed(request: Request, entity_id: str | None = None) -> dict[str, Any]:
        """What voice and chat may control (``exposure.py``): one entity's answer, or the whole list."""
        from services.homehub import exposure

        principal(request)
        if entity_id is not None:
            ent = hub.entities.get(entity_id)
            st = hub.states.get(entity_id)
            name = hub.friendly_name(ent) if ent is not None else (st.attributes.get("friendly_name") if st else None)
            # ``name``: what Jarvis says when it has to refuse (never the entity id).
            return {"entity_id": entity_id, "exposed": exposure.is_exposed(hub, entity_id), "name": name}
        return {"assistant": exposure.ASSISTANT, "entity_ids": exposure.exposed_entities(hub)}

    def _recording_driver(entity_id: str) -> tuple[Any, Any]:
        ent = hub.entities.get(entity_id)
        if ent is None or ent.domain != "camera" or ent.disabled_by:
            raise HTTPException(404, detail="Entity not found.")
        driver = _recordings_of(ent)
        if driver is None:
            raise HTTPException(404, detail="This camera has no recordings")
        return driver, ent

    @api.get("/api/homehub/cameras/{entity_id}/recordings")
    async def homehub_recordings(entity_id: str, request: Request) -> Response:
        principal(request)
        driver, ent = _recording_driver(entity_id)
        q = request.query_params
        end = parse_time(q.get("end")) or datetime.now(UTC)
        start = parse_time(q.get("start")) or end - timedelta(days=1)
        if start >= end:
            return _error(400, "start must be before end")
        if end - start > MAX_RECORDING_RANGE:
            return _error(400, f"The range is longer than {MAX_RECORDING_RANGE.days} days")
        try:
            items = await driver.async_list_recordings(ent, start, end)
        except HubError as exc:
            return _error(exc.status, str(exc))
        except Exception as exc:
            log.exception("listing recordings of %s failed", entity_id)
            return _error(500, f"{type(exc).__name__}: {exc}")
        items = sorted(items, key=lambda r: str(r.get("start") or ""), reverse=True)
        return JSONResponse({"entity_id": entity_id, "start": start.isoformat(), "end": end.isoformat(),
                             "recordings": jsonable(items)})

    @api.get("/api/homehub/cameras/{entity_id}/recordings/play")
    async def homehub_recording_play(entity_id: str, request: Request) -> Response:
        principal(request)
        driver, ent = _recording_driver(entity_id)
        file = request.query_params.get("file") or ""
        if not file:
            return _error(400, "file is required")
        try:
            rec = await driver.async_open_recording(ent, file, range_header=request.headers.get("range"))
        except HubError as exc:
            return _error(exc.status, str(exc))
        except Exception as exc:
            log.exception("opening recording %s of %s failed", file, entity_id)
            return _error(500, f"{type(exc).__name__}: {exc}")
        headers = {**rec.headers, "Cache-Control": "private, no-store"}
        headers.setdefault("Accept-Ranges", "bytes" if rec.status == 206 or "Content-Range" in headers else "none")
        return StreamingResponse(rec.body, status_code=rec.status, media_type=rec.content_type, headers=headers)

    # -- hub administration (internal secret / HA admin only) -----------------------
    @app.get("/hub/status")
    async def hub_status(request: Request) -> dict[str, Any]:
        admin(request)
        engine = runtime.automations
        return {
            "entries": runtime.entry_status(),
            "automations": engine.status() if engine is not None and hasattr(engine, "status") else [],
            "import": runtime.store.get_kv("import_report"),
            "counts": {t: await asyncio.to_thread(runtime.store.count, t) for t in ("config_entries", "devices", "entities", "areas",
                                                            "history", "automations", "refresh_tokens")},
        }

    @app.get("/hub/music_assistant/sendspin/{device_id}")
    async def hub_sendspin_info(device_id: str, request: Request) -> Response:
        """One satellite's Music Assistant Sendspin address and whether its pairing token is ready."""
        admin(request)
        from services.homehub import music_assistant_server

        include = request.query_params.get("include_token", "").lower() in ("1", "true", "yes")
        try:
            body = await music_assistant_server.sendspin_pairing_info(runtime.hub, device_id, include_token=include)
        except music_assistant_server.SendspinError as exc:
            return _error(exc.status, str(exc))
        return JSONResponse(body)

    @app.post("/hub/music_assistant/sendspin/{device_id}/pair")
    async def hub_sendspin_pair(device_id: str, request: Request) -> Response:
        """Ask the connected Music Assistant to pair one satellite's Sendspin provider."""
        admin(request)
        from services.homehub import music_assistant_server

        try:
            body = await music_assistant_server.pair_sendspin_device(runtime.hub, device_id)
        except music_assistant_server.SendspinError as exc:
            return _error(exc.status, str(exc))
        return JSONResponse(body)

    @app.post("/hub/import")
    async def hub_import(request: Request) -> dict[str, Any]:
        admin(request)
        body = await request.json()
        hook = hooks.get("import")
        if hook is None:
            raise HTTPException(503, detail="import is not available")
        return await hook(path=body.get("path"), history_days=int(body.get("history_days") or 0))

    @app.post("/hub/entries/{entry_id}/reload")
    async def hub_reload(entry_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        entry = hub.config_entries.get(entry_id)
        if entry is None:
            raise HTTPException(404, detail="Config entry not found")
        if entry.disabled_by:
            return JSONResponse({"status": "error", "message": f"{entry.title} is disabled; enable it first"},
                                status_code=409)
        await runtime.stop_entry(entry_id)
        runtime.start_entry(entry)
        return {"entry_id": entry_id, "state": "reloading"}

    @app.patch("/hub/entries/{entry_id}/options")
    async def hub_options(entry_id: str, request: Request) -> dict[str, Any]:
        """Change an entry's options (e.g. a device's new IP) and reload it."""
        admin(request)
        entry = hub.config_entries.get(entry_id)
        if entry is None:
            raise HTTPException(404, detail="Config entry not found")
        patch = await request.json()
        if not isinstance(patch, dict):
            raise HTTPException(400, detail="options must be an object")
        from services.common import hub_settings
        from services.homehub import entries as entries_mod

        try:
            entries_mod.check_option_keys(entry, patch)
            entries_mod.check_option_values(entry, patch, runtime.hub)
        except entries_mod.EntryError as exc:
            raise HTTPException(exc.status, detail=str(exc)) from None
        for k, v in patch.items():
            if v is None:
                entry.options.pop(k, None)
            else:
                entry.options[k] = v
        runtime.store.save_config_entry(entry)
        answer = {"entry_id": entry_id, "options": entry.options}
        if entry.disabled_by:
            # Saved for when it is turned back on; a disabled entry is never started.
            answer["state"] = entry.state
        else:
            await runtime.stop_entry(entry_id)
            runtime.start_entry(entry)
            answer["state"] = "reloading"
        not_kept = hub_settings.kept_options(patch, answer)
        if not_kept:
            # The driver read the option back as another value (or dropped it): say so, do not answer "saved".
            answer["not_kept"] = not_kept
        return answer

    # -- household wake word models (admin) -------------------------------------------------
    @app.get("/hub/wake_models")
    async def hub_wake_models(request: Request) -> dict[str, Any]:
        admin(request)
        from services.homehub import hassmic

        cache = hassmic.wake_model_cache(hub)
        return {"models": await cache.available_models()}

    @app.get("/hub/wake_models/{model_id}/satellite_url")
    async def hub_wake_model_satellite_url(model_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        from services.homehub import hassmic

        if not hassmic.MODEL_ID.match(model_id):
            raise HTTPException(400, detail="Invalid model id")
        cache = hassmic.wake_model_cache(hub)
        if not cache.is_local(model_id):
            raise HTTPException(404, detail="Local wake word model not found")
        from services.homehub import tts

        token = hassmic.wake_models_token(hub)
        path = f"/api/wake_models/{token}/{model_id}.json"
        try:
            base = tts._base_url()
        except Exception as exc:
            raise HTTPException(503, detail=f"HomeHub LAN address is not configured: {exc}") from None
        return {"model_id": model_id, "path": path, "url": base + path}

    @app.post("/hub/wake_models/upload")
    async def hub_wake_model_upload(request: Request) -> dict[str, Any]:
        admin(request)
        from services.homehub import hassmic

        form = await request.form()
        model_id = str(form.get("model_id") or "").strip()
        manifest_up = form.get("manifest")
        model_up = form.get("model") or form.get("tflite")
        if not hasattr(manifest_up, "read") or not hasattr(model_up, "read"):
            raise HTTPException(400, detail="Upload both manifest (.json) and model (.tflite) files")
        manifest_name = str(getattr(manifest_up, "filename", "") or "")
        if not model_id:
            # "<id>.json" or "<id>.<something>.json" -> model id from the manifest filename
            base = os.path.basename(manifest_name)
            model_id = base[:-5] if base.endswith(".json") else base
        if not hassmic.MODEL_ID.match(model_id):
            raise HTTPException(400, detail="Invalid model id")
        manifest = await manifest_up.read()
        model = await model_up.read()
        try:
            doc = hassmic.validate_manifest(model_id, manifest)
        except hassmic.HassmicError as exc:
            raise HTTPException(400, detail=str(exc)) from None
        model_name = hassmic.validate_model_filename(doc.get("model") or f"{model_id}.tflite")
        if len(model) > hassmic.MODEL_MAX_BYTES or not hassmic.is_tflite(model):
            raise HTTPException(400, detail="model.tflite is not a TensorFlow Lite model or is over 1 MiB")
        local_dir = hassmic.local_wake_models_dir(hub)
        if not local_dir:
            raise HTTPException(503, detail="HomeHub has no data directory for wake word models")
        os.makedirs(local_dir, exist_ok=True)
        jpath = os.path.join(local_dir, f"{model_id}.json")
        mpath = os.path.join(local_dir, model_name)
        await asyncio.to_thread(hassmic.WakeModelCache._write, jpath, manifest)
        await asyncio.to_thread(hassmic.WakeModelCache._write, mpath, model)
        # A replaced model must not be served from a stale download cache.
        cache = hassmic.wake_model_cache(hub)
        cache.forget(model_id)
        return {"status": "ok", "model_id": model_id, "wake_word": doc.get("wake_word"), "model": model_name}

    @app.delete("/hub/wake_models/{model_id}")
    async def hub_wake_model_delete(model_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        from services.homehub import hassmic

        if not hassmic.MODEL_ID.match(model_id):
            raise HTTPException(400, detail="Invalid model id")
        local_dir = hassmic.local_wake_models_dir(hub)
        if not local_dir:
            raise HTTPException(404, detail="Local wake word model not found")
        jpath = os.path.join(local_dir, f"{model_id}.json")
        if not os.path.isfile(jpath):
            raise HTTPException(404, detail="Local wake word model not found")
        # Remove the manifest and the tflite it names (if safe), plus any same-id tflite.
        try:
            doc = hassmic.validate_manifest(model_id, await asyncio.to_thread(hassmic._read, jpath))
            model_name = hassmic.validate_model_filename(doc.get("model") or f"{model_id}.tflite")
        except hassmic.HassmicError:
            model_name = f"{model_id}.tflite"
        for name in {f"{model_id}.json", model_name, f"{model_id}.tflite"}:
            with contextlib.suppress(FileNotFoundError):
                os.remove(os.path.join(local_dir, name))
        hassmic.wake_model_cache(hub).forget(model_id)
        return {"status": "ok", "model_id": model_id}

    app.include_router(api)
    app.include_router(discovery_api.build_router(runtime, auth))
    app.include_router(automation_api.build_router(runtime, auth))
    app.include_router(entries_api.build_router(runtime, auth))
    app.include_router(registries_api.build_router(runtime, auth))
    app.include_router(hardware_api.build_router(runtime, auth))
    app.include_router(capabilities_api.build_router(runtime, auth))
    app.include_router(live_video_api.build_router(runtime, auth))  # real-time camera video (go2rtc)
    app.include_router(camera_recording_api.build_router(runtime, auth))  # motion recording to Nextcloud
    app.include_router(camera_state_sensor_api.build_router(runtime, auth))  # open/closed from a camera picture
    app.include_router(statistics_api.build_router(runtime, auth))  # long-term statistics, energy
    app.include_router(recorder.build_router(runtime, auth))  # recorder settings, size report (admins)
    app.include_router(dashboard_api.build_router(runtime, auth))  # Jarvis's Home/Climate pages
    app.include_router(ha_auth_api.build_router(runtime, auth))  # also starts the login providers
    app.include_router(users_api.build_router(runtime, auth))  # hub users and login providers (admins)
    app.include_router(mobile_app_api.build_router(runtime, auth))
    app.include_router(prune_api.build_router(runtime, auth))  # /hub/prune/plan, /hub/prune/apply
    app.include_router(archive_api.build_router(runtime, auth))  # archived devices (device_archive.py)
    app.include_router(service_logins_api.build_router(runtime, auth))  # service logins, Music Assistant link
    app.include_router(voice_api.build_router(runtime, auth))  # voice satellites (voice_pipeline.py)
    app.include_router(wake_calibration_api.build_router(runtime, auth))  # Echo wake word calibration (wake_calibration.py)
    app.include_router(restarts_api.build_router(runtime, auth))  # ESPHome restarts (esphome_restarts.py)
    app.include_router(hassmic_health_api.build_router(runtime, auth))  # Echo health (hassmic_health.py)
    app.include_router(esphome_logs_api.build_router(runtime, auth))  # ESPHome live logs (esphome_logs.py)
    app.include_router(conversation.build_router(runtime, auth))  # sentence triggers, asked by Jarvis first
    app.include_router(matter_ble.build_router(runtime, auth))  # the household Wi-Fi for new Matter devices
    app.include_router(bluetooth_api.build_router(runtime, auth))  # Bluetooth scanners, devices, room map
    app.include_router(helpers_api.build_router(runtime, auth))  # HA's helpers
    app.include_router(light_groups_api.build_router(runtime, auth))  # light groups
    app.include_router(tasmota_templates_api.build_router(runtime, auth))  # Tasmota templates

    from services.homehub import echo_dropin_bridge as _echo_dropin_bridge
    from services.homehub import hassmic

    bridge = _echo_dropin_bridge.EchoDropInBridge()
    try:
        bridge.load_network_key_from_env()
        log.info("echo drop-in network key loaded from HOMEHUB_ECHO_MESH_KEY")
    except _echo_dropin_bridge.DropInBridgeError:
        # Explicit env override is unset: fall back to HomeHub's sealed hassmic store
        # (never log the key itself, only that it was loaded).
        try:
            net_key = hassmic.Authority.for_hub(runtime.hub).net_key
            bridge.set_network_key(net_key)
            log.info("echo drop-in network key loaded from sealed store")
        except Exception as exc:  # HassmicError (store unreadable/damaged) or DropInBridgeError (bad key length)
            # Neither env nor sealed store is available; the bridge stays unconfigured.
            log.warning("echo drop-in network key not available from env or sealed store: %s", exc)
    app.state.echo_dropin_bridge = bridge
    runtime.hub.echo_dropin_bridge = bridge

    from services.homehub.drivers.jarvis_kiosk import JarvisKioskHub

    jarvis_kiosk = JarvisKioskHub(runtime.hub)
    jarvis_kiosk.ensure_driver()
    runtime.jarvis_kiosk = jarvis_kiosk
    app.state.jarvis_kiosk = jarvis_kiosk

    from services.homehub.echo_tunnel import EchoTunnelManager

    runtime.hub.echo_tunnels = EchoTunnelManager()
    app.state.echo_tunnel_manager = runtime.hub.echo_tunnels

    def _ws_authenticate(websocket: WebSocket) -> Principal | None:
        token = bearer(websocket.headers.get("authorization")) or websocket.headers.get("x-internal-secret")
        if not token:
            token = websocket.query_params.get("token")
        return auth.authenticate(token)

    @app.get("/hub/echo_dropin/status")
    async def echo_dropin_status(request: Request) -> dict[str, Any]:
        admin(request)
        return bridge.status()

    @app.post("/hub/echo_dropin/hangup/{call_id}")
    async def echo_dropin_hangup(call_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        try:
            session = await bridge.end_call(call_id)
        except KeyError:
            raise HTTPException(404, detail="Unknown call_id") from None
        return {
            "call_id": session.call_id.hex(),
            "state": session.state,
            "reason": session.reason,
        }

    @app.websocket("/hub/echo_dropin/ws/{node}")
    async def echo_dropin_ws(websocket: WebSocket, node: str) -> None:
        principal = _ws_authenticate(websocket)
        if principal is None:
            await websocket.close(code=1008, reason="Unauthorized")
            return
        await websocket.accept()
        try:
            try:
                bridge.require_network_key()
            except _echo_dropin_bridge.DropInBridgeError as exc:
                await websocket.close(code=1011, reason=str(exc)[:120])
                return
            try:
                peer = bridge.get_peer(node)
            except _echo_dropin_bridge.DropInBridgeError as exc:
                await websocket.close(code=1008, reason=str(exc)[:120])
                return
            transport = _echo_dropin_bridge.WebSocketOpusTransport(websocket)
            try:
                session = await bridge.start_call(node, transport)
            except _echo_dropin_bridge.DropInBridgeError as exc:
                msg = str(exc)
                code = 1008 if "busy" in msg or "unknown" in msg else 1011
                await websocket.close(code=code, reason=msg[:120])
                with contextlib.suppress(Exception):
                    await transport.close()
                return
            await websocket.send_json({"type": "connected", "call_id": session.call_id.hex(), "node": peer.node})
            try:
                await session.wait_ended()
            finally:
                with contextlib.suppress(Exception):
                    if session.state != "ended":
                        await session.hangup("websocket_closed")
        except WebSocketDisconnect:
            return
        except Exception as exc:
            log.exception("echo drop-in websocket failed for node %s", node)
            with contextlib.suppress(Exception):
                await websocket.close(code=1011, reason=f"echo drop-in failed: {type(exc).__name__}"[:120])

    @app.get("/hub/kiosk/devices")
    async def kiosk_devices(request: Request) -> list[dict[str, Any]]:
        """Connected/registered Jarvis kiosk satellites (any authenticated caller may read)."""
        principal(request)
        return jarvis_kiosk.devices_list()

    @app.websocket("/hub/kiosk/ws")
    async def kiosk_ws(websocket: WebSocket) -> None:
        """Authenticated kiosk satellite WebSocket (bearer / X-Internal-Secret / ?token=)."""
        principal = _ws_authenticate(websocket)
        if principal is None:
            await websocket.close(code=1008, reason="Unauthorized")
            return
        await websocket.accept()
        await jarvis_kiosk.handle_connection(websocket)

    # ---- Echo Tunnel Routes ----

    #: Two admins at once must not lose each other's token or bring a revoked one back.
    echo_tunnel_tokens_lock = asyncio.Lock()

    def _echo_tunnel_stored_hash(node: str) -> str | None:
        """The stored sha256 hex for this node's device token, or None when it has none."""
        tokens = runtime.store.get_kv(ECHO_TUNNEL_TOKENS_KV, {})
        if isinstance(tokens, dict):
            value = tokens.get(node)
            return value if isinstance(value, str) else None
        return None

    @app.post("/hub/echo_tunnel/tokens/{node}")
    async def echo_tunnel_token_create(node: str, request: Request) -> dict[str, Any]:
        """Mint this Echo's own tunnel token, returned once and stored only as a sha256 hex.

        The only time the token leaves the hub; replaces any previous token for the node.
        """
        admin(request)
        if not _ECHO_TUNNEL_NODE_RE.match(node or ""):
            raise HTTPException(404, detail="Unknown node")
        token = secrets.token_urlsafe(32)
        async with echo_tunnel_tokens_lock:
            tokens = runtime.store.get_kv(ECHO_TUNNEL_TOKENS_KV, {})
            if not isinstance(tokens, dict):
                tokens = {}
            tokens[node] = _echo_tunnel_token_hash(token)
            await asyncio.to_thread(runtime.store.set_kv, ECHO_TUNNEL_TOKENS_KV, tokens)
        return {"node": node, "token": token}

    @app.delete("/hub/echo_tunnel/tokens/{node}")
    async def echo_tunnel_token_delete(node: str, request: Request) -> dict[str, Any]:
        """Revoke this node's device token."""
        admin(request)
        async with echo_tunnel_tokens_lock:
            tokens = runtime.store.get_kv(ECHO_TUNNEL_TOKENS_KV, {})
            if not isinstance(tokens, dict):
                tokens = {}
            revoked = node in tokens
            if revoked:
                del tokens[node]
                await asyncio.to_thread(runtime.store.set_kv, ECHO_TUNNEL_TOKENS_KV, tokens)
        return {"revoked": revoked}

    @app.get("/hub/echo_tunnel/tokens")
    async def echo_tunnel_token_list(request: Request) -> dict[str, Any]:
        """The nodes that have a device token; never the tokens or their hashes."""
        admin(request)
        tokens = runtime.store.get_kv(ECHO_TUNNEL_TOKENS_KV, {})
        nodes = sorted(tokens.keys()) if isinstance(tokens, dict) else []
        return {"nodes": nodes}

    @app.get("/hub/echo_tunnel/status")
    async def echo_tunnel_status(request: Request) -> dict[str, Any]:
        """Admin/internal status of active echo tunnels."""
        admin(request)
        return await app.state.echo_tunnel_manager.status()

    @app.post("/hub/echo_tunnel/disconnect/{node}")
    async def echo_tunnel_disconnect(node: str, request: Request) -> dict[str, Any]:
        """Admin/internal disconnect a tunnel by node name."""
        admin(request)
        ok = await app.state.echo_tunnel_manager.disconnect(node)
        return {"disconnected": ok}

    @app.websocket("/hub/echo_tunnel/ws/{node}")
    async def echo_tunnel_ws(websocket: WebSocket, node: str) -> None:
        """WebSocket endpoint for the echo reverse WSS tunnel.

        Auth: an admin/internal principal (as elsewhere), OR a per-device token whose sha256
        matches the hash stored for this node. Device tokens come only from the Authorization
        header, never ``?token=``; a token for another node, a revoked token, or none closes 1008.
        Protocol: binary frames with 1-byte type header (0x01=OPEN, 0x02=DATA, 0x03=CLOSE,
        0x04=PING, 0x05=PONG). Multiplexes TCP connections on 127.0.0.1:local_port
        over this WS link, exposing ESPHome API (:26053) over HTTPS/WSS 443.
        """
        principal = _ws_authenticate(websocket)
        if not (principal is not None and principal.is_admin):
            header_token = bearer(websocket.headers.get("authorization"))
            stored = _echo_tunnel_stored_hash(node)
            if not (header_token and stored
                    and hmac.compare_digest(_echo_tunnel_token_hash(header_token), stored)):
                await websocket.close(code=1008, reason="Unauthorized")
                return

        # Validate node name regex
        if not _ECHO_TUNNEL_NODE_RE.match(node or ""):
            await websocket.close(code=1008, reason="Invalid node name")
            return

        await websocket.accept()

        manager: EchoTunnelManager = app.state.echo_tunnel_manager

        try:
            # Register the tunnel (binds TCP server, sends OPEN frame)
            local_port = await manager.register_tunnel(node, websocket)
            log.info("Echo tunnel WS accepted for node=%s local_port=%s", node, local_port)

            # Handle incoming frames in a loop
            while True:
                data = await websocket.receive_bytes()
                try:
                    manager.decode_frame(data)
                except Exception as exc:
                    log.warning("Failed to decode tunnel frame: %s", exc)
                    await websocket.close(code=1008, reason="Malformed frame")
                    return

                # Handle the frame
                status = await manager.handle_ws_frame(data, node)
                if status == "error":
                    await websocket.close(code=1008, reason="Frame processing error")
                    return

        except Exception as exc:
            log.exception("Echo tunnel WS failed for node %s", node)
            with contextlib.suppress(Exception):
                await websocket.close(code=1011, reason=f"tunnel failed: {type(exc).__name__}"[:120])
        finally:
            # Ensure cleanup on disconnect
            await manager.disconnect(node)
            with contextlib.suppress(Exception):
                await websocket.close()

    @app.get("/hub/echo_ota/status")
    async def echo_ota_status(request: Request) -> dict[str, Any]:
        admin(request)
        data = runtime.store.get_kv(echo_ota.ECHO_OTA_KV_KEY, {}) or {}
        if not isinstance(data, dict):
            data = {}
        last_results = data.get("last_results") or {}
        if not isinstance(last_results, dict):
            last_results = {}
        nodes_out = []
        for node_id in echo_ota.echo_nodes(hub):
            upd = echo_ota._find_firmware_update_entity(hub, node_id)
            installed_version = None
            latest_version = None
            update_available = False
            if upd is not None:
                st = hub.states.get(getattr(upd, "entity_id", ""))
                if st is not None:
                    installed_version = (st.attributes.get("installed_version") if st.attributes else None)
                    latest_version = (st.attributes.get("latest_version") if st.attributes else None)
                    update_available = str(st.state).lower() == "on"
            nodes_out.append({
                "node": node_id,
                "installed_version": installed_version,
                "latest_version": latest_version,
                "update_available": update_available,
                "last_result": last_results.get(node_id),
            })
        return {
            "channel": echo_ota.ONLINE_UPDATES_CHANNEL,
            "auto_update": echo_ota.HOMEHUB_ECHO_AUTO_UPDATE,
            "update_hour": echo_ota.HOMEHUB_ECHO_UPDATE_HOUR,
            "nodes": nodes_out,
        }

    @app.post("/hub/echo_ota/update_all")
    async def echo_ota_update_all(request: Request) -> dict[str, Any]:
        admin(request)
        queued = 0
        for node_id in echo_ota.echo_nodes(hub):
            upd = echo_ota._find_firmware_update_entity(hub, node_id)
            if upd is None:
                continue
            st = hub.states.get(getattr(upd, "entity_id", ""))
            if st is not None and str(st.state).lower() == "on":
                queued += 1
        return {"queued": queued}

    @app.get("/hub/firmware")
    async def firmware_list(request: Request) -> dict[str, Any]:
        admin(request)
        return firmware.report(hub)

    @app.post("/hub/firmware/install")
    async def firmware_install(request: Request) -> dict[str, Any]:
        admin(request)
        body = await request.json()
        return await firmware.install(hub, str(body.get("entity_id") or ""))

    @app.post("/hub/firmware/{device_id}/upgrade")
    async def firmware_upgrade(device_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        return await firmware.upgrade_tasmota(hub, device_id)

    @app.post("/hub/music-assistant/users/reconcile")
    async def ma_users_reconcile(request: Request) -> dict[str, Any]:
        """Give every member an MA account pointed at their own Audiobookshelf."""
        admin(request)
        body = await request.json()
        return await ma_users.reconcile(
            hub,
            [str(name) for name in (body.get("members") or [])],
            password=body.get("password") or None,
            display_names=body.get("display_names") or None,
        )

    @app.websocket("/api/websocket")
    async def websocket(ws: WebSocket) -> None:
        await WSConnection(ws, runtime, auth).run()

    return app


class WSConnection:
    """One HA WebSocket API client."""

    def __init__(self, ws: WebSocket, runtime: Runtime, auth: Auth) -> None:
        self.ws = ws
        self.runtime = runtime
        self.hub = runtime.hub
        self.auth = auth
        self.subs: dict[int, Any] = {}
        self.principal: Principal | None = None
        self._send_lock = asyncio.Lock()
        self._tasks: set[asyncio.Task] = set()
        self.gone = False  # the client's connection has ended

    async def send(self, msg: dict[str, Any]) -> None:
        async with self._send_lock:
            if self.gone:
                return
            text = json.dumps(jsonable(msg), default=str)
            try:
                await self.ws.send_text(text)
            except (WebSocketDisconnect, RuntimeError):
                # A phone that lost its network: nobody is left to answer, and that is not a fault.
                self.gone = True

    async def result(self, mid: int, result: Any = None) -> None:
        await self.send({"id": mid, "type": "result", "success": True, "result": result})

    async def error(self, mid: int, code: str, message: str) -> None:
        await self.send({"id": mid, "type": "result", "success": False, "error": {"code": code, "message": message}})

    async def run(self) -> None:
        await self.ws.accept()
        try:
            await self.send({"type": "auth_required", "ha_version": HA_VERSION})
            try:
                first = json.loads(await asyncio.wait_for(self.ws.receive_text(), timeout=10))
            except (TimeoutError, ValueError):
                return
            self.principal = self.auth.authenticate(first.get("access_token") or first.get("api_password"))
            if first.get("type") != "auth" or self.principal is None:
                await self.send({"type": "auth_invalid", "message": "Invalid access token or password"})
                return
            await self.send({"type": "auth_ok", "ha_version": HA_VERSION})
            while True:
                raw = await self.ws.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                for m in msg if isinstance(msg, list) else [msg]:
                    task = asyncio.create_task(self.handle(m))
                    self._tasks.add(task)
                    task.add_done_callback(self._tasks.discard)
        except WebSocketDisconnect:
            pass
        except RuntimeError:
            if not self.gone:  # reading from a connection that ended while an answer was sent
                raise
        finally:
            self.gone = True
            for unsub in self.subs.values():
                with contextlib.suppress(Exception):
                    unsub()
            self.subs.clear()

    async def handle(self, msg: dict[str, Any]) -> None:
        mid = msg.get("id")
        kind = msg.get("type")
        hub = self.hub
        try:
            if kind == "ping":
                await self.send({"id": mid, "type": "pong"})
            elif kind == "supported_features":
                await self.result(mid)
            elif self.restricted and kind not in CORE_WS and kind not in LIMITED_WS:
                await self.error(mid, "unauthorized", "This account may not do that")
            elif kind == "get_states":
                p = self.principal
                await self.result(mid, [s.as_dict() for s in hub.states.all() if p is None or p.may_view(s.entity_id)])
            elif kind == "get_config":
                await self.result(mid, config_payload(self.runtime))
            elif kind == "get_services":
                await self.result(mid, {d["domain"]: d["services"] for d in hub.list_services()})
            elif kind == "call_service":
                data = dict(msg.get("service_data") or {})
                if msg.get("target"):
                    data["target"] = msg["target"]
                refused = call_allowed(hub, self.principal, msg["domain"], msg["service"], data)
                if refused:
                    await self.error(mid, "unauthorized", refused)
                    return
                ws_origin = None
                raw_origin = self.ws.headers.get("x-jarvis-origin")
                if raw_origin:
                    try:
                        ws_origin = json.loads(raw_origin)
                    except ValueError:
                        ws_origin = {"kind": "user", "client": raw_origin}
                p = self.principal
                if ws_origin is None and p is not None:
                    ws_origin = {
                        "kind": "user",
                        "client": "websocket",
                        "user_id": str(getattr(p, "id", "") or ""),
                        "user_name": str(getattr(p, "name", "") or getattr(p, "username", "") or ""),
                    }
                ws_source = self.ws.headers.get("x-jarvis-source-device")
                caller = self.ws.client.host if self.ws.client else None
                caller_token = bearer(self.ws.headers.get("authorization")) or self.ws.query_params.get("token")
                res = await hub.call_service(msg["domain"], msg["service"], data,
                                             return_response=bool(msg.get("return_response")),
                                             origin=ws_origin, source_device=ws_source,
                                             caller_address=caller, caller_token=caller_token)
                await self.result(mid, {"context": {"id": mid, "parent_id": None, "user_id": None},
                                        "response": jsonable(res["response"])})
            elif kind == "subscribe_events":
                event_type = msg.get("event_type")

                async def forward(etype: str, data: dict[str, Any], _mid: int = mid) -> None:
                    if not _event_visible(self.principal, data):
                        return
                    with contextlib.suppress(Exception):
                        await self.send({"id": _mid, "type": "event", "event": {
                            "event_type": etype, "data": data, "origin": "LOCAL",
                            "time_fired": datetime.now(UTC).isoformat(),
                            "context": {"id": "", "parent_id": None, "user_id": None}}})

                self.subs[mid] = hub.bus.subscribe(forward, event_type)
                await self.result(mid)
            elif kind == "subscribe_entities":
                await self._subscribe_entities(mid, msg.get("entity_ids"))
            elif kind == "sendspin/subscribe_clients":
                await self._subscribe_sendspin_clients(mid)
            elif kind == "sendspin/get_pairing_token":
                await self._sendspin_pairing_token(mid, msg.get("client_id"))
            elif kind == "unsubscribe_events":
                unsub = self.subs.pop(msg.get("subscription"), None)
                if unsub is None:
                    await self.error(mid, "not_found", "Subscription not found.")
                else:
                    unsub()
                    await self.result(mid)
            elif kind == "fire_event":
                hub.bus.fire(msg.get("event_type", ""), msg.get("event_data") or {})
                await self.result(mid, {"context": {"id": ""}})
            elif kind == "render_template":
                from services.homehub import templating

                out = templating.render(hub, msg.get("template", ""), msg.get("variables") or {})
                await self.result(mid)
                await self.send({"id": mid, "type": "event", "event": {"result": out, "listeners": {
                    "all": False, "entities": [], "domains": [], "time": False}}})
            elif kind == "config_entries/get":
                domain = msg.get("domain")
                await self.result(mid, [e.public() for e in hub.config_entries.values()
                                        if not domain or e.domain == domain])
            elif kind == "config/area_registry/list":
                await self.result(mid, [{"area_id": a.area_id, "name": a.name, "floor_id": a.floor_id,
                                         "aliases": a.aliases, "icon": a.icon, "labels": a.labels, "picture": None}
                                        for a in hub.areas.values()])
            elif kind == "config/floor_registry/list":
                await self.result(mid, list(hub.floors.values()))
            elif kind == "config/label_registry/list":
                from services.homehub import registries

                await self.result(mid, registries.list_labels(self.runtime)["labels"])
            elif kind == "config/device_registry/list":
                await self.result(mid, [d.public() for d in hub.devices.values()])
            elif kind == "config/entity_registry/list":
                await self.result(mid, [registry_view(e, self.principal) for e in hub.entities.values()
                                        if self._sees(e.entity_id)])
            elif kind == "config/entity_registry/get":
                ent = hub.entities.get(msg.get("entity_id", ""))
                if ent is None or not self._sees(ent.entity_id):
                    await self.error(mid, "not_found", "Entity not found")
                else:
                    await self.result(mid, registry_view(ent, self.principal))
            elif kind == "history/history_during_period":
                # HA's defaults: significant changes only, with each entity's state at the start time.
                start = parse_time(msg.get("start_time")) or datetime.now(UTC) - timedelta(days=1)
                found, truncated = await history_by_entity(
                    self.runtime, msg.get("entity_ids") or None, start, parse_time(msg.get("end_time")),
                    changes_only=bool(msg.get("significant_changes_only", True)),
                    start_state=bool(msg.get("include_start_time_state", True)))
                if truncated:
                    log.warning("history_during_period from %s held more rows than one answer carries; "
                                "the oldest were left out", start.isoformat())
                out: dict[str, list[dict[str, Any]]] = {}
                for eid, rows in found.items():
                    if not self._sees(eid):
                        continue
                    for i, r in enumerate(rows):
                        lu = datetime.fromisoformat(r["last_updated"]).timestamp()
                        lc = datetime.fromisoformat(r["last_changed"]).timestamp()
                        item: dict[str, Any] = {"s": r["state"], "lu": lu}
                        if not (msg.get("minimal_response") and i > 0):
                            item["a"] = {} if msg.get("no_attributes") else r["attributes"]
                        if lc != lu:
                            item["lc"] = lc
                        out.setdefault(eid, []).append(item)
                await self.result(mid, out)
            elif kind in WS_COMMANDS:
                if self.restricted and kind.startswith("config/entity_registry/"):
                    await WS_COMMANDS[kind](_FilteredConn(self), mid, msg)
                else:
                    await WS_COMMANDS[kind](self, mid, msg)
            else:
                await self.error(mid, "unknown_command", f"Unknown command: {kind}")
        except HubError as exc:
            await self.error(mid, "home_assistant_error", str(exc))
        except KeyError as exc:
            await self.error(mid, "invalid_format", f"missing {exc}")
        except Exception as exc:
            log.exception("ws command %s failed", kind)
            await self.error(mid, "unknown_error", str(exc))

    @property
    def restricted(self) -> bool:
        return self.principal is not None and self.principal.restricted

    def _sees(self, entity_id: str) -> bool:
        return self.principal is None or self.principal.may_view(entity_id)

    async def _subscribe_entities(self, mid: int, entity_ids: list[str] | None) -> None:
        """The compressed state feed newer HA clients use (``a`` added, ``c`` changed, ``r`` removed)."""
        wanted = set(entity_ids or [])

        def compress(s: State) -> dict[str, Any]:
            return {"s": s.state, "a": s.attributes, "c": s.context_id,
                    "lc": s.last_changed.timestamp(), "lu": s.last_updated.timestamp()}

        async def forward(_etype: str, data: dict[str, Any]) -> None:
            eid = data.get("entity_id")
            if (wanted and eid not in wanted) or not self._sees(str(eid or "")):
                return
            new = data.get("new_state")
            payload = {"r": [eid]} if new is None else {"a": {eid: compress(new)}}
            with contextlib.suppress(Exception):
                await self.send({"id": mid, "type": "event", "event": payload})

        self.subs[mid] = self.hub.bus.subscribe(forward, "state_changed")
        await self.result(mid)
        initial = {s.entity_id: compress(s) for s in self.hub.states.all()
                   if (not wanted or s.entity_id in wanted) and self._sees(s.entity_id)}
        await self.send({"id": mid, "type": "event", "event": {"a": initial}})


    # -- Music Assistant's Sendspin pairing (what HA's sendspin integration answers) ------------------------------
    # Admins and Music Assistant's own service login only: these hand out a device's pairing secret.
    def _may_pair_sendspin(self) -> bool:
        """An admin, or the hub's own Music Assistant service login (service_logins_api.MA_USER).

        HomeHub gives Music Assistant a non-admin service user on purpose; these two
        commands are what that login exists to use, so it may, and only it besides admins.
        """
        p = self.principal
        if p is None:
            return False
        if p.is_admin:
            return True
        from services.homehub.service_logins_api import MA_USER

        user = self.auth.users().get(p.user_id) or {}
        return bool(user.get("service")) and user.get("name") == MA_USER

    async def _subscribe_sendspin_clients(self, mid: int) -> None:
        if not self._may_pair_sendspin():
            await self.error(mid, "unauthorized", "Only an administrator may follow Sendspin clients.")
            return
        clients = getattr(self.runtime, "sendspin_clients", None)
        if clients is None:
            await self.error(mid, "not_supported", "This hub hands out no Sendspin pairing tokens.")
            return
        await self.result(mid)

        def push(ids: list[str], _mid: int = mid) -> None:
            task = asyncio.get_running_loop().create_task(
                self.send({"id": _mid, "type": "event", "event": {"client_ids": ids}}))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

        self.subs[mid] = clients.subscribe(push)

    async def _sendspin_pairing_token(self, mid: int, client_id: Any) -> None:
        if not self._may_pair_sendspin():
            await self.error(mid, "unauthorized", "Only an administrator may fetch a pairing token.")
            return
        clients = getattr(self.runtime, "sendspin_clients", None)
        token = clients.token_for(str(client_id or "")) if clients is not None else None
        if not token:
            await self.error(mid, "not_found", "No Sendspin pairing token for that client right now.")
            return
        await self.result(mid, {"token": token})


#: The WebSocket commands api.py answers itself; each one checks a limited user's entities.
CORE_WS = {"ping", "supported_features", "get_states", "get_config", "get_services", "call_service",
           "subscribe_events", "subscribe_entities", "unsubscribe_events", "config_entries/get",
           "config/area_registry/list", "config/floor_registry/list", "config/label_registry/list",
           "config/device_registry/list", "config/entity_registry/list", "config/entity_registry/get",
           "history/history_during_period"}


class _FilteredConn:
    """A connection whose answers drop the entities its limited user may not see (registry commands)."""

    def __init__(self, conn: WSConnection) -> None:
        self._conn = conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    async def result(self, mid: int, result: Any = None) -> None:
        sees = self._conn._sees
        if isinstance(result, dict) and isinstance(result.get("entities"), list):
            result = {**result, "entities": [e for e in result["entities"]
                                             if not isinstance(e, dict) or sees(str(e.get("ei") or e.get("entity_id") or ""))]}
        elif isinstance(result, dict):
            result = {k: v for k, v in result.items() if sees(str(k))}
        elif isinstance(result, list):
            result = [e for e in result if not isinstance(e, dict) or sees(str(e.get("entity_id") or ""))]
        await self._conn.result(mid, result)
