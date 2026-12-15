"""Floor-aware vacuum execution handler tests."""
from __future__ import annotations

import pytest

from services.execution.schemas import ExecutionResult, VacuumRequest


def _req(**overrides) -> VacuumRequest:
    data = {"user_context": {"user": "jeremiah", "via": "assistant"},
            "action": "clean_room", "rooms": [], "repeat": 1}
    data.update(overrides)
    return VacuumRequest(**data)


class Captured:
    def __init__(self) -> None:
        self.call_service_calls: list[tuple[str, str, dict]] = []
        self.get_states_calls: list[tuple[str, str]] = []
        self.hub_get_calls: list[tuple[str, str, str]] = []


async def _install(monkeypatch, cap: Captured, states, rooms_view, idx=None,
                   hub_pair=("http://hub.test", "token")):
    import services.execution.handlers.vacuum as mod

    def fake_hub_pair(ctx):
        return hub_pair

    async def fake_get_json(url, token, path):
        cap.hub_get_calls.append((url, token, path))
        return rooms_view

    async def fake_get_states(url, token):
        cap.get_states_calls.append((url, token))
        return states

    async def fake_call_service(url, token, domain, service, data):
        cap.call_service_calls.append((domain, service, dict(data)))
        return {"ok": True}

    async def fake_routing_index(url, token, domain):
        return idx

    async def fake_verify(ctx, eid):
        return True

    monkeypatch.setattr(mod.hardware_router, "hub_pair", fake_hub_pair)
    monkeypatch.setattr(mod.ha_client, "hub_get_json", fake_get_json)
    monkeypatch.setattr(mod.ha_client, "get_states", fake_get_states)
    monkeypatch.setattr(mod.ha_client, "call_service", fake_call_service)
    monkeypatch.setattr(mod.capability_index, "routing_index", fake_routing_index)
    monkeypatch.setattr(mod, "verify_entity_access", fake_verify)
    return mod


_STATES = [
    {"entity_id": "vacuum.down", "state": "idle",
     "attributes": {"friendly_name": "Downstairs Vac",
                    "segments": [{"id": 3, "name": "Kitchen"}]}},
    {"entity_id": "vacuum.up", "state": "idle",
     "attributes": {"friendly_name": "Upstairs Vac",
                    "segments": [{"id": 9, "name": "Up Hall"}]}},
]

_E4_STATES = [
    {"entity_id": "vacuum.e4", "state": "idle",
     "attributes": {"friendly_name": "E4 Vac", "segments": []}},
]

_ROOMS = {
    "areas": [
        {"area_id": "kitchen", "name": "Kitchen", "floor": "downstairs"},
        {"area_id": "up_hall", "name": "Up Hall", "floor": "upstairs"},
    ],
    "vacuums": [
        {"entity_id": "vacuum.down", "name": "Downstairs Vac", "floor": "downstairs",
         "area_map": {"kitchen": 3},
         "segments": [{"id": 3, "name": "Kitchen"}]},
        {"entity_id": "vacuum.up", "name": "Upstairs Vac", "floor": "upstairs",
         "area_map": {"up_hall": 9},
         "segments": [{"id": 9, "name": "Up Hall"}]},
    ],
}

_E4_ROOMS = {
    "areas": [
        {"area_id": "kitchen", "name": "Kitchen", "floor": "downstairs"},
        {"area_id": "up_hall", "name": "Up Hall", "floor": "upstairs"},
    ],
    "vacuums": [
        {"entity_id": "vacuum.e4", "name": "E4 Vac", "floor": "upstairs",
         "area_map": {}, "segments": []},
    ],
}


@pytest.mark.asyncio
async def test_floor_name_request_routes_to_floor_vacuum(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["downstairs"]))
    assert result.status == "SUCCESS", result.message
    # Only the downstairs vacuum was started, cleaning the kitchen area.
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.down", "area_ids": ["kitchen"],
          "rooms": [], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_vacuum_upstairs_routes_to_upstairs_vacuum(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["upstairs"]))
    assert result.status == "SUCCESS", result.message
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.up", "area_ids": ["up_hall"],
          "rooms": [], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_cross_floor_hard_refusal_never_starts_vacuum(monkeypatch):
    cap = Captured()
    states_down = [s for s in _STATES if s["entity_id"] == "vacuum.down"]
    rooms_down = {"areas": _ROOMS["areas"],
                  "vacuums": [{**_ROOMS["vacuums"][0], "area_map": {"kitchen": 3, "up_hall": 9}}]}
    mod = await _install(monkeypatch, cap, states_down, rooms_down)
    result = await mod.handle_vacuum(_req(rooms=["up_hall"]))
    assert result.status == "FAILURE", result.message
    assert "downstairs" in result.message
    assert cap.call_service_calls == [], "clean_area must never be called on a cross-floor refusal"


@pytest.mark.asyncio
async def test_mixed_same_and_wrong_floor_sends_only_same_floor(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["kitchen", "up_hall"]))
    assert result.status == "SUCCESS", result.message
    assert "skipped" in result.message
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.down", "area_ids": ["kitchen"],
          "rooms": ["kitchen"], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_floor_aware_vacuum_selection_prefers_matching_floor(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    # No vacuum named; both vacuums exist, requested room is downstairs only.
    result = await mod.handle_vacuum(_req(rooms=["kitchen"]))
    assert result.status == "SUCCESS", result.message
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.down", "area_ids": ["kitchen"],
          "rooms": ["kitchen"], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_no_vacuum_on_requested_floor_fails(monkeypatch):
    cap = Captured()
    rooms_no_vac = {"areas": _ROOMS["areas"], "vacuums": []}
    mod = await _install(monkeypatch, cap, _STATES, rooms_no_vac)
    result = await mod.handle_vacuum(_req(rooms=["basement"]))
    assert result.status == "FAILURE", result.message
    assert cap.call_service_calls == []


@pytest.mark.asyncio
async def test_unknown_room_fails_without_starting(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["nowhere"]))
    assert result.status == "FAILURE", result.message
    assert cap.call_service_calls == []


@pytest.mark.asyncio
async def test_multi_word_floor_phrase_the_whole_downstairs(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["the whole downstairs"]))
    assert result.status == "SUCCESS", result.message
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.down", "area_ids": ["kitchen"],
          "rooms": [], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_multi_word_floor_phrase_entire_upstairs(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["entire upstairs"]))
    assert result.status == "SUCCESS", result.message
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.up", "area_ids": ["up_hall"],
          "rooms": [], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_multi_word_floor_phrase_first_floor(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["first floor"]))
    assert result.status == "SUCCESS", result.message
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.down", "area_ids": ["kitchen"],
          "rooms": [], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_multi_word_floor_phrase_second_floor(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["second floor"]))
    assert result.status == "SUCCESS", result.message
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.up", "area_ids": ["up_hall"],
          "rooms": [], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_multi_floor_upstairs_and_downstairs_two_vacuums(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["upstairs", "downstairs"]))
    assert result.status == "SUCCESS", result.message
    assert "Started" in result.message
    assert "Downstairs Vac" in result.message and "Upstairs Vac" in result.message
    calls = cap.call_service_calls
    # Both vacuums started, each cleaning its own floor only.
    assert ("vacuum", "clean_area",
            {"entity_id": "vacuum.up", "area_ids": ["up_hall"],
             "rooms": [], "exclude_occupied": False, "repeat": 1}) in calls
    assert ("vacuum", "clean_area",
            {"entity_id": "vacuum.down", "area_ids": ["kitchen"],
             "rooms": [], "exclude_occupied": False, "repeat": 1}) in calls
    # Never cross floors: upstairs vacuum never cleans kitchen, downstairs never cleans up_hall.
    for domain, service, data in calls:
        assert data["entity_id"] == "vacuum.up" or data["area_ids"] == ["kitchen"]


@pytest.mark.asyncio
async def test_multi_floor_upstairs_and_downstairs_one_vacuum(monkeypatch):
    cap = Captured()
    # Only the downstairs vacuum exists.
    states_down = [s for s in _STATES if s["entity_id"] == "vacuum.down"]
    rooms_down = {"areas": _ROOMS["areas"],
                  "vacuums": [v for v in _ROOMS["vacuums"] if v["entity_id"] == "vacuum.down"]}
    mod = await _install(monkeypatch, cap, states_down, rooms_down)
    result = await mod.handle_vacuum(_req(rooms=["upstairs", "downstairs"]))
    assert result.status == "SUCCESS", result.message
    assert "Downstairs Vac" in result.message
    assert "upstairs" in result.message.lower()
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.down", "area_ids": ["kitchen"],
          "rooms": [], "exclude_occupied": False, "repeat": 1}),
    ]


@pytest.mark.asyncio
async def test_optical_e4_whole_floor_falls_back_to_start(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _E4_STATES, _E4_ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["upstairs"]))
    assert result.status == "SUCCESS", result.message
    assert "Starting E4 Vac to vacuum upstairs." == result.message
    assert cap.call_service_calls == [
        ("vacuum", "start", {"entity_id": "vacuum.e4"}),
    ]


@pytest.mark.asyncio
async def test_optical_e4_whole_floor_exclude_occupied_warns(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _E4_STATES, _E4_ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["upstairs"], exclude_occupied=True))
    assert result.status == "FAILURE", result.message
    assert "E4 Vac" in result.message
    assert "room map" in result.message
    assert "vacuum upstairs" in result.message
    assert cap.call_service_calls == [], "vacuum.start must never be called with exclude_occupied on an optical vac"


@pytest.mark.asyncio
async def test_optical_e4_specific_room_helpful_explanation(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _E4_STATES, _E4_ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["master bedroom"]))
    assert result.status == "FAILURE", result.message
    assert "E4 Vac" in result.message
    assert "room-by-room cleaning" in result.message
    assert "no room map" in result.message
    assert "vacuum upstairs" in result.message
    assert cap.call_service_calls == [], "no clean_area or start for a specific room on an optical vac"


@pytest.mark.asyncio
async def test_lidar_whole_floor_exclude_occupied_passes_flag(monkeypatch):
    cap = Captured()
    mod = await _install(monkeypatch, cap, _STATES, _ROOMS)
    result = await mod.handle_vacuum(_req(rooms=["downstairs"], exclude_occupied=True))
    assert result.status == "SUCCESS", result.message
    assert cap.call_service_calls == [
        ("vacuum", "clean_area",
         {"entity_id": "vacuum.down", "area_ids": ["kitchen"],
          "rooms": [], "exclude_occupied": True, "repeat": 1}),
    ]


def test_execution_result_ok_and_fail():
    ok = ExecutionResult.ok("done.", service="vacuum")
    assert ok.status == "SUCCESS" and ok.message == "done."
    fail = ExecutionResult.fail("nope.", service="vacuum")
    assert fail.status == "FAILURE" and fail.message == "nope."
