"""Durable, bounded retry outbox for failed or offline announcement targets.

When an announcement cannot play on a target (the speaker is offline or the
play failed), the target is recorded here with a retry time. It is retried
once after a configurable backoff; if it is still unreachable afterwards, a
concise "these rooms missed the announcement" digest is emitted to the
parents (respecting quiet hours unless the announcement is an emergency).

Delivered targets are recorded so an acknowledged target is never announced
twice (idempotency).

The outbox lives in Redis (``announce:outbox:*`` and ``announce:delivered:*``).
All Redis access is injected through the ``redis`` parameter so the module is
testable without a live Redis; production passes a real client. When Redis is
unavailable the outbox degrades gracefully: announcements still work, they are
just not retried.
"""
from __future__ import annotations

import json
import logging
import time
import uuid
from contextlib import suppress
from typing import Any

log = logging.getLogger("execution.announce_outbox")

OUTBOX_PREFIX = "announce:outbox:"
DELIVERED_PREFIX = "announce:delivered:"

#: Default backoff between the first failed attempt and the single retry, in
#: seconds. Overridden by the ``announce_retry_backoff_s`` Identity setting.
DEFAULT_BACKOFF_S = 300


def new_id() -> str:
    return uuid.uuid4().hex


def _now() -> float:
    return time.time()


async def record_missed(redis: Any, announce_id: str, targets: list[dict[str, Any]],
                        backoff_s: int, emergency_bypass: bool = False) -> None:
    """Record targets that missed this announcement for one later retry.

    ``targets`` is a list of ``{"entity_id", "label", "why"}``. Re-recording
    the same announce_id replaces the previous entry (an announcement is
    retried at most once).
    """
    entry = {
        "id": announce_id,
        "targets": targets,
        "retry_at": _now() + backoff_s,
        "attempts": 0,
        "emergency_bypass": bool(emergency_bypass),
        "digest_sent": False,
    }
    try:
        await redis.set(OUTBOX_PREFIX + announce_id, json.dumps(entry))
    except Exception as e:
        log.info(f"[announce_outbox] could not record missed targets: {e}")


async def is_delivered(redis: Any, announce_id: str, entity_id: str) -> bool:
    """True when this target has already been acknowledged as delivered."""
    try:
        return bool(await redis.sismember(DELIVERED_PREFIX + announce_id, entity_id))
    except Exception as e:
        log.info(f"[announce_outbox] delivered check failed: {e}")
        return False


async def mark_delivered(redis: Any, announce_id: str, entity_id: str) -> None:
    """Record that a target received the announcement (idempotency guard)."""
    try:
        await redis.sadd(DELIVERED_PREFIX + announce_id, entity_id)
    except Exception as e:
        log.info(f"[announce_outbox] could not mark delivered: {e}")


async def due_entries(redis: Any) -> list[tuple[str, dict[str, Any]]]:
    """Outbox entries whose retry time has passed and that are not yet retried."""
    now = _now()
    due: list[tuple[str, dict[str, Any]]] = []
    try:
        keys = [k async for k in redis.scan_iter(match=OUTBOX_PREFIX + "*")]
    except Exception as e:
        log.info(f"[announce_outbox] scan failed: {e}")
        return due
    for key in keys:
        announce_id = key[len(OUTBOX_PREFIX):]
        raw = await redis.get(key)
        if not raw:
            continue
        try:
            entry = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        if entry.get("attempts", 0) >= 1:
            continue  # bounded: retry once only
        if entry.get("retry_at", 0) <= now:
            due.append((announce_id, entry))
    return due


async def process_outbox(
    redis: Any,
    *,
    retry_one: Any,   # retry_one(announce_id, target) -> bool (True when delivered now)
    deliver_digest: Any,  # deliver_digest(announce_id, missed, emergency_bypass) -> None
) -> dict[str, Any]:
    """Process every due outbox entry: retry each missed target once.

    Targets already marked delivered are skipped (idempotency). A target that
    is still unreachable after the retry is reported in ``missed``; the caller
    delivers the parent digest for those. Returns a summary dict.
    """
    retried = 0
    delivered_now = 0
    all_still_missed: list[dict[str, Any]] = []
    for announce_id, entry in await due_entries(redis):
        emergency_bypass = bool(entry.get("emergency_bypass"))
        targets = entry.get("targets") or []
        entry["attempts"] = 1
        with suppress(Exception):
            await redis.set(OUTBOX_PREFIX + announce_id, json.dumps(entry))
        entry_missed: list[dict[str, Any]] = []
        for target in targets:
            eid = str(target.get("entity_id") or "")
            if not eid:
                continue
            retried += 1
            if await is_delivered(redis, announce_id, eid):
                continue  # idempotent: already delivered, never announce twice
            try:
                ok = await retry_one(announce_id, target)
            except Exception as e:
                log.info(f"[announce_outbox] retry of {eid} raised: {e}")
                ok = False
            if ok:
                await mark_delivered(redis, announce_id, eid)
                delivered_now += 1
            else:
                entry_missed.append(target)
        if entry_missed and not await _digest_sent(redis, announce_id):
            try:
                await deliver_digest(announce_id, entry_missed, emergency_bypass)
            except Exception as e:
                log.info(f"[announce_outbox] missed-rooms digest failed: {e}")
            with suppress(Exception):
                await _mark_digest_sent(redis, announce_id)
        all_still_missed.extend(entry_missed)
    return {"retried": retried, "delivered_now": delivered_now,
            "still_missed": [t.get("label") or t.get("entity_id") for t in all_still_missed]}


async def _digest_sent(redis: Any, announce_id: str) -> bool:
    try:
        return bool(await redis.sismember(DELIVERED_PREFIX + announce_id + ":digest", "1"))
    except Exception:
        return False


async def _mark_digest_sent(redis: Any, announce_id: str) -> None:
    with suppress(Exception):
        await redis.sadd(DELIVERED_PREFIX + announce_id + ":digest", "1")
