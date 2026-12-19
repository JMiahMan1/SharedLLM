import types
from datetime import UTC, datetime

from services.execution.handlers.calendar import handle_calendar
from services.execution.schemas import CalendarRequest, UserContext


def _make_event(summary, dt):
    ve = types.SimpleNamespace(
        summary=types.SimpleNamespace(value=summary),
        dtstart=types.SimpleNamespace(value=dt),
    )
    return types.SimpleNamespace(vobject_instance=types.SimpleNamespace(vevent=ve))


def _make_fake_provider(calendars):
    # calendars: list of (url, name, events)
    class FakeProvider:
        def __init__(self, cals):
            self._cals = cals

        def calendar_client(self):
            dav = types.SimpleNamespace()
            principal = types.SimpleNamespace()
            principal.calendars = lambda: [
                types.SimpleNamespace(url=u, name=n) for u, n, _ in self._cals
            ]
            dav.principal = lambda: principal
            return dav

    return FakeProvider(calendars)


def _make_fake_caldav(calendars):
    # Map url -> events for the fake Calendar.search()
    cal_map = {u: evs for u, _, evs in calendars}

    class FakeCaldav:
        class Calendar:
            def __init__(self, client=None, url=None):
                self.url = url

            def search(self, *args, **kwargs):
                return list(cal_map.get(self.url, []))

    return FakeCaldav


async def test_calendar_read_merges_and_sorts_all_calendars():
    now = datetime.now(UTC)
    provider = _make_fake_provider([
        ("https://nc/calA", "Personal", [_make_event("Alpha", now)]),
        ("https://nc/calB", "Work", [_make_event("Beta", now)]),
    ])
    fake_caldav = _make_fake_caldav(provider._cals)

    import unittest.mock as mock

    with mock.patch(
        "services.execution.handlers.calendar.resolve_personal_data_provider",
        return_value=provider,
    ), mock.patch("services.execution.handlers.calendar.caldav", fake_caldav):
        result = await handle_calendar(
            CalendarRequest(user_context=UserContext(user="u1"), action="read")
        )

    assert result.status == "SUCCESS"
    summaries = [e["summary"] for e in (result.events or [])]
    assert "Alpha" in summaries
    assert "Beta" in summaries


async def test_calendar_read_survives_one_failing_calendar():
    now = datetime.now(UTC)

    class FailingCaldav:
        class Calendar:
            def __init__(self, client=None, url=None):
                self.url = url

            def search(self, *args, **kwargs):
                raise RuntimeError("caldav down")

    provider = _make_fake_provider([
        ("https://nc/calA", "Personal", [_make_event("Alpha", now)]),
        ("https://nc/calB", "Work", []),
    ])

    import unittest.mock as mock

    with mock.patch(
        "services.execution.handlers.calendar.resolve_personal_data_provider",
        return_value=provider,
    ), mock.patch("services.execution.handlers.calendar.caldav", FailingCaldav):
        result = await handle_calendar(
            CalendarRequest(user_context=UserContext(user="u1"), action="read")
        )

    assert result.status == "SUCCESS"
    assert len(result.events or []) == 0
    assert "Loaded 0 event(s)." in result.message


async def test_calendar_read_skips_noise_calendars():
    now = datetime.now(UTC)
    provider = _make_fake_provider([
        ("https://nc/birthdays", "Birthdays", [_make_event("Should Skip", now)]),
        ("https://nc/personal", "Personal", [_make_event("Keep", now)]),
    ])
    fake_caldav = _make_fake_caldav(provider._cals)

    import unittest.mock as mock

    with mock.patch(
        "services.execution.handlers.calendar.resolve_personal_data_provider",
        return_value=provider,
    ), mock.patch("services.execution.handlers.calendar.caldav", fake_caldav):
        result = await handle_calendar(
            CalendarRequest(user_context=UserContext(user="u1"), action="read")
        )

    assert result.status == "SUCCESS"
    summaries = [e["summary"] for e in (result.events or [])]
    assert "Keep" in summaries
    assert "Should Skip" not in summaries

async def test_calendar_list_aggregates_all_sources(monkeypatch):
    from services.execution.handlers import calendar as cal

    monkeypatch.setattr(cal, "resolve_personal_data_provider", lambda _ctx: _make_fake_provider([("p", "Personal", [])]))
    monkeypatch.setattr(cal, "caldav", _make_fake_caldav([("p", "Personal", [])]))

    async def integ(_req, _availability=None):
        return [
            {"type": "nextcloud", "enabled": True, "provides_calendar": True},
            {"type": "skylight", "enabled": True, "provides_calendar": True},
            {"type": "ical", "enabled": True, "provides_calendar": True},
        ]

    async def sky_catalog(_req):
        return [{"id": "s1", "display_name": "Family", "name": "Family", "integration": "skylight", "type": "skylight", "capabilities": {"read": True, "write": True, "delete": True}}]

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", integ)
    monkeypatch.setattr(cal, "_skylight_calendar_catalog", sky_catalog)
    req = CalendarRequest(
        user_context=UserContext(user="u1", calendar_settings={"ical_urls": ["https://user:secret@example.com/cal/team.ics?token=abc"]}),
        action="list",
    )
    result = await handle_calendar(req)
    cals = result.detail["calendars"]
    types = {c["type"] for c in cals}
    assert {"nextcloud", "skylight", "ical"} <= types
    assert all("capabilities" in c for c in cals)
    ical = next(c for c in cals if c["type"] == "ical")
    assert "secret" not in str(ical) and "token" not in str(ical)


async def test_calendar_read_filters_calendar_name_and_returns_detail(monkeypatch):
    from services.execution.handlers import calendar as cal

    async def integ(_req, _availability=None):
        return [
            {"type": "nextcloud", "enabled": True, "provides_calendar": True},
            {"type": "skylight", "enabled": True, "provides_calendar": True},
            {"type": "ical", "enabled": False, "provides_calendar": True},
        ]

    now = datetime.now(UTC)
    async def nc(_req, _lo, _hi):
        return [
            {"id": "1", "integration": "nextcloud", "summary": "Work thing", "start_time": now.isoformat(), "end_time": None, "location": None, "calendar": "Work", "all_day": False, "recurring": False, "description": "Details", "attendees": ["a@example.com"], "organizer": "o@example.com", "status": "CONFIRMED", "url": "https://example.com/1", "uid": "1", "rrule": None},
            {"id": "2", "integration": "nextcloud", "summary": "Home thing", "start_time": now.isoformat(), "end_time": None, "location": None, "calendar": "Personal", "all_day": False, "recurring": False},
        ]

    async def empty(*_args, **_kwargs):
        return []

    monkeypatch.setattr(cal, "_resolve_calendar_integrations", integ)
    monkeypatch.setattr(cal, "_read_nextcloud", nc)
    monkeypatch.setattr(cal, "_read_skylight", empty)
    monkeypatch.setattr(cal, "_read_ical", empty)
    req = CalendarRequest(user_context=UserContext(user="u1"), action="read", calendar_name="work")
    result = await handle_calendar(req)
    assert [e["summary"] for e in result.events] == ["Work thing"]
    assert result.events[0]["description"] == "Details"
    assert result.events[0]["attendees"] == ["a@example.com"]
    assert result.detail["calendar_filter"] == "work"
    assert [c.get("display_name") for c in result.detail["calendars"]] == ["Work"]
