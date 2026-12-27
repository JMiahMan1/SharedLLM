"""Tests for MailCow overview history storage and the admin-only history route."""
from __future__ import annotations

import json
import time
from unittest.mock import patch

import anyio
import pytest
from fakes import FakeRedis
from fastapi.testclient import TestClient

from services.telemetry import main, store
from services.telemetry.config import INTERNAL_SECRET as EXPECTED_SECRET

HEADERS = {"X-Internal-Secret": EXPECTED_SECRET}


@pytest.fixture
def rc(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr("services.telemetry.main._redis", lambda: fake)
    return fake


@pytest.fixture
def client():
    # Lifespan is skipped so no scheduler/worker loops run during tests.
    with TestClient(main.app) as c:
        yield c


# --- store tests ------------------------------------------------------------

async def _seed(rc, count: int, base: float) -> None:
    for i in range(count):
        await store.save_mailcow_snapshot(
            rc,
            {
                "at": base + i * 3600,
                "mailboxes_used": i,
                "mailboxes_total": 10,
                "mailboxes_active": i,
                "queue_waiting": 0,
                "quarantine_held": 0,
                "disk_used": 1000,
                "disk_total": 10000,
                "disk_used_percent": 10,
            },
        )


def test_save_snapshot_stores_and_prunes(rc):
    """Old snapshots are removed; only the last 90 days remain."""
    import anyio

    now = time.time()
    old_score = now - 91 * 86400 - 1    # 91 days old: should be pruned
    recent = now - 89 * 86400            # 89 days old: should stay

    # Seed an old entry directly with an old score
    anyio.run(lambda: rc.zadd(store.MAILCOW_PREFIX, {
        json.dumps({"at": old_score, "mailboxes_used": 1, "mailboxes_total": 10}, sort_keys=True): old_score
    }))
    # Save a recent snapshot
    anyio.run(
        lambda: store.save_mailcow_snapshot(
            rc, {"at": recent, "mailboxes_used": 2, "mailboxes_total": 10}
        )
    )

    members = rc.zsets.get(store.MAILCOW_PREFIX, {})
    assert len(members) == 1
    stored = json.loads(next(iter(members.keys())))
    assert stored["mailboxes_used"] == 2


def test_get_history_thins_to_200(rc):
    """More than 200 snapshots are thinned to at most 200 points."""
    now = time.time()
    # 500 hourly points inside the last 90-day window.
    base = now - 500 * 3600
    anyio.run(lambda: _seed(rc, 500, base))

    history = anyio.run(lambda: store.get_mailcow_history(rc, 90))
    assert len(history) == store.MAILCOW_MAX_POINTS
    assert history[-1]["at"] == base + 499 * 3600


def test_get_history_returns_points_in_window(rc):
    """Snapshots outside the requested window are not returned."""
    import anyio

    now = time.time()
    old_score = now - 10 * 86400    # 10 days ago: outside 2-day window
    recent_scores = [now - i * 3600 for i in range(3)]  # last 3 hours: inside window

    for score in [old_score, *recent_scores]:
        anyio.run(lambda s=score: rc.zadd(store.MAILCOW_PREFIX, {
            json.dumps({"at": s, "mailboxes_used": 1, "mailboxes_total": 10}, sort_keys=True): s
        }))

    history = anyio.run(lambda: store.get_mailcow_history(rc, 2))
    assert len(history) == 3
    for point in history:
        assert now - point["at"] <= 2 * 86400 + 3600


def test_save_snapshot_stores_none_for_missing(rc):
    """Missing/errored values are saved as None, never as false zeros."""
    anyio.run(
        lambda: store.save_mailcow_snapshot(
            rc,
            {
                "at": time.time(),
                "mailboxes_used": None,
                "mailboxes_total": None,
                "mailboxes_active": None,
                "queue_waiting": None,
                "quarantine_held": None,
                "disk_used": None,
                "disk_total": None,
                "disk_used_percent": None,
            },
        )
    )

    members = rc.zsets.get(store.MAILCOW_PREFIX, {})
    assert len(members) == 1
    stored = json.loads(next(iter(members.keys())))
    assert stored["mailboxes_used"] is None
    assert stored["queue_waiting"] is None
    assert stored["disk_used_percent"] is None


def test_mailcow_numbers_maps_real_parts_body():
    """A real overview parts body maps to non-None snapshot numbers."""
    body = {
        "configured": True,
        "url": "https://mail.example.com",
        "parts": {
            "mailboxes": {
                "ok": True,
                "data": {"total": 3, "active": 2, "used_bytes": 99, "last_sign_ins": {}},
            },
            "domains": {"ok": True, "data": {"total": 2, "active": 1}},
            "queue": {"ok": True, "data": {"waiting": 2}},
            "quarantine": {"ok": True, "data": {"held": 3}},
            "services": {"ok": True, "data": {"postfix-mailcow": "running"}},
            "disk": {
                "ok": True,
                "data": {"disk": "/dev/vda1", "used": "11G", "total": "40G", "used_percent": "28%"},
            },
            "version": {"ok": True, "data": "2026-11"},
        },
    }

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Client:
        def get(self, url, *, headers):
            return _Resp()

    async def _run():
        async def _admins(_client):
            return ["admin"]

        with patch.object(main.notices, "admins", _admins):
            return await main._mailcow_numbers(_Client())

    snap = anyio.run(_run)
    assert snap is not None
    assert snap["mailboxes_used"] == 99
    assert snap["mailboxes_total"] == 3
    assert snap["mailboxes_active"] == 2
    assert snap["queue_waiting"] == 2
    assert snap["quarantine_held"] == 3
    assert snap["disk_used_percent"] == 28.0
    assert snap["disk_used"] == 11
    assert snap["disk_total"] == 40


# --- route fakes ------------------------------------------------------------

class _FakeResponse:
    def __init__(self, status: int, body: dict):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _make_fake_client(may_manage: bool | None, status: int = 200):
    """Build a fake httpx client that returns may_manage from identity."""

    def make_response():
        if status != 200:
            return _FakeResponse(status, {})
        return _FakeResponse(200, {"may_manage": may_manage})

    class _FakeClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def get(self, url, *, headers, timeout):
            return make_response()

    return _FakeClient()


# --- route tests ------------------------------------------------------------

def test_route_401_without_user(client, rc):
    """No X-User-Id header means 401: no points are returned."""
    resp = client.get("/api/telemetry/mailcow/history?period=day", headers=HEADERS)
    assert resp.status_code == 401
    assert "points" not in resp.json()


def test_route_503_when_identity_not_200(client, rc):
    """Identity lookup failing means 503: no points are returned."""
    with patch.object(main, "_client", lambda: _make_fake_client(True, status=500)):
        resp = client.get(
            "/api/telemetry/mailcow/history?period=day",
            headers={**HEADERS, "X-User-Id": "alex"},
        )
    assert resp.status_code == 503
    assert "points" not in resp.json()


def test_route_403_when_not_admin(client, rc):
    """may_manage false means 403: no points are returned."""
    with patch.object(main, "_client", lambda: _make_fake_client(False)):
        resp = client.get(
            "/api/telemetry/mailcow/history?period=day",
            headers={**HEADERS, "X-User-Id": "alex"},
        )
    assert resp.status_code == 403
    assert "points" not in resp.json()


def test_route_200_when_admin(client, rc):
    """may_manage true means 200 with the stored history points."""
    now = time.time()
    anyio.run(lambda: _seed(rc, 3, now - 2 * 3600))

    with patch.object(main, "_client", lambda: _make_fake_client(True)):
        resp = client.get(
            "/api/telemetry/mailcow/history?period=day",
            headers={**HEADERS, "X-User-Id": "alex"},
        )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["period"] == "day"
    assert len(body["points"]) == 3
    assert any(p["mailboxes_used"] == 2 for p in body["points"])
