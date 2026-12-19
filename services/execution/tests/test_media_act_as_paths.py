"""Every media playback start uses the identified person's media account.

Regression coverage for the previously missing podcast, web-audio, Roku and
Audiobookshelf->Music Assistant calls: on the household MA server each call
passes ``user`` (the person's mass_user_id), a direct MA token is the person's
own, and a person's own MA server failure returns an error rather than silently
falling back to the household account. All people, URLs and ids are fake.
"""
import asyncio
from unittest.mock import AsyncMock

import pytest

from services.execution.handlers import audiobookshelf as abs_handler
from services.execution.handlers import media as media_handler
from services.execution.handlers import roku as roku_handler
from services.execution.schemas import (
    AudiobookshelfRequest,
    ExecutionResult,
    MediaPlayRequest,
    UserContext,
)

HA_URL = "http://ha.example.test:8123"
HA_TOKEN = "hub-token"
ROKU = "media_player.test_roku"
MA_PLAYER = "media_player.test_roku_ma"
MA_DEFAULT = "u-household-default"
MA_PARENT = "u-parent-a"


class _Calls:
    def __init__(self, handler=None):
        self.calls: list[dict] = []
        self.handler = handler

    async def __call__(self, ha_url, ha_token, domain, service, entity_id="", service_data=None, return_response=False):
        self.calls.append({"domain": domain, "service": service, "entity_id": entity_id,
                           "service_data": dict(service_data or {})})
        if self.handler:
            reply = self.handler(domain, service, entity_id, service_data or {})
            if reply is not None:
                return reply
        return {"ok": True}


def _ctx(user="kid", **extra):
    base = dict(user=user, ha_url=HA_URL, ha_token=HA_TOKEN, mass_server="household", mass_user_id=MA_DEFAULT)
    base.update(extra)
    return UserContext(**base)


def _patch_common(monkeypatch, calls):
    monkeypatch.setattr(media_handler, "MASS_CONFIG_ENTRY_ID", "ce-test")
    monkeypatch.setattr(media_handler.ha_client, "call_service", calls)
    monkeypatch.setattr(roku_handler.ha_client, "call_service", calls)
    monkeypatch.setattr(abs_handler.ha_client, "call_service", calls)


def test_web_audio_passes_the_persons_ma_account(monkeypatch):
    calls = _Calls()
    _patch_common(monkeypatch, calls)
    from services.execution import video_safety
    from services.execution.handlers import video as video_handler

    monkeypatch.setattr(video_safety, "screen_url", AsyncMock(return_value=type(
        "V", (), {"ok": True, "why": None, "age_limit": None})()))
    monkeypatch.setattr(video_handler, "extract_audio_stream_url", AsyncMock(return_value=("http://aac.test/x.m3u8", "Song")))
    monkeypatch.setattr(media_handler, "resolve_mass_entity", AsyncMock(return_value="media_player.kitchen_ma"))
    ctx = _ctx(mass_user_id=MA_PARENT)
    result = asyncio.run(media_handler.play_web_audio("https://video.test/watch?v=1", "media_player.tv", ctx))
    assert result.status == "SUCCESS"
    ma = [c for c in calls.calls if c["domain"] == "music_assistant"]
    assert len(ma) == 1 and ma[0]["service"] == "play_media"
    assert ma[0]["service_data"]["user"] == MA_PARENT


def test_podcast_ma_search_and_play_pass_the_persons_account(monkeypatch):
    def reply(domain, service, entity_id, data):
        if service == "search":
            return {"ok": True, "service_response": {"episodes": [{"uri": "library://podcast/1/episode/2"}]}}
        return None

    calls = _Calls(reply)
    _patch_common(monkeypatch, calls)
    monkeypatch.setattr(roku_handler, "is_roku_device", AsyncMock(return_value=False))
    monkeypatch.setattr(media_handler, "resolve_mass_entity", AsyncMock(return_value="media_player.kitchen_ma"))
    monkeypatch.setattr(abs_handler, "handle_audiobookshelf",
                        AsyncMock(return_value=ExecutionResult(status="FAILURE", message="none", service="abs")))
    ctx = _ctx(mass_user_id=MA_PARENT)
    req = MediaPlayRequest(user_context=ctx, entity_id="media_player.kitchen_ma", query="Test Podcast")
    result = asyncio.run(media_handler.play_podcast(req, "media_player.kitchen_ma", ctx))
    assert result.status == "SUCCESS"
    ma = [c for c in calls.calls if c["domain"] == "music_assistant"]
    assert [c["service"] for c in ma] == ["search", "play_media"]
    assert all(c["service_data"].get("user") == MA_PARENT for c in ma)


def test_podcast_track_fallback_search_and_play_pass_the_persons_account(monkeypatch):
    def reply(domain, service, entity_id, data):
        if service == "search":
            if data.get("media_type") == ["track"]:
                return {"ok": True, "service_response": {"tracks": [{"uri": "library://track/5"}]}}
            return {"ok": True, "service_response": {}}
        return None

    calls = _Calls(reply)
    _patch_common(monkeypatch, calls)
    monkeypatch.setattr(roku_handler, "is_roku_device", AsyncMock(return_value=False))
    monkeypatch.setattr(media_handler, "resolve_mass_entity", AsyncMock(return_value="media_player.kitchen_ma"))
    monkeypatch.setattr(abs_handler, "handle_audiobookshelf",
                        AsyncMock(return_value=ExecutionResult(status="FAILURE", message="none", service="abs")))
    ctx = _ctx(mass_user_id=MA_DEFAULT)
    req = MediaPlayRequest(user_context=ctx, entity_id="media_player.kitchen_ma", query="Unknown Track")
    result = asyncio.run(media_handler.play_podcast(req, "media_player.kitchen_ma", ctx))
    assert result.status == "SUCCESS"
    ma = [c for c in calls.calls if c["domain"] == "music_assistant"]
    assert [c["service"] for c in ma] == ["search", "search", "play_media"]
    assert all(c["service_data"].get("user") == MA_DEFAULT for c in ma)


def test_podcast_direct_url_on_roku_passes_the_persons_account(monkeypatch):
    calls = _Calls()
    _patch_common(monkeypatch, calls)
    monkeypatch.setattr(roku_handler, "is_roku_device", AsyncMock(return_value=True))
    monkeypatch.setattr(roku_handler, "find_ma_player_sibling", AsyncMock(return_value=MA_PLAYER))
    ctx = _ctx(mass_user_id=MA_PARENT)
    req = MediaPlayRequest(user_context=ctx, entity_id=ROKU, query="https://abs.test/podcast.mp3")
    result = asyncio.run(media_handler.play_podcast(req, ROKU, ctx))
    assert result.status == "SUCCESS"
    ma = [c for c in calls.calls if c["domain"] == "music_assistant"]
    assert len(ma) == 1 and ma[0]["service_data"]["user"] == MA_PARENT


def test_roku_music_search_and_play_pass_the_persons_account_and_never_silently_use_household(monkeypatch):
    calls = _Calls(lambda d, s, e, data: {"ok": True, "service_response": {"tracks": [{"uri": "library://track/9", "name": "Song"}]}}
                   if s == "search" else {"ok": True})
    monkeypatch.setattr(roku_handler, "find_ma_player_sibling", AsyncMock(return_value=MA_PLAYER))
    # An unreachable loopback Roku IP makes the ECP launch fail fast; the MA
    # search and play path then runs with the person's account.
    monkeypatch.setattr(roku_handler, "get_roku_ip", AsyncMock(return_value="127.0.0.1"))
    monkeypatch.setattr(roku_handler.ha_client, "call_service", calls)
    ctx = _ctx(mass_user_id=MA_PARENT)
    result = asyncio.run(roku_handler.roku_play_music(HA_URL, HA_TOKEN, ROKU, "Song", "ce-test", user_context=ctx))
    assert result.status == "SUCCESS"
    ma = [c for c in calls.calls if c["domain"] == "music_assistant"]
    assert [c["service"] for c in ma] == ["search", "play_media"]
    assert all(c["service_data"].get("user") == MA_PARENT for c in ma)

    # If the person's MA call fails, do not silently fall back to core
    # media_player (which would play as the household account).
    failing = _Calls(lambda d, s, e, data: {"ok": True} if s == "search" else {"ok": False, "error": "refused"})
    monkeypatch.setattr(roku_handler.ha_client, "call_service", failing)
    result = asyncio.run(roku_handler.roku_play_music(HA_URL, HA_TOKEN, ROKU, "library://playlist/5", "ce-test", user_context=ctx))
    assert result.status == "FAILURE"
    assert [c["service"] for c in failing.calls] == ["play_media"]
    assert all(c["domain"] == "music_assistant" for c in failing.calls)


def test_audiobook_roku_dispatch_passes_user_context_and_act_as(monkeypatch):
    captured = {}

    async def fake_roku(entity, stream_url, title, ha_url, ha_token, user_context=None):
        captured["user_context"] = user_context
        return ExecutionResult(status="SUCCESS", message="ok", service="audiobookshelf")

    real_roku = abs_handler._roku_play_audiobook
    monkeypatch.setattr(abs_handler, "_roku_play_audiobook", fake_roku)
    monkeypatch.setattr(abs_handler.ha_client, "get_state", AsyncMock(return_value={"state": "idle", "attributes": {}}))
    monkeypatch.setattr(roku_handler, "is_roku_device", AsyncMock(return_value=True))
    ctx = _ctx(mass_user_id=MA_PARENT)
    req = AudiobookshelfRequest(action="play", entity_id=ROKU, user_context=ctx, abs_item_id="b1")
    result = asyncio.run(abs_handler._dispatch_stream("http://abs.test/stream.mp3", "audio/mpeg", req, "Book"))
    assert result.status == "SUCCESS"
    assert captured["user_context"] is ctx

    # Direct call to the Roku ABS->MA play carries act_as too.
    calls = _Calls()
    monkeypatch.setattr(roku_handler, "find_ma_player_sibling", AsyncMock(return_value=MA_PLAYER))
    monkeypatch.setattr(roku_handler, "get_roku_ip", AsyncMock(return_value=None))
    monkeypatch.setattr(abs_handler.ha_client, "call_service", calls)
    monkeypatch.setattr(roku_handler.ha_client, "call_service", calls)
    result = asyncio.run(real_roku(ROKU, "http://abs.test/stream.mp3", "Book", HA_URL, HA_TOKEN, user_context=ctx))
    assert result.status == "SUCCESS"
    assert calls.calls[0]["service"] == "play_media" and calls.calls[0]["service_data"]["user"] == MA_PARENT


def test_audiobook_ma_dispatch_uses_the_default_account_when_voice_uncertain(monkeypatch):
    calls = _Calls()
    monkeypatch.setattr(abs_handler.ha_client, "call_service", calls)
    monkeypatch.setattr(abs_handler, "_ma_media_id", AsyncMock(return_value=("library://audiobook/9", None)))
    monkeypatch.setattr(abs_handler.ha_client, "get_state",
                        AsyncMock(return_value={"state": "idle", "attributes": {"app_id": "music_assistant"}}))
    monkeypatch.setattr(abs_handler, "_verify_playback", AsyncMock(return_value=(True, "")))
    from services.execution import playback_check
    monkeypatch.setattr(playback_check, "confirm_playing", AsyncMock(return_value=(True, "")))
    monkeypatch.setattr(roku_handler, "is_roku_device", AsyncMock(return_value=False))
    monkeypatch.setattr(abs_handler, "is_music_assistant_player", lambda a, e: True)
    ctx = _ctx(mass_user_id=MA_DEFAULT)
    req = AudiobookshelfRequest(action="play", entity_id="media_player.kitchen_ma", user_context=ctx, abs_item_id="b1")
    result = asyncio.run(abs_handler._dispatch_stream("http://abs.test/stream.mp3", "audio/mpeg", req, "Book"))
    assert result.status == "SUCCESS"
    ma = [c for c in calls.calls if c["domain"] == "music_assistant"]
    assert ma and ma[0]["service_data"]["user"] == MA_DEFAULT


@pytest.mark.parametrize("path", ["search", "playlists", "recent"])
def test_own_ma_server_failure_returns_error_not_household_fallback(monkeypatch, path):
    import services.execution.main as exec_main
    from services.execution.handlers import mass_client

    creds = {
        "mass_url": "http://mine.example.test:8095", "mass_token": "tok",
        "mass_server": "own", "mass_user_id": "u-own",
        "ha_url": HA_URL, "ha_token": HA_TOKEN, "ha_config_entry_id": "ce",
    }
    async def boom(*a, **k):
        raise mass_client.MASearchError("own server down")
    monkeypatch.setattr(exec_main, "_resolve_mass_ha_creds", AsyncMock(return_value=creds))
    monkeypatch.setattr(mass_client, "search", boom)
    monkeypatch.setattr(mass_client, "get_playlists", boom)
    monkeypatch.setattr(mass_client, "get_recent", boom)
    used_ha = AsyncMock()
    monkeypatch.setattr(exec_main, "_get_ma_playlists_via_ha", used_ha)
    monkeypatch.setattr(exec_main, "_get_ma_recent_via_ha", used_ha)
    monkeypatch.setattr(media_handler.ha_client, "call_service", used_ha)
    from services.execution.handlers import mass_ha_client
    monkeypatch.setattr(mass_ha_client, "search", used_ha)
    if path == "search":
        result = asyncio.run(exec_main.search_ma(user_id="kid", query="q"))
    elif path == "playlists":
        result = asyncio.run(exec_main.get_ma_playlists(user_id="kid"))
    else:
        result = asyncio.run(exec_main.get_ma_recent(user_id="kid"))
    assert result["status"] == "FAILURE"
    assert "own Music Assistant" in result["notice"]
    used_ha.assert_not_awaited()


def test_direct_podcast_url_on_ma_target_acts_as_person_and_refusal_does_not_fallback(monkeypatch):
    calls = _Calls(lambda d, s, e, data: {"ok": False, "error": "refused"})
    _patch_common(monkeypatch, calls)
    monkeypatch.setattr(roku_handler, "is_roku_device", AsyncMock(return_value=False))
    monkeypatch.setattr(media_handler, "resolve_mass_entity", AsyncMock(return_value="media_player.kitchen_ma"))
    monkeypatch.setattr(media_handler, "_is_ma_entity", AsyncMock(return_value=True))
    monkeypatch.setattr(media_handler, "_play_message", AsyncMock(return_value="Playing podcast."))
    ctx = _ctx(mass_user_id=MA_PARENT)
    req = MediaPlayRequest(user_context=ctx, entity_id="media_player.kitchen", query="https://abs.test/ep.mp3")
    result = asyncio.run(media_handler.play_podcast(req, "media_player.kitchen", ctx))
    assert result.status == "FAILURE" and "identified person" in result.message
    assert [(c["domain"], c["service"]) for c in calls.calls] == [("music_assistant", "play_media")]
    assert calls.calls[0]["service_data"]["user"] == MA_PARENT


def test_play_url_on_ma_target_passes_person_and_never_falls_back_on_refusal(monkeypatch):
    calls = _Calls(lambda d, s, e, data: {"ok": True})
    _patch_common(monkeypatch, calls)
    monkeypatch.setattr(media_handler, "resolve_mass_entity", AsyncMock(return_value="media_player.kitchen_ma"))
    monkeypatch.setattr(media_handler, "_is_ma_entity", AsyncMock(return_value=True))
    monkeypatch.setattr(media_handler, "_play_message", AsyncMock(return_value="Playing URL."))
    ctx = _ctx(mass_user_id=MA_PARENT)
    req = MediaPlayRequest(user_context=ctx, entity_id="media_player.kitchen", media_content_id="https://radio.test/stream")
    result = asyncio.run(media_handler.play_url(req, "media_player.kitchen", ctx))
    assert result.status == "SUCCESS"
    assert [(c["domain"], c["service"]) for c in calls.calls] == [("music_assistant", "play_media")]
    assert calls.calls[0]["service_data"]["user"] == MA_PARENT


def test_own_ma_direct_url_uses_own_token_and_reports_failure_without_household(monkeypatch):
    from services.execution.handlers import mass_client

    calls = _Calls()
    _patch_common(monkeypatch, calls)
    monkeypatch.setattr(media_handler, "_play_message", AsyncMock(return_value="Playing URL."))
    played = AsyncMock()
    monkeypatch.setattr(mass_client, "get_players", AsyncMock(return_value=[{"player_id": "p1", "display_name": "Kitchen"}]))
    monkeypatch.setattr(mass_client, "match_player", lambda players, entity: players[0])
    monkeypatch.setattr(mass_client, "play_media", played)
    ctx = _ctx(mass_server="own", mass_url="http://mine.example.test:8095", mass_token="tok-own",
               mass_user_id="")
    req = MediaPlayRequest(user_context=ctx, entity_id="media_player.kitchen", media_content_id="https://radio.test/a")
    result = asyncio.run(media_handler.play_url(req, "media_player.kitchen", ctx))
    assert result.status == "SUCCESS"
    played.assert_awaited_once_with("http://mine.example.test:8095", "tok-own", "p1", "https://radio.test/a", "play")
    assert calls.calls == []

    # Own server failure is returned, with no fallback to household HA/MA.
    async def down(*a, **k):
        raise mass_client.MACommandError("own down")
    monkeypatch.setattr(mass_client, "get_players", down)
    result = asyncio.run(media_handler.play_url(req, "media_player.kitchen", ctx))
    assert result.status == "FAILURE" and "own down" in result.message
    assert calls.calls == []


def test_own_ma_browse_returns_failure_and_never_uses_household_ha_library(monkeypatch):
    import services.execution.main as exec_main
    from services.execution.handlers import mass_ha_client

    creds = {
        "mass_url": "http://mine.example.test:8095", "mass_token": "tok",
        "mass_server": "own", "mass_user_id": "u-own",
        "ha_url": HA_URL, "ha_token": HA_TOKEN, "mass_config_entry_id": "ce",
    }
    monkeypatch.setattr(exec_main, "_resolve_mass_ha_creds", AsyncMock(return_value=creds))
    used_ha = AsyncMock()
    monkeypatch.setattr(mass_ha_client, "get_library", used_ha)
    result = asyncio.run(exec_main.get_ma_library(user_id="kid", media_type="TRACKS"))
    assert result["status"] == "FAILURE"
    assert "own Music Assistant" in result["notice"]
    used_ha.assert_not_awaited()
