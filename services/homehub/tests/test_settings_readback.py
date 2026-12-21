"""Changing a device's or an entry's settings answers with the value read back, or says it was not kept.

Every id, name and address here is made up. The routes are the hub's own (``PATCH /hub/entities/{id}``,
``PATCH /hub/devices/{id}``, ``PATCH /hub/entries/{id}`` and ``PATCH /hub/entries/{id}/options``), reached
through the app the gateway calls.
"""
from __future__ import annotations

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from services.common import hub_settings
from services.homehub import entries, hardware
from services.homehub.api import build_app
from services.homehub.auth import Auth
from services.homehub.core import ConfigEntry, DeviceEntry, EntityEntry, Hub
from services.homehub.entries import EntryError
from services.homehub.store import Store
from services.homehub.tests.test_flows import FakeRuntime

SECRET = "internal-secret"
H = {"Authorization": f"Bearer {SECRET}"}


@pytest.fixture
def env(tmp_path):
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    hub = Hub(time_zone="Etc/GMT+7")
    hub.store = store
    hub.areas["kitchen"] = __import__("services.homehub.core", fromlist=["Area"]).Area("kitchen", "Kitchen")
    entry = ConfigEntry("e1", "esphome", "Kitchen Echo", {"host": "192.0.2.11"})
    hub.config_entries["e1"] = entry
    hub.devices["d1"] = DeviceEntry("d1", name="Kitchen Echo", config_entries=["e1"], area_id="kitchen")
    for e in (EntityEntry("select.test_echo_wake_word_sensitivity", "esphome", "u1", "e1", "d1",
                          entity_category="config"),
              EntityEntry("switch.test_echo_microphone", "esphome", "u2", "e1", "d1"),
              EntityEntry("sensor.test_echo_wake_word_models", "esphome", "u3", "e1", "d1",
                          entity_category="diagnostic")):
        hub.entities[e.entity_id] = e
        store.save_entity(e)
    store.save_config_entry(entry)
    store.save_device(hub.devices["d1"])
    for a in hub.areas.values():
        store.save_area(a)
    rt = FakeRuntime(hub, store)
    client = TestClient(build_app(rt, Auth(store, SECRET)))
    return hub, store, rt, client


# -- the one table both sides read ---------------------------------------------------------

def test_the_gateway_and_the_hub_refuse_the_same_keys():
    assert hub_settings.unknown(hub_settings.ENTITY_FIELDS, {"name": "Lamp", "secret": "x"}) == ["secret"]
    assert hub_settings.unknown(hub_settings.DEVICE_FIELDS, {"hidden": True}) == []
    assert hub_settings.unknown(hub_settings.ENTRY_FIELDS, {"data": {}, "options": {}}) == ["options"]
    # The gateway's comparators judge what the hub normalises, so a good change is never called missing.
    assert hub_settings.kept("entity", {"name": " Lamp "}, {"name": "Lamp"}) == []
    assert hub_settings.kept("entity", {"area_id": "kitchen"}, {"area_id": "kitchen"}) == []
    assert hub_settings.kept("device", {"labels": ["b", "a"]}, {"labels": ["a", "b"]}) == []
    assert hub_settings.kept("entity", {"voice": True}, {"voice": {"exposed": True, "chosen": True}}) == []
    assert hub_settings.kept("entity", {"voice": True}, {"voice": {"exposed": False, "chosen": False}}) == ["voice"]
    assert hub_settings.kept_options({"echo_wake_models": ["a"]}, {"options": {"echo_wake_models": ["b"]}}) == [
        "echo_wake_models"]
    assert hub_settings.kept_options({"echo_wake_models": ["a"]}, {"options": {"echo_wake_models": ["a"]}}) == []


# -- entities ---------------------------------------------------------------------------

def test_an_entity_change_answers_with_the_value_read_back(env):
    _hub, _store, _rt, client = env
    resp = client.patch("/hub/entities/switch.test_echo_microphone", headers=H,
                        json={"name": "Microphone", "voice": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["name"] == "Microphone"
    # Assist exposure comes back as the hub's own view, which is what the device sheet shows.
    assert body["voice"] == {"exposed": True, "default": True, "chosen": True}
    # Asking again shows it was kept, not defaulted.
    again = client.patch("/hub/entities/switch.test_echo_microphone", headers=H, json={"name": "Microphone"})
    assert again.json()["name"] == "Microphone" and again.json()["voice"]["exposed"] is True


async def test_an_entity_key_it_cannot_change_is_refused(env):
    _hub, _store, rt, client = env
    resp = client.patch("/hub/entities/switch.test_echo_microphone", headers=H,
                        json={"name": "Microphone", "watchword": "open sesame"})
    assert resp.status_code == 400
    assert "watchword" in resp.json()["message"]
    with pytest.raises(EntryError):
        await hardware.update_entity(rt, "switch.test_echo_microphone", {"watchword": "open sesame"})


# -- devices ----------------------------------------------------------------------------

def test_a_device_change_answers_with_the_value_read_back(env):
    hub, _store, _rt, client = env
    resp = client.patch("/hub/devices/d1", headers=H,
                        json={"name_by_user": "Kitchen Echo", "area_id": "Kitchen", "hidden": True})
    assert resp.status_code == 200
    body = resp.json()
    assert body["name_by_user"] == "Kitchen Echo"
    assert body["area_id"] == "kitchen"  # asked for by name, stored by id
    assert body["hidden"] is True
    assert hub.devices["d1"].hidden_by is not None


def test_a_device_key_it_cannot_change_is_refused(env):
    _hub, _store, rt, client = env
    resp = client.patch("/hub/devices/d1", headers=H, json={"name_by_user": "Echo", "serial_number": "X1"})
    assert resp.status_code == 400 and "serial_number" in resp.json()["message"]
    with pytest.raises(EntryError):
        entries.update_device(rt, "d1", {"serial_number": "X1"})


# -- entries ----------------------------------------------------------------------------

def test_an_entry_change_answers_with_the_value_read_back(env):
    hub, _store, _rt, client = env
    resp = client.patch("/hub/entries/e1", headers=H, json={"title": "Kitchen Echo", "data": {"host": "192.0.2.12"}})
    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "Kitchen Echo"
    assert {f["key"]: f.get("value") for f in body["reconfigure"]}["host"] == "192.0.2.12"
    assert "not_kept" not in body
    assert hub.config_entries["e1"].data["host"] == "192.0.2.12"


def test_an_entry_change_not_kept_is_named(env):
    hub, store, _rt, client = env
    hub.config_entries["e1"].data["mjpeg_url"] = "http://192.0.2.13/"
    # A store that throws the new address away, as a driver that cannot reach it would: the answer must not
    # claim it was saved.
    save = store.save_config_entry

    def save_but_drop(entry):
        entry.data.pop("mjpeg_url", None)
        save(entry)
    store.save_config_entry = save_but_drop
    resp = client.patch("/hub/entries/e1", headers=H, json={"data": {"mjpeg_url": "http://192.0.2.14/"}})
    assert resp.status_code == 200
    assert resp.json()["not_kept"] == ["mjpeg_url"]


def test_an_entry_key_it_cannot_change_is_refused(env):
    _hub, _store, _rt, client = env
    resp = client.patch("/hub/entries/e1", headers=H, json={"options": {"echo_wake_models": ["hey_jarvis"]}})
    assert resp.status_code == 400 and "options" in resp.json()["message"]


async def test_an_entry_change_with_an_unknown_key_raises_for_the_caller(env):
    _hub, _store, rt, _client = env
    with pytest.raises(EntryError):
        await entries.reconfigure_entry(rt, "e1", {"options": {}})


# -- entry options ----------------------------------------------------------------------

def test_options_are_stored_and_read_back(env):
    hub, _store, _rt, client = env
    resp = client.patch("/hub/entries/e1/options", headers=H,
                        json={"echo_wake_models": ["okay_nabu"], "echo_wake_sensitivity": "more"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["options"]["echo_wake_models"] == ["okay_nabu"]
    assert body["options"]["echo_wake_sensitivity"] == "more"
    assert body["state"] == "reloading"
    assert "not_kept" not in body
    assert hub.config_entries["e1"].options["echo_wake_models"] == ["okay_nabu"]


def test_an_option_the_integration_does_not_read_is_refused(env):
    _hub, _store, _rt, client = env
    resp = client.patch("/hub/entries/e1/options", headers=H, json={"echo_watchword": "open sesame"})
    assert resp.status_code == 400 and "echo_watchword" in resp.json()["message"]


def test_an_option_value_the_driver_would_refuse_is_refused_here(env):
    hub, _store, _rt, client = env
    resp = client.patch("/hub/entries/e1/options", headers=H, json={"echo_wake_models": 7})
    assert resp.status_code == 400 and "echo_wake_models" in resp.json()["message"]
    resp = client.patch("/hub/entries/e1/options", headers=H, json={"echo_wake_sensitivity": "deafening"})
    assert resp.status_code == 400 and "echo_wake_sensitivity" in resp.json()["message"]
    resp = client.patch("/hub/entries/e1/options", headers=H, json={"restart_log_level": "verbose"})
    assert resp.status_code == 400 and "restart_log_level" in resp.json()["message"]
    assert hub.config_entries["e1"].options == {}


def test_an_option_the_entry_drops_is_named(env):
    hub, _store, rt, client = env
    store = hub.store

    def drop(entry):
        entry.options.pop("echo_wake_sensitivity", None)
        store.save_config_entry(entry)
    original = rt.start_entry
    rt.start_entry = lambda entry: (original(entry), drop(entry))
    resp = client.patch("/hub/entries/e1/options", headers=H, json={"echo_wake_sensitivity": "most"})
    assert resp.status_code == 200
    assert resp.json()["not_kept"] == ["echo_wake_sensitivity"]
