"""The household's video policy, read from Identity settings.

Every value the Videos app obeys is an Identity setting an admin can change in
the UI (docs/VIDEO_APP_PLAN.md, "Decisions to make"); nothing is hardcoded per
household and there is no silent fallback chain. A setting Identity cannot
answer for is logged and answered with the seeded default, so a missing
Identity never turns into a different policy -- it turns into the documented
one, and the log says which source was used.

Settings read (all seeded in ``services/identity/models.py``):

============================  =========  ==========================================
key                           default    meaning
============================  =========  ==========================================
``video_platforms``           youtube    comma separated enabled platform keys
``video_cache_quality``       720p       default quality for "Save offline"
``video_cache_quota_mb``      20480      household cache budget in megabytes
``video_user_cache_quota_mb`` 5120       one person's share of that budget
``video_cache_terms_ack``     false      admin has accepted the legal posture
``video_kids_approve``        true       a child's request needs a parent
``video_upload_notifications`` off       off | digest | immediate
``video_feed_interval_s``     900        how often the refresh worker runs
============================  =========  ==========================================
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import aiohttp

from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET
from services.video import platforms

log = logging.getLogger("video.settings")

#: How long a read settings answer is reused, so a feed of pages does not ask
#: Identity once per row.
_CACHE_TTL_S = 30.0
_cache: tuple[float, dict[str, str]] | None = None

#: The qualities "Save offline" offers, lowest first.
QUALITIES = ("audio", "360p", "480p", "720p", "1080p")
DEFAULT_QUALITY = "720p"

#: What a new-upload notification does (decision 8). The feed is always
#: chronological and in-app; this only decides whether a push is also sent.
NOTIFICATION_MODES = ("off", "digest", "immediate")
DEFAULT_NOTIFICATIONS = "off"


def reset_cache() -> None:
    """Drop the cached settings (tests, and after an admin changes one)."""
    global _cache
    _cache = None


async def _read_settings() -> dict[str, str]:
    """Every Identity setting as {key: value}, or {} when Identity is unreachable."""
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < _CACHE_TTL_S:
        return _cache[1]
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as client, client.get(
            f"{IDENTITY_SVC_URL}/api/settings", headers={"X-Internal-Secret": INTERNAL_SECRET},
        ) as resp:
            if resp.status != 200:
                log.warning("[video/settings] Identity answered %s reading settings", resp.status)
                entries: list = []
            else:
                entries = await resp.json()
    except Exception as exc:
        log.warning("[video/settings] could not read settings from Identity: %s", exc)
        entries = []
    values = {
        str(e.get("key")): str(e.get("value") or "").strip()
        for e in entries or []
        if isinstance(e, dict) and e.get("key")
    }
    _cache = (now, values)
    return values


def _text(values: dict[str, str], key: str, default: str) -> str:
    value = values.get(key, "")
    if value:
        log.debug("[video/settings] %s came from Identity (%r)", key, value)
        return value
    log.debug("[video/settings] %s is unset; using the seeded default %r", key, default)
    return default


def _number(values: dict[str, str], key: str, default: int) -> int:
    raw = _text(values, key, str(default))
    try:
        return int(float(raw))
    except ValueError:
        log.warning("[video/settings] %s=%r is not a number; using %s", key, raw, default)
        return default


def _flag(values: dict[str, str], key: str, default: bool) -> bool:
    raw = _text(values, key, "true" if default else "false").lower()
    if raw in ("true", "1", "yes", "on"):
        return True
    if raw in ("false", "0", "no", "off"):
        return False
    log.warning("[video/settings] %s=%r is not true or false; using %s", key, raw, default)
    return default


@dataclass(frozen=True)
class VideoSettings:
    """The household's video policy for one read."""

    raw: dict[str, str]
    platform_keys: tuple[str, ...]
    quality: str
    household_quota_mb: int
    user_quota_mb: int
    terms_ack: bool
    kids_approve: bool
    notifications: str
    feed_interval_s: int

    @property
    def adapters(self) -> list[platforms.PlatformAdapter]:
        """The enabled platform adapters, in registry order."""
        return platforms.enabled_adapters(self.raw.get(platforms.ENABLED_SETTING, ""))

    def allows(self, platform_key: str) -> bool:
        """May this platform be searched, followed or cached right now?"""
        return (platform_key or "").lower() in self.platform_keys


async def load() -> VideoSettings:
    """Read the household's video policy from Identity."""
    values = await _read_settings()
    quality = _text(values, "video_cache_quality", DEFAULT_QUALITY).lower()
    if quality not in QUALITIES:
        log.warning("[video/settings] video_cache_quality=%r is not one of %s; using %s",
                    quality, ", ".join(QUALITIES), DEFAULT_QUALITY)
        quality = DEFAULT_QUALITY
    notifications = _text(values, "video_upload_notifications", DEFAULT_NOTIFICATIONS).lower()
    if notifications not in NOTIFICATION_MODES:
        log.warning("[video/settings] video_upload_notifications=%r is not one of %s; using %s",
                    notifications, ", ".join(NOTIFICATION_MODES), DEFAULT_NOTIFICATIONS)
        notifications = DEFAULT_NOTIFICATIONS
    return VideoSettings(
        raw=values,
        platform_keys=tuple(platforms.enabled_keys(values.get(platforms.ENABLED_SETTING, ""))),
        quality=quality,
        household_quota_mb=_number(values, "video_cache_quota_mb", 20480),
        user_quota_mb=_number(values, "video_user_cache_quota_mb", 5120),
        terms_ack=_flag(values, "video_cache_terms_ack", False),
        kids_approve=_flag(values, "video_kids_approve", True),
        notifications=notifications,
        feed_interval_s=max(60, _number(values, "video_feed_interval_s", 900)),
    )
