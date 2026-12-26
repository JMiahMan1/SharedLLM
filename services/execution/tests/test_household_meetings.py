from datetime import UTC, datetime, timedelta

import pytest

from services.execution.handlers import household_meetings
from services.execution.schemas import HouseholdMeetingRequest, UserContext

#: A fixed day (it was Christmas 2026) made these tests fail from that evening on.
SOON = (datetime.now(UTC) + timedelta(days=2)).replace(microsecond=0).isoformat()


class FakeRedis:
    """In-memory Redis double matching the subset of commands household_meetings uses."""

    def __init__(self):
        self.strings: dict[str, str] = {}

    async def get(self, key):
        return self.strings.get(key)

    async def set(self, key, value, ex=None, nx=False):
        self.strings[key] = value
        return True

    async def delete(self, key):
        self.strings.pop(key, None)
        return 1

    async def scan(self, cursor=0, match="*", count=100):
        prefix = match.rstrip("*")
        keys = [k for k in self.strings if k.startswith(prefix)]
        return 0, keys


@pytest.fixture
def fake_redis():
    return FakeRedis()


@pytest.fixture(autouse=True)
def route_redis_to_fake(monkeypatch, fake_redis):
    async def fake_redis_conn():
        return fake_redis

    monkeypatch.setattr(household_meetings, "_redis", fake_redis_conn)


def user_context(user: str = "alex") -> UserContext:
    return UserContext(user=user, workspace_id="ws")


def meeting(
    meeting_id="hm-1",
    title="Family sync",
    start=SOON,
    duration=60,
    repeat="",
    invitees=None,
    rsvp=None,
    status="scheduled",
    token="talk-room-1",
    agenda="Review the week",
):
    return {
        "id": meeting_id,
        "organiser": "alex",
        "title": title,
        "agenda": agenda,
        "start_time": start,
        "duration_minutes": duration,
        "repeat_weekly_on": repeat,
        "invitees": invitees or ["sam", "mia"],
        "rsvp": rsvp or {},
        "status": status,
        "conversation_token": token,
        "notes": agenda,
        "decision": None,
        "created_at": 1,
    }


# ------------------------------------------------------------------ pure card builder


def test_household_meeting_card_shows_organiser_and_rsvp_tally():
    card = household_meetings.household_meeting_card(
        meeting(title="Family sync", start="2026-12-25T19:00:00-07:00", rsvp={"sam": "join", "mia": "decline"})
    )

    assert card["kind"] == "activity"
    assert card["title"] == "Family sync"
    assert "Dec 25" in (card.get("detail") or "")
    assert "60 min" in (card.get("detail") or "")
    assert card["stats"][0] == {"label": "Organiser", "value": "alex"}
    assert card["stats"][2] == {"label": "RSVP", "value": "1 in, 1 out"}


def test_household_meeting_card_handles_missing_optional_fields():
    card = household_meetings.household_meeting_card({"title": "Sync", "organiser": "mom", "invitees": []})

    assert card["kind"] == "activity"
    assert card["title"] == "Sync"
    assert card["stats"][0] == {"label": "Organiser", "value": "mom"}
    assert card["stats"][2] == {"label": "RSVP", "value": "0 in, 0 out"}


# ------------------------------------------------------------------ pure moments


def test_occurrences_returns_single_start_for_one_off():
    now = datetime.now(UTC)
    m = meeting(start=now.isoformat(), repeat="")
    occ = household_meetings.occurrences(m, lo=now, hi=now + timedelta(days=30))
    assert len(occ) == 1


def test_occurrences_returns_weekly_starts():
    monday = datetime(2026, 12, 21, 19, 0, tzinfo=UTC)
    m = meeting(meeting_id="hm-weekly", start=monday.isoformat(), repeat="monday")
    occ = household_meetings.occurrences(m, lo=monday, hi=monday + timedelta(weeks=3))
    assert len(occ) == 4
    assert [o - occ[0] for o in occ] == [timedelta(0), timedelta(weeks=1), timedelta(weeks=2), timedelta(weeks=3)]


# ------------------------------------------------------------------ pure invite notice


def test_household_meeting_invite_is_category_meetings_with_rsvp_buttons():
    notice = household_meetings.household_meeting_invite("sam", meeting())
    assert notice["category"] == "meetings"
    assert notice["title"].startswith("Household meeting:")
    labels = [a["label"] for a in notice["actions"]]
    assert "Join" in labels and "Can't make it" in labels


# ------------------------------------------------------------------ handler with fakes



async def test_create_stores_meeting_and_runs_side_effects(monkeypatch):
    sent = []

    async def fake_send(note):
        sent.append(note)
        return True

    monkeypatch.setattr(household_meetings.notify, "send", fake_send)

    calendar_calls = []

    async def fake_calendar(req):
        calendar_calls.append(req)
        from services.execution.schemas import ExecutionResult

        return ExecutionResult.ok("added", service="calendar", detail={"event_id": "cal-1"})

    monkeypatch.setattr("services.execution.handlers.calendar.handle_calendar", fake_calendar)

    notes_calls = []

    async def fake_note(req):
        notes_calls.append(req)
        from services.execution.schemas import ExecutionResult

        return ExecutionResult.ok("written", service="note")

    monkeypatch.setattr("services.execution.handlers.note.handle_note", fake_note)

    talk_calls = []

    async def fake_talk(req):
        talk_calls.append(req)
        from services.execution.schemas import ExecutionResult

        return ExecutionResult.ok("posted", service="talk", detail={"card": {}})

    monkeypatch.setattr("services.execution.handlers.talk.handle_talk", fake_talk)

    async def fake_family():
        return ["sam", "mia", "joe"]

    monkeypatch.setattr(household_meetings, "_family_members", fake_family)

    req = HouseholdMeetingRequest(
        user_context=user_context("alex"),
        action="create",
        title="Family sync",
        agenda="Review the week",
        start_time=SOON,
        duration_minutes=60,
        repeat_weekly_on="friday",
        invitees=["sam", "mia", "nobody"],
        notes="Review the week",
        decision=None,
        conversation_token="talk-room-1",
    )

    result = await household_meetings.handle_household_meetings(req)

    assert result.status == "SUCCESS", result.message
    assert result.detail["invites_sent"] == 2  # "nobody" is not a family member
    assert result.detail["notes_sent"] is True
    assert result.detail["card_posted"] is True
    assert result.detail["calendar_event_id"] == "cal-1"

    # The meeting is stored and loadable.
    stored = await household_meetings._load(result.detail["id"])
    assert stored is not None
    assert stored["title"] == "Family sync"
    assert stored["rsvp"] == {}

    # One invite per known invitee.
    assert len(sent) == 2
    assert all(n["category"] == "meetings" for n in sent)

    # Calendar, notes and Talk were each asked once.
    assert len(calendar_calls) == 1
    assert len(notes_calls) == 1
    assert len(talk_calls) == 1


async def test_create_rejects_a_time_that_already_happened():
    req = HouseholdMeetingRequest(
        user_context=user_context("alex"),
        action="create",
        title="Late sync",
        start_time="2020-01-01T12:00:00Z",
    )
    result = await household_meetings.handle_household_meetings(req)
    assert result.status == "FAILURE"
    assert "already happened" in result.message



async def test_create_requires_start_time():
    req = HouseholdMeetingRequest(
        user_context=user_context("alex"),
        action="create",
        title="No time",
    )
    result = await household_meetings.handle_household_meetings(req)
    assert result.status == "FAILURE"
    assert "start_time is required" in result.message



async def test_list_returns_upcoming_meetings():
    await household_meetings._save(meeting(meeting_id="hm-future", start=SOON, title="Future sync"))
    past = meeting(meeting_id="hm-past", start="2020-01-01T12:00:00Z", title="Past sync", status="scheduled")
    await household_meetings._save(past)

    req = HouseholdMeetingRequest(user_context=user_context("alex"), action="list")
    result = await household_meetings.handle_household_meetings(req)

    assert result.status == "SUCCESS"
    titles = [m["title"] for m in result.detail["meetings"]]
    # Mirrors game_nights list: every scheduled meeting is listed, enriched
    # with its next occurrence (None when none is ahead).
    assert "Future sync" in titles
    assert "Past sync" in titles
    future = next(m for m in result.detail["meetings"] if m["title"] == "Future sync")
    assert future["next_occurrence"] is not None
    past = next(m for m in result.detail["meetings"] if m["title"] == "Past sync")
    assert past["next_occurrence"] is None



async def test_rsvp_join_and_decline():
    await household_meetings._save(meeting(rsvp={}))

    req = HouseholdMeetingRequest(user_context=user_context("sam"), action="rsvp", meeting_id="hm-1", rsvp="join")
    result = await household_meetings.handle_household_meetings(req)
    assert result.status == "SUCCESS"
    assert result.detail["rsvp"]["sam"] == "join"

    req2 = HouseholdMeetingRequest(user_context=user_context("Mia"), action="rsvp", meeting_id="hm-1", rsvp="decline")
    result2 = await household_meetings.handle_household_meetings(req2)
    assert result2.status == "SUCCESS"
    assert result2.detail["rsvp"]["mia"] == "decline"



async def test_cancel_only_organiser():
    await household_meetings._save(meeting())

    # A non-organiser cannot cancel.
    req = HouseholdMeetingRequest(user_context=user_context("sam"), action="cancel", meeting_id="hm-1")
    result = await household_meetings.handle_household_meetings(req)
    assert result.status == "FAILURE"
    assert "Only the organiser" in result.message

    # The organiser can cancel and the meeting is forgotten.
    req2 = HouseholdMeetingRequest(user_context=user_context("alex"), action="cancel", meeting_id="hm-1")
    result2 = await household_meetings.handle_household_meetings(req2)
    assert result2.status == "SUCCESS"
    assert await household_meetings._load("hm-1") is None



async def test_unknown_meeting_fails():
    req = HouseholdMeetingRequest(user_context=user_context("alex"), action="rsvp", meeting_id="hm-missing", rsvp="join")
    result = await household_meetings.handle_household_meetings(req)
    assert result.status == "FAILURE"
    assert "no longer exists" in result.message
