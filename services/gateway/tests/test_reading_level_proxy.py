"""Gateway proxy tests for reading level endpoints.

These ensure the gateway correctly forwards GET/PUT /api/users/{username}/reading-level
and /me/ to the identity service, with identity's auth rules applied.
"""
import pytest
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app


@pytest.fixture
def wired(monkeypatch):
    calls: list[tuple] = []
    replies: dict = {}

    async def fake_identity(request, method, path, **kwargs):
        calls.append((method, path, kwargs.get("json")))
        return replies.get((method, path), (200, {}))

    monkeypatch.setattr(gateway_main, "_identity_as_caller", fake_identity)
    return calls, replies


def test_a_grown_member_reads_and_changes_their_own_reading_level(wired):
    calls, replies = wired
    mine = {"username": "sam", "reading_level": "adult"}
    replies[("GET", "/api/users/me/reading-level")] = (200, mine)
    replies[("PUT", "/api/users/me/reading-level")] = (200, {"username": "sam", "reading_level": "teen"})
    client = TestClient(app)

    assert client.get("/api/users/me/reading-level").json() == mine
    changed = client.put("/api/users/me/reading-level", json={"reading_level": "teen"})
    assert changed.status_code == 200
    assert changed.json()["reading_level"] == "teen"
    assert calls[-1] == (
        "PUT",
        "/api/users/me/reading-level",
        {"reading_level": "teen"},
    )


def test_a_minors_reading_level_is_read_and_changed_by_their_parents(wired):
    calls, replies = wired
    replies[("PUT", "/api/users/casey/reading-level")] = (200, {
        "username": "casey", "reading_level": "teen",
    })
    resp = TestClient(app).put(
        "/api/users/casey/reading-level", json={"reading_level": "teen"},
    )
    assert resp.status_code == 200
    assert resp.json()["reading_level"] == "teen"
    assert calls[-1][1] == "/api/users/casey/reading-level"


def test_a_refusal_is_passed_on_unchanged(wired):
    _calls, replies = wired
    replies[("GET", "/api/users/alex/reading-level")] = (403, {"detail": "Only this member or their parents can see this"})
    resp = TestClient(app).get("/api/users/alex/reading-level")
    assert resp.status_code == 403
    assert resp.json() == {"detail": "Only this member or their parents can see this"}


def test_a_minor_cannot_set_their_own_reading_level(wired):
    _calls, replies = wired
    replies[("PUT", "/api/users/me/reading-level")] = (403, {"detail": "A parent manages this for a child"})
    resp = TestClient(app).put("/api/users/me/reading-level", json={"reading_level": "teen"})
    assert resp.status_code == 403
    assert "parent manages" in resp.json()["detail"].lower()


def test_a_grown_member_cannot_set_another_grown_members_reading_level(wired):
    _calls, replies = wired
    replies[("PUT", "/api/users/alex/reading-level")] = (403, {"detail": "Grown members set this themselves"})
    resp = TestClient(app).put("/api/users/alex/reading-level", json={"reading_level": "child"})
    assert resp.status_code == 403
    assert "grown members set this themselves" in resp.json()["detail"].lower()


def test_invalid_reading_level_is_rejected(wired):
    _calls, replies = wired
    replies[("PUT", "/api/users/me/reading-level")] = (422, {"detail": "Unknown reading level."})
    resp = TestClient(app).put("/api/users/me/reading-level", json={"reading_level": "invalid"})
    assert resp.status_code == 422
    assert "unknown reading level" in resp.json()["detail"].lower()


def test_missing_reading_level_key_is_rejected(wired):
    _calls, replies = wired
    replies[("PUT", "/api/users/me/reading-level")] = (422, {"detail": "reading_level is required"})
    resp = TestClient(app).put("/api/users/me/reading-level", json={})
    assert resp.status_code == 422
    assert "reading_level is required" in resp.json()["detail"].lower()


def test_clearing_reading_level_works(wired):
    calls, replies = wired
    replies[("PUT", "/api/users/me/reading-level")] = (200, {"username": "sam", "reading_level": None})
    client = TestClient(app)
    changed = client.put("/api/users/me/reading-level", json={"reading_level": None})
    assert changed.status_code == 200
    assert changed.json()["reading_level"] is None
    assert calls[-1] == (
        "PUT",
        "/api/users/me/reading-level",
        {"reading_level": None},
    )