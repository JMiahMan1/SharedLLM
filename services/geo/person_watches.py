"""Person watches: "tell me when Ava gets home".

A viewer asks to be told about someone else's movements: when that person
arrives somewhere, when they leave, or if they are not somewhere by a time.
Geo turns every phone fix into an arrival or departure (``_presence_transition``
in main), so a watch needs no geofence of its own on the phone: the fix the
app posts anyway is the trigger. When a watch matches, the watcher gets one
``timers`` notice (the category timed reminders ring under) and the watch is
gone: it is one-shot, like a timed reminder that went off.

Watches are personal: only the watcher hears it, and main checks they are
still allowed to see the person before telling them. A watch nothing fires
quietly expires a day after it was made. An "isn't there by" watch is also
swept when its time passes by main's notice sweeper, and an arrival at the
watched zone silently cancels it (the person made it; no notice). The
functions here only read and write Redis; main wires them to the zone
transitions, the HTTP routes and the sweeper.
"""
from __future__ import annotations

import json
import re
import time
import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

#: Hash per watcher: watch id -> {"id", "person", "zone", "zone_name", "on",
#: "by", "created_at", plus the internal "due_at" and "expires_at"}.
KEY = "geo:person_watches:{watcher}"
#: Set per watched person: the watchers waiting on them, so firing a movement
#: reads a handful of watchers instead of scanning everyone's watches.
INDEX_KEY = "geo:person_watch_index:{person}"
#: Set of every watcher with at least one waiting watch, for the sweeper.
WATCHERS = "geo:person_watch_watchers"
#: Where main keeps a person's current zone (a JSON string, field "zone");
#: read to decide whether an "isn't there by" watch is worth a notice.
STATE_KEY = "geo:zone_state:{person}"
#: At most this many waiting watches per watcher.
MAX_PER_USER = 20
#: A watch nothing fired quietly expires this long after it was made.
EXPIRES_S = 24 * 60 * 60
EVENTS = {"arrive": "arrived", "leave": "departed"}
KINDS = ("arrive", "leave", "not_there_by")
#: Only a household zone: a watch follows a family member, not a private place.
_ZONE_ID = re.compile(r"^zone\.[a-z0-9_]+$")
_PERSON = re.compile(r"^[a-z0-9_.-]{1,64}$")
_WATCH_ID = re.compile(r"^[0-9a-f]{32}$")
_BY = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")


def _decode(value):
    return value.decode() if isinstance(value, bytes) else value


def _zoneinfo(tz):
    return ZoneInfo(tz) if isinstance(tz, str) else tz


def clock(at: float, tz) -> str:
    """A household time like ``4:30``: 12 hour clock, no leading zero."""
    local = datetime.fromtimestamp(at, _zoneinfo(tz))
    return f"{local.hour % 12 or 12}:{local.minute:02d}"


def _due_at(by: str, tz, now: float) -> float:
    """When the ``by`` time next comes round in the household's timezone.

    A time that has already passed today means tomorrow: asking at 5 pm to be
    told if someone is not at practice "by 16:30" watches tomorrow's 16:30."""
    hour, minute = (int(part) for part in by.split(":"))
    local = datetime.fromtimestamp(now, _zoneinfo(tz))
    due = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if due <= local:
        due += timedelta(days=1)
    return due.timestamp()


def validate(body) -> dict:
    """The watch to store from a request body, or ValueError with the reason."""
    if not isinstance(body, dict):
        raise ValueError("The body must be an object")
    person = body.get("person")
    if not isinstance(person, str) or not _PERSON.match(person):
        raise ValueError("person must be a family member's user id")
    zone = body.get("zone")
    if not isinstance(zone, str) or not _ZONE_ID.match(zone):
        raise ValueError("zone must be a household place's zone id")
    on = body.get("on")
    if on not in KINDS:
        raise ValueError("on must be arrive, leave or not_there_by")
    by = body.get("by")
    if on == "not_there_by":
        if not isinstance(by, str) or not _BY.match(by):
            raise ValueError("by must be a time of day, like 16:30")
    elif by not in (None, ""):
        raise ValueError("by is only for not_there_by watches")
    return {"person": person, "zone": zone, "on": on, "by": by or None}


def _public(entry: dict) -> dict:
    """What a watch looks like over HTTP: without the scheduling fields."""
    return {k: v for k, v in entry.items() if k not in ("due_at", "expires_at")}


def _expired(entry: dict, now: float) -> bool:
    return bool(entry.get("expires_at")) and entry["expires_at"] <= now


async def _entries(r, watcher: str) -> list[dict]:
    """Every stored watch for a watcher, oldest first (no cleanup)."""
    raw = await r.hgetall(KEY.format(watcher=watcher)) or {}
    out = []
    for value in raw.values():
        try:
            entry = json.loads(_decode(value))
        except (TypeError, ValueError):
            continue
        if isinstance(entry, dict) and entry.get("id"):
            out.append(entry)
    return sorted(out, key=lambda e: e.get("created_at", 0))


async def _retire(r, watcher: str, person) -> None:
    """Forget a watcher in the indexes once a watch of theirs went away: out of
    the person's index when they no longer watch that person, and out of the
    watcher list when they no longer watch anyone."""
    remaining = await _entries(r, watcher)
    if person and not any(e.get("person") == person for e in remaining):
        await r.srem(INDEX_KEY.format(person=person), watcher)
    if not remaining:
        await r.srem(WATCHERS, watcher)


async def _drop(r, watcher: str, entry: dict) -> None:
    """Remove one watch and tidy the indexes behind it."""
    if await r.hdel(KEY.format(watcher=watcher), entry["id"]):
        await _retire(r, watcher, entry.get("person"))


async def _watchers(r, person: str | None = None) -> list[str]:
    """The watchers to look at: those waiting on one person, or everyone with
    a waiting watch when no person is given."""
    key = INDEX_KEY.format(person=person) if person else WATCHERS
    return [_decode(w) for w in await r.smembers(key) or []]


async def list_for(r, watcher: str) -> list[dict]:
    """The watcher's waiting watches, oldest first.

    A watch nothing fired quietly expires a day after it was made; ones past
    their expiry are dropped here, so a read keeps the stored state honest."""
    now = time.time()
    out = []
    for entry in await _entries(r, watcher):
        if _expired(entry, now):
            await _drop(r, watcher, entry)
            continue
        out.append(_public(entry))
    return out


async def add(r, watcher: str, watch: dict, zone_name: str, tz, now: float | None = None) -> dict:
    """Store a validated watch; ValueError when the watcher has too many.

    Asking twice for the same thing returns the watch already waiting."""
    now = time.time() if now is None else now
    live = [e for e in await _entries(r, watcher) if not _expired(e, now)]
    for entry in live:
        if all(entry.get(k) == watch.get(k) for k in ("person", "zone", "on", "by")):
            return _public(entry)
    if len(live) >= MAX_PER_USER:
        raise ValueError(f"You already have {MAX_PER_USER} person watches waiting")
    entry = {
        "id": uuid.uuid4().hex,
        **watch,
        "zone_name": zone_name,
        "created_at": now,
        "expires_at": now + EXPIRES_S,
    }
    if watch["on"] == "not_there_by":
        entry["due_at"] = _due_at(watch["by"], tz, now)
    await r.hset(KEY.format(watcher=watcher), entry["id"], json.dumps(entry))
    await r.sadd(INDEX_KEY.format(person=watch["person"]), watcher)
    await r.sadd(WATCHERS, watcher)
    return _public(entry)


async def remove(r, watcher: str, watch_id: str) -> bool:
    """Forget one watch; False when it is not (or no longer) waiting."""
    if not _WATCH_ID.match(watch_id or ""):
        return False
    key = KEY.format(watcher=watcher)
    raw = await r.hget(key, watch_id)
    if raw is None:
        return False
    await r.hdel(key, watch_id)
    try:
        entry = json.loads(_decode(raw))
    except (TypeError, ValueError):
        entry = {}
    await _retire(r, watcher, entry.get("person"))
    return True


def fired_text(entry: dict, name: str) -> tuple[str, str]:
    """The notice's title and body for a watch that went off.

    ``name`` is the person's display name. The body is empty here; main adds
    how far away the person is when it knows (a departure not from home)."""
    where = entry.get("zone_name") or entry.get("zone", "")
    if entry.get("on") == "leave":
        return f"{name} left {where}", ""
    if entry.get("zone") == "zone.home":
        return f"{name} got home", ""
    return f"{name} arrived at {where}", ""


def overdue_text(entry: dict, name: str, tz) -> tuple[str, str]:
    """The notice's title and body for a watch whose time passed."""
    where = entry.get("zone_name") or entry.get("zone", "")
    return f"{name} isn't at {where} yet", f"It's past {clock(entry.get('due_at') or 0, tz)}."


async def due(r, person: str, kind: str, zone_id: str) -> list[dict]:
    """Take every watcher's watches that this arrival or departure fires.

    Each is removed before it is returned, so one movement rings it once even
    when fixes race each other: ``hdel`` answering 0 means another fix already
    took it. An arrival also silently cancels the person's pending "isn't
    there by" watches on the same zone: they made it, so nobody is told."""
    fired = []
    expired = time.time()
    for watcher in await _watchers(r, person):
        key = KEY.format(watcher=watcher)
        for entry in await _entries(r, watcher):
            if entry.get("person") != person or entry.get("zone") != zone_id:
                continue
            on = entry.get("on")
            if on == "not_there_by":
                # An arrival at the watched zone settles the watch quietly:
                # the person made it, so nothing is sent.
                if kind != "arrived":
                    continue
                if await r.hdel(key, entry["id"]):
                    await _retire(r, watcher, person)
                continue
            if EVENTS.get(on) != kind:
                continue
            if _expired(entry, expired):
                if await r.hdel(key, entry["id"]):
                    await _retire(r, watcher, person)
                continue
            if await r.hdel(key, entry["id"]):
                await _retire(r, watcher, person)
                fired.append({**entry, "watcher": watcher})
    return fired


async def _away(r, entry: dict) -> bool:
    """True when the person is not in the watched zone right now.

    No state at all counts as not there: with nothing known, still tell."""
    try:
        state = json.loads(_decode(await r.get(STATE_KEY.format(person=entry["person"]))) or "{}")
    except (TypeError, ValueError):
        return True
    return state.get("zone") != entry.get("zone") if isinstance(state, dict) else True


async def overdue(r, now: float | None = None) -> list[dict]:
    """Take every "isn't there by" watch whose time has passed, with a flag
    saying whether the watcher should be told.

    Each is removed before it is returned, like ``due``. The flag is False
    when the person is in the watched zone after all: the watch is dropped
    without a notice, because they got there even if late."""
    now = time.time() if now is None else now
    out = []
    for watcher in await _watchers(r):
        key = KEY.format(watcher=watcher)
        for entry in await _entries(r, watcher):
            if _expired(entry, now):
                if await r.hdel(key, entry["id"]):
                    await _retire(r, watcher, entry.get("person"))
                continue
            if entry.get("on") != "not_there_by" or float(entry.get("due_at") or 0) > now:
                continue
            if await r.hdel(key, entry["id"]):
                await _retire(r, watcher, entry.get("person"))
                out.append({**entry, "watcher": watcher, "notify": await _away(r, entry)})
    return out
