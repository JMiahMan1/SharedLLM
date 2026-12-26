"""The family scores proxy (GET /api/arcade/scores) and the admin person
edits (POST /api/arcade/people/{person}) against a pretend arcade.

Any signed-in member may read the finished matches; external accounts get
empty lists; renaming, re-kind and joining records are admin-only; and the
arcade's own 400 comes through with its explanation.
"""

import json
import sys
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

# Mock dependencies before importing main (same preamble as test_arcade_proxy).
sys.modules["fastembed"] = MagicMock()
sys.modules["intent_engine"] = MagicMock()
sys.modules["background_worker"] = MagicMock()

ARCADE_SCORES = {
    "success": True,
    "results": [
        {"game": "jubilee", "ended_at": 1767000000, "players": [
            {"name": "Alex", "score": 1240, "won": True, "computer": False, "place": 1, "person": 1},
            {"name": "Sam", "score": 980, "won": False, "computer": False, "place": 2, "person": None},
        ]},
    ],
    "people": [
        {"id": 1, "name": "Alex", "kind": "family", "last_played": 1767000000, "games": 3, "wins": 2,
         "by_game": {"jubilee": {"games": 3, "wins": 2, "best": 1240}}},
    ],
}


class _Resp:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def json(self):
        return self._payload

    async def text(self):
        return ""


def _client(monkeypatch, main, routes):
    """A pretend arcade answering the routes it knows, recording the rest."""
    monkeypatch.setattr(main, "ARCADE_ADMIN_TOKEN", "tok")
    seen = {}

    class _Client:
        async def get(self, url, **kwargs):
            seen["GET"] = (url, kwargs)
            handler = routes.get("GET")
            if handler is None:
                raise AssertionError(f"unexpected GET {url}")
            return handler(url, kwargs)

        async def post(self, url, **kwargs):
            seen["POST"] = (url, kwargs)
            handler = routes.get("POST")
            if handler is None:
                raise AssertionError(f"unexpected POST {url}")
            return handler(url, kwargs)

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(main, "shared_http_client", fake)
    monkeypatch.setattr(main, "_caller_is_admin", AsyncMock(return_value=False))
    monkeypatch.setattr(main, "_safe_json", AsyncMock(side_effect=lambda r: r._payload))
    return seen


# ---------------------------------------------------------------- GET /api/arcade/scores


@pytest.mark.asyncio
async def test_a_member_reads_the_family_scores(monkeypatch):
    from services.gateway import main

    seen = _client(monkeypatch, main, {"GET": lambda url, kw: _Resp(200, ARCADE_SCORES)})
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "alex"}))

    payload = await main.proxy_arcade_scores(MagicMock())

    url, kwargs = seen["GET"]
    assert url == f"{main.ALPACA_ARCADE_URL}/api/family/scores"
    assert kwargs["headers"]["X-Arcade-Token"] == main.ARCADE_ADMIN_TOKEN
    assert payload["success"] is True
    assert payload["arcade_available"] is True
    assert payload["results"][0]["game"] == "jubilee"
    assert payload["people"][0]["name"] == "Alex"
    assert payload["is_admin"] is False


@pytest.mark.asyncio
async def test_an_external_account_gets_empty_lists(monkeypatch):
    from services.gateway import main

    def never(url, kwargs):
        raise AssertionError("the arcade must not be asked for an external account")

    _client(monkeypatch, main, {"GET": never})
    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(return_value={"user": "guest1", "account_scope": "external", "allowed_apps": ["games"]}),
    )

    payload = await main.proxy_arcade_scores(MagicMock())

    assert payload == {"success": True, "arcade_available": True, "is_admin": False, "results": [], "people": []}


@pytest.mark.asyncio
async def test_no_login_is_refused(monkeypatch):
    from services.gateway import main

    def never(url, kwargs):
        raise AssertionError("the arcade must not be asked without a login")

    _client(monkeypatch, main, {"GET": never})
    monkeypatch.setattr(
        main,
        "_require_identity_from_request",
        AsyncMock(side_effect=HTTPException(status_code=401, detail="Authentication required")),
    )

    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_scores(MagicMock())

    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_when_the_arcade_is_away_the_card_stays_friendly(monkeypatch):
    import aiohttp

    from services.gateway import main

    def down(url, kwargs):
        raise aiohttp.ClientError("down")

    _client(monkeypatch, main, {"GET": down})
    monkeypatch.setattr(main, "_require_identity_from_request", AsyncMock(return_value={"user": "alex"}))

    payload = await main.proxy_arcade_scores(MagicMock())

    assert payload["success"] is False
    assert payload["arcade_available"] is False
    assert payload["results"] == [] and payload["people"] == []


# ------------------------------------------------------- POST /api/arcade/people/{person}


@pytest.mark.asyncio
async def test_an_admin_renames_a_person(monkeypatch):
    from services.gateway import main

    seen = _client(monkeypatch, main, {"POST": lambda url, kw: _Resp(200, {"success": True})})
    monkeypatch.setattr(main, "_require_admin", AsyncMock(return_value="alex"))
    request = MagicMock()
    request.json = AsyncMock(return_value={"name": "Alex Rivera"})

    await main.proxy_arcade_person_update(1, request)

    url, kwargs = seen["POST"]
    assert url == f"{main.ALPACA_ARCADE_URL}/api/family/people/1"
    assert kwargs["json"] == {"name": "Alex Rivera"}
    assert kwargs["headers"]["X-Arcade-Token"] == main.ARCADE_ADMIN_TOKEN


@pytest.mark.asyncio
async def test_an_admin_marks_a_guest_and_joins_two_records(monkeypatch):
    from services.gateway import main

    seen = _client(monkeypatch, main, {"POST": lambda url, kw: _Resp(200, {"success": True})})
    monkeypatch.setattr(main, "_require_admin", AsyncMock(return_value="alex"))
    request = MagicMock()
    request.json = AsyncMock(return_value={"kind": "guest"})

    await main.proxy_arcade_person_update(2, request)
    assert seen["POST"][1]["json"] == {"kind": "guest"}

    request.json = AsyncMock(return_value={"same_as": 1})
    await main.proxy_arcade_person_update(2, request)
    assert seen["POST"][1]["json"] == {"same_as": 1}


@pytest.mark.asyncio
async def test_only_the_three_fields_pass_on(monkeypatch):
    from services.gateway import main

    seen = _client(monkeypatch, main, {"POST": lambda url, kw: _Resp(200, {"success": True})})
    monkeypatch.setattr(main, "_require_admin", AsyncMock(return_value="alex"))
    request = MagicMock()
    request.json = AsyncMock(return_value={"name": "Sam", "kind": "guest", "same_as": 1, "wins": 99, "admin": True})

    await main.proxy_arcade_person_update(2, request)

    assert seen["POST"][1]["json"] == {"name": "Sam", "kind": "guest", "same_as": 1}


@pytest.mark.asyncio
async def test_a_member_who_is_no_admin_cannot_edit_a_person(monkeypatch):
    from services.gateway import main

    def never(url, kwargs):
        raise AssertionError("a plain member must not reach the arcade")

    _client(monkeypatch, main, {"POST": never})
    monkeypatch.setattr(
        main,
        "_require_admin",
        AsyncMock(side_effect=HTTPException(status_code=403, detail="Admin only")),
    )
    request = MagicMock()
    request.json = AsyncMock(return_value={"name": "Sam"})

    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_person_update(2, request)

    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_the_arcades_own_refusal_comes_through_with_its_words(monkeypatch):
    from services.gateway import main

    _client(monkeypatch, main, {"POST": lambda url, kw: _Resp(400, {"error": "A person cannot be joined to itself."})})
    monkeypatch.setattr(main, "_require_admin", AsyncMock(return_value="alex"))
    request = MagicMock()
    request.json = AsyncMock(return_value={"same_as": 2})

    response = await main.proxy_arcade_person_update(2, request)

    assert response.status_code == 400
    assert json.loads(response.body)["error"] == "A person cannot be joined to itself."


@pytest.mark.asyncio
async def test_bad_bodies_are_refused_before_the_arcade_is_asked(monkeypatch):
    from services.gateway import main

    def never(url, kwargs):
        raise AssertionError("an empty or malformed edit must not reach the arcade")

    _client(monkeypatch, main, {"POST": never})
    monkeypatch.setattr(main, "_require_admin", AsyncMock(return_value="alex"))
    request = MagicMock()
    request.json = AsyncMock(return_value={})

    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_person_update(2, request)
    assert exc.value.status_code == 422

    request.json = AsyncMock(return_value={"kind": "wizard"})
    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_person_update(2, request)
    assert exc.value.status_code == 422

    request.json = AsyncMock(return_value={"name": "   "})
    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_person_update(2, request)
    assert exc.value.status_code == 422

    request.json = AsyncMock(return_value={"same_as": "2"})
    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_person_update(1, request)
    assert exc.value.status_code == 422


@pytest.mark.asyncio
async def test_an_away_arcade_answers_503_with_friendly_words(monkeypatch):
    import aiohttp

    from services.gateway import main

    def down(url, kwargs):
        raise aiohttp.ClientError("down")

    _client(monkeypatch, main, {"POST": down})
    monkeypatch.setattr(main, "_require_admin", AsyncMock(return_value="alex"))
    request = MagicMock()
    request.json = AsyncMock(return_value={"name": "Sam"})

    with pytest.raises(HTTPException) as exc:
        await main.proxy_arcade_person_update(2, request)

    # 502 or 503, the breaker decides; what matters is the plain words, no host text.
    assert exc.value.status_code in (502, 503)
    assert "down" not in exc.value.detail and "error id" in exc.value.detail
