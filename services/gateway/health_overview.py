"""One admin view of what is up and what is stuck (Admin > Audit & Health).

The pieces already existed in four places: the readiness board
(``/health/ready``, built from the control plane's monitored list), the
account/admin audit stream (the logging service's ``logs:audit``), the
announcement outbox (execution's ``announce:outbox:*`` keys, targets that
missed an announcement and await one retry) and the parked timers
(automation's ``timer:*`` keys marked ``failed`` once their dispatch budget
ran out), plus this gateway process's circuit breakers. This module combines
them into one read-only snapshot so an operator sees "what is up, what did
not get delivered, what is broken" without opening four pages.

Read-only by design: nothing here retries, resets or clears anything -- the
fixes live on the pages that own those resources. Every section degrades to
an entry in ``errors`` instead of failing the whole view.
"""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import aiohttp

from services.common.circuit_breaker import breaker_snapshots

log = logging.getLogger("gateway.health_overview")

#: Failed announcements and parked timers are capped so a flood of failures
#: cannot turn the admin view into an unbounded dump.
MAX_ITEMS = 50
#: Recent audit events fetched from the logging service for the same view.
AUDIT_LIMIT = 20

OUTBOX_PREFIX = "announce:outbox:"
TIMER_HISTORY_SUFFIX = ":history"


def _when(value: Any) -> str | None:
    """An epoch-seconds number or an ISO string -> a comparable ISO-8601 string.

    The outbox stores epoch floats (``next_attempt``, ``expires_at``); the
    automation timers store ISO strings (``failed_at``, ``expires_at``).
    Anything else (missing, garbled) is ``None`` rather than a guess.
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    try:
        return datetime.fromtimestamp(float(value), tz=UTC).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


def _labels(targets: Any) -> list[str]:
    """Human labels for outbox targets (``{"entity_id", "label", "why"}`` dicts)."""
    out: list[str] = []
    if isinstance(targets, list):
        for target in targets:
            if isinstance(target, dict):
                label = str(target.get("label") or target.get("entity_id") or "").strip()
                if label:
                    out.append(label)
    return out


def failed_announcements(redis: Any) -> list[dict[str, Any]]:
    """Outbox entries waiting for their one retry (or the missed-rooms digest).

    A read-only scan of ``announce:outbox:*``; each key holds the execution
    service's own JSON (``services/execution/announce_outbox.py``). Sorted by
    soonest next attempt, capped at ``MAX_ITEMS``.
    """
    items: list[dict[str, Any]] = []
    for key in redis.scan_iter(match=OUTBOX_PREFIX + "*"):
        raw = redis.get(key)
        if not raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
        items.append({
            "announce_id": str(entry.get("id") or str(key)[len(OUTBOX_PREFIX):]),
            "message": str(payload.get("message") or "")[:300],
            "user": str(payload.get("user") or "") or None,
            "room": payload.get("room") or None,
            "targets": _labels(entry.get("targets")),
            "missed": _labels(entry.get("missed")),
            "attempts": int(entry.get("attempts") or 0),
            "next_attempt": _when(entry.get("next_attempt") if entry.get("next_attempt") is not None
                                  else entry.get("retry_at")),
            "expires_at": _when(entry.get("expires_at")),
            "digest_sent": bool(entry.get("digest_sent")),
            "emergency_bypass": bool(entry.get("emergency_bypass")),
        })
    items.sort(key=lambda item: item["next_attempt"] or "")
    return items[:MAX_ITEMS]


def parked_timers(redis: Any) -> list[dict[str, Any]]:
    """Timers whose dispatch budget ran out and were parked by automation.

    Automation marks ``failed: true`` on a timer once its attempts are
    exhausted (or its target is invalid) and the key lingers for
    ``FAILED_TIMER_TTL_SECONDS``. The ``*:history`` keys are dispatch history,
    not timers. Sorted by most recent failure, capped at ``MAX_ITEMS``.
    """
    items: list[dict[str, Any]] = []
    for key in redis.scan_iter(match="timer:*"):
        if str(key).endswith(TIMER_HISTORY_SUFFIX):
            continue
        raw = redis.get(key)
        if not raw:
            continue
        try:
            timer = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(timer, dict) or not timer.get("failed"):
            continue
        items.append({
            "id": str(timer.get("id") or key),
            "title": str(timer.get("title") or "") or None,
            "user_id": str(timer.get("user_id") or "") or None,
            "recurrence": timer.get("recurrence") or None,
            "attempts": int(timer.get("attempts") or 0),
            "max_attempts": int(timer.get("max_attempts") or 0) or None,
            "last_status": timer.get("last_status") or None,
            "last_error": str(timer["last_error"])[:500] if timer.get("last_error") else None,
            "failed_at": _when(timer.get("failed_at")),
            "expires_at": _when(timer.get("expires_at")),
        })
    items.sort(key=lambda item: item["failed_at"] or "", reverse=True)
    return items[:MAX_ITEMS]


async def recent_audit(client: aiohttp.ClientSession, logging_url: str,
                       secret: str, limit: int = AUDIT_LIMIT) -> list[dict[str, Any]]:
    """The newest account/admin audit events from the logging service's audit stream.

    Raises on any failure (non-200, unreachable): the caller reports it in
    ``errors`` rather than showing an empty stream as if nothing happened.
    """
    async with client.get(
        f"{logging_url}/api/admin/logs",
        params={"limit": limit, "stream": "audit"},
        headers={"X-Internal-Secret": secret},
        timeout=aiohttp.ClientTimeout(total=10.0),
    ) as resp:
        if resp.status != 200:
            raise RuntimeError(f"logging service answered {resp.status}")
        data = await resp.json(content_type=None)
    return data if isinstance(data, list) else []


async def collect(*, readiness: dict[str, Any] | None, readiness_error: str | None,
                  client: aiohttp.ClientSession, logging_url: str, secret: str,
                  redis_getter: Callable[[], Any]) -> dict[str, Any]:
    """One snapshot: readiness + failed announcements + parked timers + breakers + audit.

    ``readiness`` is the ``/health/ready`` answer (or ``None`` with
    ``readiness_error`` when it could not be built). The Redis scans run in a
    thread: the gateway's Redis client is synchronous and this endpoint is
    polled by the admin page.
    """
    errors: dict[str, str] = {}
    announcements: list[dict[str, Any]] = []
    timers: list[dict[str, Any]] = []
    if readiness_error:
        errors["readiness"] = readiness_error
    try:
        redis = redis_getter()
        announcements, timers = await asyncio.gather(
            asyncio.to_thread(failed_announcements, redis),
            asyncio.to_thread(parked_timers, redis),
        )
    except Exception as e:
        log.info("[health_overview] redis sections unavailable: %s", e)
        errors["announcements"] = f"{type(e).__name__}: {e}"
        errors["parked_timers"] = f"{type(e).__name__}: {e}"

    audit_events: list[dict[str, Any]] = []
    try:
        audit_events = await recent_audit(client, logging_url, secret)
    except Exception as e:
        log.info("[health_overview] audit stream unavailable: %s", e)
        errors["audit"] = f"{type(e).__name__}: {e}"

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "readiness": readiness,
        "failed_announcements": announcements,
        "parked_timers": timers,
        "breakers": breaker_snapshots(),
        "audit_events": audit_events,
        "errors": errors,
    }
