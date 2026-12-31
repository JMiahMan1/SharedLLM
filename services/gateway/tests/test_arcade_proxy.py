import sys
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

# Mock dependencies before importing main (same preamble as test_calendar_proxy).
sys.modules["fastembed"] = MagicMock()
sys.modules["intent_engine"] = MagicMock()
sys.modules["background_worker"] = MagicMock()


def _game(slug, title="Game", average=0.0, votes=0, benchmark=50.0, plays=0):
    return {
        "slug": slug,
        "title": title,
        "category": "arcade",
        "plays": plays,
        "benchmark_score": benchmark,
        "rating": {"count": votes, "average": average},
    }


def test_rank_prefers_admin_picks_in_order():
    from services.gateway import main

    games = [_game("a", "A"), _game("b", "B"), _game("c", "C")]
    ranked = main._rank_arcade_games(games, ["c", "a"])

    assert [g["slug"] for g in ranked["featured"]] == ["c", "a"]
    assert ranked["featured_source"] == "admin"
    assert all(g["featured"] for g in ranked["featured"])
    assert len(ranked["games"]) == 3


def test_rank_falls_back_to_rating_with_min_votes_then_benchmark():
    from services.gateway import main

    voted = [_game("voted", "Voted", average=4.5, votes=2), _game("quiet", "Quiet", average=5.0, votes=0, benchmark=99.0)]
    ranked = main._rank_arcade_games(voted, [])
    assert ranked["featured_source"] == "rating"
    assert [g["slug"] for g in ranked["featured"]] == ["voted"]

    unvoted = [_game("low", "Low", benchmark=10.0), _game("high", "High", benchmark=90.0)]
    ranked = main._rank_arcade_games(unvoted, [])
    assert ranked["featured_source"] == "benchmark"
    assert [g["slug"] for g in ranked["featured"]] == ["high", "low"]


def test_rank_ignores_unknown_admin_slugs():
    from services.gateway import main

    ranked = main._rank_arcade_games([_game("a")], ["missing"])
    assert ranked["featured_source"] == "benchmark"
    assert [g["slug"] for g in ranked["featured"]] == ["a"]


@pytest.mark.asyncio
async def test_arcade_games_returns_shelf(monkeypatch):
    from services.gateway import main

    async def fake_fetch(sort=None):
        return [_game("invaders", "Invaders", average=5.0, votes=1)]

    async def no_curation():
        return []

    monkeypatch.setattr(main, "_fetch_arcade_games", fake_fetch)
    monkeypatch.setattr(main, "_get_arcade_featured_slugs", no_curation)
    monkeypatch.setattr(main, "_family_published_slugs", AsyncMock(return_value={"invaders"}))

    payload = await main.proxy_arcade_games()

    assert payload["success"] is True
    assert payload["arcade_available"] is True
    assert payload["count"] == 1
    assert payload["play_base"] == main.ALPACA_ARCADE_PUBLIC_URL
    assert payload["featured"][0]["slug"] == "invaders"
    assert payload["games"][0]["slug"] == "invaders"


@pytest.mark.asyncio
async def test_arcade_games_reports_offline(monkeypatch):
    from services.gateway import main

    async def boom(sort=None):
        raise ValueError("connect timeout")

    monkeypatch.setattr(main, "_fetch_arcade_games", boom)

    payload = await main.proxy_arcade_games()

    assert payload["success"] is False
    assert payload["arcade_available"] is False
    assert "connect timeout" not in payload["error"] and "error id" in payload["error"]
    assert payload["games"] == []
    assert payload["count"] == 0


@pytest.mark.asyncio
async def test_arcade_rate_uses_the_signed_in_username_initials(monkeypatch):
    from services.gateway import main

    seen = {}

    class _Resp:
        status = 200

        async def json(self):
            return {"success": True, "rating": {"count": 4, "average": 4.5}}

        async def text(self):
            return ""

    class _Client:
        async def post(self, url, **kwargs):
            seen["url"] = url
            seen["json"] = kwargs.get("json")
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "alex"}),
    )
    request = MagicMock()
    request.json = AsyncMock(return_value={"stars": 4})

    response = await main.proxy_arcade_rate("space-invaders", request)

    assert seen["url"] == f"{main.ALPACA_ARCADE_URL}/api/games/space-invaders/rate"
    assert seen["json"] == {"stars": 4, "initials": "ALE"}
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_arcade_rate_rejects_an_out_of_range_vote(monkeypatch):
    from services.gateway import main

    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "alex"}),
    )
    request = MagicMock()
    request.json = AsyncMock(return_value={"stars": 6})

    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_rate("space-invaders", request)

    assert exc.value.status_code == 422


def test_arcade_callsign_is_the_first_three_letters_of_the_account():
    from services.gateway import main

    assert main._arcade_initials("alex") == "ALE"
    assert main._arcade_initials("Sam") == "SAM"
    assert main._arcade_initials("kate.rivera") == "KAT"
    assert main._arcade_initials("") == "YOU"


@pytest.mark.asyncio
async def test_arcade_scoreboard_reads_each_family_member(monkeypatch):
    from services.gateway import main

    class _Resp:
        def __init__(self, status, payload):
            self.status = status
            self._payload = payload

        async def json(self):
            return self._payload

    class _Client:
        async def get(self, url, **kwargs):
            if url.endswith("/api/users/family-directory"):
                return _Resp(200, [
                    {"username": "alex", "display_name": "Alex"},
                    {"username": "sam", "display_name": "Sam"},
                ])
            if url.endswith("/api/players/ALE"):
                return _Resp(200, {"player": {"best_score": 62960, "games_scored": 9, "crowns": 9, "podiums": 9, "submits": 15, "total_games": 20}})
            return _Resp(404, {})

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "alex"}),
    )
    request = MagicMock()
    request.headers = {"Authorization": "Bearer test-key"}

    payload = await main.proxy_arcade_scoreboard(request)

    assert payload["arcade_available"] is True
    assert [p["username"] for p in payload["players"]] == ["alex", "sam"]
    assert payload["players"][0]["initials"] == "ALE"
    assert payload["players"][0]["best_score"] == 62960
    assert payload["players"][0]["you"] is True
    assert payload["players"][1]["best_score"] == 0
    assert payload["players"][1]["you"] is False


@pytest.mark.asyncio
async def test_arcade_scoreboard_carries_the_games_each_member_played(monkeypatch):
    from services.gateway import main

    class _Resp:
        def __init__(self, status, payload):
            self.status = status
            self._payload = payload

        async def json(self):
            return self._payload

    class _Client:
        async def get(self, url, **kwargs):
            if url.endswith("/api/users/family-directory"):
                return _Resp(200, [{"username": "alex", "display_name": "Alex"}])
            if url.endswith("/api/players/ALE"):
                return _Resp(200, {"player": {
                    "best_score": 4200, "games_scored": 1, "crowns": 1, "podiums": 1, "submits": 2, "total_games": 7,
                    "per_game": [
                        {"slug": "family-telly-swing", "title": "Telly Swing", "my_best": 4200, "my_rank": 1, "my_plays": 2},
                        {"slug": "family-petal-swap", "title": "Petal Swap", "my_best": None, "my_rank": None, "my_plays": 0},
                    ],
                }})
            return _Resp(404, {})

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "alex"}),
    )
    request = MagicMock()
    request.headers = {}
    request.query_params = {"collection": "family"}

    payload = await main.proxy_arcade_scoreboard(request)

    me = payload["players"][0]
    # The family board's player card opens the family collection, not the arcade.
    assert me["player_url"].endswith("/player/ALE?collection=family")
    # Only games actually played are carried, so the payload stays lean.
    assert [g["slug"] for g in me["per_game"]] == ["family-telly-swing"]
    assert me["per_game"][0]["my_best"] == 4200
    assert me["per_game"][0]["my_rank"] == 1


@pytest.mark.asyncio
async def test_arcade_score_is_saved_under_the_signed_in_member(monkeypatch):
    from services.gateway import main

    seen = {}

    class _Resp:
        status = 200

        async def json(self):
            return {"success": True, "score": 1234}

        async def text(self):
            return ""

    class _Client:
        async def post(self, url, **kwargs):
            seen["url"] = url
            seen["json"] = kwargs.get("json")
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "sam"}),
    )
    request = MagicMock()
    request.json = AsyncMock(return_value={"score": 1234, "capture_id": "capture-1"})

    response = await main.proxy_arcade_score("space-invaders", request)

    assert seen["url"] == f"{main.ALPACA_ARCADE_URL}/api/games/space-invaders/scores"
    assert seen["json"] == {
        "initials": "SAM",
        "score": 1234,
        "player_id": "sam",
        "capture_id": "capture-1",
    }
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_arcade_score_requires_a_captured_score(monkeypatch):
    from services.gateway import main

    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "sam"}),
    )
    request = MagicMock()
    request.json = AsyncMock(return_value={"score": 1234})

    with pytest.raises(main.HTTPException) as exc:
        await main.proxy_arcade_score("space-invaders", request)
    assert exc.value.status_code == 422
    assert "captured" in exc.value.detail


@pytest.mark.asyncio
async def test_a_personal_best_score_sends_the_encouraging_round(monkeypatch):
    from services.gateway import main

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"success": True, "score": 1234, "personal_best": True, "title": "Space Invaders", "dethroned": ["sam"]}

        async def text(self):
            return ""

    seen = {}

    class _Client:
        async def post(self, url, **kwargs):
            seen["url"] = url
            seen["json"] = kwargs.get("json")
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    rounds = []

    async def game_score_notices(*, slug, payload, user, score, title, now=None):
        rounds.append({"slug": slug, "payload": payload, "user": user, "score": score, "title": title})
        return 0

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "alex"}))
    monkeypatch.setattr(main, "_family_published_slugs", AsyncMock(return_value={"space-invaders", "family-checkers"}))
    monkeypatch.setattr("services.gateway.notices.game_score_notices", game_score_notices)
    request = MagicMock()
    request.json = AsyncMock(return_value={"score": 1234, "capture_id": "capture-1"})

    response = await main.proxy_arcade_score("space-invaders", request)

    assert response.status_code == 200
    assert rounds == [{
        "slug": "space-invaders", "user": "alex", "score": 1234, "title": "Space Invaders",
        "payload": {"success": True, "score": 1234, "personal_best": True, "title": "Space Invaders", "dethroned": ["sam"]},
    }]
    assert seen["url"] == f"{main.ALPACA_ARCADE_URL}/api/games/space-invaders/scores"
    assert seen["json"] == {"initials": "ALE", "score": 1234, "player_id": "alex", "capture_id": "capture-1"}


@pytest.mark.asyncio
async def test_a_score_without_a_personal_best_or_a_dethrone_sends_no_round(monkeypatch):
    from services.gateway import main

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"success": True, "score": 10}

        async def text(self):
            return ""

    class _Client:
        async def post(self, url, **kwargs):
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    rounds = []

    async def game_score_notices(*, slug, payload, user, score, title, now=None):
        rounds.append({"slug": slug, "payload": payload})
        return 0

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "alex"}))
    monkeypatch.setattr("services.gateway.notices.game_score_notices", game_score_notices)
    request = MagicMock()
    request.json = AsyncMock(return_value={"score": 10, "capture_id": "capture-2"})

    response = await main.proxy_arcade_score("space-invaders", request)

    assert response.status_code == 200
    # A plain save is not a round at all: nothing is even asked for.
    assert rounds == []


@pytest.mark.asyncio
async def test_an_arcade_only_score_sends_no_round(monkeypatch):
    """Score encouragements are for Family Games only: the same endpoint also
    records the benchmark shelf's scores, and those stay quiet."""
    from services.gateway import main

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"success": True, "score": 1234, "personal_best": True, "title": "Space Invaders", "dethroned": ["sam"]}

        async def text(self):
            return ""

    class _Client:
        async def post(self, url, **kwargs):
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    rounds = []

    async def game_score_notices(*, slug, payload, user, score, title, now=None):
        rounds.append({"slug": slug, "payload": payload})
        return 0

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "alex"}))
    monkeypatch.setattr(main, "_family_published_slugs", AsyncMock(return_value={"family-checkers", "family-jubilee"}))
    monkeypatch.setattr("services.gateway.notices.game_score_notices", game_score_notices)
    request = MagicMock()
    request.json = AsyncMock(return_value={"score": 1234, "capture_id": "capture-3"})

    response = await main.proxy_arcade_score("space-invaders", request)

    assert response.status_code == 200
    assert rounds == []


@pytest.mark.asyncio
async def test_arcade_games_forwards_the_requested_sort(monkeypatch):
    from services.gateway import main

    seen = {}

    async def fake_fetch(sort=None):
        seen["sort"] = sort
        return [_game("b", "B", average=0, votes=0), _game("a", "A", average=0, votes=0)]

    async def no_curation():
        return []

    monkeypatch.setattr(main, "_fetch_arcade_games", fake_fetch)
    monkeypatch.setattr(main, "_get_arcade_featured_slugs", no_curation)
    monkeypatch.setattr(main, "_family_published_slugs", AsyncMock(return_value={"a", "b"}))
    request = MagicMock()
    request.query_params = {"sort": "plays"}

    payload = await main.proxy_arcade_games(request)

    assert seen["sort"] == "plays"
    assert [g["slug"] for g in payload["games"]] == ["b", "a"]


@pytest.mark.asyncio
async def test_arcade_highscores_marks_the_signed_in_player(monkeypatch):
    from services.gateway import main

    class _Resp:
        status = 200

        async def json(self):
            return {
                "success": True,
                "players": [
                    {"player_id": "alex", "initials": "ALE", "best_score": 62960},
                    {"player_id": "sam", "initials": "SAM", "best_score": 0},
                ],
                "games": [{"slug": "space-invaders", "title": "Space Invaders", "scores": []}],
            }

    class _Client:
        async def get(self, url, **kwargs):
            assert url.endswith("/api/highscores")
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "alex"}),
    )

    payload = await main.proxy_arcade_highscores(MagicMock())

    assert payload["arcade_available"] is True
    assert payload["players"][0]["you"] is True
    assert payload["players"][1]["you"] is False
    assert payload["games"][0]["slug"] == "space-invaders"


@pytest.mark.asyncio
async def test_benchmark_games_show_only_once_published_to_the_family(monkeypatch):
    from services.gateway import main

    async def fake_fetch(sort=None):
        return [_game("published", "P", average=4, votes=2), _game("benchmark-only", "B", average=5, votes=9)]

    monkeypatch.setattr(main, "_fetch_arcade_games", fake_fetch)
    monkeypatch.setattr(main, "_get_arcade_featured_slugs", AsyncMock(return_value=[]))
    monkeypatch.setattr(main, "_family_published_slugs", AsyncMock(return_value={"published"}))

    payload = await main.proxy_arcade_games()

    assert [g["slug"] for g in payload["games"]] == ["published"]
    assert all(g["slug"] != "benchmark-only" for g in payload["featured"])


# ---------------------------------------------------------------- party game TV stage


def _stage_client(seen, payload):
    class _Resp:
        status = 200
        content_type = "application/json"

        async def json(self):
            return payload

        async def text(self):
            return ""

    class _Client:
        async def get(self, url, **kwargs):
            assert kwargs.get("headers", {}).get("X-Internal-Secret") is not None
            seen.append(("GET", url, kwargs.get("params")))
            return _Resp()

        async def post(self, url, **kwargs):
            assert kwargs.get("headers", {}).get("X-Internal-Secret") is not None
            seen.append(("POST", url, kwargs.get("json")))
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    return fake_client


@pytest.mark.asyncio
async def test_arcade_tvs_come_from_execution_discovery_for_the_caller(monkeypatch):
    from services.gateway import main

    seen = []
    screens = [{"id": "ha:media_player.den", "name": "Den TV", "display": "web"}]
    monkeypatch.setattr(main, "shared_http_client", _stage_client(seen, {"screens": screens, "home_assistant": True}))
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "alex"}))

    out = await main.proxy_arcade_tvs(MagicMock(), refresh=True)

    assert out == {"success": True, "tvs": screens, "home_assistant": True}
    assert seen == [("GET", f"{main.EXECUTION_SVC}/execute/stage/screens", {"user_id": "alex", "refresh": "true"})]


@pytest.mark.asyncio
async def test_arcade_cast_sends_only_the_arcades_own_stage_page(monkeypatch):
    from services.gateway import main

    seen = []
    monkeypatch.setattr(main, "shared_http_client", _stage_client(seen, {"success": True}))
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "alex"}))
    request = MagicMock()
    request.json = AsyncMock(return_value={
        "screen_id": "ha:media_player.den", "room_code": "zi-on", "url": "http://evil.example/", "ha_token": "x",
    })

    await main.proxy_arcade_cast(request)

    _method, url, body = seen[0]
    assert url == f"{main.EXECUTION_SVC}/execute/stage/show"
    assert body == {
        "screen_id": "ha:media_player.den",
        "url": f"{main.ALPACA_ARCADE_PUBLIC_URL.rstrip('/')}/tv/ZION",
        "method": "",
        "user_id": "alex",
    }


@pytest.mark.asyncio
async def test_arcade_cast_stop_and_missing_screen(monkeypatch):
    from services.gateway import main

    seen = []
    monkeypatch.setattr(main, "shared_http_client", _stage_client(seen, {"success": True}))
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "alex"}))
    request = MagicMock()
    request.json = AsyncMock(return_value={"screen_id": "cast:abc", "room_code": "ZION", "stop": True})
    await main.proxy_arcade_cast(request)
    assert seen[0][1] == f"{main.EXECUTION_SVC}/execute/stage/stop"

    request.json = AsyncMock(return_value={"room_code": "ZION"})
    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_cast(request)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_admin_can_list_and_end_party_rooms(monkeypatch):
    from services.gateway import main

    seen = []

    class _Resp:
        status = 200
        content_type = "application/json"

        async def json(self):
            return {"success": True}

        async def text(self):
            return ""

    class _Client:
        async def get(self, url, **kwargs):
            seen.append(("GET", url, kwargs.get("headers")))
            return _Resp()

        async def post(self, url, **kwargs):
            seen.append(("POST", url, kwargs.get("headers")))
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(main, "_require_admin", AsyncMock(return_value="alex"))
    monkeypatch.setattr(main, "ARCADE_ADMIN_TOKEN", "tok")
    await main.proxy_party_rooms(MagicMock())
    await main.proxy_party_room_end("zion", MagicMock())
    assert seen[0][:2] == ("GET", f"{main.ALPACA_ARCADE_URL}/api/party/rooms")
    assert seen[1] == ("POST", f"{main.ALPACA_ARCADE_URL}/api/party/rooms/ZION/end", {"X-Arcade-Token": "tok"})


@pytest.mark.asyncio
async def test_party_room_end_requires_an_admin(monkeypatch):
    from services.gateway import main

    async def not_admin(request):
        raise HTTPException(status_code=403, detail="Admin only")

    monkeypatch.setattr(main, "_require_admin", not_admin)
    with pytest.raises(HTTPException) as exc:
        await main.proxy_party_room_end("ZION", MagicMock())
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_arcade_live_lists_rooms_for_any_signed_in_member(monkeypatch):
    from services.gateway import main

    seen = {}

    class _Resp:
        status = 200

        async def json(self):
            return {"success": True, "rooms": [
                {"game": "family-jubilee", "code": "DOVE", "status": "playing", "players": ["Mum"]},
                {"game": "family-checkers"},  # no code: dropped
            ]}

    class _Client:
        async def get(self, url, **kwargs):
            seen["url"] = url
            return _Resp()

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "jordan"}))

    out = await main.proxy_arcade_live(MagicMock())

    assert seen["url"] == f"{main.ALPACA_ARCADE_URL}/api/rooms/live"
    assert out["success"] is True
    assert [r["code"] for r in out["rooms"]] == ["DOVE"]


@pytest.mark.asyncio
async def test_arcade_live_reports_an_unreachable_arcade(monkeypatch):
    import aiohttp

    from services.gateway import main

    class _Client:
        async def get(self, url, **kwargs):
            raise aiohttp.ClientError("down")

    @asynccontextmanager
    async def fake_client():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake_client)
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "jordan"}))

    out = await main.proxy_arcade_live(MagicMock())

    assert out == {"success": False, "arcade_available": False, "rooms": []}


def test_cast_builds_each_games_own_stage_page(monkeypatch):
    """Jubilee's TV page is /jubilee/tv/<CODE>; Parable Party's is /tv/<CODE>.
    The caller names the game, never the URL a household TV is sent to."""
    import services.gateway.main as gw

    monkeypatch.setattr(gw, "ALPACA_ARCADE_PUBLIC_URL", "https://games.example/")
    assert gw._arcade_stage_url("noah", "family-jubilee") == "https://games.example/jubilee/tv/NOAH"
    assert gw._arcade_stage_url("NOAH", "jubilee") == "https://games.example/jubilee/tv/NOAH"
    assert gw._arcade_stage_url("ab-12") == "https://games.example/tv/AB12"
    assert gw._arcade_stage_url("ROOM", "family-good-word") == "https://games.example/tv/ROOM"
    assert gw._arcade_stage_url("NOAH", "family-checkers") == "https://games.example/checkers/tv/NOAH"
    assert gw._arcade_stage_url("", "family-checkers") == "https://games.example/tv-home"
    # An unknown game or a path-shaped one is never a path: the party stage.
    assert gw._arcade_stage_url("ROOM", "../admin") == "https://games.example/tv/ROOM"


# ---------------------------------------------------------------- karaoke TV stage

def test_karaoke_stage_url_builds_correctly(monkeypatch):
    """Karaoke TV stage URL is built from the web UI public URL with queue and track params."""
    import services.gateway.config as gw_cfg
    import services.gateway.main as gw

    monkeypatch.setattr(gw_cfg, "ALPACA_WEB_URL", "https://jarvis.example/")
    # Basic URL without params
    assert gw._karaoke_stage_url() == "https://jarvis.example/tv/karaoke"
    # With queue ID
    assert gw._karaoke_stage_url("queue-123") == "https://jarvis.example/tv/karaoke?queue=queue-123"
    # With track URI
    assert gw._karaoke_stage_url("", "track-uri-456") == "https://jarvis.example/tv/karaoke?track=track-uri-456"
    # With both
    assert gw._karaoke_stage_url("queue-123", "track-uri-456") == "https://jarvis.example/tv/karaoke?queue=queue-123&track=track-uri-456"
    # Special characters in queue/track are preserved (they're already URL-safe)
    assert gw._karaoke_stage_url("queue_abc", "spotify:track:xyz") == "https://jarvis.example/tv/karaoke?queue=queue_abc&track=spotify:track:xyz"


@pytest.mark.asyncio
async def test_proxy_karaoke_tvs_calls_execution_stage_screens(monkeypatch):
    """GET /api/karaoke/tvs proxies to execution service's stage/screens endpoint."""
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, MagicMock

    import services.gateway.main as gw

    class _Resp:
        status = 200
        async def json(self):
            return {"screens": [{"id": "cast:abc", "name": "Living Room TV", "platform": "cast", "state": "on", "display": "web", "methods": ["cast_web"], "method_labels": ["Google Cast (live page)"], "source": "mdns"}], "home_assistant": True}

    class _Client:
        async def get(self, *args, **kwargs):
            return _Resp()

    @asynccontextmanager
    async def fake_shared_client():
        yield _Client()

    monkeypatch.setattr(gw, "shared_http_client", fake_shared_client)
    monkeypatch.setattr(gw, "_require_identity_from_request", AsyncMock(return_value={"user": "testuser"}))
    monkeypatch.setattr(gw, "EXECUTION_SVC", "http://execution:8000")
    monkeypatch.setattr(gw, "INTERNAL_SECRET", "test-secret")

    request = MagicMock()
    request.query_params = {"refresh": "true"}
    result = await gw.proxy_karaoke_tvs(request, refresh=True)

    assert result["success"] is True
    assert len(result["tvs"]) == 1
    assert result["tvs"][0]["name"] == "Living Room TV"
    assert result["home_assistant"] is True


@pytest.mark.asyncio
async def test_proxy_karaoke_cast_shows_stage_on_screen(monkeypatch):
    """POST /api/karaoke/cast sends the karaoke stage URL to execution service."""
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, MagicMock

    import services.gateway.config as gw_cfg
    import services.gateway.main as gw

    class _Resp:
        status = 200
        async def json(self):
            return {"success": True, "screen": {"name": "Living Room TV"}, "method": "cast_web"}

    class _Client:
        async def post(self, url, **kwargs):
            return _Resp()

    @asynccontextmanager
    async def fake_shared_client():
        yield _Client()

    monkeypatch.setattr(gw, "shared_http_client", fake_shared_client)
    monkeypatch.setattr(gw, "_require_identity_from_request", AsyncMock(return_value={"user": "testuser"}))
    monkeypatch.setattr(gw, "EXECUTION_SVC", "http://execution:8000")
    monkeypatch.setattr(gw, "INTERNAL_SECRET", "test-secret")
    monkeypatch.setattr(gw_cfg, "ALPACA_WEB_URL", "https://jarvis.example/")

    request = MagicMock()
    request.json = AsyncMock(return_value={
        "screen_id": "cast:abc",
        "queue_id": "queue-123",
        "track_uri": "spotify:track:xyz",
    })
    response = await gw.proxy_karaoke_cast(request)

    assert response.status_code == 200


def test_normalize_karaoke_lyrics_accepts_plain_text():
    import services.gateway.main as gw

    lines, synced = gw._normalize_karaoke_lyrics("Hello\nWorld\n")
    assert synced is False
    assert lines == [{"time": 0, "text": "Hello"}, {"time": 0, "text": "World"}]


def test_normalize_karaoke_lyrics_accepts_timed_lines():
    import services.gateway.main as gw

    lines, synced = gw._normalize_karaoke_lyrics([
        {"time": 12.5, "text": "First line"},
        {"timestamp": 15, "line": "Second line"},
    ])
    assert synced is True
    assert lines == [
        {"time": 12.5, "text": "First line"},
        {"time": 15.0, "text": "Second line"},
    ]


def test_normalize_karaoke_lyrics_accepts_wrapped_payload_and_empty():
    import services.gateway.main as gw

    lines, synced = gw._normalize_karaoke_lyrics({"lyrics": ["A", "B"]})
    assert synced is False
    assert lines == [{"time": 0, "text": "A"}, {"time": 0, "text": "B"}]
    assert gw._normalize_karaoke_lyrics(None) == (None, False)
    assert gw._normalize_karaoke_lyrics({"lyrics": []}) == (None, False)


@pytest.mark.asyncio
async def test_proxy_karaoke_lyrics_returns_ma_lyrics(monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, MagicMock

    import services.gateway.main as gw

    class _Resp:
        status = 200
        async def json(self):
            return {"result": [{"time": 1.0, "text": "Sing along"}]}

    class _Client:
        async def post(self, url, **kwargs):
            self.url = url
            self.kwargs = kwargs
            return _Resp()

    client = _Client()

    @asynccontextmanager
    async def fake_shared_client():
        yield client

    monkeypatch.setattr(gw, "shared_http_client", fake_shared_client)
    monkeypatch.setattr(gw, "_require_identity_from_request", AsyncMock(return_value={"user": "testuser"}))
    monkeypatch.setattr(gw, "EXECUTION_SVC", "http://execution:8000")
    monkeypatch.setattr(gw, "INTERNAL_SECRET", "test-secret")

    request = MagicMock()
    request.json = AsyncMock(return_value={"track_uri": "spotify:track:xyz"})
    result = await gw.proxy_karaoke_lyrics(request)

    assert result["success"] is True
    assert result["synced"] is True
    assert result["lyrics"] == [{"time": 1.0, "text": "Sing along"}]
    assert client.url == "http://execution:8000/execute/mass/command"
    assert client.kwargs["json"]["command"] == "music/lyrics"


@pytest.mark.asyncio
async def test_proxy_karaoke_lyrics_falls_back_when_unavailable(monkeypatch):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock, MagicMock

    import services.gateway.main as gw

    class _Resp:
        status = 200
        async def json(self):
            return {"result": None}

    class _Client:
        async def post(self, url, **kwargs):
            return _Resp()

    @asynccontextmanager
    async def fake_shared_client():
        yield _Client()

    monkeypatch.setattr(gw, "shared_http_client", fake_shared_client)
    monkeypatch.setattr(gw, "_require_identity_from_request", AsyncMock(return_value={"user": "testuser"}))
    monkeypatch.setattr(gw, "EXECUTION_SVC", "http://execution:8000")
    monkeypatch.setattr(gw, "INTERNAL_SECRET", "test-secret")

    request = MagicMock()
    request.json = AsyncMock(return_value={"track_uri": "spotify:track:xyz"})
    result = await gw.proxy_karaoke_lyrics(request)

    assert result["success"] is True
    assert result["lyrics"] is None
    assert result["synced"] is False
    assert "not available" in result["message"].lower()


@pytest.mark.asyncio
async def test_proxy_karaoke_lyrics_requires_track_uri(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    import services.gateway.main as gw

    monkeypatch.setattr(gw, "_require_identity_from_request", AsyncMock(return_value={"user": "testuser"}))
    request = MagicMock()
    request.json = AsyncMock(return_value={})

    with pytest.raises(gw.HTTPException) as exc:
        await gw.proxy_karaoke_lyrics(request)
    assert exc.value.status_code == 400


@pytest.mark.asyncio
async def test_proxy_karaoke_queue_requires_queue_id(monkeypatch):
    from unittest.mock import AsyncMock, MagicMock

    import services.gateway.main as gw

    monkeypatch.setattr(gw, "_require_identity_from_request", AsyncMock(return_value={"user": "testuser"}))
    request = MagicMock()
    request.method = "GET"
    request.json = AsyncMock(return_value={})

    with pytest.raises(gw.HTTPException) as exc:
        await gw.proxy_karaoke_queue(request, queue_id="")
    assert exc.value.status_code == 422
