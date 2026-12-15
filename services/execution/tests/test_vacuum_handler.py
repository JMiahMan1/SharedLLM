"""Room-targeted vacuum voice commands: handler + orchestrator voice fast-path."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from services.execution.handlers import vacuum
from services.execution.schemas import UserContext, VacuumRequest
from services.gateway.orchestrator import _vacuum_voice_fast_path

HUB = "http://hub.example.test:8123"
TOKEN = "test-token"
USER = "sam"
CTX = UserContext(user=USER, ha_url=HUB, ha_token=TOKEN)

VAC_STATE = {
    "entity_id": "vacuum.downstairs",
    "state": "docked",
    "attributes": {"friendly_name": "Roborock Downstairs White", "battery_level": 80},
}

ROOMS_VIEW = {
    "vacuums": [
        {
            "entity_id": "vacuum.downstairs",
            "name": "Roborock Downstairs White",
            "state": "docked",
            "area_map": {"kitchen": 3, "living_room": 2},
            "current_area_name": None,
            "current_room": None,
            "segments": [],
        }
    ],
    "areas": [
        {"area_id": "kitchen", "name": "Kitchen", "aliases": ["cook room"]},
        {"area_id": "living_room", "name": "Living Room"},
    ],
}

UNMAPPED_VIEW = {
    "vacuums": [
        {
            "entity_id": "vacuum.downstairs",
            "name": "Roborock Downstairs White",
            "state": "docked",
            "area_map": {},
            "current_area_name": None,
            "current_room": None,
            "segments": [{"id": 1, "name": "Room 1"}, {"id": 2, "name": "Room 2"}],
        }
    ],
    "areas": [{"area_id": "kitchen", "name": "Kitchen"}],
}


class FakeIndex:
    """Minimal CapabilityIndex stand-in for alias and satellite lookups."""

    def __init__(self, areas=None, area_of_map=None):
        self.areas = areas or {}
        self._area_of = area_of_map or {}

    def area_of(self, entity_id):
        return self._area_of.get(entity_id)

    def area_id_for(self, room):
        want = str(room or "").lower()
        for aid, a in self.areas.items():
            if str(a.get("name") or "").lower() == want:
                return aid
            for alias in a.get("aliases") or []:
                if str(alias).lower() == want:
                    return aid
        return None

    def area_name(self, area_id):
        a = self.areas.get(area_id)
        return str(a.get("name") or area_id) if a else area_id

    def get(self, entity_id):
        return {"aliases": [], "device_aliases": []}


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.setattr(vacuum.hardware_router, "hub_pair", lambda ctx: (HUB, TOKEN))
    monkeypatch.setattr(vacuum, "verify_entity_access", AsyncMock(return_value=True))
    call = {"calls": []}

    async def get_states(_url, _token):
        call["calls"].append(("get_states", None))
        return [VAC_STATE]

    async def hub_get_json(_url, _token, path):
        call["calls"].append(("hub_get_json", path))
        if path == "/hub/vacuum/rooms":
            return ROOMS_VIEW
        return None

    async def call_service(_url, _token, domain, service, service_data=None, **_kwargs):
        call["calls"].append((f"{domain}.{service}", service_data or {}))
        return {"ok": True}

    monkeypatch.setattr(vacuum.ha_client, "get_states", get_states)
    monkeypatch.setattr(vacuum.ha_client, "hub_get_json", hub_get_json)
    monkeypatch.setattr(vacuum.ha_client, "call_service", call_service)
    monkeypatch.setattr(vacuum.capability_index, "routing_index", AsyncMock(return_value=None))
    return SimpleNamespace(call=call)


def req(**overrides):
    data = {"user_context": CTX}
    data.update(overrides)
    return VacuumRequest(**data)


# ---- actions ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_status_reports_name_state_battery(hub):
    result = await vacuum.handle_vacuum(req(action="status"))
    assert result.status == "SUCCESS"
    assert "Roborock Downstairs White" in result.message
    assert "docked" in result.message
    assert "80%" in result.message


@pytest.mark.asyncio
async def test_start_calls_vacuum_start(hub):
    result = await vacuum.handle_vacuum(req(action="start"))
    assert result.status == "SUCCESS"
    assert "Started" in result.message
    assert ("vacuum.start", {"entity_id": "vacuum.downstairs"}) in hub.call["calls"]


@pytest.mark.asyncio
async def test_pause_calls_vacuum_pause(hub):
    result = await vacuum.handle_vacuum(req(action="pause"))
    assert result.status == "SUCCESS"
    assert "Paused" in result.message
    assert ("vacuum.pause", {"entity_id": "vacuum.downstairs"}) in hub.call["calls"]


@pytest.mark.asyncio
async def test_stop_calls_vacuum_stop(hub):
    result = await vacuum.handle_vacuum(req(action="stop"))
    assert result.status == "SUCCESS"
    assert "Stopped" in result.message
    assert ("vacuum.stop", {"entity_id": "vacuum.downstairs"}) in hub.call["calls"]


@pytest.mark.asyncio
async def test_dock_maps_to_return_to_base(hub):
    result = await vacuum.handle_vacuum(req(action="dock"))
    assert result.status == "SUCCESS"
    assert "Sending home" in result.message
    assert ("vacuum.return_to_base", {"entity_id": "vacuum.downstairs"}) in hub.call["calls"]


@pytest.mark.asyncio
async def test_locate_calls_vacuum_locate(hub):
    result = await vacuum.handle_vacuum(req(action="locate"))
    assert result.status == "SUCCESS"
    assert "Locating" in result.message
    assert ("vacuum.locate", {"entity_id": "vacuum.downstairs"}) in hub.call["calls"]


# ---- clean_room -------------------------------------------------------------


@pytest.mark.asyncio
async def test_clean_room_explicit_areas(hub):
    result = await vacuum.handle_vacuum(req(action="clean_room", rooms=["kitchen"]))
    assert result.status == "SUCCESS"
    assert result.message == "Vacuuming Kitchen with Roborock Downstairs White."
    payload = next(d for name, d in hub.call["calls"] if name == "vacuum.clean_area")
    assert payload["area_ids"] == ["kitchen"]
    assert payload["rooms"] == ["kitchen"]
    assert payload["exclude_occupied"] is False
    assert payload["repeat"] == 1


@pytest.mark.asyncio
async def test_clean_room_multiple_rooms(hub):
    result = await vacuum.handle_vacuum(req(action="clean_room", rooms=["kitchen", "living room"]))
    assert result.status == "SUCCESS"
    assert result.message == "Vacuuming Kitchen, Living Room with Roborock Downstairs White."


@pytest.mark.asyncio
async def test_clean_room_here_ble_device_tracker(hub, monkeypatch):
    states = [VAC_STATE, {
        "entity_id": "device_tracker.jarvis_sam",
        "state": "home",
        "attributes": {"source": "ble", "area_id": "kitchen"},
    }]
    monkeypatch.setattr(vacuum.ha_client, "get_states", AsyncMock(return_value=states))
    result = await vacuum.handle_vacuum(req(action="clean_room", here=True))
    assert result.status == "SUCCESS"
    assert result.message == "Vacuuming Kitchen with Roborock Downstairs White."


@pytest.mark.asyncio
async def test_clean_room_here_satellite_fallback(hub, monkeypatch):
    states = [VAC_STATE]
    monkeypatch.setattr(vacuum.ha_client, "get_states", AsyncMock(return_value=states))
    idx = FakeIndex(
        areas={"kitchen": {"area_id": "kitchen", "name": "Kitchen", "aliases": []}},
        area_of_map={"assist_satellite.kitchen": "kitchen"},
    )
    monkeypatch.setattr(
        vacuum.capability_index, "routing_index", AsyncMock(return_value=idx)
    )
    result = await vacuum.handle_vacuum(
        VacuumRequest(user_context=CTX.model_copy(update={"voice_satellite": "assist_satellite.kitchen"}),
                      action="clean_room", here=True)
    )
    assert result.status == "SUCCESS"
    assert result.message == "Vacuuming Kitchen with Roborock Downstairs White."


@pytest.mark.asyncio
async def test_clean_room_here_unresolved_asks(hub):
    result = await vacuum.handle_vacuum(req(action="clean_room", here=True))
    assert result.status == "FAILURE"
    assert "Which room" in result.message


@pytest.mark.asyncio
async def test_clean_room_exclude_occupied(hub):
    result = await vacuum.handle_vacuum(
        req(action="clean_room", exclude_occupied=True)
    )
    assert result.status == "SUCCESS"
    assert result.message == "Vacuuming empty rooms with Roborock Downstairs White."
    payload = next(d for name, d in hub.call["calls"] if name == "vacuum.clean_area")
    assert payload["area_ids"] == []
    assert payload["exclude_occupied"] is True


@pytest.mark.asyncio
async def test_clean_room_unmapped_room_1_guidance(hub, monkeypatch):
    monkeypatch.setattr(vacuum.ha_client, "hub_get_json", AsyncMock(return_value=UNMAPPED_VIEW))
    result = await vacuum.handle_vacuum(req(action="clean_room", rooms=["kitchen"]))
    assert result.status == "FAILURE"
    assert "Room detection" in result.message
    assert "Bluetooth" in result.message
    assert "kitchen" in result.message.lower()


# ---- selection / errors -----------------------------------------------------


@pytest.mark.asyncio
async def test_vacuum_name_match(hub):
    result = await vacuum.handle_vacuum(
        req(action="status", vacuum_name="Roborock Downstairs White")
    )
    assert result.status == "SUCCESS"


@pytest.mark.asyncio
async def test_unknown_vacuum_refusal(hub):
    result = await vacuum.handle_vacuum(req(action="status", vacuum_name="No Such Vac"))
    assert result.status == "FAILURE"
    assert "couldn't find a vacuum" in result.message.lower()


@pytest.mark.asyncio
async def test_no_vacuums_refusal(monkeypatch):
    monkeypatch.setattr(vacuum.ha_client, "get_states", AsyncMock(return_value=[]))
    result = await vacuum.handle_vacuum(req(action="status"))
    assert result.status == "FAILURE"
    assert "don't see any vacuum" in result.message.lower()


# ---- orchestrator voice fast-path ------------------------------------------


@pytest.mark.parametrize(
    "query, expected",
    [
        ("vacuum the kitchen", {"action": "clean_room", "rooms": ["kitchen"], "here": False, "exclude_occupied": False}),
        ("vacuum the kitchen and living room",
         {"action": "clean_room", "rooms": ["kitchen", "living room"], "here": False, "exclude_occupied": False}),
        ("send the vacuum to the kitchen", {"action": "clean_room", "rooms": ["kitchen"], "here": False,
                                           "exclude_occupied": False}),
        ("clean the office with the vacuum", {"action": "clean_room", "rooms": ["office"], "here": False,
                                              "exclude_occupied": False}),
        ("vacuum in here", {"action": "clean_room", "rooms": [], "here": True, "exclude_occupied": False}),
        ("vacuum this room", {"action": "clean_room", "rooms": [], "here": True, "exclude_occupied": False}),
        ("vacuum empty rooms", {"action": "clean_room", "rooms": [], "here": False, "exclude_occupied": True}),
        ("vacuum everywhere except occupied rooms",
         {"action": "clean_room", "rooms": [], "here": False, "exclude_occupied": True}),
        ("stop the vacuum", {"action": "stop", "rooms": [], "here": False, "exclude_occupied": False}),
        ("pause the vacuum", {"action": "pause", "rooms": [], "here": False, "exclude_occupied": False}),
        ("dock the vacuum", {"action": "dock", "rooms": [], "here": False, "exclude_occupied": False}),
        ("send the vacuum home", {"action": "dock", "rooms": [], "here": False, "exclude_occupied": False}),
        ("where is the vacuum", {"action": "status", "rooms": [], "here": False, "exclude_occupied": False}),
        ("what room is the vacuum in", {"action": "status", "rooms": [], "here": False, "exclude_occupied": False}),
    ],
)
def test_vacuum_voice_fast_path_positive(query, expected):
    got = _vacuum_voice_fast_path(query)
    assert got == expected, f"for {query!r}: {got!r} != {expected!r}"


@pytest.mark.parametrize(
    "query",
    [
        "clean the kitchen",
        "clean the office",
        "turn on the lights",
        "play music in the kitchen",
        "where is the phone",
        "",
    ],
)
def test_vacuum_voice_fast_path_negative(query):
    assert _vacuum_voice_fast_path(query) is None, f"unexpected match for {query!r}"
