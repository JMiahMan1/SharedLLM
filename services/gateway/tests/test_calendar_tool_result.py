"""Calendar tool results must give the model event details, not only a count."""

from __future__ import annotations

from typing import Any

from services.gateway import orchestrator
from services.gateway.main import ResolvedCredentials


CALENDAR_RESULT: dict[str, Any] = {
    "status": "SUCCESS",
    "message": "Loaded 1 event(s).",
    "service": "calendar_read",
    "events": [
        {
            "summary": "Dentist",
            "start_time": "2026-12-19T09:00:00",
            "end_time": "2026-12-19T10:00:00",
            "calendar": "Family",
            "location": "Clinic",
            "all_day": False,
            "description": "PRIVATE NOTE SHOULD NOT BE SENT",
            "attendees": ["Private Person"],
            "organizer": "Private Organizer",
        }
    ],
    "detail": {},
}


def test_calendar_result_renders_event_details_without_private_blobs():
    text = orchestrator._format_calendar_result(CALENDAR_RESULT)
    assert "Loaded 1 event(s)." in text
    assert "Dentist" in text
    assert "09:00" in text and "10:00" in text
    assert "Family" in text
    assert "Clinic" in text
    assert "PRIVATE NOTE" not in text
    assert "Private Person" not in text
    assert "Private Organizer" not in text


def test_calendar_result_caps_long_event_lists_and_output():
    events = [
        {
            "summary": f"Event {index} " + "x" * 300,
            "start_time": f"2026-12-19T{index % 24:02d}:00:00",
        }
        for index in range(60)
    ]
    text = orchestrator._format_calendar_result(
        {"status": "SUCCESS", "message": "Loaded 60 event(s).", "events": events}
    )
    assert len(text) < 8100
    assert "characters truncated" in text
    assert "10 more events" in text


def test_calendar_result_without_events_returns_message():
    text = orchestrator._format_calendar_result(
        {"status": "SUCCESS", "message": "Loaded 0 event(s).", "service": "calendar_read", "events": []}
    )
    assert text == "Loaded 0 event(s)."


def test_calendar_list_renders_calendar_names():
    text = orchestrator._format_calendar_result(
        {
            "status": "SUCCESS",
            "message": "Loaded 2 calendar(s).",
            "service": "calendar_list",
            "detail": {"calendars": [{"display_name": "Family"}, {"name": "Work"}]},
        }
    )
    assert "Loaded 2 calendar(s)." in text
    assert "Family" in text and "Work" in text


async def test_calendar_request_returns_event_details_to_the_model(monkeypatch):
    calls: dict[str, Any] = {}

    class FakeResp:
        status = 200

        async def json(self, content_type=None):
            return CALENDAR_RESULT

        async def text(self):
            return ""

    class FakeClient:
        async def post(self, url, **kwargs):
            calls["url"] = url
            calls["json"] = kwargs.get("json")
            return FakeResp()

    class FakeCtx:
        async def __aenter__(self):
            return FakeClient()

        async def __aexit__(self, *exc):
            return False

    async def fake_settings():
        return dict(orchestrator._DEFAULTS)

    monkeypatch.setattr(orchestrator, "get_all_settings", fake_settings)
    monkeypatch.setattr("services.gateway.main.shared_http_client", lambda: FakeCtx())
    creds = ResolvedCredentials(user="test")
    tool_data = {
        "tool": "CalendarRequest",
        "action": "CalendarRequest",
        "sub_action": "read",
        "device_action": "read",
        "payload": {"action": "read"},
    }
    out = await orchestrator._run_single_tool(
        "CalendarRequest", tool_data, "What's on my agenda for today?", creds
    )
    assert calls["url"].endswith("/execute/calendar")
    assert "Dentist" in out
    assert "09:00" in out and "10:00" in out
    assert "Family" in out
    assert "PRIVATE NOTE" not in out
