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

_FLOOR_NAMES = frozenset({"downstairs", "upstairs", "basement"})


def _floor_hint(text: str) -> str | None:
    """Unmistakable floor keyword (downstairs/upstairs/basement) in free text."""
    low = (text or "").lower()
    if "downstairs" in low:
        return "downstairs"
    if "upstairs" in low:
        return "upstairs"
    if "basement" in low:
        return "basement"
    return None


#: Multi-word floor phrases and the canonical floor they mean.
_FLOOR_PHRASES: tuple[tuple[str, str], ...] = (
    ("the whole downstairs", "downstairs"),
    ("entire upstairs", "upstairs"),
    ("all of downstairs", "downstairs"),
    ("upstairs floor", "upstairs"),
    ("downstairs floor", "downstairs"),
    ("first floor", "downstairs"),
    ("1st floor", "downstairs"),
    ("ground floor", "downstairs"),
    ("main floor", "downstairs"),
    ("second floor", "upstairs"),
    ("2nd floor", "upstairs"),
    ("basement", "basement"),
    ("downstairs", "downstairs"),
    ("upstairs", "upstairs"),
    ("basement", "basement"),
)


def _normalize_floor_phrase(room: str) -> str:
    """Normalize a multi-word floor phrase to a canonical floor name.

    Returns ``downstairs``/``upstairs``/``basement`` for recognized phrases,
    else the slugged room text unchanged.
    """
    low = (room or "").strip().lower()
    for phrase, floor in _FLOOR_PHRASES:
        if low == phrase:
            return floor
    return _slug(low)


def _vac_segments(vac: dict[str, Any], hub_view: dict[str, Any]) -> list[dict[str, Any]]:
    """The vacuum's room segments, from state attributes or the hub view."""
    segs = _attrs(vac).get("segments") or []
    if segs:
        return segs
    return hub_view.get("segments") or []


def _is_floor_name(room: str) -> bool:
    return _slug(room) in _FLOOR_NAMES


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


async def _clean_multiple_floors(
    ctx: UserContext,
    url: str,
    token: str,
    states: list[dict[str, Any]],
    hub_vacs: dict[str, Any],
    area_floors_by_id: dict[str, str],
    floor_names: list[str],
    exclude_occupied: bool,
    repeat: int,
) -> ExecutionResult:
    """Clean several floors, each with its own vacuum, never crossing floors.

    Returns one combined result naming which floors started and which have no
    vacuum assigned.
    """
    started: list[str] = []
    no_vacuum: list[str] = []
    for floor in floor_names:
        floor_vacs = [v for v in _vacuum_states(states)
                      if (hub_vacs.get(str(v.get("entity_id"))) or {}).get("floor") == floor]
        if not floor_vacs:
            no_vacuum.append(floor)
            continue
        floor_vac = floor_vacs[0]
        f_entity_id = str(floor_vac.get("entity_id", ""))
        f_label = _friendly(floor_vac)
        f_hub_view = hub_vacs.get(f_entity_id) or {}
        if not await verify_entity_access(ctx, f_entity_id):
            no_vacuum.append(f"{floor} ({f_label}, access denied)")
            continue
        f_segs = _vac_segments(floor_vac, f_hub_view)
        if not f_segs:
            # Optical / non-LiDAR: plain start, no room map.
            try:
                called = await ha_client.call_service(url, token, _DOMAIN, "start",
                                                      {"entity_id": f_entity_id})
            except Exception as exc:  # pragma: no cover - network/hub failure
                log.warning("[vacuum] multi-floor start %s failed: %s", f_entity_id, exc)
                no_vacuum.append(f"{floor} ({f_label}, could not start)")
                continue
            if not called.get("ok"):
                no_vacuum.append(f"{floor} ({f_label}, hub refused)")
                continue
            started.append(f"{f_label} ({floor})")
            continue
        # LiDAR: clean all mapped areas on this floor.
        target_area_ids = [aid for aid, f in area_floors_by_id.items() if f == floor]
        if not target_area_ids:
            # No rooms mapped on that floor yet: plain start.
            try:
                called = await ha_client.call_service(url, token, _DOMAIN, "start",
                                                      {"entity_id": f_entity_id})
            except Exception as exc:  # pragma: no cover
                log.warning("[vacuum] multi-floor start %s failed: %s", f_entity_id, exc)
                no_vacuum.append(f"{floor} ({f_label}, could not start)")
                continue
            if not called.get("ok"):
                no_vacuum.append(f"{floor} ({f_label}, hub refused)")
                continue
            started.append(f"{f_label} ({floor})")
            continue
        result = await _clean_area(ctx, url, token, f_entity_id, f_label, target_area_ids, [],
                                   exclude_occupied, repeat, f"Vacuuming {floor}")
        if result.status == "SUCCESS":
            started.append(f"{f_label} ({floor})")
        else:
            no_vacuum.append(f"{floor} ({f_label}, {result.message})")

    parts: list[str] = []
    if started:
        parts.append("Started " + ", ".join(started) + ".")
    if no_vacuum:
        parts.append("No vacuum assigned for " + ", ".join(no_vacuum) + ".")
    if not parts:
        return ExecutionResult.fail("No vacuum found for any requested floor.", service="vacuum")
    return ExecutionResult.ok(" ".join(parts), service="vacuum")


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

        # Room -> floor lookup from HomeHub's /hub/vacuum/rooms areas.
        area_floors_by_id = {str(a.get("area_id")): a.get("floor")
                             for a in (rooms_view.get("areas") or []) if isinstance(a, dict)}
        areas_by_id = {str(a.get("area_id")): a for a in (rooms_view.get("areas") or []) if isinstance(a, dict)}

        # Normalize any floor phrases; collect canonical floor names.
        normalized = [_normalize_floor_phrase(r) for r in requested]
        floor_names = [f for f in normalized if f in _FLOOR_NAMES]

        # Multi-floor dispatch: each floor gets its own vacuum, never crossing floors.
        if len(floor_names) > 1:
            return await _clean_multiple_floors(ctx, url, token, states, hub_vacs,
                                                area_floors_by_id, floor_names,
                                                req.exclude_occupied, req.repeat)

        def room_floor(room_name: str) -> str | None:
            aid = area_lookup.get(_slug(room_name))
            if aid is None and idx is not None:
                aid = idx.area_id_for(room_name)
            if aid:
                f = area_floors_by_id.get(aid)
                if f:
                    return f
                return _floor_hint(str((areas_by_id.get(aid) or {}).get("name") or aid))
            return _floor_hint(room_name)

        # Floor-name request ("vacuum downstairs/upstairs/basement" or a phrase):
        # clean every mapped room on that floor, using the vacuum on that floor.
        floor_request = None
        if len(requested) == 1:
            fn = _normalize_floor_phrase(requested[0])
            if fn in _FLOOR_NAMES:
                floor_request = fn

        if floor_request is not None:
            target_floor = floor_request
            floor_vacs = [v for v in _vacuum_states(states)
                          if (hub_vacs.get(str(v.get("entity_id"))) or {}).get("floor") == target_floor]
            if not floor_vacs:
                return ExecutionResult.fail(
                    f"No vacuum is on the {target_floor} floor.", service="vacuum")
            floor_vac = floor_vacs[0]
            entity_id = str(floor_vac.get("entity_id", ""))
            label = _friendly(floor_vac)
            hub_view = hub_vacs.get(entity_id) or {}
            area_map = {str(k): int(v2) for k, v2 in (hub_view.get("area_map") or {}).items() if v2 is not None}
            if not await verify_entity_access(ctx, entity_id):
                return ExecutionResult.fail(f"Access denied to {label}.", service="vacuum")
            target_area_ids = [aid for aid, f in area_floors_by_id.items() if f == target_floor]
            lead = f"Vacuuming {target_floor}"

            # Non-LiDAR / optical (segments == []): plain start or occupied warning.
            vac_segs = _vac_segments(floor_vac, hub_view)
            if not vac_segs:
                if req.exclude_occupied:
                    return ExecutionResult.fail(
                        f"{label} does not have a room map, so it cannot skip occupied rooms. "
                        f'Say "vacuum {target_floor}" to clean the whole floor normally.',
                        service="vacuum",
                    )
                try:
                    called = await ha_client.call_service(url, token, _DOMAIN, "start",
                                                          {"entity_id": entity_id})
                except Exception as exc:
                    log.warning("[vacuum] start %s failed: %s", entity_id, exc)
                    return ExecutionResult.fail(f"Could not start {label}.", service="vacuum")
                if not called.get("ok"):
                    error = str(called.get("error") or "the hub refused it")
                    return ExecutionResult.fail(f"Could not start {label}: {error}.", service="vacuum")
                return ExecutionResult.ok(
                    f"Starting {label} to vacuum {target_floor}.", service="vacuum",
                    detail={"entity_id": entity_id, "name": label, "floor": target_floor},
                )

            # LiDAR vacuum with segments: clean all mapped areas on this floor
            # (or plain start when nothing is mapped yet) so unmapped rooms are
            # not silently skipped.
            if not target_area_ids:
                try:
                    called = await ha_client.call_service(url, token, _DOMAIN, "start",
                                                          {"entity_id": entity_id})
                except Exception as exc:
                    log.warning("[vacuum] start %s failed: %s", entity_id, exc)
                    return ExecutionResult.fail(f"Could not start {label}.", service="vacuum")
                if not called.get("ok"):
                    error = str(called.get("error") or "the hub refused it")
                    return ExecutionResult.fail(f"Could not start {label}: {error}.", service="vacuum")
                return ExecutionResult.ok(
                    f"Starting {label} to vacuum {target_floor}.", service="vacuum",
                    detail={"entity_id": entity_id, "name": label, "floor": target_floor},
                )
            return await _clean_area(ctx, url, token, entity_id, label, target_area_ids, [],
                                     req.exclude_occupied, req.repeat, lead)

        # Resolve room names to (area id, area name, floor) triples.
        resolved: list[tuple[str, str, str | None]] = []
        unresolved_names: list[str] = []
        for room in requested:
            aid = area_lookup.get(_slug(room))
            name = None
            rfloor = None
            if aid is None and idx is not None:
                aid = idx.area_id_for(room)
                name = idx.area_name(aid) if aid else None
            if aid is None:
                name = name or (area_lookup.get(_slug(room)) and room)
                rfloor = _floor_hint(room)
                unresolved_names.append(room)
            else:
                if name is None:
                    name = next((nm for nm, a2, _ in resolved if a2 == aid), None) or room
                f = area_floors_by_id.get(aid)
                rfloor = f if f else _floor_hint(str((areas_by_id.get(aid) or {}).get("name") or aid))
                if not any(a2 == aid for _, a2, _ in resolved):
                    resolved.append((aid, name, rfloor))

        # Floor-aware vacuum selection when no vacuum was named and all requested
        # rooms share a single floor: prefer the vacuum on that floor.
        if req.vacuum_name is None:
            target_floors = {f for _, _, f in resolved if f}
            if len(target_floors) == 1 and len(_vacuum_states(states)) > 1:
                (tf,) = target_floors
                floor_vacs = [v for v in _vacuum_states(states)
                              if (hub_vacs.get(str(v.get("entity_id"))) or {}).get("floor") == tf]
                if floor_vacs:
                    vac = floor_vacs[0]
                    entity_id = str(vac.get("entity_id", ""))
                    label = _friendly(vac)
                    hub_view = hub_vacs.get(entity_id) or {}
                    area_map = {str(k): int(v2) for k, v2 in (hub_view.get("area_map") or {}).items()
                                if v2 is not None}
                    if not await verify_entity_access(ctx, entity_id):
                        return ExecutionResult.fail(f"Access denied to {label}.", service="vacuum")

        # Non-LiDAR / optical vacuum with a specific-room request: no room map,
        # so room-by-room cleaning isn't supported. Offer whole-floor instead.
        if floor_request is None and requested:
            vac_segs_here = _vac_segments(vac, hub_view)
            if not vac_segs_here:
                target_floor_here = (hub_vacs.get(entity_id) or {}).get("floor")
                floor_hint = f" {target_floor_here}" if target_floor_here else ""
                return ExecutionResult.fail(
                    f"{label} does not support room-by-room cleaning (no room map). "
                    f'Say "vacuum{floor_hint}" to clean the whole floor.',
                    service="vacuum",
                )

        # Guidance when none of the requested rooms are mapped on this vacuum.
        if resolved and not any(aid in area_map for aid, _, _ in resolved):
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

        # Hard cross-floor safety guard: selected vacuum has a known floor and ALL
        # requested rooms are on a different known floor -> refuse, never start it.
        vac_floor = (hub_vacs.get(entity_id) or {}).get("floor")
        wrong = [(aid, name, f) for aid, name, f in resolved if f and vac_floor and f != vac_floor]
        same = [(aid, name, f) for aid, name, f in resolved if not (f and vac_floor and f != vac_floor)]
        room_floors = {f for _, _, f in resolved if f}
        if vac_floor and room_floors and all(f and f != vac_floor for f in room_floors):
            room_names = ", ".join(name.title() for _, name, _ in resolved)
            floor_list = ", ".join(sorted({str(f) for f in room_floors if f}))
            return ExecutionResult.fail(
                f"{label} is on the {vac_floor} floor, so I did not start it for {room_names} ({floor_list}).",
                service="vacuum",
            )

        # Send only same-floor rooms; note any skipped wrong-floor rooms.
        send_area_ids = [aid for aid, _, _ in same]
        send_names = [name for _, name, _ in same]
        if wrong and same:
            skipped = ", ".join(name.title() for _, name, _ in wrong)
            skipped_floors = ", ".join(sorted({str(f) for _, _, f in wrong if f}))
            lead = (f"Vacuuming {', '.join(n.title() for n in send_names)} "
                    f"(skipped {skipped} on the {skipped_floors} floor)")
        elif send_names:
            lead = f"Vacuuming {', '.join(n.title() for n in send_names)}"
        else:
            lead = "Vacuuming empty rooms" if req.exclude_occupied else "Vacuuming"
        return await _clean_area(ctx, url, token, entity_id, label, send_area_ids, send_names,
                                 req.exclude_occupied, req.repeat, lead)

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
