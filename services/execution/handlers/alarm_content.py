# services/execution/handlers/alarm_content.py
"""Rich alarm content: a validated, ordered sequence that loops until snooze/stop.

A timer may carry an ``alarm_content`` list - ordered items of kind ``weather``,
``calendar``, ``funny``, ``chime``, ``music`` or ``tts``. When an alarm fires with
content configured, the execution service builds the sequence into spoken/chime/music
segments and repeats the whole cycle continuously until the alarm is stopped or
snoozed (``services/execution/alarm_loops.py``). When no content is configured the
classic one-pass alarm sound/TTS behaviour is preserved untouched.

Design rules:

*   Builders never raise. Weather, calendar or Music Assistant being unavailable
    drops that item from the cycle; if *nothing* can be built the cycle degrades to
    the default chime rather than failing the alarm.
*   The funny lines are a curated local list - no external, unvetted calls.
*   Resolution (what the weather *is* today, what is on the calendar) happens per
    cycle through injectable resolvers (``ContentResolvers``) so tests run with no
    real network and the loop stays fresh (the calendar changes during the night,
    the weather forecast refreshes).
"""
from __future__ import annotations

import contextlib
import logging
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger("execution.alarm_content")

#: The content kinds an alarm may sequence, in the order the UI offers them.
CONTENT_KINDS: tuple[str, ...] = ("weather", "calendar", "funny", "chime", "music", "tts")

#: Bounds (the brief: validate bounds/kinds; a cycle must stay speakable in minutes).
MAX_CONTENT_ITEMS = 12
MAX_TTS_TEXT_LEN = 500
MAX_QUERY_LEN = 200

#: Nice display labels for the API/UI (schemas/timers expose these).
KIND_LABELS: dict[str, str] = {
    "weather": "Weather",
    "calendar": "Today's calendar",
    "funny": "Funny message",
    "chime": "Chime",
    "music": "Music",
    "tts": "Custom message",
}

#: Curated, safe, local funny lines for the ``funny`` item. No external calls.
FUNNY_LINES: tuple[str, ...] = (
    "Why did the alarm clock go to the doctor? It was feeling under the weather.",
    "I told my alarm clock a secret. It won't tell... it always spills the beans at 6 AM.",
    "They say early bird catches the worm. I say the worm is asleep and the bird needs to try harder.",
    "Why did the snooze button win a trophy? It has the best defense in the league.",
    "My bed and I are perfect for each other. Unfortunately, the alarm keeps trying to break us up.",
    "I'm not morning people. I'm 'second cup of coffee' people.",
    "The early bird gets the worm, but the second mouse gets the cheese.",
    "Why don't skeletons wake up early? No guts. No spine. And definitely no alarm clock.",
    "Wake up! The word 'later' is not in dictionary... except it is, right after 'lazy'.",
    "I got a robot vacuum for Christmas. Now the floor is cleaner and I am worse at cleaning.",
    "Coffee: because killing people before caffeine is bad form.",
    "Why did the timer fail its test? It couldn't stop in time.",
)


def validate_alarm_content(items: Any) -> tuple[list[dict], str | None]:
    """Validate/normalise an ``alarm_content`` list from a TimerRequest.

    Returns ``(normalised_items, error)``. ``error`` is a clear message when the
    list cannot be used (wrong shape, unknown kind, missing text, out of bounds);
    ``None`` means the list is good (possibly empty when nothing was configured).
    Unknown per-kind option keys are dropped; order is preserved.
    """
    if items is None:
        return [], None
    if not isinstance(items, list):
        return [], "alarm_content must be a list of content items."
    if len(items) > MAX_CONTENT_ITEMS:
        return [], f"alarm_content may have at most {MAX_CONTENT_ITEMS} items."

    normalised: list[dict] = []
    for i, raw in enumerate(items):
        if not isinstance(raw, dict):
            return [], f"alarm_content item {i + 1} must be an object with a 'kind'."
        kind = str(raw.get("kind") or "").strip().lower()
        if kind not in CONTENT_KINDS:
            return [], (
                f"alarm_content item {i + 1} has unknown kind {raw.get('kind')!r}; "
                f"use one of: {', '.join(CONTENT_KINDS)}."
            )
        item: dict = {"kind": kind}
        if kind == "tts":
            text = str(raw.get("text") or "").strip()
            if not text:
                return [], f"alarm_content item {i + 1} (tts) needs a 'text' message."
            if len(text) > MAX_TTS_TEXT_LEN:
                return [], f"alarm_content item {i + 1} (tts) text is too long (max {MAX_TTS_TEXT_LEN} characters)."
            item["text"] = text
        elif kind == "chime":
            sound = str(raw.get("sound") or "").strip()
            if sound:
                item["sound"] = sound[:60]
        elif kind == "music":
            for key in ("query", "playlist", "artist"):
                value = str(raw.get(key) or "").strip()
                if value:
                    item[key] = value[:MAX_QUERY_LEN]
        # weather / calendar / funny take no options.
        normalised.append(item)
    return normalised, None


def content_labels(items: list[dict] | None) -> list[str]:
    """Display labels for a validated sequence (API responses, forms, overlay)."""
    labels: list[str] = []
    for item in items or []:
        kind = str((item or {}).get("kind") or "")
        label = KIND_LABELS.get(kind, kind.title())
        if kind == "chime" and item.get("sound"):
            label = f"Chime ({item['sound']})"
        elif kind == "music":
            source = item.get("playlist") or item.get("artist") or item.get("query")
            if source:
                label = f"Music ({source})"
        elif kind == "tts" and item.get("text"):
            text = item["text"]
            label = f"Custom message ({text[:40]}{'...' if len(text) > 40 else ''})"
        if label not in labels:
            labels.append(label)
    return labels


class ContentResolvers:
    """The per-cycle resolution hooks ``build_cycle`` calls.

    Each returns ``None`` when the source is unavailable (the item is then dropped
    from the cycle). Tests substitute fakes; production wiring lives in
    ``real_resolvers`` below.
    """

    def __init__(
        self,
        weather: Callable[[], Awaitable[str | None]] | None = None,
        calendar: Callable[[], Awaitable[str | None]] | None = None,
        music_uri: Callable[[dict], Awaitable[dict | None]] | None = None,
        funny: Callable[[int], str] | None = None,
    ) -> None:
        self.weather = weather or _no_source
        self.calendar = calendar or _no_source
        self.music_uri = music_uri or _no_music
        self.funny = funny or (lambda cycle_index: FUNNY_LINES[cycle_index % len(FUNNY_LINES)])


async def _no_source() -> None:
    return None


async def _no_music(item: dict) -> None:
    return None


async def build_cycle(
    items: list[dict],
    *,
    resolvers: ContentResolvers,
    cycle_index: int = 0,
    default_sound: str | None = None,
) -> list[dict]:
    """Resolve one pass of the sequence into playable segments.

    Segment shapes (consumed by alarm_loops delivery):

    *   ``{"kind": "speech", "text": str, "source": str}`` - speak this line (TTS).
    *   ``{"kind": "chime", "sound": str | None}`` - the alarm chime (sound preset id).
    *   ``{"kind": "music", "uri": str, "name": str}`` - start/keep this Music Assistant stream.

    Never raises and never returns empty: with nothing available the cycle is the
    default chime, so the alarm always rings *somewhere*.
    """
    segments: list[dict] = []
    for item in items or []:
        kind = str(item.get("kind") or "")
        try:
            if kind == "weather":
                text = await resolvers.weather()
                if text:
                    segments.append({"kind": "speech", "text": text, "source": "weather"})
            elif kind == "calendar":
                text = await resolvers.calendar()
                if text:
                    segments.append({"kind": "speech", "text": text, "source": "calendar"})
            elif kind == "funny":
                segments.append({"kind": "speech", "text": resolvers.funny(cycle_index), "source": "funny"})
            elif kind == "chime":
                segments.append({"kind": "chime", "sound": item.get("sound") or default_sound})
            elif kind == "music":
                music = await resolvers.music_uri(item)
                if music and music.get("uri"):
                    segments.append({"kind": "music", "uri": str(music["uri"]), "name": str(music.get("name") or "")})
            elif kind == "tts":
                text = str(item.get("text") or "").strip()
                if text:
                    segments.append({"kind": "speech", "text": text, "source": "custom"})
        except Exception as e:  # a broken source drops its item, never the alarm
            log.warning("alarm content %s failed: %s: %s", kind, type(e).__name__, e)
    if not segments:
        segments.append({"kind": "chime", "sound": default_sound})
    return segments


# ---------------------------------------------------------------------------
# Production resolvers (real services; every one degrades to None on failure)
# ---------------------------------------------------------------------------


async def _weather_text(user: str) -> str | None:
    """Today's forecast for the person's own place, else the household's."""
    from services.common import weather as wx
    from services.execution import weather as weather_svc

    fc, _personal = await weather_svc.own_forecast(user)
    if not fc:
        fc = await weather_svc.home_forecast()
    if not fc:
        return None
    text = wx.summary_line(fc)
    return text or None


def _today_window(user_context: Any) -> tuple[str, str]:
    """Today's local midnight-to-midnight window as ISO strings (calendar read)."""
    from datetime import datetime, timedelta

    tz = None
    zone_name = getattr(user_context, "timezone", None)
    if zone_name:
        try:
            from zoneinfo import ZoneInfo

            tz = ZoneInfo(zone_name)
        except Exception:
            tz = None
    if tz is None:
        try:
            from services.common import household_tz

            tz = household_tz.zoneinfo()
        except Exception:
            tz = datetime.now().astimezone().tzinfo
    now = datetime.now(tz)
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    return start.isoformat(), end.isoformat()


async def _calendar_text(user_context: Any) -> str | None:
    """Today's events as one spoken line; None when the calendar cannot be read."""
    from services.execution.handlers.calendar import handle_calendar
    from services.execution.schemas import CalendarRequest

    range_start, range_end = _today_window(user_context)
    req = CalendarRequest(
        user_context=user_context,
        action="read",
        range_start=range_start,
        range_end=range_end,
    )
    try:
        result = await handle_calendar(req)
    except Exception as e:
        log.warning("alarm calendar read failed: %s: %s", type(e).__name__, e)
        return None
    if getattr(result, "status", "") != "SUCCESS":
        return None
    events = list(getattr(result, "events", None) or [])
    if not events:
        return "Nothing on the calendar today."

    def _clock(event: dict) -> str:
        raw = str(event.get("start_time") or "")
        if not raw:
            return ""
        try:
            from datetime import datetime

            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                return dt.strftime("%I:%M %p").lstrip("0")
            zone = getattr(user_context, "timezone", None)
            if zone:
                from zoneinfo import ZoneInfo

                with contextlib.suppress(Exception):
                    dt = dt.astimezone(ZoneInfo(zone))
            return dt.strftime("%I:%M %p").lstrip("0")
        except Exception:
            return ""

    named = []
    for event in events[:5]:
        summary = str(event.get("summary") or event.get("title") or "Event").strip() or "Event"
        when = _clock(event)
        named.append(f"{summary} at {when}" if when else summary)
    more = f", and {len(events) - 5} more" if len(events) > 5 else ""
    line = f"Today on your calendar: {'; '.join(named)}{more}."
    return line if len(events) == 1 else f"Today on your calendar: {len(events)} events. " + line


async def _music_uri(item: dict, *, mass_url: str | None, mass_token: str | None,
                     default_source: dict | None) -> dict | None:
    """Resolve a music item to a Music Assistant playable URI (None = unavailable).

    ``item`` may name a playlist, artist or free query; with none of those the
    user's configured default wake source (alarm settings ``music``) is used.
    """
    from services.execution.handlers import mass_client

    if not mass_url or not mass_token:
        return None

    source = item if (item.get("playlist") or item.get("artist") or item.get("query")) else (default_source or {})
    playlist = str(source.get("playlist") or "").strip()
    artist = str(source.get("artist") or "").strip()
    query = str(source.get("query") or "").strip()

    try:
        if playlist:
            for entry in await mass_client.get_playlists(mass_url, mass_token):
                if playlist.lower() in str(entry.get("name") or "").lower() and entry.get("uri"):
                    return {"uri": entry["uri"], "name": entry.get("name") or playlist}
            log.info("alarm music: playlist %r not found in Music Assistant", playlist)
            return None
        if artist:
            results = await mass_client.search(mass_url, mass_token, query=artist, artist=artist, limit=10)
            best = mass_client.best_uri(results)
            if best:
                return {"uri": best[0], "name": artist}
        if query:
            results = await mass_client.search(mass_url, mass_token, query=query, limit=10)
            best = mass_client.best_uri(results)
            if best:
                return {"uri": best[0], "name": query}
            tracks = await mass_client.library_items(mass_url, mass_token, "tracks", query, limit=10)
            best = mass_client.best_uri(tracks)
            if best:
                return {"uri": best[0], "name": query}
    except Exception as e:
        log.warning("alarm music resolution failed: %s: %s", type(e).__name__, e)
    return None


def real_resolvers(*, user: str, user_context: Any, mass_url: str | None = None,
                   mass_token: str | None = None,
                   default_music: dict | None = None) -> ContentResolvers:
    """The production resolver wiring for one alarm (per fired occurrence)."""

    async def weather() -> str | None:
        return await _weather_text(user)

    async def calendar() -> str | None:
        return await _calendar_text(user_context)

    async def music_uri(item: dict) -> dict | None:
        return await _music_uri(item, mass_url=mass_url, mass_token=mass_token, default_source=default_music)

    return ContentResolvers(weather=weather, calendar=calendar, music_uri=music_uri)
