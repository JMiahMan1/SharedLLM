"""Shared voice sends and one-turn group sends through Talk."""
from types import SimpleNamespace

from services.execution.schemas import TalkRequest


async def test_household_voice_uses_the_jarvis_bot_and_labels_the_satellite(monkeypatch):
    from services import config
    from services.execution.handlers import talk

    monkeypatch.setattr(talk, "resolve_personal_data_provider", lambda _ctx: None)
    monkeypatch.setattr(config, "NEXTCLOUD_URL", "https://cloud.test")
    bot_credentials = {
        "JARVIS_BOT_NC_USER": "jarvis-bot",
        "JARVIS_BOT_NC_PASS": "bot-password",
    }
    monkeypatch.setattr(config, "runtime_value", lambda attr, _env_name, default="": bot_credentials.get(attr, default))
    calls = []

    async def fake_request(provider, method, endpoint, *, params=None, data=None, timeout=30):
        calls.append((provider, method, endpoint, params, data))
        return True, {"id": 7, "message": data.get("message") if data else ""}, ""

    monkeypatch.setattr(talk, "_talk_request_with_retry", fake_request)
    result = await talk.handle_talk(TalkRequest(
        user_context={
            "user": "household",
            "via": "assistant",
            "voice_satellite": "assist_satellite.jarvis_show",
        },
        action="send",
        token="family-room",
        message="Dinner is ready",
    ))

    assert result.status == "SUCCESS"
    assert calls[0][0].username == "jarvis-bot"
    assert calls[0][4]["message"] == "[From Jarvis Show] Dinner is ready"


async def test_recognized_personal_user_sends_without_a_satellite_prefix(monkeypatch):
    from services.execution.handlers import talk

    provider = SimpleNamespace(username="michele", password="personal-password", base_url="https://cloud.test")
    monkeypatch.setattr(talk, "resolve_personal_data_provider", lambda _ctx: provider)
    calls = []

    async def fake_request(_provider, method, endpoint, *, params=None, data=None, timeout=30):
        calls.append((method, endpoint, params, data))
        return True, {"id": 8, "message": data.get("message") if data else ""}, ""

    monkeypatch.setattr(talk, "_talk_request_with_retry", fake_request)
    result = await talk.handle_talk(TalkRequest(
        user_context={
            "user": "michele",
            "via": "assistant",
            "voice_satellite": "assist_satellite.jarvis_show",
        },
        action="send",
        token="family-room",
        message="Dinner is ready",
    ))

    assert result.status == "SUCCESS"
    assert calls[0][3]["message"] == "Dinner is ready"


async def test_a_fuzzy_spoken_name_finds_the_intended_person(monkeypatch):
    from services.execution.handlers import talk

    monkeypatch.setattr(talk, "resolve_personal_data_provider", lambda _ctx: SimpleNamespace(username="parent"))
    searches = []
    calls = []

    async def fake_request(_provider, method, endpoint, *, params=None, data=None, timeout=30):
        if endpoint.endswith("/autocomplete/get"):
            searches.append(params["search"])
            if params["search"] == "Michelle":
                return True, [], ""
            return True, [{"id": "michele", "label": "Michele Example", "source": "users"}], ""
        calls.append((method, endpoint, params, data))
        if method == "POST" and endpoint.endswith("/api/v4/room"):
            return True, {"token": "dm-michele", "displayName": "Michele Example"}, ""
        return True, {"id": 9, "message": data.get("message") if data else ""}, ""

    monkeypatch.setattr(talk, "_talk_request_with_retry", fake_request)
    result = await talk.handle_talk(TalkRequest(
        user_context={"user": "parent"},
        action="send",
        target_user="Michelle",
        message="Call me when you can",
    ))

    assert result.status == "SUCCESS"
    assert "Mic" in searches
    assert ("POST", "/ocs/v2.php/apps/spreed/api/v4/room", None, {"roomType": "1", "invite": "michele"}) in calls
    assert calls[-1][1] == "/ocs/v2.php/apps/spreed/api/v1/chat/dm-michele"


async def test_target_room_sends_to_a_named_group_in_one_turn(monkeypatch):
    from services.execution.handlers import talk

    monkeypatch.setattr(talk, "resolve_personal_data_provider", lambda _ctx: SimpleNamespace(username="parent"))
    calls = []

    async def fake_request(_provider, method, endpoint, *, params=None, data=None, timeout=30):
        calls.append((method, endpoint, params, data))
        if method == "GET" and endpoint.endswith("/api/v4/room"):
            return True, [{"token": "family-token", "displayName": "Family", "type": 2}], ""
        return True, {"id": 10, "message": data.get("message") if data else ""}, ""

    monkeypatch.setattr(talk, "_talk_request_with_retry", fake_request)
    result = await talk.handle_talk(TalkRequest(
        user_context={"user": "parent"},
        action="send",
        target_room="Family",
        message="Dinner is ready",
    ))

    assert result.status == "SUCCESS"
    assert calls[-1][1] == "/ocs/v2.php/apps/spreed/api/v1/chat/family-token"
    assert calls[-1][3]["message"] == "Dinner is ready"
    assert not any(call[1].endswith("/autocomplete/get") for call in calls)


async def test_target_user_falls_back_to_a_named_group_chat(monkeypatch):
    from services.execution.handlers import talk

    monkeypatch.setattr(talk, "resolve_personal_data_provider", lambda _ctx: SimpleNamespace(username="parent"))
    calls = []

    async def fake_request(_provider, method, endpoint, *, params=None, data=None, timeout=30):
        calls.append((method, endpoint, params, data))
        if method == "GET" and endpoint.endswith("/autocomplete/get"):
            return True, [], ""
        if method == "GET" and endpoint.endswith("/api/v4/room"):
            return True, [{"token": "family-token", "displayName": "Family", "type": 2}], ""
        return True, {"id": 11, "message": data.get("message") if data else ""}, ""

    monkeypatch.setattr(talk, "_talk_request_with_retry", fake_request)
    result = await talk.handle_talk(TalkRequest(
        user_context={"user": "parent"},
        action="send",
        target_user="family chat",
        message="Dinner is ready",
    ))

    assert result.status == "SUCCESS"
    assert calls[-1][1] == "/ocs/v2.php/apps/spreed/api/v1/chat/family-token"
    assert calls[-1][3]["message"] == "Dinner is ready"
    assert not any(call[0] == "POST" and call[1].endswith("/api/v4/room") for call in calls)
