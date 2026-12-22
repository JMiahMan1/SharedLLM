"""The quiz-night routes: the caller's identity is established, then forwarded.

A quiz night is a scheduled game night played in teams; the score and
leaderboard routes proxy straight into the execution service's game_nights
handler, never letting a caller name the user who acts.
"""
import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app


@pytest.fixture
def client(monkeypatch):
    """A client whose bearer token resolves to a known identity."""

    async def _resolve(_request):
        return {"user": "u1", "user_id": 7, "is_admin": False}

    async def _resolve_by_key(_api_key):
        return {"user": "u1", "user_id": 7, "is_admin": False}

    monkeypatch.setattr(gateway_main, "_resolve_identity_from_request", _resolve)
    monkeypatch.setattr(gateway_main, "_resolve_strict_identity", _resolve_by_key)
    return TestClient(app, headers={"Authorization": "Bearer test-token"})


def _patch_execution(monkeypatch, payload=None, status=200):
    captured = {"calls": []}
    exec_svc = str(gateway_main.EXECUTION_SVC)

    class _Resp:
        def __init__(self):
            self.status = status
            self._payload = payload if payload is not None else {}
            self._text = json.dumps(self._payload)

        async def text(self):
            return self._text

        async def json(self):
            return self._payload

        async def read(self):
            return self._text.encode()

    class _Client:
        async def _record(self, verb, url, **kwargs):
            if url.startswith(exec_svc):
                captured["calls"].append({"verb": verb, "url": url, "json": kwargs.get("json")})
            return _Resp()

        async def post(self, url, **kw):
            return await self._record("post", url, **kw)

        async def get(self, url, **kw):
            return await self._record("get", url, **kw)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(gateway_main, "shared_http_client", fake)
    return captured


def test_creating_a_quiz_night_forwards_mode_and_teams(client, monkeypatch):
    payload = {"status": "SUCCESS", "message": "Scheduled.", "service": "game_nights"}
    cap = _patch_execution(monkeypatch, payload=payload)

    r = client.post(
        "/api/family/game-nights",
        json={"mode": "quiz", "teams": ["Red", "Blue"], "start_time": "2027-03-05T19:00:00", "user": "someone_else"},
    )

    assert r.status_code == 200
    call = cap["calls"][0]
    assert call["url"].endswith("/execute/game_nights")
    body = call["json"]
    assert body["user_context"]["user"] == "u1"  # the caller, not the body's user
    assert body["mode"] == "quiz"
    assert body["teams"] == ["Red", "Blue"]
    assert body["start_time"] == "2027-03-05T19:00:00"


def test_creating_a_plain_night_omits_the_quiz_fields(client, monkeypatch):
    payload = {"status": "SUCCESS", "message": "Scheduled.", "service": "game_nights"}
    cap = _patch_execution(monkeypatch, payload=payload)

    r = client.post("/api/family/game-nights", json={"start_time": "2027-03-05T19:00:00"})

    assert r.status_code == 200
    body = cap["calls"][0]["json"]
    assert "mode" not in body and "teams" not in body


def test_scoring_a_team_forwards_team_and_points(client, monkeypatch):
    payload = {"status": "SUCCESS", "message": "Red now on 3 points.", "service": "game_nights"}
    cap = _patch_execution(monkeypatch, payload=payload)

    r = client.post("/api/family/game-nights/gn-123/score", json={"team": "Red", "points": 3})

    assert r.status_code == 200
    call = cap["calls"][0]
    assert call["url"].endswith("/execute/game_nights")
    body = call["json"]
    assert body["user_context"]["user"] == "u1"
    assert body["action"] == "score"
    assert body["night_id"] == "gn-123"
    assert body["team"] == "Red"
    assert body["points"] == 3


def test_scoring_without_points_defaults_server_side(client, monkeypatch):
    """The body may carry only the team; execution's schema defaults to 1 point."""
    cap = _patch_execution(monkeypatch, payload={"status": "SUCCESS", "message": "ok"})

    r = client.post("/api/family/game-nights/gn-123/score", json={"team": "Blue"})

    assert r.status_code == 200
    body = cap["calls"][0]["json"]
    assert body["team"] == "Blue"
    assert "points" not in body  # the handler's own default applies


def test_the_leaderboard_route_answers_with_the_card(client, monkeypatch):
    payload = {
        "status": "SUCCESS",
        "message": "Standings.",
        "service": "game_nights",
        "detail": {"card": {"kind": "game", "title": "Trivia Friday", "stats": [{"label": "Red", "value": "3 pts"}]}},
    }
    cap = _patch_execution(monkeypatch, payload=payload)

    r = client.post("/api/family/game-nights/gn-123/leaderboard", json={})

    assert r.status_code == 200
    body = cap["calls"][0]["json"]
    assert body["action"] == "leaderboard"
    assert body["night_id"] == "gn-123"
    assert r.json()["detail"]["card"]["stats"] == [{"label": "Red", "value": "3 pts"}]


def test_quiz_night_routes_stay_family_only():
    """External accounts never reach the household's quiz nights."""
    from services.gateway.external_account_guard import allowed_apps_for, external_route_allowed

    creds = {"account_scope": "external", "allowed_apps": ["games"]}
    for path in (
        "/api/family/game-nights",
        "/api/family/game-nights/gn-1/score",
        "/api/family/game-nights/gn-1/leaderboard",
    ):
        assert external_route_allowed(path, allowed_apps_for(creds)) is False, path
