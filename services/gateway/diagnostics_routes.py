"""The "why did this not fire" trace (docs/PENDING_TASKS.md: failed announcements/timers).

One view that stitches together the three places that record what happened
when something was supposed to make sound:

* **automation** - the timer record itself (``timer:<bucket>:<id>``, written by
  execution) and its run history (the automation service keeps it beside the
  record at ``timer:<bucket>:<id>:history``). A failed dispatch parks the timer
  with ``failed``/``last_error``; a one-time timer that fired successfully is
  deleted, leaving only its history behind.
* **announcements** - the durable outbox of failed announcement targets
  (execution's ``announce:outbox:*``), with the delivered and missed-rooms
  digest markers beside it (``announce:delivered:*``).
* **push** - the caller's recent telemetry notifications: the in-app outbox,
  the last leg before web push and ntfy.

Visibility follows the surfaces that already show this data: timers only to
their owner, the household, and the ``target_user`` (execution's
``_load_timers``); outbox entries to admins, or to the member the announcement
was for; push notifications to their owner alone. Hub credentials never leave
the execution service: an outbox payload is trimmed to the message, room,
user and emergency flag, because the stored payload carries ``user_context``
with the caller's hub token for replay.
"""
from __future__ import annotations

import json
import logging
import re
import time
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request

from services.execution.announce_outbox import DELIVERED_PREFIX, OUTBOX_PREFIX
from services.gateway.config import REDIS_URL

log = logging.getLogger("gateway.diagnostics")

router = APIRouter()

#: Mirrors ``HOUSEHOLD_BUCKET`` in services/execution/handlers/timer.py. That
#: module cannot be imported here (it pulls in dateparser, an execution-only
#: dependency), so the constant is kept in step by convention.
HOUSEHOLD_BUCKET = "__household__"

#: Timer and announcement ids are uuid4 hex or short slugs. Restricting them
#: to this charset also means an id can never be smuggled into a Redis glob
#: pattern or a telemetry path.
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

#: Automation's own default attempt budget (services/automation/main.py).
DEFAULT_MAX_ATTEMPTS = 5


@asynccontextmanager
async def _redis(r=None):
    """``r`` when the caller has a connection, else a short-lived one."""
    if r is not None:
        yield r
        return
    import redis.asyncio as redis

    client = redis.from_url(REDIS_URL, decode_responses=True)
    try:
        yield client
    finally:
        await client.aclose()


def _parse_expires(value: Any) -> datetime | None:
    """A timer's ``expires_at`` as an aware datetime, or ``None`` when unreadable."""
    try:
        parsed = datetime.fromisoformat(str(value or ""))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _text(value: Any, limit: int = 500) -> str:
    return str(value or "")[:limit]


def timer_trace(timer: dict | None, history: list[dict], now: datetime) -> str:
    """The one-line answer to "why did this not fire" for a timer.

    ``timer`` is ``None`` when the record is gone: a one-time timer is deleted
    after a successful fire, so only its history remains. ``history`` is
    newest-first (as the sections return it).
    """
    if timer is None:
        latest = history[0] if history else None
        if latest is None:
            return "No timer record or history found for this id."
        if latest.get("status") == "success":
            return "Fired successfully and was removed (one-time timers are deleted after firing)."
        return f"Record is gone; its last run ({_text(latest.get('fired_at'), 40)}) ended '{_text(latest.get('status'), 40)}'."
    if timer.get("failed"):
        return (
            f"Gave up after {_text(timer.get('attempts'), 10)} attempts: "
            f"{_text(timer.get('last_error')) or 'unknown error'}."
        )
    if timer.get("last_status") == "invalid_target":
        return f"Invalid dispatch target, so it will never fire: {_text(timer.get('last_error')) or 'unknown'}."
    attempts = int(timer.get("attempts") or 0)
    if attempts:
        max_attempts = int(timer.get("max_attempts") or DEFAULT_MAX_ATTEMPTS)
        return (
            f"Dispatch keeps failing; {attempts}/{max_attempts} attempts used, "
            f"last error: {_text(timer.get('last_error')) or 'unknown'}."
        )
    if not timer.get("active", True):
        return "The timer is paused or inactive, so it will not fire."
    expires = _parse_expires(timer.get("expires_at"))
    if expires is None:
        return "The timer is armed but its expires_at could not be read."
    if expires > now:
        return f"Still scheduled; it fires at {_text(timer.get('expires_at'), 40)}."
    return "Past its expiry but not fired - the automation service may not be running."


def announce_trace(entry: dict, delivered: set[str], digest_sent: bool, now: float) -> str:
    """The one-line answer to "why did this announcement not reach everyone".

    ``delivered`` is the set of entity ids already acknowledged for this
    announcement; ``digest_sent`` is true when the missed-rooms digest reached
    the parents (entry flag or the delivered-marker set).
    """
    attempts = int(entry.get("attempts") or 0)
    try:
        retry_at = float(entry.get("next_attempt") or entry.get("retry_at") or 0)
    except (TypeError, ValueError):
        retry_at = 0.0
    if attempts == 0:
        pending = [t for t in (entry.get("targets") or []) if isinstance(t, dict)]
        labels = ", ".join(_text(t.get("label") or t.get("entity_id"), 60) for t in pending)
        if retry_at > now:
            return f"Missed on first attempt; retry scheduled (targets: {labels or 'unknown'})."
        return "Retry is due but the outbox loop has not run - is the execution service up?"
    missed = [t for t in (entry.get("missed") or []) if isinstance(t, dict)]
    if digest_sent:
        return "Retried once and still missed; the missed-rooms digest went to the parents."
    if missed:
        return "Retried once and still missed; the missed-rooms digest is still pending."
    return "Retried once; retries are bounded, so no further attempt is scheduled."


def _safe_payload(payload: dict) -> dict:
    """The human part of an outbox payload - never the replay credentials.

    The stored payload is the original announcement so a retry can replay it;
    it carries ``user_context`` with the caller's hub URL and token. Only the
    message (bounded), room, user and emergency flag are shown here.
    """
    safe: dict[str, Any] = {}
    message = str(payload.get("message") or "")
    if message:
        safe["message"] = message[:200]
    for field in ("room", "user"):
        value = payload.get(field)
        if value:
            safe[field] = str(value)
    if payload.get("emergency_bypass"):
        safe["emergency_bypass"] = True
    return safe


def _timer_visible(key: str, timer: dict, user: str, is_admin: bool) -> bool:
    """Execution's ``_load_timers`` rule: owner, household, or set "for" them."""
    if is_admin:
        return True
    parts = key.split(":")
    if len(parts) != 3:
        return False
    user_norm = user.strip().lower()
    if parts[1] == HOUSEHOLD_BUCKET or parts[1].strip().lower() == user_norm:
        return True
    return str(timer.get("target_user") or "").strip().lower() == user_norm


async def _history(r: Any, key: str, limit: int) -> list[dict]:
    """A timer's run history, newest first, capped at ``limit``.

    The automation service RPUSHes each run onto ``<key>:history`` (oldest
    first, bounded to 20), so the list is reversed before it is shown.
    """
    try:
        raw = await r.lrange(key, 0, -1)
    except Exception as e:  # a WRONGTYPE or a lost connection must not sink the trace
        log.info("[diagnostics] could not read history for %s: %s", key, e)
        return []
    entries: list[dict] = []
    for item in raw or []:
        try:
            entry = json.loads(item)
        except ValueError:
            continue
        if isinstance(entry, dict):
            entries.append(entry)
    entries.reverse()
    return entries[:limit]


async def _automation_section(r: Any, *, user: str, is_admin: bool, timer_id: str | None,
                              limit: int) -> dict[str, Any]:
    """Visible timers with their run history and a fire verdict each.

    With ``timer_id`` the search focuses on that one timer (its record and its
    history, which outlives a successfully fired one-time timer's record);
    otherwise every timer the caller may see is listed, most overdue first.
    """
    now = datetime.now(UTC)
    timers: list[dict[str, Any]] = []
    if timer_id:
        record_keys = [k for k in await r.keys(f"timer:*:{timer_id}") if k.count(":") == 2]
        seen_bases: set[str] = set()
        for key in record_keys:
            raw = await r.get(key)
            if not raw:
                continue
            try:
                timer = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(timer, dict) or not _timer_visible(key, timer, user, is_admin):
                continue
            seen_bases.add(key)
            history = await _history(r, f"{key}:history", limit)
            timers.append({"key": key, "timer": timer, "history": history,
                           "trace": timer_trace(timer, history, now)})
        # A one-time timer that fired is deleted; its history survives a week.
        for hkey in await r.keys(f"timer:*:{timer_id}:history"):
            base = hkey[: -len(":history")]
            if base in seen_bases:
                continue
            parts = base.split(":")
            user_norm = user.strip().lower()
            if len(parts) != 3 or not (
                is_admin or parts[1] == HOUSEHOLD_BUCKET or parts[1].strip().lower() == user_norm
            ):
                continue
            history = await _history(r, hkey, limit)
            timers.append({"key": base, "timer": None, "history": history,
                           "trace": timer_trace(None, history, now)})
        if not timers:
            return {"timers": [], "note": f"No timer or run history found for {timer_id}."}
    else:
        found: list[tuple[str, dict]] = []
        for key in await r.keys("timer:*"):
            if key.count(":") != 2:
                continue
            raw = await r.get(key)
            if not raw:
                continue
            try:
                timer = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(timer, dict) or not _timer_visible(key, timer, user, is_admin):
                continue
            found.append((key, timer))
        # Most overdue first: the timers that should have fired are the ones
        # people come to ask about.
        found.sort(key=lambda item: _parse_expires(item[1].get("expires_at")) or datetime.max.replace(tzinfo=UTC))
        for key, timer in found[:limit]:
            history = await _history(r, f"{key}:history", limit)
            timers.append({"key": key, "timer": timer, "history": history,
                           "trace": timer_trace(timer, history, now)})
    return {"timers": timers}


async def _announcements_section(r: Any, *, user: str, is_admin: bool, announce_id: str | None,
                                 limit: int) -> dict[str, Any]:
    """Outbox entries for failed announcements, with delivery state and a verdict.

    With ``announce_id`` the search focuses on that entry; otherwise every
    entry the caller may see is listed, earliest retry first. Members only see
    announcements made for them; entries without a payload (legacy) are
    admin-only, since their audience cannot be established.
    """
    now = time.time()
    if announce_id:
        ids = [announce_id]
    else:
        keys = await r.keys(OUTBOX_PREFIX + "*")
        ids = [k[len(OUTBOX_PREFIX):] for k in keys]
    entries: list[dict[str, Any]] = []
    user_norm = user.strip().lower()
    for aid in ids:
        raw = await r.get(OUTBOX_PREFIX + aid)
        if not raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
        if not is_admin and str(payload.get("user") or "").strip().lower() != user_norm:
            continue
        try:
            delivered = {str(m) for m in (await r.smembers(DELIVERED_PREFIX + aid) or set())}
        except Exception:
            delivered = set()
        digest_sent = bool(entry.get("digest_sent"))
        if not digest_sent:
            with suppress(Exception):
                digest_sent = bool(await r.sismember(DELIVERED_PREFIX + aid + ":digest", "1"))
        targets = [
            {**t, "delivered": str(t.get("entity_id") or "") in delivered}
            for t in (entry.get("targets") or []) if isinstance(t, dict)
        ]
        missed = [t for t in (entry.get("missed") or []) if isinstance(t, dict)]
        entries.append({
            "id": aid,
            "attempts": entry.get("attempts"),
            "retry_at": entry.get("retry_at"),
            "next_attempt": entry.get("next_attempt"),
            "emergency_bypass": bool(entry.get("emergency_bypass")),
            "payload": _safe_payload(payload),
            "targets": targets,
            "missed": missed,
            "delivered": sorted(delivered),
            "trace": announce_trace(entry, delivered, digest_sent, now),
        })
    entries.sort(key=lambda e: float(e.get("retry_at") or 0))
    entries = entries[:limit]
    section: dict[str, Any] = {"entries": entries}
    if announce_id and not entries:
        section["note"] = f"No outbox entry found for {announce_id}."
    return section


async def _push_section(user: str, limit: int, call: Any = None) -> dict[str, Any]:
    """The caller's recent notifications from the telemetry in-app outbox.

    Telemetry being down is part of the answer, not a reason to fail the whole
    trace: the section says so explicitly instead of hiding the gap.
    """
    from services.gateway import main as gateway

    if call is None:
        async def call():
            return await gateway._telemetry_call(
                "GET", f"/api/telemetry/notifications/{quote(user, safe='')}", params={"limit": limit}
            )

    try:
        data = await call()
    except Exception as e:
        log.info("[diagnostics] telemetry notifications unavailable: %s", e)
        return {"error": "Telemetry notifications are unavailable right now."}
    items = data.get("notifications") if isinstance(data, dict) else None
    notifications = [
        {field: n.get(field) for field in ("id", "kind", "category", "title", "tag", "created_at", "read")}
        for n in (items or []) if isinstance(n, dict)
    ]
    return {"notifications": notifications}


@router.get("/api/diagnostics/fire-trace")
async def fire_trace(request: Request, timer_id: str | None = None,
                     announce_id: str | None = None, limit: int = Query(20, ge=1, le=100)):
    """Why did this not fire: automation history, the announce outbox and the
    push outbox in one view. With an id, the trace focuses on it; without, it
    lists everything the caller is allowed to see."""
    from services.gateway import main as gateway

    user = await gateway._user_id_from_request(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    is_admin = await gateway._caller_is_admin(request)
    if timer_id is not None and not _ID.match(timer_id):
        raise HTTPException(status_code=400, detail="timer_id must be a timer id")
    if announce_id is not None and not _ID.match(announce_id):
        raise HTTPException(status_code=400, detail="announce_id must be an announcement id")
    async with _redis() as r:
        automation = await _automation_section(
            r, user=user, is_admin=is_admin, timer_id=timer_id, limit=limit
        )
        announcements = await _announcements_section(
            r, user=user, is_admin=is_admin, announce_id=announce_id, limit=limit
        )
    push = await _push_section(user, limit)
    return {
        "status": "SUCCESS",
        "generated_at": datetime.now(UTC).isoformat(),
        "automation": automation,
        "announcements": announcements,
        "push": push,
    }
