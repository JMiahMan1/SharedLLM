"""Current family game leaderboards: family_standings reads the arcade's
family high-score board and returns compact standings marked as read now."""
from contextlib import asynccontextmanager

import pytest

from services.gateway import leaderboards


class _Resp:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def json(self, content_type=None):
        return self._payload

    async def text(self):
        return ""


class _GetCM:
    """An async context manager wrapping a response, like aiohttp's GET."""
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *exc):
        return False


def _client(monkeypatch, *, get_payload=None):
    class _Client:
        def get(self, url, **kwargs):
            return _GetCM(_Resp(200, get_payload))

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(leaderboards, "shared_http_client", fake)


@pytest.mark.asyncio
async def test_family_standings_reads_arcade_family_board(monkeypatch):
    _client(monkeypatch, get_payload={
        "players": [
            {"player_id": "sam", "initials": "SAM", "best_score": 50000},
            {"player_id": "leo", "initials": "LEO", "best_score": 42000},
        ],
        "games": [
            {
                "slug": "space-invaders",
                "title": "Space Invaders",
                "scores": [
                    {"player_id": "sam", "initials": "SAM", "score": 50000},
                    {"player_id": "leo", "initials": "LEO", "score": 42000},
                ],
            },
            {
                "slug": "pac-man",
                "title": "Pac-Man",
                "scores": [
                    {"player_id": "leo", "initials": "LEO", "score": 31000},
                ],
            },
        ],
    })

    standings = await leaderboards.family_standings("space-invaders")

    assert standings["available"] is True
    assert standings["collection"] == "family"
    assert standings["note"] == (
        "Current family game standings, read now (not journal events)."
    )
    assert standings["players"][0]["player"] == "sam"
    assert standings["players"][0]["initials"] == "SAM"
    assert standings["players"][0]["best_score"] == 50000
    assert standings["players"][1]["player"] == "leo"
    assert len(standings["games"]) == 1
    assert standings["games"][0]["slug"] == "space-invaders"
    assert standings["games"][0]["title"] == "Space Invaders"
    assert standings["games"][0]["top"][0]["score"] == 50000


@pytest.mark.asyncio
async def test_family_standings_unreachable_arcade_is_not_available(monkeypatch):
    @asynccontextmanager
    async def broken():
        raise leaderboards.aiohttp.ClientError("connect refused")
        yield  # pragma: no cover

    monkeypatch.setattr(leaderboards, "shared_http_client", broken)

    standings = await leaderboards.family_standings()

    assert standings["available"] is False
    assert standings["collection"] == "family"
    assert standings["players"] == []
    assert standings["games"] == []
