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
async def test_echo_origin_call_rings_app_and_invokes_echo_transport(monkeypatch):
    """Calling a person at an Echo rings their app via a real CallHub room AND
    starts the native Echo transport. Neither the room nor app_ringing is
    fabricated: the room comes from CallHub, the transport from execution's
    drop_in handler, and the call is recorded so hang-up ends both sides."""
    from contextlib import asynccontextmanager

    import services.gateway.voice_calls as gw_vc
    from services.gateway import calls as gw_calls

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
    monkeypatch.setattr(gw_main._calls, "hub", gw_calls.CallHub())
    # Isolate the voice-call registry from other tests.
    monkeypatch.setattr(gw_vc, "REGISTRY", gw_vc.VoiceCallRegistry())

    creds = ResolvedCredentials(user="jeremiah", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer("call michele", creds, {"satellite": "assist_satellite.den"})
    assert "michele" in reply.lower()
    # The app is rung proactively; the reply reflects whether the Echo picked up.
    assert "app is ringing" in reply.lower()

    # drop_in targeted the resolved person (target_user_id), not a room.
    assert client_calls, "expected the echo transport execution call"
    echo = client_calls[0].last_json or {}
    assert echo.get("target_user_id") == "michele"
    assert echo.get("target_room") is None
    assert echo.get("source_satellite") == "assist_satellite.den"

    # Urgent call notice to the target's Jarvis app, with a real answer room.
    assert sent_notices, "expected an urgent call notice"
    notice = sent_notices[0]
    assert notice["user"] == "michele"
    assert notice["category"] == "call"
    assert "Incoming call" in notice["title"]
    room = notice["data"]["call"]
    assert isinstance(room, str) and room.startswith("call_")
    assert notice["data"]["url"] == f"/family?tab=calls&answer={room}"
    assert notice["actions"][0]["label"] == "Answer"

    # Caller also gets a join notice to the same room.
    caller_notice = next(n for n in sent_notices if n["user"] == "jeremiah")
    assert caller_notice["title"].startswith("Calling ")
    assert caller_notice["data"]["call"] == room
    assert caller_notice["data"]["drop_in"] is False

    # Short Talk DM backs it up.
    assert sent_talks, "expected a Talk DM"
    path, talk = sent_talks[0]
    assert path == "/execute/talk"
    assert talk["action"] == "send"
    assert talk["target_user"] == "michele"

    # The CallHub room is open and ringing the target (real session, not fabricated).
    snap = await gw_main._calls.hub.snapshot("michele")
    assert snap and snap[0]["token"] == room and snap[0]["ringing"] is True

    # The call is recorded so hang-up at this Echo can end both sides.
    reg_snap = await gw_vc.REGISTRY.snapshot()
    assert any(
        s["room"] == room and s["target"] == "michele"
        and s["satellite"] == "assist_satellite.den" and s["app_ringing"] is True
        for s in reg_snap
    )


@pytest.mark.asyncio
async def test_echo_origin_hangup_ends_both_sides(monkeypatch):
    """"Hang up" at the Echo ends the CallHub room (app side) and forwards the
    hang-up to the target's Echo (native Drop In), ending both sides. The
    registry is cleared afterwards."""
    from contextlib import asynccontextmanager

    import services.gateway.voice_calls as gw_vc
    from services.gateway import calls as gw_calls
    from services.gateway.voice_calls import VoiceCallSession

    hub_ended: list = []
    exec_calls: list = []

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"message": "Drop In ended."}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Client:
        def post(self, url, *, headers=None, json=None, timeout=None):
            exec_calls.append((url, json or {}))
            return _Resp()

    @asynccontextmanager
    async def _borrow():
        yield _Client()

    async def _fake_end(room: str, by: str = ""):
        hub_ended.append((room, by))
        return []

    async def _execution_post(path: str, payload: dict, timeout: float = 120.0) -> dict:
        exec_calls.append((path, payload))
        return {"status": "SUCCESS"}

    monkeypatch.setattr(gw_main, "borrow_http_client", _borrow)
    monkeypatch.setattr(gw_main, "EXECUTION_SVC", "http://execution:8002")
    monkeypatch.setattr(gw_main, "INTERNAL_SECRET", "s3cr3t")
    monkeypatch.setattr(gw_main._calls, "hub", gw_calls.CallHub())
    monkeypatch.setattr(gw_main._calls.hub, "end", _fake_end)
    monkeypatch.setattr(gw_main, "_execution_post", _execution_post)
    monkeypatch.setattr(gw_vc, "REGISTRY", gw_vc.VoiceCallRegistry())

    room = "call_abcdef0123456789"
    await gw_vc.REGISTRY.open(VoiceCallSession(
        call_id=room, room=room, caller="jeremiah", caller_display="Jeremiah",
        target="michele", target_display="Michele", satellite="assist_satellite.den",
        target_node="micheles-echo", echo_ringing=True, app_ringing=True, drop_in=False,
    ))

    creds = ResolvedCredentials(user="jeremiah", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer("hang up", creds, {"satellite": "assist_satellite.den"})
    assert reply == "Call ended."
    assert hub_ended == [(room, "jeremiah")]
    assert exec_calls, "expected the hang-up forwarded to execution's drop_in"
    path, body = exec_calls[0]
    assert path == "/execute/drop_in"
    assert body["action"] == "end"
    assert body["source_satellite"] == "assist_satellite.den"
    assert body["target_user_id"] == "michele"
    assert body["user_context"]["user"] == "jeremiah"

    # Registry cleared: nothing left ringing or listed.
    assert (await gw_vc.REGISTRY.snapshot()) == []


@pytest.mark.asyncio
async def test_echo_origin_call_no_auto_answer_without_drop_in_permission(monkeypatch):
    """A caller who may not drop in still rings the target's app, but without
    auto-answer (&drop_in=1): permission boundaries are preserved."""
    from contextlib import asynccontextmanager

    import services.gateway.voice_calls as gw_vc
    from services.gateway import calls as gw_calls

    client_calls: list = []
    sent_notices: list = []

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
            {"username": "kid", "display_name": "Kid"},
        ]

    async def _notify_send(payload: dict) -> bool:
        sent_notices.append(payload)
        return True

    async def _execution_post(path: str, payload: dict, timeout: float = 120.0) -> dict:
        return {"status": "SUCCESS"}

    async def _drop_in_recipients(caller: str, recipients: set[str]) -> set[str]:
        assert caller == "kid"
        return set()  # kid may not drop in on michele

    monkeypatch.setattr(gw_main, "borrow_http_client", _borrow)
    monkeypatch.setattr(gw_main, "EXECUTION_SVC", "http://execution:8002")
    monkeypatch.setattr(gw_main, "INTERNAL_SECRET", "s3cr3t")
    monkeypatch.setattr(gw_main, "_household_users", _household_users)
    monkeypatch.setattr(gw_main._notify, "send", _notify_send)
    monkeypatch.setattr(gw_main, "_execution_post", _execution_post)
    monkeypatch.setattr(gw_main._calls, "hub", gw_calls.CallHub())
    monkeypatch.setattr(gw_main._calls, "drop_in_recipients", _drop_in_recipients)
    monkeypatch.setattr(gw_vc, "REGISTRY", gw_vc.VoiceCallRegistry())

    creds = ResolvedCredentials(user="kid", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer("call michele", creds, {"satellite": "assist_satellite.den"})
    assert "michele" in reply.lower()

    target = sent_notices[0]
    assert target["user"] == "michele"
    assert target["data"]["drop_in"] is False
    assert "&drop_in=1" not in target["data"]["url"]
    assert target["data"]["url"] == f"/family?tab=calls&answer={target['data']['call']}"

    # The echo transport was still invoked for the resolved person.
    assert client_calls and client_calls[0].last_json.get("target_user_id") == "michele"


@pytest.mark.asyncio
async def test_echo_origin_call_resolves_person_dynamically(monkeypatch):
    """A spoken name that needs fuzzy resolution ("Michelle" -> "michele")
    resolves through the household roster; nothing is hardcoded."""
    from contextlib import asynccontextmanager

    import services.gateway.voice_calls as gw_vc
    from services.gateway import calls as gw_calls

    client_calls: list = []

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"success": True, "message": "Ringing Michele."}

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
        return [{"username": "michele", "display_name": "Michele"}]

    async def _notify_send(payload: dict) -> bool:
        return True

    async def _execution_post(path: str, payload: dict, timeout: float = 120.0) -> dict:
        return {"status": "SUCCESS"}

    monkeypatch.setattr(gw_main, "borrow_http_client", _borrow)
    monkeypatch.setattr(gw_main, "EXECUTION_SVC", "http://execution:8002")
    monkeypatch.setattr(gw_main, "INTERNAL_SECRET", "s3cr3t")
    monkeypatch.setattr(gw_main, "_household_users", _household_users)
    monkeypatch.setattr(gw_main._notify, "send", _notify_send)
    monkeypatch.setattr(gw_main, "_execution_post", _execution_post)
    monkeypatch.setattr(gw_main._calls, "hub", gw_calls.CallHub())
    monkeypatch.setattr(gw_vc, "REGISTRY", gw_vc.VoiceCallRegistry())

    creds = ResolvedCredentials(user="jeremiah", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer("call Michelle", creds, {"satellite": "assist_satellite.den"})
    assert "michele" in reply.lower()

    # Resolved dynamically through the roster, no hardcoded target.
    assert client_calls and client_calls[0].last_json.get("target_user_id") == "michele"
    assert client_calls[0].last_json.get("target_room") is None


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


# --- a person's phone/device, from any Jarvis device ------------------------
#
# "drop in on Michele's phone" names a device, not a room. It must target the
# person's SharedLLM app (never another Echo), and the target's app may
# auto-answer only when the existing Drop In settings let this caller in.


@pytest.mark.parametrize(
    ("query", "person", "is_call"),
    [
        ("drop in on Michele's phone", "michele", False),
        ("drop in on Michele\u2019s phone", "michele", False),  # curly apostrophe
        ("drop in on michele's mobile", "michele", False),
        ("drop in on Michele's cell", "michele", False),
        ("drop in on Michele's cell phone", "michele", False),
        ("drop in on Michele's smartphone", "michele", False),
        ("drop in on Michele\u2019s cell phone", "michele", False),
        ("call Michele's phone", "michele", True),
        ("ring Michele's phone", "michele", True),
        ("call mom's cell phone", "mom", True),
        ("Drop In On Michele's Phone.", "michele", False),
    ],
)
def test_a_person_phone_target_is_flagged_as_a_device(query, person, is_call):
    result = parse_drop_in_command(query)
    assert result is not None and result.get("is_phone") is True
    assert result["payload"] == {"action": "start", "target_room": person}
    assert bool(result.get("is_call")) is is_call


@pytest.mark.parametrize(
    ("query", "room"),
    [
        ("drop in on boys room", "boys room"),
        ("drop in on the boys room", "boys room"),
        ("drop in on the den", "den"),
        ("drop in on the kitchen", "kitchen"),
    ],
)
def test_a_room_is_still_a_room_and_not_a_phone(query, room):
    result = parse_drop_in_command(query)
    assert result == {"tool": "DropInRequest", "payload": {"action": "start", "target_room": room}}
    assert "is_phone" not in result


@pytest.mark.parametrize(
    "query",
    [
        "drop in on the phone",  # a device with no person: nothing to resolve
        "call the phone",
        "drop in on the mobile",
        "drop in",  # no target at all
        "call 555-1234",
    ],
)
def test_a_device_with_no_person_is_left_to_the_model(query):
    assert parse_drop_in_command(query) is None


class _PhoneFixture:
    """Gateway plumbing for a phone target: household, notices, call hub, no Echo."""

    def __init__(self) -> None:
        self.notices: list[dict] = []
        self.talks: list[tuple[str, dict]] = []
        self.execution_calls: list[dict] = []
        self.hub = None

    @staticmethod
    async def users(satellite: str) -> list[dict]:
        return [
            {"username": "michele", "display_name": "Michele", "family_role": "mother", "mother_username": None},
            {"username": "kid", "display_name": "Kid", "family_role": "child", "mother_username": "michele"},
            {"username": "household", "display_name": "Household", "family_role": None, "mother_username": None},
        ]

    async def notify(self, payload: dict) -> bool:
        self.notices.append(payload)
        return True

    async def execution_post(self, path: str, payload: dict, timeout: float = 120.0) -> dict:
        self.talks.append((path, payload))
        return {"status": "SUCCESS"}

    def install(self, monkeypatch, *, allow: set[str] | None = None) -> None:
        from contextlib import asynccontextmanager

        from services.gateway import calls as gw_calls

        fixture = self

        class _Resp:
            status = 200

            async def json(self, content_type=None):
                return {"success": True, "message": "should not be reached"}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _Client:
            def post(self, url, *, headers=None, json=None, timeout=None):
                fixture.execution_calls.append(json or {})
                return _Resp()

        @asynccontextmanager
        async def _borrow():
            yield _Client()

        async def _drop_in_recipients(caller: str, recipients: set[str]) -> set[str]:
            return set(recipients) & (allow or set())

        self.hub = gw_calls.CallHub()
        monkeypatch.setattr(gw_main, "borrow_http_client", _borrow)
        monkeypatch.setattr(gw_main, "EXECUTION_SVC", "http://execution:8002")
        monkeypatch.setattr(gw_main, "INTERNAL_SECRET", "s3cr3t")
        monkeypatch.setattr(gw_main, "_household_users", self.users)
        monkeypatch.setattr(gw_main._notify, "send", self.notify)
        monkeypatch.setattr(gw_main, "_execution_post", self.execution_post)
        monkeypatch.setattr(gw_main._calls, "hub", self.hub)
        monkeypatch.setattr(gw_main._calls, "drop_in_recipients", _drop_in_recipients)


@pytest.mark.asyncio
async def test_a_phone_target_bypasses_echo_selection_and_rings_the_app(monkeypatch):
    """No execution /execute/drop_in call: a phone has no Echo to select."""
    fixture = _PhoneFixture()
    fixture.install(monkeypatch, allow={"michele"})

    creds = ResolvedCredentials(user="kid", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer(
        "drop in on Michele's phone", creds, {"satellite": "assist_satellite.den"}
    )

    assert "michele" in reply.lower()
    assert fixture.execution_calls == []
    target = fixture.notices[0]
    assert target["user"] == "michele" and target["category"] == "call"
    room = target["data"]["call"]
    assert isinstance(room, str) and room.startswith("call_")
    assert target["data"] == {
        "call": room, "caller": "Kid", "drop_in": True, "video": False,
        "link": target["data"]["link"], "url": f"/family?tab=calls&answer={room}&drop_in=1",
    }
    assert target["data"]["url"] == f"/family?tab=calls&answer={room}&drop_in=1"
    assert target["actions"] == [{"label": "Answer", "type": "view",
                                  "url": f"/family?tab=calls&answer={room}&drop_in=1"}]
    snap = await fixture.hub.snapshot("michele")
    assert snap and snap[0]["token"] == room and snap[0]["ringing"] is True and snap[0]["drop_in"] is True


@pytest.mark.asyncio
async def test_a_phone_rings_without_drop_in_when_the_caller_may_not_drop_in(monkeypatch):
    fixture = _PhoneFixture()
    fixture.install(monkeypatch, allow=set())

    creds = ResolvedCredentials(user="kid", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer("call Michele's phone", creds, None)

    assert "michele" in reply.lower()
    assert fixture.execution_calls == []
    target = fixture.notices[0]
    room = target["data"]["call"]
    assert target["data"]["drop_in"] is False
    assert target["data"]["url"] == f"/family?tab=calls&answer={room}"
    assert "drop_in" not in target["data"]["url"]
    snap = await fixture.hub.snapshot("michele")
    assert snap and snap[0]["drop_in"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("caller", ["", "Jarvis", "household"])
async def test_an_unidentified_caller_never_auto_answers_the_phone(monkeypatch, caller):
    """The shared voice is not a person: the existing allow-lists cannot permit it."""
    fixture = _PhoneFixture()
    fixture.install(monkeypatch, allow={"michele"})

    creds = ResolvedCredentials(user=caller)
    reply = await gw_main._fast_drop_in_answer("drop in on Michele's phone", creds, None)

    assert "michele" in reply.lower()
    target = fixture.notices[0]
    assert target["data"]["drop_in"] is False
    assert "drop_in" not in target["data"]["url"]


@pytest.mark.asyncio
async def test_the_caller_gets_a_join_notice_to_the_same_room(monkeypatch):
    fixture = _PhoneFixture()
    fixture.install(monkeypatch, allow={"michele"})

    creds = ResolvedCredentials(user="kid", identified_by="voice", via="assistant")
    await gw_main._fast_drop_in_answer("drop in on Michele's phone", creds, None)

    room = fixture.notices[0]["data"]["call"]
    caller_notice = next(n for n in fixture.notices if n["user"] == "kid")
    assert caller_notice["title"].startswith("Calling ")
    assert caller_notice["data"]["call"] == room
    assert caller_notice["data"]["drop_in"] is False
    assert caller_notice["data"]["url"] == f"/family?tab=calls&answer={room}"
    assert caller_notice["actions"][0]["label"] == "Join"
    # A short Talk DM still backs the call up.
    assert [path for path, _ in fixture.talks] == ["/execute/talk"]
    assert fixture.talks[0][1]["target_user"] == "michele"


@pytest.mark.asyncio
async def test_a_phone_target_that_names_nobody_asks_who(monkeypatch):
    fixture = _PhoneFixture()
    fixture.install(monkeypatch)

    creds = ResolvedCredentials(user="kid", identified_by="voice")
    reply = await gw_main._fast_drop_in_answer("drop in on Nobody's phone", creds, None)

    assert "whose phone" in reply.lower()
    assert fixture.execution_calls == [] and fixture.notices == []


@pytest.mark.asyncio
async def test_a_room_phrase_is_never_matched_to_a_person(monkeypatch):
    """A room with a household-like name ("boys room" vs a person "Boy") stays a room."""
    fixture = _PhoneFixture()
    fixture.install(monkeypatch, allow={"michele"})

    async def _users(satellite: str) -> list[dict]:
        return [{"username": "boy", "display_name": "Boys Room", "family_role": None, "mother_username": None}]

    monkeypatch.setattr(gw_main, "_household_users", _users)
    creds = ResolvedCredentials(user="kid", identified_by="voice")
    sent = {}

    class _Resp:
        status = 200

        async def json(self, content_type=None):
            return {"success": True, "message": "Dropping in on the Boys Room."}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Client:
        def post(self, url, *, headers=None, json=None, timeout=None):
            sent.update(json or {})
            return _Resp()

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _borrow():
        yield _Client()

    monkeypatch.setattr(gw_main, "borrow_http_client", _borrow)

    reply = await gw_main._fast_drop_in_answer("drop in on boys room", creds, None)

    assert reply == "Dropping in on the Boys Room."
    assert sent["target_room"] == "boys room"
    assert "target_user_id" not in sent


@pytest.mark.asyncio
async def test_a_phone_target_works_with_no_source_echo_and_no_satellite(monkeypatch):
    """Non-Echo sources (phone, tablet, desktop browser) can start a phone Drop In."""
    fixture = _PhoneFixture()
    fixture.install(monkeypatch, allow={"michele"})

    creds = ResolvedCredentials(user="kid", identified_by="passkey", via="api")
    reply = await gw_main._fast_drop_in_answer("drop in on Michele's phone", creds, None)

    assert "michele" in reply.lower()
    assert fixture.execution_calls == []
    assert fixture.notices[0]["data"]["drop_in"] is True


@pytest.mark.asyncio
async def test_a_person_target_from_a_phone_skips_echo_drop_in_entirely(monkeypatch):
    """No voice satellite (a phone/tablet/desktop source): ring the person, don't fail for want of an Echo."""
    fixture = _PhoneFixture()
    fixture.install(monkeypatch, allow={"michele"})

    creds = ResolvedCredentials(user="kid", identified_by="passkey", via="api")
    reply = await gw_main._fast_drop_in_answer("drop in on Michele", creds, None)

    assert "michele" in reply.lower()
    assert fixture.execution_calls == []  # /execute/drop_in would need an Echo to ask from
    target = fixture.notices[0]
    assert target["user"] == "michele" and target["data"]["drop_in"] is True
    assert target["data"]["url"].endswith("&drop_in=1")


@pytest.mark.asyncio
async def test_an_echo_source_still_goes_through_the_echo_drop_in_handler(monkeypatch):
    """An Echo asking for a person keeps the native Echo Drop In path."""
    fixture = _PhoneFixture()
    fixture.install(monkeypatch, allow={"michele"})

    creds = ResolvedCredentials(user="kid", identified_by="voice", via="assistant")
    reply = await gw_main._fast_drop_in_answer(
        "drop in on Michele", creds, {"satellite": "assist_satellite.den"}
    )

    assert reply == "should not be reached"
    assert len(fixture.execution_calls) == 1
    assert fixture.execution_calls[0]["target_user_id"] == "michele"
    assert fixture.notices == []
