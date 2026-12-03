"""Per-route request volume for the gateway.

Routine polls no longer reach the central log, so their volume needs somewhere
else to show. This keeps requests and errors per route for the current hour in
process memory and reports one summary line an hour. It is deliberately tiny:
a dictionary, a lock, and a line built from it, so the request path pays almost
nothing and the log stays quiet.

The report line is shipped at INFO by the gateway's own ``emit_log``. It is
one line per hour, not one per poll.
"""
from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any

#: Routes named in the hourly summary before the rest are grouped.
REPORT_TOP = 15

_lock = threading.Lock()
_hour: str = ""
_counts: dict[str, dict[str, int]] = {}


def _hour_of(now: float) -> str:
    return datetime.fromtimestamp(now, UTC).strftime("%Y-%m-%dT%H")


def reset() -> None:
    """Forget the current hour (tests)."""
    global _hour, _counts
    with _lock:
        _hour = ""
        _counts = {}


def record(method: str, route: str, status: int | str, now: float | None = None) -> None:
    """Count one request, and an error when its status is 4xx/5xx."""
    global _hour, _counts
    hour = _hour_of(time.time() if now is None else now)
    key = f"{method.upper()} {route or '-'}"
    try:
        code = int(status)
    except (TypeError, ValueError):
        code = 0
    with _lock:
        if hour != _hour:
            _hour = hour
            _counts = {}
        bucket = _counts.setdefault(key, {"requests": 0, "errors": 0})
        bucket["requests"] += 1
        if code >= 400:
            bucket["errors"] += 1


def snapshot(now: float | None = None) -> dict[str, dict[str, int]]:
    """A copy of the current hour's counters."""
    hour = _hour_of(time.time() if now is None else now)
    with _lock:
        if hour != _hour:
            return {}
        return {key: dict(value) for key, value in _counts.items()}


def summary(now: float | None = None) -> str | None:
    """One compact line for the current hour, or None when nothing happened."""
    counts = snapshot(now)
    if not counts:
        return None
    total_requests = sum(value["requests"] for value in counts.values())
    total_errors = sum(value["errors"] for value in counts.values())
    ordered = sorted(counts.items(), key=lambda item: item[1]["requests"], reverse=True)
    top = ordered[:REPORT_TOP]
    parts = [f"{route} {value['requests']}" + (f" ({value['errors']} errors)" if value["errors"] else "")
             for route, value in top]
    rest = ordered[REPORT_TOP:]
    if rest:
        rest_requests = sum(value["requests"] for _, value in rest)
        rest_errors = sum(value["errors"] for _, value in rest)
        parts.append(f"{len(rest)} more routes {rest_requests}" + (f" ({rest_errors} errors)" if rest_errors else ""))
    return (
        f"[route-volume] {_hour_of(time.time() if now is None else now)} "
        f"requests={total_requests} errors={total_errors}; " + ", ".join(parts)
    )


async def report_loop(
    emit: Callable[[str, str, dict[str, Any]], Awaitable[None]],
    interval: float = 3600,
) -> None:
    """Report the hour's volume, then clear it for the next hour."""
    while True:
        await asyncio.sleep(interval)
        line = summary()
        reset()
        if line:
            # Reporting volume must never take the gateway down, and it must
            # not log the failure through the same path it reports on.
            with suppress(Exception):
                await emit("INFO", line, {})
