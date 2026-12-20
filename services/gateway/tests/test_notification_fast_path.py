"""Notification/weather-warning query fast-path detection and formatting."""

from services.gateway.main import (
    _format_notification_event,
    _is_notification_query,
    _notification_query_kind,
    _notification_query_text,
)


def test_detects_weather_warning_notification_queries():
    assert _is_notification_query("What weather warnings did we get today?")
    assert _is_notification_query("Did we send a Freeze Watch for Northwest Pinal County?")
    assert _is_notification_query("What notifications went out last night?")
    assert _is_notification_query("Why didn't I get that alert?")
    assert _is_notification_query("Show failed notifications")


def test_does_not_hijack_notification_commands():
    assert not _is_notification_query("Remind me to take out the trash")
    assert not _is_notification_query("Notify me when the oven is done")
    assert not _is_notification_query("Send a message to Alex")


def test_extracts_alert_text():
    assert "Freeze Watch" in (_notification_query_text("Did we send a Freeze Watch for Northwest Pinal County?") or "")
    assert _notification_query_kind("What weather warnings did we get today?") == "weather"
    assert _notification_query_kind("Show failed notifications") == "any"


def test_formats_event_with_delivery_status():
    line = _format_notification_event({
        "title": "Freeze Watch for Northwest Pinal County",
        "at": "2026-10-21T12:00:00+00:00",
        "recipients": ["sam"],
        "delivery": {"outbox": True, "ntfy": True, "webpush": 1},
        "data": {"area": "Northwest Pinal County"},
    })
    assert "Freeze Watch" in line
    assert "recorded" in line
    assert "sam" in line
    assert "Northwest Pinal County" in line
