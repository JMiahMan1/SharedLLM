# services/execution/handlers/household_meetings.py
"""Household meetings: an agenda the family gathers around.

A "household meeting" is one planned get-together (a weekly family sync, a
game-night planning session, a chore review). The organiser picks a title, an
agenda, a start, a duration and the invitees; the meeting is stored server
side, becomes a calendar event (the ordinary calendar add, so end time,
description, attendees and a weekly recurrence all ride along) and invites
each invitee through the phone notices ("category meetings") with Join / Can't
make it buttons that answer a push callback back here.

When a conversation token is given, the agenda is posted into that Talk room
as an activity card; when an agenda body is given it is written to the shared
notes service (the "Notes" folder). A recurring meeting repeats weekly on the
weekday asked for; every occurrence keeps the same wall-clock hour in the
household's zone, which is what keeps the reminders honest across a DST change.

An organiser edits by scheduling a new meeting and cancelling the old one (the
UI does both in one tap): the calendar event of a cancelled meeting is deleted
when the meeting recorded its calendar event id, so nothing dangles on the
family's calendar.
"""
from __future__ import annotations

import json
import logging
import re
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import dateparser

from services.common import notify
from services.execution.schemas import ExecutionResult, HouseholdMeetingRequest

log = logging.getLogger("execution.household_meetings")

REDIS_KEY_PREFIX = "household_meeting:"
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")

#: How long before the start a pass still reaches ("it's starting" notices
#: keep using ``once`` keys, so nobody is told twice across restarts).
NOTICE_WINDOW_MIN = 60


# ------------------------------------------------------------------ storage


async def _redis():
    import redis.asyncio as aioredis

    from services.config import REDIS_URL

    return aioredis.from_url(REDIS_URL, decode_responses=True)


async def _save(meeting: dict) -> None:
    r = await _redis()
    await r.set(f"{REDIS_KEY_PREFIX}{meeting.get('id')}", json.dumps(meeting))


async def _load(meeting_id: str) -> dict | None:
    r = await _redis()
    raw = await r.get(f"{REDIS_KEY_PREFIX}{meeting_id}")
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
            meeting = await _load(key[len(REDIS_KEY_PREFIX):])
            if meeting:
                out.append(meeting)
        if cursor == 0:
            break
    return out


async def _forget(meeting_id: str) -> None:
    r = await _redis()
    await r.delete(f"{REDIS_KEY_PREFIX}{meeting_id}")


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


def _meeting_start(meeting: dict) -> datetime | None:
    return _parse_start(str(meeting.get("start_time") or ""))


def _meeting_duration(meeting: dict) -> timedelta:
    try:
        minutes = int(meeting.get("duration_minutes") or 60)
    except (TypeError, ValueError):
        minutes = 60
    return timedelta(minutes=max(15, minutes))


def _repeat_weekday(meeting: dict) -> int | None:
    """The weekday index (0 = Monday) a recurring meeting repeats on."""
    name = str(meeting.get("repeat_weekly_on") or "").strip().lower()
    for index, weekday in enumerate(WEEKDAYS):
        if name.startswith(weekday[:3]):
            return index
    return None


def occurrences(meeting: dict, lo: datetime | None = None, hi: datetime | None = None) -> list[datetime]:
    """The starts of this meeting from ``lo`` (inclusive) to ``hi`` (inclusive).

    A one-off meeting is its single start; a weekly repeating one is every week
    on the asked-for weekday. Each occurrence is rebuilt from the naive wall
    clock in the household's zone and re-attached to that zone, so the family
    gathers at 7 PM every week whether DST is in force or not.
    """
    start = _meeting_start(meeting)
    if start is None:
        return []
    if _repeat_weekday(meeting) is None:
        ahead = (hi is None or start <= hi) and (lo is None or start >= lo)
        return [start] if ahead else []

    from services.execution.handlers.calendar import _get_local_tz

    zone = _get_local_tz()
    naive = start.astimezone(zone).replace(tzinfo=None)
    step = timedelta(weeks=1)
    out: list[datetime] = []
    for week in range(800):  # ~15 years of a weekly meeting, a scan cap only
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


def _meeting_link(meeting: dict, conversation_token: str | None = None) -> dict:
    """The family hub, at the games tab (the meetings live there); a Talk room
    token opens straight into that conversation when one was attached."""
    params: dict[str, Any] = {"tab": "games"}
    if conversation_token:
        params["room"] = str(conversation_token)
    return notify.link("family", **params)


def _when(start: datetime) -> str:
    """``Fri Dec 04, 7:00 PM``: what a phone reads in one blink."""
    return start.strftime("%a %b %d, %I:%M %p")


def household_meeting_invite(user: str, meeting: dict) -> dict:
    """The invite: category meetings, on the family hub, with RSVP buttons.

    ``replace`` drops the meeting's earlier invite notice when the plan changed:
    an edit re-invites everyone, and phones keep only the newest plan.
    """
    start = _meeting_start(meeting)
    link = _meeting_link(meeting, str(meeting.get("conversation_token") or "") or None)
    url = link["href"]
    title = f"Household meeting: {meeting.get('title') or 'the family'}"
    recurring = _repeat_weekday(meeting) is not None
    weekday = WEEKDAYS[_repeat_weekday(meeting) or 0].title() if recurring else ""
    body = (
        f"{meeting.get('title') or 'Family meeting'}"
        + (f" - {_when(start)}" if start else "")
        + f" | {int(meeting.get('duration_minutes') or 60)} min"
        + (f" | every {weekday}" if recurring else "")
        + (f"\n{meeting.get('agenda')}" if meeting.get("agenda") else "")
        + ". Join in or can't make it."
    )
    return notify.notice(
        user,
        "meetings",
        title[:120],
        body[:200],
        link=link,
        tag=f"household_meeting:{meeting.get('id')}"[:120],
        replace=True,
        actions=[
            notify.view_action(url),
            notify.callback_action(
                "Join", "household_meeting_rsvp", {"id": str(meeting.get("id") or ""), "response": "join"}
            ),
            notify.callback_action(
                "Can't make it", "household_meeting_rsvp", {"id": str(meeting.get("id") or ""), "response": "decline"}
            ),
        ],
    )


def household_meeting_card(meeting: dict) -> dict[str, Any]:
    """A Talk-ready agenda card for a scheduled household meeting.

    Pure (no Redis, no network): the organiser, when it is, how long, and the
    RSVP tally. Testable without a backend.
    """
    title = str(meeting.get("title") or "Household meeting")
    start = _meeting_start(meeting)
    recurring = _repeat_weekday(meeting) is not None
    weekday = WEEKDAYS[_repeat_weekday(meeting) or 0].title() if recurring else ""
    detail_parts: list[str] = []
    if start:
        detail_parts.append(_when(start))
    detail_parts.append(f"{int(meeting.get('duration_minutes') or 60)} min")
    if recurring:
        detail_parts.append(f"every {weekday}")
    if meeting.get("agenda"):
        detail_parts.append(str(meeting["agenda"])[:120])

    rsvp = meeting.get("rsvp") or {}
    joined = sum(1 for v in rsvp.values() if str(v) == "join")
    declined = sum(1 for v in rsvp.values() if str(v) == "decline")
    stats: list[dict[str, str]] = [
        {"label": "Organiser", "value": str(meeting.get("organiser") or "")},
        {"label": "When", "value": detail_parts[0] if detail_parts else "Any time"},
        {"label": "RSVP", "value": f"{joined} in, {declined} out"},
    ]
    return {
        "kind": "activity",
        "title": title[:120],
        "detail": " - ".join(detail_parts)[:200],
        "stats": stats,
    }


# ------------------------------------------------------------------- actions


async def handle_household_meetings(req: HouseholdMeetingRequest) -> ExecutionResult:
    action = req.action
    log.info(f"[household-meetings] Action: {action} for user: {req.user_context.user}")
    if action == "create":
        return await _create(req)
    if action == "list":
        return await _list(req)
    if action == "rsvp":
        return await _rsvp(req)
    if action == "cancel":
        return await _cancel(req)
    return ExecutionResult(status="FAILURE", message=f"Unknown household meeting action: {action}", service="household_meetings")


async def _family_members() -> list[str] | None:
    """The household, or None when Identity cannot tell (invites go as given)."""
    import aiohttp

    from services.common.http import get_client

    client = get_client()
    if client is not None:
        return await notify.family_or_none(client=client)
    async with aiohttp.ClientSession() as session:
        return await notify.family_or_none(client=session)


async def _create(req: HouseholdMeetingRequest) -> ExecutionResult:
    organiser = req.user_context.user
    start = _parse_start(req.start_time)
    if start is None:
        return ExecutionResult(
            status="FAILURE", message="start_time is required for a household meeting.", service="household_meetings"
        )
    if start < datetime.now(UTC) - timedelta(minutes=2):
        return ExecutionResult(
            status="FAILURE",
            message="That time already happened; pick a time ahead.",
            service="household_meetings",
        )
    duration = timedelta(minutes=max(15, int(req.duration_minutes or 60)))
    title = (req.title or "").strip() or "Household meeting"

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

    meeting_id = f"hm-{int(time.time() * 1000)}-{re.sub(r'[^a-z0-9]', '', organiser.lower())[:12]}"
    meeting = {
        "id": meeting_id,
        "organiser": organiser,
        "title": title,
        "agenda": (req.agenda or "").strip() or None,
        "start_time": start.isoformat(),
        "duration_minutes": max(15, int(req.duration_minutes or 60)),
        "repeat_weekly_on": (req.repeat_weekly_on or "").strip().lower(),
        "invitees": invitees,
        "rsvp": {},
        "status": "scheduled",
        "conversation_token": (req.conversation_token or "").strip() or None,
        "notes": (req.notes or "").strip() or None,
        "decision": (req.decision or "").strip() or None,
        "created_at": time.time(),
    }

    # The meeting is a calendar event too: the same add path the calendar UI
    # uses, so end time, description, attendees and weekly recurrence apply.
    event = await _add_calendar_event(req, meeting, duration)
    if event.status == "SUCCESS":
        meeting["calendar_event_id"] = (event.detail or {}).get("event_id")
        meeting["calendar_integration"] = req.integration

    await _save(meeting)

    # The agenda rides the shared notes service when a body was given.
    notes_sent = False
    if meeting.get("notes"):
        notes_result = await _write_notes(req, meeting)
        notes_sent = notes_result.status == "SUCCESS"

    # The agenda card lands in the Talk room when a conversation token was given.
    card_posted = False
    if meeting.get("conversation_token"):
        card_result = await _post_agenda_card(req, meeting)
        card_posted = card_result.status == "SUCCESS"

    sent = 0
    for invitee in invitees:
        if await notify.send(household_meeting_invite(invitee, meeting)):
            sent += 1

    parts = [f"Scheduled {title} for {_when(start)}."]
    if sent:
        parts.append(f" Invited {sent} family member{'s' if sent != 1 else ''}.")
    if notes_sent:
        parts.append(" Agenda written to the shared notes.")
    if card_posted:
        parts.append(" Agenda card posted to Talk.")
    return ExecutionResult(
        status="SUCCESS",
        message="".join(parts),
        service="household_meetings",
        detail={
            "id": meeting_id,
            "invites_sent": sent,
            "calendar_event_id": meeting.get("calendar_event_id"),
            "notes_sent": notes_sent,
            "card_posted": card_posted,
            "card": household_meeting_card(meeting),
        },
    )


async def _add_calendar_event(req: HouseholdMeetingRequest, meeting: dict, duration: timedelta):
    from services.execution.handlers import calendar as calendar_handler
    from services.execution.schemas import CalendarRequest

    start = _meeting_start(meeting) or datetime.now(UTC)
    end_time = (start + duration).isoformat()
    return await calendar_handler.handle_calendar(
        CalendarRequest(
            user_context=req.user_context,
            action="add",
            summary=str(meeting.get("title") or ""),
            start_time=str(meeting.get("start_time") or ""),
            end_time=end_time,
            description=meeting.get("agenda"),
            attendees=list(meeting.get("invitees") or []) or None,
            recurrence=str(meeting.get("repeat_weekly_on") or "") or None,
            integration=req.integration,
        )
    )


async def _write_notes(req: HouseholdMeetingRequest, meeting: dict):
    from services.execution.handlers import note as note_handler
    from services.execution.schemas import NoteRequest

    return await note_handler.handle_note(
        NoteRequest(
            user_context=req.user_context,
            action="create",
            title=str(meeting.get("title") or "Household meeting"),
            content=str(meeting.get("notes") or ""),
            category="Notes",
            storage="local",
        )
    )


async def _post_agenda_card(req: HouseholdMeetingRequest, meeting: dict):
    from services.execution.handlers import talk as talk_handler
    from services.execution.schemas import TalkRequest

    card = household_meeting_card(meeting)
    return await talk_handler.handle_talk(
        TalkRequest(
            user_context=req.user_context,
            action="post_card",
            token=str(meeting.get("conversation_token") or ""),
            card_title=str(meeting.get("title") or "Household meeting"),
            card_kind="activity",
            card_detail=str(meeting.get("agenda") or "")[:200] or None,
            card_stats=card.get("stats"),
            message=str(meeting.get("title") or "Household meeting"),
        )
    )


def organiser_of(meeting: dict) -> str:
    return str(meeting.get("organiser") or "")


async def _list(req: HouseholdMeetingRequest) -> ExecutionResult:
    now = datetime.now(UTC)
    meetings: list[dict] = []
    for meeting in await _all():
        if meeting.get("status") != "scheduled":
            continue
        upcoming = occurrences(meeting, lo=now, hi=now + timedelta(days=366))
        enriched = {
            **meeting,
            "next_occurrence": upcoming[0].isoformat() if upcoming else None,
            "card": household_meeting_card(meeting),
        }
        meetings.append(enriched)
    meetings.sort(key=lambda m: m.get("next_occurrence") or str(m.get("start_time") or ""))
    return ExecutionResult(
        status="SUCCESS",
        message=f"Loaded {len(meetings)} household meeting(s).",
        service="household_meetings",
        detail={"meetings": meetings},
    )


async def _rsvp(req: HouseholdMeetingRequest) -> ExecutionResult:
    meeting = await _load(str(req.meeting_id or ""))
    if not meeting:
        return ExecutionResult(status="FAILURE", message="That household meeting no longer exists.", service="household_meetings")
    user = req.user_context.user
    user_lower = str(user or "").strip().lower()
    response = str(req.rsvp or "").strip().lower()
    if response not in ("join", "decline"):
        return ExecutionResult(status="FAILURE", message="rsvp must be 'join' or 'decline'.", service="household_meetings")
    organiser_lower = str(meeting.get("organiser") or "").strip().lower()
    invitees_lower = {str(m or "").strip().lower() for m in (meeting.get("invitees") or [])}
    if user_lower != organiser_lower and user_lower not in invitees_lower:
        return ExecutionResult(
            status="FAILURE", message="Only the invited family members can answer a household meeting.", service="household_meetings"
        )
    meeting.setdefault("rsvp", {})[user_lower] = response
    await _save(meeting)
    message = f"{user} is in, see you there." if response == "join" else f"{user} can't make it."
    return ExecutionResult(
        status="SUCCESS",
        message=message,
        service="household_meetings",
        detail={"meeting_id": meeting.get("id"), "rsvp": meeting.get("rsvp"), "card": household_meeting_card(meeting)},
    )


async def _cancel(req: HouseholdMeetingRequest) -> ExecutionResult:
    meeting = await _load(str(req.meeting_id or ""))
    if not meeting:
        return ExecutionResult(status="FAILURE", message="That household meeting no longer exists.", service="household_meetings")
    if str(req.user_context.user or "").strip().lower() != str(meeting.get("organiser") or "").strip().lower():
        return ExecutionResult(
            status="FAILURE", message="Only the organiser can cancel a household meeting.", service="household_meetings"
        )

    # The calendar event goes with it, when the meeting recorded its id.
    calendar_note = ""
    event_id = str(meeting.get("calendar_event_id") or "")
    if event_id:
        from services.execution.handlers import calendar as calendar_handler
        from services.execution.schemas import CalendarRequest

        removed = await calendar_handler.handle_calendar(
            CalendarRequest(
                user_context=req.user_context,
                action="delete",
                event_id=event_id,
                integration=meeting.get("calendar_integration") or None,
                query=str(meeting.get("title") or ""),
            )
        )
        if removed.status != "SUCCESS":
            calendar_note = " (The calendar event could not be removed.)"

    await _forget(str(meeting["id"]))
    return ExecutionResult(
        status="SUCCESS",
        message=f"Cancelled {meeting.get('title') or 'the household meeting'}." + calendar_note,
        service="household_meetings",
    )
