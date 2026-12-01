"""BUG-25 (P2-T16): failed music search must not play a random track.

`play_music` (services/execution/handlers/media.py) had two fallbacks that
silently played *something else* when the MASS search found nothing:

1. `get_library` with `order_by=random`: a random track from the library.
2. a last-resort `play_media` with the raw query as `media_id` (which MA
   rejects for plain text).

Both are gone: a failed/empty search returns FAILURE "No match for ..." and
nothing is played.

Second half of BUG-25: `enqueue="replace"` was rewritten to `"play"` before
every `music_assistant.play_media` call. The HA service's `enqueue` field
accepts `play|replace|next|replace_next|add` (verified 2026-09-27 against
HA core `music_assistant/services.yaml`, cached in
`.tmp/ha_music_assistant_services.yaml`), and the schema's
`add|next|replace` values all map 1:1, so the request's `enqueue` must pass
through unchanged (replace keeps its clear-queue semantics instead of
degrading to plain play).
"""
import asyncio
from unittest.mock import AsyncMock

from services.execution.handlers import media as media_handler
from services.execution.schemas import MediaPlayRequest, UserContext

P_ROKU = "services.execution.handlers.roku."
P_SAMSUNG = "services.execution.handlers.samsung."

HA_URL = "http://ha.local:8123"
HA_TOKEN = "tok"


def _ctx():
    return UserContext(user="bug25", ha_url=HA_URL, ha_token=HA_TOKEN)


def _req(query: str, enqueue: str = "replace") -> MediaPlayRequest:
    return MediaPlayRequest(
        user_context=UserContext(user="bug25", ha_url=HA_URL, ha_token=HA_TOKEN),
        entity_id="media_player.office",
        query=query,
        enqueue=enqueue,
    )


class _CallRecorder:
    """Stands in for ha_client.call_service; records every call."""

    def __init__(self):
        self.calls: list[dict] = []
        self.responses: dict[str, dict] = {}

    def set(self, service: str, response: dict):
        self.responses[service] = response

    async def __call__(self, ha_url, ha_token, domain, service, entity_id="", service_data=None, return_response=False):
        self.calls.append({"domain": domain, "service": service, "entity_id": entity_id, "service_data": service_data})
        return self.responses.get(service, {"ok": False, "error": f"unexpected {service}"})

    def by_service(self, service: str) -> list[dict]:
        return [c for c in self.calls if c["service"] == service]


def _empty_search():
    return {"ok": True, "service_response": {"service_response": {"tracks": [], "albums": [], "artists": [], "playlists": [], "radio": []}}}


def _track_search(uri="library://track/42"):
    return {"ok": True, "service_response": {"service_response": {"tracks": [{"uri": uri, "name": "Hit"}]}}}


def _patch_common(monkeypatch, recorder: _CallRecorder):
    """Pave every device-detection / resolution seam so play_music reaches the
    plain MASS search path with a recording call_service."""
    monkeypatch.setattr(media_handler, "MASS_CONFIG_ENTRY_ID", "ce-test")
    monkeypatch.setattr(media_handler, "resolve_mass_entity", AsyncMock(return_value="media_player.mass_office"))
    monkeypatch.setattr(f"{P_ROKU}is_roku_device", AsyncMock(return_value=False))
    monkeypatch.setattr(f"{P_SAMSUNG}is_samsung_tv", AsyncMock(return_value=False))
    monkeypatch.setattr(media_handler.ha_client, "call_service", recorder)


def test_failed_search_returns_no_match_without_random_fallback(monkeypatch):
    """Empty MASS search -> FAILURE 'No match', no get_library random, no play_media."""
    recorder = _CallRecorder()
    recorder.set("search", _empty_search())
    _patch_common(monkeypatch, recorder)

    result = asyncio.run(media_handler.play_music(_req("bohemian rhapsody"), "media_player.office", _ctx()))

    assert result.status == "FAILURE"
    assert "No match" in result.message
    assert "bohemian rhapsody" in result.message
    assert recorder.by_service("get_library") == []
    assert recorder.by_service("play_media") == []


def test_search_call_error_returns_no_match(monkeypatch):
    """Search service failure (ok=False) -> FAILURE, same no-fallback contract."""
    recorder = _CallRecorder()
    recorder.set("search", {"ok": False, "error": "HA returned 500"})
    _patch_common(monkeypatch, recorder)

    result = asyncio.run(media_handler.play_music(_req("sde maha"), "media_player.office", _ctx()))

    assert result.status == "FAILURE"
    assert "No match" in result.message
    assert recorder.by_service("get_library") == []
    assert recorder.by_service("play_media") == []


def test_enqueue_replace_passes_through_to_play_media(monkeypatch):
    """enqueue='replace' must reach music_assistant.play_media unchanged."""
    recorder = _CallRecorder()
    recorder.set("search", _track_search())
    recorder.set("play_media", {"ok": True, "status_code": 200})
    _patch_common(monkeypatch, recorder)

    result = asyncio.run(media_handler.play_music(_req("nevermind", enqueue="replace"), "media_player.office", _ctx()))

    assert result.status == "SUCCESS"
    plays = recorder.by_service("play_media")
    assert len(plays) == 1
    assert plays[0]["service_data"]["enqueue"] == "replace"
    assert plays[0]["service_data"]["media_id"] == "library://track/42"


def test_enqueue_next_passes_through_to_play_media(monkeypatch):
    recorder = _CallRecorder()
    recorder.set("search", _track_search())
    recorder.set("play_media", {"ok": True, "status_code": 200})
    _patch_common(monkeypatch, recorder)

    result = asyncio.run(media_handler.play_music(_req("nevermind", enqueue="next"), "media_player.office", _ctx()))

    assert result.status == "SUCCESS"
    plays = recorder.by_service("play_media")
    assert len(plays) == 1
    assert plays[0]["service_data"]["enqueue"] == "next"


def test_direct_uri_enqueue_passes_through(monkeypatch):
    """A direct :// URI also passes its enqueue value through."""
    recorder = _CallRecorder()
    recorder.set("play_media", {"ok": True, "status_code": 200})
    _patch_common(monkeypatch, recorder)

    result = asyncio.run(media_handler.play_music(_req("library://track/7", enqueue="add"), "media_player.office", _ctx()))

    assert result.status == "SUCCESS"
    plays = recorder.by_service("play_media")
    assert len(plays) == 1
    assert plays[0]["service_data"]["enqueue"] == "add"


def test_a_successful_play_lands_on_the_activity_feed(monkeypatch):
    """The dispatcher records a successful play on the person's activity feed."""
    recorder = _CallRecorder()
    recorder.set("search", _track_search())
    recorder.set("play_media", {"ok": True, "status_code": 200})
    _patch_common(monkeypatch, recorder)
    monkeypatch.setattr(media_handler, "resolve_entity", AsyncMock(return_value="media_player.office"))
    playing = {"state": "playing", "attributes": {"media_title": "Nevermind", "friendly_name": "Office"}}
    monkeypatch.setattr(media_handler.ha_client, "get_state", AsyncMock(return_value=playing))
    recorded = AsyncMock()
    monkeypatch.setattr(media_handler.activity, "record", recorded)

    result = asyncio.run(media_handler.handle_media_play(_req("nevermind")))

    assert result.status == "SUCCESS"
    assert result.detail["playback"] == "confirmed"
    recorded.assert_awaited_once()
    args, kwargs = recorded.await_args
    assert args == ("bug25", "music")
    assert kwargs["action"] == "play"
    assert kwargs["item"] == "nevermind"
    assert kwargs["detail"] == {"entity_id": "media_player.office"}


def test_a_failed_play_stays_off_the_activity_feed(monkeypatch):
    """A failed play records nothing - the feed only holds what actually played."""
    recorder = _CallRecorder()
    recorder.set("search", _empty_search())
    _patch_common(monkeypatch, recorder)
    monkeypatch.setattr(media_handler, "resolve_entity", AsyncMock(return_value="media_player.office"))
    monkeypatch.setattr(media_handler.ha_client, "get_state", AsyncMock(return_value={"state": "idle"}))
    recorded = AsyncMock()
    monkeypatch.setattr(media_handler.activity, "record", recorded)

    result = asyncio.run(media_handler.handle_media_play(_req("bohemian rhapsody")))

    assert result.status == "FAILURE"
    recorded.assert_not_awaited()


def test_a_play_the_player_never_starts_is_said_plainly_and_stays_off_the_feed(monkeypatch):
    """Accepted is not playing (2026-11-24: "Playing ..." was said while the speaker stayed idle)."""
    recorder = _CallRecorder()
    recorder.set("search", _track_search())
    recorder.set("play_media", {"ok": True, "status_code": 200})
    _patch_common(monkeypatch, recorder)
    monkeypatch.setattr(media_handler, "resolve_entity", AsyncMock(return_value="media_player.office"))
    idle = {"state": "idle", "attributes": {"friendly_name": "Office Speaker"}}
    monkeypatch.setattr(media_handler.ha_client, "get_state", AsyncMock(return_value=idle))
    recorded = AsyncMock()
    monkeypatch.setattr(media_handler.activity, "record", recorded)

    result = asyncio.run(media_handler.handle_media_play(_req("nevermind")))

    assert result.status == "FAILURE"
    assert result.message == "I started it, but Office Speaker isn't playing it. I'm looking into it."
    assert result.detail["playback"] == "not_started" and "nothing started playing" in result.detail["reason"]
    recorded.assert_not_awaited()


def test_a_player_that_only_reports_on_or_off_keeps_the_success(monkeypatch):
    recorder = _CallRecorder()
    recorder.set("search", _track_search())
    recorder.set("play_media", {"ok": True, "status_code": 200})
    _patch_common(monkeypatch, recorder)
    monkeypatch.setattr(media_handler, "resolve_entity", AsyncMock(return_value="media_player.office"))
    monkeypatch.setattr(media_handler.ha_client, "get_state", AsyncMock(return_value={"state": "on"}))
    result = asyncio.run(media_handler.handle_media_play(_req("nevermind")))
    assert result.status == "SUCCESS" and result.detail["playback"] == "unconfirmed"
