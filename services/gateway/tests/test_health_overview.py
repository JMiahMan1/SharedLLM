"""The combined audit/health dashboard: one admin view, each section on its own.

Readiness, failed announcements, parked timers, breaker states and the audit
stream come from five different places; the view must stay useful (and say
what it could not read) when any one of them is down.
"""
from __future__ import annotations

import fnmatch
import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from services.common import circuit_breaker
from services.gateway import health_overview
from services.gateway import main as gateway_main


class FakeRedis:
    """Just enough of the sync redis client for the read-only scans."""

    def __init__(self, data: dict[str, str]):
        self._data = data

    def scan_iter(self, match=None, count=None):
        for key in self._data:
            if match is None or fnmatch.fnmatchcase(key, match):
                yield key

    def get(self, key):
        return self._data.get(key)


class FakeResponse:
    def __init__(self, status: int = 200, payload=None):
        self.status = status
        self._payload = payload

    async def json(self, content_type=None):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeClient:
    def __init__(self, response=None, error=None):
        self._response = response
        self._error = error
        self.calls: list[tuple[str, dict]] = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self._error:
            raise self._error
        return self._response


class FakeRequest:
    """An anonymous request: no auth header, no query token."""

    def __init__(self):
        self.headers: dict[str, str] = {}
        self.query_params: dict[str, str] = {}
        self.url = type("FakeUrl", (), {"path": "/"})()


def _announce_entry(announce_id: str, next_attempt: float = 1_800_000_000.0) -> str:
    return json.dumps({
        "id": announce_id,
        "targets": [{"entity_id": "e1", "label": "Kitchen", "why": "offline"}],
        "missed": [{"entity_id": "e1", "label": "Kitchen", "why": "offline", "room": "kitchen"}],
        "retry_at": next_attempt,
        "next_attempt": next_attempt,
        "attempts": 1,
        "emergency_bypass": True,
        "digest_sent": False,
        "expires_at": next_attempt + 86400,
        "payload": {"message": "Dinner is ready", "user": "alex", "room": "kitchen"},
    })


def test_parked_timers_scan_skips_history_and_healthy_timers():
    redis = FakeRedis({
        "timer:alex:p1": json.dumps({
            "id": "p1", "title": "Burn the toast", "user_id": "alex", "failed": True,
            "failed_at": "2026-12-21T10:00:00+00:00", "last_error": "execution unreachable",
            "attempts": 5, "max_attempts": 5, "last_status": "failed",
            "recurrence": None, "expires_at": "2026-12-21T09:00:00+00:00",
        }),
        "timer:alex:p2": json.dumps({"id": "p2", "title": "Healthy", "user_id": "alex", "failed": False}),
        "timer:alex:p1:history": json.dumps({"fired_at": "2026-12-21T09:00:00+00:00", "status": "failed"}),
        "announce:outbox:a1": _announce_entry("a1"),
    })

    items = health_overview.parked_timers(redis)

    assert [item["id"] for item in items] == ["p1"]
    assert items[0]["title"] == "Burn the toast"
    assert items[0]["last_error"] == "execution unreachable"
    assert items[0]["attempts"] == 5
    assert items[0]["failed_at"] == "2026-12-21T10:00:00+00:00"


def test_failed_announcements_summarize_outbox_entries():
    redis = FakeRedis({"announce:outbox:ann1": _announce_entry("ann1", 1_800_000_300.0)})

    items = health_overview.failed_announcements(redis)

    expected_next = datetime.fromtimestamp(1_800_000_300.0, tz=UTC).isoformat()
    expected_expiry = datetime.fromtimestamp(1_800_000_300.0 + 86400, tz=UTC).isoformat()
    assert items == [{
        "announce_id": "ann1",
        "message": "Dinner is ready",
        "user": "alex",
        "room": "kitchen",
        "targets": ["Kitchen"],
        "missed": ["Kitchen"],
        "attempts": 1,
        "next_attempt": expected_next,
        "expires_at": expected_expiry,
        "digest_sent": False,
        "emergency_bypass": True,
    }]


def test_garbage_and_missing_values_do_not_break_the_scans():
    redis = FakeRedis({
        "announce:outbox:bad": "not json",
        "announce:outbox:nokey": json.dumps({"id": "nokey"}),
        "timer:alex:broken": "{",
        "timer:alex:nofailed": json.dumps({"id": "nofailed"}),
    })

    assert health_overview.failed_announcements(redis) == [
        {"announce_id": "nokey", "message": "", "user": None, "room": None, "targets": [],
         "missed": [], "attempts": 0, "next_attempt": None, "expires_at": None,
         "digest_sent": False, "emergency_bypass": False},
    ]
    assert health_overview.parked_timers(redis) == []


def test_lists_are_capped():
    data = {f"announce:outbox:a{i}": _announce_entry(f"a{i}", float(i)) for i in range(health_overview.MAX_ITEMS + 10)}

    items = health_overview.failed_announcements(FakeRedis(data))

    assert len(items) == health_overview.MAX_ITEMS
    # Soonest first.
    assert items[0]["announce_id"] == "a0"


async def test_collect_combines_every_section():
    circuit_breaker.reset_breakers()
    circuit_breaker.get_breaker("overview-test")
    data = {
        "announce:outbox:ann1": _announce_entry("ann1"),
        "timer:alex:t1": json.dumps({"id": "t1", "title": "Park me", "failed": True,
                                     "failed_at": "2026-12-21T10:00:00+00:00"}),
    }
    client = FakeClient(FakeResponse(200, [{"message": "auth.sign_in", "audit": True}]))

    snapshot = await health_overview.collect(
        readiness={"status": "READY", "services": {"gateway": "OK"}},
        readiness_error=None,
        client=client,
        logging_url="http://logging:8006",
        secret="s3cret",
        redis_getter=lambda: FakeRedis(data),
    )

    assert snapshot["errors"] == {}
    assert snapshot["readiness"]["status"] == "READY"
    assert [item["announce_id"] for item in snapshot["failed_announcements"]] == ["ann1"]
    assert [item["id"] for item in snapshot["parked_timers"]] == ["t1"]
    assert snapshot["audit_events"] == [{"message": "auth.sign_in", "audit": True}]
    assert any(breaker["name"] == "overview-test" for breaker in snapshot["breakers"])
    assert client.calls and client.calls[0][0].endswith("/api/admin/logs")
    circuit_breaker.reset_breakers()


async def test_collect_reports_redis_and_readiness_failures_per_section():
    client = FakeClient(FakeResponse(200, []))

    def broken_redis():
        raise RuntimeError("REDIS_URL not configured")

    snapshot = await health_overview.collect(
        readiness=None,
        readiness_error="RuntimeError: control plane down",
        client=client,
        logging_url="http://logging:8006",
        secret="s3cret",
        redis_getter=broken_redis,
    )

    assert "REDIS_URL not configured" in snapshot["errors"]["announcements"]
    assert "REDIS_URL not configured" in snapshot["errors"]["parked_timers"]
    assert snapshot["errors"]["readiness"] == "RuntimeError: control plane down"
    assert snapshot["failed_announcements"] == []
    assert snapshot["parked_timers"] == []
    # The audit section still worked.
    assert "audit" not in snapshot["errors"]


async def test_collect_reports_audit_failures_instead_of_an_empty_stream():
    data = {"announce:outbox:ann1": _announce_entry("ann1")}

    unreachable = await health_overview.collect(
        readiness={"status": "READY"}, readiness_error=None,
        client=FakeClient(error=RuntimeError("connection refused")),
        logging_url="http://logging:8006", secret="s3cret",
        redis_getter=lambda: FakeRedis(data),
    )
    assert "connection refused" in unreachable["errors"]["audit"]
    assert unreachable["audit_events"] == []
    assert unreachable["failed_announcements"]  # the rest still worked

    refused = await health_overview.collect(
        readiness={"status": "READY"}, readiness_error=None,
        client=FakeClient(FakeResponse(403, {"detail": "Forbidden"})),
        logging_url="http://logging:8006", secret="s3cret",
        redis_getter=lambda: FakeRedis(data),
    )
    assert "403" in refused["errors"]["audit"]
    assert refused["audit_events"] == []


async def test_health_overview_is_admin_only(monkeypatch):
    monkeypatch.setattr(
        gateway_main, "_acting_identity",
        AsyncMock(return_value={"user": "sam", "is_admin": False}),
    )

    with pytest.raises(HTTPException) as denied:
        await gateway_main.health_overview_dashboard(FakeRequest())

    assert denied.value.status_code == 403


async def test_health_overview_refuses_anonymous_callers(monkeypatch):
    monkeypatch.setattr(gateway_main, "_acting_identity", AsyncMock(return_value=None))

    with pytest.raises(HTTPException) as denied:
        await gateway_main.health_overview_dashboard(FakeRequest())

    assert denied.value.status_code == 401


async def test_health_overview_endpoint_wires_every_section(monkeypatch):
    circuit_breaker.reset_breakers()
    monkeypatch.setattr(
        gateway_main, "_acting_identity",
        AsyncMock(return_value={"user": "alex", "is_admin": True}),
    )

    async def fake_snapshot():
        return {"status": "READY", "services": {"gateway": "OK", "redis": "OK"}}

    monkeypatch.setattr(gateway_main, "_readiness_snapshot", fake_snapshot)
    monkeypatch.setattr(gateway_main, "get_redis", lambda: FakeRedis({
        "announce:outbox:ann1": _announce_entry("ann1"),
        "timer:alex:t1": json.dumps({"id": "t1", "title": "Park me", "failed": True,
                                     "failed_at": "2026-12-21T10:00:00+00:00"}),
    }))

    @asynccontextmanager
    async def fake_shared_client():
        yield FakeClient(FakeResponse(200, [{"message": "user.create", "audit": True}]))

    monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)

    payload = await gateway_main.health_overview_dashboard(FakeRequest())

    assert payload["errors"] == {}
    assert payload["readiness"]["services"]["gateway"] == "OK"
    assert [item["announce_id"] for item in payload["failed_announcements"]] == ["ann1"]
    assert [item["id"] for item in payload["parked_timers"]] == ["t1"]
    assert payload["audit_events"] == [{"message": "user.create", "audit": True}]
    assert payload["generated_at"]
    circuit_breaker.reset_breakers()


async def test_health_overview_endpoint_survives_a_readiness_failure(monkeypatch):
    monkeypatch.setattr(
        gateway_main, "_acting_identity",
        AsyncMock(return_value={"user": "alex", "is_admin": True}),
    )

    async def broken_snapshot():
        raise RuntimeError("control plane unreachable")

    monkeypatch.setattr(gateway_main, "_readiness_snapshot", broken_snapshot)
    monkeypatch.setattr(gateway_main, "get_redis", lambda: FakeRedis({}))

    @asynccontextmanager
    async def fake_shared_client():
        yield FakeClient(FakeResponse(200, []))

    monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)

    payload = await gateway_main.health_overview_dashboard(FakeRequest())

    assert payload["readiness"] is None
    assert "control plane unreachable" in payload["errors"]["readiness"]
    assert payload["errors"].get("announcements") is None
