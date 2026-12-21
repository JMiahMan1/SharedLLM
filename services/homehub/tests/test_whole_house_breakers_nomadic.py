"""Whole House category, sub-categories/breaker groups, and RV nomadic connectivity profiles."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from services.homehub.api import build_app
from services.homehub.auth import Auth
from services.homehub.core import Area, ConfigEntry, DeviceEntry, EntityEntry, Hub
from services.homehub.device_archive import DeviceArchive
from services.homehub.store import Store
from services.homehub.tests.test_flows import FakeRuntime

SECRET = "internal-secret"
H = {"Authorization": f"Bearer {SECRET}"}


@pytest.fixture
def env(tmp_path):
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    hub = Hub(time_zone="UTC", location={"location_name": "Home"})
    hub.store = store
    hub.areas["living_room"] = Area("living_room", "Living room")
    store.save_area(hub.areas["living_room"])
    entry = ConfigEntry("e1", "esphome", "Main Panel")
    hub.config_entries["e1"] = entry
    store.save_config_entry(entry)
    hub.devices["d1"] = DeviceEntry("d1", name="Main Panel Meter", config_entries=["e1"])
    store.save_device(hub.devices["d1"])
    ent = EntityEntry("sensor.main_panel_power", "esphome", "u1", "e1", "d1")
    hub.entities[ent.entity_id] = ent
    store.save_entity(ent)
    hub.states.set(ent.entity_id, "1234", {"unit_of_measurement": "W"})
    rt = FakeRuntime(hub, store)
    client = TestClient(build_app(rt, Auth(store, SECRET)))
    return hub, store, rt, client


def test_whole_house_area_category_and_alias(env):
    hub, _store, _rt, c = env
    # Create a dedicated whole-house area (category house alias normalizes to whole_house).
    r = c.post("/hub/areas", headers=H, json={
        "name": "Whole House",
        "category": "house",
        "sub_categories": ["infrastructure", "electrical"],
        "breaker_groups": ["main_panel"],
        "icon": "mdi:home-lightning-bolt",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Whole House"
    assert body["category"] == "whole_house"
    assert body["sub_categories"] == ["infrastructure", "electrical"]
    assert body["breaker_groups"] == ["main_panel"]
    assert hub.areas[body["area_id"]].category == "whole_house"

    # Update supports changing category/sub-categories/breaker groups.
    r = c.patch(f"/hub/areas/{body['area_id']}", headers=H, json={
        "sub_categories": ["infrastructure", "electrical", "main_panel"],
        "breaker_groups": ["main_panel", "service_entrance"],
    })
    assert r.status_code == 200
    updated = r.json()
    assert updated["sub_categories"] == ["infrastructure", "electrical", "main_panel"]
    assert updated["breaker_groups"] == ["main_panel", "service_entrance"]

    # List includes the new fields.
    areas = c.get("/hub/areas", headers=H).json()["areas"]
    whole = next(a for a in areas if a["area_id"] == body["area_id"])
    assert whole["category"] == "whole_house"
    assert whole["icon"] == "mdi:home-lightning-bolt"

    # Invalid category rejected.
    r = c.post("/hub/areas", headers=H, json={"name": "Bad", "category": "spaceship"})
    assert r.status_code == 400
    assert "category" in r.json()["message"]


def test_whole_house_not_forced_into_room(env):
    hub, _store, _rt, c = env
    # Whole-home sensor can live in a whole_house area (not a bedroom/kitchen room).
    r = c.post("/hub/areas", headers=H, json={"name": "House", "category": "whole_house"})
    assert r.status_code == 200
    whole_id = r.json()["area_id"]

    r = c.patch("/hub/devices/d1", headers=H, json={"area_id": whole_id, "sub_categories": ["power", "main_panel"]})
    assert r.status_code == 200
    dev = r.json()
    assert dev["area_id"] == whole_id
    assert dev["sub_categories"] == ["power", "main_panel"]
    assert hub.devices["d1"].area_id == whole_id
    assert hub.devices["d1"].sub_categories == ["power", "main_panel"]

    # Area remains category whole_house and is distinct from normal rooms.
    assert hub.areas[whole_id].category == "whole_house"
    assert hub.areas["living_room"].category == "room"


def test_categories_endpoint_exposes_whole_house_scope(env):
    _hub, _store, _rt, c = env
    r = c.get("/hub/categories", headers=H)
    assert r.status_code == 200
    cats = r.json()["categories"]
    assert "area" in cats
    area_ids = {c["category_id"] for c in cats["area"]}
    assert "whole_house" in area_ids
    assert "room" in area_ids
    # device scope also exposes whole_house for whole-home device classification
    assert "device" in cats
    assert any(c["category_id"] == "whole_house" for c in cats["device"])


def test_breaker_groups_registry_and_cross_room_assignment(env):
    hub, store, _rt, c = env
    # Create areas across rooms sharing a breaker.
    bath1 = c.post("/hub/areas", headers=H, json={"name": "Bathroom 1", "sub_categories": ["bathroom", "upstairs"]}).json()
    bath2 = c.post("/hub/areas", headers=H, json={"name": "Bathroom 2", "sub_categories": ["bathroom", "upstairs"]}).json()

    # Breaker group registry (cross-room logical group).
    r = c.post("/hub/breaker_groups", headers=H, json={
        "name": "Upstairs Bathrooms Breaker",
        "description": "Shared 20A circuit",
        "sub_categories": ["electrical", "bathroom"],
        "areas": [bath1["area_id"], bath2["area_id"]],
    })
    assert r.status_code == 200
    g = r.json()
    assert g["group_id"] == "upstairs_bathrooms_breaker"
    assert g["areas"] == [bath1["area_id"], bath2["area_id"]]
    assert g["sub_categories"] == ["electrical", "bathroom"]

    # Update breaker group.
    r = c.patch(f"/hub/breaker_groups/{g['group_id']}", headers=H, json={"description": "Shared 20A GFCI circuit"})
    assert r.status_code == 200
    assert r.json()["description"] == "Shared 20A GFCI circuit"

    # List breaker groups.
    r = c.get("/hub/breaker_groups", headers=H)
    assert r.status_code == 200
    ids = [x["group_id"] for x in r.json()["breaker_groups"]]
    assert g["group_id"] in ids

    # Assign devices in different rooms to same breaker group.
    hub.devices["d2"] = DeviceEntry("d2", name="Bath 1 Light", config_entries=["e1"], area_id=bath1["area_id"])
    hub.devices["d3"] = DeviceEntry("d3", name="Bath 2 Fan", config_entries=["e1"], area_id=bath2["area_id"])
    store.save_device(hub.devices["d2"])
    store.save_device(hub.devices["d3"])

    for did in ("d2", "d3"):
        r = c.patch(f"/hub/devices/{did}", headers=H, json={
            "breaker_groups": ["upstairs_bathrooms_breaker"],
            "sub_categories": ["bathroom_electrical"],
        })
        assert r.status_code == 200
        assert "upstairs_bathrooms_breaker" in r.json()["breaker_groups"]

    # Cross-room query shape: both devices share breaker group but are in different areas.
    assert hub.devices["d2"].area_id != hub.devices["d3"].area_id
    assert hub.devices["d2"].breaker_groups == hub.devices["d3"].breaker_groups == ["upstairs_bathrooms_breaker"]

    # Delete breaker group.
    r = c.delete(f"/hub/breaker_groups/{g['group_id']}", headers=H)
    assert r.status_code == 200
    r = c.get("/hub/breaker_groups", headers=H)
    assert g["group_id"] not in [x["group_id"] for x in r.json()["breaker_groups"]]


def test_network_device_assignments_support_subcategories_and_breaker_groups(env):
    _hub, _store, _rt, c = env
    # IP/device-class assignment (network device) carries sub-categories and breaker groups.
    r = c.post("/hub/network_devices", headers=H, json={
        "mac": "aa:bb:cc:dd:ee:01",
        "name": "RV Router WAN",
        "device_type": "router",
        "sub_categories": ["network", "wan"],
        "breaker_groups": ["rv_power"],
        "area_id": "living_room",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["sub_categories"] == ["network", "wan"]
    assert body["breaker_groups"] == ["rv_power"]
    assert body["area_id"] == "living_room"
    assert body["device_type"] == "router"

    r = c.patch("/hub/network_devices/aa:bb:cc:dd:ee:01", headers=H, json={
        "sub_categories": ["network", "wan", "rv"],
        "breaker_groups": ["rv_power", "inverter_circuit"],
    })
    assert r.status_code == 200
    body = r.json()
    assert body["sub_categories"] == ["network", "wan", "rv"]
    assert body["breaker_groups"] == ["rv_power", "inverter_circuit"]

    r = c.get("/hub/network_devices", headers=H)
    assert r.status_code == 200
    dev = next(d for d in r.json()["devices"] if d["mac"] == "aa:bb:cc:dd:ee:01")
    assert dev["breaker_groups"] == ["rv_power", "inverter_circuit"]


def test_nomadic_connectivity_profiles_on_device(env):
    hub, _store, _rt, c = env
    r = c.patch("/hub/devices/d1", headers=H, json={
        "name_by_user": "RV TV",
        "nomadic": True,
        "connectivity_profiles": ["home_wifi", "mobile_hotspot", "rv_park_wifi", "offline_local"],
        "connectivity_profile": "home_wifi",
    })
    assert r.status_code == 200
    body = r.json()
    assert body["nomadic"] is True
    assert body["connectivity_profile"] == "home_wifi"
    assert body["connectivity_profiles"] == ["home_wifi", "mobile_hotspot", "rv_park_wifi", "offline_local"]

    # Stable device identity preserved across profile changes (same device id).
    r = c.patch("/hub/devices/d1", headers=H, json={"connectivity_profile": "rv_park_wifi"})
    assert r.status_code == 200
    body = r.json()
    assert body["id"] == "d1"
    assert body["connectivity_profile"] == "rv_park_wifi"
    # profile auto-added to allowed list if missing
    assert "rv_park_wifi" in body["connectivity_profiles"]

    # Transition to offline/local-only profile keeps identity and config.
    r = c.patch("/hub/devices/d1", headers=H, json={"connectivity_profile": "offline_local"})
    assert r.status_code == 200
    assert r.json()["connectivity_profile"] == "offline_local"
    assert hub.devices["d1"].id == "d1"
    assert hub.devices["d1"].name_by_user == "RV TV"

    # Invalid profile rejected (fail fast / no silent fallback).
    r = c.patch("/hub/devices/d1", headers=H, json={"connectivity_profile": "bluetooth_mesh"})
    assert r.status_code == 400
    assert "connectivity_profile" in r.json()["message"]


def test_nomadic_device_not_archived_as_spurious_offline(env):
    hub, _store, rt, c = env
    # Make device nomadic and on a roaming profile.
    c.patch("/hub/devices/d1", headers=H, json={
        "nomadic": True,
        "connectivity_profile": "mobile_hotspot",
        "connectivity_profiles": ["home_wifi", "mobile_hotspot", "rv_park_wifi", "offline_local"],
    })

    # Archive manager sees no recent contact (stale).
    archive = DeviceArchive(rt)
    # Force last contact far in past.
    old = datetime.now(UTC) - timedelta(days=400)
    archive.entry_contact["e1"] = old
    archive.device_contact["d1"] = old

    # Nomadic entry/device should NOT be a candidate for auto-archive (no spurious offline alarm/archive).
    candidates = archive.candidates(now=datetime.now(UTC))
    ids = [(x["kind"], x["id"]) for x in candidates]
    assert ("entry", "e1") not in ids
    assert ("device", "d1") not in ids

    # A non-nomadic entry with same stale contact IS a candidate.
    hub.devices["d1"].nomadic = False
    hub.devices["d1"].connectivity_profile = "home_wifi"
    candidates = archive.candidates(now=datetime.now(UTC))
    ids = [(x["kind"], x["id"]) for x in candidates]
    assert ("entry", "e1") in ids
