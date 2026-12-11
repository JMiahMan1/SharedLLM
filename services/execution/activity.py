"""Record what people do inside Jarvis (music, games, pages, verses).

The per-person feed lives in telemetry (``tel:activity:<user>``) and a profile
reads it back; this module is the recorder other handlers call. Recording is
best effort by design: a missing entry is never worth failing the action that
produced it, so a failure never raises. It does return False and log a
warning (at most one a minute, with a count of the rest): on 2026-12-10 a stale
telemetry address dropped every phone's calls and texts for a day and a half,
and the debug lines that were all it left said nothing anyone saw.
"""
import logging
import time
from typing import Any

import aiohttp

from services import config

log = logging.getLogger("execution.activity")

_TIMEOUT = aiohttp.ClientTimeout(total=10.0)
#: Seconds between failure warnings; the failures in between are counted.
WARN_EVERY_S = 60.0
_warned_at = 0.0
_unwarned = 0


def _warn_failure(user: str, why: str, *, now: float | None = None) -> None:
    global _warned_at, _unwarned
    now = time.monotonic() if now is None else now
    if _warned_at and now - _warned_at < WARN_EVERY_S:
        _unwarned += 1
        return
    more = f" ({_unwarned} more since the last warning)" if _unwarned else ""
    log.warning("activity not recorded for %s: %s; telemetry is %s%s",
                user, why, config.TELEMETRY_SVC_URL, more)
    _warned_at, _unwarned = now, 0


async def record(
    user: str,
    feature: str,
    item: str = "",
    action: str = "view",
    duration_s: int | None = None,
    detail: dict[str, Any] | None = None,
) -> bool:
    """Append one activity event for ``user``; never raises.

    True when telemetry kept it (or there was nothing to record), False when it
    could not be recorded: a caller whose sender must not lose the event (a
    phone's calls and texts) answers with an error so the sender tries again.
    """
    user = (user or "").strip()
    feature = (feature or "").strip()
    if not user or not feature:
        return True
    try:
        from services.common.http import get_client

        client = get_client()
        payload = {
            "user": user,
            "feature": feature,
            "item": item,
            "action": action,
            "duration_s": duration_s,
            "detail": detail or {},
        }
        async with client.post(
            f"{config.TELEMETRY_SVC_URL.rstrip('/')}/api/telemetry/activity",
            json=payload,
            headers={"X-Internal-Secret": config.INTERNAL_SECRET},
            timeout=_TIMEOUT,
        ) as resp:
            if resp.status != 200:
                _warn_failure(user, f"HTTP {resp.status}")
                return False
    except Exception as e:  # best effort by design
        _warn_failure(user, f"{type(e).__name__}: {e}" if str(e) else type(e).__name__)
        return False
    return True
