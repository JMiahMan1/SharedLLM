"""A gentle daily encouragement for family game play (docs/PUSH.md).

Modelled exactly on gateway/beloved_encouragements.py: one warm line a day,
chosen from metadata, inside the person's hour, never in the quiet hours, once
per day per person (a ``once`` key per user per day means a restart never sends
twice). This one points the household at Family Games, the games published to
the family shelf (``FamilyGames``), never the arcade-only board: a favourite or
recommended pick from the shelf's own games, or, when the arcade's live rooms
show family members playing together, an invite to join that room. The
multiplayer invite always wins over a plain suggestion, so an open room (family
members actually playing right now) beats a maybe-play-later idea.

The decision is a pure function (facts, now, preferences in; notice or None out)
so every rule is unit tested without a network, exactly like the couple's.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from services.common import notify

log = logging.getLogger("gateway.games_encouragements")

#: How often the background worker looks.
CHECK_S = 300
#: The quiet hours: no encouragement inside them.
QUIET_START, QUIET_END = 22, 7
#: The hour of day the household is encouraged to play (the person's choice).
DEFAULT_ENCOURAGE_HOUR = 19
#: The category of the notice: the household's games switch (docs/PUSH.md).
GAME_CATEGORY = "games"


def _env_flag(name: str, default: bool) -> bool:
    raw = (os.getenv(name) or "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name}={raw!r} is not on or off (use 1 or 0).")


#: The whole feature, on by default.
ENABLED = _env_flag("GAMES_ENCOURAGEMENTS", True)


@dataclass(frozen=True)
class GameFacts:
    """Everything the decision needs, in metadata only: no content, ever.

    ``prefs`` is ``{user: {encouragements, encourage_hour}}`` for the person the
    decision is about (the household's games notification switch, and the chosen
    hour). ``sent_today`` is the set of users already encouraged today. ``suggestion``
    is the favourite or recommended game to suggest, ``room`` the open multiplayer
    room to invite into (either may be None: neither is due then).
    """

    user: str
    prefs: dict[str, Any]
    sent_today: set[str]
    suggestion: dict[str, Any] | None = None
    room: dict[str, Any] | None = None


def in_quiet_hours(now: float, tz: ZoneInfo) -> bool:
    """Quiet hours per the shared household rule (services/common/quiet_hours.py):
    the configured window, default 10 PM to 7 AM."""
    from services.common import quiet_hours

    return quiet_hours.is_quiet_hours(now=now, tz=tz)


def _in_encourage_hour(now: float, tz: ZoneInfo, hour: int) -> bool:
    """Whether ``now`` is inside the chosen hour (``hour``:00 to ``hour``:59), local time."""
    local = datetime.fromtimestamp(now, tz)
    if in_quiet_hours(now, tz):
        return False
    return local.hour == hour


def _day(now: float, tz: ZoneInfo) -> str:
    return datetime.fromtimestamp(now, tz).strftime("%Y-%m-%d")


def decide(*, facts: GameFacts, now: float, tz: ZoneInfo, token: str = "") -> dict[str, Any] | None:
    """The pure decision: which encouragement or invitation, if any, ``facts.user`` is owed now.

    Returns the notice to send (the ``services.common.notify`` shape), or None when
    nothing is due: quiet hours, outside the chosen hour, already encouraged today,
    the games off, and neither a game to suggest nor a room to join.
    """
    pref = facts.prefs.get(facts.user) or {}
    if not pref.get("encouragements", True):
        return None
    hour = int(pref.get("encourage_hour") or DEFAULT_ENCOURAGE_HOUR)
    if not _in_encourage_hour(now, tz, hour):
        return None
    if facts.user in facts.sent_today:
        return None

    room = facts.room or {}
    if room.get("code") and room.get("game"):
        return _invite_notice(facts.user, room)
    if facts.suggestion:
        return _suggest_notice(facts.user, facts.suggestion, now=now, tz=tz)
    return None


def _invite_notice(user: str, room: dict[str, Any]) -> dict[str, Any]:
    """Invite the person to join the family members already playing (the deep link
    carries the game and the room: /family?tab=games&play=<slug>&room=<CODE>)."""
    slug = str(room.get("game") or "")
    code = str(room.get("code") or "").upper()
    game = str(room.get("title") or slug)
    players = [str(p) for p in (room.get("players") or []) if str(p)]
    who = players[0] if players else "Someone"
    body = f"{who} is playing {game} right now - want to join them?"
    target = notify.link("family", tab="games", play=slug, room=code)
    return notify.notice(
        user, GAME_CATEGORY, f"Play {game}?", body,
        link=target, tag=f"games:invite:{code}", once=f"games:invite:{user}:{code}",
        kind="game_invite", actions=[notify.view_action(target)],
    )


def _suggest_notice(user: str, suggestion: dict[str, Any], *, now: float, tz: ZoneInfo) -> dict[str, Any] | None:
    """Suggest a favourite or recommended game, with the reason that fits the player."""
    game = str(suggestion.get("game") or "")
    if not game:
        game = str(suggestion.get("redirect_to") or "")
    if not game:
        return None
    reason = str(suggestion.get("reason") or "")
    slug = str(suggestion.get("slug") or "")
    target = notify.link("family", tab="games", play=slug) if slug else notify.link("family", tab="games")
    body = f"How about a game of {game}? {reason}".strip() or f"How about a game of {game}?"
    return notify.notice(
        user, GAME_CATEGORY, f"Play {game}?", body,
        link=target, tag=f"games:suggest:{user}", once=f"games:suggest:{user}:{_day(now, tz)}",
        kind="game_suggest", actions=[notify.view_action(target)],
    )


# --- The once-per-day claim ---------------------------------------------------


def _claim_once(r, user: str, today: str) -> bool:
    """Record today's encouragement under a ``once`` key so a restart never sends twice."""
    return bool(r.set(f"games:encourage:{user}:{today}", "1", nx=True, ex=2 * 86400))


def _sent_today(r, user: str, today: str) -> bool:
    try:
        return bool(r.get(f"games:encourage:{user}:{today}"))
    except Exception:
        return False


# --- Helpers -----------------------------------------------------------------


async def _people_directory(client, identity: str, secret: str) -> dict[str, dict[str, Any]] | None:
    import aiohttp

    try:
        async with client.get(f"{identity.rstrip('/')}/api/users", headers={"X-Internal-Secret": secret},
                              timeout=aiohttp.ClientTimeout(total=15)) as resp:
            users = await resp.json(content_type=None) if resp.status == 200 else None
    except (TimeoutError, aiohttp.ClientError) as exc:
        log.warning("[games] encouragements: identity unreachable (%s); skipping this pass", type(exc).__name__)
        return None
    if not isinstance(users, list):
        log.warning("[games] encouragements: identity gave no user list; skipping this pass")
        return None
    return {str(u["username"]): u for u in users if isinstance(u, dict) and u.get("username")}


def _household_tz() -> ZoneInfo | None:
    from services.common import household_tz

    try:
        return household_tz.zoneinfo()
    except household_tz.HouseholdTimeZoneError as exc:
        log.error("[games] encouragements: %s (none until it is set)", exc)
        return None


async def _live_room(client, family_slugs: set[str] | None = None) -> dict[str, Any] | None:
    """The open multiplayer room with family members playing (the arcade's /api/rooms/live),
    or None when nobody is in one (or the arcade cannot say).

    ``family_slugs`` keeps the invite inside Family Games: a room for an
    arcade-only game is not one the family should be nudged into, so it is
    passed over (an arcade that cannot say means no invite at all).
    """
    import aiohttp

    try:
        async with client.get(f"{_arcade_url()}/api/rooms/live", timeout=aiohttp.ClientTimeout(total=6)) as resp:
            if resp.status != 200:
                return None
            body = await resp.json(content_type=None)
    except Exception as exc:
        log.warning("[games] encouragements: live rooms unavailable (%s); skipping the invite", type(exc).__name__)
        return None
    rooms = [r for r in ((body or {}).get("rooms") or []) if isinstance(r, dict) and r.get("code") and r.get("game")]
    if family_slugs is not None:
        rooms = [r for r in rooms if str(r.get("game")) in family_slugs]
    if not rooms:
        return None
    return max(rooms, key=lambda r: len(r.get("players") or []))


async def _family_shelf(client) -> list[dict[str, Any]]:
    """The games published to the family shelf (Family Games), best rated first.

    The same list the family page shows, straight from the arcade's
    ``/api/family/games``: only ``family_state == "published"`` games, ordered
    the way the shelf orders them, so the first entry is the family favourite.
    An arcade that cannot say yields an empty shelf, so a pass without the
    arcade suggests nothing at all.
    """
    import aiohttp

    try:
        async with client.get(f"{_arcade_url()}/api/family/games", timeout=aiohttp.ClientTimeout(total=8)) as resp:
            if resp.status != 200:
                return []
            body = await resp.json(content_type=None)
    except Exception as exc:
        log.warning("[games] encouragements: family shelf unavailable (%s); nothing to suggest", type(exc).__name__)
        return []
    games = [g for g in ((body or {}).get("games") or []) if isinstance(g, dict) and g.get("slug") and g.get("family_state") == "published"]
    seen: set[str] = set()
    out: list[dict[str, Any]] = []
    for game in games:
        slug = str(game["slug"])
        if slug in seen:
            continue
        seen.add(slug)
        rating = game.get("rating") if isinstance(game.get("rating"), dict) else {}
        out.append({
            "slug": slug,
            "title": str(game.get("title") or slug),
            "rating": rating,
        })
    out.sort(key=lambda g: (-float(g["rating"].get("average") or 0), -int(g["rating"].get("count") or 0), str(g["title"]).lower()))
    return out


def _arcade_url() -> str:
    from services.gateway import config

    return str(getattr(config, "ALPACA_ARCADE_URL", "") or "").rstrip("/")


async def _person_prefs(client, identity: str, secret: str, username: str) -> dict[str, Any]:
    """One person's games preference: the household's games notification switch, and the hour."""
    import aiohttp

    pref = {"encouragements": True, "encourage_hour": DEFAULT_ENCOURAGE_HOUR}
    try:
        async with client.get(
            f"{identity.rstrip('/')}/api/internal/push/preferences", params={"username": username},
            headers={"X-Internal-Secret": secret}, timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status == 200:
                data = await resp.json(content_type=None)
                prefs = data.get("preferences") if isinstance(data, dict) else None
                if isinstance(prefs, dict):
                    pref["encouragements"] = bool(prefs.get(GAME_CATEGORY, True))
    except Exception as exc:
        log.warning("[games] encouragements: %s's preferences unreadable (%s); sending anyway",
                    username, type(exc).__name__)
    return {username: pref}


async def _send(user: str, notice: dict[str, Any], *, client, secret: str) -> bool:
    """One encouragement or invitation to one person; never raises (a failed notice is logged)."""
    try:
        return bool(await notify.send(notice, client=client, secret=secret))
    except Exception as exc:
        log.warning("[games] encouragements: %s notice not delivered (%s)", user, type(exc).__name__)
        return False


# --- One pass (the background worker runs it every CHECK_S) -------------------


async def check_once(client, *, identity: str, secret: str, now: float | None = None) -> int:
    """Look at the household once and send the encouragements due. Returns how many went."""
    if not ENABLED:
        return 0
    tz = _household_tz()
    if tz is None:
        return 0
    people = await _people_directory(client, identity, secret)
    if people is None:
        return 0
    try:
        from services.gateway.cache import get_redis

        r = get_redis()
    except Exception as exc:
        log.warning("[games] encouragements: no redis (%s); skipping this pass", type(exc).__name__)
        return 0
    at = time.time() if now is None else now
    day = _day(at, tz)
    sent_today = {m for m in people if _sent_today(r, m, day)}
    shelf = await _family_shelf(client)
    family_slugs = {g["slug"] for g in shelf}
    room = await _live_room(client, family_slugs)
    sent = 0
    for username in sorted(people):
        if username in ("default", "anonymous", "household"):
            continue
        pref = await _person_prefs(client, identity, secret, username)
        suggestion = _household_suggestion(username, day, shelf)
        facts = GameFacts(user=username, prefs=pref, sent_today=set(sent_today), room=room, suggestion=suggestion)
        notice = decide(facts=facts, now=at, tz=tz)
        if not notice:
            continue
        if not await asyncio.to_thread(_claim_once, r, username, day):
            continue
        if await _send(username, notice, client=client, secret=secret):
            sent += 1
            sent_today.add(username)
    return sent


def _household_suggestion(username: str, day: str, shelf: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A favourite or recommended Family Game for this member, from the shelf.

    The shelf's first entry is the family favourite (best rated, the same
    ordering the family page shows); the rest of the shelf rotates per person
    per day so a household is pointed at something different to try, always a
    game the shelf actually lists. An empty shelf (the arcade cannot say, or
    nothing is published) means no suggestion at all.
    """
    if not shelf:
        return None
    index = sum(f"{username}:{day}".encode()) % len(shelf)
    pick = shelf[index]
    favourite = index == 0
    return {
        "slug": pick["slug"],
        "game": pick["title"],
        "kind": "favourite" if favourite else "recommended",
        "reason": "It is the family favourite right now." if favourite else "It could be fun to try together.",
    }
