"""Web players inherit the room they last played in (services/homehub/web_player_rooms.py).

A `<Person>'s Web Player` arrives with no area_id when created or reconnected; the hub
remembers the room each transfer moved it through and inherits it, never overwriting a
room a person pinned by hand. Every id, name and key here is made up.
"""
from __future__ import annotations

import pytest
from cryptography.fernet import Fernet

from services.homehub import entries
from services.homehub import web_player_rooms as wpr
from services.homehub.core import Area, ConfigEntry, DeviceEntry, EntityEntry, Hub
from services.homehub.store import Store
from services.homehub.tests.test_flows import FakeRuntime

WEB_PLAYER_EID = "media_player.alex_web_player"
KITCHEN_EID = "media_player.kitchen_speaker"
DEN_EID = "media_player.den_speaker"


@pytest.fixture
def env(tmp_path):
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    hub = Hub(time_zone="Etc/GMT+7")
    hub.store = store
    for a in (Area("den", "Den"), Area("kitchen", "Kitchen")):
        hub.areas[a.area_id] = a
        store.save_area(a)
    entry = ConfigEntry("ma1", "music_assistant", "Music Assistant", {"url": "http://ma.invalid:8094"})
    hub.config_entries[entry.entry_id] = entry
    store.save_config_entry(entry)

    def add(device_id, name, area_id, entity_id, unique_id):
        dev = DeviceEntry(device_id, name=name, area_id=area_id, config_entries=[entry.entry_id])
        hub.devices[dev.id] = dev
        store.save_device(dev)
        ent = EntityEntry(entity_id, "music_assistant", unique_id, entry.entry_id, device_id)
        hub.entities[ent.entity_id] = ent
        store.save_entity(ent)
        return ent

    add("d-web", "Alex's Web Player", None, WEB_PLAYER_EID, "wsp-alex")
    add("d-kitchen", "Kitchen Speaker", "kitchen", KITCHEN_EID, "ma-kitchen-1")
    add("d-den", "Den Speaker", "den", DEN_EID, "ma-den-1")
    rt = FakeRuntime(hub, store)
    wpr.attach(hub)
    return hub, store, rt


# -- what counts as a web player ---------------------------------------------------------------------------

def test_only_web_player_media_players_are_web_players(env):
    hub, _store, _rt = env
    assert wpr.is_web_player(hub, hub.entities[WEB_PLAYER_EID]) is True
    assert wpr.is_web_player(hub, hub.entities[KITCHEN_EID]) is False
    sensor = EntityEntry("sensor.alex_web_player_uptime", "music_assistant", "x", "ma1", "d-web")
    hub.entities[sensor.entity_id] = sensor
    assert wpr.is_web_player(hub, sensor) is False  # not a media_player
    # the old blob-prefixed MA name (docs/MEDIA_OVERHAUL.md BUG-78) is still a web player
    blobbed = EntityEntry("media_player.blob_web", "music_assistant", "y", "ma1", None,
                          original_name='{"username":"default"}\'s Web Player (Desktop)')
    assert wpr.is_web_player(hub, blobbed) is True


# -- last-played room inheritance -------------------------------------------------------------------------

def test_transfer_to_the_web_player_inherits_the_source_rooms_area(env):
    hub, store, _rt = env
    wpr.record_transfer(hub, KITCHEN_EID, WEB_PLAYER_EID)
    assert hub.entities[WEB_PLAYER_EID].area_id == "kitchen"
    record = store.get_kv(wpr.KV_KEY, {})[wpr.record_key(hub.entities[WEB_PLAYER_EID])]
    assert record["area_id"] == "kitchen" and record["pinned"] is False and record["source"] == "transfer"
    assert hub.entity_area_id(WEB_PLAYER_EID) == "kitchen"


def test_transfer_from_the_web_player_records_the_room_it_was_carried_to(env):
    hub, _store, _rt = env
    wpr.record_transfer(hub, DEN_EID, WEB_PLAYER_EID)  # played in the Den first
    assert hub.entities[WEB_PLAYER_EID].area_id == "den"
    wpr.record_transfer(hub, WEB_PLAYER_EID, KITCHEN_EID)  # then carried to the kitchen
    assert hub.entities[WEB_PLAYER_EID].area_id == "kitchen"  # the inherited area follows cleanly
    assert hub.entity_area_id(DEN_EID) == "den"  # the physical speaker is untouched


def test_a_reconnected_player_finds_its_last_room_back(env):
    hub, store, _rt = env
    wpr.record_transfer(hub, KITCHEN_EID, WEB_PLAYER_EID)
    # the session ends: the entity is removed, then recreated with the same unique_id (MA keeps it)
    hub.entities.pop(WEB_PLAYER_EID)
    hub.states.remove(WEB_PLAYER_EID)
    fresh = EntityEntry("media_player.alex_web_player_2", "music_assistant", "wsp-alex", "ma1", "d-web")
    hub.entities[fresh.entity_id] = fresh
    store.save_entity(fresh)
    assert fresh.area_id is None
    hub.bus.fire("entity_registry_updated", {"action": "create", "entity_id": fresh.entity_id})
    assert fresh.area_id == "kitchen"  # inherited from the last session's record


def test_inherit_all_gives_every_unroomed_unpinned_web_player_its_room(env):
    hub, _store, _rt = env
    wpr.record_transfer(hub, DEN_EID, WEB_PLAYER_EID)
    hub.entities[WEB_PLAYER_EID].area_id = None  # a restart drops the inherited area
    assert wpr.inherit_all(hub) == 1
    assert hub.entities[WEB_PLAYER_EID].area_id == "den"
    assert wpr.inherit_all(hub) == 0  # nothing left to inherit


def test_a_player_that_already_has_a_room_is_left_alone(env):
    hub, _store, _rt = env
    hub.entities[WEB_PLAYER_EID].area_id = "den"  # its own, not inherited
    wpr.record_transfer(hub, KITCHEN_EID, WEB_PLAYER_EID)
    assert hub.entities[WEB_PLAYER_EID].area_id == "den"  # not overwritten


def test_two_web_players_teach_each_other_nothing(env):
    hub, store, _rt = env
    other = EntityEntry("media_player.jo_web_player", "music_assistant", "wsp-jo", "ma1", "d-web")
    hub.entities[other.entity_id] = other
    store.save_entity(other)
    wpr.record_transfer(hub, WEB_PLAYER_EID, other.entity_id)
    assert other.area_id is None and hub.entities[WEB_PLAYER_EID].area_id is None
    assert store.get_kv(wpr.KV_KEY, {}) == {}


def test_an_unknown_room_is_never_recorded(env):
    hub, store, _rt = env
    assert wpr.record_playback_room(hub, WEB_PLAYER_EID, "attic", source="test") is None
    assert wpr.record_playback_room(hub, KITCHEN_EID, "den", source="test") is None  # not a web player
    assert store.get_kv(wpr.KV_KEY, {}) == {}


# -- the manual pin ----------------------------------------------------------------------------------------

def test_a_manual_room_is_pinned_and_playback_never_moves_it(env):
    hub, store, rt = env
    wpr.record_transfer(hub, KITCHEN_EID, WEB_PLAYER_EID)  # inherits kitchen onto ent.area_id first
    assert hub.entity_area_id(WEB_PLAYER_EID) == "kitchen"
    entries.update_device(rt, "d-web", {"area_id": "den"})  # a person pins den by hand
    key = wpr.record_key(hub.entities[WEB_PLAYER_EID])
    record = store.get_kv(wpr.KV_KEY, {})[key]
    assert record["pinned"] is True and record["area_id"] == "den"
    assert hub.entities[WEB_PLAYER_EID].area_id is None
    assert hub.entity_area_id(WEB_PLAYER_EID) == "den"  # manual pin wins over stale inherited room
    wpr.record_transfer(hub, KITCHEN_EID, WEB_PLAYER_EID)  # playback moves on...
    assert store.get_kv(wpr.KV_KEY, {})[key] == record  # the record is untouched
    assert hub.entity_area_id(WEB_PLAYER_EID) == "den"  # and the player still wears the pinned room


def test_clearing_the_manual_room_un_pins_it_and_inheritance_starts_again(env):
    hub, store, rt = env
    entries.update_device(rt, "d-web", {"area_id": "den"})
    entries.update_device(rt, "d-web", {"area_id": None})  # the person clears it
    record = store.get_kv(wpr.KV_KEY, {})[wpr.record_key(hub.entities[WEB_PLAYER_EID])]
    assert record["pinned"] is False
    wpr.record_transfer(hub, KITCHEN_EID, WEB_PLAYER_EID)
    assert hub.entities[WEB_PLAYER_EID].area_id == "kitchen"


def test_a_pinned_record_is_never_inherited_on_reconnect(env):
    hub, store, _rt = env
    store.set_kv(wpr.KV_KEY, {"wsp-alex": {"area_id": "den", "pinned": True, "source": "manual",
                                           "updated_at": 0.0}})
    hub.entities.pop(WEB_PLAYER_EID)
    hub.states.remove(WEB_PLAYER_EID)
    fresh = EntityEntry("media_player.alex_web_player_2", "music_assistant", "wsp-alex", "ma1", "d-web")
    hub.entities[fresh.entity_id] = fresh
    store.save_entity(fresh)
    hub.bus.fire("entity_registry_updated", {"action": "create", "entity_id": fresh.entity_id})
    assert fresh.area_id is None  # the pin keeps inheritance out even with no room elsewhere


def test_named_web_player_inherits_room_of_device_last_played_from(env):
    """A real-named web player like "Jeremiah's Web Player" inherits the room of the device it was last played from."""
    hub, store, _rt = env
    dev = hub.devices["d-web"]
    dev.name = "Jeremiah's Web Player"
    store.save_device(dev)

    wpr.record_transfer(hub, KITCHEN_EID, WEB_PLAYER_EID)  # last played from the kitchen speaker
    assert hub.entities[WEB_PLAYER_EID].area_id == "kitchen"
    assert hub.entity_area_id(WEB_PLAYER_EID) == "kitchen"

    # After reconnect it still finds that room back (same unique_id).
    hub.entities.pop(WEB_PLAYER_EID)
    hub.states.remove(WEB_PLAYER_EID)
    fresh = EntityEntry("media_player.jeremiahs_web_player_2", "music_assistant", "wsp-alex", "ma1", "d-web")
    hub.entities[fresh.entity_id] = fresh
    store.save_entity(fresh)
    hub.bus.fire("entity_registry_updated", {"action": "create", "entity_id": fresh.entity_id})
    assert fresh.area_id == "kitchen"
