"""Shared devices HomeHub knows, as identity ``Device`` rows: voice satellites, speakers, TVs.

A phone names its owner by signing in; a voice satellite never can. So every
voice satellite and speaker/TV media player HomeHub knows is copied here
(``sync``, from HomeHub's ``GET /hub/voice/devices``) and an admin assigns each
one to a person, or leaves it shared, and may give it a room. A spoken request
from a satellite then resolves in this order (docs/VOICE_RECOGNITION.md):

1. the speaker its voice identifies;
2. else the person the satellite is assigned to (``owner_for``);
3. else the default user.

Each row is keyed by the device's stable hardware identity (``hardware_id``:
its MAC, else HomeHub's device id), never by its name, so renaming a satellite
or its entity keeps its assignment. Nothing here is hardcoded: the list is
whatever HomeHub reports.

``owner_for`` is called on every spoken request, so it is cached in process for
``CACHE_TTL_S`` and the cache is cleared whenever an assignment or a sync
changes something.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime
from typing import Any

from sqlmodel import Session, select

from services.identity import device_archive
from services.identity.household_account import is_household
from services.identity.models import Device, HubDeviceAssignment, User

log = logging.getLogger("identity.hub_devices")

#: The kinds a hub device can be (a satellite with a speaker is a voice_satellite).
HUB_KINDS = ("voice_satellite", "speaker", "tv")
KEY_PREFIX = "hub:"
#: How long a satellite's assignment is trusted before it is read again; any
#: change made here clears it at once.
CACHE_TTL_S = 30.0
#: How often identity asks HomeHub for its devices.
SYNC_INTERVAL_S = 600.0

_lock = threading.Lock()
_cache: dict[str, tuple[float, dict | None]] = {}


class HubDeviceError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def clear_cache() -> None:
    with _lock:
        _cache.clear()


def entity_list(device: Device) -> list[str]:
    try:
        ids = json.loads(device.entity_ids or "[]")
    except (TypeError, ValueError):
        return []
    return [str(i) for i in ids if isinstance(i, str)] if isinstance(ids, list) else []


def is_hub_device(device: Device) -> bool:
    return bool(device.hardware_id) and device.device_key.startswith(KEY_PREFIX)


def _clean(value: Any, limit: int = 120) -> str | None:
    text = str(value).strip()[:limit] if isinstance(value, (str, int, float)) else ""
    return text or None


def _parse(item: Any) -> dict | None:
    """One device from HomeHub, or None when it is not one we can key."""
    if not isinstance(item, dict):
        return None
    hardware_id = _clean(item.get("hardware_id"), 80)
    kind = item.get("kind")
    if not hardware_id or kind not in HUB_KINDS:
        return None
    entities = [e for e in (item.get("entity_ids") or []) if isinstance(e, str) and "." in e][:20]
    if not entities:
        return None
    return {
        "hardware_id": hardware_id.lower(),
        "hub_device_id": _clean(item.get("hub_device_id"), 80),
        "kind": kind,
        "label": _clean(item.get("name")) or entities[0],
        "hub_area": _clean(item.get("area")),
        "entity_ids": sorted(set(entities)),
        "manufacturer": _clean(item.get("manufacturer")),
        "model": _clean(item.get("model")),
    }


def sync(session: Session, devices: list[Any]) -> dict[str, int]:
    """Copy HomeHub's devices in. New ones arrive shared and with no room; an
    existing one keeps its assignment and room, and only what HomeHub owns
    (name, kind, area, entities, model) is refreshed. A device HomeHub no
    longer lists is left alone: the archive sweep retires it if it stays gone.
    """
    now = datetime.now().isoformat()  # the same clock as device_archive
    added = updated = 0
    seen: set[str] = set()
    for raw in devices:
        item = _parse(raw)
        if item is None or item["hardware_id"] in seen:
            continue
        seen.add(item["hardware_id"])
        key = KEY_PREFIX + item["hardware_id"]
        row = session.exec(select(Device).where(Device.device_key == key)).first()
        if row is None:
            row = Device(device_key=key, kind=item["kind"], registered_by="hub", owner_username=None)
            added += 1
        else:
            updated += 1
        row.hardware_id = item["hardware_id"]
        row.hub_device_id = item["hub_device_id"]
        row.kind = item["kind"]
        row.label = item["label"]
        row.hub_area = item["hub_area"]
        row.entity_ids = json.dumps(item["entity_ids"])
        row.manufacturer = item["manufacturer"] or row.manufacturer
        row.model = item["model"] or row.model
        row.revoked = False
        device_archive.seen(session, row, now)
        session.add(row)
    session.commit()
    clear_cache()
    return {"added": added, "updated": updated, "reported": len(seen)}


def assigned_usernames(session: Session, device: Device) -> list[str]:
    """All people assigned to a hub device, in the order they were added.

    An older row that only has ``owner_username`` (from before multiple
    assignments existed) counts as its one assigned person, so existing data and
    HomeHub syncs need no destructive migration.
    """
    names: list[str] = []
    if device.id is not None:
        rows = session.exec(
            select(HubDeviceAssignment)
            .where(HubDeviceAssignment.device_id == device.id)
            .order_by(HubDeviceAssignment.id)
        ).all()
        for row in rows:
            name = (row.username or "").strip().lower()
            if name and name not in names:
                names.append(name)
    if names:
        return names
    legacy = (device.owner_username or "").strip().lower()
    return [legacy] if legacy else []


def _write_assignments(session: Session, device: Device, usernames: list[str]) -> None:
    """Replace a device's assignment rows and mirror the legacy single-owner field."""
    if device.id is not None:
        for old in session.exec(
            select(HubDeviceAssignment).where(HubDeviceAssignment.device_id == device.id)
        ).all():
            session.delete(old)
        # Flush the deletes before inserting the replacement rows so a person
        # kept in the new list does not trip the (device_id, username) unique
        # constraint during SQLAlchemy's batched commit ordering.
        session.flush()
        for name in usernames:
            session.add(HubDeviceAssignment(device_id=device.id, username=name))
    device.owner_username = usernames[0] if len(usernames) == 1 else None


def read(session: Session, device: Device, names: dict[str, str]) -> dict[str, Any]:
    assigned = assigned_usernames(session, device)
    sole = assigned[0] if len(assigned) == 1 else None
    return {
        "device_key": device.device_key,
        "hardware_id": device.hardware_id,
        "hub_device_id": device.hub_device_id,
        "kind": device.kind,
        "label": device.label,
        "entity_ids": entity_list(device),
        "owner_username": sole,
        "owner_name": names.get(sole) if sole else None,
        "assigned_usernames": assigned,
        "assigned_people": [
            {"username": name, "name": names.get(name, name)} for name in assigned
        ],
        "assignment": "person" if len(assigned) == 1 else ("multi" if assigned else "shared"),
        "room": device.room,
        "hub_area": device.hub_area,
        "manufacturer": device.manufacturer,
        "model": device.model,
        "last_seen_at": device.last_seen_at,
        "archived_at": device.archived_at,
    }


def listing(session: Session) -> list[dict[str, Any]]:
    names = {u.username: (u.display_name or u.username) for u in session.exec(select(User)).all()}
    rows = [d for d in session.exec(select(Device).where(Device.kind.in_(HUB_KINDS))).all() if is_hub_device(d)]  # type: ignore[attr-defined]
    order = {k: i for i, k in enumerate(HUB_KINDS)}
    rows.sort(key=lambda d: (order.get(d.kind, 9), (d.label or "").lower()))
    return [read(session, d, names) for d in rows]


def _person(session: Session, raw: Any) -> str:
    """Validate one username an admin wants to assign; return its normal form."""
    name = str(raw).strip().lower() if raw is not None else ""
    if not name:
        raise HubDeviceError("Enter a person's username.", 422)
    person = session.exec(select(User).where(User.username == name)).first()
    if person is None:
        raise HubDeviceError("No such person.", 422)
    if person.is_system_default or is_household(person):
        raise HubDeviceError("Leave it shared instead: shared devices already answer as the default user.", 422)
    return name


def assign(session: Session, device_key: str, body: dict[str, Any]) -> tuple[Device, list[dict[str, str]]]:
    """Set a hub device's assigned people and/or ``room``.

    Assignment fields (send at most one):
    * ``owner_username`` -- legacy single person; null/"" makes it shared;
    * ``assigned_usernames`` -- replace the whole list of assigned people;
    * ``add_assigned_username`` -- add one person without dropping the others;
    * ``remove_assigned_username`` -- remove one person from the list.

    ``owner_username=null`` and ``assigned_usernames=[]`` are equivalent (both mean shared).
    The legacy ``owner_username`` field on the Device row mirrors the sole assignee
    when there is exactly one, and is ``None`` for shared/multi-person assignments.
    """
    row = session.exec(select(Device).where(Device.device_key == device_key)).first()
    if row is None or not is_hub_device(row):
        raise HubDeviceError("No such shared device.", 404)
    assign_fields = [
        key for key in ("owner_username", "assigned_usernames",
                        "add_assigned_username", "remove_assigned_username")
        if key in body
    ]
    if len(assign_fields) > 1:
        raise HubDeviceError(
            "Send one of owner_username, assigned_usernames, add_assigned_username "
            "or remove_assigned_username (plus room).", 422,
        )
    # Validate equivalence: owner_username=null/"" must be treated same as assigned_usernames=[]
    # This is enforced by the logic below (both produce updated=[]).
    changes = []
    current = assigned_usernames(session, row)
    updated = list(current)
    field = "assigned_usernames"
    if "owner_username" in body:
        field = "owner_username"
        raw = body.get("owner_username")
        owner = _person(session, raw) if raw not in (None, "") else None
        updated = [owner] if owner else []
    elif "assigned_usernames" in body:
        raw_list = body.get("assigned_usernames")
        if not isinstance(raw_list, list):
            raise HubDeviceError("assigned_usernames must be a list of usernames.", 422)
        if len(raw_list) > 20:
            raise HubDeviceError("A shared device can be assigned to at most 20 people.", 422)
        updated = []
        for raw in raw_list:
            name = _person(session, raw)
            if name not in updated:
                updated.append(name)
    elif "add_assigned_username" in body:
        name = _person(session, body.get("add_assigned_username"))
        if name not in updated:
            updated.append(name)
    elif "remove_assigned_username" in body:
        raw = body.get("remove_assigned_username")
        name = str(raw).strip().lower() if raw is not None else ""
        if not name or name not in updated:
            raise HubDeviceError("That person is not assigned to this device.", 422)
        updated = [u for u in updated if u != name]
    if updated != current:
        def label(names: list[str]) -> str:
            return ", ".join(names) if names else "shared"
        changes.append({"field": field, "change": f"{label(current)} -> {label(updated)}"})
        _write_assignments(session, row, updated)
    if "room" in body:
        room = _clean(body.get("room"), 60)
        if room != row.room:
            changes.append({"field": "room", "change": f"{row.room or '-'} -> {room or '-'}"})
            row.room = room
    session.add(row)
    session.commit()
    clear_cache()
    return row, changes


def owner_for(session: Session, entity_id: str | None) -> dict | None:
    """The hub device an entity belongs to, with its assignment; None when unknown.

    ``username`` is the sole assigned person, or None when the device is shared
    by several people or nobody. ``assigned_usernames`` always carries the full
    list, so resolution can fall back to the default account deterministically
    instead of guessing one of several people.
    """
    entity = (entity_id or "").strip()
    if not entity:
        return None
    now = time.monotonic()
    with _lock:
        hit = _cache.get(entity)
        if hit and now - hit[0] < CACHE_TTL_S:
            return {**hit[1], "assigned_usernames": list(hit[1].get("assigned_usernames", []))} if hit[1] else None
    found = None
    pattern = f'%"{entity}"%'
    for row in session.exec(select(Device).where(Device.entity_ids.like(pattern))).all():  # type: ignore[attr-defined]
        if is_hub_device(row) and not row.revoked and entity in entity_list(row):
            assigned = assigned_usernames(session, row)
            person = (
                session.exec(select(User).where(User.username == assigned[0])).first()
                if len(assigned) == 1 else None
            )
            found = {
                "device_key": row.device_key,
                "hardware_id": row.hardware_id,
                "kind": row.kind,
                "label": row.label,
                "room": row.room or row.hub_area,
                "username": person.username if person else None,
                "name": (person.display_name or person.username) if person else None,
                "family_role": getattr(person, "family_role", None) if person else None,
                "assigned_usernames": assigned,
            }
            break
    with _lock:
        _cache[entity] = (now, found)
    return {**found, "assigned_usernames": list(found.get("assigned_usernames", []))} if found else None


def find_person(session: Session, name: str | None) -> User | None:
    """The family member a spoken name means: their username, display name or its first word.

    Case and an "'s" ending are ignored; the system account is never a match, and
    a first name two people share matches nobody rather than a guess.
    """
    want = " ".join(str(name or "").lower().replace("\u2019", "'").split())
    if want.endswith("'s"):
        want = want[:-2]
    if not want:
        return None
    people = [u for u in session.exec(select(User)).all() if not u.is_system_default and not is_household(u)]
    for user in people:
        if want in (user.username.lower(), (user.display_name or "").strip().lower()):
            return user
    firsts = [u for u in people if (u.display_name or "").strip().lower().split()[:1] == [want]]
    return firsts[0] if len(firsts) == 1 else None


def person_devices(session: Session, name: str | None) -> dict[str, Any] | None:
    """A person and the hub devices assigned to them (satellites, speakers, TVs); None when no one matches."""
    user = find_person(session, name)
    if user is None:
        return None
    rows = session.exec(select(Device)).all()
    devices = [
        {"kind": d.kind, "label": d.label, "entity_ids": entity_list(d), "room": d.room or d.hub_area}
        for d in rows
        if is_hub_device(d) and not d.revoked and not d.archived_at
        and user.username in assigned_usernames(session, d)
    ]
    return {"username": user.username, "name": user.display_name or user.username, "devices": devices}


def fetch_from_hub() -> list[dict[str, Any]]:
    """HomeHub's voice satellites, speakers and TVs; HubDeviceError when it cannot say."""
    from services.identity.music_assistant import HubUnavailable, _hub_login, _hub_request

    hub_url, secret = _hub_login()
    if not hub_url:
        raise HubDeviceError("HomeHub is not set up (HOMEHUB_URL).", 503)
    try:
        body = _hub_request(hub_url, secret, "/hub/voice/devices")
    except HubUnavailable as exc:
        raise HubDeviceError(str(exc), 502) from None
    devices = body.get("devices") if isinstance(body, dict) else None
    if not isinstance(devices, list):
        raise HubDeviceError("HomeHub gave no device list.", 502)
    return devices


async def run(engine: Any) -> None:
    """Sync from HomeHub at start and every ``SYNC_INTERVAL_S``; a failure is logged, never fatal."""
    import asyncio

    await asyncio.sleep(20)
    while True:
        try:
            devices = await asyncio.to_thread(fetch_from_hub)
            with Session(engine) as session:
                result = sync(session, devices)
            log.info("[hub-devices] synced from HomeHub: %s", result)
        except HubDeviceError as exc:
            log.warning("[hub-devices] could not sync from HomeHub: %s", exc)
        except Exception as exc:  # the next sweep tries again
            log.warning("[hub-devices] sync failed: %s: %s", type(exc).__name__, exc)
        await asyncio.sleep(SYNC_INTERVAL_S)
