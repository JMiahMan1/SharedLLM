"""Stealth models: free models a provider offers under a code name.

Some providers list a model before it is announced. Usually it is free for a
while under a code name, and the provider's own catalog entry says what it is:
the display name, the slug and the description often name the family, the size
and the state ("in stealth", "limited time", "free until ..."). Those models
are worth trying early, but only on development work, never on a household
feature that carries personal data.

This module is the bookkeeping for that, and it follows one rule: nothing is
guessed. Whether a catalog entry is a stealth model, whether it is free and
when that free period ends is read from the entry's own fields as the provider
published them. A verdict is one of

* ``"stealth"`` - the entry says it is a code-named / stealth model,
* ``"free"`` - a named model offered free (tracked too, it is still tried),
* ``"ordinary"`` - a settled model, not tracked,
* ``"unknown"`` - the entry gave nothing to decide on.

and a record never leaves ``"unknown"`` through inference: an ambiguous entry
stays unknown rather than being treated as a stealth model. Free access ends
at the timestamp the description states (in UTC, with the stated time zone
honoured); when the description states a limit but not a date, no end is
written and ``free_until_known`` stays false, so callers can tell "free
forever" from "free for now, date unknown". When the entry states no expiry
at all, the free period is open-ended (``free_until`` is None) and tracked as
such.

The records live in Redis (``stealth_models:model`` hash, one JSON document
per model) and hold what the brief asks for: first and last seen, every result
of a development use, when the model stops being free, and which model it
turned out to be. Routes in ``services/gateway/stealth_model_routes.py`` read
and drive it; nothing here is wired into a household feature path.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass  # noqa: F401
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from services.gateway import llm_providers

log = logging.getLogger("gateway.stealth_models")

#: Where the records live. One hash, field per model, value is a JSON document.
MODEL_KEY = "stealth_models:model"
SETTING = "stealth_models_enabled"

#: Only development work may use a stealth model (brief: "used for development
#: work only"). A caller that cannot say which kind of work it is doing is
#: treated as a household feature and refused.
WORK_DEVELOPMENT = "development"
WORK_HOUSEHOLD = "household"
WORK_KINDS = (WORK_DEVELOPMENT, WORK_HOUSEHOLD)

VERDICT_STEALTH = "stealth"
VERDICT_FREE = "free"
VERDICT_ORDINARY = "ordinary"
VERDICT_UNKNOWN = "unknown"
VERDICTS = (VERDICT_STEALTH, VERDICT_FREE, VERDICT_ORDINARY, VERDICT_UNKNOWN)
TRACKED_VERDICTS = (VERDICT_STEALTH, VERDICT_FREE)

RESULT_TRIED = "tried"
RESULT_WORKED = "worked"
RESULT_FAILED = "failed"

MAX_LEDGER = 200
MAX_NOTE = 500
MAX_MODEL_ID = 200
MAX_TEXT = 4000


class StealthModelError(Exception):
    """Caller-fixable problem (mapped to 400 by the routes)."""


class StealthModelRefused(Exception):
    """This model may not be used for this kind of work (mapped to 403)."""


# --------------------------------------------------------------------------- #
# Catalog inspection: what the provider's own entry says
# --------------------------------------------------------------------------- #

#: The entry says it is an unreleased / code-named model.
_STEALTH_PATTERNS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bstealth\b",
        r"\bcloak(?:ed)?\b",
        r"\bunreleased\b",
        r"\bpre-?release\b",
        r"\bpreview\b",
        r"\bexperimental\b",
        r"\bbeta\b",
        r"\bcode[ -]?named?\b",
        r"\bshadow\b",
        r"\bnot (?:yet )?(?:published|released|announced)\b",
    )
)
#: The code-name labelling providers put in the display name, e.g. "cloak-7".
_CODENAME_LABEL = re.compile(r"^\s*(?:cloak|stealth|shadow|anon)[- _]?\w*\s*$", re.IGNORECASE)

#: "limited time", "free until", "temporarily free", "promotional" ...
_LIMITED_PATTERNS = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\blimited[- ]time\b",
        r"\btemporar(?:y|ily)\b",
        r"\bfor a limited\b",
        r"\bpromo(?:tion(?:al)?)?\b",
        r"\bfree (?:until|through|till|til|for)\b",
        r"\bfree trial\b",
    )
)

_MONTHS = {
    name: index
    for index, name in enumerate(
        ("january", "february", "march", "april", "may", "june", "july",
         "august", "september", "october", "november", "december"),
        start=1,
    )
}
#: Month names with a time zone in front: "Aug 31, 2026 23:59 UTC".
_DATE_ISO = re.compile(
    r"\b(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?\s*(Z|UTC|GMT|[+-]\d{2}:?\d{2})?",
    re.IGNORECASE,
)
_DATE_MONTH_FIRST = re.compile(
    r"\b([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})"
    r"(?:[ T,]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?\s*(Z|UTC|GMT|[+-]\d{2}:?\d{2})?",
    re.IGNORECASE,
)
_DATE_DAY_FIRST = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9}),?\s+(\d{4})"
    r"(?:[ T,]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?\s*(Z|UTC|GMT|[+-]\d{2}:?\d{2})?",
    re.IGNORECASE,
)
#: A limit that is stated without a date ("free this week", "ends soon").
_UNDATED_LIMIT = re.compile(r"\b(?:this|next)\s+(?:week|month|quarter|year)\b|\bends? soon\b", re.IGNORECASE)


def _text(entry: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())
    return ""


def _free_flag(entry: dict[str, Any]) -> bool | None:
    """Free-ness the entry states explicitly, or None when it states nothing.

    Providers publish the price as a string ("0", "0.0", "0.000000") or as a
    number; anything that is not a zero price is not treated as free here.

    Rule: if an explicit price field parses to a non-zero number, return False
    so that the classify ``free is False`` branch (ORDINARY, not free) takes
    precedence over tag/tier strings.
    """
    # Check explicit price fields first: any non-zero price means not free
    for key in ("price", "prompt_price", "input_price", "cost"):
        if key not in entry:
            continue
        raw = entry.get(key)
        try:
            val = float(str(raw).strip())
        except (TypeError, ValueError):
            continue
        if val == 0.0:
            return True
        # Non-zero explicit price: not free
        return False
    # Check pricing dictionary: examine all price fields
    pricing = entry.get("pricing")
    if isinstance(pricing, dict) and pricing:
        seen = 0
        all_zero = True
        for key in ("prompt", "completion"):
            if key in pricing:
                seen += 1
                try:
                    val = float(str(pricing[key]).strip())
                except (TypeError, ValueError):
                    val = None
                if val is not None:
                    if val != 0.0:
                        all_zero = False
                        # Non-zero price found: not free
                        return False
                    # val == 0.0: continue checking
        if seen > 0:
            return all_zero  # True only when every seen price is zero
        # No pricing fields found that matter; fall through
    tag = _text(entry, "tag", "tier").lower()
    if tag in {"free", "free-tier", "free tier"}:
        return None  # tag alone without explicit price info defers to later checks
    if entry.get("is_free") is True:
        return None  # is_free=True defers to later checks
    return None


def _month_index(name: str) -> int | None:
    key = name.strip().lower()
    if key[:3] in {month[:3] for month in _MONTHS}:
        for month, index in _MONTHS.items():
            if month[:3] == key[:3]:
                return index
    return None


def _tzinfo(raw: str | None) -> timezone | None:
    if not raw:
        return None
    value = raw.strip().upper()
    if value in {"Z", "UTC", "GMT"}:
        return UTC
    sign = 1 if value[0] == "+" else -1
    body = value[1:].replace(":", "")
    try:
        hours = int(body[:2])
        minutes = int(body[2:4]) if len(body) >= 4 else 0
    except ValueError:
        return None
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _timestamp(
    year: str, month: str | int, day: str, hour: str | None, minute: str | None,
    second: str | None, zone: str | None,
) -> float | None:
    try:
        tzinfo = _tzinfo(zone) or UTC
        return datetime(
            int(year), int(month), int(day),
            int(hour or 0), int(minute or 0), int(second or 0), tzinfo=tzinfo,
        ).timestamp()
    except (ValueError, TypeError, IndexError):
        return None


def _has_free_limit_keyword_before(text: str, pos: int) -> bool:
    """Return True when a free/limit keyword appears in text[:pos] (same clause)."""
    segment = text[:pos]
    # Keywords: free, until, through, till, til, ends?, expires?, limited
    for kw in (r'\bfree\b', r'\buntil\b', r'\bthrough\b', r'\btill\b', r'\btill\b',
               r'\bends?\b', r'\bexpires?\b', r'\blimited\b'):
        if re.search(kw, segment, re.IGNORECASE):
            return True
    return False


def parse_free_until(text: str, *, now: float | None = None) -> tuple[float | None, bool]:
    """The end of free access stated in ``text``.

    Returns ``(timestamp, dated)``: ``dated`` is True when a date was found and
    parsed (the timestamp is then its end), False when the text states nothing
    about an end (both are then None/False).

    Only a date that appears in free/limit phrasing (preceded by one of
    ``free|until|through|till|til|ends?|expires?|limited`` in the same clause)
    is accepted; otherwise the text is treated as having no stated end.
    """
    if not text:
        return None, False
    accepted: list[tuple[float, int]] = []
    for match in _DATE_ISO.finditer(text):
        year, month, day, hour, minute, second, zone = match.groups()
        stamp = _timestamp(year, month, day, hour, minute, second, zone)
        if stamp is not None and _has_free_limit_keyword_before(text, match.start()):
            accepted.append((stamp, match.start()))
    if not accepted:
        for pattern, order in ((_DATE_MONTH_FIRST, "mdy"), (_DATE_DAY_FIRST, "dmy")):
            for match in pattern.finditer(text):
                first, second_value, year, hour, minute, sec, zone = match.groups()
                month = _month_index(first if order == "mdy" else second_value)
                day = second_value if order == "mdy" else first
                if month is None:
                    continue
                stamp = _timestamp(year, month, day, hour, minute, sec, zone)
                if stamp is not None and _has_free_limit_keyword_before(text, match.start()):
                    accepted.append((stamp, match.start()))
    if not accepted:
        return None, False
    # Return the first accepted date (closest to the start of the free/limit phrase)
    accepted.sort(key=lambda item: item[1])
    return accepted[0][0], True


def _stated_unknown_end(text: str) -> bool:
    return bool(text) and bool(_UNDATED_LIMIT.search(text)) and not parse_free_until(text)[1]


def _matches(patterns: tuple[re.Pattern[str], ...], text: str) -> str | None:
    for pattern in patterns:
        match = pattern.search(text)
        if match:
            return match.group(0)
    return None


def classify(entry: dict[str, Any], *, provider: str = "") -> dict[str, Any]:
    """What the provider's own catalog entry says about this model.

    Pure: no clock, no storage, no network. ``entry`` is one catalog item as
    the provider returned it (``id`` plus an optional display name,
    description and pricing); ``provider`` is the provider key it came from.
    """
    if not isinstance(entry, dict):
        raise StealthModelError("catalog entry must be an object")
    model_id = str(entry.get("id") or "").strip()
    if not model_id:
        raise StealthModelError("catalog entry has no model id")
    if len(model_id) > MAX_MODEL_ID:
        raise StealthModelError(f"model id longer than {MAX_MODEL_ID} characters")
    provider_name = str(provider or entry.get("provider") or "").strip() or "unknown"

    display = _text(entry, "name", "display_name", "title")
    description = _text(entry, "description", "summary", "details")
    combined = " ".join(part for part in (display, model_id, description) if part)[:MAX_TEXT]

    free = _free_flag(entry)
    # The description or the display name is the provider's own word for the
    # model: a "free" in it is the provider saying the model is free, though
    # without an explicit price.
    says_free = bool(re.search(r"\bfree\b", description or combined, re.IGNORECASE))
    stealth_token = _matches(_STEALTH_PATTERNS, combined)
    limited_token = _matches(_LIMITED_PATTERNS, description or combined)
    codename = bool(_CODENAME_LABEL.match(display or ""))
    stated_limit = bool(limited_token) or _stated_unknown_end(description or combined)

    if free is False:
        # A price that is not zero is the provider saying it is not free; a
        # word about free in an old description must not override that.
        verdict = VERDICT_ORDINARY
        free_effective = False
    elif stealth_token or codename:
        verdict = VERDICT_STEALTH
        free_effective = free is True or says_free
    elif free is True or says_free or stated_limit:
        verdict = VERDICT_FREE
        free_effective = True
    elif description or display:
        verdict = VERDICT_ORDINARY
        free_effective = False
    else:
        verdict = VERDICT_UNKNOWN
        free_effective = False

    free_until, dated = parse_free_until(description or combined)
    # An end is only written when the entry stated a date; a limit without a
    # date leaves free_until empty and free_until_known false, and no date is
    # ever invented for it.
    if not free_effective:
        free_until, dated = None, False

    return {
        "model_id": model_id,
        "provider": provider_name,
        "name": display,
        "description": description[:MAX_TEXT],
        "verdict": verdict,
        "free": bool(free_effective),
        "free_until": free_until if dated else None,
        "free_until_known": bool(dated) or (free_effective and not stated_limit),
        "evidence": {
            "stealth_marker": stealth_token or ("display name is a code name" if codename else None),
            "limited_marker": limited_token,
            "price": entry.get("price", entry.get("pricing", entry.get("tag"))),
            "explicit_free": free,
        },
        "source": f"catalog:{provider_name}",
    }


def is_stealth(entry: dict[str, Any], *, provider: str = "") -> bool:
    """Convenience: does the provider's entry describe a stealth model?"""
    return classify(entry, provider=provider)["verdict"] == VERDICT_STEALTH


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #


def _redis():
    """Redis connection seam (patchable in tests via gateway_cache.get_redis)."""
    from services.gateway import cache as gateway_cache

    return gateway_cache.get_redis()


def _to_thread(fn, *args, **kwargs):
    import asyncio

    return asyncio.to_thread(fn, *args, **kwargs)


def _key(provider: str, model_id: str) -> str:
    digest = hashlib.sha256(f"{provider}|{model_id}".encode()).hexdigest()[:32]
    return digest


def _loads(raw: Any) -> dict[str, Any] | None:
    if raw in (None, ""):
        return None
    if isinstance(raw, bytes):
        raw = raw.decode()
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _dumps(value: dict[str, Any]) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _now() -> float:
    return time.time()


def _blank_record(found: dict[str, Any], now: float) -> dict[str, Any]:
    return {
        "model_id": found["model_id"],
        "provider": found["provider"],
        "name": found["name"],
        "description": found["description"],
        "verdict": found["verdict"],
        "first_seen": now,
        "last_seen": now,
        "free": found["free"],
        "free_until": found["free_until"],
        "free_until_known": found["free_until_known"],
        "identified_as": "",
        "identified_at": None,
        "evidence": found["evidence"],
        "results": [],
    }


async def get_record(provider: str, model_id: str) -> dict[str, Any] | None:
    """The stored record for one model, or None when it was never seen."""
    if not provider or not model_id:
        return None
    try:
        raw = await _to_thread(_redis().hget, MODEL_KEY, _key(provider, model_id))
    except Exception:
        log.warning("stealth model store read failed", exc_info=True)
        return None
    return _loads(raw)


async def list_records(*, verdict: str = "", provider: str = "") -> list[dict[str, Any]]:
    """Every tracked record, newest last-seen first."""
    try:
        raw = await _to_thread(_redis().hgetall, MODEL_KEY)
    except Exception:
        log.warning("stealth model store read failed", exc_info=True)
        return []
    records = [rec for rec in (_loads(value) for value in (raw or {}).values()) if rec]
    if verdict:
        records = [rec for rec in records if rec.get("verdict") == verdict]
    if provider:
        records = [rec for rec in records if rec.get("provider") == provider]
    records.sort(key=lambda rec: float(rec.get("last_seen") or 0), reverse=True)
    return records


async def _save(record: dict[str, Any]) -> dict[str, Any]:
    key = _key(record["provider"], record["model_id"])
    try:
        await _to_thread(_redis().hset, MODEL_KEY, key, _dumps(record))
    except Exception:
        log.warning("stealth model store write failed", exc_info=True)
    return record


async def observe(entries: list[dict[str, Any]], *, provider: str, now: float | None = None) -> list[dict[str, Any]]:
    """Fold a provider catalog into the records; returns the records that changed.

    Only entries classified as stealth or free are tracked. ``first_seen`` is
    written once and never moved; ``last_seen`` moves to this observation; the
    verdict, description and free period follow the provider's latest entry.
    """
    stamp = _now() if now is None else now
    changed: list[dict[str, Any]] = []
    for entry in entries or []:
        try:
            found = classify(entry, provider=provider)
        except StealthModelError:
            continue
        if found["verdict"] not in TRACKED_VERDICTS:
            continue
        record = await get_record(provider, found["model_id"]) or _blank_record(found, stamp)
        record["last_seen"] = stamp
        record["name"] = found["name"] or record.get("name", "")
        record["description"] = found["description"] or record.get("description", "")
        record["verdict"] = found["verdict"]
        record["free"] = found["free"]
        record["free_until"] = found["free_until"]
        record["free_until_known"] = found["free_until_known"]
        record["evidence"] = found["evidence"]
        await _save(record)
        changed.append(record)
    return changed


async def infer_from_provider(settings: dict[str, Any], provider: str) -> dict[str, Any]:
    """Read one provider's own model catalog and record what it says.

    Uses the same provider table and key lookup as the rest of the gateway, so
    a provider the household has not enabled is refused, not guessed at.
    """
    name = str(provider or "").strip()
    if name not in llm_providers.CLOUD_PROVIDER_DEFAULT_URLS:
        raise StealthModelError(
            "provider must be one of " + ", ".join(sorted(llm_providers.CLOUD_PROVIDER_DEFAULT_URLS))
        )
    api_key = llm_providers.api_key_for_provider(settings, name)
    if not api_key:
        raise StealthModelError(f"provider {name} has no API key configured")
    base = llm_providers._cloud_base_url(settings, name)
    url = base.rsplit("/chat/completions", 1)[0].rstrip("/") + "/models"
    import aiohttp

    try:
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15.0)) as client,
            client.get(url, headers={"Authorization": f"Bearer {api_key}"}) as resp,
        ):
            if resp.status != 200:
                raise StealthModelError(f"provider {name} catalog answered {resp.status}")
            body = await resp.json(content_type=None)
    except StealthModelError:
        raise
    except Exception as exc:
        raise StealthModelError(f"provider {name} catalog could not be read: {exc}") from exc
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise StealthModelError(f"provider {name} catalog has no model list")
    records = await observe([entry for entry in data if isinstance(entry, dict)], provider=name)
    return {"provider": name, "seen": len(data), "tracked": len(records), "records": records}


# --------------------------------------------------------------------------- #
# Use: allowed for development work only
# --------------------------------------------------------------------------- #


def check_usable(record: dict[str, Any] | None, *, work_kind: str, now: float | None = None) -> None:
    """Refuse a stealth model for anything but development work, or once it is no longer free.

    ``work_kind`` must be stated by the caller: an unknown kind is treated as
    household work and refused, because a stealth model must never be used
    where personal data could reach it.
    """
    if work_kind not in WORK_KINDS:
        raise StealthModelRefused(
            "a stealth model is only used for development work; say which kind of work this is"
        )
    if work_kind != WORK_DEVELOPMENT:
        raise StealthModelRefused("a stealth model may only be used for development work")
    if record is None:
        raise StealthModelRefused("this model has no stealth-model record; observe it first")
    stamp = _now() if now is None else now
    free_until = record.get("free_until")
    if free_until is not None and float(free_until) <= stamp:
        raise StealthModelRefused("the free period for this stealth model has ended")


async def record_result(
    provider: str,
    model_id: str,
    *,
    work_kind: str,
    result: str,
    job_id: str = "",
    note: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Record one development use of a stealth model (tried / worked / failed)."""
    outcome = str(result or "").strip().lower()
    if outcome not in (RESULT_TRIED, RESULT_WORKED, RESULT_FAILED):
        raise StealthModelError(f"result must be one of {', '.join((RESULT_TRIED, RESULT_WORKED, RESULT_FAILED))}")
    record = await get_record(provider, model_id)
    check_usable(record, work_kind=work_kind, now=now)
    assert record is not None
    stamp = _now() if now is None else now
    record.setdefault("results", []).append(
        {
            "at": stamp,
            "result": outcome,
            "job_id": str(job_id or "")[:MAX_MODEL_ID],
            "note": str(note or "")[:MAX_NOTE],
            "work_kind": work_kind,
        }
    )
    record["results"] = record["results"][-MAX_LEDGER:]
    record["last_seen"] = stamp
    return await _save(record)


async def identify(
    provider: str, model_id: str, *, real_model: str, note: str = "", now: float | None = None
) -> dict[str, Any]:
    """Record which model the code name turned out to be."""
    real = str(real_model or "").strip()
    if not real:
        raise StealthModelError("real_model is required")
    if len(real) > MAX_MODEL_ID:
        raise StealthModelError(f"real_model longer than {MAX_MODEL_ID} characters")
    record = await get_record(provider, model_id)
    if record is None:
        raise StealthModelError("this model has no stealth-model record; observe it first")
    record["identified_as"] = real
    record["identified_at"] = _now() if now is None else now
    if note:
        record["identification_note"] = str(note)[:MAX_NOTE]
    return await _save(record)


def is_open(record: dict[str, Any], *, now: float | None = None) -> bool:
    """Still free right now (an unknown end counts as open, and is marked as such)."""
    stamp = _now() if now is None else now
    free_until = record.get("free_until")
    return free_until is None or float(free_until) > stamp


def summary(records: list[dict[str, Any]], *, now: float | None = None) -> dict[str, Any]:
    """Counts for the page: open, ended, identified and still code names."""
    stamp = _now() if now is None else now
    return {
        "total": len(records),
        "open": sum(1 for rec in records if is_open(rec, now=stamp)),
        "ended": sum(1 for rec in records if not is_open(rec, now=stamp)),
        "stealth": sum(1 for rec in records if rec.get("verdict") == VERDICT_STEALTH),
        "free": sum(1 for rec in records if rec.get("verdict") == VERDICT_FREE),
        "identified": sum(1 for rec in records if rec.get("identified_as")),
        "unknown_end": sum(
            1 for rec in records if rec.get("free") and rec.get("free_until") is None and not rec.get("free_until_known")
        ),
    }
