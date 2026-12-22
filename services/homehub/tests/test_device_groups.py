"""Device sub-categories and the house whole-home category.

Covers: grouping multiple bathrooms onto one breaker/power-management category,
and a "house" whole-home category for whole-home power usage tracking. Also
verifies the capability index (homehub + execution) surfaces these fields so
execution can reason about them.
"""
from __future__ import annotations

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from services.execution.capability_index import CapabilityIndex
from services.homehub.api import build_app
from services.homehub.auth import Auth
from services.homehub.core import Area, ConfigEntry, DeviceEntry, EntityEntry, Hub
from services.homehub.store import Store
from services.homehub.tests.test_flows import FakeRuntime

SECRET = "internal-secret"
H = {"Authorization": f"Bearer {SECRET}"}


def _env(tmp_path):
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


def test_house_category_normalizes_and_exposes_whole_home(tmp_path):
    hub, _store, _rt, c = _env(tmp_path)
    # "house" is accepted as the whole-home category alias.
    r = c.post("/hub/areas", headers=H, json={
        "name": "Whole House",
        "category": "house",
        "sub_categories": ["infrastructure", "electrical"],
        "breaker_groups": ["main_panel"],
    })
    assert r.status_code == 200
    body = r.json()
    assert body["category"] == "whole_house"
    assert body["sub_categories"] == ["infrastructure", "electrical"]
    assert body["breaker_groups"] == ["main_panel"]
    assert hub.areas[body["area_id"]].category == "whole_house"

    # Capability index exposes the area category for whole-home power tracking.
    caps = c.get("/api/homehub/capabilities", headers=H)
    assert caps.status_code == 200
    areas = {a["area_id"]: a for a in caps.json()["areas"]}
    assert areas[body["area_id"]]["category"] == "whole_house"
    assert "electrical" in areas[body["area_id"]]["sub_categories"]


def test_device_subcategories_group_multiple_bathrooms_on_one_breaker(tmp_path):
    hub, store, _rt, c = _env(tmp_path)
    bath1 = c.post("/hub/areas", headers=H, json={
        "name": "Bathroom 1", "sub_categories": ["bathroom", "upstairs"],
    }).json()
    bath2 = c.post("/hub/areas", headers=H, json={
        "name": "Bathroom 2", "sub_categories": ["bathroom", "upstairs"],
    }).json()

    # One breaker/power-management group spans multiple bathrooms.
    r = c.post("/hub/breaker_groups", headers=H, json={
        "name": "Upstairs Bathrooms Breaker",
        "sub_categories": ["electrical", "bathroom", "power_management"],
        "areas": [bath1["area_id"], bath2["area_id"]],
    })
    assert r.status_code == 200
    group = r.json()
    assert group["sub_categories"] == ["electrical", "bathroom", "power_management"]
    assert group["areas"] == [bath1["area_id"], bath2["area_id"]]

    hub.devices["d2"] = DeviceEntry("d2", name="Bath 1 Light", config_entries=["e1"], area_id=bath1["area_id"])
    hub.devices["d3"] = DeviceEntry("d3", name="Bath 2 Fan", config_entries=["e1"], area_id=bath2["area_id"])
    store.save_device(hub.devices["d2"])
    store.save_device(hub.devices["d3"])

    for did, sub in (("d2", ["bathroom", "lighting"]), ("d3", ["bathroom", "ventilation"])):
        r = c.patch(f"/hub/devices/{did}", headers=H, json={
            "breaker_groups": ["upstairs_bathrooms_breaker"],
            "sub_categories": sub,
        })
        assert r.status_code == 200
        assert r.json()["breaker_groups"] == ["upstairs_bathrooms_breaker"]
        assert r.json()["sub_categories"] == sub

    # Different rooms, same breaker group (cross-room power-management grouping).
    assert hub.devices["d2"].area_id != hub.devices["d3"].area_id
    assert hub.devices["d2"].breaker_groups == hub.devices["d3"].breaker_groups


def test_capabilities_expose_subcategories_breaker_groups_and_house_category(tmp_path):
    _hub, _store, _rt, c = _env(tmp_path)
    # Whole-house area + device tagged for whole-home power usage tracking.
    r = c.post("/hub/areas", headers=H, json={"name": "House", "category": "house"})
    assert r.status_code == 200
    whole_id = r.json()["area_id"]

    c.patch("/hub/devices/d1", headers=H, json={
        "area_id": whole_id,
        "sub_categories": ["power", "main_panel"],
        "breaker_groups": ["service_entrance"],
    })

    caps = c.get("/api/homehub/capabilities", headers=H).json()
    areas = {a["area_id"]: a for a in caps["areas"]}
    assert areas[whole_id]["category"] == "whole_house"

    ent = next(e for e in caps["entities"] if e["entity_id"] == "sensor.main_panel_power")
    assert ent["area_id"] == whole_id
    assert ent["area_category"] == "whole_house"
    assert "power" in ent["sub_categories"]
    assert "service_entrance" in ent["breaker_groups"]

    # Category filter accepts "house" alias and returns whole-home entities.
    filtered = c.get("/api/homehub/capabilities", headers=H, params={"category": "house"}).json()
    ids = [e["entity_id"] for e in filtered["entities"]]
    assert "sensor.main_panel_power" in ids


def test_execution_capability_index_supports_house_category_and_groups(tmp_path):
    hub, store, _rt, c = _env(tmp_path)
    # Build a realistic index payload through the homehub capabilities surface.
    bath1 = c.post("/hub/areas", headers=H, json={
        "name": "Bathroom 1", "sub_categories": ["bathroom"],
    }).json()
    whole = c.post("/hub/areas", headers=H, json={
        "name": "Whole House", "category": "house", "sub_categories": ["infrastructure"],
    }).json()
    hub.devices["d2"] = DeviceEntry("d2", name="Bath 1 Light", config_entries=["e1"], area_id=bath1["area_id"],
                                     sub_categories=["bathroom", "lighting"], breaker_groups=["upstairs_bathrooms_breaker"])
    store.save_device(hub.devices["d2"])
    hub.entities["light.bath1"] = EntityEntry("light.bath1", "esphome", "u2", "e1", "d2")
    store.save_entity(hub.entities["light.bath1"])
    hub.states.set("light.bath1", "off", {})
    c.patch("/hub/devices/d1", headers=H, json={
        "area_id": whole["area_id"], "sub_categories": ["power"], "breaker_groups": ["service_entrance"],
    })

    caps = c.get("/api/homehub/capabilities", headers=H).json()
    idx = CapabilityIndex(caps["entities"], caps.get("abilities"), caps.get("areas"))

    # "house" resolves to the whole-house category area.
    assert idx.area_id_for("house") == whole["area_id"]
    assert idx.area_category(whole["area_id"]) == "whole_house"
    assert idx.areas_by_category("house") == [whole["area_id"]]
    assert idx.entities_in_category("house") == ["sensor.main_panel_power"]

    # Sub-categories and breaker groups are queryable for execution-side grouping.
    assert "sensor.main_panel_power" in idx.entities_by_sub_category("power")
    assert "sensor.main_panel_power" in idx.entities_by_breaker_group("service_entrance")
    assert "light.bath1" in idx.entities_by_sub_category("bathroom")
    assert "light.bath1" in idx.entities_by_breaker_group("upstairs_bathrooms_breaker")
    assert idx.breaker_groups_for("light.bath1") == ["upstairs_bathrooms_breaker"]
    assert idx.sub_categories_for("sensor.main_panel_power") == ["power"]
