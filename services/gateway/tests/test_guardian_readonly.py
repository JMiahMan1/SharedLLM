"""Unit tests for read-only Guardian status, Jarvis service health, and ntfy admin fallback."""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from services.gateway import admin_alerts
from services.gateway import guardian_readonly as gr
from services.gateway.harness_bridge import is_read_only_action


async def test_guardian_status_explains_telemetry_outage_and_alerts_admins(monkeypatch):
    gr._last_alert_ts.clear()
    monkeypatch.setattr(gr, "_household_now", lambda: datetime(2026, 12, 17, 9, 35, tzinfo=ZoneInfo("America/Phoenix")))

    async def fake_rules(_client, *, requester, subject, day):
        assert requester == "zachary"
        assert subject == "zachary"
        return 200, {
            "username": "zachary",
            "display_name": "Zachary",
            "rules": {"bedtime_start": "22:30", "bedtime_end": "06:30"},
            "bonus_min": 0,
            "granted_until": None,
            "protected": True,
        }

    async def fake_usage(_client, _user):
        return False, [], "ClientConnectorError: Cannot connect to host telemetry:11438"

    async def fake_health(_client):
        return {"identity": "OK", "telemetry": "UNREACHABLE", "homehub": "OK"}, ["telemetry"]

    alerted: list[dict] = []

    async def fake_notify(_client, notice):
        alerted.append(notice)
        return True

    monkeypatch.setattr(gr, "_fetch_readonly_rules", fake_rules)
    monkeypatch.setattr(gr, "_fetch_telemetry_usage", fake_usage)
    monkeypatch.setattr(gr, "_fetch_service_health", fake_health)
    monkeypatch.setattr(admin_alerts, "notify_admins", fake_notify)

    out = await gr.guardian_status({}, requester="zachary")
    assert "UNLOCKED" in out
    assert "22:30-06:30" in out
    assert "SERVICE ISSUE DETECTED" in out
    assert "telemetry" in out.lower()
    assert "READ-ONLY" in out
    assert len(alerted) == 1
    assert "telemetry" in alerted[0]["title"].lower()


async def test_first_admin_alert_fires_on_a_freshly_booted_host(monkeypatch):
    """A short uptime must not silence the first outage alert.

    ``time.monotonic()`` counts from boot, so on a machine that started seconds
    ago it returns a small number. Comparing it against a 0.0 sentinel made the
    first alert look "already sent" until the host had been up for the whole
    cooldown -- which is how this failed in CI (a fresh runner suppressed the
    alert and ``alerted`` stayed empty).
    """
    gr._last_alert_ts.clear()
    monkeypatch.setattr(gr.time, "monotonic", lambda: 5.0)

    alerted: list[dict] = []

    async def fake_notify(_client, notice):
        alerted.append(notice)
        return True

    monkeypatch.setattr(admin_alerts, "notify_admins", fake_notify)

    sent = await gr._maybe_notify_admins_degraded(None, ["telemetry"], "fresh boot")
    assert sent is True
    assert len(alerted) == 1
    assert "telemetry" in alerted[0]["title"].lower()


async def test_admin_alert_cooldown_still_throttles_repeats(monkeypatch):
    """The fresh-boot fix must not weaken the rate limit: repeats inside the
    cooldown are still suppressed, and the alert fires again once it expires."""
    gr._last_alert_ts.clear()
    now = [5.0]
    monkeypatch.setattr(gr.time, "monotonic", lambda: now[0])

    alerted: list[dict] = []

    async def fake_notify(_client, notice):
        alerted.append(notice)
        return True

    monkeypatch.setattr(admin_alerts, "notify_admins", fake_notify)

    assert await gr._maybe_notify_admins_degraded(None, ["telemetry"], "first") is True
    assert await gr._maybe_notify_admins_degraded(None, ["telemetry"], "repeat") is False
    assert len(alerted) == 1

    now[0] = 5.0 + gr._ALERT_COOLDOWN_S + 1.0
    assert await gr._maybe_notify_admins_degraded(None, ["telemetry"], "after cooldown") is True
    assert len(alerted) == 2


async def test_guardian_status_refuses_child_checking_sibling(monkeypatch):
    async def fake_rules(_client, *, requester, subject, day):
        return 403, {"detail": "Only an admin can view another member's Guardian settings"}

    async def fake_health(_client):
        return {"identity": "OK", "telemetry": "OK"}, []

    monkeypatch.setattr(gr, "_fetch_readonly_rules", fake_rules)
    monkeypatch.setattr(gr, "_fetch_service_health", fake_health)

    out = await gr.guardian_status({"member": "madelyn"}, requester="zachary")
    assert "can't check madelyn's Guardian settings" in out
    assert "unless an admin asks" in out


async def test_jarvis_health_reports_down_services_and_impacts(monkeypatch):
    gr._last_alert_ts.clear()

    async def fake_health(_client):
        return {"identity": "OK", "telemetry": "UNREACHABLE", "homehub": "OK"}, ["telemetry"]

    async def fake_notify(_client, _notice):
        return True

    monkeypatch.setattr(gr, "_fetch_service_health", fake_health)
    monkeypatch.setattr(admin_alerts, "notify_admins", fake_notify)

    out = await gr.jarvis_health(requester="zachary")
    assert "2/3 services OK" in out
    assert "telemetry" in out
    assert "Guardian screen-time refreshes" in out


async def test_notify_admins_falls_back_to_ntfy_when_telemetry_fails(monkeypatch):
    async def fake_telemetry_send(*_args, **_kwargs):
        return False

    fallback_called: list[dict] = []

    async def fake_fallback(_client, notice):
        fallback_called.append(notice)
        return True

    monkeypatch.setattr(admin_alerts.notify, "send", fake_telemetry_send)
    monkeypatch.setattr(admin_alerts, "_fallback_ntfy_admins", fake_fallback)

    ok = await admin_alerts.notify_admins(None, {"title": "Service down: telemetry", "body": "down"})  # type: ignore[arg-type]
    assert ok is True
    assert len(fallback_called) == 1
    assert fallback_called[0]["title"] == "Service down: telemetry"


def test_guardian_readonly_actions_allowed_in_read_only_firewall():
    assert is_read_only_action("GuardianStatusRequest") is True
    assert is_read_only_action("JarvisHealthRequest") is True
