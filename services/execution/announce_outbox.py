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

import inspect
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
#: How long outbox/delivered keys live in Redis. Bounds orphaned keys.
OUTBOX_TTL_S = 86400


def new_id() -> str:
    return uuid.uuid4().hex


def _now() -> float:
    return time.time()


def _backoff_s(entry: dict[str, Any]) -> int:
    try:
        val = int(entry.get("backoff_s") or DEFAULT_BACKOFF_S)
    except (TypeError, ValueError):
        val = DEFAULT_BACKOFF_S
    return max(1, val)


async def _set_with_ttl(redis: Any, key: str, value: str, ttl_s: int = OUTBOX_TTL_S) -> None:
    try:
        await redis.set(key, value, ex=ttl_s)
    except TypeError:
        # Older/test doubles may not accept ex=; fall back to plain set.
        await redis.set(key, value)
        with suppress(Exception):
            await redis.expire(key, ttl_s)


async def _expire(redis: Any, key: str, ttl_s: int = OUTBOX_TTL_S) -> None:
    with suppress(Exception):
        await redis.expire(key, ttl_s)


def _next_attempt(entry: dict[str, Any]) -> float:
    # Prefer explicit next_attempt (set on deferral/digest failure), then retry_at.
    for key in ("next_attempt", "retry_at"):
        val = entry.get(key)
        if val is None:
            continue
        try:
            return float(val)
        except (TypeError, ValueError):
            continue
    return 0.0


def _expires_at(entry: dict[str, Any]) -> float:
    try:
        val = float(entry.get("expires_at") or 0)
    except (TypeError, ValueError):
        val = 0.0
    if val > 0:
        return val
    # Legacy entries without expires_at: bound them relative to their scheduled
    # attempt time rather than extending forever.
    base = _next_attempt(entry) or _now()
    return float(base) + OUTBOX_TTL_S


def _remaining_ttl_s(entry: dict[str, Any], *, now: float | None = None) -> int:
    now = _now() if now is None else now
    return int(_expires_at(entry) - now)


async def _save_entry(redis: Any, key: str, entry: dict[str, Any]) -> bool:
    """Persist an outbox entry with bounded remaining TTL.

    Returns False (and deletes the key) when the entry has expired.
    """
    remaining = _remaining_ttl_s(entry)
    if remaining <= 0:
        with suppress(Exception):
            await redis.delete(key)
        return False
    await _set_with_ttl(redis, key, json.dumps(entry), ttl_s=max(1, remaining))
    return True


async def record_missed(redis: Any, announce_id: str, targets: list[dict[str, Any]],
                        backoff_s: int, emergency_bypass: bool = False,
                        payload: dict[str, Any] | None = None) -> None:
    """Record targets that missed this announcement for one later retry.

    ``targets`` is a list of ``{"entity_id", "label", "why"}``. ``payload`` is
    the original announcement payload so retries replay the original announcement,
    never a later unrelated one. Re-recording the same announce_id replaces the
    previous entry (an announcement is retried at most once).
    """
    now = _now()
    entry = {
        "id": announce_id,
        "targets": targets,
        "retry_at": now + backoff_s,
        "next_attempt": now + backoff_s,
        "backoff_s": int(backoff_s),
        "attempts": 0,
        "emergency_bypass": bool(emergency_bypass),
        "digest_sent": False,
        "expires_at": now + OUTBOX_TTL_S,
    }
    if payload is not None:
        entry["payload"] = payload
    try:
        await _set_with_ttl(redis, OUTBOX_PREFIX + announce_id, json.dumps(entry), ttl_s=OUTBOX_TTL_S)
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
        await _expire(redis, DELIVERED_PREFIX + announce_id)
    except Exception as e:
        log.info(f"[announce_outbox] could not mark delivered: {e}")


async def due_entries(redis: Any) -> list[tuple[str, dict[str, Any]]]:
    """Outbox entries whose retry time has passed and need work.

    Returns entries that either (a) have not been retried yet, or (b) were
    retried but the missed-rooms digest still needs to be delivered. Digest-only
    entries are returned so a transient digest failure does not lose the digest.
    """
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
        attempts = int(entry.get("attempts", 0))
        # Bounded: targets already retried once. Only eligible for a
        # digest-only retry when missed targets remain and digest not sent.
        if attempts >= 1 and (entry.get("digest_sent") or not _pending_digest_targets(entry)):
            continue
        # digest pending (attempts>=1) or first retry (attempts==0): allow through only when due
        if _next_attempt(entry) <= now:
            due.append((announce_id, entry))
    return due


def _pending_digest_targets(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """Targets that need a missed-rooms digest (already retried, still missed)."""
    missed = entry.get("missed")
    if isinstance(missed, list) and missed:
        return [t for t in missed if isinstance(t, dict)]
    # Backward compat: older entries stored failed targets in "targets" after retry.
    targets = entry.get("targets")
    if int(entry.get("attempts", 0)) >= 1 and isinstance(targets, list) and targets:
        return [t for t in targets if isinstance(t, dict)]
    return []


async def _call_retry_one(retry_one: Any, announce_id: str, target: dict[str, Any], entry: dict[str, Any]) -> bool:
    """Call retry_one with (announce_id, target, entry) when supported."""
    try:
        params = inspect.signature(retry_one).parameters
    except (TypeError, ValueError):
        params = {}
    if len(params) >= 3:
        return bool(await retry_one(announce_id, target, entry))
    return bool(await retry_one(announce_id, target))


class RetryDeferred(Exception):
    """Signal that a retry must be deferred (e.g. quiet hours) without consuming the attempt."""


async def process_outbox(
    redis: Any,
    *,
    retry_one: Any,   # retry_one(announce_id, target[, entry]) -> bool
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
        if _remaining_ttl_s(entry) <= 0:
            with suppress(Exception):
                await redis.delete(OUTBOX_PREFIX + announce_id)
            continue
        targets = [t for t in (entry.get("targets") or []) if isinstance(t, dict)]
        attempts = int(entry.get("attempts", 0))
        prior_missed = [t for t in (entry.get("missed") or []) if isinstance(t, dict)]
        payload = entry.get("payload") if isinstance(entry.get("payload"), dict) else {}
        # Legacy/invalid entries with no replayable payload: expire silently (no digest).
        if not str(payload.get("message") or "").strip():
            with suppress(Exception):
                await redis.delete(OUTBOX_PREFIX + announce_id)
            continue

        # Digest-only retry: targets were already retried once; do not retry them again.
        if attempts >= 1:
            digest_targets = _pending_digest_targets(entry)
            digest_ok = False
            digest_deferred = False
            if digest_targets and not entry.get("digest_sent") and not await _digest_sent(redis, announce_id):
                try:
                    await deliver_digest(announce_id, digest_targets, emergency_bypass)
                    digest_ok = True
                except RetryDeferred as e:
                    digest_deferred = True
                    log.info(f"[announce_outbox] missed-rooms digest deferred: {e}")
                except Exception as e:
                    log.info(f"[announce_outbox] missed-rooms digest failed: {e}")
            if digest_ok or entry.get("digest_sent") or await _digest_sent(redis, announce_id):
                if digest_ok:
                    await _mark_digest_sent(redis, announce_id)
                with suppress(Exception):
                    await redis.delete(OUTBOX_PREFIX + announce_id)
                # Digest delivered (or already sent): not "still missed".
            else:
                # Bump next_attempt so a transient digest failure / quiet-hours deferral
                # does not hot-loop every tick.
                entry["next_attempt"] = _now() + _backoff_s(entry)
                entry["retry_at"] = entry["next_attempt"]
                entry["digest_sent"] = False
                entry["missed"] = digest_targets
                entry["targets"] = []
                with suppress(Exception):
                    await _save_entry(redis, OUTBOX_PREFIX + announce_id, entry)
                # Only genuinely undelivered/failed targets; quiet-hours deferral is not a failure.
                if not digest_deferred:
                    all_still_missed.extend(digest_targets)
            continue

        # Normal retry pass (attempts == 0): retry each pending target once.
        entry_missed: list[dict[str, Any]] = list(prior_missed)
        deferred: list[dict[str, Any]] = []
        for target in targets:
            eid = str(target.get("entity_id") or "")
            if not eid:
                continue
            if await is_delivered(redis, announce_id, eid):
                continue  # idempotent: already delivered, never announce twice
            retried += 1
            try:
                ok = await _call_retry_one(retry_one, announce_id, target, entry)
            except RetryDeferred:
                # Deferred (e.g. quiet hours): keep for later, do not consume attempt.
                deferred.append(target)
                continue
            except Exception as e:
                log.info(f"[announce_outbox] retry of {eid} raised: {e}")
                ok = False
            if ok:
                await mark_delivered(redis, announce_id, eid)
                delivered_now += 1
            else:
                entry_missed.append(target)

        if deferred:
            # Some targets deferred (quiet hours). Do not consume the retry attempt
            # for deferred targets and do not emit a digest yet. Bump next_attempt
            # to avoid a busy-loop; keep only deferred targets as pending.
            entry["targets"] = deferred
            entry["missed"] = entry_missed
            entry["next_attempt"] = _now() + _backoff_s(entry)
            entry["retry_at"] = entry["next_attempt"]
            with suppress(Exception):
                await _save_entry(redis, OUTBOX_PREFIX + announce_id, entry)
            # Quiet-hours deferral is not a failure; only report genuinely failed ones.
            all_still_missed.extend(entry_missed)
            continue

        # No deferred targets: the retry pass is complete (bounded: one retry only).
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        entry["targets"] = []
        entry["missed"] = entry_missed
        digest_ok = False
        digest_deferred = False
        if entry_missed and not entry.get("digest_sent") and not await _digest_sent(redis, announce_id):
            try:
                await deliver_digest(announce_id, entry_missed, emergency_bypass)
                digest_ok = True
            except RetryDeferred as e:
                digest_deferred = True
                log.info(f"[announce_outbox] missed-rooms digest deferred: {e}")
            except Exception as e:
                log.info(f"[announce_outbox] missed-rooms digest failed: {e}")
            if digest_ok:
                await _mark_digest_sent(redis, announce_id)
        elif not entry_missed:
            digest_ok = True  # nothing to digest
        elif entry.get("digest_sent") or await _digest_sent(redis, announce_id):
            digest_ok = True

        try:
            if not entry_missed:
                # Fully delivered (or nothing to do): no need to keep the entry.
                with suppress(Exception):
                    await redis.delete(OUTBOX_PREFIX + announce_id)
            elif digest_ok:
                # Digest delivered; entry no longer needed.
                with suppress(Exception):
                    await redis.delete(OUTBOX_PREFIX + announce_id)
            else:
                # Digest pending (failed/deferred): keep entry for digest-only retry.
                entry["digest_sent"] = False
                entry["next_attempt"] = _now() + _backoff_s(entry)
                entry["retry_at"] = entry["next_attempt"]
                await _save_entry(redis, OUTBOX_PREFIX + announce_id, entry)
        except Exception:
            with suppress(Exception):
                entry["digest_sent"] = bool(entry.get("digest_sent")) or digest_ok
                if not digest_ok and entry_missed:
                    entry["next_attempt"] = _now() + _backoff_s(entry)
                    entry["retry_at"] = entry["next_attempt"]
                await _save_entry(redis, OUTBOX_PREFIX + announce_id, entry)
        # Only genuinely undelivered/failed targets that are still pending.
        # Exclude: digest just delivered (handled), or quiet-hours deferral.
        if entry_missed and not digest_ok and not digest_deferred:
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
        await _expire(redis, DELIVERED_PREFIX + announce_id + ":digest")
