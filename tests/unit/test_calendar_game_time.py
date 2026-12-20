# tests/unit/test_calendar_game_time.py
"""The calendar add path for family game time: end time, description,
attendees and a simple weekly recurrence, which the game-night flow rides on.

The Nextcloud (CalDAV) path is exercised against a fake personal-data provider
and checked against caldav's own ics serializer; the Skylight path against a
fake Skylight request, documenting the fields its endpoint knows.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from icalendar import Event as ICalendarEvent

import services.execution.handlers.calendar as calendar_handler
from services.execution.schemas import CalendarRequest, UserContext

FAMILY_FAKE_EVENT = "uid-game-time"


@pytest.fixture(autouse=True)
def denver_home(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(calendar_handler, "LOCAL_TZ_NAME", "America/Denver")


def _add_req(**kw) -> CalendarRequest:
    kw.setdefault("user_context", UserContext(user="alex", is_admin=True))
    kw.setdefault("action", "add")
    kw.setdefault("summary", "Family game time")
    kw.setdefault("start_time", "2027-03-05T19:00:00")
    return CalendarRequest(**kw)


class _FakeEvent:
    """What caldav's save_event answers: the stored component, UID inside."""

    def __init__(self):
        component = ICalendarEvent()
        component["UID"] = FAMILY_FAKE_EVENT
        self.icalendar_component = component


class _FakeCalendar:
    name = "Personal"

    def __init__(self, sink: list):
        self._sink = sink

    def save_event(self, **props):
        self._sink.append(props)
        return _FakeEvent()


class _FakeClient:
    def __init__(self, sink: list):
        self._sink = sink

    def principal(self):
        sink = self._sink

        class _Principal:
            def calendars(self):
                return [_FakeCalendar(sink)]

        return _Principal()


class _FakeProvider:
    def __init__(self, sink: list):
        self._sink = sink

    def calendar_client(self):
        return _FakeClient(self._sink)


@pytest.fixture
def nextcloud(monkeypatch: pytest.MonkeyPatch) -> list:
    """A fake personal-data provider whose save_event props are captured."""
    sink: list = []
    monkeypatch.setattr(
        calendar_handler,
        "resolve_personal_data_provider",
        lambda ctx: _FakeProvider(sink),
    )
    return sink


# --------------------------------------------------------------------- nextcloud


async def test_nextcloud_add_carries_every_field_the_family_asked_for(nextcloud):
    req = _add_req(
        end_time="2027-03-05T20:00:00",
        description="Dove Dash in the den; snacks are on Kate.",
        attendees=["kate", "sam"],
        recurrence="weekly:friday",
        integration="nextcloud",
    )
    result = await calendar_handler.handle_calendar(req)

    assert result.status == "SUCCESS", result.message
    saved = nextcloud[0]
    assert saved["summary"] == "Family game time"
    assert saved["description"].startswith("Dove Dash")
    assert saved["rrule"] == "FREQ=WEEKLY;BYDAY=FR"
    assert [str(a) for a in saved["attendee"]] == [
        "mailto:kate@jarvisos.app",
        "mailto:sam@jarvisos.app",
    ]
    assert [a.params["CN"] for a in saved["attendee"]] == ["kate", "sam"]
    # The stable id comes back as the event id.
    assert result.detail == {"event_id": FAMILY_FAKE_EVENT}


async def test_nextcloud_add_keeps_the_one_hour_default(nextcloud):
    result = await calendar_handler.handle_calendar(_add_req())
    assert result.status == "SUCCESS"
    saved = nextcloud[0]
    assert saved["dtend"] - saved["dtstart"] == timedelta(hours=1)
    assert "attendee" not in saved and "rrule" not in saved and "description" not in saved


async def test_the_ics_the_family_reads_carries_attendee_lines():
    from caldav.lib.vcal import create_ical

    from services.execution.handlers.calendar import _attendees_value

    ics = create_ical(
        dtstart=datetime(2027, 3, 5, 19, 0, tzinfo=UTC),
        dtend=datetime(2027, 3, 5, 20, 0, tzinfo=UTC),
        summary="Family game time",
        description="Dove Dash in the den",
        attendee=_attendees_value(["kate", "sam"]),
        rrule="FREQ=WEEKLY;BYDAY=FR",
    )
    assert "RRULE:FREQ=WEEKLY;BYDAY=FR" in ics
    assert "DESCRIPTION:Dove Dash in the den" in ics
    assert ics.count("ATTENDEE;CN=") == 2
    assert "mailto:kate@jarvisos.app" in ics and "mailto:sam@jarvisos.app" in ics


# ---------------------------------------------------------------------- skylight


class _FakeSkylightSession:
    user = "alex"


class _SkylightCapture:
    def __init__(self):
        self.method = None
        self.path = None
        self.body = None

    async def __call__(self, session, method, path, body=None):
        self.method, self.path, self.body = method, path, body
        return {"data": {"id": "sk-77"}}


@pytest.fixture
def skylight(monkeypatch: pytest.MonkeyPatch) -> _SkylightCapture:
    import services.execution.main as execution_main

    capture = _SkylightCapture()

    async def fake_session(user):
        return _FakeSkylightSession()

    # No live identity service in unit tests: Skylight enablement probes and
    # session resolution must not reach out to identity:8001. resolve_first_user
    # returning no creds short-circuits _skylight_configured before any named-user
    # resolution; resolve_internal_user is stubbed too for any other call path.
    async def no_first_user():
        return None

    async def no_internal_user(user_id=None, rag_user=None):
        return None

    monkeypatch.setattr(execution_main, "_get_skylight_session", fake_session)
    monkeypatch.setattr(execution_main, "_skylight_request", capture)
    monkeypatch.setattr(execution_main, "resolve_first_user", no_first_user)
    monkeypatch.setattr(execution_main, "resolve_internal_user", no_internal_user)
    return capture


async def test_skylight_add_uses_its_own_end_time_and_recurrence(skylight):
    req = _add_req(
        end_time="2027-03-05T20:30:00",
        description="Family game night",
        attendees=["kate", "sam"],
        recurrence="weekly:friday",
        integration="skylight",
    )
    result = await calendar_handler.handle_calendar(req)

    assert result.status == "SUCCESS", result.message
    assert result.detail == {"event_id": "sk-77"}
    assert skylight.method == "POST" and skylight.path == "/calendar_events"
    body = skylight.body
    assert body["summary"] == "Family game time"
    assert body["description"] == "Family game night"
    # The asked end wins; a bare add stays at start plus an hour.
    assert datetime.fromisoformat(body["ends_at"]) - datetime.fromisoformat(
        body["starts_at"]
    ) == timedelta(minutes=90)
    assert body["rrule"] == "FREQ=WEEKLY;BYDAY=FR"
    # Documented: Skylight has no attendee field; the notices invite them.
    assert "attendee" not in body and "attendees" not in body


async def test_skylight_add_without_end_stays_one_hour(skylight):
    result = await calendar_handler.handle_calendar(_add_req(integration="skylight"))
    assert result.status == "SUCCESS"
    body = skylight.body
    assert datetime.fromisoformat(body["ends_at"]) - datetime.fromisoformat(
        body["starts_at"]
    ) == timedelta(hours=1)
