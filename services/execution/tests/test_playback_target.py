"""The central playback-target resolver: where media playback lands, and why.

Everything here is invented: a voice satellite whose device carries an
announcement-only player and a real Music Assistant speaker; an office TV whose
device carries a Cast leg, an MA player and a remote-only entity; a den
speaker belonging to another room that may never be borrowed. The resolver
(services/execution/playback_target.py) is asked by every media playback path
before dispatch, so:

* an announcement-only endpoint never receives media -- playback lands on the
  playable entity that shares its device;
* a named target is never replaced by the initiating satellite;
* an RBAC denial fails clearly instead of falling back silently;
* unavailable entities and hidden protocol legs are never chosen;
* the choice is deterministic, never random.
"""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from services.execution import capability_index, entity_access, ha_client
from services.execution.capability_index import CapabilityIndex
from services.execution.entity_access import EntityPermissions
from services.execution.handlers import audiobookshelf
from services.execution.handlers import media as media_handler
from services.execution.playback_target import TargetUnusable, map_to_playable, satellite_speaker
from services.execution.schemas import (
    AudiobookshelfRequest,
    ExecutionResult,
    MediaPlayRequest,
    MediaTransportRequest,
    UserContext,
)

HA_URL = "http://hub.example.test:8123"

AREAS = [
    {"area_id": "office", "name": "Office", "aliases": []},
    {"area_id": "den", "name": "Den", "aliases": []},
]


def _cap(eid, integration, area, abilities, *, device=None, available=True, device_class=None,
         services=(), name=None, hidden=False):
    details: dict = {}
    if device_class:
        details["device_class"] = device_class
    if hidden:
        details["hidden"] = True
    return {"entity_id": eid, "domain": eid.split(".", 1)[0], "integration": integration,
            "platform": integration, "area_id": area, "device_id": device,
            "available": available, "abilities": sorted(abilities),
            "details": details, "services": list(services), "name": name}


# The office satellite's device: an announcement-only endpoint (what the gateway
# hands over for "this_device") and the real Music Assistant speaker beside it.
SAT = "assist_satellite.office_sat"
OFFICE_TTS = "media_player.office_tts"          # announce only -- never receives media
OFFICE_SPEAKER = "media_player.office_speaker"  # Music Assistant player: play_media
# The office TV's device: a Cast leg that shows video, an MA player, and a
# remote-only entity that can take no media at all.
TV_DEVICE = "dev_office_tv"
OFFICE_TV_CAST = "media_player.office_tv_cast"
OFFICE_TV_MA = "media_player.office_tv_ma"
OFFICE_TV_REMOTE = "media_player.office_tv_remote"
# Another room's speaker: never a candidate for the office satellite.
DEN_SPEAKER = "media_player.den_speaker"

ENTITIES = [
    _cap(SAT, "esphome", "office", set(), device="dev_office_sat", name="Office Satellite"),
    _cap(OFFICE_TTS, "esphome", "office", {"announce"}, device="dev_office_sat", name="Office TTS"),
    _cap(OFFICE_SPEAKER, "music_assistant", "office",
         {"play_media", "pause", "search_media", "enqueue"},
         device="dev_office_sat", name="Office Speaker"),
    _cap(OFFICE_TV_CAST, "cast", "office", {"play_media", "show_url"},
         device=TV_DEVICE, device_class="tv", name="Office TV"),
    _cap(OFFICE_TV_MA, "music_assistant", "office", {"play_media"},
         device=TV_DEVICE, name="Office TV MA"),
    _cap(OFFICE_TV_REMOTE, "broadlink", "office", set(), device=TV_DEVICE, name="Office TV Remote"),
    _cap(DEN_SPEAKER, "esphome", "den", {"play_media"}, device="dev_den", name="Den Speaker"),
]

# A satellite whose device carries only an announcement-only player: there is
# no playable speaker of its own, and the office TV / den must not be borrowed.
LONE_SAT = "assist_satellite.lone_sat"
LONE_TTS = "media_player.lone_tts"
LONELY_ENTITIES = [
    _cap(LONE_SAT, "esphome", "office", set(), device="dev_lone_sat", name="Lone Satellite"),
    _cap(LONE_TTS, "esphome", "office", {"announce"}, device="dev_lone_sat", name="Lone TTS"),
    _cap(OFFICE_TV_CAST, "cast", "office", {"play_media", "show_url"},
         device=TV_DEVICE, device_class="tv", name="Office TV"),
    _cap(OFFICE_TV_MA, "music_assistant", "office", {"play_media"},
         device=TV_DEVICE, name="Office TV MA"),
    _cap(DEN_SPEAKER, "esphome", "den", {"play_media"}, device="dev_den", name="Den Speaker"),
]


def _state(eid, state="idle", name=None, **attrs):
    a = {"friendly_name": name or eid.split(".", 1)[-1].replace("_", " ")}
    a.update(attrs)
    return {"entity_id": eid, "state": state, "attributes": a}


STATES = [
    _state(SAT, name="Office Satellite"),
    _state(OFFICE_TTS, name="Office TTS"),
    _state(OFFICE_SPEAKER, name="Office Speaker"),
    _state(OFFICE_TV_CAST, name="Office TV"),
    _state(OFFICE_TV_MA, name="Office TV MA"),
    _state(OFFICE_TV_REMOTE, name="Office TV Remote"),
    _state(DEN_SPEAKER, name="Den Speaker"),
]

LONE_STATES = [
    _state(LONE_SAT, name="Lone Satellite"),
    _state(LONE_TTS, name="Lone TTS"),
    _state(OFFICE_TV_CAST, name="Office TV"),
    _state(OFFICE_TV_MA, name="Office TV MA"),
    _state(DEN_SPEAKER, name="Den Speaker"),
]


def _ctx(**kw):
    kw.setdefault("ha_url", HA_URL)
    kw.setdefault("ha_token", "tok")
    return UserContext(user="sam", **kw)


def _idx(entities=ENTITIES):
    return CapabilityIndex(list(entities), {}, list(AREAS))


def _allow_all(monkeypatch):
    async def load_entity_permissions(username, is_admin=False):
        # None = Identity unreachable and nothing cached: the degraded allow.
        return None

    monkeypatch.setattr(entity_access, "load_entity_permissions", load_entity_permissions)


def _deny_all(monkeypatch):
    async def load_entity_permissions(username, is_admin=False):
        # A real permission set that assigns nothing: every sibling is denied.
        return EntityPermissions(assigned=frozenset())

    monkeypatch.setattr(entity_access, "load_entity_permissions", load_entity_permissions)


def _serve_index(monkeypatch, idx):
    async def routing_index(ha_url, ha_token, purpose):
        return idx

    monkeypatch.setattr(capability_index, "routing_index", routing_index)


def _serve_states(monkeypatch, states=STATES):
    async def get_states(ha_url, ha_token):
        return states

    monkeypatch.setattr(ha_client, "get_states", get_states)


# --------------------------------------------------------------------------- the resolver itself


async def test_an_announcement_only_target_maps_to_its_playable_sibling():
    r = await map_to_playable(OFFICE_TTS, _ctx(), may_use=lambda e: True,
                              idx=_idx(), states=STATES)
    assert r.entity_id == OFFICE_SPEAKER
    assert r.mapped and r.requested == OFFICE_TTS
    assert r.reason == "the playable speaker on the same device"


async def test_a_playable_target_is_never_moved():
    r = await map_to_playable(OFFICE_SPEAKER, _ctx(), may_use=lambda e: True,
                              idx=_idx(), states=STATES)
    assert r.entity_id == OFFICE_SPEAKER
    assert not r.mapped


async def test_an_explicit_target_is_not_replaced_by_the_satellite():
    # The request came from the office satellite (voice_satellite set), but the
    # caller named the office speaker: the named entity wins, always.
    r = await map_to_playable(OFFICE_SPEAKER, _ctx(voice_satellite=SAT), may_use=lambda e: True,
                              idx=_idx(), states=STATES)
    assert r.entity_id == OFFICE_SPEAKER
    assert not r.mapped


async def test_a_remote_only_entity_maps_to_a_playable_sibling_on_its_device():
    r = await map_to_playable(OFFICE_TV_REMOTE, _ctx(), may_use=lambda e: True,
                              idx=_idx(), states=STATES)
    assert r.entity_id in (OFFICE_TV_CAST, OFFICE_TV_MA)
    assert r.mapped


async def test_video_purpose_prefers_a_screen():
    r = await map_to_playable(OFFICE_TV_REMOTE, _ctx(), purpose="video", may_use=lambda e: True,
                              idx=_idx(), states=STATES)
    assert r.entity_id == OFFICE_TV_CAST
    assert "shows video" in r.reason


async def test_the_player_whose_queue_drives_the_target_is_preferred():
    # An HA player with a Music Assistant twin driving its queue: the twin is
    # the player that actually serves the queue, even on its own device entry.
    idx = _idx([
        _cap("media_player.ha_lounge", "cast", "den", {"announce"}, device="dev_lounge", name="HA Lounge"),
        _cap("media_player.lounge_ma", "music_assistant", "den", {"play_media"},
             device="dev_lounge_ma", name="Lounge MA"),
    ])
    states = [
        _state("media_player.ha_lounge", name="HA Lounge"),
        _state("media_player.lounge_ma", name="Lounge MA", active_queue="media_player.ha_lounge"),
    ]
    r = await map_to_playable("media_player.ha_lounge", _ctx(), may_use=lambda e: True,
                              idx=idx, states=states)
    assert r.entity_id == "media_player.lounge_ma"
    assert r.reason == "the player whose queue drives it"


async def test_hidden_protocol_legs_are_never_candidates():
    # A hidden Cast leg on the satellite's device can play media, but the hub
    # hides it (a protocol leg, not a speaker): the real sibling wins.
    idx = _idx([
        _cap(SAT, "esphome", "office", set(), device="dev_office_sat", name="Office Satellite"),
        _cap(OFFICE_TTS, "esphome", "office", {"announce"}, device="dev_office_sat", name="Office TTS"),
        _cap("media_player.office_hidden_leg", "cast", "office", {"play_media"},
             device="dev_office_sat", name="Office Hidden Leg", hidden=True),
        _cap(OFFICE_SPEAKER, "music_assistant", "office", {"play_media"},
             device="dev_office_sat", name="Office Speaker"),
    ])
    states = [*STATES, _state("media_player.office_hidden_leg", name="Office Hidden Leg")]
    r = await map_to_playable(OFFICE_TTS, _ctx(), may_use=lambda e: True, idx=idx, states=states)
    assert r.entity_id == OFFICE_SPEAKER


async def test_an_rbac_denied_sibling_fails_clearly_and_never_substitutes():
    with pytest.raises(TargetUnusable) as ei:
        await map_to_playable(OFFICE_TTS, _ctx(), may_use=lambda e: e == OFFICE_TTS,
                              idx=_idx(), states=STATES)
    assert "not one you may use" in str(ei.value)
    # Never a silent substitute from another room.
    assert DEN_SPEAKER not in str(ei.value)


async def test_an_unavailable_sibling_is_not_used():
    states = [_state(OFFICE_TTS, name="Office TTS"),
              _state(OFFICE_SPEAKER, "unavailable", name="Office Speaker")]
    with pytest.raises(TargetUnusable) as ei:
        await map_to_playable(OFFICE_TTS, _ctx(), may_use=lambda e: True,
                              idx=_idx(), states=states)
    assert "unavailable" in str(ei.value)


async def test_a_disabled_entity_in_the_index_is_not_usable():
    idx = _idx([
        _cap(OFFICE_TTS, "esphome", "office", {"announce"}, device="dev_office_sat", name="Office TTS"),
        _cap(OFFICE_SPEAKER, "music_assistant", "office", {"play_media"},
             device="dev_office_sat", available=False, name="Office Speaker"),
    ])
    with pytest.raises(TargetUnusable):
        await map_to_playable(OFFICE_TTS, _ctx(), may_use=lambda e: True, idx=idx, states=STATES)


async def test_a_target_with_no_playable_sibling_fails_and_never_borrows():
    # The office satellite's device has only an announcement-only player. The
    # office TV and the den speaker are other devices: they are never borrowed.
    with pytest.raises(TargetUnusable) as ei:
        await map_to_playable(LONE_TTS, _ctx(), may_use=lambda e: True,
                              idx=_idx(LONELY_ENTITIES), states=LONE_STATES)
    assert "no playable speaker of its own" in str(ei.value)
    for other in (OFFICE_TV_CAST, OFFICE_TV_MA, DEN_SPEAKER):
        assert other not in str(ei.value)


async def test_an_entity_the_index_does_not_know_is_kept():
    r = await map_to_playable("media_player.unknown_thing", _ctx(), may_use=lambda e: True,
                              idx=_idx(), states=STATES)
    assert r.entity_id == "media_player.unknown_thing"
    assert not r.mapped


async def test_without_a_capability_index_the_target_is_kept(monkeypatch):
    # A plain Home Assistant (no hub index): the caller keeps its old behaviour.
    _serve_index(monkeypatch, None)
    r = await map_to_playable(OFFICE_TTS, _ctx())
    assert r.entity_id == OFFICE_TTS
    assert not r.mapped


async def test_an_unreachable_hub_keeps_the_target(monkeypatch):
    # The hub did not answer: guessing at siblings would be worse than keeping
    # what was named; the caller's own resolution already ran.
    async def boom(ha_url, ha_token, purpose):
        raise capability_index.CapabilityIndexError("the hub's capability index did not answer")

    monkeypatch.setattr(capability_index, "routing_index", boom)
    r = await map_to_playable(OFFICE_TTS, _ctx(ha_url="http://unreachable.example.test:8123"))
    assert r.entity_id == OFFICE_TTS
    assert not r.mapped


async def test_the_choice_is_deterministic():
    picks = set()
    for _ in range(5):
        r = await map_to_playable(OFFICE_TV_REMOTE, _ctx(), may_use=lambda e: True,
                                  idx=_idx(), states=STATES)
        picks.add(r.entity_id)
    assert len(picks) == 1


# --------------------------------------------------------------------------- the satellite's own speaker


async def test_satellite_speaker_is_the_playable_sibling_on_its_device(monkeypatch):
    _serve_states(monkeypatch)
    _allow_all(monkeypatch)
    sp = await satellite_speaker(OFFICE_TTS, _ctx(), may_use=lambda e: True, idx=_idx())
    assert sp == OFFICE_SPEAKER


async def test_satellite_speaker_never_borrows_the_room(monkeypatch):
    # The satellite's device has no playable speaker: its own speaker or
    # nothing -- never the office TV, never the den.
    _serve_states(monkeypatch, LONE_STATES)
    _allow_all(monkeypatch)
    sp = await satellite_speaker(LONE_TTS, _ctx(), may_use=lambda e: True,
                                 idx=_idx(LONELY_ENTITIES))
    assert sp is None


# --------------------------------------------------------------------------- handle_media_play


class _Calls:
    """Stands in for ha_client.call_service; records every call."""

    def __init__(self, responses=None):
        self.calls: list[tuple[str, str, str, dict]] = []
        self.responses = responses or {}

    async def __call__(self, ha_url, ha_token, domain, service, entity_id="",
                       service_data=None, return_response=False):
        self.calls.append((domain, service, entity_id, service_data or {}))
        answer = self.responses.get(service, {"ok": True})
        return answer(service_data or {}) if callable(answer) else answer

    def of(self, service):
        return [c for c in self.calls if c[1] == service]


def _search_track(name, uri):
    def answer(data):
        return {"ok": True, "service_response": {"service_response": {
            "tracks": [{"uri": uri, "name": name}],
            "albums": [], "artists": [], "playlists": [], "radio": []}}}

    return answer


def _patch_music(monkeypatch, calls, mass=OFFICE_SPEAKER):
    """The music path's common mocks: no Roku/Samsung, a seeded MA config entry,
    a playing player, and a recorded activity feed."""
    monkeypatch.setattr(media_handler, "MASS_CONFIG_ENTRY_ID", "ce-test")
    if mass is not None:
        monkeypatch.setattr(media_handler, "resolve_mass_entity", AsyncMock(return_value=mass))
    monkeypatch.setattr("services.execution.handlers.roku.is_roku_device", AsyncMock(return_value=False))
    monkeypatch.setattr("services.execution.handlers.samsung.is_samsung_tv", AsyncMock(return_value=False))
    monkeypatch.setattr(media_handler.ha_client, "call_service", calls)
    monkeypatch.setattr(
        media_handler.ha_client, "get_state",
        AsyncMock(return_value={"entity_id": mass or "", "state": "playing",
                                "attributes": {"friendly_name": "Player"}}))
    monkeypatch.setattr(media_handler.activity, "record", AsyncMock())


async def test_satellite_playback_lands_on_its_own_speaker_not_the_announcement_endpoint(monkeypatch):
    # The gateway's "this_device" path hands over the satellite's own player --
    # here the announcement-only endpoint. Playback must land on the playable
    # speaker that shares its device, never on the endpoint itself.
    _serve_index(monkeypatch, _idx())
    _serve_states(monkeypatch)
    _allow_all(monkeypatch)
    calls = _Calls({"search": _search_track("Fake Song", "library://track/1")})
    _patch_music(monkeypatch, calls)

    req = MediaPlayRequest(user_context=_ctx(voice_satellite=SAT), entity_id=OFFICE_TTS,
                           query="play something calm", media_type="music")
    result = await media_handler.handle_media_play(req)

    assert result.status == "SUCCESS"
    played = calls.of("play_media")
    assert played and played[0][2] == OFFICE_SPEAKER
    # The announcement endpoint never receives media.
    assert all(c[2] != OFFICE_TTS for c in calls.calls)


async def test_an_unusable_target_fails_before_anything_plays(monkeypatch):
    # The only playable speaker on the device is one the caller may not use:
    # a clear failure, and nothing is played anywhere.
    _serve_index(monkeypatch, _idx())
    _serve_states(monkeypatch)
    _deny_all(monkeypatch)
    calls = _Calls()
    _patch_music(monkeypatch, calls)

    req = MediaPlayRequest(user_context=_ctx(voice_satellite=SAT), entity_id=OFFICE_TTS,
                           query="play something calm", media_type="music")
    result = await media_handler.handle_media_play(req)

    assert result.status == "FAILURE"
    assert "not one you may use" in (result.message or "")
    assert calls.calls == []


async def test_a_named_device_is_played_on_itself_and_not_the_satellite(monkeypatch):
    # "Play music on the office TV" from the office satellite: the named TV is
    # the target (its own MA player carries the stream); the satellite's own
    # speaker is never substituted.
    _serve_index(monkeypatch, _idx())
    _serve_states(monkeypatch)
    _allow_all(monkeypatch)
    calls = _Calls({"search": _search_track("Fake Song", "library://track/1")})
    _patch_music(monkeypatch, calls, mass=None)  # the real MA-twin resolution runs

    req = MediaPlayRequest(user_context=_ctx(voice_satellite=SAT), entity_id=OFFICE_TV_CAST,
                           query="play something upbeat", media_type="music")
    result = await media_handler.handle_media_play(req)

    assert result.status == "SUCCESS"
    played = calls.of("play_media")
    assert played and played[0][2] == OFFICE_TV_MA  # the named TV's own MA player
    assert all(c[2] != OFFICE_SPEAKER for c in calls.calls)


# --------------------------------------------------------------------------- transport


async def test_a_queue_command_on_an_announcement_endpoint_goes_to_the_playable_sibling(monkeypatch):
    _serve_index(monkeypatch, _idx())
    _serve_states(monkeypatch)
    _allow_all(monkeypatch)
    calls = _Calls()
    states = {
        OFFICE_TTS: {"entity_id": OFFICE_TTS, "state": "on",
                     "attributes": {"friendly_name": "Office TTS"}},
        OFFICE_SPEAKER: {"entity_id": OFFICE_SPEAKER, "state": "playing",
                         "attributes": {"friendly_name": "Office Speaker",
                                        "integration": "music_assistant"}},
    }

    async def get_state(ha_url, ha_token, entity_id):
        return states.get(entity_id)

    monkeypatch.setattr(media_handler.ha_client, "get_state", get_state)
    monkeypatch.setattr(media_handler.ha_client, "call_service", calls)

    req = MediaTransportRequest(user_context=_ctx(), entity_id=OFFICE_TTS, command="pause")
    result = await media_handler.handle_media_transport(req)

    assert result.status == "SUCCESS"
    assert req.entity_id == OFFICE_SPEAKER
    pauses = calls.of("media_pause")
    assert pauses and pauses[0][2] == OFFICE_SPEAKER


async def test_volume_stays_on_the_endpoint_the_caller_named(monkeypatch):
    # Volume is deliberately not mapped: a satellite's own player sets the
    # speaker output its replies and streams come from.
    _serve_index(monkeypatch, _idx())
    _serve_states(monkeypatch)
    _allow_all(monkeypatch)
    calls = _Calls()
    tts_state = {"entity_id": OFFICE_TTS, "state": "on",
                 "attributes": {"friendly_name": "Office TTS", "is_volume_muted": True}}

    async def get_state(ha_url, ha_token, entity_id):
        return tts_state if entity_id == OFFICE_TTS else None

    monkeypatch.setattr(media_handler.ha_client, "get_state", get_state)
    monkeypatch.setattr(media_handler.ha_client, "call_service", calls)

    req = MediaTransportRequest(user_context=_ctx(), entity_id=OFFICE_TTS, command="mute")
    result = await media_handler.handle_media_transport(req)

    assert result.status == "SUCCESS"
    assert req.entity_id == OFFICE_TTS
    mutes = calls.of("volume_mute")
    assert mutes and mutes[0][2] == OFFICE_TTS


# --------------------------------------------------------------------------- Audiobookshelf entry point


def _abs_req(entity_id, action="play", **kw):
    return AudiobookshelfRequest(
        user_context=UserContext(user="sam", ha_url=HA_URL, ha_token="tok",
                                 audiobookshelf_url="http://abs.example.test",
                                 audiobookshelf_api_key="k"),
        action=action, entity_id=entity_id, **kw)


async def test_abs_play_maps_an_announcement_target_to_its_sibling(monkeypatch):
    # The gateway reaches this handler directly; an announcement-only target
    # (even unsanitized) is mapped before the session starts, so the session
    # and the player both act on the resolved target.
    _serve_index(monkeypatch, _idx())
    _serve_states(monkeypatch)
    _allow_all(monkeypatch)
    session = AsyncMock(return_value=ExecutionResult(status="SUCCESS", message="ok",
                                                     service="audiobookshelf"))
    monkeypatch.setattr(audiobookshelf, "_play_book_session", session)

    req = _abs_req("office_tts", book_id="book-1")  # unsanitized on purpose
    result = await audiobookshelf.handle_audiobookshelf(req)

    assert result.status == "SUCCESS"
    assert req.entity_id == OFFICE_SPEAKER
    session.assert_awaited_once()
    assert session.await_args.args[2] is req  # the session starts for the resolved target


async def test_abs_play_with_no_playable_sibling_fails(monkeypatch):
    _serve_index(monkeypatch, _idx())
    _serve_states(monkeypatch)
    _deny_all(monkeypatch)
    session = AsyncMock()
    monkeypatch.setattr(audiobookshelf, "_play_book_session", session)

    req = _abs_req(OFFICE_TTS, book_id="book-1")
    result = await audiobookshelf.handle_audiobookshelf(req)

    assert result.status == "FAILURE"
    assert "not one you may use" in (result.message or "")
    session.assert_not_awaited()


# --------------------------------------------------------------------------- no random picks


async def test_an_area_request_picks_the_same_playable_player_every_time(monkeypatch):
    # "Play it in the office" with several valid targets: the choice is
    # deterministic and always a playable entity -- never a random pick, never
    # the remote-only entity.
    _serve_index(monkeypatch, _idx())
    _serve_states(monkeypatch)
    idx = _idx()
    picks = set()
    for _ in range(5):
        req = MediaPlayRequest(user_context=_ctx(), device_name="Office", query="play music")
        picks.add(await media_handler.resolve_entity(req, HA_URL, "tok"))
    assert len(picks) == 1
    picked = picks.pop()
    assert idx.has(picked, "play_media")
