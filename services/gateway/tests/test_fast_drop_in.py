"""Tier-1 Drop In FastPath: unambiguous commands only."""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest

from services.gateway import main as gw_main
from services.gateway.fast_drop_in import parse_drop_in_command
from services.gateway.orchestrator import normalize_single_turn_call
from services.gateway.schemas import ResolvedCredentials


@pytest.mark.parametrize(
    ("query", "target"),
    [
        ("drop in on the kitchen", "kitchen"),
        ("drop in to the den", "den"),
        ("drop into the office", "office"),
        ("drop in kitchen", "kitchen"),
        ("intercom the living room", "living room"),
        ("Intercom office.", "office"),
        ("  drop   in   on   the   kitchen.  ", "kitchen"),
        ("drop in on room_of:alex", "room_of:alex"),
    ],
)
def test_start_phrases(query: str, target: str):
    assert parse_drop_in_command(query) == {
        "tool": "DropInRequest",
        "payload": {"action": "start", "target_room": target},
    }


@pytest.mark.parametrize(
    "query",
    [
        "hang up",
        "hang up the phone",
        "end drop in",
        "end the drop in",
        "stop drop in",
        "stop the drop-in",
        "end the call",
        "end this call",
        "Hang up!",
    ],
)
def test_end_phrases(query: str):
    assert parse_drop_in_command(query) == {
        "tool": "DropInRequest",
        "payload": {"action": "end"},
    }


@pytest.mark.parametrize(
    "query",
    [
        "drop in the laundry",
        "announce dinner is ready",
        "tell the kitchen dinner is ready",
        "intercom the kitchen dinner is ready",
        "intercom the kitchen and say dinner is ready",
        "drop in on the kitchen and tell them dinner is ready",
        "drop in on the kitchen to say dinner is ready",
        "drop in",
        "drop in on",
        "intercom",
        "turn off the kitchen lights",
        "what is the weather",
        "",
        "   ",
    ],
)
def test_non_drop_in_phrases_are_left_to_the_model(query: str):
    assert parse_drop_in_command(query) is None


@pytest.mark.asyncio
async def test_fast_drop_in_answer_with_pydantic_credentials(monkeypatch) -> None:
    """ResolvedCredentials is a pydantic model, not a dict, so creds.get() must not be called."""

    class _FakeResp:
        def __init__(self) -> None:
            self.status = 200

        async def json(self, content_type=None) -> dict:
            return {"message": "Dropping in on the kitchen."}

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

    class _FakeClient:
        def post(self, url, **kwargs):
            return _FakeResp()

    @asynccontextmanager
    async def _borrow(client):
        yield client

    monkeypatch.setattr(gw_main, "borrow_http_client", lambda: _borrow(_FakeClient()))
    monkeypatch.setattr(gw_main, "EXECUTION_SVC", "http://execution:8002")
    monkeypatch.setattr(gw_main, "INTERNAL_SECRET", "s3cr3t")

    creds = ResolvedCredentials(user="someone")
    result = await gw_main._fast_drop_in_answer("drop in on the kitchen", creds, None)
    assert result == "Dropping in on the kitchen."


@pytest.mark.asyncio
async def test_drop_in_forwards_who_is_asking_and_how(monkeypatch):
    """Execution limits a voice request by via/identified_by; the fast path must pass them on."""
    from contextlib import asynccontextmanager

    from services.gateway import main
    from services.gateway.schemas import ResolvedCredentials

    sent = {}

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"message": "ok"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Client:
        def post(self, url, *, headers=None, json=None, timeout=None):
            sent.update(json or {})
            return _Resp()

    @asynccontextmanager
    async def _borrow():
        yield _Client()

    monkeypatch.setattr(main, "borrow_http_client", _borrow)
    creds = ResolvedCredentials(user="parent-a", is_admin=True, identified_by="voice", via="assistant")
    await main._fast_drop_in_answer("drop in on the kitchen", creds, {"satellite": "assist_satellite.den"})
    ctx = sent["user_context"]
    assert ctx["user"] == "parent-a" and ctx["is_admin"] is True
    assert ctx["identified_by"] == "voice" and ctx["via"] == "assistant"
    assert ctx["voice_satellite"] == "assist_satellite.den"


@pytest.mark.parametrize(
    ("query", "target"),
    [
        ("call the den", "den"),
        ("call the kitchen", "kitchen"),
        ("call office", "office"),
        ("call jeremiah", "jeremiah"),
        ("call michele", "michele"),
        ("call mom", "mom"),
        ("call dad", "dad"),
        ("ring michele", "michele"),
        ("  Call Michele.  ", "michele"),
    ],
)
def test_call_and_ring_phrases(query: str, target: str):
    assert parse_drop_in_command(query) == {
        "tool": "DropInRequest",
        "payload": {"action": "start", "target_room": target},
        "is_call": True,
    }


@pytest.mark.parametrize(
    "query",
    [
        "call me Bob",
        "call it a day",
        "what do you call this",
        "so called",
        "call 911",
        "call 555-1234",
        "call a taxi",
        "call a plumber",
        "call for help",
        "call off the search",
        "call out my name",
        "call",
        "call me",
        "drop in on the kitchen",
    ],
)
def test_call_negative_guards(query: str):
    result = parse_drop_in_command(query)
    if query == "drop in on the kitchen":
        assert result is not None and "is_call" not in result
    else:
        assert result is None


@pytest.mark.asyncio
async def test_call_person_falls_back_to_app_notice_and_chat(monkeypatch):
    """Calling a household user with no reachable Echo rings their app and posts a Talk DM."""
    from contextlib import asynccontextmanager

    client_calls: list = []
    sent_notices: list = []
    sent_talks: list = []

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"success": False, "message": "No Echo reachable for michele"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Client:
        def __init__(self) -> None:
            self.last_json = None

        def post(self, url, *, headers=None, json=None, timeout=None):
            self.last_json = json
            return _Resp()

    @asynccontextmanager
    async def _borrow():
        c = _Client()
        client_calls.append(c)
        yield c

    async def _household_users(satellite: str) -> list[dict]:
        return [
            {"username": "michele", "display_name": "Michele"},
            {"username": "jeremiah", "display_name": "Jeremiah"},
        ]

    async def _notify_send(payload: dict) -> bool:
        sent_notices.append(payload)
        return True

    async def _execution_post(path: str, payload: dict, timeout: float = 120.0) -> dict:
        sent_talks.append((path, payload))
        return {"status": "SUCCESS"}

    monkeypatch.setattr(gw_main, "borrow_http_client", _borrow)
    monkeypatch.setattr(gw_main, "EXECUTION_SVC", "http://execution:8002")
    monkeypatch.setattr(gw_main, "INTERNAL_SECRET", "s3cr3t")
    monkeypatch.setattr(gw_main, "_household_users", _household_users)
    monkeypatch.setattr(gw_main._notify, "send", _notify_send)
    monkeypatch.setattr(gw_main, "_execution_post", _execution_post)

    creds = ResolvedCredentials(user="jeremiah", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer("call michele", creds, {"satellite": "assist_satellite.den"})
    assert "michele" in reply.lower()
    assert "Jarvis app" in reply and "message in chat" in reply

    # drop_in targeted the person (target_user_id), not a room
    assert client_calls, "expected the drop_in execution call"
    payload = client_calls[0].last_json or {}
    assert payload.get("target_user_id") == "michele"
    assert payload.get("target_room") is None

    # urgent call notice to the target's Jarvis app, with a real answer room
    assert sent_notices, "expected an urgent call notice"
    notice = sent_notices[0]
    assert notice["user"] == "michele"
    assert notice["category"] == "call"
    assert "Incoming call" in notice["title"]
    room = notice["data"]["call"]
    assert isinstance(room, str) and room.startswith("call_")
    answer_url = notice["data"]["url"]
    assert answer_url == f"/family?tab=calls&answer={room}"
    assert notice["actions"][0]["label"] == "Answer"

    # caller also gets a join notice without drop_in auto-answer
    caller_notice = next(n for n in sent_notices if n["user"] == "jeremiah")
    assert caller_notice["title"].startswith("Calling ")
    assert caller_notice["data"]["call"] == room
    assert caller_notice["data"]["drop_in"] is False
    assert caller_notice["data"]["url"] == f"/family?tab=calls&answer={room}"

    # short Talk DM so they see it in chat too
    assert sent_talks, "expected a Talk DM"
    path, talk = sent_talks[0]
    assert path == "/execute/talk"
    assert talk["action"] == "send"
    assert talk["target_user"] == "michele"


def test_household_relationships_resolve_mom_and_dad():
    users = [
        {"username": "mom", "display_name": "Michele", "family_role": "mother", "mother_username": None},
        {"username": "dad", "display_name": "Robert", "family_role": "father", "mother_username": None},
        {"username": "kid", "display_name": "Kid", "family_role": "child", "mother_username": "mom"},
    ]
    assert gw_main._match_household_user("mom", users, caller="kid") == "mom"
    assert gw_main._match_household_user("my dad", users, caller="kid") == "dad"
    assert gw_main._match_household_user("mom", users, caller="dad") == "mom"
    # Unknown/ambiguous relationship words don't guess.
    assert gw_main._match_household_user("cat", users, caller="kid") is None
    assert gw_main._match_household_user("dad", users[:1], caller="kid") is None


@pytest.mark.asyncio
async def test_call_mom_rings_real_room_and_marks_drop_in(monkeypatch):
    from contextlib import asynccontextmanager

    from services.gateway import calls as gw_calls

    sent_notices: list[dict] = []
    sent_talks: list = []

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"success": False, "message": "No Echo reachable for mom"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Client:
        def __init__(self) -> None:
            self.last_json = None

        def post(self, url, *, headers=None, json=None, timeout=None):
            self.last_json = json
            return _Resp()

    @asynccontextmanager
    async def _borrow():
        yield _Client()

    async def _household_users(satellite: str) -> list[dict]:
        return [
            {"username": "mom", "display_name": "Michele", "family_role": "mother", "mother_username": None},
            {"username": "kid", "display_name": "Kid", "family_role": "child", "mother_username": "mom"},
        ]

    async def _notify_send(payload: dict) -> bool:
        sent_notices.append(payload)
        return True

    async def _execution_post(path: str, payload: dict, timeout: float = 120.0) -> dict:
        sent_talks.append((path, payload))
        return {"status": "SUCCESS"}

    async def _drop_in_recipients(caller: str, recipients: set[str]) -> set[str]:
        assert caller == "kid" and recipients == {"mom"}
        return {"mom"}

    monkeypatch.setattr(gw_main, "borrow_http_client", _borrow)
    monkeypatch.setattr(gw_main, "EXECUTION_SVC", "http://execution:8002")
    monkeypatch.setattr(gw_main, "INTERNAL_SECRET", "s3cr3t")
    monkeypatch.setattr(gw_main, "_household_users", _household_users)
    monkeypatch.setattr(gw_main._notify, "send", _notify_send)
    monkeypatch.setattr(gw_main, "_execution_post", _execution_post)
    monkeypatch.setattr(gw_main._calls, "hub", gw_calls.CallHub())
    monkeypatch.setattr(gw_main._calls, "drop_in_recipients", _drop_in_recipients)

    creds = ResolvedCredentials(user="kid", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer("call mom", creds, {"satellite": "assist_satellite.den"})
    assert "michele" in reply.lower()
    assert sent_notices and sent_notices[0]["user"] == "mom"
    target_notice = sent_notices[0]
    room = target_notice["data"]["call"]
    assert target_notice["data"]["drop_in"] is True
    assert target_notice["data"]["url"].endswith("&drop_in=1")
    assert target_notice["data"]["url"].startswith(f"/family?tab=calls&answer={room}")
    snap_mom = await gw_main._calls.hub.snapshot("mom")
    assert snap_mom and snap_mom[0]["token"] == room and snap_mom[0]["ringing"] is True
    assert snap_mom[0]["drop_in"] is True


def test_talk_request_normalized_without_tool():
    """{"action": "send", ...} with no tool normalizes to TalkRequest, not HA."""
    out = normalize_single_turn_call({
        "action": "send", "message": "call me back when you can", "target_user": "michele",
    })
    assert out["action"] == "talkrequest"
    assert out["payload"]["action"] == "send"
    assert out["payload"]["target_user"] == "michele"
    assert out["payload"]["message"] == "call me back when you can"


def test_talk_request_target_room_normalized_without_tool():
    """A group-chat send (target_room) without a tool normalizes to TalkRequest."""
    out = normalize_single_turn_call({
        "action": "send", "message": "Dinner is ready", "target_room": "Family",
    })
    assert out["action"] == "talkrequest"
    assert out["payload"]["target_room"] == "Family"
    assert out["payload"]["action"] == "send"


@pytest.mark.asyncio
async def test_drop_in_forwards_person_media_credentials(monkeypatch):
    """Per-person Music Assistant / Audiobookshelf credentials reach execution in the fast path."""
    from contextlib import asynccontextmanager

    from services.gateway import main
    from services.gateway.schemas import ResolvedCredentials

    sent = {}

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"message": "ok"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Client:
        def post(self, url, **kwargs):
            sent.update(kwargs.get("json") or {})
            return _Resp()

    @asynccontextmanager
    async def _borrow():
        yield _Client()

    monkeypatch.setattr(main, "borrow_http_client", _borrow)
    creds = ResolvedCredentials(
        user="parent-a", is_admin=True, identified_by="voice", via="assistant",
        mass_url="http://ma.example.test:8095", mass_token="tok-a", mass_server="household",
        mass_user_id="u-parent-a", audiobookshelf_url="http://abs.example.test",
        audiobookshelf_user="parent-a", audiobookshelf_api_key="abs-key-a",
    )
    await main._fast_drop_in_answer("drop in on the kitchen", creds, {"satellite": "assist_satellite.den"})
    ctx = sent["user_context"]
    assert ctx["mass_user_id"] == "u-parent-a" and ctx["mass_server"] == "household"
    assert ctx["mass_url"] == "http://ma.example.test:8095" and ctx["mass_token"] == "tok-a"
    assert ctx["audiobookshelf_url"] == "http://abs.example.test" and ctx["audiobookshelf_api_key"] == "abs-key-a"
    assert ctx["voice_satellite"] == "assist_satellite.den"
