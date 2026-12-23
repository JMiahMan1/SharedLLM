# tests/unit/test_game_nights.py
"""Family game nights: scheduling, invites, RSVP, reminders, cancellation.

The handler is exercised against fakeredis with ``backend`` calls captured, so
these tests run the real flow (create -> CalendarRequest add -> invites -> RSVP ->
reminders -> cancel -> calendar delete) without a Nextcloud, Skylight or
telemetry behind them.
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import fakeredis.aioredis
import pytest

import services.execution.handlers.calendar as calendar_handler
from services.common import notify
from services.execution.handlers import game_nights as gn
from services.execution.schemas import ExecutionResult, GameNightRequest, UserContext

#: The night that must keep its 7 PM wall clock when DST starts in America/Denver.
DST_START_2027 = "2027-03-14"  # second Sunday of March


# --------------------------------------------------------------------- fixtures


@pytest.fixture(autouse=True)
def denver_home(monkeypatch: pytest.MonkeyPatch):
    """The household's zone is pinned, so wall clocks are honest in tests."""
    monkeypatch.setattr(calendar_handler, "LOCAL_TZ_NAME", "America/Denver")


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> fakeredis.aioredis.FakeRedis:
    """A fake redis backing every night record."""
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)

    async def fake_redis():
        return fake

    monkeypatch.setattr(gn, "_redis", fake_redis)
    return fake


class Sent(list):
    """The payloads telemetry accepted, also carrying its once keys."""

    def __init__(self):
        super().__init__()
        self.once_keys: set[str] = set()


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> Sent:
    """Every notice payload ``notify.send`` was called with.

    Telemetry is the deduplicator: a notice carrying a ``once`` key that was
    already delivered is refused (send answers False), which is exactly what
    keeps a reminder from repeating between our 30-second passes.
    """
    out = Sent()

    async def fake_send(payload: dict) -> bool:
        once = payload.get("once")
        if once:
            if once in out.once_keys:
                return False
            out.once_keys.add(once)
        out.append(payload)
        return True

    monkeypatch.setattr(notify, "send", fake_send)
    return out


@pytest.fixture
def family(monkeypatch: pytest.MonkeyPatch):
    """Identity's family list, replaceable per test."""
    members = ["alex", "kate", "sam", "luna"]

    async def fake_members() -> list[str]:
        return list(members)

    monkeypatch.setattr(gn, "_family_members", fake_members)


@pytest.fixture
def calendar_events(monkeypatch: pytest.MonkeyPatch) -> list:
    """The calendar add/delete requests the night flow builds."""
    seen: list[GameNightRequest] = []

    async def fake_handle_calendar(req) -> ExecutionResult:
        seen.append(req)
        detail = {"event_id": "cal-123"} if req.action == "add" else None
        return ExecutionResult(status="SUCCESS", message="ok", service="calendar", detail=detail)

    monkeypatch.setattr(calendar_handler, "handle_calendar", fake_handle_calendar)
    return seen


def _req(user: str = "alex", **kw) -> GameNightRequest:
    kw.setdefault("start_time", "2027-03-05T19:00:00")  # a Friday evening
    kw.setdefault("invitees", ["kate", "sam"])
    kw.setdefault("duration_minutes", 60)
    return GameNightRequest(user_context=UserContext(user=user, is_admin=user == "alex"), **kw)


def _sends_to(sent: Sent) -> list[str]:
    return [payload.get("user") for payload in sent]


async def _the_night(store) -> dict:
    """The one night record in the fake redis."""
    keys = await store.keys(f"{gn.REDIS_KEY_PREFIX}*")
    assert len(keys) == 1, keys
    return json.loads(await store.get(keys[0]))


# ------------------------------------------------------------------- recurrence


def test_weekly_night_keeps_its_wall_clock_across_dst():
    """A weekly Friday 7 PM plays at 7 PM all March, whatever the offset does."""
    night = {"start_time": "2027-03-05T19:00:00", "repeat_weekly_on": "Friday"}
    lo = datetime(2027, 3, 1, tzinfo=UTC)
    hi = datetime(2027, 3, 25, tzinfo=UTC)
    occurrences = gn.occurrences(night, lo, hi)

    assert [o.strftime("%a") for o in occurrences] == ["Fri", "Fri", "Fri"]
    assert [o.hour for o in occurrences] == [19, 19, 19]
    # DST starts Mar 14: the first two Fridays sit in -07:00, the third in -06:00.
    assert [o.utcoffset() for o in occurrences] == [
        timedelta(hours=-7),
        timedelta(hours=-7),
        timedelta(hours=-6),
    ]
    # 7 PM on Mar 12 never drifted into the DST hour.
    assert occurrences[1].astimezone(UTC).strftime("%Y-%m-%d") < DST_START_2027


def test_one_off_night_occurs_only_at_its_start():
    night = {"start_time": "2027-03-05T19:00:00"}
    lo = datetime(2027, 3, 5, tzinfo=UTC)
    hi = lo + timedelta(days=2)
    inside = gn.occurrences(night, lo, hi)
    assert len(inside) == 1 and inside[0].hour == 19
    # A window after the start sees nothing.
    assert gn.occurrences(night, hi + timedelta(days=1), None) == []


# ----------------------------------------------------------------------- create


@pytest.mark.usefixtures("family", "sent")
async def test_create_schedules_the_night_and_invites_everyone(store, sent, calendar_events):
    req = _req(invitees=["Kate", "SAM", "alex"])  # organiser dropped, case folded
    result = await gn.handle_game_nights(req)

    assert result.status == "SUCCESS", result.message
    assert "Invited 2 family members" in result.message
    # The family got their invite notice; the organiser did not.
    assert _sends_to(sent) == ["kate", "sam"]
    invite = sent[0]
    assert invite["category"] == "games"
    assert "game_night:" in invite["tag"]
    answers = [action for action in invite["actions"] if action.get("type") == "callback"]
    assert [a["callback"] for a in answers] == ["game_night_rsvp", "game_night_rsvp"]
    assert [a["params"]["response"] for a in answers] == ["join", "decline"]
    # The record is stored server side.
    night = await _the_night(store)
    assert night["organiser"] == "alex"
    assert night["invitees"] == ["kate", "sam"]
    assert night["rsvp"] == {} and night["status"] == "scheduled"


@pytest.mark.usefixtures("family")
async def test_create_builds_the_family_calendar_event(store, sent, calendar_events):
    req = _req(game_slug="Dove Dash", title="Dove Dash Saturday Night", integration="nextcloud")
    result = await gn.handle_game_nights(req)

    assert result.status == "SUCCESS", result.message
    assert result.detail["calendar_event_id"] == "cal-123"
    add = calendar_events[0]
    assert add.action == "add"
    assert add.summary == "Dove Dash Saturday Night"
    assert add.integration == "nextcloud"
    assert add.recurrence is None  # a one-off night
    assert add.attendees == ["kate", "sam"]
    # The end arrives from the one hour duration.
    start = datetime.fromisoformat(add.start_time)
    assert datetime.fromisoformat(add.end_time) - start == timedelta(minutes=60)
    # The night remembers the event so a cancel deletes it.
    night = await _the_night(store)
    assert add.start_time == night["start_time"]
    assert night["calendar_event_id"] == "cal-123"
    assert night["calendar_integration"] == "nextcloud"
    # The invite rides on the same flow.
    assert result.detail["invites_sent"] == 2


async def test_create_drops_unknown_invitees(store, sent, monkeypatch, calendar_events):
    async def only_alex_kate() -> list[str]:
        return ["alex", "kate"]

    monkeypatch.setattr(gn, "_family_members", only_alex_kate)
    result = await gn.handle_game_nights(_req(invitees=["Kate", "mysteryGuest"]))
    assert result.status == "SUCCESS" and "Invited 1 family member." in result.message
    assert _sends_to(sent) == ["kate"]


async def test_create_rejects_a_past_start(store, sent, calendar_events):
    result = await gn.handle_game_nights(_req(start_time="2020-01-01T10:00:00"))
    assert result.status == "FAILURE"
    assert "already happened" in result.message
    assert not await store.keys(f"{gn.REDIS_KEY_PREFIX}*")
    assert calendar_events == [] and sent == []


async def test_create_defaults_the_title(store, sent):
    result = await gn.handle_game_nights(_req(title=None, game_slug=None))
    assert "Scheduled Family game time for" in result.message
    result = await gn.handle_game_nights(_req(title=None, game_slug="Dove", start_time="2027-03-06T19:00:00"))
    assert "Scheduled Dove game night for" in result.message


# -------------------------------------------------------------------------- rsvp


@pytest.mark.usefixtures("family")
async def test_rsvp_records_an_answer(store, sent):
    created = await gn.handle_game_nights(_req())
    night_id = created.detail["id"]

    answered = await gn.handle_game_nights(_req("kate", action="rsvp", night_id=night_id, rsvp="join"))
    assert answered.status == "SUCCESS" and "kate is in" in answered.message
    keys = await store.keys("game_night:*")
    night = json.loads(await store.get(keys[0]))
    assert night["rsvp"] == {"kate": "join"}

    out = await gn.handle_game_nights(_req("sam", action="rsvp", night_id=night_id, rsvp="decline"))
    assert out.status == "SUCCESS" and "can't make it" in out.message

    # An outsider cannot answer, a bad answer is refused, a missing night too.
    stranger = await gn.handle_game_nights(_req("luna", action="rsvp", night_id=night_id, rsvp="join"))
    assert stranger.status == "FAILURE" and "invited" in stranger.message.lower()
    bad = await gn.handle_game_nights(_req("kate", action="rsvp", night_id=night_id, rsvp="maybe"))
    assert bad.status == "FAILURE" and "join" in bad.message
    gone = await gn.handle_game_nights(_req("kate", action="rsvp", night_id="gn-none", rsvp="join"))
    assert gone.status == "FAILURE"


# ----------------------------------------------------------------------- cancel


@pytest.mark.usefixtures("family")
async def test_cancel_is_the_organisers_and_removes_the_cal_event(store, sent, calendar_events):
    created = await gn.handle_game_nights(_req(integration="nextcloud"))
    night_id = created.detail["id"]

    refused = await gn.handle_game_nights(_req("kate", action="cancel", night_id=night_id))
    assert refused.status == "FAILURE" and "organiser" in refused.message

    done = await gn.handle_game_nights(_req("alex", action="cancel", night_id=night_id))
    assert done.status == "SUCCESS", done.message
    assert not await store.keys("game_night:*")
    delete = calendar_events[-1]
    assert delete.action == "delete"
    assert delete.event_id == "cal-123"
    assert delete.integration == "nextcloud"

    again = await gn.handle_game_nights(_req("alex", action="cancel", night_id=night_id))
    assert again.status == "FAILURE"


# ------------------------------------------------------------------------- list


@pytest.mark.usefixtures("family")
async def test_list_returns_upcoming_nights_with_next_occurrence(store, sent):
    await gn.handle_game_nights(_req(start_time="2027-03-09T18:00:00", title="Tuesday night"))
    await gn.handle_game_nights(_req(start_time="2027-03-05T19:00:00", title="Friday night"))

    listing = await gn.handle_game_nights(_req(action="list"))
    assert listing.status == "SUCCESS"
    nights = listing.detail["nights"]
    assert [n["title"] for n in nights] == ["Friday night", "Tuesday night"]
    for night in nights:
        assert night["next_occurrence"] and night["next_occurrence"] == night["start_time"]


# --------------------------------------------------------------------- reminders


def _future(minutes: int) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat()


@pytest.mark.usefixtures("family", "calendar_events")
async def test_reminders_fire_once_per_person_per_occurrence(store, sent):
    await gn.handle_game_nights(_req(start_time=_future(8), invitees=["kate", "sam"]))
    sent.clear()  # the invites already went out; only reminders answer now

    now = datetime.now(UTC)
    first = await gn.remind_due(now)
    assert first == 3  # organiser + two invitees
    titles = {payload["title"] for payload in sent}
    assert all(t.startswith("Game time in") for t in titles)
    assert all(payload["priority"] == 3 for payload in sent)

    sent.clear()
    assert await gn.remind_due(now) == 0  # the same pass repeats nothing
    assert await gn.remind_due(now + timedelta(seconds=20)) == 0

    # At the start: "it's starting" reaches the same people, once.
    await gn.remind_due(now + timedelta(minutes=9))
    starting = [payload for payload in sent if payload["title"].startswith("It's starting")]
    assert len(starting) == 3  # one per person
    sent.clear()
    assert await gn.remind_due(now + timedelta(minutes=10)) == 0


@pytest.mark.usefixtures("family", "calendar_events")
async def test_a_declining_invitee_gets_no_reminder(store, sent):
    created = await gn.handle_game_nights(_req(start_time=_future(10)))
    night_id = created.detail["id"]
    await gn.handle_game_nights(_req("sam", action="rsvp", night_id=night_id, rsvp="decline"))

    sent.clear()
    await gn.remind_due(datetime.now(UTC))
    assert sorted(_sends_to(sent)) == ["alex", "kate"]


@pytest.mark.usefixtures("family", "calendar_events")
async def test_starting_notice_carries_the_room_link(store, sent):
    req = _req(start_time=_future(2), room_code="dove-12", invitees=["kate"])
    await gn.handle_game_nights(req)

    now = datetime.now(UTC)
    await gn.remind_due(now)  # the 2-minutes-away reminder
    reminded = [p for p in sent if p["title"].startswith("Game time in")]
    assert reminded, "a reminder notice should fire inside the lead window"
    for payload in reminded:
        query = payload["data"]["link"]["query"]
        assert query["room"] == "DOVE-12" and query["tab"] == "games"

    sent.clear()
    await gn.remind_due(now + timedelta(minutes=3))  # past the start
    starting = [p for p in sent if p["title"].startswith("It's starting")]
    assert starting, "the starting notice should fire at the start"
    assert all(p["data"]["link"]["query"]["room"] == "DOVE-12" for p in starting)


# --------------------------------------------------------------------- opt-out


def test_games_category_honours_the_preference():
    """An invite is a family notice: the games switch silences it like any other."""
    from services.telemetry.notices import KNOWN_CATEGORIES, wanted

    assert "games" in KNOWN_CATEGORIES
    assert wanted({"games": False}, "games", 3) is False
    assert wanted({"games": True}, "games", 3) is True
    assert wanted(None, "games", 3) is True  # readable default: on


# ------------------------------------------------------------ calendar plumbing


async def test_rrule_value_wants_weekly_weekdays_only():
    from services.execution.handlers.calendar import _rrule_value

    assert _rrule_value("weekly:friday") == "FREQ=WEEKLY;BYDAY=FR"
    assert _rrule_value("Weekly: Monday") == "FREQ=WEEKLY;BYDAY=MO"
    assert _rrule_value("friday") is None  # not the weekly:Any form
    assert _rrule_value("daily:friday") is None
    assert _rrule_value(None) is None


def test_attendees_are_family_mailto_lines_with_a_name():
    from services.execution.handlers.calendar import ATTENDEE_DOMAIN, _attendees_value

    values = _attendees_value(["kate"])
    assert len(values) == 1
    assert f"mailto:kate@{ATTENDEE_DOMAIN}" in str(values[0])
    assert values[0].params.get("CN") == "kate"
    assert _attendees_value([]) == [] and _attendees_value(None) == []


# ------------------------------------------------------------------ quiz nights


def test_quiz_teams_normalize_both_shapes():
    """Names become rosters, rosters keep their names, junk is skipped."""
    assert gn._quiz_teams(None) is None
    assert gn._quiz_teams([]) is None
    assert gn._quiz_teams(["Red", "Blue"]) == {
        "Red": {"members": [], "points": 0},
        "Blue": {"members": [], "points": 0},
    }
    assert gn._quiz_teams({"Red": ["Kate", " KATE ", ""], "Blue": ["luna"]}) == {
        "Red": {"members": ["kate"], "points": 0},
        "Blue": {"members": ["luna"], "points": 0},
    }
    # "Red" twice folds into one team, keeping the first spelling; blanks drop.
    assert list(gn._quiz_teams(["Red", " red ", "", "Blue"])) == ["Red", "Blue"]
    # A team with no members at all still counts.


def test_quiz_teams_honour_the_caps():
    teams = gn._quiz_teams([f"Team {i}" for i in range(20)])
    assert len(teams) == gn.QUIZ_MAX_TEAMS
    many = gn._quiz_teams({"Crowd": [f"member{i}" for i in range(50)]})
    assert len(many["Crowd"]["members"]) == gn.QUIZ_MAX_TEAM_MEMBERS


def test_quiz_standings_sort_best_first_and_ties_keep_roster_order():
    teams = {"Red": {"members": [], "points": 2}, "Blue": {"members": ["luna"], "points": 5}}
    assert gn._quiz_standings(teams) == [("Blue (luna)", "5 pts"), ("Red", "2 pts")]
    tied = {"A": {"members": [], "points": 1}, "B": {"members": [], "points": 1}}
    assert gn._quiz_standings(tied) == [("A", "1 pt"), ("B", "1 pt")]


@pytest.mark.usefixtures("family")
async def test_create_schedules_a_quiz_night_with_teams(store, sent, calendar_events):
    req = _req(mode="quiz", teams=["Red", "Blue"], title="Trivia Friday")
    result = await gn.handle_game_nights(req)

    assert result.status == "SUCCESS", result.message
    assert "Scheduled Trivia Friday" in result.message
    night = await _the_night(store)
    assert night["mode"] == "quiz"
    assert night["teams"] == {
        "Red": {"members": [], "points": 0},
        "Blue": {"members": [], "points": 0},
    }
    # The invite says who plays for which side, and the calendar body too.
    invite = sent[0]
    assert "Teams: Red vs Blue" in invite["body"]
    add = calendar_events[0]
    assert add.description == "Teams: Red vs Blue"
    # The create's own card is the team leaderboard, all at zero.
    assert result.detail["card"]["stats"] == [
        {"label": "Red", "value": "0 pts"},
        {"label": "Blue", "value": "0 pts"},
    ]


@pytest.mark.usefixtures("family")
async def test_create_quiz_night_from_a_roster_map(store, sent, calendar_events):
    result = await gn.handle_game_nights(
        _req(teams={"Red": ["Kate"], "Blue": ["sam", "luna"]}, game_slug="trivia")
    )
    assert result.status == "SUCCESS", result.message
    # Teams alone imply the quiz mode; the default title is a quiz night's.
    assert "Scheduled trivia quiz night for" in result.message
    night = await _the_night(store)
    assert night["mode"] == "quiz"
    assert night["teams"]["Red"] == {"members": ["kate"], "points": 0}
    assert night["teams"]["Blue"] == {"members": ["sam", "luna"], "points": 0}
    # The card shows the rosters next to their teams.
    assert [row["label"] for row in result.detail["card"]["stats"]] == ["Red (kate)", "Blue (sam, luna)"]


@pytest.mark.usefixtures("family")
async def test_create_quiz_night_needs_two_teams(store):
    result = await gn.handle_game_nights(_req(mode="quiz", teams=["Solo"]))
    assert result.status == "FAILURE" and "at least 2 teams" in result.message
    assert not await store.keys(f"{gn.REDIS_KEY_PREFIX}*")


async def test_create_rejects_an_unknown_mode(store):
    result = await gn.handle_game_nights(_req(mode="bake-off"))
    assert result.status == "FAILURE" and "Unknown game night mode" in result.message
    assert not await store.keys(f"{gn.REDIS_KEY_PREFIX}*")


@pytest.mark.usefixtures("family")
async def test_score_moves_a_team_and_refreshes_the_card(store):
    created = await gn.handle_game_nights(_req(teams=["Red", "Blue"]))
    night_id = created.detail["id"]

    scored = await gn.handle_game_nights(_req("kate", action="score", night_id=night_id, team="red", points=3))
    assert scored.status == "SUCCESS", scored.message
    assert "Red now on 3 points" in scored.message
    assert scored.detail["card"]["stats"] == [
        {"label": "Red", "value": "3 pts"},
        {"label": "Blue", "value": "0 pts"},
    ]
    night = await _the_night(store)
    assert night["teams"]["Red"]["points"] == 3

    # A second answer stacks onto the same sheet.
    again = await gn.handle_game_nights(_req("sam", action="score", night_id=night_id, team="Blue", points=1))
    assert "Blue now on 1 point." in again.message
    assert [row["label"] for row in again.detail["card"]["stats"]] == ["Red", "Blue"]


@pytest.mark.usefixtures("family")
async def test_a_negative_score_corrects_a_slip(store):
    created = await gn.handle_game_nights(_req(teams=["Red", "Blue"]))
    night_id = created.detail["id"]
    await gn.handle_game_nights(_req(action="score", night_id=night_id, team="Red", points=2))
    fixed = await gn.handle_game_nights(_req(action="score", night_id=night_id, team="Red", points=-1))
    assert fixed.status == "SUCCESS" and "Red back to 1 point." in fixed.message
    night = await _the_night(store)
    assert night["teams"]["Red"]["points"] == 1


@pytest.mark.usefixtures("family")
async def test_score_is_for_players_on_known_teams(store):
    created = await gn.handle_game_nights(_req(teams=["Red", "Blue"]))
    night_id = created.detail["id"]

    outsider = await gn.handle_game_nights(_req("luna", action="score", night_id=night_id, team="Red", points=1))
    assert outsider.status == "FAILURE" and "players" in outsider.message

    mystery = await gn.handle_game_nights(_req(action="score", night_id=night_id, team="Green", points=1))
    assert mystery.status == "FAILURE" and "Red, Blue" in mystery.message

    nothing = await gn.handle_game_nights(_req(action="score", night_id=night_id, team="Red", points=0))
    assert nothing.status == "FAILURE" and "not zero" in nothing.message

    absurd = await gn.handle_game_nights(_req(action="score", night_id=night_id, team="Red", points=999))
    assert absurd.status == "FAILURE" and "-100" in absurd.message


@pytest.mark.usefixtures("family")
async def test_a_plain_night_keeps_no_team_scores(store):
    created = await gn.handle_game_nights(_req(title="Bingo night"))
    result = await gn.handle_game_nights(_req(action="score", night_id=created.detail["id"], team="Red", points=1))
    assert result.status == "FAILURE" and "quiz night" in result.message


@pytest.mark.usefixtures("family")
async def test_leaderboard_answers_with_the_standings_card(store):
    quiz = await gn.handle_game_nights(_req(teams={"Red": ["kate"], "Blue": []}))
    await gn.handle_game_nights(_req(action="score", night_id=quiz.detail["id"], team="Blue", points=2))

    board = await gn.handle_game_nights(_req(action="leaderboard", night_id=quiz.detail["id"]))
    assert board.status == "SUCCESS"
    assert board.detail["card"]["stats"] == [
        {"label": "Blue", "value": "2 pts"},
        {"label": "Red (kate)", "value": "0 pts"},
    ]

    plain = await gn.handle_game_nights(_req(title="Bingo night", invitees=["kate"]))
    board = await gn.handle_game_nights(_req(action="leaderboard", night_id=plain.detail["id"]))
    assert board.detail["card"]["stats"] == [
        {"label": "alex", "value": "Host"},
        {"label": "kate", "value": "Invited"},
    ]

    gone = await gn.handle_game_nights(_req(action="leaderboard", night_id="gn-none"))
    assert gone.status == "FAILURE"
