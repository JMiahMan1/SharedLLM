"""External account scope for arcade/games routes.

Family members see the full leaderboards (including external player scores).
External (outside-family) accounts see only their own data and leaderboard
display names + scores, with household identifiers/links stripped.
"""

import sys
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest

# Mock dependencies before importing main (same preamble as other gateway tests).
sys.modules["fastembed"] = MagicMock()
sys.modules["intent_engine"] = MagicMock()
sys.modules["background_worker"] = MagicMock()


class _Resp:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def json(self, content_type=None):
        return self._payload

    async def text(self):
        return ""


def _client(monkeypatch, main, *, get_routes):
    class _Client:
        async def get(self, url, **kwargs):
            handler = get_routes.get(url)
            if handler is None:
                raise AssertionError(f"unexpected GET {url}")
            return _Resp(200, handler(kwargs))

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake)
    monkeypatch.setattr(main, "_safe_json", AsyncMock(side_effect=lambda r: r._payload))


@pytest.mark.asyncio
async def test_scoreboard_external_account_sees_only_own_data(monkeypatch):
    from services.gateway import main

    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "guest1", "display_name": "Guest One", "account_scope": "external", "allowed_apps": ["games"]}),
    )
    # Family directory must NOT be consulted for an external account.
    get_routes = {
        f"{main.ALPACA_ARCADE_URL}/api/players/GUE": lambda kw: {
            "player": {
                "best_score": 120,
                "total_games": 3,
                "games_scored": 2,
                "submits": 5,
                "podiums": 1,
                "crowns": 0,
                "per_game": [
                    {"slug": "family-checkers", "title": "Checkers", "my_best": 120, "my_rank": 2, "my_plays": 3, "top_score": 200, "top_initials": "DAD"},
                ],
            }
        },
        f"{main.IDENTITY_SVC}/api/users/family-directory": lambda kw: (_ for _ in ()).throw(AssertionError("family directory must not be fetched for external accounts")),
    }
    _client(monkeypatch, main, get_routes=get_routes)

    req = MagicMock()
    req.query_params.get.return_value = ""
    req.headers.get.return_value = None
    payload = await main.proxy_arcade_scoreboard(req)

    assert payload["success"] is True
    assert len(payload["players"]) == 1
    row = payload["players"][0]
    assert row["display_name"] == "Guest One"
    assert row["you"] is True
    assert row["best_score"] == 120
    assert row["per_game"][0]["my_best"] == 120
    # No household member identifiers/links leaked.
    assert "username" not in row
    assert "avatar" not in row
    assert "player_url" not in row


@pytest.mark.asyncio
async def test_scoreboard_family_member_sees_family_rows(monkeypatch):
    from services.gateway import main

    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "dad", "account_scope": "family", "is_admin": False}),
    )

    def family_dir(_kw):
        return [
            {"username": "dad", "display_name": "Dad", "avatar": "a.png"},
            {"username": "guest1", "display_name": "Guest One", "avatar": None},
        ]

    def player(_kw):
        pid = _kw["params"]["player_id"]
        return {"player": {"best_score": 50 if pid == "guest1" else 100, "total_games": 1, "games_scored": 1, "submits": 1, "podiums": 0, "crowns": 0, "per_game": []}}

    get_routes = {
        f"{main.IDENTITY_SVC}/api/users/family-directory": family_dir,
        f"{main.ALPACA_ARCADE_URL}/api/players/DAD": player,
        f"{main.ALPACA_ARCADE_URL}/api/players/GUE": player,
    }
    _client(monkeypatch, main, get_routes=get_routes)

    req = MagicMock()
    req.query_params.get.return_value = ""
    req.headers.get.return_value = None
    payload = await main.proxy_arcade_scoreboard(req)

    assert payload["success"] is True
    names = [p["display_name"] for p in payload["players"]]
    # Family member sees everyone, including the external player's score.
    assert "Guest One" in names
    dad = next(p for p in payload["players"] if p["username"] == "dad")
    assert dad["you"] is True
    assert dad["avatar"] == "a.png"
    assert "player_url" in dad


@pytest.mark.asyncio
async def test_highscores_external_account_gets_names_and_scores_only(monkeypatch):
    from services.gateway import main

    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "guest1", "account_scope": "external", "allowed_apps": ["games"]}),
    )

    def highscores(_kw):
        return {
            "players": [
                {"player_id": "dad", "initials": "DAD", "best_score": 500},
                {"player_id": "guest1", "initials": "GUE", "best_score": 120},
            ],
            "games": [
                {"slug": "family-checkers", "title": "Checkers", "scores": [
                    {"player_id": "dad", "initials": "DAD", "score": 500},
                    {"player_id": "guest1", "initials": "GUE", "score": 120},
                ]},
            ],
        }

    _client(monkeypatch, main, get_routes={f"{main.ALPACA_ARCADE_URL}/api/highscores": highscores})

    req = MagicMock()
    req.query_params.get.return_value = ""
    payload = await main.proxy_arcade_highscores(req)

    assert payload["success"] is True
    # Display names/initials + scores visible.
    assert payload["players"] == [
        {"initials": "DAD", "best_score": 500, "you": False},
        {"initials": "GUE", "best_score": 120, "you": True},
    ]
    scores = payload["games"][0]["scores"]
    assert scores == [
        {"initials": "DAD", "score": 500, "you": False},
        {"initials": "GUE", "score": 120, "you": True},
    ]
    # Internal identifiers stripped.
    assert "player_id" not in payload["players"][0]
    assert "player_id" not in scores[0]


@pytest.mark.asyncio
async def test_live_rooms_hidden_for_external_account(monkeypatch):
    from services.gateway import main

    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "guest1", "account_scope": "external", "allowed_apps": ["games"]}),
    )

    payload = await main.proxy_arcade_live(MagicMock())

    assert payload == {"success": True, "arcade_available": True, "rooms": []}
