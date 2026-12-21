"""Shared quiet-hours rule for the whole household.

One module every delivery path (weather, announcements, timers, intercom, push)
consults so quiet hours are a single rule, not one per service.

The quiet window comes from Identity settings (household default, plus optional
per-person and per-room overrides), never from a hardcoded household, person or
room. An explicit ``emergency_bypass`` flag lets safety/emergency alerts always
pass through quiet hours.

Overnight wraparound windows (for example 22:00 to 07:00) are supported: the
quiet period runs from ``start`` through midnight to ``end``.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

log = logging.getLogger("quiet_hours")

# Identity global-setting keys. These are setting *names*, never household or
# person values; the values live in Identity and are read at runtime.
SETTING_WINDOW = "quiet_hours_window"        # {"start": 22, "end": 7}
SETTING_PERSON_PREFIX = "quiet_hours:person:"  # + lowercase username
SETTING_ROOM_PREFIX = "quiet_hours:room:"    # + lowercase room key

#: Household default quiet window: 10 PM to 7 AM (docs/WEATHER.md). Used only
#: when no household override is configured in Identity.
DEFAULT_START = 22
DEFAULT_END = 7


@dataclass(frozen=True)
class QuietWindow:
    """A quiet window in local hours (0-23). ``start`` may exceed ``end`` for
    overnight windows such as 22-7."""
    start: int
    end: int


def parse_window(raw: Any) -> QuietWindow | None:
    """Parse a quiet-window value read from Identity into a :class:`QuietWindow`.

    Accepts a dict ``{"start": 22, "end": 7}`` or a JSON string of one. Hours
    are clamped to 0-23. Returns None when the value is absent or unreadable,
    so the caller falls back to the household default.
    """
    if raw is None or raw == "":
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return None
    if not isinstance(raw, dict):
        return None
    try:
        start = int(raw.get("start", DEFAULT_START))
        end = int(raw.get("end", DEFAULT_END))
    except (TypeError, ValueError):
        return None
    if not (0 <= start <= 23 and 0 <= end <= 23):
        return None
    return QuietWindow(start, end)


def default_window() -> QuietWindow:
    """The household default quiet window when Identity has none configured."""
    return QuietWindow(DEFAULT_START, DEFAULT_END)


def resolve_window(settings: dict[str, Any] | None, *,
                   person: str | None = None, room: str | None = None) -> QuietWindow:
    """Resolve the quiet window in force: per-person override, then per-room
    override, then the household default setting, then the built-in default.

    ``settings`` is Identity's global settings (``{key: value}``). Missing or
    unreadable overrides fall through to the next level, never to a hardcoded
    household, person or room.
    """
    settings = settings or {}
    if person:
        key = SETTING_PERSON_PREFIX + str(person).strip().lower()
        window = parse_window(settings.get(key))
        if window is not None:
            return window
    if room:
        key = SETTING_ROOM_PREFIX + str(room).strip().lower().replace(" ", "_")
        window = parse_window(settings.get(key))
        if window is not None:
            return window
    window = parse_window(settings.get(SETTING_WINDOW))
    if window is not None:
        return window
    return default_window()


def _local_hour(now: float | None, tz: ZoneInfo | None) -> int:
    """The local hour for ``now`` (now, defaulting to now) in ``tz``."""
    if now is None:
        import time
        now = time.time()
    if tz is None:
        from services.common import household_tz
        try:
            tz = household_tz.zoneinfo()
        except Exception as e:
            log.info(f"[quiet_hours] no household time zone: {type(e).__name__}: {e}")
            return -1  # not quiet: fail open so alerts are not silently lost
    return datetime.fromtimestamp(now, tz).hour


def is_quiet_hours(now: float | None = None, tz: ZoneInfo | None = None, *,
                   window: QuietWindow | None = None,
                   emergency_bypass: bool = False,
                   settings: dict[str, Any] | None = None,
                   person: str | None = None,
                   room: str | None = None) -> bool:
    """Whether ``now`` falls inside the quiet window.

    Returns False (alerts pass through) when ``emergency_bypass`` is set, when
    no usable time zone is known, or when ``now`` is outside the window.

    ``window`` may be passed directly (useful for tests); otherwise it is
    resolved from ``settings`` with the optional ``person``/``room`` overrides.
    """
    if emergency_bypass:
        return False
    if window is None:
        window = resolve_window(settings, person=person, room=room)
    hour = _local_hour(now, tz)
    if hour < 0:
        return False  # no zone known: fail open
    if window.start < window.end:
        # Same-day window, e.g. 8-10.
        return window.start <= hour < window.end
    # Overnight wraparound, e.g. 22-7: quiet from 22:00 through midnight to 07:00.
    return hour >= window.start or hour < window.end


def aiohttp_timeout() -> Any:
    """Shared client timeout for the quiet-hours settings read."""
    import aiohttp

    return aiohttp.ClientTimeout(total=5.0)


async def fetch_settings(session: Any) -> dict[str, str]:
    """Identity's global settings, as ``{key: value}``.

    Callers pass the whole dict to :func:`resolve_window`, which picks out the
    household window and any per-person/per-room overrides. Returns {} when
    Identity cannot be read, so quiet hours degrade to the built-in default.
    """
    from services.common.http import get_client
    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET

    try:
        async with get_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC_URL.rstrip('/')}/api/settings",
                headers={"X-Internal-Secret": INTERNAL_SECRET or ""},
                timeout=aiohttp_timeout(),
            )
            if resp.status != 200:
                return {}
            rows = await resp.json(content_type=None)
    except Exception as e:
        log.info(f"[quiet_hours] could not read household settings: {e}")
        return {}
    return {str(r.get("key")): str(r.get("value") or "")
            for r in (rows or []) if isinstance(r, dict)}
