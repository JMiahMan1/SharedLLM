"""The last-played room of web/browser players, inherited as their ``area_id``.

A web player (``<Person>'s Web Player`` in Music Assistant, a browser or Sendspin tab, a
Cast receiver driven from one) is a player without a place: when it is created or
reconnected across sessions it arrives with no ``area_id``, so it shows up unroomed in
Devices > Rooms & places and in every room-based command.

This module keeps, per web player, the last physical room it was played from or
transferred through (``music_assistant.transfer_queue`` to or from it, where the other
player's room is a real room), and:

- inherits that room onto the web player entity when it has no room of its own (no
  entity area, no device area) and nobody has pinned one;
- follows the player cleanly when playback moves to another room (the inherited area is
  updated in place);
- never touches an explicitly pinned room: a person assigning the device's area by hand
  (``entries.update_device``) pins it, and clearing it by hand un-pins it so inheritance
  starts again.

The record is keyed by the entity's ``unique_id`` when it has one (Music Assistant keeps
it across sessions, so a recreated player finds its room back), else by its ``entity_id``.
It lives in the store's key-value table under ``web_player_rooms`` and survives restarts.
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any

log = logging.getLogger("homehub.web_player_rooms")

#: The store's key-value table row holding every record.
KV_KEY = "web_player_rooms"

#: A web player's name: "Alex's Web Player", "Web Player (Desktop)", even the old
#: blob-prefixed ``{"username":...}'s Web Player (Mobile)`` (docs/MEDIA_OVERHAUL.md BUG-78).
_WEB_PLAYER_NAME = re.compile(r"web\s*player", re.IGNORECASE)


def is_web_player(hub: Any, ent: Any) -> bool:
    """Whether ``ent`` is a web/browser media player (by its name or its device's)."""
    if ent is None or getattr(ent, "domain", "") != "media_player":
        return False
    if _WEB_PLAYER_NAME.search(hub.friendly_name(ent) or ""):
        return True
    dev = hub.devices.get(getattr(ent, "device_id", None) or "")
    return bool(dev is not None and _WEB_PLAYER_NAME.search(dev.display_name or ""))


def web_player_entities(hub: Any) -> list[Any]:
    """Every web player entity the hub knows, by entity id order."""
    return [e for eid, e in sorted(hub.entities.items()) if is_web_player(hub, e)]


def _records(hub: Any) -> dict[str, dict[str, Any]]:
    raw = hub.store.get_kv(KV_KEY, {}) if hub.store is not None else {}
    return raw if isinstance(raw, dict) else {}


def _save(hub: Any, records: dict[str, dict[str, Any]]) -> None:
    if hub.store is not None:
        hub.store.set_kv(KV_KEY, records)


def record_key(ent: Any) -> str:
    """The record key of an entity: its ``unique_id`` when it has one, else its ``entity_id``."""
    return str(getattr(ent, "unique_id", "") or "") or str(ent.entity_id)


def _resolve_area(hub: Any, area: Any) -> str | None:
    """An area by id or name, or None when the hub does not have it."""
    if area in (None, ""):
        return None
    text = str(area)
    if text in hub.areas:
        return text
    return hub.area_id_by_name(text)


def record_playback_room(hub: Any, entity_id: str, area: Any, *, source: str) -> dict[str, Any] | None:
    """Remember ``area`` as the last room web player ``entity_id`` played in.

    The record keeps its ``pinned`` flag (a manual room is never replaced by playback);
    when the player is not pinned and wears no room of its own -- or wears the room this
    record previously gave it -- the new room is inherited onto it right away, so a
    transfer to another room moves the player's area cleanly. Returns the record, or None
    when ``entity_id`` is not a web player or ``area`` is not a room the hub has.
    """
    ent = hub.entities.get(entity_id)
    if not is_web_player(hub, ent):
        return None
    area_id = _resolve_area(hub, area)
    if area_id is None:
        log.debug("web player %s: %r is not a room; not recorded", entity_id, area)
        return None
    records = _records(hub)
    key = record_key(ent)
    old = records.get(key) or {}
    if old.get("pinned"):
        return old  # a pinned room is frozen: playback never moves it, in memory or on the device
    record = {"area_id": area_id, "pinned": False, "source": source, "updated_at": time.time()}
    records[key] = record
    _save(hub, records)
    _apply_inherited(hub, ent, area_id, previous=old.get("area_id"))
    return record


def record_transfer(hub: Any, source_entity_id: str | None, target_entity_id: str | None) -> None:
    """After a ``music_assistant.transfer_queue``, follow the player through the room.

    Whichever end is a web player learns the other end's room: transferred *to* the web
    player from the Den speaker, it is in the Den now; transferred *from* it to the Den
    speaker, the person carrying it is in the Den, so that is its room next time. Two web
    players teach each other nothing (neither end is a physical room).
    """
    source = hub.entities.get(str(source_entity_id or "")) if source_entity_id else None
    target = hub.entities.get(str(target_entity_id or "")) if target_entity_id else None
    for web, other in ((target, source), (source, target)):
        if web is None or not is_web_player(hub, web):
            continue
        if other is None or is_web_player(hub, other):
            continue
        area_id = hub.entity_area_id(other.entity_id)
        if area_id:
            record_playback_room(hub, web.entity_id, area_id, source="transfer")


def note_manual_area(hub: Any, dev: Any) -> None:
    """A person set (or cleared) ``dev``'s room by hand: pin (or un-pin) its web players.

    A room given by hand is kept whatever playback does; clearing it lets the last-played
    room inheritance start again. Clears any stale inherited entity area so the device's
    explicit room wins cleanly in ``hub.entity_area_id()``.
    """
    records = _records(hub)
    changed = False
    to_inherit: list[Any] = []
    for ent in hub.entities.values():
        if ent.device_id != dev.id or not is_web_player(hub, ent):
            continue
        key = record_key(ent)
        old = records.get(key) or {}
        if dev.area_id:
            record = {"area_id": dev.area_id, "pinned": True, "source": "manual", "updated_at": time.time()}
            if ent.area_id:
                ent.area_id = None
                if hub.store is not None:
                    hub.store.save_entity(ent)
                hub.bus.fire("entity_registry_updated", {"action": "update", "entity_id": ent.entity_id})
        else:
            # Un-pinned: keep the last known room as the starting point, but let playback move it.
            record = {"area_id": old.get("area_id"), "pinned": False, "source": old.get("source") or "manual",
                      "updated_at": time.time()}
            if ent.area_id:
                ent.area_id = None
                if hub.store is not None:
                    hub.store.save_entity(ent)
                hub.bus.fire("entity_registry_updated", {"action": "update", "entity_id": ent.entity_id})
            to_inherit.append(ent)
        if record != old:
            records[key] = record
            changed = True
    if changed:
        _save(hub, records)
    for ent in to_inherit:
        inherit_room(hub, ent)


def _apply_inherited(hub: Any, ent: Any, area_id: str, *, previous: str | None) -> None:
    """Wear ``area_id`` when the entity has no room of its own, or only the one inheritance gave it."""
    dev = hub.devices.get(ent.device_id or "")
    if dev is not None and dev.area_id:
        return  # the device's room wins; the entity wears no area of its own
    if ent.area_id and ent.area_id != previous:
        return  # it wears a room nobody inherited (moved somewhere else); not ours to rewrite
    ent.area_id = area_id
    if hub.store is not None:
        hub.store.save_entity(ent)
    hub.bus.fire("entity_registry_updated", {"action": "update", "entity_id": ent.entity_id})
    log.info("web player %s inherits room %s", ent.entity_id, area_id)


def inherit_room(hub: Any, ent: Any) -> str | None:
    """Give web player ``ent`` the room it last played in, when it has none and none is pinned.

    Called when a web player entity is created or the hub restarts onto stored records.
    Returns the inherited area id, or None when nothing was inherited.
    """
    if not is_web_player(hub, ent):
        return None
    if hub.entity_area_id(ent.entity_id):
        return None  # already has a room (its own, its device's, or one already inherited)
    record = _records(hub).get(record_key(ent))
    if not record or record.get("pinned") or not record.get("area_id"):
        return None
    area_id = str(record["area_id"])
    if area_id not in hub.areas:
        return None  # the room is gone; wait for a playback that names a real one
    ent.area_id = area_id
    if hub.store is not None:
        hub.store.save_entity(ent)
    hub.bus.fire("entity_registry_updated", {"action": "update", "entity_id": ent.entity_id})
    log.info("web player %s inherits its last room %s", ent.entity_id, area_id)
    return area_id


def inherit_all(hub: Any) -> int:
    """Inherit the last room for every unroomed, unpinned web player. Returns how many got one."""
    return sum(1 for ent in web_player_entities(hub) if inherit_room(hub, ent))


def attach(hub: Any) -> Any:
    """Watch the hub: web players that appear inherit their last room. Returns the unsubscribe."""
    def _on_entity_registry(_etype: str, data: dict[str, Any]) -> None:
        if str(data.get("action")) not in ("create", "update"):
            return
        ent = hub.entities.get(str(data.get("entity_id") or ""))
        if ent is not None:
            inherit_room(hub, ent)

    return hub.bus.subscribe(_on_entity_registry, "entity_registry_updated")
