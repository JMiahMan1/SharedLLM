"""The status endpoint's offline schedule snapshot: the member's own device only,
derived from that member's own rules, and nothing about anyone else."""
from contextlib import asynccontextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from services.common import guard_schedule
from services.gateway import main as gateway_main
from services.gateway.main import app

NOW = datetime(2026, 10, 21, 16, 0, tzinfo=ZoneInfo("Etc/GMT+7"))  # a Wednesday

KID_RULES = {
    "bedtime_start": "21:00",
    "bedtime_end": "06:30",
    "school_start": "08:00",
    "school_end": "15:30",
    "school_days": ["mon", "tue", "wed", "thu", "fri"],
    "daily_limit_min": 120,
    "weekend_limit_min": 180,
}


@pytest.fixture
def wired(monkeypatch):
    calls: list[dict] = []
    answers: dict = {}

    class _Resp:
        def __init__(self, status, body):
            self.status, self._body = status, body

        async def json(self, content_type=None):
            return self._body

        async def text(self):
            return ""

    class _Client:
        async def request(self, method, url, **kw):
            calls.append({"method": method, "url": url, **kw})
            return _Resp(*answers.get((method, url.split("/api", 1)[1]), (200, {})))

        async def get(self, url, **kw):
            calls.append({"method": "GET", "url": url, **kw})
            return _Resp(200, {"days": []})

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(gateway_main, "borrow_http_client", fake)
    monkeypatch.setattr(gateway_main, "_household_now", lambda: NOW)
    return TestClient(app, headers={"Authorization": "Bearer kid-key"}), calls, answers


def _device(monkeypatch, owned: bool):
    async def _owned(_key, _user):
        return owned

    monkeypatch.setattr(gateway_main.mdm, "device_owned_by", _owned)
    monkeypatch.setattr(gateway_main.mdm, "notices_for", lambda _key: [])


def test_the_members_own_device_gets_its_schedule_snapshot(wired, monkeypatch):
    client, calls, answers = wired
    _device(monkeypatch, owned=True)
    answers[("GET", "/screen-time/kid/rules")] = (200, {"rules": KID_RULES, "bonus_min": 0, "can_manage": False})

    body = client.get("/api/screen-time/kid/status", params={"device_key": "kid-tablet-01"}).json()

    snapshot = body["offline_schedule"]
    assert snapshot == guard_schedule.schedule_snapshot(KID_RULES, now=NOW)
    assert snapshot["timezone"] == "Etc/GMT+7"
    assert snapshot["synced_at"] == NOW.isoformat()
    assert snapshot["server_time"].endswith("+00:00")
    assert snapshot["bedtime"] == {"start": "21:00", "end": "06:30"}
    assert snapshot["school"]["days"] == ["mon", "tue", "wed", "thu", "fri"]
    assert snapshot["limits"]["daily_limit_min"] == 120
    # The snapshot is built from the rules identity returned for THIS member.
    assert calls[0]["params"] == {"day": "2026-10-21", "device_key": "kid-tablet-01"}


def test_a_viewer_without_a_device_key_gets_no_snapshot(wired):
    client, _, answers = wired
    answers[("GET", "/screen-time/kid/rules")] = (200, {"rules": KID_RULES})

    body = client.get("/api/screen-time/kid/status").json()

    assert "offline_schedule" not in body


def test_a_key_that_is_not_the_members_own_device_gets_no_snapshot(wired, monkeypatch):
    client, _, answers = wired
    _device(monkeypatch, owned=False)  # resolves to someone else's (or no) device
    answers[("GET", "/screen-time/kid/rules")] = (200, {"rules": KID_RULES})

    body = client.get("/api/screen-time/kid/status", params={"device_key": "someone-elses-phone"}).json()

    assert "offline_schedule" not in body


def test_empty_rules_still_produce_a_snapshot(wired, monkeypatch):
    client, _, answers = wired
    _device(monkeypatch, owned=True)
    answers[("GET", "/screen-time/kid/rules")] = (200, {"rules": {}})

    body = client.get("/api/screen-time/kid/status", params={"device_key": "kid-tablet-01"}).json()

    snapshot = body["offline_schedule"]
    assert snapshot["bedtime"] is None and snapshot["school"] is None
    assert snapshot["version"] == guard_schedule.SNAPSHOT_VERSION


def test_the_snapshot_carries_no_usage_or_other_members_data(wired, monkeypatch):
    client, _, answers = wired
    _device(monkeypatch, owned=True)
    answers[("GET", "/screen-time/kid/rules")] = (
        200,
        {"rules": {**KID_RULES, "always_allowed": ["com.google.android.dialer"], "web_filter": {"blocked": ["x"]}},
         "parent_contacts": [{"phone": "+15550000001"}]},
    )

    body = client.get("/api/screen-time/kid/status", params={"device_key": "kid-tablet-01"}).json()

    text = repr(body["offline_schedule"])
    assert "dialer" not in text and "web_filter" not in text and "+1555" not in text and "used" not in text
