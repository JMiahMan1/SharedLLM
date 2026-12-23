# services/execution/handlers/game_nights.py
"""Family game nights: schedule when the family plays, invite, remind.

A "game night" is one planned session of a game (the game slug is optional: a
plain family game time). The organiser (usually a parent, scheduling for the
kids) picks a start, a duration and the invitees; the night is stored server
side, becomes a calendar event (the ordinary calendar add, so end time,
description, attendees and a weekly recurrence all ride along) and invites each
invitee through the phone notices ("category games") with Join / Can't make it
buttons that answer a push callback back here. Fifteen minutes before the start
there is a reminder, and at the start the night itself ("it's starting") with a
room link when the organiser attached one.

A recurring night repeats weekly on the weekday asked for; every occurrence
keeps the same wall-clock hour in the household's zone, which is what makes the
reminders survive a DST change (they fire at 7 PM, not an hour off).

An organiser edits by scheduling a new night and cancelling the old one (the
UI does both in one tap): the calendar event of a cancelled night is deleted
when the night recorded its calendar event id, so nothing dangles on the
family's calendar.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import dateparser

from services.common import notify
from services.execution.schemas import ExecutionResult, GameNightRequest

log = logging.getLogger("execution.game_nights")

REDIS_KEY_PREFIX = "game_night:"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

#: How long before the start the reminder fires ("Game time in 15 min").
INVITE_LEAD_MIN = 15
#: How far behind now a pass still reaches (a restart within the hour keeps
#: delivering the "it's starting" notice of a night nobody answered yet; the
#: ``once`` keys mean nobody is told twice).
NOTICE_WINDOW_MIN = 60

#: A quiz night plays in teams: at least two of them, at most this many.
QUIZ_MIN_TEAMS = 2
QUIZ_MAX_TEAMS = 8
QUIZ_MAX_TEAM_NAME = 24
QUIZ_MAX_TEAM_MEMBERS = 12
#: One score call moves a team by at most this much (a correction is negative).
QUIZ_MAX_POINTS = 100


# ------------------------------------------------------------------ storage


async def _redis():
    import redis.asyncio as aioredis

    from services.config import REDIS_URL

    return aioredis.from_url(REDIS_URL, decode_responses=True)


async def _save(night: dict) -> None:
    r = await _redis()
    await r.set(f"{REDIS_KEY_PREFIX}{night.get('id')}", json.dumps(night))


async def _load(night_id: str) -> dict | None:
    r = await _redis()
    raw = await r.get(f"{REDIS_KEY_PREFIX}{night_id}")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None


async def _all() -> list[dict]:
    r = await _redis()
    cursor = 0
    out: list[dict] = []
    while True:
        cursor, keys = await r.scan(cursor, match=f"{REDIS_KEY_PREFIX}*", count=100)
        for key in keys:
            night = await _load(key[len(REDIS_KEY_PREFIX):])
            if night:
                out.append(night)
        if cursor == 0:
            break
    return out


async def _forget(night_id: str) -> None:
    r = await _redis()
    await r.delete(f"{REDIS_KEY_PREFIX}{night_id}")


# ------------------------------------------------------------------ moments


def _parse_start(value: str | None) -> datetime | None:
    """An event time as an aware datetime in the household's zone."""
    if not value:
        return None
    dt = dateparser.parse(str(value))
    if dt is None:
        return None
    if dt.tzinfo is None:
        from services.execution.handlers.calendar import _localize

        dt = _localize(dt)
    return dt


def _night_start(night: dict) -> datetime | None:
    return _parse_start(str(night.get("start_time") or ""))


def _night_duration(night: dict) -> timedelta:
    try:
        minutes = int(night.get("duration_minutes") or 60)
    except (TypeError, ValueError):
        minutes = 60
    return timedelta(minutes=max(15, minutes))


def _repeat_weekday(night: dict) -> int | None:
    """The weekday index (0 = Monday) a recurring night repeats on."""
    name = str(night.get("repeat_weekly_on") or "").strip().lower()
    for index, weekday in enumerate(WEEKDAYS):
        if name.startswith(weekday[:3]):
            return index
    return None


def _quiz_teams(teams: list[str] | dict[str, list[str]] | None) -> dict[str, dict] | None:
    """The night's quiz teams as ``{name: {"members": [...], "points": 0}}``.

    Both accepted forms normalize to one record: ``["Red", "Blue"]`` for teams
    the family names on the fly, and ``{"Red": ["kate", "sam"]}`` when the
    organiser picked the rosters in advance. Names are unique (the first
    spelling wins), members are lowercase usernames, and anything malformed is
    skipped rather than breaking the night. ``None`` when nothing came in.
    """
    if not teams:
        return None
    if isinstance(teams, dict):
        items = [(str(name), members) for name, members in teams.items()]
    elif isinstance(teams, list):
        items = [(str(name), []) for name in teams]
    else:
        return None

    out: dict[str, dict] = {}
    seen: dict[str, str] = {}  # lowercase name -> stored name
    for raw_name, members in items:
        name = re.sub(r"\s+", " ", str(raw_name or "")).strip()[:QUIZ_MAX_TEAM_NAME]
        if not name:
            continue
        lowered = name.lower()
        if lowered in seen:  # "Red" and "red" are one team
            name = seen[lowered]
            record = out[name]
        else:
            if len(out) >= QUIZ_MAX_TEAMS:
                break
            record = {"members": [], "points": 0}
            out[name] = record
            seen[lowered] = name
        for member in members or []:
            who = str(member or "").strip().lower()
            if who and who not in record["members"] and len(record["members"]) < QUIZ_MAX_TEAM_MEMBERS:
                record["members"].append(who)
    return out or None


def _quiz_names(teams: dict[str, dict] | None) -> list[str]:
    """The team names in their stored (roster) order."""
    return list((teams or {}).keys())


def _quiz_team_line(teams: dict[str, dict] | None) -> str | None:
    """``Teams: Red vs Blue`` -- what an invite or a calendar body reads."""
    names = _quiz_names(teams)
    if not names:
        return None
    shown = " vs ".join(names[:3])
    if len(names) > 3:
        shown += f" +{len(names) - 3} more"
    return f"Teams: {shown}"


def _quiz_standings(teams: dict[str, dict] | None) -> list[tuple[str, str]]:
    """The teams as ``(label, value)`` rows: best first, roster order on ties."""
    rows: list[tuple[str, str]] = []
    for name, info in sorted((teams or {}).items(), key=lambda kv: -int(kv[1].get("points") or 0)):
        members = [str(m) for m in (info.get("members") or [])]
        label = f"{name} ({', '.join(members)})" if members else str(name)
        points = int(info.get("points") or 0)
        rows.append((label[:60], f"{points} pt" if abs(points) == 1 else f"{points} pts"))
    return rows


def occurrences(night: dict, lo: datetime | None = None, hi: datetime | None = None) -> list[datetime]:
    """The starts of this night from ``lo`` (inclusive) to ``hi`` (inclusive).

    A one-off night is its single start; a weekly repeating one is every week on
    the asked-for weekday. Each occurrence is rebuilt from the naive wall clock
    in the household's zone and re-attached to that zone, so the family plays at
    7 PM every week whether DST is in force or not (a plain +7-days on an aware
    datetime would land an hour later once DST starts). The stored start may
    carry any offset (an ISO ``Z``, the writer's own zone): its instant is
    expressed in the household zone first, so the weekday and the hour are the
    household's own.
    """
    start = _night_start(night)
    if start is None:
        return []
    if _repeat_weekday(night) is None:
        ahead = (hi is None or start <= hi) and (lo is None or start >= lo)
        return [start] if ahead else []

    from services.execution.handlers.calendar import _get_local_tz

    zone = _get_local_tz()
    naive = start.astimezone(zone).replace(tzinfo=None)
    step = timedelta(weeks=1)
    out: list[datetime] = []
    for week in range(800):  # ~15 years of a weekly night, a scan cap only
        occ_naive = naive + week * step
        try:
            occ = zone.localize(occ_naive)
        except (OverflowError, ValueError, OSError):
            break
        if hi is not None and occ > hi:
            break
        if lo is None or occ >= lo:
            out.append(occ)
    return out


# ------------------------------------------------------------------ notices


def _game_night_link(night: dict, room_code: str | None = None) -> dict:
    """The games tab, at this game (an attached room opens straight into it)."""
    params: dict[str, Any] = {"tab": "games"}
    if night.get("game_slug"):
        params["play"] = str(night["game_slug"])
    if night.get("game_slug") == "scripture_memory" and night.get("set_id"):
        params["set_id"] = str(night["set_id"])
    if room_code:
        params["room"] = str(room_code)
    return notify.link("family", **params)


def _when(start: datetime) -> str:
    """``Fri Dec 04, 7:00 PM``: what a phone reads in one blink."""
    return start.strftime("%a %b %d, %I:%M %p")


def game_night_invite(user: str, night: dict) -> dict:
    """The invite: category games, on the game's page, with RSVP buttons.

    ``replace`` drops the night's earlier invite notice when the plan changed:
    an edit re-invites everyone, and phones keep only the newest plan.
    """
    slug = str(night.get("game_slug") or "")
    start = _night_start(night)
    link = _game_night_link(night)
    url = link["href"]
    title = f"Game night: {night.get('title') or slug or 'the family'}"
    recurring = _repeat_weekday(night) is not None
    weekday = WEEKDAYS[_repeat_weekday(night) or 0].title() if recurring else ""
    team_line = _quiz_team_line(night.get("teams"))
    body = (
        f"{night.get('title') or (slug or 'Family game time')}"
        + (f" - {_when(start)}" if start else "")
        + f" | {int(night.get('duration_minutes') or 60)} min"
        + (f" | every {weekday}" if recurring else "")
        + (f" | {team_line}" if team_line else "")
        + ". Join in or can't make it."
    )
    return notify.notice(
        user,
        "games",
        title[:120],
        body[:200],
        link=link,
        tag=f"game_night:{night.get('id')}"[:120],
        replace=True,
        actions=[
            notify.view_action(url),
            notify.callback_action("Join", "game_night_rsvp", {"id": str(night.get("id") or ""), "response": "join"}),
            notify.callback_action("Can't make it", "game_night_rsvp", {"id": str(night.get("id") or ""), "response": "decline"}),
        ],
    )


def game_night_due(user: str, night: dict, occurrence: datetime, now_utc: datetime) -> dict | None:
    """The notice an occurrence of a night is due for: the reminder, then the start.

    The ``once`` keys carry the occurrence's own start, so a weekly night is
    reminded every week instead of once for the life of the record.
    """
    slug = str(night.get("game_slug") or "")
    name = str(night.get("title") or slug or "family game time")
    link = _game_night_link(night, room_code=str(night.get("room_code") or "") or None)
    url = link["href"]
    key = f"game_night:{night.get('id')}:{occurrence.astimezone(UTC).isoformat()}:{user}"
    minutes_to_start = (occurrence - now_utc).total_seconds() / 60
    data: dict[str, Any] = {"start_time": night.get("start_time"), "game_slug": slug}
    if slug == "scripture_memory" and night.get("set_id"):
        data["set_id"] = night["set_id"]
    if 0 < minutes_to_start <= INVITE_LEAD_MIN:
        mins = max(1, round(minutes_to_start))
        return notify.notice(
            user,
            "games",
            f"Game time in {mins} min"[:120],
            f"{name} - {_when(occurrence)}."[:200],
            link=link,
            data=data,
            priority=3,
            once=f"{key}:remind"[:200],
            actions=[notify.view_action(url)],
        )
    if minutes_to_start <= 0:
        return notify.notice(
            user,
            "games",
            f"It's starting: {name}"[:120],
            f"{int(_night_duration(night).total_seconds() // 60)} min, jump in."[:200],
            link=link,
            data=data,
            priority=3,
            once=f"{key}:start"[:200],
            actions=[notify.view_action(url)],
        )
    return None


# ------------------------------------------------------------------- actions


async def handle_game_nights(req: GameNightRequest) -> ExecutionResult:
    action = req.action
    log.info(f"[game-nights] Action: {action} for user: {req.user_context.user}")
    if action == "create":
        return await _create(req)
    if action == "list":
        return await _list(req)
    if action == "rsvp":
        return await _rsvp(req)
    if action == "cancel":
        return await _cancel(req)
    if action == "score":
        return await _score(req)
    if action == "leaderboard":
        return await _leaderboard(req)
    return ExecutionResult(status="FAILURE", message=f"Unknown game night action: {action}", service="game_nights")


async def _family_members() -> list[str] | None:
    """The household, or None when Identity cannot tell (invites go as given)."""
    import aiohttp

    from services.common.http import get_client

    client = get_client()
    if client is None:
        client = aiohttp.ClientSession()
    return await notify.family_or_none(client=client)


async def _create(req: GameNightRequest) -> ExecutionResult:
    organiser = req.user_context.user
    start = _parse_start(req.start_time)
    if start is None:
        return ExecutionResult(status="FAILURE", message="start_time is required for a game night.", service="game_nights")
    if start < datetime.now(UTC) - timedelta(minutes=2):
        return ExecutionResult(status="FAILURE", message="That time already happened; pick a time ahead.", service="game_nights")
    duration = timedelta(minutes=max(15, int(req.duration_minutes or 60)))

    # A quiz night plays in teams: naming any team makes the night one, an
    # explicit unknown mode is refused, and a quiz needs its teams.
    mode = str(req.mode or "").strip().lower()
    if mode and mode != "quiz":
        return ExecutionResult(status="FAILURE", message=f"Unknown game night mode: {req.mode}. Use 'quiz'.", service="game_nights")
    teams = _quiz_teams(req.teams)
    is_quiz = mode == "quiz" or teams is not None
    if is_quiz and (teams is None or len(teams) < QUIZ_MIN_TEAMS):
        return ExecutionResult(
            status="FAILURE",
            message=f"A quiz night needs at least {QUIZ_MIN_TEAMS} teams, e.g. ['Red', 'Blue'].",
            service="game_nights",
        )

    if is_quiz:
        title = (req.title or "").strip() or (f"{req.game_slug} quiz night" if req.game_slug else "Family quiz night")
    else:
        title = (req.title or "").strip() or (f"{req.game_slug} game night" if req.game_slug else "Family game time")

    # Who is invited: family member usernames, presentable and real. Unknown
    # names are dropped when Identity can tell; the family list may be offline
    # (rare), when we invite everyone whose name came in.
    invitees: list[str] = []
    for name in req.invitees or []:
        member = str(name or "").strip().lower()
        if member and member not in invitees and member != organiser:
            invitees.append(member)
    known = await _family_members()
    if known is not None:
        known_set = {member.lower() for member in known}
        invitees = [member for member in invitees if member in known_set]

    night_id = f"gn-{int(time.time() * 1000)}-{re.sub(r'[^a-z0-9]', '', organiser.lower())[:12]}"
    night = {
        "id": night_id,
        "organiser": organiser,
        "game_slug": (req.game_slug or "").strip().lower() or None,
        "title": title,
        "start_time": start.isoformat(),
        "duration_minutes": max(15, int(req.duration_minutes or 60)),
        "repeat_weekly_on": (req.repeat_weekly_on or "").strip().lower(),
        "invitees": invitees,
        "rsvp": {},
        "status": "scheduled",
        "description": (req.description or "").strip() or None,
        "room_code": (req.room_code or "").strip().upper() or None,
        "created_at": time.time(),
        "mode": "quiz" if is_quiz else None,
        "teams": teams,
    }

    # A quiz night's teams belong on the calendar body too, so the family walks
    # in knowing who plays for which team (the organiser's text always wins).
    if is_quiz and not night["description"]:
        night["description"] = _quiz_team_line(teams)

    # For scripture_memory game nights, store the memory set ID
    if night["game_slug"] == "scripture_memory":
        if not req.set_id:
            return ExecutionResult(status="FAILURE", message="scripture_memory game nights require a set_id (memory set).", service="game_nights")
        night["set_id"] = req.set_id.strip().lower()

    # The night is a calendar event too: the same add path the calendar UI
    # uses, so end time, description, attendees and weekly recurrence apply.
    event = await _add_calendar_event(req, night, duration)
    if event.status == "SUCCESS":
        night["calendar_event_id"] = (event.detail or {}).get("event_id")
        night["calendar_integration"] = req.integration

    await _save(night)

    sent = 0
    for invitee in invitees:
        if await notify.send(game_night_invite(invitee, night)):
            sent += 1
    return ExecutionResult(
        status="SUCCESS",
        message=f"Scheduled {title} for {_when(start)}."
        + (f" Invited {sent} family member{'s' if sent != 1 else ''}." if sent else ""),
        service="game_nights",
        detail={
            "id": night_id,
            "invites_sent": sent,
            "calendar_event_id": night.get("calendar_event_id"),
            "card": game_night_leaderboard_card(night),
        },
    )


async def _add_calendar_event(req: GameNightRequest, night: dict, duration: timedelta):
    from services.execution.handlers import calendar as calendar_handler
    from services.execution.schemas import CalendarRequest

    start = _night_start(night) or datetime.now(UTC)
    end_time = (start + duration).isoformat()
    return await calendar_handler.handle_calendar(
        CalendarRequest(
            user_context=req.user_context,
            action="add",
            summary=str(night.get("title") or ""),
            start_time=str(night.get("start_time") or ""),
            end_time=end_time,
            description=night.get("description"),
            attendees=list(night.get("invitees") or []) or None,
            recurrence=str(night.get("repeat_weekly_on") or "") or None,
            integration=req.integration,
        )
    )


def organiser_of(night: dict) -> str:
    return str(night.get("organiser") or "")


def game_night_leaderboard_card(night: dict) -> dict[str, Any]:
    """A Talk leaderboard/standings card for a scheduled game night.

    A quiz night's standings are its teams and their points (best first); a
    plain night's are the organiser and invited family members with their RSVP
    status. Either way the card can be posted into Talk as a card.
    """
    from services.execution.handlers.family_games import leaderboard_card

    title = str(night.get("title") or "Family game time")
    start = _night_start(night)
    recurring = _repeat_weekday(night) is not None
    weekday = WEEKDAYS[_repeat_weekday(night) or 0].title() if recurring else ""
    detail_parts = []
    if start:
        detail_parts.append(_when(start))
    detail_parts.append(f"{int(night.get('duration_minutes') or 60)} min")
    if recurring:
        detail_parts.append(f"every {weekday}")
    slug = str(night.get("game_slug") or "").strip()
    if slug:
        detail_parts.append(slug)
    team_line = _quiz_team_line(night.get("teams"))
    if night.get("mode") == "quiz" and team_line:
        detail_parts.append(team_line)

    rsvp = night.get("rsvp") or {}
    standings: list[tuple[str, str]] = []
    organiser = str(night.get("organiser") or "").strip()
    if organiser:
        status = "Joined" if rsvp.get(organiser) == "join" else "Host"
        standings.append((organiser, status))
    for invitee in night.get("invitees") or []:
        name = str(invitee or "").strip()
        if not name or name == organiser:
            continue
        answer = str(rsvp.get(name) or "")
        if answer == "join":
            label = "Joined"
        elif answer == "decline":
            label = "Can't make it"
        else:
            label = "Invited"
        standings.append((name, label))

    # A quiz night's teams are the standings; without them (a record made
    # before the teams survived) the RSVP rows still show.
    if night.get("mode") == "quiz" and night.get("teams"):
        standings = _quiz_standings(night.get("teams"))

    return leaderboard_card(title, detail=" - ".join(detail_parts), standings=standings)


async def _list(req: GameNightRequest) -> ExecutionResult:
    now = datetime.now(UTC)
    nights: list[dict] = []
    for night in await _all():
        if night.get("status") != "scheduled":
            continue
        upcoming = occurrences(night, lo=now, hi=now + timedelta(days=366))
        enriched = {
            **night,
            "next_occurrence": upcoming[0].isoformat() if upcoming else None,
            "card": game_night_leaderboard_card(night),
        }
        nights.append(enriched)
    nights.sort(key=lambda n: n.get("next_occurrence") or str(n.get("start_time") or ""))
    return ExecutionResult(
        status="SUCCESS",
        message=f"Loaded {len(nights)} game night(s).",
        service="game_nights",
        detail={"nights": nights},
    )


async def _rsvp(req: GameNightRequest) -> ExecutionResult:
    night = await _load(str(req.night_id or ""))
    if not night:
        return ExecutionResult(status="FAILURE", message="That game night no longer exists.", service="game_nights")
    user = req.user_context.user
    response = str(req.rsvp or "").strip().lower()
    if response not in ("join", "decline"):
        return ExecutionResult(status="FAILURE", message="rsvp must be 'join' or 'decline'.", service="game_nights")
    if user != night.get("organiser") and user not in (night.get("invitees") or []):
        return ExecutionResult(status="FAILURE", message="Only the invited family members can answer a game night.", service="game_nights")
    night.setdefault("rsvp", {})[user] = response
    await _save(night)
    message = f"{user} is in, see you there." if response == "join" else f"{user} can't make it."
    return ExecutionResult(
        status="SUCCESS",
        message=message,
        service="game_nights",
        detail={"night_id": night.get("id"), "rsvp": night.get("rsvp"), "card": game_night_leaderboard_card(night)},
    )


async def _cancel(req: GameNightRequest) -> ExecutionResult:
    night = await _load(str(req.night_id or ""))
    if not night:
        return ExecutionResult(status="FAILURE", message="That game night no longer exists.", service="game_nights")
    if req.user_context.user != night.get("organiser"):
        return ExecutionResult(status="FAILURE", message="Only the organiser can cancel a game night.", service="game_nights")

    # The calendar event goes with it, when the night recorded its id.
    calendar_note = ""
    event_id = str(night.get("calendar_event_id") or "")
    if event_id:
        from services.execution.handlers import calendar as calendar_handler
        from services.execution.schemas import CalendarRequest

        removed = await calendar_handler.handle_calendar(
            CalendarRequest(
                user_context=req.user_context,
                action="delete",
                event_id=event_id,
                integration=night.get("calendar_integration") or None,
                query=str(night.get("title") or ""),
            )
        )
        if removed.status != "SUCCESS":
            calendar_note = " (The calendar event could not be removed.)"

    await _forget(str(night["id"]))
    return ExecutionResult(
        status="SUCCESS",
        message=f"Cancelled {night.get('title') or 'the game night'}." + calendar_note,
        service="game_nights",
    )


async def _score(req: GameNightRequest) -> ExecutionResult:
    """Add (or take back) a quiz night's team points, collaboratively.

    Any player on the night (the organiser or an invitee) scores a team -- the
    room calls out a right answer, anyone taps it onto that team's sheet. A
    negative score corrects a slip; zero moves nothing and is refused.
    """
    night = await _load(str(req.night_id or ""))
    if not night:
        return ExecutionResult(status="FAILURE", message="That game night no longer exists.", service="game_nights")
    if night.get("mode") != "quiz":
        return ExecutionResult(status="FAILURE", message="Only a quiz night keeps team scores.", service="game_nights")
    user_lower = str(req.user_context.user or "").strip().lower()
    organiser_lower = str(night.get("organiser") or "").strip().lower()
    invitees_lower = {str(m or "").strip().lower() for m in (night.get("invitees") or [])}
    if user_lower != organiser_lower and user_lower not in invitees_lower:
        return ExecutionResult(status="FAILURE", message="Only the quiz-night players can score a team.", service="game_nights")

    asked = str(req.team or "").strip()
    teams = night.get("teams") or {}
    stored = None
    if asked:
        for name in teams:
            if name.lower() == asked.lower():
                stored = name
                break
    if not stored:
        return ExecutionResult(
            status="FAILURE",
            message=f"Pick a team that is playing: {', '.join(_quiz_names(teams)) or 'none are set'}.",
            service="game_nights",
        )

    try:
        points = int(req.points)
    except (TypeError, ValueError):
        points = 0
    if points == 0 or abs(points) > QUIZ_MAX_POINTS:
        return ExecutionResult(
            status="FAILURE",
            message=f"points must be a whole number between -{QUIZ_MAX_POINTS} and {QUIZ_MAX_POINTS}, but not zero.",
            service="game_nights",
        )

    teams[stored]["points"] = int(teams[stored].get("points") or 0) + points
    await _save(night)
    total = int(teams[stored]["points"])
    direction = "now on" if points > 0 else "back to"
    return ExecutionResult(
        status="SUCCESS",
        message=f"{stored} {direction} {total} point{'s' if abs(total) != 1 else ''}.",
        service="game_nights",
        detail={"night_id": night.get("id"), "team": stored, "points": total, "card": game_night_leaderboard_card(night)},
    )


async def _leaderboard(req: GameNightRequest) -> ExecutionResult:
    """The night's standings card: a quiz night's teams, else the RSVPs."""
    night = await _load(str(req.night_id or ""))
    if not night:
        return ExecutionResult(status="FAILURE", message="That game night no longer exists.", service="game_nights")
    return ExecutionResult(
        status="SUCCESS",
        message=f"Standings for {night.get('title') or 'the game night'}.",
        service="game_nights",
        detail={"night_id": night.get("id"), "card": game_night_leaderboard_card(night)},
    )


# ------------------------------------------------------------------ reminders


def _recipients(night: dict) -> list[str]:
    """Who a reminder or a start reaches: the organiser and everyone invited
    who has not bowed out."""
    out = {str(night.get("organiser") or "")}
    out.update(str(invitee) for invitee in night.get("invitees") or [])
    for user, response in (night.get("rsvp") or {}).items():
        if str(response) == "decline":
            out.discard(str(user))
    return sorted(u for u in out if u)


async def remind_due(now_utc: datetime | None = None) -> int:
    """One round over the household's game nights; returns how many went out.

    A night reaches its notice twice: fifteen minutes before the start ("Game
    time in 15 min") and at the start itself ("It's starting"), each exactly
    once per occurrence. A recurring night's occurrences share one record, and
    its wall-clock hour survives the DST change (see ``occurrences``).
    """
    now_utc = now_utc or datetime.now(UTC)
    sent = 0
    for night in await _all():
        if night.get("status") != "scheduled":
            continue
        window = occurrences(
            night,
            lo=now_utc - timedelta(minutes=NOTICE_WINDOW_MIN),
            hi=now_utc + timedelta(minutes=INVITE_LEAD_MIN),
        )
        for occurrence in window:
            for user in _recipients(night):
                note = game_night_due(user, night, occurrence, now_utc)
                if not note:
                    continue
                note["user"] = user
                if await notify.send(note):
                    sent += 1
                    log.info(f"[game-nights] {user}: {note['title']}")
    return sent


async def game_night_loop() -> None:
    while True:
        await asyncio.sleep(30)
        try:
            await remind_due()
        except Exception as e:  # keep looping, but never fail silently
            log.warning(f"[game-nights] pass failed: {type(e).__name__}: {e}")
