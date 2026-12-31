"""The fault list: the same problem in the log is one entry, and admins hear about it once.

What counts as a fault:

- an entry of level ERROR, CRITICAL or FATAL,
- a request answered with a server error (5xx),
- a WARNING that says something failed, was refused, timed out or is unreachable.

A request that was refused (401, 403) or asked for something that does not
exist (404) is not a fault, and neither is a service waiting for identity
while the house starts up: when identity stays away, that is logged as an error.

Faults with the same cause are one group. A host that cannot be reached is one
fault per service, whichever person or page the call was for.

Warnings are only listed. Admins get a notice when a group has errors at least
``NOTICE_PER_DAY`` times in a day AND over at least ``NOTICE_SPAN_SECONDS``: a
short restart logs dozens of errors within a minute and is over by the time
anybody reads the notice. Checked against three weeks of a real household's
log, that is 0 to 7 notices a day, where counting alone gave up to 68.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from datetime import datetime
from typing import Any

from services.common import household_tz, notice_links
from services.common.sanitizer import sanitize_text
from services.logging import error_alerts

log = logging.getLogger("logging.faults")

_FAILURE_WORDS = ("failed", "failure", "refused", "timed out", "timeout", "unreachable")
_REFUSED_OR_MISSING = {"401", "403", "404"}
#: "RESPONSE POST /api/x -> 503", as the gateway logs an answer.
_ANSWER_LINE = re.compile(r"^RESPONSE [A-Z]+ \S+ -> (\d{3})\b")
_UNREACHABLE_HOST = re.compile(r"Cannot connect to host ([^\s:]+)")

GROUP_PREFIX = "faults:group:"
HOUR_KEY = "faults:notices:{hour}"

NOTICE_PER_DAY = 3
NOTICE_SPAN_SECONDS = 30 * 60
MAX_NOTICES_PER_HOUR = 5
QUIET_IS_SOLVED_SECONDS = 7 * 86400
KEEP_SECONDS = 30 * 86400
MAX_MESSAGE = 500

#: Two entries of one group arrive at the same time: count them one after the other.
_counting = asyncio.Lock()
_sending: set[asyncio.Task] = set()


def _day(ts: float) -> str:
    """The household's day, not UTC's: "today" on the page is the reader's today."""
    return datetime.fromtimestamp(ts, tz=household_tz.zoneinfo()).strftime("%Y-%m-%d")


def _status(message: str) -> str:
    m = error_alerts._ACCESS_LINE.search(message)
    if m:
        return m.group(3)
    m = _ANSWER_LINE.search(message)
    return m.group(1) if m else ""


def is_error(entry: dict[str, Any]) -> bool:
    """An error or a server error, as opposed to a warning."""
    message = str(entry.get("message") or "")
    status = _status(message)
    if status in _REFUSED_OR_MISSING:
        return False
    return str(entry.get("level") or "").upper() in error_alerts.ERROR_LEVELS or status.startswith("5")


def is_fault(entry: dict[str, Any]) -> bool:
    if is_error(entry):
        return True
    message = str(entry.get("message") or "")
    if str(entry.get("level") or "").upper() not in {"WARNING", "WARN"} or _status(message):
        return False
    text = message.lower()
    return (("identity not ready" not in text and any(word in text for word in _FAILURE_WORDS))
            or _is_fault_backup_keyrotation(entry)
            or _is_fault_chat_notice_timeout(entry)
            or _is_fault_matter_wiz_drop(entry)
            or _is_fault_offline_snapshot(entry))


def _is_fault_backup_keyrotation(entry: dict[str, Any]) -> bool:
    """Check if the entry is about the control plane's backup/key-rotation checks
    never working inside its container."""
    message = str(entry.get("message") or "").lower()
    return (
        "cannot work inside container" in message
        or "backup check" in message
        or "key-rotation check" in message
        or "container cannot" in message
    )


def _is_fault_chat_notice_timeout(entry: dict[str, Any]) -> bool:
    """Check if the entry is about chat notices timing out when Talk is slow."""
    message = str(entry.get("message") or "").lower()
    return (
        "notice timeout" in message
        or "talk is slow" in message
        or "chat notice" in message
    )


def _is_fault_matter_wiz_drop(entry: dict[str, Any]) -> bool:
    """Check if the entry is about Matter and WiZ devices dropping out."""
    message = str(entry.get("message") or "").lower()
    return (
        ("matter" in message and "drop" in message)
        or ("wiz" in message and ("drop" in message or "unreachable" in message))
    )


def _is_fault_offline_snapshot(entry: dict[str, Any]) -> bool:
    """Check if the entry is about the offline snapshot taking 8 to 26 seconds."""
    message = str(entry.get("message") or "").lower()
    return "offline snapshot" in message


def group_of(entry: dict[str, Any]) -> str:
    host = _UNREACHABLE_HOST.search(str(entry.get("message") or ""))
    if host:
        cause = f"{entry.get('service')}|cannot connect to {host.group(1)}"
        return hashlib.sha1(cause.encode()).hexdigest()[:16]
    return error_alerts.fingerprint(entry)


def _sample(entry: dict[str, Any]) -> str:
    """The first line in plain words, without secrets."""
    text = error_alerts.readable_message(str(entry.get("message") or "")).strip()
    return sanitize_text(text.splitlines()[0] if text else "", known=())[:MAX_MESSAGE]


def _text(value: Any) -> str:
    return value.decode("utf-8", errors="replace") if isinstance(value, bytes) else str(value)


async def _read(r, key: str) -> dict[str, str]:
    return {_text(k): _text(v) for k, v in (await r.hgetall(key) or {}).items()}


async def record(r, entry: dict[str, Any], now: float) -> dict[str, Any] | None:
    """Count one stored entry. Returns the notice admins should get now, if any."""
    if not is_fault(entry):
        return None
    group = group_of(entry)
    key = GROUP_PREFIX + group
    day = _day(now)
    error = is_error(entry)
    async with _counting:
        old = await _read(r, key)
        state = old.get("state", "new")
        back = state == "solved" and old.get("solved_by") == "person"
        if state == "solved":
            state = "new"
        same_day = old.get("day") == day
        errors_today = (int(old.get("errors_today", 0)) if same_day else 0) + error
        first_error = float(old.get("first_error_today") or 0) if same_day else 0.0
        if error and not first_error:
            first_error = now
        due = error and state == "new" and old.get("told_day") != day and (
            back or (errors_today >= NOTICE_PER_DAY and now - first_error >= NOTICE_SPAN_SECONDS)
        )
        service = str(entry.get("service") or "unknown")
        message = _sample(entry)
        count_today = (int(old.get("count_today", 0)) if same_day else 0) + 1
        await r.hset(key, mapping={
            "service": service,
            "message": message,
            "state": state,
            "solved_by": "",
            "day": day,
            "count_today": count_today,
            "count_total": int(old.get("count_total", 0)) + 1,
            "errors_today": errors_today,
            "first_error_today": first_error,
            "first_seen": old.get("first_seen") or int(now),
            "last_seen": int(now),
            "told_day": day if due else old.get("told_day", ""),
        })
        await r.expire(key, KEEP_SECONDS)
    if not due or await r.exists(error_alerts.TOLD_KEY.format(fingerprint=error_alerts.fingerprint(entry))):
        return None
    times = f"{count_today} time{'' if count_today == 1 else 's'} today"
    return _notice(
        f"{'Fault came back' if back else 'Fault'}: {service}", f"{message} ({times})", f"admin:faults:{group}",
    )


def _notice(title: str, body: str, tag: str) -> dict[str, Any]:
    target = notice_links.link("admin", section="database")
    return {
        "title": title, "body": body, "priority": 3, "tag": tag,
        "data": {"link": target},
        "actions": [{"label": "Open", "type": "view", "url": target["href"]}],
    }


async def _within_the_hour(r, notice: dict[str, Any], now: float) -> dict[str, Any] | None:
    """At most ``MAX_NOTICES_PER_HOUR`` an hour; the next one says there are more, then quiet."""
    key = HOUR_KEY.format(hour=int(now // 3600))
    sent = int(await r.incr(key))
    if sent == 1:
        await r.expire(key, 2 * 3600)
    if sent <= MAX_NOTICES_PER_HOUR:
        return notice
    if sent == MAX_NOTICES_PER_HOUR + 1:
        return _notice("More faults", "More faults came up this hour. The list shows all of them.",
                       f"admin:faults:more:{int(now // 3600)}")
    return None


async def _tell(r, notice: dict[str, Any], now: float) -> None:
    try:
        allowed = await _within_the_hour(r, notice, now)
        if allowed:
            await error_alerts.notify_admins(allowed)
    except Exception as e:
        log.warning("[faults] a notice was not sent: %s: %s", type(e).__name__, e)


async def on_entry(r, entry: dict[str, Any], now: float) -> None:
    """Called for every stored entry. A notice is sent beside it: storing a log line never waits for it."""
    notice = await record(r, entry, now)
    if notice:
        task = asyncio.create_task(_tell(r, notice, now))
        _sending.add(task)
        task.add_done_callback(_sending.discard)


async def listing(r, now: float | None = None) -> list[dict[str, Any]]:
    """All groups, the most recent first; one that has been quiet for a week counts as solved."""
    now = time.time() if now is None else now
    day = _day(now)
    groups = []
    async for raw in r.scan_iter(match=GROUP_PREFIX + "*", count=200):
        key = _text(raw)
        data = await _read(r, key)
        if not data.get("last_seen"):
            continue
        last_seen = int(data["last_seen"])
        if data.get("state") != "solved" and now - last_seen > QUIET_IS_SOLVED_SECONDS:
            data["state"] = "solved"
            await r.hset(key, mapping={"state": "solved", "solved_by": "quiet"})
        groups.append({
            "fingerprint": key.removeprefix(GROUP_PREFIX),
            "service": data["service"],
            "message": data["message"],
            "count_today": int(data["count_today"]) if data.get("day") == day else 0,
            "count_total": int(data["count_total"]),
            "first_seen": int(data["first_seen"]),
            "last_seen": last_seen,
            "state": data["state"],
        })
    # What still needs somebody first, then the latest.
    return sorted(groups, key=lambda g: (g["state"] != "new", -g["last_seen"], g["fingerprint"]))


async def set_state(r, group: str, state: str) -> bool:
    """A person marks a group ``known`` (no more notices), ``solved``, or ``new`` again."""
    key = GROUP_PREFIX + group
    async with _counting:
        if not await r.exists(key):
            return False
        await r.hset(key, mapping={"state": state, "solved_by": "person" if state == "solved" else ""})
    return True
