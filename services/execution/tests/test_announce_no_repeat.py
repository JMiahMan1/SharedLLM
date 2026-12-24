"""An announcement that was delivered is reported as delivered: it is never played again.

The report was "Jarvis keeps repeating the announcement despite it being
acknowledged". The clip does play, the speaker answers the service call, and
then the playback check polls the speaker's state. A satellite or a TV does not
always publish the clip's URL (or has already gone idle again by the time the
poll looks), so the check says "not confirmed" - and that used to turn a played
announcement into a FAILURE. The model is then told the step failed and to fix
the root cause, so it announces a second time, and the family hears it twice.

Playback confirmation is evidence, not a delivery gate: once the speaker
accepted the clip, the answer says so (and says the confirmation did not
arrive), and nothing re-sends it.
"""
from __future__ import annotations

from typing import ClassVar
from unittest.mock import AsyncMock, patch

from services.common.tests.asyncio_stub import stub_sleep
from services.execution import main as exec_main
from services.execution.schemas import AnnouncementRequest, UserContext

SPEAKER = "media_player.hall_speaker"
CLIP_ID = "tts-abcdef12"


class _Resp:
    status = 200
    headers: ClassVar[dict] = {}

    async def read(self) -> bytes:
        return b"x"


class _Client:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, timeout=None):
        return _Resp()


def _ctx() -> UserContext:
    return UserContext(user="test", is_admin=True, ha_url="http://ha.local:8123", ha_token="t")


def _states(*entities: dict) -> AsyncMock:
    return AsyncMock(return_value=list(entities))


def _speaker(state: str = "idle", **attrs) -> dict:
    return {"entity_id": SPEAKER, "state": state, "attributes": {"friendly_name": "Hall Speaker", **attrs}}


class _Calls:
    """The hub calls the announcement makes, with the ones that start audio counted apart."""

    def __init__(self) -> None:
        self.all: list[tuple] = []
        self.played: list[tuple] = []

    async def call_service(self, ha_url, ha_token, domain, service, entity_id=None, data=None, **kw):
        self.all.append((domain, service, entity_id, data))
        if service in ("play_media", "play_announcement", "piper", "speak", "announce"):
            self.played.append((domain, service, entity_id, data))
        return {"ok": True}


async def _announce(monkeypatch, *, verification: dict, states, message: str = "Dinner is ready"):
    """Run one announcement through ``_announce_one`` with a fake hub that accepts everything."""
    calls = _Calls()

    async def fake_dispatch(ha_url, ha_token, entity_id, media_url, volume, state, attributes,
                            loaded_components=None, message=""):
        calls.played.append(("media_player", "play_media", entity_id, {"media_content_id": media_url}))
        return {"ok": True, "target": entity_id}

    monkeypatch.setattr(exec_main.ha_client, "call_service", calls.call_service)
    monkeypatch.setattr(exec_main.ha_client, "get_states", AsyncMock(return_value=states))
    monkeypatch.setattr(exec_main.ha_client, "get_state", AsyncMock(return_value=states[0]))
    monkeypatch.setattr(exec_main.ha_client, "get_config", AsyncMock(return_value={"components": []}))
    monkeypatch.setattr(exec_main.ha_client, "get_logbook", AsyncMock(return_value=[]))
    monkeypatch.setattr(exec_main, "verify_playback", AsyncMock(return_value=verification))
    monkeypatch.setattr(exec_main, "detect_tv_type", lambda *a, **k: "esphome")
    monkeypatch.setattr(exec_main, "text_to_speech", AsyncMock(return_value=b"RIFF....WAVE"))
    monkeypatch.setattr(exec_main, "cache_temp_audio", lambda media_id, audio: CLIP_ID)
    monkeypatch.setattr(exec_main, "media_file_url", lambda media_id, user, host: f"http://192.0.2.205:8888/media/{media_id}")
    monkeypatch.setattr(exec_main, "get_public_host", lambda: "192.0.2.205")
    monkeypatch.setattr(exec_main, "TEMP_AUDIO_CACHE", {})
    monkeypatch.setattr(exec_main, "get_client", lambda: _Client())
    stub_sleep(monkeypatch, exec_main, AsyncMock())
    with patch("services.execution.announce_handlers.dispatch_announce", fake_dispatch), \
         patch("services.execution.announce_clips.restore_delay", lambda url: 0.0):
        result = await exec_main._announce_one(
            AnnouncementRequest(user_context=_ctx(), entity_id=SPEAKER, message=message, volume=0.5))
    return result, calls


async def test_an_announcement_the_speaker_accepted_is_never_played_twice(monkeypatch):
    """The clip played and the speaker answered, but the state poll could not see it: still one delivery."""
    result, calls = await _announce(
        monkeypatch,
        verification={"verified": False, "state": "idle", "detail": "Playback not confirmed within 15s. Last state: idle"},
        states=[_speaker("idle")],
    )

    assert [c[2] for c in calls.played] == [SPEAKER], "the announcement was dispatched exactly once"
    assert len(calls.played) == 1, f"exactly one playback call, not a retry: {calls.played}"
    assert result.status == "SUCCESS", "a played announcement is not reported as a failure the model must retry"
    assert "Hall Speaker" in result.message
    assert "confirm" in result.message.lower(), "the answer says the confirmation did not arrive"


async def test_an_announcement_the_speaker_acknowledged_is_reported_as_played(monkeypatch):
    """The speaker acknowledged: idle, then playing the clip, then idle again - one delivery, one success."""
    result, calls = await _announce(
        monkeypatch,
        verification={"verified": True, "detail": "Playback confirmed (state='playing')", "state": "playing"},
        states=[_speaker("playing")],
    )

    assert [c[2] for c in calls.played] == [SPEAKER]
    assert len(calls.played) == 1
    assert result.status == "SUCCESS"
    assert "Announcement sent successfully" in result.message


async def test_a_speaker_that_never_took_the_clip_is_still_a_failure(monkeypatch):
    """Proof of delivery is still required: a dispatch that failed is reported as failed."""
    calls = _Calls()

    async def failing_dispatch(*a, **k):
        return {"ok": False, "error": "Home Assistant returned 400: nope"}

    async def failing_service(ha_url, ha_token, domain, service, entity_id=None, data=None, **kw):
        calls.all.append((domain, service, entity_id, data))
        return {"ok": False, "error": "Home Assistant returned 400: nope"}

    monkeypatch.setattr(exec_main.ha_client, "call_service", failing_service)
    monkeypatch.setattr(exec_main.ha_client, "get_states", AsyncMock(return_value=[_speaker("idle")]))
    monkeypatch.setattr(exec_main.ha_client, "get_state", AsyncMock(return_value=_speaker("idle")))
    monkeypatch.setattr(exec_main.ha_client, "get_logbook", AsyncMock(return_value=[]))
    monkeypatch.setattr(exec_main.ha_client, "get_config", AsyncMock(return_value={"components": []}))
    monkeypatch.setattr(exec_main, "text_to_speech", AsyncMock(return_value=b"RIFF....WAVE"))
    monkeypatch.setattr(exec_main, "cache_temp_audio", lambda media_id, audio: CLIP_ID)
    monkeypatch.setattr(exec_main, "media_file_url", lambda media_id, user, host: f"http://192.0.2.205:8888/media/{media_id}")
    monkeypatch.setattr(exec_main, "get_public_host", lambda: "192.0.2.205")
    monkeypatch.setattr(exec_main, "TEMP_AUDIO_CACHE", {})
    monkeypatch.setattr(exec_main, "get_client", lambda: _Client())
    stub_sleep(monkeypatch, exec_main, AsyncMock())
    monkeypatch.setattr(exec_main, "detect_tv_type", lambda *a, **k: "esphome")
    with patch("services.execution.announce_handlers.dispatch_announce", failing_dispatch), \
         patch("services.execution.announce_handlers.ma_play_announcement",
               AsyncMock(return_value={"ok": False, "error": "no queue"})), \
         patch("services.execution.announce_clips.restore_delay", lambda url: 0.0):
        result = await exec_main._announce_one(
            AnnouncementRequest(user_context=_ctx(), entity_id=SPEAKER, message="Hi", volume=0.5))

    assert result.status == "FAILURE"
    assert "Announcement failed" in result.message
