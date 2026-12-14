"""Device alias propagation and default local satellite playback in media handling.

Every device, area and name is made up. The office has an assist satellite
(assist_satellite.jarvis_show) whose own speaker is media_player.echo_show_8_624568
on the same device, aliased "Jarvis Show"; a different device in the kitchen is
also called "Jarvis Show" to prove alias resolution never borrows the wrong room.
"""
from __future__ import annotations

from unittest.mock import AsyncMock

from services.execution import capability_index, ha_client
from services.execution.capability_index import CapabilityIndex
from services.execution.handlers import media
from services.execution.schemas import MediaPlayRequest, UserContext

HUB = "http://192.0.2.10:8123"

AREAS = [
    {"area_id": "office", "name": "Office", "aliases": []},
    {"area_id": "kitchen", "name": "Kitchen", "aliases": []},
]


def _cap(eid, integration, area, abilities, *, device=None, available=True, device_class=None,
         services=(), name=None, device_name=None, device_name_by_user=None, device_aliases=None,
         aliases=None):
    return {"entity_id": eid, "domain": eid.split(".", 1)[0], "integration": integration,
            "platform": integration, "area_id": area, "device_id": device,
            "available": available, "abilities": sorted(abilities),
            "details": {"device_class": device_class} if device_class else {},
            "services": list(services), "name": name, "device_name": device_name,
            "device_name_by_user": device_name_by_user, "device_aliases": list(device_aliases or []),
            "aliases": list(aliases or [])}


ENTITIES = [
    _cap("assist_satellite.jarvis_show", "esphome", "office", set(), device="dev_jarvis",
         name="Jarvis Show Satellite"),
    _cap("media_player.echo_show_8_624568", "esphome", "office", {"play_media", "announce"},
         device="dev_jarvis", device_name_by_user="Jarvis Show", device_name="Echo Show 8 624568",
         device_aliases=["Jarvis Show"], name="Echo Show 8 624568", aliases=["Jarvis Show"]),
    _cap("media_player.jarvis_show_speaker", "esphome", "office", {"play_media", "announce"},
         device="dev_jarvis", name="Jarvis Show Speaker"),
    _cap("media_player.kitchen_tv", "webostv", "kitchen", {"play_media", "show_url"},
         device="dev_kitchen_tv", device_name="Kitchen TV"),
    _cap("assist_satellite.kitchen_sat", "esphome", "kitchen", set(), device="dev_kitchen_sat",
         name="Kitchen Satellite"),
    _cap("media_player.kitchen_speaker", "esphome", "kitchen", {"play_media", "announce"},
         device="dev_kitchen_sat", device_name_by_user="Kitchen Sat", device_name="Kitchen Speaker"),
    # A satellite whose own device carries no media player: same-area fallback.
    _cap("assist_satellite.kitchen_sat2", "esphome", "kitchen", set(), device="dev_kitchen_sat2",
         name="Kitchen Satellite 2"),
]


def _idx(entities=ENTITIES, areas=AREAS):
    return CapabilityIndex(list(entities), {}, list(areas))


def _serve(monkeypatch, idx):
    async def routing_index(ha_url, ha_token, purpose):
        return idx

    monkeypatch.setattr(capability_index, "routing_index", routing_index)


def _media_req(*, voice_satellite=None, **kw):
    return MediaPlayRequest(
        user_context=UserContext(user="alex", ha_url=HUB, ha_token="t", voice_satellite=voice_satellite),
        **kw)


def _state(eid, state, name):
    return {"entity_id": eid, "state": state, "attributes": {"friendly_name": name}}


# -- the capability index propagates device name_by_user / aliases -------------------

def test_index_propagates_device_alias_and_name_by_user():
    idx = _idx()
    # Same device: the satellite and its speaker share dev_jarvis.
    assert idx.device_of("assist_satellite.jarvis_show") == idx.device_of("media_player.echo_show_8_624568") \
        == "dev_jarvis"
    # name_by_user becomes the device's user-facing name.
    assert idx.device_display_name("media_player.echo_show_8_624568") == "Jarvis Show"
    assert idx.device_display_name("media_player.jarvis_show_speaker") == "Jarvis Show"
    # Aliases propagate to every entity on the device, plus siblings' aliases.
    assert "Jarvis Show" in idx.device_aliases("media_player.echo_show_8_624568")
    assert "Jarvis Show" in idx.aliases_for("media_player.jarvis_show_speaker")
    # A different device keeps its own name.
    assert idx.device_display_name("media_player.kitchen_tv") == "Kitchen TV"
    assert idx.device_of("media_player.kitchen_tv") != "dev_jarvis"


# -- default local satellite playback: resolve_entity --------------------------------

async def test_satellite_plays_on_its_own_device_first(monkeypatch):
    _serve(monkeypatch, _idx())
    monkeypatch.setattr(ha_client, "get_states", AsyncMock(return_value=[
        _state("assist_satellite.jarvis_show", "idle", "Jarvis Show Satellite"),
        _state("media_player.echo_show_8_624568", "idle", "Jarvis Show"),
        _state("media_player.jarvis_show_speaker", "idle", "Jarvis Show Speaker"),
    ]))
    req = _media_req(voice_satellite="assist_satellite.jarvis_show")
    picked = await media.resolve_entity(req, HUB, "t")
    assert picked == "media_player.echo_show_8_624568"


async def test_satellite_without_own_player_uses_same_area(monkeypatch):
    _serve(monkeypatch, _idx())
    monkeypatch.setattr(ha_client, "get_states", AsyncMock(return_value=[
        _state("assist_satellite.kitchen_sat2", "idle", "Kitchen Satellite 2"),
        _state("media_player.kitchen_tv", "off", "Kitchen TV"),
        _state("media_player.kitchen_speaker", "idle", "Kitchen Speaker"),
    ]))
    req = _media_req(voice_satellite="assist_satellite.kitchen_sat2")
    picked = await media.resolve_entity(req, HUB, "t")
    # No media player on the satellite's own device: falls back to the same area (the kitchen),
    # never borrowing the office speaker house-wide.
    assert picked in ("media_player.kitchen_tv", "media_player.kitchen_speaker")
    assert picked != "media_player.echo_show_8_624568"


# -- spoken player name: never a raw entity id or hardware id -----------------------

async def test_spoken_player_name_uses_device_alias_not_entity_id(monkeypatch):
    monkeypatch.setattr(media.ha_client, "get_state", AsyncMock(return_value=None))
    idx = _idx()
    ctx = UserContext(user="alex", ha_url=HUB, ha_token="t")
    name = await media.spoken_player_name(ctx, "media_player.echo_show_8_624568", idx)
    assert name == "Jarvis Show"
    assert "echo show 8 624568" not in name.lower()


async def test_spoken_player_name_falls_back_to_humanized_slug_when_unknown(monkeypatch):
    monkeypatch.setattr(media.ha_client, "get_state", AsyncMock(return_value=None))
    idx = _idx()
    ctx = UserContext(user="alex", ha_url=HUB, ha_token="t")
    name = await media.spoken_player_name(ctx, "media_player.unknown_box", idx)
    assert name == "Unknown Box"
    assert "media_player.unknown_box" not in name


# -- spoken confirmation: local satellite omits "on ...", other device names it -----

async def test_play_message_local_satellite_omits_on(monkeypatch):
    _serve(monkeypatch, _idx())
    ctx = UserContext(user="alex", ha_url=HUB, ha_token="t",
                      voice_satellite="assist_satellite.jarvis_show")
    msg = await media._play_message(ctx, "media_player.echo_show_8_624568", "some jazz")
    assert msg == "Playing some jazz."
    assert " on " not in msg
    assert "echo show 8 624568" not in msg.lower()


async def test_play_message_local_satellite_with_no_title(monkeypatch):
    _serve(monkeypatch, _idx())
    ctx = UserContext(user="alex", ha_url=HUB, ha_token="t",
                      voice_satellite="assist_satellite.jarvis_show")
    msg = await media._play_message(ctx, "media_player.echo_show_8_624568", "")
    assert msg == "Playing."


async def test_play_message_other_device_says_on_name(monkeypatch):
    _serve(monkeypatch, _idx())
    ctx = UserContext(user="alex", ha_url=HUB, ha_token="t",
                      voice_satellite="assist_satellite.jarvis_show")
    msg = await media._play_message(ctx, "media_player.kitchen_tv", "jazz")
    assert msg == "Playing jazz on Kitchen TV."
    assert "echo show 8 624568" not in msg.lower()
    assert "media_player.kitchen_tv" not in msg


# -- STT vocabulary biases the device alias -----------------------------------------

async def test_stt_place_names_include_device_alias(monkeypatch):
    idx = _idx()
    monkeypatch.setattr(capability_index, "load", AsyncMock(return_value=idx))
    monkeypatch.setattr(ha_client, "get_states", AsyncMock(return_value=[
        _state("media_player.echo_show_8_624568", "idle", "Jarvis Show"),
    ]))
    from services.execution import stt_vocabulary
    ctx = UserContext(user="alex", ha_url=HUB, ha_token="t")
    places = await stt_vocabulary.place_names(ctx)
    assert "jarvis show" in [n.lower() for n in places["device"]]
    assert "echo show 8 624568" not in [n.lower() for n in places["device"]]
