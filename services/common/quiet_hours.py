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
import time as _time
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
SETTING_SATELLITE_PREFIX = "quiet_hours:satellite:"  # + lowercase username (child's satellite)

#: Household default quiet window: 10 PM to 7 AM (docs/WEATHER.md). Used only
#: when no household override is configured in Identity.
DEFAULT_START = 22
DEFAULT_END = 7

#: How long a cached Identity settings read is considered fresh.
SETTINGS_TTL_S = 30.0

_cache: dict[str, Any] = {"settings": None, "ts": 0.0}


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


def cached_settings() -> dict[str, str] | None:
    """The last Identity settings read, when still fresh, else None."""
    settings = _cache.get("settings")
    ts = float(_cache.get("ts") or 0.0)
    if isinstance(settings, dict) and (_time.monotonic() - ts) <= SETTINGS_TTL_S:
        return settings
    return None


def _store_cache(settings: dict[str, str]) -> dict[str, str]:
    _cache["settings"] = settings
    _cache["ts"] = _time.monotonic()
    return settings


def clear_cache() -> None:
    """Clear the cached settings (used by tests)."""
    _cache["settings"] = None
    _cache["ts"] = 0.0


def resolve_window(settings: dict[str, Any] | None, *,
                   person: str | None = None, room: str | None = None,
                   satellite: str | None = None) -> QuietWindow:
    """Resolve the quiet window in force: per-satellite override (for a child's
    assigned satellite), then per-person override, then per-room override,
    then the household default setting, then the built-in default.

    ``settings`` is Identity's global settings (``{key: value}``). When no
    settings are passed, the fresh TTL cache is consulted so synchronous
    callers honor the household window and overrides. Missing or unreadable
    overrides fall through to the next level, never to a hardcoded household,
    person or room.

    ``satellite`` is the username of the person a voice satellite is assigned
    to (typically a child). When provided, the satellite-specific quiet hours
    are checked first, allowing parents to set stricter quiet windows for
    children's voice devices.
    """
    if settings is None:
        settings = cached_settings()
    settings = settings or {}
    if satellite:
        key = SETTING_SATELLITE_PREFIX + str(satellite).strip().lower()
        window = parse_window(settings.get(key))
        if window is not None:
            return window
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
        now = _time.time()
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
                   room: str | None = None,
                   satellite: str | None = None) -> bool:
    """Whether ``now`` falls inside the quiet window.

    Returns False (alerts pass through) when ``emergency_bypass`` is set, when
    no usable time zone is known, when ``start == end`` (disabled), or when
    ``now`` is outside the window.

    ``window`` may be passed directly (useful for tests); otherwise it is
    resolved from ``settings`` with the optional ``person``/``room``/``satellite``
    overrides. When ``settings`` is not provided, the fresh TTL cache is used.
    """
    if emergency_bypass:
        return False
    if window is None:
        window = resolve_window(settings, person=person, room=room, satellite=satellite)
    if window.start == window.end:
        return False  # start == end means quiet hours are disabled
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


async def fetch_settings(client: Any = None) -> dict[str, str]:
    """Identity's global settings, as ``{key: value}``.

    Callers pass the whole dict to :func:`resolve_window`, which picks out the
    household window and any per-person/per-room overrides. Results are cached
    for a short TTL so synchronous callers (weather, Beloved, games) can honor
    the configured window. When a ``client`` (an aiohttp client/session) is
    provided it is used for the request; otherwise a pooled client is used.
    Returns the last cached settings (or ``{}``) when Identity cannot be read,
    so quiet hours degrade to the built-in default rather than flapping.
    """
    cached = cached_settings()
    if cached is not None:
        return cached

    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET

    headers = {"X-Internal-Secret": INTERNAL_SECRET or ""}
    url = f"{IDENTITY_SVC_URL.rstrip('/')}/api/settings"
    try:
        if client is not None:
            resp = await client.get(url, headers=headers, timeout=aiohttp_timeout())
            if resp.status != 200:
                return _cache.get("settings") or {}
            rows = await resp.json(content_type=None)
        else:
            from services.common.http import get_client

            async with get_client() as owned:
                resp = await owned.get(url, headers=headers, timeout=aiohttp_timeout())
                if resp.status != 200:
                    return _cache.get("settings") or {}
                rows = await resp.json(content_type=None)
    except Exception as e:
        log.info(f"[quiet_hours] could not read household settings: {e}")
        return _cache.get("settings") or {}
    settings = {str(r.get("key")): str(r.get("value") or "")
                for r in (rows or []) if isinstance(r, dict)}
    return _store_cache(settings)
