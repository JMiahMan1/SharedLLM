"""Device alias propagation: aliases on DeviceEntry, display_name precedence,
update_device republishing linked entities, Hub.spoken_name_for, and Music
Assistant linking a player by its hardware device's alias. Made-up names."""
from __future__ import annotations

import asyncio

from services.homehub.core import ConfigEntry, DeviceEntry, EntityEntry, Hub
from services.homehub.drivers.music_assistant import MusicAssistantDriver
from services.homehub.entries import update_device
from services.homehub.runtime import Runtime
from services.homehub.store import Store


def _make_hub_store(tmp_path) -> tuple[Hub, Store, Runtime]:
    path = str(tmp_path / "hub.db")
    store = Store(path)
    hub = Hub(time_zone="Etc/GMT+7")
    hub.store = store
    entry_ma = ConfigEntry("ma", "music_assistant", "Music Assistant", data={"url": "http://ma:8095"})
    entry_esphome = ConfigEntry("e1", "esphome", "ESPHome", data={"host": "10.0.0.9"})
    hub.config_entries["ma"] = entry_ma
    hub.config_entries["e1"] = entry_esphome
    # The hardware device is owned by the ESPHome entry, not the MA entry.
    hub.devices["d1"] = DeviceEntry(id="d1", name="Echo Show 8", area_id="living",
                                    config_entries=["e1"])
    hub.entities["media_player.echo_show_8"] = EntityEntry(
        entity_id="media_player.echo_show_8", platform="esphome", unique_id="mp1",
        config_entry_id="e1", device_id="d1")
    return hub, store, Runtime(hub, store), entry_ma


def _driver(hub: Hub, entry_ma: ConfigEntry, players: list[dict]) -> MusicAssistantDriver:
    drv = MusicAssistantDriver(hub, entry_ma)
    drv.players = {p["player_id"]: p for p in players}
    drv._seen = {}
    return drv


def _fake_player(player_id, name):
    return {"player_id": player_id, "provider": "x", "type": "player", "name": name,
            "available": True, "enabled": True, "supported_features": ["volume_set"],
            "playback_state": "idle", "powered": True, "volume_level": 30,
            "volume_muted": False, "group_members": [], "active_source": player_id,
            "source_list": [], "current_media": None, "device_info": {}}


# -- DeviceEntry.display_name / aliases -------------------------------------------------------------------

def test_device_display_name_prefers_name_by_user_then_alias_then_name():
    dev = DeviceEntry(id="d1", name="Echo Show 8", config_entries=["e1"])
    assert dev.display_name == "Echo Show 8"
    dev.aliases = ["Jarvis Show"]
    assert dev.display_name == "Jarvis Show"
    dev.name_by_user = "My Speaker"
    assert dev.display_name == "My Speaker"
    dev.name_by_user = None
    assert dev.display_name == "Jarvis Show"


def test_aliases_default_empty_and_persist_through_the_store(tmp_path):
    hub, store, runtime, _entry_ma = _make_hub_store(tmp_path)
    dev = hub.devices["d1"]
    dev.aliases = ["Jarvis Show", "JS"]
    runtime.store.save_device(dev)
    store.close()

    again = Store(str(tmp_path / "hub.db"))
    loaded = {d.id: d for d in again.load_devices()}
    assert loaded["d1"].aliases == ["Jarvis Show", "JS"]
    # An old row without the field loads with the default empty list.
    bare = DeviceEntry(id="d2", name="Plain")
    again.save_device(bare)
    again.close()
    fresh = Store(str(tmp_path / "hub.db"))
    assert {d.id: d for d in fresh.load_devices()}["d2"].aliases == []
    fresh.close()


def test_update_device_aliases_republishes_friendly_name_and_fires_event(tmp_path):
    hub, store, runtime, _entry_ma = _make_hub_store(tmp_path)
    hub.states.set("media_player.echo_show_8", "idle",
                   {"friendly_name": "Echo Show 8", "volume_level": 0.3})
    fired: list[dict] = []
    hub.bus.subscribe(lambda t, d: fired.append(d) if t == "device_registry_updated" else None)

    out = update_device(runtime, "d1", {"aliases": ["Jarvis Show"]})
    assert out["aliases"] == ["Jarvis Show"]
    assert out["name"] == "Jarvis Show"
    assert any(d.get("device_id") == "d1" for d in fired)

    st = hub.states.get("media_player.echo_show_8")
    assert st is not None and st.attributes["friendly_name"] == "Jarvis Show"
    store.close()


def test_update_device_name_by_user_republishes_friendly_name(tmp_path):
    hub, store, runtime, _entry_ma = _make_hub_store(tmp_path)
    hub.states.set("media_player.echo_show_8", "idle", {"friendly_name": "Echo Show 8"})
    update_device(runtime, "d1", {"name_by_user": "My Speaker"})
    st = hub.states.get("media_player.echo_show_8")
    assert st is not None and st.attributes["friendly_name"] == "My Speaker"
    store.close()


# -- Hub.spoken_name_for ----------------------------------------------------------------------------------

def test_spoken_name_for_device_alias_wins_over_state_friendly_name(tmp_path):
    hub, store, _runtime, _entry_ma = _make_hub_store(tmp_path)
    hub.devices["d1"].aliases = ["Jarvis Show"]
    hub.states.set("media_player.echo_show_8", "idle",
                   {"friendly_name": "Echo Show 8 624568"})
    assert hub.spoken_name_for("media_player.echo_show_8") == "Jarvis Show"
    store.close()


def test_spoken_name_for_entity_name_then_device_name_then_slug(tmp_path):
    hub, store, _runtime, _entry_ma = _make_hub_store(tmp_path)
    ent = hub.entities["media_player.echo_show_8"]
    ent.name = "Bedtime Player"
    assert hub.spoken_name_for("media_player.echo_show_8") == "Bedtime Player"
    ent.name = None
    assert hub.spoken_name_for("media_player.echo_show_8") == "Echo Show 8"
    store.close()


# -- Music Assistant: link a player by device alias, push renamed name to MA ----------------------------

def test_music_assistant_links_player_by_device_alias(tmp_path):
    hub, store, _runtime, entry_ma = _make_hub_store(tmp_path)
    hub.devices["d1"].aliases = ["Jarvis Show"]
    drv = _driver(hub, entry_ma, [_fake_player("p1", "Jarvis Show")])
    linked = drv._linked_device(drv.players["p1"], None, "")
    assert linked is not None and linked.id == "d1"
    store.close()


async def test_music_assistant_pushes_device_display_name_to_ma(monkeypatch, tmp_path):
    """A linked player's device has name_by_user: push it to config/players/save (best-effort)."""
    hub, store, _runtime, entry_ma = _make_hub_store(tmp_path)
    hub.devices["d1"].name_by_user = "Jarvis Show"
    hub.states.set("media_player.echo_show_8", "idle",
                   {"friendly_name": "Echo Show 8"})
    drv = _driver(hub, entry_ma, [_fake_player("p1", "Den Speaker")])
    pushed: list[tuple[str, str]] = []

    async def fake_save(pid: str, name: str) -> None:
        pushed.append((pid, name))

    monkeypatch.setattr(drv, "_save_player_name", fake_save)
    # Call the sync directly: the hardware device's user name becomes MA's player name.
    drv._sync_player_name_with_ma("p1", drv.players["p1"], hub.devices["d1"])
    await asyncio.sleep(0)
    assert pushed == [("p1", "Jarvis Show")]
    store.close()


async def test_the_name_goes_over_the_connection_with_the_real_command(monkeypatch, tmp_path):
    """It was posted to a web address Music Assistant does not have, and the refusal was only a debug line."""
    hub, store, _runtime, entry_ma = _make_hub_store(tmp_path)
    drv = _driver(hub, entry_ma, [_fake_player("p1", "Den Speaker")])
    sent: list[tuple[str, dict]] = []

    async def fake_cmd(command: str, **args) -> None:
        sent.append((command, args))

    monkeypatch.setattr(drv, "cmd", fake_cmd)
    await drv._save_player_name("p1", "Jarvis Show")
    assert sent == [("config/players/save", {"player_id": "p1", "values": {"name": "Jarvis Show"}})]
    store.close()


async def test_music_assistant_does_not_push_when_device_has_no_user_name(monkeypatch, tmp_path):
    hub, store, _runtime, entry_ma = _make_hub_store(tmp_path)
    hub.states.set("media_player.echo_show_8", "idle",
                   {"friendly_name": "Echo Show 8"})
    drv = _driver(hub, entry_ma, [_fake_player("p1", "Den Speaker")])
    pushed: list[tuple[str, str]] = []

    async def fake_save(pid: str, name: str) -> None:
        pushed.append((pid, name))

    monkeypatch.setattr(drv, "_save_player_name", fake_save)
    drv._sync_player_name_with_ma("p1", drv.players["p1"], hub.devices["d1"])
    await asyncio.sleep(0)
    assert pushed == []
    store.close()
