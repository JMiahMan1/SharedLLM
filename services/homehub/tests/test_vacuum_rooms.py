"""Vacuum room mapping: VacuumRoomManager tests (in-memory + KV fallback)."""
from __future__ import annotations

from services.homehub.core import Area
from services.homehub.tests.conftest import make_hub
from services.homehub.vacuum_rooms import KV_VACUUM_ROOMS, VacuumRoomManager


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
