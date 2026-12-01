"""Admin device identity: merge two records, delete one, and suggest duplicates.

The same physical phone can register twice when its software is replaced (a
Fire tablet flashed from FireOS to LineageOS reports a new ``device_key`` and a
new OS version), or when a client loses its local key. Jarvis keeps both rows
because it cannot prove they are one device. An admin can merge them here.

A merge keeps the KEEP row's identity -- its ``device_key``, agent key and the
model/OS/app facts it reports -- and moves the MERGE row's history and any
details KEEP is missing onto it. Everything happens in one transaction, and the
old row is recorded in a ``merged`` DeviceEvent before it is removed, so the
history is not silently rewritten.

Duplicate suggestions are just that: suggestions. Nothing is merged without an
admin choosing it. A shared hardware id is strong evidence. A matching
manufacturer, model, owner and kind is weaker, and only counts when one record
stopped checking in around the time the other first appeared (a reflash, not two
phones bought together).

The MAC helpers are best-effort. Android randomises its Wi-Fi MAC per network
unless the owner turns that off, so a MAC is a useful signal, never proof.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import re
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session, delete, select

from services.identity import audit
from services.identity.models import (
    AssistantConversation,
    CapabilityInventory,
    Device,
    DeviceEvent,
    GuardUnlockRequest,
    UnifiedPushRegistration,
)

log = logging.getLogger("identity.device_identity")

#: Phones and tablets are one family: a device first detected as a phone and
#: later as a tablet is still the same device. Every other kind may only merge
#: with the same kind (a satellite with a satellite, a light with a light).
MOBILE_KINDS = frozenset({"phone", "tablet"})

#: How close one device's last check-in has to be to the other's first for the
#: weaker model/owner suggestion to count.
DUPLICATE_WINDOW = timedelta(days=14)

#: Fill-in order for the merge dialog's summary. Only empty KEEP fields are
#: filled; KEEP is the record whose identity wins.
FILL_FIELDS: tuple[tuple[str, str], ...] = (
    ("label", "name"),
    ("owner_username", "owner"),
    ("room", "room"),
    ("hub_area", "area"),
    ("hardware_id", "hardware id"),
    ("hub_device_id", "hub device id"),
)


class DeviceIdentityError(ValueError):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def _now() -> str:
    return datetime.now().isoformat()


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=None) if parsed.tzinfo is not None else parsed


def _json_object(value: str | None) -> dict[str, Any]:
    try:
        parsed = json.loads(value or "{}")
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _json_list(value: str | None) -> list[Any]:
    try:
        parsed = json.loads(value or "[]")
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _empty_list(value: str | None) -> bool:
    return not _json_list(value)


def _device_name(device: Device) -> str:
    return device.label or device.model or device.device_key


def kinds_compatible(a: str, b: str) -> bool:
    """Whether two device kinds describe the same physical device.

    Phone and tablet may merge with each other (a reflash or a corrected form
    factor). Every other kind only merges with itself: an assistant is not a
    light, and a voice satellite is not a phone.
    """
    a, b = (a or "").strip().lower(), (b or "").strip().lower()
    if a in MOBILE_KINDS and b in MOBILE_KINDS:
        return True
    return bool(a) and a == b


def _fill_from_merge(keep: Device, merge: Device) -> list[str]:
    """Fill KEEP's empty identity fields from MERGE, returning what moved."""
    moved: list[str] = []
    for field, label in FILL_FIELDS:
        if not getattr(keep, field, None) and getattr(merge, field, None):
            setattr(keep, field, getattr(merge, field))
            moved.append(label)
    if _empty_list(keep.entity_ids) and not _empty_list(merge.entity_ids):
        keep.entity_ids = merge.entity_ids
        moved.append("hub entities")
    return moved


def _union_capabilities(keep: Device, merge: Device) -> list[str]:
    """KEEP wins a capability both records report; MERGE adds the rest."""
    keep_caps = _json_object(keep.capabilities)
    merge_caps = _json_object(merge.capabilities)
    added = sorted(set(merge_caps) - set(keep_caps))
    keep.capabilities = json.dumps({**merge_caps, **keep_caps})
    return added


def _snapshot(device: Device) -> dict[str, Any]:
    """Every column of a device row, for the merged event's record."""
    return {name: getattr(device, name, None) for name in Device.model_fields}


def _most_recent(a: Device, b: Device) -> tuple[Device, Device]:
    """The record an admin would keep by default: the one seen most recently."""
    def order(d: Device) -> tuple[str, str, int]:
        return (d.last_seen_at or "", d.first_seen_at or "", d.id or 0)

    return (a, b) if order(a) >= order(b) else (b, a)


def _event_count(session: Session, device_key: str) -> int:
    return len(session.exec(select(DeviceEvent).where(DeviceEvent.device_key == device_key)).all())


def _push_registration_count(session: Session, device_key: str) -> int:
    return len(session.exec(
        select(UnifiedPushRegistration).where(UnifiedPushRegistration.device_id == device_key)
    ).all())


def _moves(session: Session, keep: Device, merge: Device) -> list[str]:
    """What a merge in this direction would move, in words for the dialog."""
    moves: list[str] = []
    events = _event_count(session, merge.device_key)
    if events:
        moves.append(f"{events} history event{'s' if events != 1 else ''}")
    push_registrations = _push_registration_count(session, merge.device_key)
    if push_registrations:
        moves.append(f"{push_registrations} push registration{'s' if push_registrations != 1 else ''} removed")
    added = sorted(set(_json_object(merge.capabilities)) - set(_json_object(keep.capabilities)))
    if added:
        moves.append("capabilities: " + ", ".join(added[:6]) + ("..." if len(added) > 6 else ""))
    missing = [label for field, label in FILL_FIELDS
               if not getattr(keep, field, None) and getattr(merge, field, None)]
    if _empty_list(keep.entity_ids) and not _empty_list(merge.entity_ids):
        missing.append("hub entities")
    if missing:
        moves.append("fills in: " + ", ".join(missing))
    moves.append(f"the record {merge.device_key} is removed")
    return moves


def merge_devices(session: Session, keep_key: str, merge_key: str, *, actor: str) -> Device:
    """Merge MERGE into KEEP in one transaction and return the updated KEEP."""
    keep = session.exec(select(Device).where(Device.device_key == keep_key)).first()
    merge = session.exec(select(Device).where(Device.device_key == merge_key)).first()
    if keep is None or merge is None:
        raise DeviceIdentityError("No such device", 404)
    if keep.device_key == merge.device_key:
        raise DeviceIdentityError("Choose two different devices to merge", 400)
    if not kinds_compatible(keep.kind, merge.kind):
        raise DeviceIdentityError(
            f"A {keep.kind} cannot be merged with a {merge.kind}", 409
        )

    snapshot = _snapshot(merge)
    try:
        moved = _fill_from_merge(keep, merge)
        added_caps = _union_capabilities(keep, merge)

        # The merged record's history belongs to the kept device from now on.
        for model in (DeviceEvent, CapabilityInventory, GuardUnlockRequest):
            for row in session.exec(select(model).where(model.device_key == merge.device_key)).all():
                row.device_key = keep.device_key
                if isinstance(row, GuardUnlockRequest):
                    row.device_kind = keep.kind
                session.add(row)
        for row in session.exec(
            select(AssistantConversation).where(AssistantConversation.device_key == merge.device_key)
        ).all():
            row.device_key = keep.device_key
            session.add(row)

        # The merged install no longer exists: its push endpoints would post to
        # a device that is gone. KEEP keeps its own live registrations.
        session.exec(
            delete(UnifiedPushRegistration).where(UnifiedPushRegistration.device_id == merge.device_key)
        )

        # Keep the activity clock the physical device actually has: the newer
        # check-in and the older first sighting.
        if merge.last_seen_at and (not keep.last_seen_at or merge.last_seen_at > keep.last_seen_at):
            keep.last_seen_at = merge.last_seen_at
        if merge.first_seen_at and (not keep.first_seen_at or merge.first_seen_at < keep.first_seen_at):
            keep.first_seen_at = merge.first_seen_at
        if merge.archived_at is None and keep.archived_at is not None:
            keep.archived_at = None

        session.add(DeviceEvent(
            device_key=keep.device_key,
            username=actor,
            event="merged",
            extra=json.dumps({
                "merged_device_key": merge.device_key,
                "device": snapshot,
                "filled": moved,
                "capabilities_added": added_caps,
            }, default=str),
            at=_now(),
        ))
        audit.record(
            session,
            actor=actor,
            actor_kind="user",
            action="device.merge",
            target=keep.owner_username,
            note=json.dumps({"keep": keep.device_key, "merged": merge.device_key,
                             "filled": moved, "capabilities_added": added_caps}),
            commit=False,
        )
        session.add(keep)
        session.delete(merge)
        session.commit()
    except Exception:
        session.rollback()
        raise

    session.refresh(keep)
    log.info("merged device %s into %s (%s)", merge_key, keep_key, actor)
    return keep


def delete_device(session: Session, device_key: str, *, actor: str, why: str = "admin") -> dict[str, Any]:
    """Hard-delete a device, its agent key and the data that belongs to it.

    The audit trail is kept (an audit event, not a DeviceEvent): the device row
    is gone, but who removed which device and when survives. Conversations are
    unlinked rather than deleted, because they are content, not device metadata.
    """
    device = session.exec(select(Device).where(Device.device_key == device_key)).first()
    if device is None:
        raise DeviceIdentityError("No such device", 404)

    item = {
        "device_key": device.device_key,
        "name": _device_name(device),
        "kind": device.kind,
        "owner": device.owner_username,
        "last_seen": device.last_seen_at,
        "archived_at": device.archived_at,
    }
    try:
        counts: dict[str, int] = {}
        for name, model in (("events", DeviceEvent), ("capability_reports", CapabilityInventory),
                            ("unlock_requests", GuardUnlockRequest)):
            result = session.exec(delete(model).where(model.device_key == device_key))  # type: ignore[call-overload]
            counts[name] = int(result.rowcount or 0)
        conversations = session.exec(
            select(AssistantConversation).where(AssistantConversation.device_key == device_key)
        ).all()
        for row in conversations:
            row.device_key = None
            session.add(row)
        counts["conversations_unlinked"] = len(conversations)
        result = session.exec(
            delete(UnifiedPushRegistration).where(UnifiedPushRegistration.device_id == device_key)
        )
        counts["push_registrations"] = int(result.rowcount or 0)

        had_key = bool(device.agent_key_hash)
        device.agent_key_hash = ""
        device.agent_key_created_at = None
        device.revoked = True
        audit.record(
            session,
            actor=actor,
            actor_kind="user",
            action="device.delete",
            target=device.owner_username,
            note=json.dumps({"device_key": device_key, "why": why, "agent_key_revoked": had_key, **counts}),
            commit=False,
        )
        session.delete(device)
        session.commit()
    except Exception:
        session.rollback()
        raise

    log.info("deleted device %s (%s): %s", device_key, why, counts)
    return {"status": "deleted", **item, **counts, "agent_key_revoked": had_key}


def _normalise_manufacturer(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def same_manufacturer(a: str | None, b: str | None) -> bool:
    """Case/punctuation-insensitively equal, or one a truncation of the other.

    Device reports have truncated a manufacturer to a fixed width before
    ("AMAZO" for "Amazon"), so a prefix match counts when both are long enough
    to be meaningful.
    """
    left, right = _normalise_manufacturer(a), _normalise_manufacturer(b)
    if not left or not right:
        return False
    if left == right:
        return True
    shorter, longer = sorted((left, right), key=len)
    return len(shorter) >= 3 and longer.startswith(shorter)


def _normalise_model(value: str | None) -> str:
    return " ".join((value or "").lower().split())


def _nearby(a: Device, b: Device) -> bool:
    """Whether one record stopped checking in around when the other appeared."""
    pairs = ((_parse(a.last_seen_at), _parse(b.first_seen_at)),
             (_parse(b.last_seen_at), _parse(a.first_seen_at)))
    return any(
        stopped is not None and appeared is not None and abs(stopped - appeared) <= DUPLICATE_WINDOW
        for stopped, appeared in pairs
    )


def _medium_reason(keep: Device, merge: Device) -> str:
    owner = f"@{keep.owner_username}" if keep.owner_username else "shared"
    return (f"same {keep.manufacturer} {keep.model} for {owner}; one record stopped checking in "
            f"around when the other first appeared")


def duplicate_pairs(session: Session) -> list[dict[str, Any]]:
    """Candidate duplicate pairs, strongest first. Suggestions only."""
    devices = list(session.exec(select(Device).where(Device.archived_at.is_(None))).all())  # type: ignore[union-attr]
    pairs: list[dict[str, Any]] = []
    seen: set[frozenset[str]] = set()

    def add(keep: Device, merge: Device, reason: str, confidence: str) -> None:
        marker = frozenset((keep.device_key, merge.device_key))
        if marker in seen:
            return
        seen.add(marker)
        pairs.append({
            "reason": reason,
            "confidence": confidence,
            "keep_key": keep.device_key,
            "merge_key": merge.device_key,
            "keep": keep,
            "merge": merge,
            "history_events": _event_count(session, merge.device_key),
            "moves": _moves(session, keep, merge),
        })

    by_hardware: dict[str, list[Device]] = {}
    for device in devices:
        if device.hardware_id:
            by_hardware.setdefault(device.hardware_id, []).append(device)
    for hardware, group in by_hardware.items():
        for i, left in enumerate(group):
            for right in group[i + 1:]:
                if not kinds_compatible(left.kind, right.kind):
                    continue
                keep, merge = _most_recent(left, right)
                add(keep, merge, f"same hardware identity {hardware}", "high")

    for i, left in enumerate(devices):
        for right in devices[i + 1:]:
            if frozenset((left.device_key, right.device_key)) in seen:
                continue
            if not kinds_compatible(left.kind, right.kind):
                continue
            if left.kind not in MOBILE_KINDS and left.kind != right.kind:
                continue
            if (left.owner_username or None) != (right.owner_username or None):
                continue
            if not same_manufacturer(left.manufacturer, right.manufacturer):
                continue
            if not left.manufacturer or not right.manufacturer:
                continue
            if _normalise_model(left.model) != _normalise_model(right.model) or not left.model:
                continue
            if not _nearby(left, right):
                continue
            keep, merge = _most_recent(left, right)
            add(keep, merge, _medium_reason(keep, merge), "medium")

    pairs.sort(key=lambda p: (p["confidence"] != "high", p["keep_key"], p["merge_key"]))
    return pairs


# -- MAC address helpers -----------------------------------------------------------------------

def is_private_lan_ip(value: str | None) -> bool:
    """A private/ULA address, not loopback or link-local (the gateway's own hop)."""
    if not value:
        return False
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return False
    return bool(
        address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
    )


def normalize_mac(value: str | None) -> str | None:
    """``AA-BB-CC-DD-EE-FF`` -> ``mac:aa:bb:cc:dd:ee:ff``; None if it is not a MAC."""
    if not value or not isinstance(value, str):
        return None
    cleaned = re.sub(r"[^0-9a-f]", "", value.lower())
    if len(cleaned) != 12 or cleaned in {"000000000000", "ffffffffffff"}:
        return None
    return "mac:" + ":".join(cleaned[i:i + 2] for i in range(0, 12, 2))


def _attribute_values(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, (list, tuple, set)):
        return [v for v in value if isinstance(v, str)]
    return []


def mac_for_ip(states: Any, ip: str) -> str | None:
    """The MAC a Home Assistant device_tracker says belongs to ``ip``, if any."""
    if not isinstance(states, list) or not ip:
        return None
    wanted = ip.strip()
    for state in states:
        if not isinstance(state, dict):
            continue
        entity_id = str(state.get("entity_id") or "")
        if not entity_id.startswith("device_tracker."):
            continue
        attrs = state.get("attributes")
        if not isinstance(attrs, dict):
            continue
        addresses = _attribute_values(attrs.get("ip")) + _attribute_values(attrs.get("ip_address"))
        if wanted not in (a.strip() for a in addresses):
            continue
        for key in ("mac", "mac_address"):
            mac = normalize_mac(attrs.get(key))
            if mac:
                return mac
    return None
