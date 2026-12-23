"""Recurring allowance rules for the stars economy.

A rule grants a fixed number of stars to a user on a schedule (weekly or
monthly). Rules live in Redis alongside the stars ledger; applying them writes
ledger entries through the same balance/ledger keys as manual grants so the
ledger stays the single source of truth.

Idempotency: each rule records the last applied period key, and apply uses a
per-(rule, period) Redis SET NX marker so the same period cannot be granted
twice even under concurrent callers.
"""
from __future__ import annotations

import contextlib
import json
import logging
import time
import uuid
from datetime import date
from typing import Any

log = logging.getLogger("geo.allowances")

RULES_INDEX_KEY = "geo:allowance_rules"
RULE_KEY_PREFIX = "geo:allowance_rule:"
APPLIED_KEY_PREFIX = "geo:allowance_applied:"  # + {rule_id}:{period}

FREQUENCIES = ("weekly", "monthly")
MAX_NOTE_LEN = 200
MAX_STARS = 100


def _rule_key(rule_id: str) -> str:
    return f"{RULE_KEY_PREFIX}{rule_id}"


def _applied_key(rule_id: str, period: str) -> str:
    return f"{APPLIED_KEY_PREFIX}{rule_id}:{period}"


def period_key(rule: dict[str, Any], today: date) -> str:
    """The idempotency period for ``rule`` on/around ``today``."""
    freq = str(rule.get("frequency") or "")
    if freq == "weekly":
        iso = today.isocalendar()
        return f"{iso.year}-W{iso.week:02d}"
    # monthly
    return f"{today.year:04d}-{today.month:02d}"


def is_due(rule: dict[str, Any], today: date) -> bool:
    """True when ``rule`` should fire on ``today`` (ignoring last_applied)."""
    if not rule.get("enabled", True):
        return False
    freq = str(rule.get("frequency") or "")
    if freq == "weekly":
        try:
            dow = int(rule.get("day_of_week"))
        except (TypeError, ValueError):
            return False
        return today.weekday() == dow
    if freq == "monthly":
        try:
            dom = int(rule.get("day_of_month"))
        except (TypeError, ValueError):
            return False
        return today.day == dom
    return False


def clean_user_id(value: Any) -> str:
    return str(value or "").split(".")[-1].lower().strip()


def normalize_rule(payload: dict[str, Any], *, existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate and normalize a rule payload.

    When ``existing`` is given this is a partial update; unset fields keep their
    existing values. Raises ValueError on invalid input.
    """
    base = dict(existing or {})

    user_id = clean_user_id(payload.get("user_id", base.get("user_id")))
    if not user_id:
        raise ValueError("user_id is required")

    raw_stars = payload.get("stars", base.get("stars"))
    try:
        stars = int(raw_stars)
    except (TypeError, ValueError):
        raise ValueError("stars must be a whole number") from None
    if stars <= 0 or stars > MAX_STARS:
        raise ValueError(f"stars must be between 1 and {MAX_STARS}")

    frequency = str(payload.get("frequency", base.get("frequency") or "")).strip().lower()
    if frequency not in FREQUENCIES:
        raise ValueError(f"frequency must be one of: {', '.join(FREQUENCIES)}")

    note = str(payload.get("note", base.get("note", "Allowance"))).strip()[:MAX_NOTE_LEN]
    if not note:
        note = "Allowance"

    enabled_raw = payload.get("enabled", base.get("enabled", True))
    if isinstance(enabled_raw, bool):
        enabled = enabled_raw
    elif isinstance(enabled_raw, str):
        enabled = enabled_raw.strip().lower() in ("1", "true", "yes", "on")
    else:
        enabled = bool(enabled_raw)

    rule: dict[str, Any] = {
        "id": str(base.get("id") or uuid.uuid4().hex[:12]),
        "user_id": user_id,
        "stars": stars,
        "frequency": frequency,
        "note": note,
        "enabled": enabled,
        "created_at": float(base.get("created_at") or time.time()),
        "updated_at": time.time(),
        "last_applied_period": base.get("last_applied_period"),
        "last_applied_at": base.get("last_applied_at"),
    }

    if frequency == "weekly":
        raw_dow = payload.get("day_of_week", base.get("day_of_week"))
        try:
            dow = int(raw_dow)
        except (TypeError, ValueError):
            raise ValueError("day_of_week is required for weekly allowances (0=Monday .. 6=Sunday)") from None
        if dow < 0 or dow > 6:
            raise ValueError("day_of_week must be between 0 (Monday) and 6 (Sunday)")
        rule["day_of_week"] = dow
        rule["day_of_month"] = None
    else:
        raw_dom = payload.get("day_of_month", base.get("day_of_month"))
        try:
            dom = int(raw_dom)
        except (TypeError, ValueError):
            raise ValueError("day_of_month is required for monthly allowances (1-28)") from None
        if dom < 1 or dom > 28:
            raise ValueError("day_of_month must be between 1 and 28")
        rule["day_of_month"] = dom
        rule["day_of_week"] = None

    return rule


def rule_to_response(rule: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    """A JSON-safe rule dict with a computed next-due hint."""
    out = dict(rule)
    # Normalize numeric types that may have round-tripped through JSON.
    for key in ("stars", "day_of_week", "day_of_month"):
        if key in out and out[key] is not None:
            with contextlib.suppress(TypeError, ValueError):
                out[key] = int(out[key])
    if today is not None:
        out["due_today"] = is_due(out, today) and out.get("last_applied_period") != period_key(out, today)
    return out


async def load_rule(r, rule_id: str) -> dict[str, Any] | None:
    raw = await r.get(_rule_key(rule_id))
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        log.warning("[allowances] unreadable rule %s", rule_id)
        return None


async def save_rule(r, rule: dict[str, Any]) -> None:
    await r.set(_rule_key(rule["id"]), json.dumps(rule))
    await r.sadd(RULES_INDEX_KEY, rule["id"])


async def delete_rule(r, rule_id: str) -> bool:
    removed = await r.delete(_rule_key(rule_id))
    await r.srem(RULES_INDEX_KEY, rule_id)
    return bool(removed)


async def list_rules(r, *, user_id: str | None = None) -> list[dict[str, Any]]:
    ids = await r.smembers(RULES_INDEX_KEY) or []
    rules: list[dict[str, Any]] = []
    for rid in sorted(ids):
        rule = await load_rule(r, rid)
        if not rule:
            # stale index entry
            await r.srem(RULES_INDEX_KEY, rid)
            continue
        if user_id and clean_user_id(rule.get("user_id")) != user_id:
            continue
        rules.append(rule)
    rules.sort(key=lambda x: (str(x.get("user_id") or ""), str(x.get("created_at") or "")))
    return rules


async def apply_due_rules(
    r,
    *,
    today: date,
    user_id: str | None = None,
    grant_fn,
) -> list[dict[str, Any]]:
    """Apply all due allowance rules.

    ``grant_fn`` is an async callable ``(r, user_id, stars, reason, note, granted_by)``
    that records the ledger entry and returns the entry dict. It is called only
    after the per-period idempotency marker is claimed.
    """
    rules = await list_rules(r, user_id=user_id)
    applied: list[dict[str, Any]] = []
    for rule in rules:
        if not is_due(rule, today):
            continue
        pkey = period_key(rule, today)
        if str(rule.get("last_applied_period") or "") == pkey:
            continue
        marker = _applied_key(rule["id"], pkey)
        # Claim the period. NX prevents double-apply across concurrent calls.
        claimed = await r.set(marker, str(time.time()), nx=True)
        if not claimed:
            # Another caller already applied (or is applying) this period.
            # Refresh local view: if rule not marked, mark it.
            fresh = await load_rule(r, rule["id"])
            if fresh and str(fresh.get("last_applied_period") or "") != pkey:
                fresh["last_applied_period"] = pkey
                fresh["last_applied_at"] = time.time()
                fresh["updated_at"] = time.time()
                await save_rule(r, fresh)
            continue
        # Record the ledger entry (source of truth) before marking the rule.
        entry = await grant_fn(
            r,
            clean_user_id(rule["user_id"]),
            int(rule["stars"]),
            "allowance",
            str(rule.get("note") or "Allowance"),
            f"allowance:{rule['id']}",
        )
        rule["last_applied_period"] = pkey
        rule["last_applied_at"] = time.time()
        rule["updated_at"] = time.time()
        await save_rule(r, rule)
        applied.append({
            "rule_id": rule["id"],
            "user_id": clean_user_id(rule["user_id"]),
            "stars": int(rule["stars"]),
            "period": pkey,
            "ledger": entry,
        })
        log.info("[allowances] applied rule %s for %s period=%s stars=%s", rule["id"], rule["user_id"], pkey, rule["stars"])
    return applied
