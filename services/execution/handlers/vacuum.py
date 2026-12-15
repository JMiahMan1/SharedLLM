"""Room-targeted vacuum voice commands for the execution bridge.

Handles ``vacuum the kitchen``, ``vacuum in here``, ``vacuum empty rooms``,
``stop/pause/dock the vacuum`` and ``where is the vacuum`` by talking to the
home hub's ``vacuum.*`` entities and its ``/hub/vacuum/rooms`` room map.
"""
from __future__ import annotations

import logging
import re
from typing import Any

from services.execution import capability_index, ha_client, hardware_router
from services.execution.entity_access import verify_entity_access
from services.execution.schemas import ExecutionResult, UserContext, VacuumRequest

log = logging.getLogger("execution.vacuum")

_DOMAIN = "vacuum"
_SERVICE = {
    "start": "start",
    "pause": "pause",
    "stop": "stop",
    "dock": "return_to_base",
    "locate": "locate",
}

_PLACEHOLDER = re.compile(r"^room\s*\d+$", re.IGNORECASE)


def _is_placeholder(name: Any) -> bool:
    return bool(_PLACEHOLDER.match(str(name or "").strip()))


def _slug(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _attrs(state: dict[str, Any]) -> dict[str, Any]:
    return state.get("attributes") or {}


def _friendly(state: dict[str, Any]) -> str:
    return str(_attrs(state).get("friendly_name") or state.get("entity_id", ""))


def _battery(state: dict[str, Any]) -> int | None:
    try:
        return int(_attrs(state).get("battery_level"))
    except (TypeError, ValueError):
        return None


def _vacuum_states(states: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        s for s in states
        if isinstance(s, dict) and str(s.get("entity_id", "")).startswith("vacuum.")
    ]


async def _hub_pair(ctx: UserContext) -> tuple[str, str]:
    url, token = hardware_router.hub_pair(ctx)
    return (url or ""), (token or "")


async def _vacuum_rooms(url: str, token: str) -> dict[str, Any]:
    """HomeHub's GET /hub/vacuum/rooms; {} when it cannot be read."""
    data = await ha_client.hub_get_json(url, token, "/hub/vacuum/rooms")
    return data if isinstance(data, dict) else {}


async def _capability_index(url: str, token: str) -> Any:
    try:
        return await capability_index.routing_index(url, token, "vacuum")
    except capability_index.CapabilityIndexError:
        log.warning("[vacuum] capability index unavailable")
        return None
    except Exception as exc:  # plain Home Assistant or network: no index, keep going
        log.warning("[vacuum] capability index unavailable: %s", type(exc).__name__)
        return None


def _area_lookup(areas: list[dict[str, Any]]) -> dict[str, str]:
    """Normalized room name / alias / area id -> area id, from HomeHub's areas."""
    lookup: dict[str, str] = {}
    for area in areas or []:
        if not isinstance(area, dict):
            continue
        aid = str(area.get("area_id") or "")
        if not aid:
            continue
        names = [str(area.get("name") or aid), aid]
        names.extend(str(a) for a in (area.get("aliases") or []) if a)
        for nm in names:
            key = _slug(nm)
            if key and key not in lookup:
                lookup[key] = aid
    return lookup


def _aliases_for(idx: Any, entity_id: str) -> list[str]:
    if idx is None:
        return []
    cap = idx.get(entity_id) or {}
    out: list[str] = []
    out.extend(str(a) for a in (cap.get("aliases") or []) if a)
    out.extend(str(a) for a in (cap.get("device_aliases") or []) if a)
    return out


def _select_vacuum(
    states: list[dict[str, Any]],
    vac_name: str | None,
    idx: Any,
) -> tuple[dict[str, Any] | None, str | None]:
    """Pick the target vacuum. Returns (state, refusal_message_or_None)."""
    vacs = _vacuum_states(states)
    if not vacs:
        return None, "I don't see any vacuum on the home hub."

    def matches(v: dict[str, Any], want: str) -> bool:
        eid = str(v.get("entity_id", ""))
        label = _friendly(v)
        if _slug(eid) == want or _slug(label) == want:
            return True
        if want in (_slug(a) for a in _aliases_for(idx, eid)):
            return True
        return want in _slug(eid) or want in _slug(label) or any(want in _slug(a) for a in _aliases_for(idx, eid))

    if vac_name:
        want = _slug(vac_name)
        for v in vacs:
            if matches(v, want):
                return v, None
        named = ", ".join(_friendly(v) for v in vacs)
        return None, f"I couldn't find a vacuum named {vac_name}. I see: {named}."
    if len(vacs) == 1:
        return vacs[0], None
    for v in vacs:
        if str(v.get("state", "")).lower() in ("cleaning", "returning", "docked"):
            return v, None
    return vacs[0], None


async def _here_room(
    ctx: UserContext,
    states: list[dict[str, Any]],
    idx: Any,
    area_lookup: dict[str, str],
) -> tuple[str | None, str | None]:
    """Resolve ``vacuum in here`` to a room name, or (None, refusal)."""
    user = str(ctx.user or "").strip().lower()
    candidates = []
    if user:
        candidates.extend((f"device_tracker.jarvis_{user}", f"device_tracker.{user}"))
    for state in states:
        if not isinstance(state, dict):
            continue
        eid = str(state.get("entity_id", ""))
        if eid not in candidates:
            continue
        attrs = _attrs(state)
        if str(attrs.get("source") or "").lower() != "ble":
            continue
        room = attrs.get("room") or attrs.get("area_id")
        if room:
            return str(room), None
    satellite = getattr(ctx, "voice_satellite", None) or None
    if satellite and idx is not None:
        aid = idx.area_of(str(satellite))
        if aid:
            name = area_lookup.get(_slug(aid)) or idx.area_name(aid) or aid
            return name, None
    return None, "Which room would you like me to vacuum?"


async def handle_vacuum(req: VacuumRequest) -> ExecutionResult:
    """Handle one vacuum request."""
    ctx = req.user_context
    if ctx is None or not ctx.user:
        return ExecutionResult.fail("I need to know who is asking before I can use the vacuum.", service="vacuum")

    url, token = await _hub_pair(ctx)
    if not url:
        return ExecutionResult.fail(hardware_router.NO_HUB_MESSAGE, service="vacuum")
    if not token:
        return ExecutionResult.fail("The home hub token is not configured for this user.", service="vacuum")

    try:
        states = await ha_client.get_states(url, token)
    except Exception as exc:
        log.warning("[vacuum] could not read the home hub: %s", exc)
        return ExecutionResult.fail(f"Could not read the home hub: {exc}", service="vacuum")
    states = states or []

    idx = await _capability_index(url, token)
    rooms_view = await _vacuum_rooms(url, token)
    area_lookup = _area_lookup(rooms_view.get("areas"))
    hub_vacs = {str(v.get("entity_id")): v for v in (rooms_view.get("vacuums") or []) if isinstance(v, dict)}

    vac, refusal = _select_vacuum(states, req.vacuum_name, idx)
    if refusal:
        return ExecutionResult.fail(refusal, service="vacuum")
    assert vac is not None
    entity_id = str(vac.get("entity_id", ""))
    if not await verify_entity_access(ctx, entity_id):
        return ExecutionResult.fail(f"Access denied to {_friendly(vac)}.", service="vacuum")

    label = _friendly(vac)
    hub_view = hub_vacs.get(entity_id) or {}
    area_map = {str(k): int(v) for k, v in (hub_view.get("area_map") or {}).items() if v is not None}

    action = str(req.action or "start").strip().lower()

    if action == "status":
        state = str(vac.get("state", "unknown"))
        batt = _battery(vac)
        parts = [f"{label} is {state}"]
        if batt is not None:
            parts.append(f"({batt}% battery)")
        current_area = hub_view.get("current_area_name") or _attrs(vac).get("current_area_name")
        current_room = hub_view.get("current_room") or _attrs(vac).get("current_room")
        if state.lower() == "cleaning" and (current_area or current_room):
            parts.append(f", in the {current_area or current_room}")
        return ExecutionResult.ok(". ".join(parts) + ".", service="vacuum",
                                  detail={"entity_id": entity_id, "name": label, "state": state, "battery": batt})

    if action in _SERVICE:
        svc = _SERVICE[action]
        try:
            called = await ha_client.call_service(url, token, _DOMAIN, svc, {"entity_id": entity_id})
        except Exception as exc:
            log.warning("[vacuum] %s %s failed: %s", entity_id, svc, exc)
            return ExecutionResult.fail(f"Could not {action} {label}.", service="vacuum")
        if not called.get("ok"):
            error = str(called.get("error") or "the hub refused it")
            return ExecutionResult.fail(f"Could not {action} {label}: {error}.", service="vacuum")
        verbs = {"start": "Started", "pause": "Paused", "stop": "Stopped", "dock": "Sending home", "locate": "Locating"}
        return ExecutionResult.ok(f"{verbs[action]} {label}.", service="vacuum",
                                  detail={"entity_id": entity_id, "name": label, "action": action})

    if action == "clean_room":
        requested = list(req.rooms or [])
        if req.room and req.room not in requested:
            requested.append(req.room)
        if req.here and not requested:
            room_name, refusal = await _here_room(ctx, states, idx, area_lookup)
            if refusal:
                return ExecutionResult.fail(refusal, service="vacuum")
            requested = [room_name]
        if not requested:
            if req.exclude_occupied:
                return await _clean_area(ctx, url, token, entity_id, label, [], [], True, req.repeat,
                                         "Vacuuming empty rooms")
            return ExecutionResult.fail("Which room would you like me to vacuum?", service="vacuum")

        # Resolve room names to (area id, area name) pairs.
        resolved: list[tuple[str, str]] = []
        unresolved_names: list[str] = []
        for room in requested:
            aid = area_lookup.get(_slug(room))
            name = None
            if aid is None and idx is not None:
                aid = idx.area_id_for(room)
                name = idx.area_name(aid) if aid else None
            if aid is None:
                name = name or (area_lookup.get(_slug(room)) and room)
                unresolved_names.append(room)
                continue
            if name is None:
                name = next((nm for nm, a2 in resolved if a2 == aid), None) or room
            if not any(a2 == aid for _, a2 in resolved):
                resolved.append((aid, name))

        # Guidance when none of the requested rooms are mapped on this vacuum.
        if resolved and not any(aid in area_map for aid, _ in resolved):
            names = ", ".join(unresolved_names) if unresolved_names else ", ".join(requested)
            return ExecutionResult.fail(
                f"I don't know where {names} is on {label}. Open Room detection in Jarvis to "
                f"match Room 1 through Room {max(area_map.values(), default=5)} to your rooms, "
                f"or attach a Bluetooth tag for auto-calibration.",
                service="vacuum",
            )
        if not resolved:
            return ExecutionResult.fail(
                f"I couldn't match {', '.join(requested)} to a room on this hub.", service="vacuum"
            )

        resolved_area_ids = [aid for aid, _ in resolved]
        resolved_names = [name.title() for _, name in resolved]
        which = "empty rooms" if req.exclude_occupied else ", ".join(resolved_names)
        return await _clean_area(ctx, url, token, entity_id, label, resolved_area_ids, requested, req.exclude_occupied,
                                 req.repeat, f"Vacuuming {which}")

    return ExecutionResult.fail(f"Unknown vacuum action {req.action!r}.", service="vacuum")


async def _clean_area(
    ctx: UserContext,
    url: str,
    token: str,
    entity_id: str,
    label: str,
    area_ids: list[str],
    requested: list[str],
    exclude_occupied: bool,
    repeat: int,
    lead: str,
) -> ExecutionResult:
    """Call HomeHub's vacuum.clean_area with the plural ``area_ids`` arg."""
    try:
        called = await ha_client.call_service(
            url, token, _DOMAIN, "clean_area",
            {
                "entity_id": entity_id,
                "area_ids": list(area_ids),
                "rooms": [str(r) for r in requested],
                "exclude_occupied": bool(exclude_occupied),
                "repeat": int(repeat),
            },
        )
    except Exception as exc:
        log.warning("[vacuum] clean_area %s failed: %s", entity_id, exc)
        return ExecutionResult.fail(f"Could not start {label}.", service="vacuum")
    if not called.get("ok"):
        error = str(called.get("error") or "the hub refused it")
        return ExecutionResult.fail(f"Could not start {label}: {error}.", service="vacuum")
    return ExecutionResult.ok(f"{lead} with {label}.", service="vacuum",
                              detail={"entity_id": entity_id, "name": label, "area_ids": list(area_ids),
                                      "rooms": list(requested), "exclude_occupied": exclude_occupied,
                                      "repeat": repeat})
