"""Telemetry tests never reach identity: preference, topic and admin lookups
fail fast (preferences count as on, no ntfy topic) unless a test stubs them."""
from datetime import datetime

import pytest

from services.common import household_tz
from services.telemetry import guardian, notices, ntfy


@pytest.fixture(autouse=True)
def pinned_guardian_clock(monkeypatch):
    """A fixed Wednesday noon for every telemetry test: each TestClient starts
    guardian's recap loop, which must never fire a real Sunday-evening recap."""
    monkeypatch.setattr(
        guardian,
        "household_now",
        lambda: datetime(2026, 10, 21, 12, 0, tzinfo=household_tz.zoneinfo()),
    )


@pytest.fixture(autouse=True)
def no_model_server_check(monkeypatch):
    """Guardian tests stub the chat call, not a live /v1/models endpoint."""
    async def unknown(*args, **kwargs):
        return None

    monkeypatch.setattr(guardian._model_cfg, "fetch_installed_models", unknown)


@pytest.fixture(autouse=True)
def no_identity(monkeypatch):
    async def unreachable(session, path, params=None):
        raise RuntimeError("identity is not reachable in tests")

    monkeypatch.setattr(notices, "_identity_get", unreachable)
    monkeypatch.setattr(notices, "_prefs_cache", {})
    monkeypatch.setattr(notices, "_topic_cache", {})
    monkeypatch.setattr(notices, "_admins_cache", None)
    monkeypatch.setattr(notices, "_minors_cache", None)
    monkeypatch.setattr(ntfy, "_failing", False)
