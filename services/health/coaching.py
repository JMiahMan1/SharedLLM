"""The health coach on the automation bus: hydration, sleep and movement nudges.

Each person owns a small set of ``CoachingRule`` rows -- at most one per kind --
saying when a nudge should reach *them* (daily at a wall-clock time, or every N
minutes inside a waking window). A recurring timer on the automation bus fires
the tick every few minutes; the tick checks what is due and sends each nudge to
the person themselves. Health nudges are individual: they never go to the
family (only challenge results do -- see CROSS_SERVICE_SYNERGIES.md section 5).

The tick consults the shared quiet-hours helper (``services.common/
quiet_hours.py``) with the person's own override. Quiet hours hold a nudge
without writing any state, so a nudge that missed its window while the
household slept is simply skipped for that day -- the coach never wakes anyone
and never dumps a backlog of "you missed these" in the morning.
"""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import Session, select

from services.common import notify, quiet_hours

from . import preferences
from .models import CoachingRule, HealthPreferences, HealthProfile

log = logging.getLogger(__name__)

#: How often the bus timer fires the tick, and how long each round lasts.
INTERVAL_S = 300
#: A daily nudge goes out within this long after its time, never later; a
#: window that passes unanswered is skipped rather than sent late.
SEND_WINDOW = timedelta(minutes=30)
#: The interval cadence's bounds: quick enough to matter, calm enough to keep.
MIN_INTERVAL_MIN = 15
MAX_INTERVAL_MIN = 360

#: Where a tap on a nudge goes: the Health Today tab, where the card is.
URL = notify.link("health", tab="today")

#: kind -> the words of the nudge. Each goes to the person themselves.
KINDS: dict[str, dict[str, str]] = {
    "hydration": {
        "title": "Time for a glass of water",
        "body": "A glass of water now keeps the afternoon steady. Log it on your Today card.",
    },
    "sleep": {
        "title": "Wind-down time",
        "body": "Start settling: screens down, lights low. Tonight's sleep starts now.",
    },
    "movement": {
        "title": "Time to move",
        "body": "Stand up and move for a couple of minutes - stretch, walk, shake it out.",
    },
}

CADENCES = ("daily", "interval")

#: The coaching tick's timer on the automation bus. The bucket cannot be a
#: username (``USERNAME_RE`` wants a leading ``[a-z0-9]``), so the tick's timer
#: never collides with a person's own timers in execution's store.
TICK_BUCKET = "__health__"
TICK_TIMER_ID = "health-coaching-tick"
TICK_KEY = f"timer:{TICK_BUCKET}:{TICK_TIMER_ID}"
#: How often the keep-alive loop re-writes the bus timer if it vanished.
BUS_KEEPALIVE_S = 600


def _int_in(value: Any, low: int, high: int, name: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a whole number") from None
    if not low <= number <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return number


def validate_rule(row: dict[str, Any]) -> dict[str, Any]:
    """Normalize one rule from the API, raising ``ValueError`` with a plain reason."""
    if not isinstance(row, dict):
        raise ValueError("each coaching rule must be an object")
    kind = str(row.get("kind") or "").strip().lower()
    if kind not in KINDS:
        raise ValueError(f"unknown coaching kind {row.get('kind')!r}; use one of {', '.join(sorted(KINDS))}")
    cadence = str(row.get("cadence") or "").strip().lower()
    if cadence not in CADENCES:
        raise ValueError(f"coaching cadence must be one of {', '.join(CADENCES)}")
    out: dict[str, Any] = {"kind": kind, "cadence": cadence, "enabled": bool(row.get("enabled", True))}
    if cadence == "daily":
        out["at_hour"] = _int_in(row.get("at_hour"), 0, 23, "at_hour")
        # Whole hours are the common case; an absent minute means on the hour.
        out["at_minute"] = _int_in(row.get("at_minute", 0), 0, 59, "at_minute")
    else:
        out["interval_minutes"] = _int_in(
            row.get("interval_minutes"), MIN_INTERVAL_MIN, MAX_INTERVAL_MIN, "interval_minutes",
        )
        out["start_hour"] = _int_in(row.get("start_hour"), 0, 23, "start_hour")
        out["end_hour"] = _int_in(row.get("end_hour"), 1, 23, "end_hour")
        if out["end_hour"] <= out["start_hour"]:
            raise ValueError("end_hour must be later than start_hour (waking windows do not run overnight)")
    return out


def validate_rules(rows: Any) -> list[dict[str, Any]]:
    """Normalize a whole rule set; at most one rule per kind."""
    if not isinstance(rows, list):
        raise ValueError("rules must be a list")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        rule = validate_rule(row)
        if rule["kind"] in seen:
            raise ValueError(f"two rules for {rule['kind']}; a person keeps at most one per kind")
        seen.add(rule["kind"])
        out.append(rule)
    return out


def _rule_row(rule: CoachingRule) -> dict[str, Any]:
    """The rule as the API returns it."""
    return {
        "id": rule.id,
        "user_id": rule.user_id,
        "kind": rule.kind,
        "cadence": rule.cadence,
        "at_hour": rule.at_hour,
        "at_minute": rule.at_minute,
        "interval_minutes": rule.interval_minutes,
        "start_hour": rule.start_hour,
        "end_hour": rule.end_hour,
        "enabled": rule.enabled,
        "last_sent_at": rule.last_sent_at,
        "last_sent_local_day": rule.last_sent_local_day,
    }


def _daily_due(rule: CoachingRule, local: datetime) -> str | None:
    """The daily nudge's ``once`` key when it is due right now, else None."""
    today = local.date().isoformat()
    if rule.last_sent_local_day == today:
        return None
    strike = local.replace(hour=rule.at_hour, minute=rule.at_minute, second=0, microsecond=0)
    if not (strike <= local < strike + SEND_WINDOW):
        return None
    return f"coach:{rule.kind}:{rule.user_id}:{today}"


def _interval_due(rule: CoachingRule, local: datetime) -> str | None:
    """The interval nudge's ``once`` key when it is due right now, else None."""
    window_start = local.replace(hour=rule.start_hour, minute=0, second=0, microsecond=0)
    window_end = local.replace(hour=rule.end_hour, minute=0, second=0, microsecond=0)
    if not (window_start <= local < window_end):
        return None
    interval = timedelta(minutes=rule.interval_minutes)
    if rule.last_sent_at:
        try:
            last = datetime.fromisoformat(rule.last_sent_at).astimezone(local.tzinfo)
        except ValueError:
            last = None
        # A send from before today's window does not carry into it: the first
        # nudge of the day is always interval minutes after the window opens.
        next_due = last + interval if last is not None and last >= window_start else window_start + interval
    else:
        next_due = window_start + interval
    if local < next_due:
        return None
    return f"coach:{rule.kind}:{rule.user_id}:{next_due.isoformat()}"


async def tick_once(
    engine_factory: Callable[[], Any],
    tz_factory: Callable[[], Any],
    now: datetime | None = None,
    *,
    settings: dict[str, str] | None = None,
) -> dict[str, Any]:
    """One pass of the coach: send every nudge that is due and awake.

    Returns a report for the caller (and the bus run history): per-rule status
    plus sent/held counts. ``settings`` pins the quiet-hours settings (tests);
    otherwise they come from the shared helper's own source of truth.
    """
    now = now or datetime.now().astimezone()
    tz = tz_factory()
    with Session(engine_factory()) as session:
        rules = list(session.exec(select(CoachingRule).where(CoachingRule.enabled == True)).all())  # noqa: E712
        profiles = {p.user_id: p for p in session.exec(select(HealthProfile)).all()}
        prefs = {p.user_id: p for p in session.exec(select(HealthPreferences)).all()}
    quiet = settings if settings is not None else await quiet_hours.fetch_settings()

    report: dict[str, Any] = {"at": now.isoformat(), "sent": 0, "held": 0, "rules": []}
    for rule in rules:
        entry: dict[str, Any] = {"id": rule.id, "user_id": rule.user_id, "kind": rule.kind, "status": "not_due"}
        report["rules"].append(entry)
        profile = profiles.get(rule.user_id)
        minor = bool(profile.kid_mode) if profile is not None else False
        stored = json.loads(prefs[rule.user_id].metrics_json) if rule.user_id in prefs else {}
        if not preferences.resolve(stored, minor=minor).get("coach", True):
            entry["status"] = "off"
            continue
        local = now.astimezone(tz)
        # Quiet hours are the person's own override or the household window:
        # hold without writing state, so nothing is ever sent or caught up late.
        if quiet_hours.is_quiet_hours(settings=quiet, person=rule.user_id, tz=tz, now=local.timestamp()):
            entry["status"] = "held_quiet_hours"
            report["held"] += 1
            continue
        words = KINDS[rule.kind]
        once = _daily_due(rule, local) if rule.cadence == "daily" else _interval_due(rule, local)
        if once is None:
            continue
        payload = notify.notice(
            rule.user_id, "health", words["title"], words["body"],
            link=URL, tag=f"coach:{rule.kind}:{rule.user_id}", once=once, kind=f"coach_{rule.kind}",
        )
        result = await notify.send_result(payload)
        entry["status"] = result.status
        if result.sent:
            report["sent"] += 1
            with Session(engine_factory()) as session:
                row = session.get(CoachingRule, rule.id)
                if row is not None:
                    # The instant this nudge went out -- not the wall clock, so
                    # the interval cadence anchors on the send itself.
                    row.last_sent_at = now.astimezone(UTC).isoformat()
                    if rule.cadence == "daily":
                        row.last_sent_local_day = local.date().isoformat()
                    session.add(row)
                    session.commit()
    return report


async def reminder_loop(
    engine_factory: Callable[[], Any],
    tz_factory: Callable[[], Any],
    interval_s: int = INTERVAL_S,
) -> None:
    """A safety-net in-process tick, for households running without the bus.

    The bus timer is the primary driver; this loop only exists so a deployment
    without redis still nudges. It survives a bad tick like fasting's loop.
    """
    while True:
        await asyncio.sleep(interval_s)
        try:
            await tick_once(engine_factory, tz_factory)
        except Exception as exc:
            log.warning("[health] coaching tick failed: %s", exc)


def _tick_timer_record(now: datetime) -> dict[str, Any]:
    """The recurring bus timer that drives ``POST /coaching/tick``."""
    return {
        "id": TICK_TIMER_ID,
        "user_id": TICK_BUCKET,
        "type": "reminder",
        "title": "Health coaching nudges",
        "expires_at": (now + timedelta(seconds=INTERVAL_S)).isoformat(),
        "active": True,
        "recurrence": f"every {INTERVAL_S // 60} minutes",
        "target": {"service": "health", "path": "/coaching/tick", "method": "POST"},
        "duration_sec": INTERVAL_S,
    }


async def ensure_bus_tick(rc: Any, now: datetime | None = None) -> bool:
    """Write the coaching tick's timer onto the automation bus, once.

    Returns True when the timer was (re)written; an existing still-active
    timer is left alone. Never raises: a bus that is down must not take the
    coach -- or the service -- with it.
    """
    now = now or datetime.now(UTC)
    try:
        raw = await rc.get(TICK_KEY)
        if raw:
            try:
                existing = json.loads(raw)
            except (TypeError, ValueError):
                existing = None
            if isinstance(existing, dict) and existing.get("active", True):
                return False
        await rc.set(TICK_KEY, json.dumps(_tick_timer_record(now)))
        return True
    except Exception as exc:
        log.warning("[health] coaching bus timer not written: %s", exc)
        return False


def redis_factory() -> Any:
    """A redis client for the automation bus, built from the shared config."""
    import redis.asyncio as aioredis

    from services import config

    return aioredis.from_url(config.REDIS_URL)


async def bus_loop(redis_factory: Callable[[], Any], interval_s: int = BUS_KEEPALIVE_S) -> None:
    """Keep the coaching tick's timer on the bus.

    Re-writes it if someone deleted the key, and retries forever: a bus that
    is restarting must not silently end coaching.
    """
    while True:
        rc = None
        try:
            rc = redis_factory()
            if inspect.isawaitable(rc):
                rc = await rc
            await ensure_bus_tick(rc)
        except Exception as exc:
            log.warning("[health] coaching bus tick not ensured: %s", exc)
        await asyncio.sleep(interval_s)
