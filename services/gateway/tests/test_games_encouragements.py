"""Games encouragements: one warm line a day, a favourite or a room to play in.

The decision is a pure function (``decide``): the hour, the quiet hours, the
games off, the once-a-day, the suggestion and the open multiplayer room, all
checked without a network. The pass that drives it is checked against a fake
redis, a fake household and fakes for the sources it reads, so the opt-out, the
dedupe and the deep links are all covered.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services.gateway import games_encouragements as enc
from services.gateway.tests.test_private_chat import PEOPLE

TZ = ZoneInfo("UTC")
NOON = datetime(2026, 1, 15, 12, 0, tzinfo=TZ).timestamp()
SEVEN_PM = datetime(2026, 1, 15, 19, 0, tzinfo=TZ).timestamp()


def _facts(user="sam", *, prefs=None, sent_today=frozenset(), suggestion=None, room=None):
    return enc.GameFacts(
        user=user,
        prefs=prefs or {user: {"encouragements": True, "encourage_hour": 19}},
        sent_today=set(sent_today),
        suggestion=suggestion,
        room=room,
    )


def _decide(facts, now=SEVEN_PM):
    return enc.decide(facts=facts, now=now, tz=TZ, token="tok")


# --- The pure decision: what is owed -------------------------------------------------


def test_the_member_in_an_open_room_is_invited_to_join():
    room = {"game": "family-jubilee", "code": "DOVE", "status": "playing", "players": ["Alex"]}
    notice = _decide(_facts(room=room))
    assert notice is not None
    assert notice["category"] == "games"
    assert notice["kind"] == "game_invite"
    # The invite takes the person straight to the game, in the room.
    assert notice["data"]["link"]["route"] == "family"
    assert notice["data"]["link"]["query"] == {"tab": "games", "play": "family-jubilee", "room": "DOVE"}
    assert notice["data"]["link"]["href"] == "/family?tab=games&play=family-jubilee&room=DOVE"


def test_the_suggestion_of_a_favourite_game_is_the_encouragement():
    suggestion = {
        "slug": "family-jubilee", "game": "Family Jubilee", "kind": "favourite",
        "reason": "It is the family favourite right now.",
    }
    notice = _decide(_facts(suggestion=suggestion))
    assert notice is not None
    assert notice["category"] == "games"
    assert notice["kind"] == "game_suggest"
    # The suggestion takes the person straight to that Family Game.
    assert notice["data"]["link"]["query"] == {"tab": "games", "play": "family-jubilee"}
    assert notice["data"]["link"]["href"] == "/family?tab=games&play=family-jubilee"


def test_a_room_beats_a_suggestion_prefers_the_multiplayer_invite():
    room = {"game": "family-checkers", "code": "AB12", "status": "playing", "players": ["Sam"]}
    notice = _decide(_facts(suggestion={"slug": "family-jubilee", "game": "Family Jubilee"}, room=room))
    assert notice["kind"] == "game_invite"


def test_quiet_hours_send_nothing_even_at_the_chosen_hour():
    late = datetime(2026, 1, 15, 23, 0, tzinfo=TZ).timestamp()
    facts = _facts(room={"game": "family-jubilee", "code": "DOVE"}, prefs={"sam": {"encouragements": True, "encourage_hour": 23}})
    assert _decide(facts, now=late) is None


def test_outside_the_chosen_hour_send_nothing():
    facts = _facts(suggestion={"slug": "family-jubilee", "game": "Family Jubilee"}, prefs={"sam": {"encouragements": True, "encourage_hour": 8}})
    assert _decide(facts, now=NOON) is None


def test_the_games_off_means_no_encouragement():
    facts = _facts(room={"game": "family-jubilee", "code": "DOVE"}, prefs={"sam": {"encouragements": False, "encourage_hour": 19}})
    assert _decide(facts) is None


def test_already_encouraged_today_sends_nothing():
    facts = _facts(room={"game": "family-jubilee", "code": "DOVE"}, sent_today={"sam"})
    assert _decide(facts) is None


# --- The pass: dedupe, opt-out, the sources of the decision -------------------------------


class _Redis:
    def __init__(self):
        self.kv: dict[str, str] = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    def get(self, key):
        return self.kv.get(key)


_SENT: list[dict] = []


async def _send(user: str, notice: dict, *, client=None, secret: str = "") -> bool:
    _SENT.append(notice)
    return True


async def _people(client, identity: str, secret: str):
    return dict(PEOPLE)


SHELF = [
    {"slug": "family-jubilee", "title": "Family Jubilee", "rating": {"average": 4.5, "count": 12}},
    {"slug": "family-checkers", "title": "Family Checkers", "rating": {"average": 3.0, "count": 4}},
]


async def _shelf(client):
    return [{k: dict(v) if isinstance(v, dict) else v for k, v in game.items()} for game in SHELF]


async def _live_room(client, family_slugs=None):
    return {"game": "family-jubilee", "code": "DOVE", "status": "playing", "players": ["Alex"]}


async def _no_room(client, family_slugs=None):
    return None


async def _person_prefs(client, identity: str, secret: str, username: str):
    return {username: {"encouragements": True, "encourage_hour": 19}}


@pytest.fixture
def pass_env(monkeypatch):
    import services.gateway.cache as gateway_cache

    redis = _Redis()
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: redis)
    monkeypatch.setattr(enc, "_people_directory", _people)
    monkeypatch.setattr(enc, "_household_tz", lambda: TZ)
    monkeypatch.setattr(enc, "_family_shelf", _shelf)
    monkeypatch.setattr(enc, "_live_room", _live_room)
    monkeypatch.setattr(enc, "_person_prefs", _person_prefs)
    monkeypatch.setattr(enc, "_send", _send)
    return None


@pytest.mark.asyncio
async def test_the_pass_invites_each_member_in_the_open_room(pass_env):
    _SENT.clear()
    sent = await enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM)
    assert sent == len(PEOPLE)
    assert len(_SENT) == len(PEOPLE)
    assert all(n["kind"] == "game_invite" for n in _SENT)
    assert all(n["data"]["link"]["href"] == "/family?tab=games&play=family-jubilee&room=DOVE" for n in _SENT)


@pytest.mark.asyncio
async def test_the_pass_suggests_a_family_game_when_nobody_is_playing(pass_env, monkeypatch):
    monkeypatch.setattr(enc, "_live_room", _no_room)
    _SENT.clear()
    sent = await enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM)
    assert sent == len(PEOPLE)
    assert len(_SENT) == len(PEOPLE)
    assert all(n["kind"] == "game_suggest" for n in _SENT)
    # The suggestion is always a game the family shelf lists, deep-linked to it.
    shelf_slugs = {game["slug"] for game in SHELF}
    assert all(n["data"]["link"]["query"]["play"] in shelf_slugs for n in _SENT)
    assert all(n["data"]["link"]["href"].startswith("/family?tab=games&play=") for n in _SENT)


@pytest.mark.asyncio
async def test_a_second_pass_the_same_day_does_not_send_twice(pass_env, monkeypatch):
    monkeypatch.setattr(enc, "_live_room", _no_room)
    _SENT.clear()
    first = await enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM)
    second = await enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM + enc.CHECK_S)
    assert first == len(PEOPLE)
    assert second == 0
    assert len(_SENT) == len(PEOPLE)


@pytest.mark.asyncio
async def test_the_pass_sends_nothing_when_the_games_are_off(pass_env, monkeypatch):
    async def prefs(client, identity: str, secret: str, username: str):
        return {username: {"encouragements": False, "encourage_hour": 19}}

    monkeypatch.setattr(enc, "_person_prefs", prefs)
    _SENT.clear()
    assert await enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM) == 0
    assert _SENT == []


@pytest.mark.asyncio
async def test_the_pass_sends_nothing_in_the_quiet_hours(pass_env):
    _SENT.clear()
    assert await enc.check_once(_Client(), identity="i", secret="s",
                                now=datetime(2026, 1, 15, 23, 0, tzinfo=TZ).timestamp()) == 0
    assert _SENT == []


class _Client:
    """The pooled HTTP client the pass reads through (identity users, live rooms)."""

    def get(self, url, **kwargs):
        raise AssertionError("the pass reads through the faked sources, not the client")


# --- The Family Games source: the shelf, and rooms on it --------------------------------


class _Resp:
    def __init__(self, status: int, body: dict):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Arcade:
    """A one-answer stand-in for the arcade: ``get`` answers out of ``body``."""

    def __init__(self, body: dict, status: int = 200):
        self._body = body
        self._status = status

    def get(self, url, **kwargs):
        return _Resp(self._status, self._body)


def test_the_suggestion_picks_from_the_family_shelf():
    shelf = [
        {"slug": "family-jubilee", "title": "Family Jubilee", "rating": {"average": 4.5, "count": 12}},
        {"slug": "family-checkers", "title": "Family Checkers", "rating": {"average": 3.0, "count": 4}},
    ]
    out = enc._household_suggestion("sam", "2026-01-15", shelf)
    index = sum(b"sam:2026-01-15") % len(shelf)
    assert out["slug"] == shelf[index]["slug"]
    assert out["game"] == shelf[index]["title"]
    assert out["kind"] == ("favourite" if index == 0 else "recommended")
    assert enc._household_suggestion("sam", "2026-01-16", shelf)["slug"] == shelf[sum(b"sam:2026-01-16") % len(shelf)]["slug"]


def test_an_empty_shelf_suggests_nothing():
    assert enc._household_suggestion("sam", "2026-01-15", []) is None


@pytest.mark.asyncio
async def test_the_shelf_is_the_published_family_games_best_first():
    body = {"games": [
        {"slug": "family-checkers", "title": "Family Checkers", "family_state": "published", "rating": {"average": 3.0, "count": 4}},
        {"slug": "space-invaders", "title": "Space Invaders", "family_state": "published", "rating": {"average": 5.0, "count": 9}},
        {"slug": "draft-game", "title": "Draft", "family_state": "testing", "rating": {"average": 5.0, "count": 9}},
    ]}
    shelf = await enc._family_shelf(_Arcade(body))
    assert [game["slug"] for game in shelf] == ["space-invaders", "family-checkers"]


@pytest.mark.asyncio
async def test_an_arcade_that_cannot_say_suggests_nothing():

    class _Down:
        def get(self, url, **kwargs):
            raise RuntimeError("arcade down")

    assert await enc._family_shelf(_Down()) == []


@pytest.mark.asyncio
async def test_an_arcade_only_room_is_not_an_invite():
    body = {"rooms": [{"game": "space-invaders", "code": "FOX2", "status": "playing", "players": ["Alex"]}]}
    # The room is real, but the game is not on the family shelf: no nudge.
    assert await enc._live_room(_Arcade(body), {"family-jubilee"}) is None


@pytest.mark.asyncio
async def test_a_family_room_still_gets_the_invite():
    body = {"rooms": [
        {"game": "space-invaders", "code": "FOX2", "status": "playing", "players": ["Ale"]},
        {"game": "family-jubilee", "code": "DOVE", "status": "playing", "players": ["Alex", "Sam"]},
    ]}
    room = await enc._live_room(_Arcade(body), {"family-jubilee"})
    assert room and room["code"] == "DOVE"
