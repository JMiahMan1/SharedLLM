# services/telemetry/store.py
"""Redis storage for report jobs, reports, and the notification outbox."""
from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import json
import logging
import re
import time as _time
import uuid
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as redis

from services.common import picture_match
from services.identity.crypto import decrypt, encrypt
from services.telemetry import collector_health
from services.telemetry.config import (
    GEO_SVC,
    IDENTITY_SVC,
    INTERNAL_SECRET,
    NOTIFICATION_HISTORY,
    REDIS_URL,
)
from services.telemetry.schedule import next_run_at

log = logging.getLogger("telemetry.store")

JOB_PREFIX = "tel:job:"
JOBS_BY_USER = "tel:jobs:user:"
REPORTS_BY_USER = "tel:reports:user:"
REPORT_PREFIX = "tel:report:"
LATEST_PREFIX = "tel:latest:"
NOTIFY_PREFIX = "tel:notify:"
QUEUE = "tel:queue"
LOCK_PREFIX = "tel:lock:"

#: Jarvis event journal: one persisted row per notice or Jarvis event sent.
#: ``tel:journal:<user>`` holds that person's personal rows (score = epoch
#: seconds), while family, parents and admin rows live once in their shared
#: sets. ``tel:journal:keys`` tracks every journal key so retention can purge
#: them.
JOURNAL_PREFIX = "tel:journal:"
JOURNAL_FAMILY = "tel:journal:family"
JOURNAL_PARENTS = "tel:journal:parents"
JOURNAL_ADMIN = "tel:journal:admin"
JOURNAL_KEYS = "tel:journal:keys"
#: Who a journaled event is for. ``family`` reaches every family member,
#: ``personal`` only its recipients, ``parents`` only parents, ``admin`` only
#: administrators.
JOURNAL_AUDIENCE_FAMILY = "family"
JOURNAL_AUDIENCE_PERSONAL = "personal"
JOURNAL_AUDIENCE_PARENTS = "parents"
JOURNAL_AUDIENCE_ADMIN = "admin"
JOURNAL_AUDIENCES = (
    JOURNAL_AUDIENCE_FAMILY,
    JOURNAL_AUDIENCE_PERSONAL,
    JOURNAL_AUDIENCE_PARENTS,
    JOURNAL_AUDIENCE_ADMIN,
)
#: The audience for a notice category, then its kind, then its sender module.
#: The first match wins; anything unlisted is personal. This is the one mapping
#: docs/PUSH.md prints.
JOURNAL_AUDIENCE_CATEGORIES = {
    "games": JOURNAL_AUDIENCE_FAMILY,
    "bible": JOURNAL_AUDIENCE_FAMILY,
    "calendar": JOURNAL_AUDIENCE_FAMILY,
    "weather": JOURNAL_AUDIENCE_FAMILY,
    "weather_warning": JOURNAL_AUDIENCE_FAMILY,
    "home": JOURNAL_AUDIENCE_FAMILY,
    "admin": JOURNAL_AUDIENCE_ADMIN,
    "app_updates": JOURNAL_AUDIENCE_ADMIN,
    "raven": JOURNAL_AUDIENCE_ADMIN,
    "guardian_apps": JOURNAL_AUDIENCE_PARENTS,
}
JOURNAL_AUDIENCE_KINDS = {
    # Personal: each person's own morning weather outlook.
    "weather_outlook": JOURNAL_AUDIENCE_PERSONAL,
    # Family: scores and being beaten, game nights and invites, Bible reading
    # reminders and plans, chores, and household notices.
    "game_score": JOURNAL_AUDIENCE_FAMILY,
    "game_rematch": JOURNAL_AUDIENCE_FAMILY,
    "game_invite": JOURNAL_AUDIENCE_FAMILY,
    "game_suggest": JOURNAL_AUDIENCE_FAMILY,
    "bible_reminder": JOURNAL_AUDIENCE_FAMILY,
    "bible_study": JOURNAL_AUDIENCE_FAMILY,
    "bible_group_invite": JOURNAL_AUDIENCE_FAMILY,
    "chore_done": JOURNAL_AUDIENCE_FAMILY,
    "chore_answer": JOURNAL_AUDIENCE_FAMILY,
    "calendar": JOURNAL_AUDIENCE_FAMILY,
    "weather": JOURNAL_AUDIENCE_FAMILY,
    "weather_alert": JOURNAL_AUDIENCE_FAMILY,
    "weather_event": JOURNAL_AUDIENCE_FAMILY,
    "rain": JOURNAL_AUDIENCE_FAMILY,
    "home": JOURNAL_AUDIENCE_FAMILY,
    # Parents: Family Guardian events only (monitoring alerts, recap, requests,
    # approvals, phone protection, check-ins).
    "concern": JOURNAL_AUDIENCE_PARENTS,
    "blocked_site": JOURNAL_AUDIENCE_PARENTS,
    "app_flag": JOURNAL_AUDIENCE_PARENTS,
    "recap": JOURNAL_AUDIENCE_PARENTS,
    "talk": JOURNAL_AUDIENCE_PARENTS,
    "tamper": JOURNAL_AUDIENCE_PARENTS,
    "guardian_request": JOURNAL_AUDIENCE_PARENTS,
    "guardian_alert": JOURNAL_AUDIENCE_PARENTS,
    "unlock_request": JOURNAL_AUDIENCE_PARENTS,
    "screen_time_request": JOURNAL_AUDIENCE_PARENTS,
    "chore_check": JOURNAL_AUDIENCE_PARENTS,
    "chore_voice": JOURNAL_AUDIENCE_PARENTS,
    # Admin: app updates, Raven missions, system errors and health, approvals.
    "admin": JOURNAL_AUDIENCE_ADMIN,
    "app_update": JOURNAL_AUDIENCE_ADMIN,
}
JOURNAL_AUDIENCE_SENDERS = {"telemetry.guardian": JOURNAL_AUDIENCE_PARENTS}
#: Most journal rows kept per person (newest win), so a chatty household cannot
#: grow the journal without bound.
JOURNAL_MAX = 5000
#: Journal rows older than this many days are purged.
JOURNAL_RETENTION_DAYS = 30
#: Kinds the journal uses for a notice (mapped from its category / kind field).
JOURNAL_KIND_GAME_SCORES = "game_scores"
JOURNAL_KIND_MISSIONS = "missions"
JOURNAL_KIND_WEATHER = "weather"
JOURNAL_KIND_UPDATES = "updates"
JOURNAL_KIND_NOTICES = "notices"
JOURNAL_KIND_ANY = "any"
#: Notice kinds that map to the game_scores journal kind.
JOURNAL_GAME_KINDS = frozenset({"game_score", "game_rematch", "game_invite", "game_suggest"})
#: Sender modules and category/data flags whose notices are never journaled or
#: queryable (Private Chat and Beloved are excluded completely).
JOURNAL_EXCLUDED_SENDERS = frozenset({
    "gateway.private_chat_messages", "gateway.private_chat_export", "gateway.private_chat_marks",
    "gateway.beloved", "gateway.beloved_encouragements",
})
JOURNAL_EXCLUDED_CATEGORIES = frozenset({"beloved"})

# What each person does inside Jarvis (music played, games finished, pages
# opened, verses read). Capped so a busy month cannot grow without bound, but
# high enough that in-app page views cannot push a child's calls, messages
# and sites out of the week the recap reads (500 did, within a week). Texts
# are logged one per message now, picture and group messages included, and a
# teen sends hundreds a day: 5000 held about two weeks of them. About 0.5 KB
# an event with its message text, so ~10 MB per person at most.
ACTIVITY_PREFIX = "tel:activity:"
ACTIVITY_MAX = 20000

# Screen time per day and when the day started and stopped (the phone's
# UsageStatsManager reports it; the profile and the parents' views read it).
USAGE_PREFIX = "tel:usage:"
USAGE_MAX_DAYS = 90
# The same, one reading per device (field ``<day>|<device key>``): a person's
# day above is the sum of their devices' days.
USAGE_DEVICE_PREFIX = "tel:usagedev:"
USAGE_UNKNOWN_DEVICE = "_unknown"

# Content-monitoring hits per child (newest last), and the weekly recaps the
# parents receive, kept by week start.
CONCERNS_PREFIX = "tel:concerns:"
CONCERNS_MAX = 300
# A concern's image is never shown or written as a picture. The original
# base64 payload is held encrypted (Fernet) for a short time only so a parent
# or administrator can export it as a file for review.
CONCERN_IMAGE_PREFIX = "tel:concern-image:"
CONCERN_IMAGE_TTL_SECONDS = 30 * 24 * 60 * 60
CONCERN_IMAGE_MAX_BYTES = 2 * 1024 * 1024
# How a flagged picture looks (services/common/picture_match.py, encrypted), kept longer than the picture
# itself so a parent's later verdict still knows it; and the looks a parent called a false alarm.
CONCERN_LOOK_PREFIX = "tel:concern-look:"
CONCERN_LOOK_TTL_SECONDS = 365 * 24 * 60 * 60
#: MailCow overview numbers, kept for 90 days.
#: ``tel:mailcow:`` is a sorted set: score = epoch seconds, value = JSON snapshot.
MAILCOW_PREFIX = "tel:mailcow:"
MAILCOW_TTL_SECONDS = 90 * 24 * 60 * 60
MAILCOW_MAX_POINTS = 200
FALSE_ALARMS_KEY = "tel:false-alarms"
RECAP_PREFIX = "tel:recap:"
RECAP_MAX_WEEKS = 12

# Screen-on stretches overnight per device (18:00 to noon), for the sleep
# estimate. Keyed by device so a tablet counts for whoever it is assigned to.
NIGHT_PREFIX = "tel:night:"
NIGHT_MAX = 14
NIGHT_MAX_INTERVALS = 500


def new_id() -> str:
    return uuid.uuid4().hex


def utcnow_iso() -> str:
    return datetime.now(UTC).isoformat()


def _client() -> redis.Redis:
    return redis.from_url(REDIS_URL, decode_responses=True)


def make_job(
    user: str,
    report_type: str,
    period: str,
    run_at: str,
    tz: str,
    enabled: bool = True,
    job_id: str | None = None,
) -> dict[str, Any]:
    return {
        "id": job_id or new_id(),
        "user": user,
        "type": report_type,
        "period": period,
        "run_at": run_at,
        "timezone": tz,
        "enabled": enabled,
        "next_run_at": next_run_at(period, run_at, tz).isoformat(),
        "last_run_at": None,
        "last_status": None,
        "last_error": None,
        "attempts": 0,
        "created_at": utcnow_iso(),
    }


async def save_job(rc, job: dict[str, Any]) -> None:
    await rc.set(f"{JOB_PREFIX}{job['id']}", json.dumps(job))
    await rc.sadd(f"{JOBS_BY_USER}{job['user']}", job["id"])


async def get_job(rc, job_id: str) -> dict[str, Any] | None:
    raw = await rc.get(f"{JOB_PREFIX}{job_id}")
    return json.loads(raw) if raw else None


async def list_jobs(rc, user: str) -> list[dict[str, Any]]:
    ids = await rc.smembers(f"{JOBS_BY_USER}{user}")
    jobs: list[dict[str, Any]] = []
    for job_id in ids or []:
        job = await get_job(rc, job_id)
        if job:
            jobs.append(job)
    return sorted(jobs, key=lambda j: (j.get("type", ""), j.get("period", "")))


async def delete_job(rc, job: dict[str, Any]) -> None:
    await rc.delete(f"{JOB_PREFIX}{job['id']}")
    await rc.srem(f"{JOBS_BY_USER}{job['user']}", job["id"])


async def enqueue(rc, job_id: str, available_at: float | None = None) -> None:
    """Queue a run.

    Always a sorted set scored by the time the run may start, so an immediate
    run and a deferred (busy-machine) run share one queue the worker can claim
    from in due order.
    """
    import time as _time

    await rc.zadd(QUEUE, {job_id: available_at if available_at is not None else _time.time()})


async def dequeue_due(rc, limit: int = 5, now: float | None = None) -> list[str]:
    """Claim up to ``limit`` queued runs whose time has come.

    Uses a sorted set so a deferred (busy) run can wait for a specific time
    instead of being retried on every tick.
    """
    import time as _time

    now_ts = now if now is not None else _time.time()
    claimed: list[str] = []
    for job_id in await rc.zrangebyscore(QUEUE, "-inf", now_ts, start=0, num=limit):
        removed = await rc.zrem(QUEUE, job_id)
        if removed:
            claimed.append(job_id)
    return claimed


async def acquire_lock(rc, job_id: str, ttl: int) -> bool:
    return bool(await rc.set(f"{LOCK_PREFIX}{job_id}", "1", nx=True, ex=ttl))


async def release_lock(rc, job_id: str) -> None:
    await rc.delete(f"{LOCK_PREFIX}{job_id}")


async def save_report(rc, report: dict[str, Any]) -> None:
    await rc.set(f"{REPORT_PREFIX}{report['id']}", json.dumps(report))
    await rc.zadd(f"{REPORTS_BY_USER}{report['user']}", {report["id"]: report.get("generated_ts", 0)})
    await rc.set(
        f"{LATEST_PREFIX}{report['user']}:{report['type']}:{report['period']}",
        report["id"],
    )
    await rc.set(f"{LATEST_PREFIX}{report['user']}:{report['type']}:any", report["id"])


async def get_report(rc, report_id: str) -> dict[str, Any] | None:
    raw = await rc.get(f"{REPORT_PREFIX}{report_id}")
    return json.loads(raw) if raw else None


async def list_reports(
    rc, user: str, report_type: str | None = None, period: str | None = None, limit: int = 20
) -> list[dict[str, Any]]:
    ids = await rc.zrevrange(f"{REPORTS_BY_USER}{user}", 0, max(0, limit * 3 - 1))
    out: list[dict[str, Any]] = []
    for report_id in ids or []:
        report = await get_report(rc, report_id)
        if not report:
            continue
        if report_type and report.get("type") != report_type:
            continue
        if period and report.get("period") != period:
            continue
        out.append(report)
        if len(out) >= limit:
            break
    return out


async def latest_report(rc, user: str, report_type: str, period: str = "any") -> dict[str, Any] | None:
    report_id = await rc.get(f"{LATEST_PREFIX}{user}:{report_type}:{period}")
    return await get_report(rc, report_id) if report_id else None


async def push_notification(rc, user: str, notification: dict[str, Any]) -> None:
    key = f"{NOTIFY_PREFIX}{user}"
    await rc.rpush(key, json.dumps(notification))
    await rc.ltrim(key, -NOTIFICATION_HISTORY, -1)


async def drop_unread_tagged(rc, user: str, tag: str) -> int:
    """Remove ``user``'s unread notices carrying ``tag``; how many went.

    A notice sent with ``replace`` supersedes them (a merged "3 chores
    approved" replaces "2 chores approved"). Read ones stay as history.
    """
    key = f"{NOTIFY_PREFIX}{user}"
    removed = 0
    for raw in await rc.lrange(key, 0, -1):
        try:
            item = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(item, dict) and item.get("tag") == tag and not item.get("read"):
            removed += int(await rc.lrem(key, 1, raw) or 0)
    return removed


async def list_notifications(rc, user: str, limit: int = 20) -> list[dict[str, Any]]:
    raw = await rc.lrange(f"{NOTIFY_PREFIX}{user}", -limit, -1)
    return [json.loads(r) for r in raw if r]


# ------------------------------------------------------------------ event journal
#
# Jarvis's own recent events: every notice sent (and the other Jarvis events
# that flow through it) is journaled here: time, recipients, category, title,
# bounded body, deep link, sender module and audience. Private Chat and Beloved
# are never stored. Personal rows are kept per person; family, parents and
# admin rows are kept once in their shared set. Retention is bounded
# (JOURNAL_RETENTION_DAYS) and each set has a cap (JOURNAL_MAX).


def _journal_kind(fields: dict[str, Any]) -> str:
    """Map a parsed notice's category/kind to a journal kind."""
    kind = str(fields.get("kind") or "notice")
    category = str(fields.get("category") or "general")
    if kind in JOURNAL_GAME_KINDS or category == "games":
        return JOURNAL_KIND_GAME_SCORES
    if kind.startswith("weather_"):
        return JOURNAL_KIND_WEATHER
    if kind == "app_update" or category == "app_updates":
        return JOURNAL_KIND_UPDATES
    if category == "raven":
        return JOURNAL_KIND_MISSIONS
    return JOURNAL_KIND_NOTICES


def journal_audience(category: str | None, kind: str | None, sender: str | None = None) -> str:
    """Who sees a journaled event: ``family``, ``personal``, ``parents`` or
    ``admin``. The notice kind wins over its category, the sender over both,
    and an unknown notice is personal."""
    kind_q = str(kind or "").strip().lower()
    if kind_q in JOURNAL_AUDIENCE_KINDS:
        return JOURNAL_AUDIENCE_KINDS[kind_q]
    sender_q = str(sender or "").strip().lower()
    if sender_q in JOURNAL_AUDIENCE_SENDERS:
        return JOURNAL_AUDIENCE_SENDERS[sender_q]
    category_q = str(category or "").strip().lower()
    if category_q in JOURNAL_AUDIENCE_CATEGORIES:
        return JOURNAL_AUDIENCE_CATEGORIES[category_q]
    return JOURNAL_AUDIENCE_PERSONAL


def is_excluded(fields: dict[str, Any], sender: str | None) -> bool:
    """True when a notice must never be journaled or queried (Private Chat,
    Beloved). Excluded by category, by sender module, and by the private/beloved
    flags the senders stamp on the notice data."""
    category = str(fields.get("category") or "general")
    if category in JOURNAL_EXCLUDED_CATEGORIES:
        return True
    if sender and str(sender).strip() in JOURNAL_EXCLUDED_SENDERS:
        return True
    data = fields.get("data")
    return bool(
        isinstance(data, dict)
        and (data.get("private") is True or data.get("beloved") is True)
    )


def _journal_meta(data: Any) -> dict[str, Any]:
    """Small, non-secret metadata snapshot safe to keep in the journal.

    Keeps only structured fields useful for answering "what was sent / why did
    it fail / what area was affected" questions. Raw secrets/tokens are never
    present in notice data; we still allowlist keys defensively.
    """
    if not isinstance(data, dict):
        return {}
    keep = (
        "alert", "alert_id", "rule", "event", "starts_at", "episode", "acknowledge",
        "area", "areas", "severity", "event_type", "source", "service", "scope",
        "delivery_status", "failure_reason", "reason", "channel", "channels",
        "correlation_id", "idempotency_key", "location", "locations",
    )
    out: dict[str, Any] = {}
    for key in keep:
        if key not in data:
            continue
        value = data.get(key)
        if value is None:
            continue
        if isinstance(value, (str, int, float, bool)):
            out[key] = value if not isinstance(value, str) else value[:200]
        elif isinstance(value, list):
            out[key] = [str(v)[:120] for v in value[:10] if isinstance(v, (str, int, float, bool))]
        elif isinstance(value, dict):
            # shallow copy of simple scalars only (e.g. location name/lat/lon)
            inner = {}
            for k, v in value.items():
                if isinstance(v, (str, int, float, bool)):
                    inner[str(k)[:40]] = v if not isinstance(v, str) else v[:120]
            if inner:
                out[key] = inner
    return out


def journal_event(
    *,
    user: str,
    category: str,
    kind: str,
    title: str,
    body: str,
    link: dict[str, Any] | None,
    sender: str | None,
    at: str | None = None,
    ts: float | None = None,
    recipients: list[str] | None = None,
    priority: int | None = None,
    tag: str | None = None,
    once: str | None = None,
    data: dict[str, Any] | None = None,
    delivery: dict[str, Any] | None = None,
    audience: str | None = None,
) -> dict[str, Any]:
    """One journal row: time, recipients, category, title, bounded body, deep
    link, sender module, journal kind and audience.

    ``data`` is a sanitized metadata snapshot (no secrets) so questions like
    "did we send a Freeze Watch for Northwest Pinal County?" can be answered
    from the ledger. ``delivery`` records outbox/push transport outcomes.
    """
    import time as _time

    when = ts if ts is not None else _time.time()
    meta = _journal_meta(data)
    resolved_audience = str(audience).strip().lower() if audience else journal_audience(category, kind, sender)
    if resolved_audience not in JOURNAL_AUDIENCES:
        resolved_audience = journal_audience(category, kind, sender)
    event: dict[str, Any] = {
        "id": new_id(),
        "at": at or utcnow_iso(),
        "ts": float(when),
        "user": str(user).strip().lower(),
        "recipients": [str(r).strip().lower() for r in (recipients or []) if str(r).strip()] or [str(user).strip().lower()],
        "category": str(category or "general"),
        "kind": _journal_kind({"kind": kind, "category": category}),
        "source_kind": str(kind or "notice"),
        "title": str(title or "")[:120],
        "body": str(body or "")[:400],
        "link": (link or {}).get("href") if isinstance(link, dict) else (str(link) if link else ""),
        "sender": str(sender).strip() if sender else "",
        "audience": resolved_audience,
    }
    if priority is not None:
        with contextlib.suppress(TypeError, ValueError):
            event["priority"] = max(1, min(5, int(priority)))
    if tag:
        event["tag"] = str(tag)[:200]
    if once:
        event["once"] = str(once)[:200]
    if meta:
        event["data"] = meta
    if isinstance(delivery, dict):
        clean: dict[str, Any] = {}
        for k, v in delivery.items():
            if isinstance(v, (str, int, float, bool)) or v is None:
                clean[str(k)[:40]] = v if not isinstance(v, str) else v[:200]
            elif isinstance(v, dict):
                inner = {str(ik)[:40]: iv for ik, iv in v.items() if isinstance(iv, (str, int, float, bool, type(None)))}
                if inner:
                    clean[str(k)[:40]] = inner
        if clean:
            event["delivery"] = clean
    return event


def _journal_key(user: str, audience: str) -> str:
    """The Redis key holding rows of this audience."""
    if audience == JOURNAL_AUDIENCE_FAMILY:
        return JOURNAL_FAMILY
    if audience == JOURNAL_AUDIENCE_PARENTS:
        return JOURNAL_PARENTS
    if audience == JOURNAL_AUDIENCE_ADMIN:
        return JOURNAL_ADMIN
    return f"{JOURNAL_PREFIX}{user}"


def _journal_signature(event: dict[str, Any], dedupe: str | None) -> str:
    """A stable signature for a shared row, so a notice fanned out to several
    recipients is stored once instead of once per person."""
    fields = {
        "audience": event.get("audience") or JOURNAL_AUDIENCE_PERSONAL,
        "category": event.get("category") or "",
        "kind": event.get("kind") or "",
        "title": event.get("title") or "",
        "body": event.get("body") or "",
        "link": event.get("link") or "",
        "at": event.get("at") or "",
        "dedupe": dedupe or "",
    }
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode()).hexdigest()


async def append_event(
    rc, user: str, event: dict[str, Any], *, dedupe: str | None = None
) -> None:
    """Append one journal row, newest first, capped at JOURNAL_MAX per key.
    Personal rows go under the person's key; family, parents and admin rows go
    once under their shared key, so a notice fanned out to the household is not
    duplicated for every recipient."""
    ts = float(event.get("ts") or 0.0)
    audience = str(event.get("audience") or JOURNAL_AUDIENCE_PERSONAL).strip().lower()
    key = _journal_key(str(user), audience)
    if audience != JOURNAL_AUDIENCE_PERSONAL:
        seen = f"{key}:seen"
        signature = _journal_signature({**event, "audience": audience}, dedupe)
        if await rc.sadd(seen, signature) == 0:
            return
        await rc.expire(seen, JOURNAL_RETENTION_DAYS * 86400)
    member = json.dumps(event, sort_keys=True)
    await rc.zadd(key, {member: ts})
    await rc.sadd(JOURNAL_KEYS, key)
    await _trim(rc, key)


async def _trim(rc, key: str) -> None:
    """Keep only the newest JOURNAL_MAX rows in a journal sorted set."""
    stored = await rc.zrangebyscore(key, float("-inf"), float("inf"))
    if len(stored) > JOURNAL_MAX:
        oldest = sorted(
            ((json.loads(m).get("ts", 0.0), m) for m in stored),
            key=lambda x: x[0],
        )[: len(stored) - JOURNAL_MAX]
        for _ts, member in oldest:
            await rc.zrem(key, member)


async def _journal_rows(rc, key: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in await rc.zrangebyscore(key, float("-inf"), float("inf")):
        try:
            row = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(row, dict):
            rows.append(row)
    rows.sort(key=lambda r: float(r.get("ts") or 0.0), reverse=True)
    return rows


def _event_haystack(row: dict[str, Any]) -> str:
    parts = [
        str(row.get("title") or ""),
        str(row.get("body") or ""),
        str(row.get("link") or ""),
        str(row.get("sender") or ""),
        str(row.get("category") or ""),
        str(row.get("kind") or ""),
        str(row.get("source_kind") or ""),
        str(row.get("tag") or ""),
    ]
    data = row.get("data")
    if isinstance(data, dict):
        for v in data.values():
            if isinstance(v, (str, int, float, bool)):
                parts.append(str(v))
            elif isinstance(v, list):
                parts.extend(str(x) for x in v if isinstance(x, (str, int, float, bool)))
            elif isinstance(v, dict):
                parts.extend(str(x) for x in v.values() if isinstance(x, (str, int, float, bool)))
    delivery = row.get("delivery")
    if isinstance(delivery, dict):
        for v in delivery.values():
            if isinstance(v, (str, int, float, bool)):
                parts.append(str(v))
    return " ".join(parts).lower()


def _text_matches(query: str, haystack: str) -> bool:
    q = str(query or "").strip().lower()
    if not q:
        return True
    if q in haystack:
        return True
    # Fall back to token-and match so natural questions still find the event.
    tokens = [t for t in re.findall(r"[a-z0-9]+", q) if len(t) >= 3]
    if not tokens:
        return q in haystack
    return all(t in haystack for t in tokens)


def _delivery_failed(row: dict[str, Any]) -> bool:
    delivery = row.get("delivery")
    if not isinstance(delivery, dict):
        return False
    if delivery.get("outbox") is False:
        return True
    if delivery.get("dropped"):
        return True
    if str(delivery.get("error") or "").strip():
        return True
    # webpush/ntfy transport failures are visible but not "failed delivery" when
    # the in-app outbox was recorded; outbox false is the real failure.
    return False


async def list_events(
    rc,
    viewer: str,
    *,
    is_admin: bool = False,
    is_parent: bool = False,
    kind: str | None = None,
    since: str | None = None,
    until: str | None = None,
    person: str | None = None,
    game: str | None = None,
    limit: int = 50,
    q: str | None = None,
    category: str | None = None,
    failed_only: bool = False,
) -> list[dict[str, Any]]:
    """Journal rows visible to ``viewer``.

    Everyone sees family events plus their own personal ones; a parent also
    sees parents events, and an admin also sees admin events. Children are
    family members too: they see family events (a sibling's score, a Bible
    reading reminder), never another person's personal events, never parents
    events and never admin events. ``person`` restricts to one person's rows
    when the viewer may see them (themselves or an admin). ``kind`` filters the
    journal kind; ``since``/``until`` are ISO-8601 bounds on ``at``; ``game``
    matches a game name in title/body/link.

    ``q`` is a plain-text search over title/body/link/sender/metadata (used by
    "did we send a Freeze Watch for Northwest Pinal County?" style questions).
    ``category`` filters the raw notice category. ``failed_only`` returns rows
    whose delivery record indicates a real delivery/outbox failure.
    """
    viewer = str(viewer or "").strip().lower()
    target = person if person else viewer
    target = str(target or "").strip().lower()

    # A viewer may read another person's rows only for themselves or as an admin;
    # otherwise they see nothing for that person (a person sees only their own).
    if person and target != viewer and not is_admin:
        return []

    keys: list[str] = [f"{JOURNAL_PREFIX}{target}", JOURNAL_FAMILY]
    if is_parent:
        keys.append(JOURNAL_PARENTS)
    if is_admin:
        keys.append(JOURNAL_ADMIN)

    game_q = str(game or "").strip().lower()
    text_q = str(q or "").strip().lower()
    category_q = str(category or "").strip().lower()
    since_ts = _parse_ts(since)
    until_ts = _parse_ts(until)
    kind_q = str(kind or "").strip().lower()

    out: list[dict[str, Any]] = []
    for key in keys:
        for row in await _journal_rows(rc, key):
            if kind_q and kind_q != JOURNAL_KIND_ANY and str(row.get("kind") or "") != kind_q:
                continue
            if category_q and str(row.get("category") or "").strip().lower() != category_q:
                continue
            if since_ts is not None and float(row.get("ts") or 0.0) < since_ts:
                continue
            if until_ts is not None and float(row.get("ts") or 0.0) >= until_ts:
                continue
            haystack = _event_haystack(row) if (game_q or text_q) else ""
            if game_q and game_q not in haystack:
                continue
            if text_q and not _text_matches(text_q, haystack):
                continue
            if failed_only and not _delivery_failed(row):
                continue
            out.append(row)
    out.sort(key=lambda r: float(r.get("ts") or 0.0), reverse=True)
    return out[: max(0, int(limit or 50))]


def _parse_ts(value: str | None) -> float | None:
    if not value:
        return None
    try:
        from datetime import UTC, datetime
        when = datetime.fromisoformat(str(value))
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return when.timestamp()
    except (TypeError, ValueError):
        return None


async def purge_journal(rc, cutoff_ts: float | None = None) -> int:
    """Remove journal rows older than ``cutoff_ts`` (epoch seconds). Defaults to
    ``JOURNAL_RETENTION_DAYS`` ago. Returns how many rows were removed."""
    import time as _time

    if cutoff_ts is None:
        cutoff_ts = _time.time() - JOURNAL_RETENTION_DAYS * 86400
    removed = 0
    keys = await rc.smembers(JOURNAL_KEYS) or []
    for key in keys:
        for raw in await rc.zrangebyscore(key, float("-inf"), cutoff_ts):
            try:
                row = json.loads(raw)
            except (TypeError, ValueError):
                continue
            # Retention is "older than": a row exactly at the cutoff stays.
            if float(row.get("ts") or 0.0) < cutoff_ts:
                await rc.zrem(key, raw)
                removed += 1
    return removed


# Calls and texts the phone read from its own store, by day of the event: a
# phone that re-reads its log (a cursor reset, a reinstall) must not record or
# page the same message twice. Newer phones send the row id; events stored
# before that are matched on their contents ("legacy").
COMMS_SEEN_PREFIX = "tel:comms_seen:"
COMMS_SEEDED_PREFIX = "tel:comms_seen_seeded:"
COMMS_SEEN_DAYS = 60


def comms_identity(event: dict[str, Any]) -> tuple[str, str | None, str] | None:
    """(event day, row-id signature or None, contents signature) for a call or
    text read from the phone's own log; None for anything else."""
    if event.get("feature") not in ("sms", "calls"):
        return None
    detail = event.get("detail")
    if not isinstance(detail, dict) or detail.get("source") != "phone" or detail.get("rcs"):
        return None
    try:
        at = int(detail.get("at"))
    except (TypeError, ValueError):
        return None
    if at <= 0:
        return None
    day = datetime.fromtimestamp(at / 1000, UTC).date().isoformat()
    mms = bool(detail.get("mms"))
    contents = json.dumps(
        [event.get("feature"), at, str(detail.get("number") or ""), str(detail.get("direction") or ""),
         mms, str(detail.get("body") or ""), event.get("duration_s")],
        ensure_ascii=False,
    )
    legacy = hashlib.sha256(contents.encode("utf-8")).hexdigest()[:32]
    row = detail.get("id")
    row_sig = f"{event.get('feature')}:{'mms' if mms else 'row'}:{row}:{at}" if row not in (None, "") else None
    return day, row_sig, legacy


async def _seed_comms_seen(rc, user: str) -> None:
    """Once per person: note the calls and texts already on their feed, so the
    first re-read after this shipped is not recorded a second time."""
    if not await rc.set(f"{COMMS_SEEDED_PREFIX}{user}", "1", nx=True):
        return
    cutoff = _time.time() - COMMS_SEEN_DAYS * 86400
    by_day: dict[str, set[str]] = {}
    for event in await list_activity(rc, user, ACTIVITY_MAX):
        ident = comms_identity(event)
        if not ident:
            continue
        day, _row, legacy = ident
        if datetime.fromisoformat(day).replace(tzinfo=UTC).timestamp() < cutoff:
            continue
        by_day.setdefault(day, set()).add(legacy)
    for day, sigs in by_day.items():
        key = f"{COMMS_SEEN_PREFIX}{user}:legacy:{day}"
        await rc.sadd(key, *sigs)
        await rc.expire(key, COMMS_SEEN_DAYS * 86400)


async def first_sighting(rc, user: str, event: dict[str, Any]) -> bool:
    """False when this call or text from the phone's log was recorded before."""
    ident = comms_identity(event)
    if not ident:
        return True
    await _seed_comms_seen(rc, user)
    day, row_sig, legacy = ident
    legacy_key = f"{COMMS_SEEN_PREFIX}{user}:legacy:{day}"
    if await rc.sismember(legacy_key, legacy):
        return False
    # With a row id, two photos sent in the same second stay two messages;
    # only an event without one falls back to matching on its contents.
    key, member = (f"{COMMS_SEEN_PREFIX}{user}:rows:{day}", row_sig) if row_sig else (legacy_key, legacy)
    added = await rc.sadd(key, member)
    await rc.expire(key, COMMS_SEEN_DAYS * 86400)
    return added == 1


async def append_activity(rc, user: str, event: dict[str, Any]) -> None:
    """Append one activity event, keeping only the newest ACTIVITY_MAX."""
    key = f"{ACTIVITY_PREFIX}{user}"
    await rc.rpush(key, json.dumps(event))
    await rc.ltrim(key, -ACTIVITY_MAX, -1)
    # When each kind last arrived (not when it happened): a phone that stops
    # sending calls and texts shows up against its other activity
    # (collector_health.staleness).
    await collector_health.note_arrival(rc, user, str(event.get("feature") or "other"))


async def list_activity(rc, user: str, limit: int = 50) -> list[dict[str, Any]]:
    """The user's recent events, newest first."""
    raw = await rc.lrange(f"{ACTIVITY_PREFIX}{user}", -limit, -1)
    events: list[dict[str, Any]] = []
    for item in reversed(raw):
        try:
            event = json.loads(item)
        except (TypeError, ValueError):
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _usage_num(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _usage_load(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _merge_reading(merged: dict[str, Any], entry: dict[str, Any], day: str) -> dict[str, Any]:
    """One device's day, merged with its new report.

    A device re-reports as the day goes on, so its stored day is the union of
    what it has said: the longest screen time, the earliest first use, the
    latest last use, the most sessions, and the longest reading per app.
    """
    millis = _usage_num(entry.get("millis")) or 0.0
    first = _usage_num(entry.get("first_use"))
    last = _usage_num(entry.get("last_use"))
    sessions = _usage_num(entry.get("sessions")) or 0.0

    merged["day"] = day
    merged["millis"] = int(max(_usage_num(merged.get("millis")) or 0.0, millis))
    prev_first = _usage_num(merged.get("first_use"))
    if first is not None and (prev_first is None or first < prev_first):
        merged["first_use"] = int(first)
    elif "first_use" not in merged:
        merged["first_use"] = None
    prev_last = _usage_num(merged.get("last_use"))
    if last is not None and (prev_last is None or last > prev_last):
        merged["last_use"] = int(last)
    elif "last_use" not in merged:
        merged["last_use"] = None
    merged["sessions"] = int(max(_usage_num(merged.get("sessions")) or 0.0, sessions))
    merged["source"] = str(entry.get("source") or merged.get("source") or "phone")
    merged["updated_at"] = str(entry.get("at") or utcnow_iso())

    incoming_apps = entry.get("apps")
    if isinstance(incoming_apps, list):
        by_pkg: dict[str, dict[str, Any]] = {}
        for existing in (merged.get("apps") or []):
            if isinstance(existing, dict) and existing.get("package"):
                by_pkg[str(existing["package"])] = dict(existing)
        for raw in incoming_apps:
            if not isinstance(raw, dict):
                continue
            pkg = str(raw.get("package") or "").strip()
            if not pkg:
                continue
            try:
                amillis = int(raw.get("millis") or 0)
            except (TypeError, ValueError):
                amillis = 0
            alast = raw.get("last_use")
            try:
                alast_i = int(alast) if alast is not None else None
            except (TypeError, ValueError):
                alast_i = None
            prev = by_pkg.get(pkg)
            if prev is None:
                by_pkg[pkg] = {"package": pkg, "millis": max(0, amillis), "last_use": alast_i}
            else:
                prev["millis"] = max(int(prev.get("millis") or 0), max(0, amillis))
                prev_last_app = prev.get("last_use")
                if alast_i is not None and (prev_last_app is None or alast_i > prev_last_app):
                    prev["last_use"] = alast_i
        merged["apps"] = sorted(by_pkg.values(), key=lambda a: int(a.get("millis") or 0), reverse=True)
    return merged


def _combine_devices(day: str, readings: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """A person's day across every device they used: screen time, sessions
    and per-app time add up, the day starts at the earliest first use and ends
    at the latest last use. A report that did not name its device (an app
    from before devices were told apart) only counts when no device did, since
    it is most likely one of them counted again."""
    named = {d: r for d, r in readings.items() if d != USAGE_UNKNOWN_DEVICE}
    readings = named or readings
    firsts = [int(v) for r in readings.values() if (v := _usage_num(r.get("first_use"))) is not None]
    lasts = [int(v) for r in readings.values() if (v := _usage_num(r.get("last_use"))) is not None]
    by_pkg: dict[str, dict[str, Any]] = {}
    for reading in readings.values():
        for app in reading.get("apps") or []:
            if not isinstance(app, dict) or not app.get("package"):
                continue
            row = by_pkg.setdefault(str(app["package"]), {"package": str(app["package"]), "millis": 0, "last_use": None})
            row["millis"] += int(app.get("millis") or 0)
            alast = _usage_num(app.get("last_use"))
            if alast is not None and (row["last_use"] is None or alast > row["last_use"]):
                row["last_use"] = int(alast)
    newest = max(readings.values(), key=lambda r: str(r.get("updated_at") or ""), default={})
    return {
        "day": day,
        "millis": sum(int(_usage_num(r.get("millis")) or 0) for r in readings.values()),
        "first_use": min(firsts) if firsts else None,
        "last_use": max(lasts) if lasts else None,
        "sessions": sum(int(_usage_num(r.get("sessions")) or 0) for r in readings.values()),
        "source": str(newest.get("source") or "phone"),
        "updated_at": str(newest.get("updated_at") or utcnow_iso()),
        "devices": len(readings),
        "apps": sorted(by_pkg.values(), key=lambda a: int(a.get("millis") or 0), reverse=True),
    }


async def merge_usage(rc, user: str, entry: dict[str, Any]) -> dict[str, Any]:
    """Merge one device's day of usage into the person's history.

    Each device keeps its own reading (``USAGE_DEVICE_PREFIX``), so a phone and
    a tablet no longer overwrite each other; the person's day
    (``USAGE_PREFIX``, what every reader uses) is rebuilt from all of them.
    """
    day = str(entry.get("day") or "").strip()
    device = str(entry.get("device") or "").strip() or USAGE_UNKNOWN_DEVICE
    dev_key = f"{USAGE_DEVICE_PREFIX}{user}"
    field = f"{day}|{device}"
    reading = _merge_reading(_usage_load(await rc.hget(dev_key, field)), entry, day)
    await rc.hset(dev_key, field, json.dumps(reading))

    all_readings = await rc.hgetall(dev_key)
    readings = {
        f.split("|", 1)[1]: _usage_load(v)
        for f, v in all_readings.items()
        if f.startswith(f"{day}|")
    }
    combined = _combine_devices(day, readings)
    key = f"{USAGE_PREFIX}{user}"
    await rc.hset(key, day, json.dumps(combined))

    if await rc.hlen(key) > USAGE_MAX_DAYS:
        stale = sorted((await rc.hgetall(key)).keys())
        for old_day in stale[: len(stale) - USAGE_MAX_DAYS]:
            await rc.hdel(key, old_day)
    kept = set((await rc.hgetall(key)).keys())
    for f in all_readings:
        if f.split("|", 1)[0] not in kept:
            await rc.hdel(dev_key, f)
    return combined


def _intervals(raw: Any) -> list[list[int]]:
    out: list[list[int]] = []
    for pair in raw if isinstance(raw, list) else []:
        try:
            start, end = int(pair[0]), int(pair[1])
        except (TypeError, ValueError, IndexError):
            continue
        if end >= start >= 0:
            out.append([start, end])
    return out


async def merge_night(rc, device: str, night: str, intervals: list[Any], user: str) -> dict[str, Any]:
    """Merge one device's overnight screen-on stretches into that night.

    Re-reports through the morning only add stretches, never drop one, so a
    later short reading cannot shrink what was seen.
    """
    key = f"{NIGHT_PREFIX}{device}"
    raw = await rc.hget(key, night)
    try:
        existing = json.loads(raw) if raw else {}
    except (TypeError, ValueError):
        existing = {}
    seen = {tuple(pair) for pair in _intervals(existing.get("intervals"))}
    seen.update(tuple(pair) for pair in _intervals(intervals))
    merged = {
        "night": night,
        "device": device,
        "user": user,
        "intervals": [list(pair) for pair in sorted(seen)][-NIGHT_MAX_INTERVALS:],
        "updated_at": utcnow_iso(),
    }
    await rc.hset(key, night, json.dumps(merged))
    if await rc.hlen(key) > NIGHT_MAX:
        stale = sorted((await rc.hgetall(key)).keys())
        for old in stale[: len(stale) - NIGHT_MAX]:
            await rc.hdel(key, old)
    return merged


async def get_nights(rc, devices: list[str], night: str) -> list[dict[str, Any]]:
    """The stored night for each device that reported one."""
    out: list[dict[str, Any]] = []
    for device in devices:
        raw = await rc.hget(f"{NIGHT_PREFIX}{device}", night)
        try:
            parsed = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, dict):
            out.append(parsed)
    return out


async def add_concerns(rc, user: str, concerns: list[dict[str, Any]]) -> None:
    key = f"{CONCERNS_PREFIX}{user}"
    for concern in concerns:
        await rc.rpush(key, json.dumps(concern))
    await rc.ltrim(key, -CONCERNS_MAX, -1)


#: A parent's or administrator's verdict per concern id, one hash per child.
#: Kept apart from the concern list, which is appended to and trimmed from the
#: front: rewriting a list item by its position raced with that (a new concern
#: shifts every position once the list is full) and could overwrite another
#: concern. HSET on the concern's own id is atomic.
CONCERN_REVIEWS_PREFIX = "tel:concern-reviews:"


def _legacy_concern_id(raw: str) -> str:
    """A stable id for a concern stored before concerns carried one, so it can
    be reviewed and cleared like any other. The stored text never changes, so
    neither does the id."""
    return "legacy-" + hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


async def _concern_rows(rc, user: str) -> list[tuple[str, dict[str, Any]]]:
    """(stored text, concern) for every readable concern, oldest first."""
    out: list[tuple[str, dict[str, Any]]] = []
    for raw in await rc.lrange(f"{CONCERNS_PREFIX}{user}", 0, -1):
        try:
            item = json.loads(raw)
        except (TypeError, ValueError):
            continue
        if isinstance(item, dict):
            if not item.get("id"):
                item["id"] = _legacy_concern_id(raw)
            out.append((raw, item))
    return out


async def clear_concerns(rc, user: str, concern_ids: list[str]) -> list[str]:
    """Remove these concerns with their reviews and any kept image.

    Each one is removed by its exact stored text (LREM), never by position, so
    a concern recorded meanwhile cannot be removed in its place. Returns the
    ids that were found and cleared.
    """
    wanted = {str(i) for i in concern_ids if i}
    cleared: list[str] = []
    key = f"{CONCERNS_PREFIX}{user}"
    for raw, item in await _concern_rows(rc, user):
        concern_id = str(item["id"])
        if concern_id not in wanted:
            continue
        await rc.lrem(key, 1, raw)
        await rc.hdel(f"{CONCERN_REVIEWS_PREFIX}{user}", concern_id)
        await rc.delete(f"{CONCERN_IMAGE_PREFIX}{user}:{concern_id}")
        cleared.append(concern_id)
    return cleared


async def list_concerns(rc, user: str) -> list[dict[str, Any]]:
    out = [item for _, item in await _concern_rows(rc, user)]
    reviews = await rc.hgetall(f"{CONCERN_REVIEWS_PREFIX}{user}")
    if reviews:
        for item in out:
            raw_review = reviews.get(str(item.get("id") or ""))
            if raw_review:
                try:
                    item["human_review"] = json.loads(raw_review)
                except (TypeError, ValueError):
                    log.warning("unreadable review for concern %s of %s", item.get("id"), user)
    return out


def _clean_image_b64(value: str) -> str:
    """Strip a data URI and whitespace, restore standard alphabet and padding."""
    cleaned = (value or "").strip()
    if cleaned.startswith("data:"):
        _, _, cleaned = cleaned.partition(",")
    cleaned = "".join(cleaned.split())
    cleaned = cleaned.replace("-", "+").replace("_", "/")
    cleaned += "=" * ((-len(cleaned)) % 4)
    return cleaned


def image_type(data: bytes) -> tuple[str, str] | None:
    """(extension, media type) for a supported image, or None."""
    if data.startswith(b"\xff\xd8\xff"):
        return ("jpg", "image/jpeg")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ("png", "image/png")
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ("webp", "image/webp")
    return None


async def save_concern_image(rc, user: str, concern_id: str, image_b64: str) -> bool:
    """Keep the encoded image, encrypted, for a later parent/admin export.

    No decoded image is ever written to disk or exposed in the concern list.
    """
    cleaned = _clean_image_b64(image_b64)
    try:
        data = base64.b64decode(cleaned, validate=True)
    except (binascii.Error, ValueError):
        return False
    if not data or len(data) > CONCERN_IMAGE_MAX_BYTES or image_type(data) is None:
        return False
    try:
        token = encrypt(cleaned)
    except Exception as exc:
        log.warning("concern image for %s not kept: encryption failed (%s)", user, exc)
        return False
    if not token:
        log.warning("concern image for %s not kept: encryption returned nothing", user)
        return False
    await rc.set(
        f"{CONCERN_IMAGE_PREFIX}{user}:{concern_id}",
        token,
        ex=CONCERN_IMAGE_TTL_SECONDS,
    )
    look = await asyncio.to_thread(picture_match.look_of, cleaned)
    if look:
        await rc.set(f"{CONCERN_LOOK_PREFIX}{user}:{concern_id}", encrypt(look), ex=CONCERN_LOOK_TTL_SECONDS)
    return True


async def _concern_look(rc, user: str, concern_id: str) -> str | None:
    token = await rc.get(f"{CONCERN_LOOK_PREFIX}{user}:{concern_id}")
    if token:
        return decrypt(token)
    image = await get_concern_image(rc, user, concern_id)  # flagged before looks were kept
    return await asyncio.to_thread(picture_match.look_of, image) if image else None


async def _false_alarms(rc) -> list[tuple[str, dict[str, Any], str]]:
    """(id, entry, look) of every picture a parent called a false alarm."""
    out = []
    for field, raw in (await rc.hgetall(FALSE_ALARMS_KEY) or {}).items():
        try:
            entry = json.loads(raw)
            look = decrypt(entry["look"])
        except Exception as exc:
            log.warning("unreadable false alarm entry skipped: %s", exc)
            continue
        if look:
            out.append((field, entry, look))
    return out


async def known_false_alarm(rc, user: str, parents: list[str], image_b64: str) -> bool:
    """Whether a parent of this child already said that this picture (or video) is a false alarm.

    It holds for the child it was said about and for every other child of the parent who said it.
    """
    entries = await _false_alarms(rc)
    mine = {str(p).casefold() for p in parents}
    entries = [e for e in entries if e[1].get("user") == user or str(e[1].get("by") or "").casefold() in mine]
    if not entries:
        return False
    look = await asyncio.to_thread(picture_match.look_of, image_b64)
    return bool(look) and any(picture_match.same_picture(look, known) for _, _, known in entries)


async def _remember_verdict(rc, user: str, concern: dict[str, Any], review: dict[str, Any]) -> None:
    """A false alarm is remembered by how it looks; the same picture still waiting for a verdict gets
    this one. A confirmed picture is forgotten as a false alarm again."""
    if concern.get("feature") != "media":
        return
    concern_id = str(concern["id"])
    look = await _concern_look(rc, user, concern_id)
    if not look:
        return
    if review["verdict"] != "dismissed":
        for field, _, known in await _false_alarms(rc):
            if picture_match.same_picture(look, known):
                await rc.hdel(FALSE_ALARMS_KEY, field)
        return
    entry = {"user": user, "by": review["by"], "at": review["at"], "look": encrypt(look)}
    await rc.hset(FALSE_ALARMS_KEY, f"{user}:{concern_id}", json.dumps(entry))
    for other in await list_concerns(rc, user):
        if other.get("feature") != "media" or other.get("human_review") or str(other["id"]) == concern_id:
            continue
        seen = await _concern_look(rc, user, str(other["id"]))
        if seen and picture_match.same_picture(look, seen):
            await rc.hset(f"{CONCERN_REVIEWS_PREFIX}{user}", str(other["id"]), json.dumps(review))


async def learn_false_alarms(rc) -> int:
    """Remember the false alarms marked before Guardian could recognise a picture again (at start)."""
    known, learned = set(await rc.hkeys(FALSE_ALARMS_KEY) or ()), 0
    async for key in rc.scan_iter(match=f"{CONCERN_REVIEWS_PREFIX}*"):
        user = str(key)[len(CONCERN_REVIEWS_PREFIX):]
        for concern in await list_concerns(rc, user):
            review = concern.get("human_review") or {}
            if review.get("verdict") == "dismissed" and f"{user}:{concern['id']}" not in known:
                await _remember_verdict(rc, user, concern, review)
                learned += 1
    return learned


async def get_concern_image(rc, user: str, concern_id: str) -> str | None:
    """The original base64 payload, decrypted, or None when expired/absent."""
    token = await rc.get(f"{CONCERN_IMAGE_PREFIX}{user}:{concern_id}")
    if not token:
        return None
    return decrypt(token)


async def review_concern(
    rc,
    user: str,
    concern_id: str,
    verdict: str,
    by: str,
    note: str = "",
) -> dict[str, Any] | None:
    """Record a parent's or administrator's human review on one concern.

    The verdict goes into the per-child reviews hash under the concern's id
    (see CONCERN_REVIEWS_PREFIX), never back into the concern list.
    """
    concern = next((c for c in await list_concerns(rc, user) if str(c.get("id") or "") == concern_id), None)
    if concern is None:
        return None
    review = {
        "verdict": verdict,
        "by": by,
        "at": utcnow_iso(),
        "note": str(note or "").strip()[:500],
    }
    await rc.hset(f"{CONCERN_REVIEWS_PREFIX}{user}", concern_id, json.dumps(review))
    concern["human_review"] = review
    await _remember_verdict(rc, user, concern, review)
    return concern


async def get_saved_recap(rc, user: str, week: str) -> dict[str, Any] | None:
    """The recap kept on the Sunday it was sent, or None."""
    raw = await rc.hget(f"{RECAP_PREFIX}{user}", week)
    try:
        parsed = json.loads(raw) if raw else None
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


async def saved_recap_weeks(rc, user: str) -> list[str]:
    """The weeks (Monday, ISO) with a kept recap, newest first."""
    return sorted(await rc.hkeys(f"{RECAP_PREFIX}{user}"), reverse=True)


async def save_recap(rc, user: str, week: str, recap: dict[str, Any]) -> None:
    key = f"{RECAP_PREFIX}{user}"
    await rc.hset(key, week, json.dumps(recap))
    if await rc.hlen(key) > RECAP_MAX_WEEKS:
        stale = sorted((await rc.hgetall(key)).keys())
        for old in stale[: len(stale) - RECAP_MAX_WEEKS]:
            await rc.hdel(key, old)


async def get_usage(rc, user: str, days: int = 7) -> list[dict[str, Any]]:
    """The person's recent days of usage, newest day first."""
    raw = await rc.hgetall(f"{USAGE_PREFIX}{user}")
    out: list[dict[str, Any]] = []
    for value in raw.values():
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            continue
        if isinstance(parsed, dict) and parsed.get("day"):
            out.append(parsed)
    out.sort(key=lambda item: str(item.get("day")), reverse=True)
    return out[:days]


def internal_headers() -> dict[str, str]:
    return {"X-Internal-Secret": INTERNAL_SECRET}


# --- MailCow overview history ----------------------------------------------

async def save_mailcow_snapshot(rc, snapshot: dict[str, Any]) -> None:
    """Record one hourly snapshot of MailCow overview numbers.

    ``snapshot`` holds numbers only (mailboxes used, queue, quarantine, disk),
    never mail content, addresses or secrets. Kept for 90 days.
    """
    now = _time.time()
    score = now
    cutoff = now - MAILCOW_TTL_SECONDS
    await rc.zadd(MAILCOW_PREFIX, {json.dumps(snapshot, sort_keys=True): score})
    await rc.zremrangebyscore(MAILCOW_PREFIX, 0, cutoff)
    await rc.expire(MAILCOW_PREFIX, MAILCOW_TTL_SECONDS)


async def get_mailcow_history(rc, period_days: int) -> list[dict[str, Any]]:
    """MailCow snapshots from the last ``period_days`` days, oldest first.

    Thinned to at most ``MAILCOW_MAX_POINTS`` points so the chart stays fast.
    """
    since = _time.time() - period_days * 86400
    raw = await rc.zrangebyscore(MAILCOW_PREFIX, since, "+inf")
    out: list[dict[str, Any]] = []
    for value in raw:
        try:
            out.append(json.loads(value))
        except (TypeError, ValueError):
            continue
    out.sort(key=lambda item: item.get("at", ""))
    if len(out) > MAILCOW_MAX_POINTS:
        step = len(out) / MAILCOW_MAX_POINTS
        thinned = [out[int(i * step)] for i in range(MAILCOW_MAX_POINTS - 1)]
        thinned.append(out[-1])
        out = thinned
    return out


__all__ = [
    "GEO_SVC",
    "IDENTITY_SVC",
    "INTERNAL_SECRET",
    "_client",
    "acquire_lock",
    "append_event",
    "delete_job",
    "dequeue_due",
    "enqueue",
    "get_job",
    "get_mailcow_history",
    "get_report",
    "internal_headers",
    "is_excluded",
    "journal_event",
    "latest_report",
    "list_events",
    "list_jobs",
    "list_notifications",
    "list_reports",
    "make_job",
    "purge_journal",
    "push_notification",
    "release_lock",
    "save_job",
    "save_mailcow_snapshot",
    "save_report",
    "utcnow_iso",
]
