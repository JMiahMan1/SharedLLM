"""The offline schedule snapshot: the minimum a device needs to enforce a
member's lock windows locally, with no server.

A Guardian phone learns its status from Identity's screen-time rules
(``services/common/screen_time.py``). Those rules already say when the phone
should lock on its own - bedtime, school hours, daily limits - but only while
the server can answer. This module turns one member's own rules into a small,
deterministic snapshot a device can cache and evaluate from its own clock when
the network or the server is down (docs/FAMILY_MEMBER_PAGE.md, docs/MDM.md).

What is in the snapshot (deliberately only this):

* ``timezone`` - the household IANA zone the windows are written in.
* ``bedtime`` / ``school`` - the window start/end (``HH:MM``) and, for school,
  the weekdays it applies to. A window whose start equals its end is not a
  window (the evaluator's rule, same as :func:`screen_time._window`), so it is
  left out entirely.
* ``limits`` - the daily/weekend/per-weekday minute limits, so the device
  knows how much use a day allows even if it must track usage itself.

What is NOT in the snapshot: usage counters, app lists, per-app approvals,
contacts, notices - anything that is not the member's own schedule. A device
that must decide "is it locked right now?" offline only needs the windows and
the limits. Usage *accounting* still needs the server (or the device's own
local usage tracking); the windows are what this snapshot makes enforceable
offline. There are no date exceptions in the current rules model (school days
are weekly), so none are carried.

The snapshot is derived from exactly one member's rules - the caller passes
only that member's rules and the household's current time - and carries a
content hash (``snapshot_id``) plus ``synced_at``/``server_time`` so a device
can tell a change from a repeat, order two snapshots, and correct a skewed
clock against the server's UTC time (the BLE relay path signs this same shape;
see docs/FAMILY_HUB.md).
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from services.common.screen_time import SCHOOL_DAYS_DEFAULT, WEEKDAYS, parse_hhmm

SNAPSHOT_VERSION = "jarvis-guard-schedule-v1"


def _hhmm(value: Any) -> str | None:
    """``'21:30'`` back to itself, or None when it is not a valid clock time."""
    parsed = parse_hhmm(value)
    if parsed is None:
        return None
    return f"{parsed.hour:02d}:{parsed.minute:02d}"


def _window(start: Any, end: Any) -> dict[str, Any] | None:
    """A {start, end} window, or None when it is not a usable window."""
    s, e = _hhmm(start), _hhmm(end)
    if s is None or e is None or s == e:
        return None
    return {"start": s, "end": e}


def _minutes(value: Any) -> int | None:
    """A sane whole-minute limit (0..1440), or None when unset/unusable."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if 0 <= n <= 1440 else None


def _limit_fields(rules: dict[str, Any]) -> dict[str, Any]:
    day_limits: dict[str, int] = {}
    raw_days = rules.get("day_limits")
    if isinstance(raw_days, dict):
        for day, value in raw_days.items():
            if day in WEEKDAYS:
                n = _minutes(value)
                if n is not None:
                    day_limits[day] = n
    return {
        "daily_limit_min": _minutes(rules.get("daily_limit_min")),
        "weekend_limit_min": _minutes(rules.get("weekend_limit_min")),
        "day_limits": day_limits,
    }


def _school_days(rules: dict[str, Any]) -> list[str]:
    listed = rules.get("school_days")
    days = {d for d in listed if d in WEEKDAYS} if isinstance(listed, list) else set()
    return sorted(days, key=WEEKDAYS.index) or list(SCHOOL_DAYS_DEFAULT)


def _zone_name(now: datetime) -> str:
    key = getattr(now.tzinfo, "key", None)
    return str(key) if key else str(now.tzinfo or "UTC")


def schedule_snapshot(rules: dict[str, Any] | None, *, now: datetime) -> dict[str, Any]:
    """One member's own schedule as an offline-enforceable snapshot.

    ``now`` is the household's current aware time (the gateway passes its
    :func:`household_tz`-resolved now, so ``now.tzinfo`` is the household
    zone). Deterministic: the same rules and zone always give the same
    ``snapshot_id``; ``synced_at``/``server_time`` record when this copy was
    made and are the only fields that change between syncs of identical rules.
    """
    rules = rules if isinstance(rules, dict) else {}
    bedtime = _window(rules.get("bedtime_start"), rules.get("bedtime_end"))
    school_raw = _window(rules.get("school_start"), rules.get("school_end"))
    school = {**school_raw, "days": _school_days(rules)} if school_raw else None
    content = {
        "timezone": _zone_name(now),
        "bedtime": bedtime,
        "school": school,
        "limits": _limit_fields(rules),
    }
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
    snapshot = {
        "version": SNAPSHOT_VERSION,
        # Content hash: identical rules and zone always hash the same, so a
        # device can ignore a resync that changed nothing.
        "snapshot_id": hashlib.sha256(canonical.encode()).hexdigest()[:16],
        "synced_at": now.isoformat(),
        # The server's UTC instant for this sync: the trusted time reference
        # a device with a skewed clock corrects against (docs/FAMILY_HUB.md).
        "server_time": now.astimezone(UTC).isoformat(),
        **content,
    }
    return snapshot
