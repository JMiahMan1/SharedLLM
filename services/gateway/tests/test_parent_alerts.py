"""Tests for the parent-only alerts surface (/api/parent/alerts)."""


import pytest
from fastapi.testclient import TestClient

import services.common.http as common_http
from services.gateway import main


@pytest.fixture
def parent_client(monkeypatch):
    """A test client with an authenticated parent user."""

    from contextlib import asynccontextmanager


    async def caller(request):
        return "alex"

    who = {"creds": {"user": "alex", "id": 1, "is_admin": False}}

    async def identity(request, body=None):
        return who["creds"]

    redis = _Redis()

    @asynccontextmanager
    async def shared_redis(r=None):
        yield redis

    answers = {}

    class Client:
        def get(self, url, **kw):
            for part, body in answers.items():
                if part in url:
                    return _Call(_Resp(200, body))
            return _Call(_Resp(404, None))

        def put(self, url, json=None, **kw):
            answers["put"] = (url, json)
            return _Call(_Resp(200, {"zone": "zone.school", **json}))

    monkeypatch.setattr(main, "_require_authenticated", caller)
    monkeypatch.setattr(main, "_resolve_identity_from_request", identity)
    monkeypatch.setattr(main.notices, "_redis", shared_redis)
    monkeypatch.setattr(common_http, "get_client", lambda: Client())
    # Mock _my_parents to return alex as the parent of leo
    async def mock_my_parents(user: str):
        if user == "leo":
            return (["alex"], "Leo")
        return ([], user)
    monkeypatch.setattr(main, "_my_parents", mock_my_parents)
    answers["who"] = who
    answers["/internal/family-role/alex"] = {"family_role": "father"}
    answers["/internal/family-role/sam"] = {"family_role": "teen"}
    return TestClient(main.app), answers


class _Redis:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.data:
            return False
        self.data[key] = value
        return True

    async def delete(self, key):
        self.data.pop(key, None)

    async def ttl(self, key):
        return 60

    async def lpush(self, key, value):
        self.data.setdefault(key, []).insert(0, value)

    async def ltrim(self, key, start, end):
        if key in self.data:
            self.data[key] = self.data[key][start:end+1]

    async def lrange(self, key, start, end):
        return self.data.get(key, [])[start:end+1]

    async def mget(self, keys):
        return [self.data.get(k) for k in keys]


class _Resp:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        return self._body

    async def text(self):
        return str(self._body)


class _Call:
    """A response that also works as ``async with client.get(...)``."""

    def __init__(self, resp: _Resp):
        self._resp = resp

    async def __aenter__(self) -> _Resp:
        return self._resp

    async def __aexit__(self, *_exc) -> bool:
        return False

    def __await__(self):
        async def _self():
            return self._resp
        return _self().__await__()


def test_parent_alerts_requires_parent_role(parent_client, monkeypatch):
    """A non-parent (teen) cannot access the parent alerts endpoint."""
    client, answers = parent_client
    # Change the caller to a teen
    import services.gateway.main as main_mod

    async def teen_caller(request):
        return "sam"

    monkeypatch.setattr(main_mod, "_require_authenticated", teen_caller)
    answers["/internal/family-role/sam"] = {"family_role": "teen"}

    resp = client.get("/api/parent/alerts")
    assert resp.status_code == 403
    assert "Only a parent can view this" in resp.json()["detail"]


def test_parent_alerts_returns_parent_notifications(parent_client, monkeypatch):
    """The parent alerts endpoint returns filtered notifications for the parent."""
    client, answers = parent_client

    # Mock telemetry notifications response
    answers["/telemetry/notifications/alex"] = {
        "notifications": [
            {
                "id": "1",
                "kind": "sos",
                "category": "family_safety",
                "title": "SOS from Leo",
                "body": "Leo needs help. Last seen just now at 40.1, -105.6.",
                "created_at": "2026-01-15T10:30:00Z",
                "read": False,
                "data": {"person": "leo", "sos": True},
                "actions": [],
            },
            {
                "id": "2",
                "kind": "screen_time_request",
                "category": "family_safety",
                "title": "More screen time?",
                "body": "Leo asks for 30 more minutes today.",
                "created_at": "2026-01-15T10:00:00Z",
                "read": True,
                "data": {"username": "leo", "minutes": 30},
                "actions": [
                    {"label": "Approve 30 min", "type": "callback", "callback": "more_time_decide", "params": {"id": 5, "grant": True}}
                ],
            },
            {
                "id": "3",
                "kind": "chat",
                "category": "chat",
                "title": "New message",
                "body": "Sam sent a message",
                "created_at": "2026-01-15T09:00:00Z",
                "read": False,
                "data": {},
                "actions": [],
            },
        ]
    }

    resp = client.get("/api/parent/alerts")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "SUCCESS"
    alerts = data["alerts"]
    # Should only include parent-relevant kinds (sos, screen_time_request), not chat
    assert len(alerts) == 2
    assert alerts[0]["kind"] == "sos"
    assert alerts[1]["kind"] == "screen_time_request"
    # Should be sorted newest first
    assert alerts[0]["created_at"] > alerts[1]["created_at"]


def test_parent_alerts_empty_when_no_notifications(parent_client):
    """The parent alerts endpoint returns empty list when no notifications."""
    client, answers = parent_client
    answers["/telemetry/notifications/alex"] = {"notifications": []}

    resp = client.get("/api/parent/alerts")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "SUCCESS"
    assert data["alerts"] == []


def test_parent_alerts_filters_by_kind_and_category(parent_client):
    """The parent alerts endpoint filters by parent-relevant kinds and categories."""
    client, answers = parent_client
    answers["/telemetry/notifications/alex"] = {
        "notifications": [
            {"id": "1", "kind": "sos", "category": "family_safety", "title": "SOS", "created_at": "2026-01-15T10:30:00Z", "read": False, "data": {}},
            {"id": "2", "kind": "screen_time_request", "category": "family_safety", "title": "Screen time", "created_at": "2026-01-15T10:00:00Z", "read": False, "data": {}},
            {"id": "3", "kind": "unlock_request", "category": "family_safety", "title": "Unlock", "created_at": "2026-01-15T09:30:00Z", "read": False, "data": {}},
            {"id": "4", "kind": "chore_check", "category": "family_safety", "title": "Chore", "created_at": "2026-01-15T09:00:00Z", "read": False, "data": {}},
            {"id": "5", "kind": "tamper", "category": "family_safety", "title": "Tamper", "created_at": "2026-01-15T08:30:00Z", "read": False, "data": {}},
            {"id": "6", "kind": "crash", "category": "family_safety", "title": "Crash", "created_at": "2026-01-15T08:00:00Z", "read": False, "data": {}},
            {"id": "7", "kind": "talk", "category": "family_safety", "title": "Talk", "created_at": "2026-01-15T07:30:00Z", "read": False, "data": {}},
            {"id": "8", "kind": "screen_time_decision", "category": "family_safety", "title": "Time decision", "created_at": "2026-01-15T07:00:00Z", "read": False, "data": {}},
            {"id": "9", "kind": "unlock_decision", "category": "family_safety", "title": "Unlock decision", "created_at": "2026-01-15T06:30:00Z", "read": False, "data": {}},
            {"id": "10", "kind": "screen_time_bonus", "category": "family_safety", "title": "Bonus", "created_at": "2026-01-15T06:00:00Z", "read": False, "data": {}},
            {"id": "11", "kind": "family_safety", "category": "family_safety", "title": "Safety", "created_at": "2026-01-15T05:30:00Z", "read": False, "data": {}},
            {"id": "12", "kind": "guardian_apps", "category": "guardian_apps", "title": "Apps", "created_at": "2026-01-15T05:00:00Z", "read": False, "data": {}},
            {"id": "13", "kind": "chat", "category": "chat", "title": "Chat", "created_at": "2026-01-15T04:30:00Z", "read": False, "data": {}},
            {"id": "14", "kind": "weather", "category": "weather", "title": "Weather", "created_at": "2026-01-15T04:00:00Z", "read": False, "data": {}},
        ]
    }

    resp = client.get("/api/parent/alerts")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "SUCCESS"
    alerts = data["alerts"]
    # Should include all parent-relevant kinds and guardian_apps category
    assert len(alerts) == 12
    # Should not include chat or weather
    kinds = {a["kind"] for a in alerts}
    assert "chat" not in kinds
    assert "weather" not in kinds
    # Should include guardian_apps
    assert "guardian_apps" in kinds


def test_parent_alerts_respects_limit(parent_client):
    """The parent alerts endpoint respects the limit parameter."""
    client, answers = parent_client
    # Create 20 notifications
    notifications = [
        {"id": str(i), "kind": "sos", "category": "family_safety", "title": f"SOS {i}",
         "created_at": f"2026-01-15T{10:02d}:00:00Z", "read": False, "data": {}}
        for i in range(20)
    ]
    answers["/telemetry/notifications/alex"] = {"notifications": notifications}

    resp = client.get("/api/parent/alerts?limit=5")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["alerts"]) == 5

    resp = client.get("/api/parent/alerts?limit=50")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["alerts"]) == 20


def test_parent_alerts_handles_telemetry_error(parent_client, monkeypatch):
    """The parent alerts endpoint handles telemetry errors gracefully."""
    client, _answers = parent_client

    # Need to mock the HTTP client to return 500 for telemetry but 200 for identity
    class FailingTelemetryClient:
        def get(self, url, **kw):
            if "telemetry" in url:
                return _Call(_Resp(500, {"detail": "Internal error"}))
            if "internal/family-role" in url:
                return _Call(_Resp(200, {"family_role": "father"}))
            return _Call(_Resp(404, None))

    monkeypatch.setattr(common_http, "get_client", lambda: FailingTelemetryClient())

    resp = client.get("/api/parent/alerts")
    assert resp.status_code == 503
    assert "Could not fetch notifications" in resp.json()["detail"]
