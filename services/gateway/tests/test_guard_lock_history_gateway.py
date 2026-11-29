"""The phone's lock reports and a parent's lock history go through the gateway
as the caller; a failed report is passed back so the phone keeps its queue."""
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app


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

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(gateway_main, "borrow_http_client", fake)
    return TestClient(app, headers={"Authorization": "Bearer phone-kid"}), calls, answers


BATCH = {
    "device_key": "phone-kid",
    "events": [
        {"id": "e1", "event": "lock_started", "at": "2026-11-28T21:20:00+00:00", "extra": {"reason": "bedtime", "source": "clock", "lock_id": "L1"}},
        {"id": "e2", "event": "app_blocked", "at": "2026-11-28T21:21:00+00:00", "extra": {"package": "com.google.android.youtube", "why": "limit"}},
    ],
}


def test_a_device_event_batch_is_forwarded_as_the_caller(wired):
    client, calls, answers = wired
    answers[("POST", "/guard/events")] = (200, {"status": "SUCCESS", "accepted": 2, "duplicates": 0, "rejected": 0})
    r = client.post("/api/guard/events", json=BATCH)
    assert r.status_code == 200 and r.json()["accepted"] == 2
    assert calls[0]["method"] == "POST"
    assert calls[0]["url"].endswith("/api/guard/events")
    assert calls[0]["headers"]["Authorization"] == "Bearer phone-kid"
    assert calls[0]["json"] == BATCH


def test_a_retried_batch_keeps_the_same_answer_and_a_failure_is_passed_on(wired):
    client, calls, answers = wired
    answers[("POST", "/guard/events")] = (200, {"status": "SUCCESS", "accepted": 0, "duplicates": 2, "rejected": 0})
    assert client.post("/api/guard/events", json=BATCH).json()["duplicates"] == 2
    answers[("POST", "/guard/events")] = (502, {"detail": "identity is down"})
    failed = client.post("/api/guard/events", json=BATCH)
    assert failed.status_code == 502 and failed.json()["detail"] == "identity is down"
    assert len(calls) == 2


def test_a_parents_lock_history_passes_the_days_and_identitys_refusal(wired):
    client, calls, answers = wired
    answers[("GET", "/guardian/locks/kid")] = (200, {"username": "kid", "days": 7, "sessions": [], "daily": [], "summary": {}})
    r = client.get("/api/guardian/locks/kid?days=14")
    assert r.status_code == 200 and r.json()["username"] == "kid"
    assert calls[0]["method"] == "GET"
    assert calls[0]["url"].endswith("/api/guardian/locks/kid")
    assert calls[0]["params"] == {"days": 14}
    assert calls[0]["headers"]["Authorization"] == "Bearer phone-kid"

    answers[("GET", "/guardian/locks/kid")] = (403, {"detail": "Only a parent can see this"})
    refused = client.get("/api/guardian/locks/kid")
    assert refused.status_code == 403 and refused.json()["detail"] == "Only a parent can see this"


def test_insights_and_the_admin_overview_are_forwarded_with_their_days(wired):
    client, calls, answers = wired
    answers[("GET", "/guardian/insights/kid")] = (200, {"username": "kid", "days": 14, "daily": [], "insights": []})
    r = client.get("/api/guardian/insights/kid?days=30")
    assert r.status_code == 200
    assert calls[0]["url"].endswith("/api/guardian/insights/kid")
    assert calls[0]["params"] == {"days": 30}

    answers[("GET", "/admin/guardian/metrics")] = (200, {"days": 30, "children": []})
    admin = client.get("/api/admin/guardian/metrics?days=30")
    assert admin.status_code == 200
    assert calls[1]["url"].endswith("/api/admin/guardian/metrics")
    assert calls[1]["params"] == {"days": 30}
