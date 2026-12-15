"""Vacuum room mapping: VacuumRoomManager tests (in-memory + KV fallback)."""
from __future__ import annotations

from services.homehub.core import Area, EntityEntry
from services.homehub.tests.conftest import make_hub
from services.homehub.vacuum_rooms import KV_VACUUM_ROOMS, VacuumRoomManager, normalize_floor


class FakeStore:
    """Minimal get_kv/set_kv stand-in for hub.store."""

    def __init__(self) -> None:
        self.data: dict[str, object] = {}

    def get_kv(self, key: str, default: object = None) -> object:
        return self.data.get(key, default)

    def set_kv(self, key: str, value: object) -> None:
        self.data[key] = value


class FakeTracker:
    def __init__(self, area_id: str | None) -> None:
        self.state = type("S", (), {"area_id": area_id})()


class FakeBluetooth:
    def __init__(self, trackers: dict[str, FakeTracker] | None = None) -> None:
        self.trackers = trackers or {}


def make_manager(store=None, bluetooth=None, extra_areas=None, ble_tracker=None):
    hub, _entry = make_hub()
    if store is not None:
        hub.store = store
    if bluetooth is not None:
        hub.bluetooth = bluetooth
    hub.areas["office"] = Area("office", "Office")
    hub.areas["kitchen"] = Area("kitchen", "Kitchen", aliases=["cook room"])
    hub.areas["living_room"] = Area("living_room", "Living Room")
    if extra_areas:
        for aid, name in extra_areas.items():
            hub.areas[aid] = Area(aid, name)
    hub.states.set(
        "vacuum.living_room",
        "cleaning",
        {
            "friendly_name": "Living Room Vac",
            "segments": [
                {"id": 3, "name": "Kitchen"},
                {"id": 2, "name": "Living Room"},
                {"id": 9, "name": "Room 9"},
            ],
            "current_room_id": 3,
            "current_room": "Kitchen",
        },
    )
    vr = VacuumRoomManager(hub)
    if ble_tracker is not None:
        vr.update_vacuum("vacuum.living_room", ble_tracker=ble_tracker)
    return hub, vr


def test_resolve_explicit_segments():
    _hub, vr = make_manager()
    res = vr.resolve_segments("vacuum.living_room", segments=[3, 9])
    assert res["segment_ids"] == [3, 9]
    assert res["unmapped_rooms"] == []
    assert res["skipped_occupied"] == []


def test_resolve_rooms_by_area_name():
    _hub, vr = make_manager()
    res = vr.resolve_segments("vacuum.living_room", rooms=["kitchen"])
    assert 3 in res["segment_ids"]
    assert res["unmapped_rooms"] == []


def test_resolve_area_id_uses_persisted_area_map():
    _hub, vr = make_manager()
    vr.update_vacuum("vacuum.living_room", area_map={"kitchen": 3, "living_room": 2})
    res = vr.resolve_segments("vacuum.living_room", area_ids=["kitchen", "living_room"])
    assert res["segment_ids"] == [3, 2]


def test_resolve_unknown_room_is_unmapped():
    _hub, vr = make_manager()
    res = vr.resolve_segments("vacuum.living_room", rooms=["nonexistent"])
    assert res["segment_ids"] == []
    assert "nonexistent" in res["unmapped_rooms"]


def test_resolve_exclude_occupied_starts_from_mapped_areas():
    hub, vr = make_manager()
    vr.update_vacuum("vacuum.living_room", area_map={"kitchen": 3, "living_room": 2})
    hub.bluetooth = FakeBluetooth({"tag1": FakeTracker("kitchen")})
    res = vr.resolve_segments("vacuum.living_room", exclude_occupied=True)
    assert res["segment_ids"] == [2]
    assert "Kitchen" in res["skipped_occupied"]


def test_resolve_exclude_occupied_with_explicit_areas_skips_occupied():
    hub, vr = make_manager()
    vr.update_vacuum("vacuum.living_room", area_map={"kitchen": 3, "living_room": 2})
    hub.bluetooth = FakeBluetooth({"tag1": FakeTracker("kitchen")})
    res = vr.resolve_segments("vacuum.living_room", area_ids=["kitchen", "living_room"],
                              exclude_occupied=True)
    assert res["segment_ids"] == [2]
    assert "Kitchen" in res["skipped_occupied"]


def test_record_ble_observation_needs_two_votes():
    _hub, vr = make_manager()
    vr.record_ble_observation("vacuum.living_room", 3, "kitchen")
    vr.record_ble_observation("vacuum.living_room", 3, "kitchen")
    assert vr._vacuum("vacuum.living_room")["area_map"] == {"kitchen": 3}
    assert vr._vacuum("vacuum.living_room")["sources"]["kitchen"] == "ble"
    assert vr._vacuum("vacuum.living_room")["ble_votes"] == {"3": {"kitchen": 2}}


def test_record_ble_observation_one_vote_does_not_map():
    _hub, vr = make_manager()
    vr.record_ble_observation("vacuum.living_room", 3, "kitchen")
    assert vr._vacuum("vacuum.living_room")["area_map"] == {}


def test_record_ble_observation_strict_majority():
    _hub, vr = make_manager()
    vr.record_ble_observation("vacuum.living_room", 9, "kitchen")
    vr.record_ble_observation("vacuum.living_room", 9, "living_room")
    vr.record_ble_observation("vacuum.living_room", 9, "living_room")
    # kitchen 1, living_room 2 of 3 -> living_room wins (strict majority > 50%).
    assert vr._vacuum("vacuum.living_room")["area_map"] == {"living_room": 9}


def test_manual_mapping_is_not_overwritten_by_ble():
    _hub, vr = make_manager()
    vr.update_vacuum("vacuum.living_room", area_map={"kitchen": 2})
    vr.record_ble_observation("vacuum.living_room", 3, "kitchen")
    vr.record_ble_observation("vacuum.living_room", 3, "kitchen")
    assert vr._vacuum("vacuum.living_room")["area_map"] == {"kitchen": 2}


def test_attach_learns_from_state_changed():
    hub, vr = make_manager(bluetooth=FakeBluetooth({"tag1": FakeTracker("kitchen")}),
                           ble_tracker="tag1")
    vr.attach()
    state = hub.states.get("vacuum.living_room")
    # First observation: one vote, no mapping yet.
    hub.bus.fire("state_changed", {"entity_id": "vacuum.living_room",
                                   "old_state": None, "new_state": state})
    assert vr._vacuum("vacuum.living_room")["ble_votes"] == {"3": {"kitchen": 1}}
    assert vr._vacuum("vacuum.living_room")["area_map"] == {}
    # Second observation: strict majority -> mapping persisted.
    hub.bus.fire("state_changed", {"entity_id": "vacuum.living_room",
                                   "old_state": None, "new_state": state})
    assert vr._vacuum("vacuum.living_room")["area_map"] == {"kitchen": 3}


def test_attach_only_once():
    _hub, vr = make_manager()
    vr.attach()
    first = vr._unsub
    vr.attach()
    assert vr._unsub is first


def test_list_vacuums_and_areas():
    _hub, vr = make_manager()
    out = vr.list_vacuums()
    assert "vacuums" in out and "areas" in out
    assert any(v["entity_id"] == "vacuum.living_room" for v in out["vacuums"])
    area_ids = {a["area_id"] for a in out["areas"]}
    assert {"office", "kitchen", "living_room"} <= area_ids


def test_get_vacuum_view():
    _hub, vr = make_manager()
    view = vr.get_vacuum("vacuum.living_room")
    assert view is not None
    assert view["entity_id"] == "vacuum.living_room"
    assert view["name"] == "Living Room Vac"
    assert view["state"] == "cleaning"
    assert view["current_room_id"] == 3
    assert view["current_room"] == "Kitchen"
    seg_ids = {s["id"] for s in view["segments"]}
    assert seg_ids == {3, 2, 9}
    kitchen = next(s for s in view["segments"] if s["id"] == 3)
    assert kitchen["mapped_area_id"] is None
    assert kitchen["mapped_area_name"] is None
    assert kitchen["source"] is None


def test_get_vacuum_unknown_returns_none():
    _hub, vr = make_manager()
    assert vr.get_vacuum("vacuum.does_not_exist") is None


def test_update_vacuum_marks_manual_and_persists():
    hub, vr = make_manager(store=FakeStore())
    view = vr.update_vacuum(
        "vacuum.living_room",
        area_map={"kitchen": 3, "living_room": 2, "": None},
        ble_tracker="tag-1",
        ble_auto_learn=False,
    )
    assert view is not None
    assert view["area_map"] == {"kitchen": 3, "living_room": 2}
    assert vr._vacuum("vacuum.living_room")["sources"] == {"kitchen": "manual",
                                                           "living_room": "manual"}
    assert view["ble_tracker"] == "tag-1"
    assert view["ble_auto_learn"] is False
    # Persisted to the KV store.
    stored = hub.store.get_kv(KV_VACUUM_ROOMS, {})
    assert stored["vacuum.living_room"]["area_map"] == {"kitchen": 3, "living_room": 2}


def test_update_vacuum_unknown_returns_none():
    _hub, vr = make_manager()
    assert vr.update_vacuum("vacuum.does_not_exist", area_map={"kitchen": 3}) is None


def test_memory_fallback_when_store_is_none():
    hub, _entry = make_hub()
    assert hub.store is None
    hub.states.set("vacuum.living_room", "idle",
                   {"friendly_name": "Vac", "segments": [{"id": 3, "name": "Kitchen"}]})
    vr = VacuumRoomManager(hub)
    vr.update_vacuum("vacuum.living_room", area_map={"kitchen": 3})
    assert vr._vacuum("vacuum.living_room")["area_map"] == {"kitchen": 3}
    assert vr._memory["vacuum.living_room"]["area_map"] == {"kitchen": 3}


# -- floor normalization ------------------------------------------------------


def test_normalize_floor_canonical():
    assert normalize_floor("downstairs") == "downstairs"
    assert normalize_floor("Downstairs") == "downstairs"
    assert normalize_floor("ground floor") == "downstairs"
    assert normalize_floor("upstairs") == "upstairs"
    assert normalize_floor("2nd floor") == "upstairs"
    assert normalize_floor("basement") == "basement"
    assert normalize_floor("cellar") == "basement"


def test_normalize_floor_unknown_passthrough():
    assert normalize_floor("attic") == "attic"
    assert normalize_floor("") is None
    assert normalize_floor(None) is None
    assert normalize_floor("   ") is None


def test_normalize_floor_numeric_homehub_floor_ids():
    # Live HomeHub areas carry floor_id "1"/"2" (downstairs/upstairs).
    assert normalize_floor("1") == "downstairs"
    assert normalize_floor("2") == "upstairs"
    assert normalize_floor("floor 1") == "downstairs"
    assert normalize_floor("floor_1") == "downstairs"
    assert normalize_floor("level 1") == "downstairs"
    assert normalize_floor("level_1") == "downstairs"
    assert normalize_floor("main") == "downstairs"
    assert normalize_floor("main floor") == "downstairs"
    assert normalize_floor("first") == "downstairs"
    assert normalize_floor("ground") == "downstairs"
    assert normalize_floor("ground floor") == "downstairs"
    assert normalize_floor("downstairs") == "downstairs"
    assert normalize_floor("2") == "upstairs"
    assert normalize_floor("floor 2") == "upstairs"
    assert normalize_floor("floor_2") == "upstairs"
    assert normalize_floor("level 2") == "upstairs"
    assert normalize_floor("level_2") == "upstairs"
    assert normalize_floor("second") == "upstairs"
    assert normalize_floor("second floor") == "upstairs"
    assert normalize_floor("upper") == "upstairs"
    assert normalize_floor("upstairs") == "upstairs"
    assert normalize_floor("0") == "basement"
    assert normalize_floor("-1") == "basement"
    assert normalize_floor("basement") == "basement"
    assert normalize_floor("lower") == "basement"
    assert normalize_floor("lower level") == "basement"


# -- area_floor resolution ----------------------------------------------------


def test_area_floor_from_persisted_override():
    hub, vr = make_manager(store=FakeStore())
    vr.update_vacuum("vacuum.living_room")  # ensure doc exists
    vr.set_area_floors({"kitchen": "downstairs", "office": "upstairs"})
    assert vr.area_floor("kitchen") == "downstairs"
    assert vr.area_floor("office") == "upstairs"
    stored = hub.store.get_kv(KV_VACUUM_ROOMS, {})
    assert stored["_area_floors"] == {"kitchen": "downstairs", "office": "upstairs"}


def test_area_floor_from_area_floor_id():
    hub, vr = make_manager(extra_areas={"porch": "Porch"})
    hub.areas["porch"].floor_id = "downstairs"
    assert vr.area_floor("porch") == "downstairs"


def test_area_floor_from_name_hint():
    _hub, vr = make_manager(extra_areas={"cellar": "Basement"})
    assert vr.area_floor("cellar") == "basement"
    assert vr.area_floor("attic") is None


def test_area_floor_persisted_wins_over_floor_id():
    hub, vr = make_manager(extra_areas={"kitchen": "Kitchen"})
    hub.areas["kitchen"].floor_id = "upstairs"
    vr.set_area_floors({"kitchen": "downstairs"})
    assert vr.area_floor("kitchen") == "downstairs"


def test_area_floor_from_numeric_floor_id():
    hub, vr = make_manager(extra_areas={"down": "Down", "up": "Up"})
    hub.areas["down"].floor_id = "1"
    hub.areas["up"].floor_id = "2"
    assert vr.area_floor("down") == "downstairs"
    assert vr.area_floor("up") == "upstairs"


def test_area_floor_numeric_through_hub_floors():
    hub, vr = make_manager(extra_areas={"down": "Down", "up": "Up"})
    hub.areas["down"].floor_id = "1"
    hub.areas["up"].floor_id = "2"
    hub.floors["1"] = {"name": "First Floor", "level": 1}
    hub.floors["2"] = {"name": "Downstairs", "level": 1}  # any name still normalizes
    assert vr.area_floor("down") == "downstairs"
    assert vr.area_floor("up") == "downstairs"


def test_area_floor_upstairs_through_hub_floors_name():
    hub, vr = make_manager(extra_areas={"up": "Up"})
    hub.areas["up"].floor_id = "2"
    hub.floors["2"] = {"name": "Upstairs", "level": 2}
    assert vr.area_floor("up") == "upstairs"


# -- vacuum_floor resolution --------------------------------------------------


def test_vacuum_floor_from_persisted_floor():
    hub, vr = make_manager()
    hub.entities["vacuum.living_room"] = EntityEntry(
        entity_id="vacuum.living_room", platform="test", device_id="dev1",
        config_entry_id="entry1", area_id="office",
    )
    vr.update_vacuum("vacuum.living_room", floor="upstairs")
    assert vr.vacuum_floor("vacuum.living_room") == "upstairs"
    assert vr._floor_source("vacuum.living_room") == "manual"


def test_vacuum_floor_from_device_area():
    hub, vr = make_manager()
    hub.entities["vacuum.living_room"] = EntityEntry(
        entity_id="vacuum.living_room", platform="test", device_id="dev1",
        config_entry_id="entry1", area_id="porch",
    )
    hub.areas["porch"] = Area("porch", "Porch", floor_id="downstairs")
    assert vr.vacuum_floor("vacuum.living_room") == "downstairs"
    assert vr._floor_source("vacuum.living_room") == "area"


def test_vacuum_floor_from_name_hint():
    hub, vr = make_manager()
    hub.states.set("vacuum.living_room", "idle",
                   {"friendly_name": "Downstairs Vac", "segments": []})
    assert vr.vacuum_floor("vacuum.living_room") == "downstairs"
    assert vr._floor_source("vacuum.living_room") == "name"


def test_vacuum_floor_unknown_when_nothing_set():
    _hub, vr = make_manager()
    assert vr.vacuum_floor("vacuum.living_room") is None
    assert vr._floor_source("vacuum.living_room") is None


# -- cross-floor guards -------------------------------------------------------


def test_record_ble_observation_ignores_cross_floor():
    hub, vr = make_manager()
    hub.entities["vacuum.living_room"] = EntityEntry(
        entity_id="vacuum.living_room", platform="test", device_id="dev1",
        config_entry_id="entry1", area_id="porch",
    )
    hub.areas["porch"] = Area("porch", "Porch", floor_id="downstairs")
    hub.areas["up_hall"] = Area("up_hall", "Up Hall", floor_id="upstairs")
    vr.update_vacuum("vacuum.living_room", floor="downstairs")
    # Upstairs tracker heard by a known-downstairs vacuum -> ignored entirely.
    vr.record_ble_observation("vacuum.living_room", 3, "up_hall")
    vr.record_ble_observation("vacuum.living_room", 3, "up_hall")
    assert vr._vacuum("vacuum.living_room")["ble_votes"] == {}
    assert vr._vacuum("vacuum.living_room")["area_map"] == {}


def test_record_ble_observation_allows_same_floor():
    hub, vr = make_manager()
    hub.entities["vacuum.living_room"] = EntityEntry(
        entity_id="vacuum.living_room", platform="test", device_id="dev1",
        config_entry_id="entry1", area_id="porch",
    )
    hub.areas["porch"] = Area("porch", "Porch", floor_id="downstairs")
    hub.areas["kitchen"].floor_id = "downstairs"
    vr.update_vacuum("vacuum.living_room", floor="downstairs")
    vr.record_ble_observation("vacuum.living_room", 3, "kitchen")
    vr.record_ble_observation("vacuum.living_room", 3, "kitchen")
    assert vr._vacuum("vacuum.living_room")["area_map"] == {"kitchen": 3}


def test_resolve_segments_excludes_wrong_floor_rooms():
    hub, vr = make_manager()
    hub.entities["vacuum.living_room"] = EntityEntry(
        entity_id="vacuum.living_room", platform="test", device_id="dev1",
        config_entry_id="entry1", area_id="porch",
    )
    hub.areas["porch"] = Area("porch", "Porch", floor_id="downstairs")
    hub.areas["up_hall"] = Area("up_hall", "Up Hall", floor_id="upstairs")
    vr.update_vacuum("vacuum.living_room", floor="downstairs",
                     area_map={"up_hall": 9})
    res = vr.resolve_segments("vacuum.living_room", area_ids=["up_hall"])
    assert res["segment_ids"] == []
    assert res["wrong_floor_rooms"] == [{
        "area_id": "up_hall",
        "name": "Up Hall",
        "room_floor": "upstairs",
        "vacuum_floor": "downstairs",
    }]
    assert res["unmapped_rooms"] == []


def test_resolve_segments_mixes_same_and_wrong_floor():
    hub, vr = make_manager()
    hub.entities["vacuum.living_room"] = EntityEntry(
        entity_id="vacuum.living_room", platform="test", device_id="dev1",
        config_entry_id="entry1", area_id="porch",
    )
    hub.areas["porch"] = Area("porch", "Porch", floor_id="downstairs")
    hub.areas["up_hall"] = Area("up_hall", "Up Hall", floor_id="upstairs")
    vr.update_vacuum("vacuum.living_room", floor="downstairs",
                     area_map={"kitchen": 3, "up_hall": 9})
    res = vr.resolve_segments("vacuum.living_room", area_ids=["kitchen", "up_hall"])
    assert res["segment_ids"] == [3]
    assert [w["area_id"] for w in res["wrong_floor_rooms"]] == ["up_hall"]


def test_resolve_segments_blocks_cross_floor_numeric_floor_ids():
    hub, vr = make_manager()
    hub.entities["vacuum.living_room"] = EntityEntry(
        entity_id="vacuum.living_room", platform="test", device_id="dev1",
        config_entry_id="entry1", area_id="porch",
    )
    hub.areas["porch"] = Area("porch", "Porch", floor_id="1")
    hub.areas["up_hall"] = Area("up_hall", "Up Hall", floor_id="2")
    hub.floors["1"] = {"name": "Downstairs", "level": 1}
    hub.floors["2"] = {"name": "Upstairs", "level": 2}
    vr.update_vacuum("vacuum.living_room", area_map={"up_hall": 9})
    # Vacuum inherits downstairs from its area's floor_id "1".
    assert vr.vacuum_floor("vacuum.living_room") == "downstairs"
    res = vr.resolve_segments("vacuum.living_room", area_ids=["up_hall"])
    assert res["segment_ids"] == []
    assert res["wrong_floor_rooms"] == [{
        "area_id": "up_hall",
        "name": "Up Hall",
        "room_floor": "upstairs",
        "vacuum_floor": "downstairs",
    }]


def test_update_vacuum_floor_and_area_floors():
    hub, vr = make_manager(store=FakeStore())
    view = vr.update_vacuum(
        "vacuum.living_room",
        floor="Upstairs",
        area_floors={"kitchen": "downstairs", "office": "upstairs", "attic": None},
    )
    assert view is not None
    assert view["floor"] == "upstairs"
    assert view["floor_source"] == "manual"
    assert hub.store.get_kv(KV_VACUUM_ROOMS, {})["_area_floors"] == {
        "kitchen": "downstairs", "office": "upstairs",
    }
    assert vr.area_floor("kitchen") == "downstairs"
    assert vr.area_floor("attic") is None


def test_list_vacuums_areas_include_floor():
    hub, vr = make_manager()
    hub.areas["kitchen"].floor_id = "downstairs"
    out = vr.list_vacuums()
    floors = {a["area_id"]: a.get("floor") for a in out["areas"]}
    assert floors["kitchen"] == "downstairs"
