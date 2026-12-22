# services/execution/routines.py
"""Positive routines: morning/evening routine cards (docs/PENDING_TASKS.md, Kids & guardianship).

A routine card is a named, timed checklist for one member (or the whole household):
the wall-clock time it starts, the weekdays it runs, an optional announcement
spoken over the speakers when it begins, and the steps themselves - each step
optionally carrying a length in minutes, which becomes a timer when the routine
fires. Firing reuses the timer/announce stack (``handlers/timer.py`` for the step
timers, ``announce_routes.run_announcement`` for the spoken start), so a routine
is a schedule on top of machinery the household already runs, not a new one.

Storage mirrors the timer stack:

*   ``routine:<member>:<id>`` - the card (``__household__`` for a shared card);
*   ``routine_check:<member>:<id>:<YYYY-MM-DD>`` - today's checked step ids; the
    TTL lets a new day start with a clean checklist without any reset job;
*   ``routine:fired:<id>:<YYYY-MM-DD>`` - one ``SET NX`` claim per occurrence, so
    a scheduler retry or a service restart can never announce the same routine
    twice (the same idempotency the alarm loops use).

The fire loop (``routine_fire_loop``) checks every ``LOOP_INTERVAL_SECONDS`` for
cards whose time has come and fires each once; the ``/execute/routines/fire``
route fires one on demand (a "start now" button or a voice request).
"""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

log = logging.getLogger("execution.routines")

#: Bucket for household-wide cards (mirrors the timer stack's __household__).
HOUSEHOLD_BUCKET = "__household__"
#: A checklist day's state outlives the day briefly, then Redis clears it.
CHECK_TTL_SECONDS = 48 * 3600
#: A fired claim outlives the day so a late retry cannot fire the same occurrence.
FIRED_TTL_SECONDS = 36 * 3600
#: How often the fire loop looks for routines whose time has come.
LOOP_INTERVAL_SECONDS = 30
#: Bounds for a card's steps (a routine is a short checklist, not a project plan).
MAX_STEPS = 12
MAX_STEP_MINUTES = 240
MAX_NAME_LEN = 80
MAX_ANNOUNCEMENT_LEN = 500
#: Weekday labels, Monday first (the same order ``datetime.weekday()`` numbers).
WEEKDAY_LABELS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

#: Spoken start: fan the announcement out over the announce stack (injectable for tests).
AnnounceFn = Callable[[dict, "Any"], Awaitable[dict]]
#: One step's timer: start it through the timer stack (injectable for tests).
StartTimerFn = Callable[[dict, dict], Awaitable[Any]]


# --- Keys ---------------------------------------------------------------------

def routine_key(member: str, routine_id: str) -> str:
    return f"routine:{member or HOUSEHOLD_BUCKET}:{routine_id}"


def checklist_key(member: str, routine_id: str, day: str) -> str:
    return f"routine_check:{member or HOUSEHOLD_BUCKET}:{routine_id}:{day}"


def fired_key(routine_id: str, day: str) -> str:
    return f"routine:fired:{routine_id}:{day}"


def day_string(now: datetime) -> str:
    """The calendar day a routine occurrence belongs to (the card's own clock)."""
    return now.strftime("%Y-%m-%d")


def _household_now() -> datetime:
    """Current wall-clock time in the household's timezone, falling back to UTC."""
    try:
        from services.common import household_tz

        return datetime.now(household_tz.zoneinfo())
    except Exception:
        return datetime.now(UTC)


# --- Validation (pure) ----------------------------------------------------------

def _clean_str(value: Any, limit: int) -> str:
    return str(value or "").strip()[:limit]


def validate_routine(body: dict) -> tuple[dict | None, str | None]:
    """Normalize and validate one routine card body; ``(card, None)`` or ``(None, why)``.

    The body is the whole card: name, start time, days, steps, announcement and
    targets. ``id``/``created_by`` are carried through by ``save_routine``, not
    validated here.
    """
    if not isinstance(body, dict):
        return None, "A routine card must be a JSON object."

    name = _clean_str(body.get("name"), MAX_NAME_LEN)
    if not name:
        return None, f"A routine needs a name (1-{MAX_NAME_LEN} characters)."

    time_str = _clean_str(body.get("time"), 5)
    try:
        hour_str, minute_str = time_str.split(":", 1)
        hour, minute = int(hour_str), int(minute_str)
        if not (0 <= hour <= 23 and 0 <= minute <= 59) or len(minute_str) != 2:
            raise ValueError
    except (ValueError, AttributeError):
        return None, "A routine needs a start time as HH:MM (24-hour, e.g. 07:30)."

    days_raw = body.get("days")
    if days_raw is None:
        days = list(range(7))
    elif isinstance(days_raw, (list, tuple)) and days_raw:
        days = []
        for item in days_raw:
            if isinstance(item, bool):
                return None, "Routine days are weekday numbers 0-6 (Monday is 0)."
            try:
                day = int(item)
            except (TypeError, ValueError):
                return None, "Routine days are weekday numbers 0-6 (Monday is 0)."
            if day not in range(7):
                return None, "Routine days are weekday numbers 0-6 (Monday is 0)."
            if day not in days:
                days.append(day)
        days.sort()
    else:
        return None, "A routine's days must be a non-empty list of weekday numbers 0-6."

    steps_raw = body.get("steps")
    if steps_raw is None:
        steps_raw = []
    if not isinstance(steps_raw, (list, tuple)):
        return None, "A routine's steps must be a list."
    if len(steps_raw) > MAX_STEPS:
        return None, f"A routine has at most {MAX_STEPS} steps."
    steps: list[dict] = []
    for item in steps_raw:
        if not isinstance(item, dict):
            return None, "Each routine step is an object with a label."
        label = _clean_str(item.get("label"), MAX_NAME_LEN)
        if not label:
            return None, "Each routine step needs a label."
        minutes = item.get("minutes")
        if minutes is not None:
            if isinstance(minutes, bool):
                return None, f"Step '{label}' minutes must be a whole number."
            try:
                minutes = int(minutes)
            except (TypeError, ValueError):
                return None, f"Step '{label}' minutes must be a whole number."
            if not 1 <= minutes <= MAX_STEP_MINUTES:
                return None, f"Step '{label}' minutes must be between 1 and {MAX_STEP_MINUTES}."
        step: dict = {"label": label}
        step_id = _clean_str(item.get("id"), 64)
        step["id"] = step_id or uuid.uuid4().hex[:12]
        if minutes:
            step["minutes"] = minutes
        steps.append(step)

    announcement = _clean_str(body.get("announcement"), MAX_ANNOUNCEMENT_LEN)
    targets_raw = body.get("target_devices")
    if targets_raw is None:
        targets_raw = []
    if not isinstance(targets_raw, (list, tuple)):
        return None, "A routine's target_devices must be a list of device ids."
    targets = [_clean_str(t, 128) for t in targets_raw]
    targets = [t for t in targets if t]

    member = _clean_str(body.get("member"), 64)
    if ":" in member:
        return None, "A routine's member name cannot contain ':'."
    enabled = body.get("enabled")
    card = {
        "name": name,
        "time": f"{hour:02d}:{minute:02d}",
        "days": days,
        "steps": steps,
        "announcement": announcement,
        "target_devices": targets,
        "member": member,
        "enabled": True if enabled is None else bool(enabled),
    }
    return card, None


# --- Schedule logic (pure) -------------------------------------------------------

def routine_runs_on(routine: dict, when: datetime) -> bool:
    """Whether this card runs on the given day (enabled and its weekday matches)."""
    if not routine.get("enabled", True):
        return False
    days = routine.get("days")
    if not days:
        return True
    return when.weekday() in set(days)


def parse_start_time(routine: dict) -> tuple[int, int] | None:
    """The card's ``(hour, minute)`` start, or None when it does not parse."""
    try:
        hour_str, minute_str = str(routine.get("time") or "").split(":", 1)
        return int(hour_str), int(minute_str)
    except (ValueError, AttributeError):
        return None


def next_occurrence(routine: dict, now: datetime) -> datetime | None:
    """The next wall-clock start of this card at or after ``now`` (same zone as ``now``).

    ``None`` when the card is disabled or has no parseable time. Walks at most
    eight days ahead, so a card that never runs on any weekday still ends.
    """
    if not routine.get("enabled", True):
        return None
    parsed = parse_start_time(routine)
    if parsed is None:
        return None
    hour, minute = parsed
    days = routine.get("days") or list(range(7))
    day_set = set(days)
    for offset in range(8):
        day = now + timedelta(days=offset)
        if day.weekday() not in day_set:
            continue
        candidate = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if candidate >= now:
            return candidate
    return None


def is_due(routine: dict, now: datetime) -> bool:
    """Whether this card's start time has come (or is now) on ``now``'s day."""
    if not routine_runs_on(routine, now):
        return False
    parsed = parse_start_time(routine)
    if parsed is None:
        return False
    hour, minute = parsed
    return (now.hour, now.minute) >= (hour, minute)


def checklist_progress(routine: dict, checked: list[str]) -> dict:
    """How far through today's checklist a card is: ``{done, total, complete}``."""
    steps = routine.get("steps") or []
    checked_set = set(checked or [])
    done = sum(1 for step in steps if str(step.get("id")) in checked_set)
    return {"done": done, "total": len(steps), "complete": bool(steps) and done == len(steps)}


def decorate(routine: dict, checked: list[str] | None = None) -> dict:
    """A card as the UI reads it: its steps with ids, today's progress, its weekday labels."""
    card = dict(routine)
    steps = card.get("steps") or []
    card["steps"] = [dict(step) for step in steps]
    card["checked"] = list(checked or [])
    card["progress"] = checklist_progress(card, card["checked"])
    card["weekday_labels"] = [WEEKDAY_LABELS[d] for d in (card.get("days") or []) if d in range(7)]
    return card


# --- Storage ----------------------------------------------------------------------

async def load_routines(r: Any, member: str | None = None, is_admin: bool = False) -> list[dict]:
    """Every stored card as a dict, for one member (plus household cards) or everyone.

    Mirrors ``handlers/timer.py::_load_timers``: cards live at ``routine:<member>:<id>``
    and only three-part keys are cards, so a future ``routine_check:*`` key beside
    them is never read as one.
    """
    patterns = ["routine:*:*"] if is_admin or not member else [f"routine:{member}:*", f"routine:{HOUSEHOLD_BUCKET}:*"]
    out: list[dict] = []
    seen: set[str] = set()
    for pattern in patterns:
        for key in await r.keys(pattern):
            key = key.decode() if isinstance(key, bytes) else str(key)
            if key in seen or key.count(":") != 2:
                continue
            seen.add(key)
            raw = await r.get(key)
            if not raw:
                continue
            try:
                out.append(json.loads(raw))
            except ValueError:
                log.warning("[routines] skipping unreadable card %s", key)
    return out


async def find_routine(r: Any, member: str | None, routine_id: str) -> dict | None:
    """One card by id, in the member's bucket first, then the household bucket."""
    buckets = [member] if member else []
    if HOUSEHOLD_BUCKET not in buckets:
        buckets.append(HOUSEHOLD_BUCKET)
    for bucket in buckets:
        raw = await r.get(routine_key(bucket, routine_id))
        if raw:
            try:
                return json.loads(raw)
            except ValueError:
                log.warning("[routines] skipping unreadable card %s", routine_key(bucket, routine_id))
    return None


async def find_routine_any_member(r: Any, routine_id: str, member: str | None = None) -> dict | None:
    """Find a routine by id for a specific member/household, or across all member buckets."""
    card = await find_routine(r, member, routine_id)
    if card is not None:
        return card
    for key in await r.keys(f"routine:*:{routine_id}"):
        key_str = key.decode() if isinstance(key, bytes) else str(key)
        if key_str.count(":") != 2:
            continue
        raw = await r.get(key_str)
        if raw:
            try:
                return json.loads(raw)
            except ValueError:
                log.warning("[routines] skipping unreadable card %s", key_str)
    return None


async def get_checklist(r: Any, member: str, routine_id: str, day: str) -> list[str]:
    """Today's checked step ids for one card (empty on a fresh day)."""
    raw = await r.get(checklist_key(member, routine_id, day))
    if not raw:
        return []
    try:
        value = json.loads(raw)
    except ValueError:
        return []
    return [str(item) for item in value] if isinstance(value, list) else []


async def list_routines(r: Any, member: str | None = None, is_admin: bool = False,
                        now: datetime | None = None) -> list[dict]:
    """Cards with today's checklist state and progress attached, for the UI."""
    now = now or _household_now()
    day = day_string(now)
    cards = await load_routines(r, member=member, is_admin=is_admin)
    out = []
    for card in cards:
        checked = await get_checklist(r, str(card.get("member") or ""), str(card.get("id") or ""), day)
        out.append(decorate(card, checked))
    return out


async def save_routine(r: Any, body: dict) -> tuple[dict | None, str | None]:
    """Create or update one card; ``(card, None)`` or ``(None, why)``.

    An update (``id`` present) keeps the card's id and creation stamp and replaces
    the rest with the validated body; a create mints an id. The card's member
    bucket follows its ``member`` field, so moving a card between members moves
    its storage key with it.
    """
    card, err = validate_routine(body)
    if err:
        return None, err
    member = card["member"] or HOUSEHOLD_BUCKET
    raw_id = _clean_str(body.get("id"), 64)
    if ":" in raw_id:
        return None, "A routine's id cannot contain ':'."
    routine_id = raw_id or uuid.uuid4().hex[:12]
    target_key = routine_key(member, routine_id)
    existing: dict = {}
    stale_keys: list[str] = []
    if raw_id:
        for key in await r.keys(f"routine:*:{routine_id}"):
            key_str = key.decode() if isinstance(key, bytes) else str(key)
            if key_str.count(":") != 2:
                continue
            raw_prev = await r.get(key_str)
            if raw_prev and not existing:
                with contextlib.suppress(ValueError):
                    existing = json.loads(raw_prev)
            if key_str != target_key:
                stale_keys.append(key_str)
    else:
        existing_raw = await r.get(target_key)
        if existing_raw:
            with contextlib.suppress(ValueError):
                existing = json.loads(existing_raw)
    card.update({
        "id": routine_id,
        "member": card["member"],
        "created_by": _clean_str(body.get("created_by"), 64) or existing.get("created_by", ""),
        "created_at": existing.get("created_at") or datetime.now(UTC).isoformat(),
        "updated_at": datetime.now(UTC).isoformat(),
    })
    await r.set(target_key, json.dumps(card))
    for old_key in stale_keys:
        with contextlib.suppress(Exception):
            await r.delete(old_key)
    return card, None


async def delete_routine(r: Any, member: str, routine_id: str) -> bool:
    """Remove one card and today's checklist for it; True when a card was there."""
    deleted = await r.delete(routine_key(member, routine_id))
    with contextlib.suppress(Exception):
        await r.delete(checklist_key(member, routine_id, day_string(_household_now())))
    return bool(deleted)


async def toggle_step(r: Any, routine: dict, step_id: str, checked: bool,
                      now: datetime | None = None) -> dict:
    """Check or uncheck one step for today; returns the card with fresh progress."""
    now = now or _household_now()
    member = str(routine.get("member") or "")
    routine_id = str(routine.get("id") or "")
    day = day_string(now)
    key = checklist_key(member, routine_id, day)
    checked_ids = await get_checklist(r, member, routine_id, day)
    step_id = str(step_id)
    if checked:
        if step_id not in checked_ids:
            checked_ids.append(step_id)
    elif step_id in checked_ids:
        checked_ids.remove(step_id)
    await r.set(key, json.dumps(checked_ids), ex=CHECK_TTL_SECONDS)
    return decorate(routine, checked_ids)


# --- Firing (reuses the timer/announce stack) --------------------------------------

def _default_announce(routine: dict) -> AnnounceFn:
    """The real spoken start: fan the card's announcement out over the announce stack."""

    async def _announce(message: str, ctx: Any) -> dict:
        from types import SimpleNamespace

        from services.execution import announce_routes

        shim = SimpleNamespace(
            target_devices=routine.get("target_devices") or [],
            target_rooms=[],
            group_id=None,
            emergency_bypass=False,
            volume=0.6,
            message=message,
        )
        return await announce_routes.run_announcement(shim, ctx)

    return _announce  # type: ignore[return-value]


def _default_start_timer(routine: dict) -> StartTimerFn:
    """The real step timer: one timer per step that carries a length, through the timer stack."""

    async def _start(step: dict, ctx: Any) -> Any:
        from services.execution.handlers import timer
        from services.execution.schemas import TimerRequest, UserContext

        minutes = int(step.get("minutes") or 0)
        if minutes <= 0:
            return None
        req = TimerRequest(
            user_context=ctx or UserContext(user=""),
            action="add",
            type="timer",
            title=f"{routine.get('name') or 'Routine'}: {step.get('label') or 'step'}",
            duration_str=f"{minutes}m",
            target_devices=list(routine.get("target_devices") or []),
        )
        return await timer.handle_timer(req)

    return _start  # type: ignore[return-value]


async def fire_routine(r: Any, routine: dict, *, now: datetime | None = None,
                       announce: AnnounceFn | None = None,
                       start_timer: StartTimerFn | None = None) -> dict:
    """Fire one occurrence of a card: claim it, announce the start, start each step's timer.

    Idempotent per (card, day): the ``SET NX`` claim means a scheduler retry, a
    restart or a double tap fires the routine once. ``announce``/``start_timer``
    are injectable (tests pass fakes); the defaults go through the real
    announce/timer stack. Returns ``{"fired": bool, "announced": bool, "timers": int, ...}``.
    """
    from services.execution.schemas import UserContext

    now = now or _household_now()
    routine_id = str(routine.get("id") or "")
    member = str(routine.get("member") or "")
    day = day_string(now)
    if not routine_id:
        return {"fired": False, "error": "The routine has no id."}

    claimed = bool(await r.set(fired_key(routine_id, day), now.isoformat(), nx=True, ex=FIRED_TTL_SECONDS))
    if not claimed:
        log.info("[routines] %r already fired today (%s); skipping", routine.get("name"), day)
        return {"fired": False, "already_fired": True}

    ctx = UserContext(user=member) if member else UserContext(user="")
    announced = False
    message = _clean_str(routine.get("announcement"), MAX_ANNOUNCEMENT_LEN)
    if message and (routine.get("target_devices") or []):
        try:
            announce_fn = announce or _default_announce(routine)
            result = await announce_fn(message, ctx)
            announced = bool(result and result.get("status") == "SUCCESS")
            if not announced:
                log.warning("[routines] announcement for %r did not succeed: %s",
                            routine.get("name"), (result or {}).get("message"))
        except Exception as e:
            log.warning("[routines] announcement for %r failed: %s: %s",
                        routine.get("name"), type(e).__name__, e)

    timers_started = 0
    timer_fn = start_timer or _default_start_timer(routine)
    for step in routine.get("steps") or []:
        if not step.get("minutes"):
            continue
        try:
            result = await timer_fn(step, ctx)
            status = result.get("status") if isinstance(result, dict) else getattr(result, "status", None)
            if status == "FAILURE":
                log.warning("[routines] step timer for %r/%r failed: %s",
                            routine.get("name"), step.get("label"),
                            result.get("message") if isinstance(result, dict) else getattr(result, "message", result))
            else:
                timers_started += 1
        except Exception as e:
            log.warning("[routines] step timer for %r/%r raised: %s: %s",
                        routine.get("name"), step.get("label"), type(e).__name__, e)

    with contextlib.suppress(Exception):
        await r.set(f"routine:last:{routine_id}",
                    json.dumps({"fired_at": now.isoformat(), "announced": announced,
                                "timers": timers_started}), ex=FIRED_TTL_SECONDS)
    log.info("[routines] fired %r (%s): announced=%s, %d step timer(s)",
             routine.get("name"), day, announced, timers_started)
    return {"fired": True, "announced": announced, "timers": timers_started}


async def due_routines(r: Any, now: datetime | None = None) -> list[dict]:
    """Every enabled card whose start time has come today and that has not fired yet today."""
    now = now or _household_now()
    day = day_string(now)
    out: list[dict] = []
    for card in await load_routines(r):
        if not is_due(card, now):
            continue
        if await r.exists(fired_key(str(card.get("id") or ""), day)):
            continue
        out.append(card)
    return out


async def routine_fire_loop(interval_seconds: int = LOOP_INTERVAL_SECONDS) -> None:
    """Background loop: fire every routine whose time has come, once per day each.

    Never raises out: a Redis blip or a bad card is logged and the next tick
    tries again (the per-day claim keeps a retry from firing twice).
    """
    from services.common import household_tz
    from services.execution.handlers import timer

    log.info("[routines] fire loop started (every %ds)", interval_seconds)
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            try:
                zone = household_tz.zoneinfo()
            except household_tz.HouseholdTimeZoneError:
                log.debug("[routines] no household time zone configured; fire loop idle")
                continue
            now = datetime.now(zone)
            r = await timer.get_redis()
            for card in await due_routines(r, now):
                try:
                    await fire_routine(r, card, now=now)
                except Exception as e:
                    log.warning("[routines] firing %r failed: %s: %s",
                                card.get("name"), type(e).__name__, e)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("[routines] fire loop tick failed: %s: %s", type(e).__name__, e)
