"""The household zone the Gateway propagates as ``user_context.timezone``.

Execution's timer/alarm parsing prefers this propagated zone over its own
household resolution (services/execution/handlers/timer.py,
``_resolve_timer_zone``); the agent loop puts it on every ``user_context`` it
builds (agent_loop.py, ``_uc`` / ``_ro_ctx``), so spoken wall-clock times
("set an alarm for 10:10 PM") mean the household's clock even when the
container runs UTC. These tests pin the helper that fills it.
"""
from __future__ import annotations

from services.common import household_tz
from services.gateway.agent_loop import _household_zone_name


def test_household_zone_name_returns_the_resolved_zone(monkeypatch) -> None:
    # Set explicitly rather than leaning on the runner's environment: TZ wins
    # over TIMEZONE in the resolution order (services/common/household_tz.py).
    monkeypatch.setenv("TZ", "America/Denver")
    monkeypatch.setenv("TIMEZONE", "UTC")
    household_tz.reset_cache()
    assert _household_zone_name() == "America/Denver"


def test_household_zone_name_is_none_when_no_zone_is_configured(monkeypatch) -> None:
    def _boom():
        raise household_tz.HouseholdTimeZoneError("No household time zone is configured")

    monkeypatch.setattr(household_tz, "zone_name", _boom)
    assert _household_zone_name() is None


def test_household_zone_name_follows_the_resolved_zone(monkeypatch) -> None:
    # Whatever the household resolver settled on (Identity setting, TZ, or
    # home location) is what execution receives.
    monkeypatch.setattr(household_tz, "zone_name", lambda: "America/Denver")
    assert _household_zone_name() == "America/Denver"
