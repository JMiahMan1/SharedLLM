"""
Shared announce/broadcast fan-out used by HTTP routes and intercom handlers.

Lives outside main.py so handlers can import it without circular imports.
Dispatch is injected: main.py passes execute_announce so we never import main here.
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from services.common.hub_login import NO_HUB_MESSAGE
from services.execution.schemas import AnnouncementRequest, UserContext
from services.execution.schemas_intercom import IntercomAnnouncementRequest, IntercomBroadcastRequest
from services.execution.targets import resolve_targets

log = logging.getLogger("execution/announce_routes")

AnnounceFn = Callable[[AnnouncementRequest], Awaitable[Any]]


def _ha_creds(user_context: UserContext) -> tuple[str, str]:
    """The caller's own hub login, else the hub's; ("", "") when no hub is configured.

    Each target is announced through ``execute_announce``, which checks a caller on
    the hub's login may control that speaker.
    """
    from services.execution import hardware_router

    return hardware_router.hub_pair(user_context)


def _normalize_rooms(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    rooms: list[str] = []
    for item in value:
        if isinstance(item, str):
            item = item.strip()
            if item:
                rooms.append(item)
    return rooms


def _normalize_entity_ids(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    ids: list[str] = []
    for item in value:
        if isinstance(item, str):
            item = item.strip()
            if item:
                ids.append(item)
    return ids


async def _resolve_for_request(
    *,
    entity_ids: list[str] | None,
    rooms: list[str] | None,
    group_id: str | None,
    user_context: UserContext,
) -> list[str]:
    ha_url, ha_token = _ha_creds(user_context)
    if not ha_url or not ha_token:
        return []
    return await resolve_targets(
        entity_ids=entity_ids,
        rooms=rooms,
        group_id=group_id,
        ha_url=ha_url,
        ha_token=ha_token,
    )


async def _room_for_entity_id(ha_url: str, ha_token: str, entity_id: str) -> str | None:
    """Best-effort room/area name for an entity (for quiet-hours room overrides)."""
    if not entity_id:
        return None
    try:
        from services.execution.capability_index import routing_index

        idx = await routing_index(ha_url, ha_token, "announcement quiet hours")
    except Exception:
        return None
    try:
        cap = idx.by_entity_id.get(entity_id)
        area_id = getattr(cap, "area_id", None) if cap is not None else None
        if area_id:
            return idx.area_name(area_id) or str(area_id)
    except Exception:
        return None
    return None


async def run_announcement(
    req: IntercomAnnouncementRequest | Any,
    user_context: UserContext,
    announce_fn: AnnounceFn | None = None,
) -> dict:
    """Resolve targets and fan out announcements. Returns dict for ExecutionResult."""
    if announce_fn is None:
        from services.execution.main import execute_announce as announce_fn  # type: ignore

    ha_url, ha_token = _ha_creds(user_context)
    if not ha_url or not ha_token:
        return {
            "status": "FAILURE",
            "message": NO_HUB_MESSAGE,
            "detail": {"resolved": []},
        }

    entity_ids = _normalize_entity_ids(getattr(req, "target_devices", None) or getattr(req, "target_entity_ids", None))
    rooms = _normalize_rooms(getattr(req, "target_rooms", None))
    group_id = getattr(req, "group_id", None)
    emergency_bypass = bool(getattr(req, "emergency_bypass", False))

    from services.execution.capability_index import CapabilityIndexError, UnknownAreaError
    from services.execution.room_presence import RoomTargetError

    try:
        targets = await _resolve_for_request(
            entity_ids=entity_ids,
            rooms=rooms,
            group_id=group_id,
            user_context=user_context,
        )
    except RoomTargetError as e:
        # "The room <person> is in" when the hub cannot say (unknown, stale, no beacon): said, not guessed.
        return {"status": "FAILURE", "message": f"Not announced: {e}.", "detail": {"resolved": [], "rooms": rooms}}
    except (UnknownAreaError, CapabilityIndexError) as e:
        # A room the hub does not have, or a hub that did not say which devices are where.
        return {"status": "FAILURE", "message": f"Could not resolve announcement targets: {e}",
                "detail": {"resolved": [], "rooms": rooms}}
    if not targets:
        return {
            "status": "FAILURE",
            "message": "No announcement targets resolved. Set target_devices/target_entity_ids, target_rooms (room_speakers config), or group_id.",
            "detail": {"resolved": []},
        }

    # Quiet hours: hold non-emergency intercom announcements (emergency_bypass preserved).
    # Resolve room from explicit rooms first, then from resolved targets (entity_ids case).
    if not emergency_bypass:
        try:
            from services.common import quiet_hours as qh
            from services.common.http import get_client
            async with get_client() as client:
                settings = await qh.fetch_settings(client)
        except Exception:
            from services.common import quiet_hours as qh
            settings = qh.cached_settings() or {}
        room = rooms[0] if rooms else None
        if not room:
            for eid in targets:
                room = await _room_for_entity_id(ha_url, ha_token, eid)
                if room:
                    break
        person = str(getattr(user_context, "user", "") or "") or None
        if qh.is_quiet_hours(settings=settings, person=person, room=room,
                             emergency_bypass=emergency_bypass):
            return {
                "status": "SUCCESS",
                "message": "Announcement held during quiet hours.",
                "detail": {"resolved": [], "held_quiet_hours": True},
            }

    volume = getattr(req, "volume", None)
    results = []
    successes = 0
    for eid in targets:
        ann = AnnouncementRequest(
            user_context=user_context,
            entity_id=eid,
            message=req.message,
            volume=volume if volume is not None else 0.6,
        )
        try:
            r = await announce_fn(ann)
            ok = getattr(r, "status", None) == "SUCCESS" or (isinstance(r, dict) and r.get("status") == "SUCCESS")
            if ok:
                successes += 1
            results.append({"entity_id": eid, "result": _result_summary(r)})
        except Exception as e:
            log.error(f"[announce_routes] announce failed for {eid}: {e}")
            results.append({"entity_id": eid, "error": str(e)})

    status = "SUCCESS" if successes else "FAILURE"
    return {
        "status": status,
        "message": f"Announcement sent to {successes}/{len(targets)} devices",
        "detail": {"targets": results, "resolved": targets},
    }


async def run_broadcast(
    req: IntercomBroadcastRequest | Any,
    user_context: UserContext,
    announce_fn: AnnounceFn | None = None,
) -> dict:
    """Same as announcement but accepts broadcast-shaped request (rooms/entities/group)."""
    entity_ids = getattr(req, "target_entity_ids", None) or []
    rooms = getattr(req, "target_rooms", None) or []
    group_id = getattr(req, "group_id", None)

    # Broadcast-shaped body may reuse announcement fan-out
    class _Shim:
        pass

    shim = _Shim()
    shim.target_devices = entity_ids
    shim.target_entity_ids = entity_ids
    shim.target_rooms = rooms
    shim.group_id = group_id
    shim.message = req.message
    shim.volume = getattr(req, "volume", None)
    return await run_announcement(shim, user_context, announce_fn=announce_fn)


def _result_summary(r: Any) -> dict:
    if r is None:
        return {"status": "UNKNOWN"}
    if isinstance(r, dict):
        return {"status": r.get("status"), "message": r.get("message")}
    return {
        "status": getattr(r, "status", None),
        "message": getattr(r, "message", None),
    }
