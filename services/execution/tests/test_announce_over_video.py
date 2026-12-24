"""An announcement never cuts into a video on the TV, and never starts old music after it.

The report: a sound alert interrupted a video on the TV and then music played instead of the video. The
TV's remote entity said ``on`` with a video app in front, while the Music Assistant player of the same TV
still said ``playing`` with a song from a queue left long ago. The announcement went to that player, and
the "restore" afterwards started the old song.
"""
from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from services.common.tests.asyncio_stub import stub_sleep
from services.execution import announce_handlers as ah
from services.execution import main as exec_main
from services.execution.capability_index import CapabilityIndex
from services.execution.schemas import AnnouncementRequest, UserContext
from services.execution.tests.test_announce_no_repeat import _Client

TV, TV_MA = "media_player.room_a_tv", "media_player.room_a_tv_ma"
CAST, CAST_MA = "media_player.room_a_tv_cast", "media_player.room_a_tv_cast_ma"
SAT = "media_player.room_a_satellite"
VIDEO, HOME = "com.example.video.tv", "com.google.android.tvlauncher"
SONG = "library://track/1"


def _cap(eid: str, device: str, integration: str, abilities: tuple[str, ...], **details) -> dict:
    return {"entity_id": eid, "domain": eid.split(".")[0], "device_id": device, "area_id": "room_a",
            "integration": integration, "platform": integration, "abilities": list(abilities),
            "available": True, "details": details}


TV_SET = [_cap(TV, "tv", "androidtv_remote", ("play_media", "launch_app"), device_class="tv"),
          _cap(TV_MA, "tv", "music_assistant", ("play_media", "announce")),
          _cap(CAST, "cast", "cast", ("play_media", "announce", "show_url")),
          _cap(CAST_MA, "cast_ma", "music_assistant", ("play_media", "announce"))]
SATELLITE = _cap(SAT, "sat", "esphome", ("play_media", "announce"))


def _idx(*extra: dict) -> CapabilityIndex:
    return CapabilityIndex([*TV_SET, *extra], {}, [{"area_id": "room_a", "name": "Room A", "aliases": []}])


def _states(app: str = VIDEO, ma_state: str = "playing") -> list[dict]:
    ma = {"app_id": "music_assistant", "mass_player_type": "player"}
    return [{"entity_id": TV, "state": "on", "attributes": {"app_id": app, "friendly_name": "Room A TV"}},
            {"entity_id": TV_MA, "state": ma_state, "attributes": {**ma, "active_queue": "up1", "media_content_id": SONG}},
            {"entity_id": CAST, "state": "off", "attributes": {}},
            {"entity_id": CAST_MA, "state": "off", "attributes": {**ma, "active_queue": CAST}},
            {"entity_id": SAT, "state": "idle", "attributes": {"friendly_name": "Room A satellite"}}]


def test_a_tv_that_is_on_with_a_video_app_is_what_is_really_playing():
    real = ah.real_playing(TV_MA, _states(), _idx())
    assert (real["entity_id"], real["app_id"], real["is_ma"], real["stale_ma"]) == (TV, VIDEO, False, True)


@pytest.mark.parametrize("app", [HOME, "com.google.android.apps.mediashell", "com.google.android.backdrop", ""])
def test_a_home_screen_or_the_cast_shell_is_not_a_video(app):
    assert ah.real_playing(TV_MA, _states(app), _idx())["is_ma"] is True


def test_the_cast_side_of_the_tv_only_makes_the_video_likely():
    real, certain = ah.screen_in_use(CAST_MA, _states(), _idx())
    assert real["app_id"] == VIDEO and certain is False


def test_a_speaker_in_the_room_is_not_the_tv():
    real, _ = ah.screen_in_use(SAT, _states(), _idx(SATELLITE))
    assert not real["is_streaming_app"]


async def _announce(monkeypatch, target: str, states: list[dict], idx: CapabilityIndex, **req):
    sent: list[str] = []
    calls: list[tuple] = []

    async def dispatch(ha_url, ha_token, entity_id, *a, **k):
        sent.append(entity_id)
        return {"ok": True, "target": entity_id}

    async def call_service(ha_url, ha_token, domain, service, entity_id=None, data=None, **kw):
        calls.append((service, entity_id, data))
        return {"ok": True}

    async def get_state(ha_url, ha_token, entity_id):
        return next((s for s in states if s["entity_id"] == entity_id), None)

    async def routing_index(*a):
        return idx

    hub = exec_main.ha_client
    monkeypatch.setattr("services.execution.capability_index.routing_index", routing_index)
    monkeypatch.setattr(hub, "call_service", call_service)
    monkeypatch.setattr(hub, "get_states", AsyncMock(return_value=states))
    monkeypatch.setattr(hub, "get_all_states", AsyncMock(return_value=states), raising=False)
    monkeypatch.setattr(hub, "get_state", get_state)
    monkeypatch.setattr(hub, "get_config", AsyncMock(return_value={"components": []}))
    monkeypatch.setattr(hub, "get_logbook", AsyncMock(return_value=[]))
    monkeypatch.setattr(exec_main, "verify_playback", AsyncMock(return_value={"verified": True, "state": "playing", "detail": ""}))
    monkeypatch.setattr(exec_main, "text_to_speech", AsyncMock(return_value=b"RIFF....WAVE"))
    monkeypatch.setattr(exec_main, "cache_temp_audio", lambda media_id, audio: "tts-1")
    monkeypatch.setattr(exec_main, "media_file_url", lambda media_id, user, host: f"http://192.0.2.1/media/{media_id}")
    monkeypatch.setattr(exec_main, "get_public_host", lambda: "192.0.2.1")
    monkeypatch.setattr(exec_main, "TEMP_AUDIO_CACHE", {})
    monkeypatch.setattr(exec_main, "get_client", lambda: _Client())
    stub_sleep(monkeypatch, exec_main, AsyncMock())
    ctx = UserContext(user="test", is_admin=True, ha_url="http://hub.test", ha_token="t")
    with patch("services.execution.announce_handlers.dispatch_announce", dispatch), \
         patch("services.execution.announce_clips.restore_delay", lambda url: 0.0):
        result = await exec_main._announce_one(
            AnnouncementRequest(user_context=ctx, entity_id=target, message="Test sound", **req))
    old_music = [c for c in calls if c[0] == "media_play" or (c[2] or {}).get("media_content_id") == SONG]
    return result, sent, old_music


@pytest.mark.parametrize("target", [TV_MA, TV, CAST_MA, CAST])
async def test_during_a_video_the_rooms_other_speaker_talks_and_no_music_starts(monkeypatch, target):
    result, sent, old_music = await _announce(monkeypatch, target, _states(), _idx(SATELLITE))
    assert result.status == "SUCCESS" and sent == [SAT] and old_music == []


async def test_with_no_other_speaker_the_video_is_left_alone(monkeypatch):
    result, sent, old_music = await _announce(monkeypatch, TV_MA, _states(), _idx())
    assert sent == [] and old_music == []
    assert "not spoken on" in result.message


async def test_a_likely_video_never_silences_an_announcement(monkeypatch):
    _, sent, old_music = await _announce(monkeypatch, CAST_MA, _states(), _idx())
    assert sent == [CAST_MA] and old_music == []


async def test_an_emergency_still_uses_the_tv_and_starts_no_old_music(monkeypatch):
    _, sent, old_music = await _announce(monkeypatch, TV_MA, _states(), _idx(SATELLITE), emergency_bypass=True)
    assert sent == [TV_MA] and old_music == []
