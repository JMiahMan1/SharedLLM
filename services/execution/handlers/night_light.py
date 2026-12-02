# services/execution/handlers/night_light.py
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

try:
    import ha_client
    import hardware_router
    from schemas import ExecutionResult, LightControlRequest, NightLightRequest
except ImportError:
    from .. import ha_client, hardware_router
    from ..schemas import ExecutionResult, LightControlRequest, NightLightRequest

from services.execution.spoken_names import spoken_name

from .light import handle_light

log = logging.getLogger("execution.night_light")

NIGHT_LIGHT_BRIGHTNESS_PCT = 10
_BUILTIN_KEYWORDS = ("ring", "led", "backlight", "screen")
_DEDICATED_KEYWORDS = ("night_light", "nightlight", "night light")
_SOFT_KEYWORDS = ("lamp", "bedside", "table", "desk", "strip", "accent", "sconce", "ring", "led", "backlight")
_MAIN_KEYWORDS = ("ceiling", "overhead", "chandelier", "flood", "can", "recessed", "main")
_DIMMABLE_MODES = {"brightness", "color_temp", "hs", "rgb", "rgbw", "rgbww", "xy", "white"}


def _norm(text: str | None) -> str:
    return " ".join(str(text or "").lower().replace("_", " ").split())


def _entity_name(entity_id: str, state: dict[str, Any] | None = None) -> str:
    attrs = (state or {}).get("attributes") or {}
    return spoken_name(entity_id, attrs.get("friendly_name"))


def _is_light_entity(entity_id: str) -> bool:
    return str(entity_id).startswith("light.")


def _is_unavailable(state: dict[str, Any] | None) -> bool:
    return str((state or {}).get("state") or "").lower() in {"unavailable", "unknown"}


def _state_for(states: dict[str, dict[str, Any]] | None, entity_id: str) -> dict[str, Any] | None:
    return (states or {}).get(entity_id)


def is_dimmable_light(entity_id: str, state: dict[str, Any] | None = None) -> bool:
    """True when a light can dim to a low night-light level."""
    attrs = (state or {}).get("attributes") or {}
    modes = attrs.get("supported_color_modes")
    if isinstance(modes, list):
        normalized = [str(m).lower() for m in modes if m is not None]
        if normalized == ["onoff"]:
            return False
        if any(m in _DIMMABLE_MODES for m in normalized):
            return True
        # If modes are present but none dimmable, fall through to naming heuristic only
        # when absent; with explicit modes present, do not treat as dimmable.
        return _has_explicit_night_name(entity_id, state) and not normalized

    if isinstance(modes, str):
        normalized = [modes.lower()]
        if normalized == ["onoff"]:
            return False
        if any(m in _DIMMABLE_MODES for m in normalized):
            return True
        return _has_explicit_night_name(entity_id, state) and not normalized

    supported_features = attrs.get("supported_features")
    try:
        if supported_features is not None and int(supported_features) & 1:
            return True
    except (TypeError, ValueError):
        pass

    brightness = attrs.get("brightness")
    if isinstance(brightness, (int, float)) and not isinstance(brightness, bool):
        return True

    return _has_explicit_night_name(entity_id, state)


def _has_explicit_night_name(entity_id: str, state: dict[str, Any] | None = None) -> bool:
    haystack = " ".join([
        str(entity_id),
        str(((state or {}).get("attributes") or {}).get("friendly_name") or ""),
    ]).lower()
    return any(k in haystack for k in _DEDICATED_KEYWORDS)


def _is_builtin_name(entity_id: str, state: dict[str, Any] | None = None) -> bool:
    haystack = " ".join([
        str(entity_id),
        str(((state or {}).get("attributes") or {}).get("friendly_name") or ""),
    ]).lower()
    return any(k in haystack for k in _BUILTIN_KEYWORDS)


async def _may_control(may_control: Callable[[str], Awaitable[bool | str]] | None, entity_id: str) -> bool:
    if may_control is None:
        return True
    try:
        answer = await may_control(entity_id)
    except Exception:
        log.warning("[night_light] may_control failed for %s", entity_id, exc_info=True)
        return False
    return answer is True


def _brightness_pct(state: dict[str, Any] | None) -> int | None:
    raw = ((state or {}).get("attributes") or {}).get("brightness")
    if not isinstance(raw, (int, float)) or isinstance(raw, bool):
        return None
    return round(raw * 100 / 255)


def _is_on(state: dict[str, Any] | None) -> bool:
    return str((state or {}).get("state") or "").lower() == "on"


def _rank_room_candidate(entity_id: str, state: dict[str, Any] | None) -> tuple[int, int, int, str]:
    haystack = " ".join([
        str(entity_id),
        str(((state or {}).get("attributes") or {}).get("friendly_name") or ""),
    ]).lower().replace("_", " ")
    dedicated = 0 if any(k in haystack for k in _DEDICATED_KEYWORDS) else 1
    soft = 0 if any(k in haystack for k in _SOFT_KEYWORDS) else 1
    main = 1 if any(k in haystack for k in _MAIN_KEYWORDS) else 0
    return (dedicated, soft, main, entity_id)


def _rank_turn_off_candidate(entity_id: str, state: dict[str, Any] | None) -> tuple[int, int, int, str]:
    haystack = " ".join([
        str(entity_id),
        str(((state or {}).get("attributes") or {}).get("friendly_name") or ""),
    ]).lower().replace("_", " ")
    dedicated = 0 if any(k in haystack for k in _DEDICATED_KEYWORDS) else 1
    level = _brightness_pct(state)
    low = 0 if (level is not None and level <= 25) else 1
    # Prefer currently on; caller filters to on, but keep deterministic.
    on_rank = 0 if _is_on(state) else 1
    return (dedicated, low, on_rank, entity_id)


def _device_has_satellite(device: dict[str, Any], satellite: str) -> bool:
    sat = str(satellite or "").strip().lower()
    if not sat:
        return False
    entity_ids = device.get("entity_ids") or []
    if not isinstance(entity_ids, list):
        return False
    normalized = {str(e).strip().lower() for e in entity_ids if isinstance(e, str)}
    if sat in normalized:
        return True
    # Also match by device key/label/entity_id if they match exactly.
    for key in ("entity_id", "device_key", "label"):
        value = str(device.get(key) or "").strip().lower()
        if value and value == sat:
            return True
    return False


def _device_lights(device: dict[str, Any]) -> list[str]:
    entity_ids = device.get("entity_ids") or []
    if not isinstance(entity_ids, list):
        return []
    return [str(e) for e in entity_ids if isinstance(e, str) and _is_light_entity(e)]


def find_builtin_device_light(
    satellite: str | None,
    identity_devices: list[dict[str, Any]] | None,
    capability_index: Any | None,
    states: dict[str, dict[str, Any]] | None,
) -> list[str]:
    """Return candidate built-in light entity_ids for the calling satellite, ordered by preference."""
    candidates: list[str] = []
    sat = str(satellite or "").strip()
    if not sat:
        return []

    # Priority 1a: Identity Device rows
    for device in identity_devices or []:
        if not isinstance(device, dict) or not _device_has_satellite(device, sat):
            continue
        for eid in _device_lights(device):
            if eid not in candidates:
                candidates.append(eid)

    # Priority 1b: CapabilityIndex same-device sibling entities
    if capability_index is not None and sat in getattr(capability_index, "by_entity", {}):
        try:
            same_device = capability_index.nearby(sat, domain="light")
            sat_device = capability_index.device_of(sat)
            for eid in same_device:
                if sat_device and capability_index.device_of(eid) != sat_device:
                    continue
                if eid not in candidates:
                    candidates.append(eid)
            # Also include lights on same device not returned as "nearby" if any.
            for eid, cap in capability_index.by_entity.items():
                if not _is_light_entity(eid):
                    continue
                if sat_device and cap.get("device_id") == sat_device and eid not in candidates:
                    candidates.append(eid)
        except Exception:
            log.debug("[night_light] capability index built-in lookup failed", exc_info=True)

    def builtin_rank(eid: str) -> tuple[int, str]:
        st = _state_for(states, eid)
        return (0 if _is_builtin_name(eid, st) else 1, eid)

    return sorted(candidates, key=builtin_rank)


def _room_for_satellite(
    satellite: str | None,
    identity_devices: list[dict[str, Any]] | None,
    capability_index: Any | None,
) -> str | None:
    sat = str(satellite or "").strip()
    if not sat:
        return None
    for device in identity_devices or []:
        if not isinstance(device, dict) or not _device_has_satellite(device, sat):
            continue
        room = str(device.get("room") or "").strip()
        if room:
            return room
        hub_area = str(device.get("hub_area") or "").strip()
        if hub_area:
            return hub_area
    if capability_index is not None and sat in getattr(capability_index, "by_entity", {}):
        try:
            area_id = capability_index.area_of(sat)
            if area_id:
                return capability_index.area_name(area_id) or area_id
        except Exception:
            log.debug("[night_light] capability index area lookup failed", exc_info=True)
    return None


def _same_room(explicit_room: str | None, satellite_room: str | None) -> bool:
    if not explicit_room or not satellite_room:
        return False
    return _norm(explicit_room) == _norm(satellite_room)


def _lights_in_room(
    room: str,
    states: dict[str, dict[str, Any]] | None,
    capability_index: Any | None,
) -> list[str]:
    room_norm = _norm(room)
    found: list[str] = []
    if capability_index is not None:
        try:
            area_id = capability_index.area_id_for(room) or capability_index.area_in_text(room)
            if area_id:
                found.extend(eid for eid in capability_index.in_area(area_id, domain="light") if _is_light_entity(eid))
        except Exception:
            log.debug("[night_light] capability index room lookup failed", exc_info=True)

    # Also inspect HA states by area/room attributes when available.
    for eid, st in (states or {}).items():
        if not _is_light_entity(eid) or eid in found:
            continue
        attrs = (st or {}).get("attributes") or {}
        for key in ("area_id", "room", "area"):
            value = _norm(attrs.get(key))
            if value and value == room_norm:
                found.append(eid)
                break
    return list(dict.fromkeys(found))


def select_night_light_candidate(
    candidates: list[str],
    states: dict[str, dict[str, Any]] | None,
    *,
    for_turn_off: bool = False,
) -> str | None:
    ranked = []
    for eid in candidates:
        st = _state_for(states, eid)
        if not is_dimmable_light(eid, st):
            continue
        rank = _rank_turn_off_candidate(eid, st) if for_turn_off else _rank_room_candidate(eid, st)
        ranked.append((rank, eid))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[0])
    return ranked[0][1]


def _clamp_brightness(value: int | None) -> int:
    if value is None:
        return NIGHT_LIGHT_BRIGHTNESS_PCT
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return NIGHT_LIGHT_BRIGHTNESS_PCT
    return max(1, min(25, parsed))


async def handle_night_light(
    req: NightLightRequest,
    *,
    may_control: Callable[[str], Awaitable[bool | str]] | None = None,
    identity_devices: list[dict[str, Any]] | None = None,
    capability_index: Any | None = None,
) -> ExecutionResult:
    ctx = req.user_context
    action = req.action
    requested_room = (req.room or "").strip() or None
    brightness = _clamp_brightness(req.brightness_pct)
    satellite = str(getattr(ctx, "voice_satellite", None) or "").strip() or None

    # Load HA states if possible (best-effort).
    states: dict[str, dict[str, Any]] = {}
    try:
        ha_url, ha_token = hardware_router.hub_pair(ctx)
        if not ha_url or not ha_token:
            ha_url, ha_token = ctx.ha_url, ctx.ha_token
        if ha_url and ha_token:
            raw_states = await ha_client.get_states(ha_url, ha_token)
            if isinstance(raw_states, list):
                for st in raw_states:
                    if isinstance(st, dict) and st.get("entity_id"):
                        states[str(st["entity_id"])] = st
    except Exception:
        log.debug("[night_light] failed to load HA states", exc_info=True)

    # Resolve satellite room for "no different explicit room" and for Priority 2.
    satellite_room = _room_for_satellite(satellite, identity_devices, capability_index)
    explicit_is_different = bool(requested_room and (not satellite_room or not _same_room(requested_room, satellite_room)))

    if action == "turn_off":
        return await _handle_turn_off(
            req, may_control=may_control, identity_devices=identity_devices,
            capability_index=capability_index, states=states, satellite=satellite,
            requested_room=requested_room, satellite_room=satellite_room,
            explicit_is_different=explicit_is_different,
        )

    # TURN ON
    # Priority 1: built-in light when no different explicit room was requested.
    if satellite and not explicit_is_different:
        builtin_candidates = find_builtin_device_light(satellite, identity_devices, capability_index, states)
        for eid in builtin_candidates:
            st = _state_for(states, eid)
            if not _is_light_entity(eid):
                continue
            if _is_unavailable(st):
                continue
            if not await _may_control(may_control, eid):
                continue
            name = _entity_name(eid, st)
            brightness_arg = None if (st is not None and not is_dimmable_light(eid, st)) else brightness
            res = await handle_light(LightControlRequest(
                user_context=ctx, entity_id=eid, action="turn_on", brightness_pct=brightness_arg,
            ))
            if res.status in ("SUCCESS", "PARTIAL"):
                return ExecutionResult(
                    status=res.status,
                    message=res.message or f"Turned on {name}.",
                    service="night_light",
                    detail={
                        "selected_entity": eid,
                        "selection_tier": "device_builtin",
                        "room": satellite_room,
                        "brightness_pct": brightness,
                        "name": name,
                    },
                )
            # If this built-in candidate failed for a non-permission reason, try next;
            # if none work, fall through to Priority 2.

    # Priority 2: exactly one dimmable room light in same room/area.
    target_room = requested_room or satellite_room
    if not target_room:
        return ExecutionResult(
            status="FAILURE",
            message="I could not tell which room to turn a night light on in.",
            service="night_light",
            detail={
                "selected_entity": None,
                "selection_tier": None,
                "room": None,
                "brightness_pct": brightness,
            },
        )

    room_candidates = _lights_in_room(target_room, states, capability_index)
    allowed: list[str] = []
    for eid in room_candidates:
        st = _state_for(states, eid)
        if _is_unavailable(st):
            continue
        if not await _may_control(may_control, eid):
            continue
        allowed.append(eid)

    selected = select_night_light_candidate(allowed, states, for_turn_off=False)
    if not selected:
        return ExecutionResult(
            status="FAILURE",
            message=f"I could not find a dimmable night light in {target_room}.",
            service="night_light",
            detail={
                "selected_entity": None,
                "selection_tier": None,
                "room": target_room,
                "brightness_pct": brightness,
            },
        )

    st = _state_for(states, selected)
    name = _entity_name(selected, st)
    res = await handle_light(LightControlRequest(
        user_context=ctx, entity_id=selected, action="turn_on", brightness_pct=brightness,
    ))
    return ExecutionResult(
        status=res.status,
        message=res.message or f"Turned on {name}.",
        service="night_light",
        detail={
            "selected_entity": selected,
            "selection_tier": "room_dimmable",
            "room": target_room,
            "brightness_pct": brightness,
            "name": name,
        },
    )


async def _handle_turn_off(
    req: NightLightRequest,
    *,
    may_control: Callable[[str], Awaitable[bool | str]] | None,
    identity_devices: list[dict[str, Any]] | None,
    capability_index: Any | None,
    states: dict[str, dict[str, Any]],
    satellite: str | None,
    requested_room: str | None,
    satellite_room: str | None,
    explicit_is_different: bool,
) -> ExecutionResult:
    ctx = req.user_context

    # Prefer Priority 1 built-in light if it is currently "on"
    if satellite and not explicit_is_different:
        builtin_candidates = find_builtin_device_light(satellite, identity_devices, capability_index, states)
        for eid in builtin_candidates:
            st = _state_for(states, eid)
            if not await _may_control(may_control, eid):
                continue
            if _is_on(st):
                name = _entity_name(eid, st)
                res = await handle_light(LightControlRequest(user_context=ctx, entity_id=eid, action="turn_off"))
                return ExecutionResult(
                    status=res.status,
                    message=res.message or f"Turned off {name}.",
                    service="night_light",
                    detail={
                        "selected_entity": eid,
                        "selection_tier": "device_builtin",
                        "room": satellite_room,
                        "brightness_pct": None,
                        "name": name,
                    },
                )

    target_room = requested_room or satellite_room
    if not target_room:
        return ExecutionResult(
            status="FAILURE",
            message="I could not tell which room to turn a night light off in.",
            service="night_light",
            detail={
                "selected_entity": None,
                "selection_tier": None,
                "room": None,
                "brightness_pct": None,
            },
        )

    room_candidates = _lights_in_room(target_room, states, capability_index)
    on_allowed: list[str] = []
    for eid in room_candidates:
        st = _state_for(states, eid)
        if not _is_on(st):
            continue
        if not await _may_control(may_control, eid):
            continue
        # Only consider dimmable/night-light candidates; never turn off an arbitrary light.
        if not is_dimmable_light(eid, st):
            continue
        on_allowed.append(eid)

    # For turn_off we want dedicated/low-brightness preference. Re-rank explicitly.
    selected = None
    if on_allowed:
        selected = sorted(on_allowed, key=lambda e: _rank_turn_off_candidate(e, _state_for(states, e)))[0]

    if not selected:
        return ExecutionResult(
            status="FAILURE",
            message=f"I could not find a night light that is on in {target_room}.",
            service="night_light",
            detail={
                "selected_entity": None,
                "selection_tier": None,
                "room": target_room,
                "brightness_pct": None,
            },
        )

    st = _state_for(states, selected)
    name = _entity_name(selected, st)
    res = await handle_light(LightControlRequest(user_context=ctx, entity_id=selected, action="turn_off"))
    return ExecutionResult(
        status=res.status,
        message=res.message or f"Turned off {name}.",
        service="night_light",
        detail={
            "selected_entity": selected,
            "selection_tier": "room_dimmable",
            "room": target_room,
            "brightness_pct": None,
            "name": name,
        },
    )
