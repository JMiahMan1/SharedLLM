"""Native Echo-to-Echo Drop In: hub calls, result events, mute gating and privacy."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from services.execution import capability_index, ha_client, hardware_router, room_presence
from services.execution.handlers import drop_in
from services.execution.satellite_timers import resolve_room_satellite
from services.execution.schemas import UserContext
from services.execution.schemas_drop_in import DropInRequest

HUB = "http://hub.example.test:8123"
TOKEN = "test-token"
SOURCE_SAT = "assist_satellite.kitchen_echo"
EVENT = "event.kitchen_drop_in_result"
OLD = "2026-01-01T12:00:00+00:00"
NEW = "2026-01-01T12:00:01+00:00"


def _states(*extra: dict, source_state: str = "idle", den_state: str = "idle") -> list[dict]:
    return [
        {"entity_id": "sensor.kitchen_drop_in", "state": source_state, "attributes": {"friendly_name": "Kitchen"}},
        {"entity_id": "button.kitchen_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": EVENT, "state": OLD, "attributes": {"event_type": "unknown"}},
        {"entity_id": SOURCE_SAT, "state": "idle", "attributes": {"friendly_name": "Kitchen"}},
        {"entity_id": "sensor.den_drop_in", "state": den_state, "attributes": {"friendly_name": "Den"}},
        {"entity_id": "button.den_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": "event.den_drop_in_result", "state": OLD, "attributes": {}},
        {"entity_id": "assist_satellite.den_echo", "state": "idle", "attributes": {"friendly_name": "Den"}},
        *extra,
    ]


def _result_poll(outcome: str, *, advance: bool = True):
    """The result event's ISO ``state`` fires once, then stays stale unless advanced."""
    async def get_state(_url, _token, entity_id):
        stamp = OLD if not advance or len(get_state.calls) == 0 else NEW
        get_state.calls.append(entity_id)
        return {"entity_id": entity_id, "state": stamp, "attributes": {"event_type": outcome}}

    get_state.calls = []
    return get_state


def _registry_stub():
    """``hub_get_json`` answering the hub's entity and device registries, empty until set."""
    registry = SimpleNamespace(entities=None, devices=None)

    async def get_json(_url, _token, path):
        if "entity_registry" in path:
            return registry.entities
        if "device_registry" in path:
            return registry.devices
        return None

    get_json.registry = registry
    return get_json


@pytest.fixture
def hub(monkeypatch):
    """A kitchen Echo asking for the den, with a quiet hub and a fresh identity check."""
    states = _states()
    registries = _registry_stub()
    monkeypatch.setattr(hardware_router, "hub_pair", lambda ctx: (HUB, TOKEN))
    monkeypatch.setattr(ha_client, "get_states", AsyncMock(return_value=states))
    monkeypatch.setattr(capability_index, "routing_index", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_client, "call_service", AsyncMock(return_value={"ok": True}))
    monkeypatch.setattr(ha_client, "get_state", AsyncMock(return_value=None))
    monkeypatch.setattr(ha_client, "hub_get_json", registries)  # no registry answer: slugs only
    monkeypatch.setattr(drop_in, "_identity_json", AsyncMock(return_value=None))  # and no Identity
    monkeypatch.setattr(room_presence, "may_see_room", AsyncMock(return_value=True))
    monkeypatch.setattr(room_presence, "resolve_room_target", AsyncMock(
        return_value=room_presence.RoomPresence("known", "alex", room="Den", area_id="den")))
    monkeypatch.setattr(drop_in, "DROP_IN_WAIT_S", 0.09)
    monkeypatch.setattr(drop_in, "DROP_IN_POLL_S", 0.005)
    return SimpleNamespace(states=states, listed=ha_client.get_states, call=ha_client.call_service,
                           poll=ha_client.get_state, see=room_presence.may_see_room,
                           resolve=room_presence.resolve_room_target, registry=registries.registry)


def _ctx(satellite: str | None = SOURCE_SAT, user: str = "sam", via: str | None = None) -> UserContext:
    return UserContext(user=user, ha_url=HUB, ha_token=TOKEN, voice_satellite=satellite, via=via)


def _req(action: str = "start", **kwargs) -> DropInRequest:
    return DropInRequest(action=action, **kwargs)


def test_timestamp_reads_the_event_state_and_compares_aware_and_naive_stamps():
    before = drop_in._timestamp({"state": OLD})
    assert before == datetime(2026, 1, 1, 12, tzinfo=UTC)
    assert drop_in._timestamp({"state": "2026-01-01T12:00:00Z"}) == before
    assert drop_in._timestamp({"state": "2026-01-01T12:00:00"}) == before
    assert drop_in._timestamp({"last_updated": NEW, "state": OLD}) == datetime(2026, 1, 1, 12, 0, 1, tzinfo=UTC)
    assert drop_in._timestamp({}) is None and drop_in._timestamp(None) is None
    assert drop_in._advanced({"state": OLD}, before) is False  # the same stale event is not new
    assert drop_in._advanced({"state": NEW}, before) is True
    assert drop_in._advanced({"state": "2026-01-01T12:00:01"}, before) is True
    assert drop_in._advanced({"state": NEW}, None) is True
    assert drop_in._advanced({}, None) is False  # never mistake no timestamp for a new event
    assert drop_in._advanced({}, before) is False


@pytest.mark.parametrize(("outcome", "message"), [
    ("connected", "Dropping in on Den."),
    ("ringing", "Ringing Den."),
])
async def test_start_calls_the_source_and_waits_for_the_result_event(hub, outcome, message):
    hub.poll.side_effect = _result_poll(outcome)

    result = await drop_in.handle_drop_in(_req(target_room="den"), _ctx())

    assert (result.status, result.message) == ("SUCCESS", message)
    assert result.detail == {"event": outcome, "target": "den", "source": "kitchen"}
    hub.call.assert_awaited_once_with(HUB, TOKEN, "esphome", "kitchen_drop_in", service_data={"target": "den"})
    assert hub.poll.await_count >= 2
    assert all(call.args == (HUB, TOKEN, EVENT) for call in hub.poll.await_args_list)


@pytest.mark.parametrize(("outcome", "message"), [
    ("do_not_disturb", "Den is in Do Not Disturb."),
    ("busy", "Den is already on another call."),
    ("microphones_off", "Den has its microphones muted."),
    ("drop_in_off", "Drop In is turned off on Den."),
    ("no_answer", "Den did not answer."),
    ("declined", "Den did not answer."),
])
async def test_start_speaks_a_hub_result_that_refused_the_call(hub, outcome, message):
    hub.poll.side_effect = _result_poll(outcome)

    result = await drop_in.handle_drop_in(_req(target_room="den"), _ctx())

    assert (result.status, result.message) == ("FAILURE", message)
    assert result.detail["event"] == outcome
    assert result.detail["target"] == "den"


async def test_a_stale_result_event_is_not_accepted_as_the_answer(hub):
    hub.poll.side_effect = _result_poll("no_answer", advance=False)

    result = await drop_in.handle_drop_in(_req(target_room="den"), _ctx())

    assert result.status == "FAILURE" and result.message == "Den did not answer."
    assert result.detail["timed_out"] is True
    assert hub.poll.await_count >= 2


@pytest.mark.parametrize(("extra", "message"), [
    ([{"entity_id": "switch.den_do_not_disturb", "state": "on"}], "Den is in Do Not Disturb."),
    ([{"entity_id": "sensor.den_drop_in", "state": "connected"}], "Den is already on another call."),
    ([{"entity_id": "sensor.den_drop_in", "state": "off"}], "Drop In is turned off on Den."),
])
async def test_start_checks_the_destination_before_calling_the_hub(hub, extra, message):
    hub.listed.return_value = _states(*extra)

    result = await drop_in.handle_drop_in(_req(target_room="den"), _ctx())

    assert result.status == "FAILURE" and result.message == message
    hub.call.assert_not_awaited()


@pytest.mark.parametrize("node", ["kitchen", "den"])
@pytest.mark.parametrize(("entity", "power", "muted"), [
    ("microphone", "on", False),  # mic enabled is not muted
    ("mute", "on", True),
    ("microphone", "off", True),
    ("microphones_off", "on", True),
    ("mic_mute", "on", True),
])
def test_discover_reads_mute_and_microphone_switches_by_their_power(node, entity, power, muted):
    nodes = drop_in._discover(_states({"entity_id": f"switch.{node}_{entity}", "state": power}))
    assert nodes[node].muted is muted


@pytest.mark.parametrize(("entity", "power", "blocked"), [
    ("microphone", "on", False),
    ("mute", "on", True),
    ("microphone", "off", True),
])
async def test_a_live_microphone_switch_does_not_block_a_start(hub, entity, power, blocked):
    hub.listed.return_value = _states({"entity_id": f"switch.den_{entity}", "state": power})
    hub.poll.side_effect = _result_poll("connected")

    result = await drop_in.handle_drop_in(_req(target_room="den"), _ctx())

    if blocked:
        assert result.status == "FAILURE" and result.message == "Den has its microphones muted."
        hub.call.assert_not_awaited()
    else:
        assert result.status == "SUCCESS"
        hub.call.assert_awaited_once()


async def test_calling_your_own_room_is_refused(hub):
    result = await drop_in.handle_drop_in(_req(target_room="kitchen"), _ctx())

    assert result.status == "FAILURE" and result.message == "You are already in the Kitchen."
    hub.call.assert_not_awaited()


_PERSON_TARGETS = [
    ("target_user_id", "alex"),
    ("target_room", "room_of:alex"),
]


@pytest.mark.parametrize(("field", "value"), _PERSON_TARGETS)
async def test_an_allowed_viewer_can_drop_in_on_the_persons_room(hub, field, value):
    hub.poll.side_effect = _result_poll("connected")

    result = await drop_in.handle_drop_in(_req(**{field: value}), _ctx())

    assert result.status == "SUCCESS"
    hub.see.assert_awaited_once_with("sam", "alex")
    hub.resolve.assert_awaited_once_with("alex", HUB, TOKEN)
    hub.call.assert_awaited_once_with(HUB, TOKEN, "esphome", "kitchen_drop_in", service_data={"target": "den"})


@pytest.mark.parametrize(("field", "value"), _PERSON_TARGETS)
async def test_a_disallowed_viewer_is_refused_before_room_resolution(hub, field, value):
    hub.see.return_value = False
    hub.resolve.side_effect = AssertionError("presence lookup must not run before permission is checked")

    result = await drop_in.handle_drop_in(_req(**{field: value}), _ctx())

    assert result.status == "FAILURE" and result.message == "I can't share where alex is."
    assert "den" not in result.message.lower()  # never reveal the private room
    hub.resolve.assert_not_awaited()
    hub.call.assert_not_awaited()


async def test_a_person_whose_room_cannot_be_resolved_fails_loudly(hub):
    hub.resolve.side_effect = room_presence.RoomTargetError("room detection says alex is not home")

    result = await drop_in.handle_drop_in(_req(target_user_id="alex"), _ctx())

    assert result.status == "FAILURE" and "not home" in result.message
    hub.call.assert_not_awaited()


# --- renamed Echo hardware vs entity slugs (the live "Jarvis Show" bug) ------
#
# Renaming an Echo in the hub renames its entities, not its ESPHome node: the
# Drop In action stays esphome.<hardware_node>_drop_in and the peer's hassmic
# only answers to its hardware node name. The registries say which is which.

_SHOW = "a3cdfe822b2e418aa6cadbcfe4dc2e4c"  # Jarvis Show's live device id
_DOT = "b47d2f0a91c64d7f8e2a1100c0ffee00"  # Office Jarvis Echo's


def _renamed_states() -> list[dict]:
    return [
        {"entity_id": "sensor.jarvis_show_drop_in", "state": "idle", "attributes": {"friendly_name": "Jarvis Show"}},
        {"entity_id": "button.jarvis_show_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": "event.jarvis_show_drop_in_result", "state": OLD, "attributes": {"event_type": "unknown"}},
        {"entity_id": "assist_satellite.jarvis_show", "state": "idle", "attributes": {"friendly_name": "Jarvis Show"}},
        {"entity_id": "sensor.office_jarvis_echo_drop_in", "state": "idle", "attributes": {}},
        {"entity_id": "button.office_jarvis_echo_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": "event.office_jarvis_echo_drop_in_result", "state": OLD, "attributes": {}},
        {"entity_id": "assist_satellite.office_jarvis_echo", "state": "idle", "attributes": {}},
    ]


def _renamed_registries() -> tuple[list[dict], list[dict]]:
    entities = [
        {"entity_id": "assist_satellite.jarvis_show", "device_id": _SHOW, "area_id": "kitchen"},
        {"entity_id": "sensor.jarvis_show_drop_in", "device_id": _SHOW, "area_id": "kitchen"},
        {"entity_id": "button.jarvis_show_end_drop_in", "device_id": _SHOW, "area_id": "kitchen"},
        {"entity_id": "event.jarvis_show_drop_in_result", "device_id": _SHOW, "area_id": "kitchen"},
        {"entity_id": "assist_satellite.office_jarvis_echo", "device_id": _DOT, "area_id": "office"},
        {"entity_id": "sensor.office_jarvis_echo_drop_in", "device_id": _DOT, "area_id": "office"},
        {"entity_id": "button.office_jarvis_echo_end_drop_in", "device_id": _DOT, "area_id": "office"},
        {"entity_id": "event.office_jarvis_echo_drop_in_result", "device_id": _DOT, "area_id": "office"},
    ]
    devices = [
        {"id": _SHOW, "name": "Echo Show 8 624568", "name_by_user": "Jarvis Show",
         "configuration_url": "http://echo-show-8-624568.local/", "area_id": "kitchen"},
        {"id": _DOT, "name": "Echo Dot 3 1A5CBA", "name_by_user": "Office Jarvis Echo",
         "configuration_url": "http://echo-dot-3-1a5cba.local/", "area_id": "office"},
    ]
    return entities, devices


async def test_a_renamed_echo_calls_its_hardware_action_and_the_peers_real_node(hub):
    hub.listed.return_value = _renamed_states()
    hub.registry.entities, hub.registry.devices = _renamed_registries()
    hub.poll.side_effect = _result_poll("connected")

    result = await drop_in.handle_drop_in(
        _req(target_device="Office Jarvis Echo"), _ctx(satellite="assist_satellite.jarvis_show")
    )

    assert result.status == "SUCCESS" and result.message == "Dropping in on Office Jarvis Echo."
    hub.call.assert_awaited_once_with(
        HUB, TOKEN, "esphome", "echo_show_8_624568_drop_in", service_data={"target": "echo-dot-3-1a5cba"}
    )
    assert all(call.args == (HUB, TOKEN, "event.jarvis_show_drop_in_result")
               for call in hub.poll.await_args_list)
    assert result.detail["target"] == "office_jarvis_echo"  # the entity slug stays the detail's name
    assert result.detail["peer_node"] == "echo-dot-3-1a5cba"
    assert result.detail["service_node"] == "echo_show_8_624568"


def test_link_hardware_links_the_registry_satellite_room_and_hardware():
    node = drop_in.DropInNode(node="jarvis_show", sensor="sensor.jarvis_show_drop_in")
    states = [{"entity_id": "assist_satellite.jarvis_show", "state": "idle", "attributes": {}}]
    drop_in._link_hardware(
        {"jarvis_show": node}, states,
        [{"entity_id": "sensor.jarvis_show_drop_in", "device_id": _SHOW, "area_id": "kitchen"},
         {"entity_id": "assist_satellite.jarvis_show", "device_id": _SHOW},
         {"entity_id": "assist_satellite.jarvis_show_stale", "device_id": _SHOW}],  # an imported copy
        [{"id": _SHOW, "name": "Echo Show 8 624568", "name_by_user": "Jarvis Show",
          "configuration_url": "http://echo-show-8-624568.local/", "area_id": "kitchen"}],
    )
    assert node.device_id == _SHOW
    assert node.satellite == "assist_satellite.jarvis_show"  # the live one, not the stale copy
    assert node.area_id == "kitchen"
    assert (node.service_node, node.peer_node) == ("echo_show_8_624568", "echo-show-8-624568")


def test_link_hardware_without_a_configuration_url_slugs_the_device_name():
    node = drop_in.DropInNode(node="office_jarvis_echo", sensor="sensor.office_jarvis_echo_drop_in")
    drop_in._link_hardware(
        {"office_jarvis_echo": node}, [],
        [{"entity_id": "sensor.office_jarvis_echo_drop_in", "device_id": _DOT}],
        [{"id": _DOT, "name": "Echo Dot 3 1A5CBA", "area_id": "office"}],
    )
    assert (node.service_node, node.peer_node) == ("echo_dot_3_1a5cba", "echo-dot-3-1a5cba")
    assert node.area_id == "office"  # the device's room when the entity names none
    assert node.satellite is None  # no satellite entity on the device: nothing to claim


def test_a_hardware_node_ignores_an_ip_address():
    device = {"configuration_url": "http://192.168.1.50:8123/", "name": "Echo Dot 3 1A5CBA"}
    assert drop_in._hardware_node(device) == "echo-dot-3-1a5cba"
    assert drop_in._hardware_node({"name": "Küchen Echo"}) == "kuechen-echo"


# --- the household's shared voice satellite ---------------------------------

async def test_the_households_voice_satellite_can_drop_in_on_a_family_member(hub):
    hub.see.return_value = False  # identity cannot answer for the shared account: irrelevant here
    hub.poll.side_effect = _result_poll("connected")

    result = await drop_in.handle_drop_in(_req(target_user_id="alex"), _ctx(user="household", via="assistant"))

    assert result.status == "SUCCESS"
    hub.see.assert_not_awaited()
    hub.call.assert_awaited_once_with(HUB, TOKEN, "esphome", "kitchen_drop_in", service_data={"target": "den"})


@pytest.mark.parametrize("ctx", [
    _ctx(user="household"),  # the shared account away from the assistant: the old rule holds
    _ctx(user="guest", via="assistant"),  # an assistant caller who is not the household too
])
async def test_anyone_but_the_households_voice_still_needs_permission(hub, ctx):
    hub.see.return_value = False

    result = await drop_in.handle_drop_in(_req(target_user_id="alex"), ctx)

    assert result.status == "FAILURE" and result.message == "I can't share where alex is."
    hub.see.assert_awaited_once_with(ctx.user, "alex")
    hub.call.assert_not_awaited()


# --- a person's own Echo when room presence cannot answer --------------------

def _office_echo_states() -> list[dict]:
    return _states(
        {"entity_id": "sensor.office_echo_drop_in", "state": "idle", "attributes": {}},
        {"entity_id": "button.office_echo_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": "event.office_echo_drop_in_result", "state": OLD, "attributes": {}},
        {"entity_id": "assist_satellite.office_echo", "state": "idle", "attributes": {}},
    )


async def test_a_person_with_no_room_drops_in_on_their_assigned_echo(hub, monkeypatch):
    hub.resolve.side_effect = room_presence.RoomTargetError("room detection says alex is not home")
    hub.poll.side_effect = _result_poll("connected")
    hub.listed.return_value = _office_echo_states()

    async def identity(path, params=None):
        if "user-device-assignments" in path:
            return {"device_ids": ["assist_satellite.office_echo"]}
        return None

    monkeypatch.setattr(drop_in, "_identity_json", identity)

    result = await drop_in.handle_drop_in(_req(target_user_id="alex"), _ctx())

    assert result.status == "SUCCESS"
    hub.call.assert_awaited_once_with(HUB, TOKEN, "esphome", "kitchen_drop_in",
                                      service_data={"target": "office_echo"})


async def test_a_person_in_a_room_without_an_echo_falls_back_to_their_own(hub, monkeypatch):
    hub.resolve.return_value = room_presence.RoomPresence("known", "alex", room="Garage", area_id="garage")
    hub.poll.side_effect = _result_poll("connected")
    hub.listed.return_value = _office_echo_states()

    async def identity(path, params=None):
        if "user-device-assignments" in path:
            return {"device_ids": ["assist_satellite.office_echo"]}
        return None

    monkeypatch.setattr(drop_in, "_identity_json", identity)

    result = await drop_in.handle_drop_in(_req(target_user_id="alex"), _ctx())

    assert result.status == "SUCCESS"
    hub.call.assert_awaited_once_with(HUB, TOKEN, "esphome", "kitchen_drop_in",
                                      service_data={"target": "office_echo"})


async def test_a_misheard_name_finds_the_person_and_the_echo_named_for_them(hub, monkeypatch):
    hub.resolve.side_effect = room_presence.RoomTargetError("room detection says michele is not home")
    hub.poll.side_effect = _result_poll("connected")
    hub.listed.return_value = _states(
        {"entity_id": "sensor.office_echo_drop_in", "state": "idle", "attributes": {}},
        {"entity_id": "button.office_echo_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": "event.office_echo_drop_in_result", "state": OLD, "attributes": {}},
        {"entity_id": "assist_satellite.office_echo", "state": "idle",
         "attributes": {"friendly_name": "Michele's Office"}},
    )

    async def identity(path, params=None):
        if "name-roster" in path:
            return [{"username": "michele", "display_name": "Michele Sommers"}]
        return None

    monkeypatch.setattr(drop_in, "_identity_json", identity)

    result = await drop_in.handle_drop_in(_req(target_user_id="Michelle"), _ctx())

    assert result.status == "SUCCESS"
    hub.resolve.assert_awaited_once_with("michele", HUB, TOKEN)  # the roster's spelling, not the speech
    hub.see.assert_awaited_once_with("sam", "michele")
    hub.call.assert_awaited_once_with(HUB, TOKEN, "esphome", "kitchen_drop_in",
                                      service_data={"target": "office_echo"})


async def test_a_person_with_no_echo_of_their_own_fails_with_the_presence_reason(hub):
    hub.resolve.side_effect = room_presence.RoomTargetError("room detection says alex is not home")

    result = await drop_in.handle_drop_in(_req(target_user_id="alex"), _ctx())

    assert result.status == "FAILURE" and "not home" in result.message
    hub.call.assert_not_awaited()


@pytest.mark.parametrize(("pair", "message"), [
    ((None, TOKEN), hardware_router.NO_HUB_MESSAGE),
    ((HUB, None), "The home hub token is not configured for this user."),
])
async def test_missing_hub_settings_fail_fast(monkeypatch, pair, message):
    monkeypatch.setattr(hardware_router, "hub_pair", lambda ctx: pair)

    result = await drop_in.handle_drop_in(_req(target_room="den"), _ctx())

    assert result.status == "FAILURE" and result.message == message


async def test_end_presses_the_active_nodes_button(hub):
    hub.listed.return_value = _states(source_state="connected")

    result = await drop_in.handle_drop_in(_req(action="end"), _ctx())

    assert (result.status, result.message) == ("SUCCESS", "Drop In ended.")
    assert result.detail == {"node": "kitchen"}
    hub.call.assert_awaited_once_with(HUB, TOKEN, "button", "press", entity_id="button.kitchen_end_drop_in")


async def test_end_uses_the_only_active_call_without_a_voice_satellite(hub):
    hub.listed.return_value = _states(den_state="ringing")

    result = await drop_in.handle_drop_in(_req(action="end"), _ctx(satellite=None))

    assert result.status == "SUCCESS" and result.detail == {"node": "den"}
    hub.call.assert_awaited_once_with(HUB, TOKEN, "button", "press", entity_id="button.den_end_drop_in")


async def test_end_without_an_active_call_fails_clearly(hub):
    result = await drop_in.handle_drop_in(_req(action="end"), _ctx())

    assert result.status == "FAILURE" and result.message == "No Drop-In is active."
    hub.call.assert_not_awaited()


async def test_status_is_idle_then_summarises_an_active_call(hub):
    idle = await drop_in.handle_drop_in(_req(action="status"), _ctx())
    assert idle.message == "No Drop-In calls are active." and idle.detail == {"calls": []}

    hub.listed.return_value = _states(
        {"entity_id": "sensor.den_drop_in_with", "state": "kitchen"}, den_state="connected"
    )
    active = await drop_in.handle_drop_in(_req(action="status"), _ctx())

    assert active.message == "Drop In active: Den is connected with Kitchen."
    assert active.detail == {"calls": [{"node": "den", "label": "Den", "state": "connected", "with": "kitchen"}]}
    hub.call.assert_not_awaited()


def test_room_satellite_uses_states_without_a_fallback_for_a_named_room():
    kitchen = {"entity_id": "assist_satellite.kitchen_echo", "attributes": {"friendly_name": "Kitchen"}}
    den = {"entity_id": "assist_satellite.den_echo", "attributes": {"friendly_name": "Den"}}

    assert resolve_room_satellite([kitchen, den], "den") == "assist_satellite.den_echo"
    assert resolve_room_satellite([kitchen, den], "The Den") == "assist_satellite.den_echo"
    assert resolve_room_satellite([kitchen], "den", "assist_satellite.kitchen_echo") is None
    assert resolve_room_satellite([], "", "assist_satellite.kitchen_echo") == "assist_satellite.kitchen_echo"
    assert resolve_room_satellite([], "", "light.den") is None


class _FakeIndex:
    def __init__(self, satellites: list[str]):
        self.satellites = satellites

    def require_area(self, room: str) -> str:
        if room.lower() != "den":
            raise capability_index.UnknownAreaError(f"There is no area {room!r} on the hub")
        return "den"

    def in_area(self, area_id: str, *, domain: str | None = None) -> list[str]:
        return list(self.satellites) if domain == "assist_satellite" and area_id == "den" else []


def test_room_satellite_through_the_index_never_falls_back_to_another_room():
    idx = _FakeIndex(["assist_satellite.den_echo"])
    assert resolve_room_satellite([], "den", "assist_satellite.kitchen_echo", idx) == "assist_satellite.den_echo"
    empty = _FakeIndex([])
    assert resolve_room_satellite([], "den", "assist_satellite.kitchen_echo", empty) is None
    assert resolve_room_satellite([], "", "assist_satellite.kitchen_echo", empty) == "assist_satellite.kitchen_echo"


@pytest.mark.parametrize(
    ("action_in", "action_out"),
    [
        ("hang_up", "end"),
        ("hangup", "end"),
        ("hang up", "end"),
        ("stop", "end"),
        ("end_call", "end"),
        ("leave", "end"),
        ("begin", "start"),
        ("call", "start"),
        ("drop_in", "start"),
        ("start_call", "start"),
        ("list", "status"),
        ("active", "status"),
    ],
)
def test_action_alias_mapping(action_in: str, action_out: str):
    req = DropInRequest(action=action_in)
    assert req.action == action_out


def test_unknown_action_still_raises():
    with pytest.raises(ValidationError):
        DropInRequest(action="jump")


# --- Jarvis kiosk satellite Drop In targets -----------------------------------

_KIOSK = "c9f1a6b2d3e4f5a6b7c8d9e0f1a2b3c4"  # a Jarvis kiosk's live device id


def _kiosk_states() -> list[dict]:
    return [
        {"entity_id": "sensor.jarvis_show_drop_in", "state": "idle",
         "attributes": {"friendly_name": "Jarvis Show"}},
        {"entity_id": "button.jarvis_show_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": "event.jarvis_show_drop_in_result", "state": OLD, "attributes": {"event_type": "unknown"}},
        {"entity_id": "assist_satellite.jarvis_show", "state": "idle",
         "attributes": {"friendly_name": "Jarvis Show"}},
        {"entity_id": "sensor.den_drop_in", "state": "idle", "attributes": {"friendly_name": "Den"}},
        {"entity_id": "button.den_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": "event.den_drop_in_result", "state": OLD, "attributes": {}},
        {"entity_id": "assist_satellite.den_echo", "state": "idle",
         "attributes": {"friendly_name": "Den"}},
    ]


def _kiosk_registries() -> tuple[list[dict], list[dict]]:
    entities = [
        {"entity_id": "assist_satellite.jarvis_show", "device_id": _KIOSK, "area_id": "kitchen"},
        {"entity_id": "sensor.jarvis_show_drop_in", "device_id": _KIOSK, "area_id": "kitchen"},
        {"entity_id": "button.jarvis_show_end_drop_in", "device_id": _KIOSK, "area_id": "kitchen"},
        {"entity_id": "event.jarvis_show_drop_in_result", "device_id": _KIOSK, "area_id": "kitchen"},
        {"entity_id": "assist_satellite.den_echo", "device_id": _DOT, "area_id": "den"},
        {"entity_id": "sensor.den_drop_in", "device_id": _DOT, "area_id": "den"},
        {"entity_id": "button.den_end_drop_in", "device_id": _DOT, "area_id": "den"},
        {"entity_id": "event.den_drop_in_result", "device_id": _DOT, "area_id": "den"},
    ]
    devices = [
        {"id": _KIOSK, "name": "Jarvis Show", "manufacturer": "Jarvis",
         "model": "Jarvis Android Kiosk",
         "identifiers": [["jarvis_kiosk", "jarvis-show"]], "area_id": "kitchen"},
        {"id": _DOT, "name": "Echo Den 1234", "name_by_user": "Den",
         "configuration_url": "http://echo-den-1234.local/", "area_id": "den"},
    ]
    return entities, devices


async def test_a_kiosk_source_routes_through_jarvis_kiosk_service(hub):
    hub.listed.return_value = _kiosk_states()
    hub.registry.entities, hub.registry.devices = _kiosk_registries()
    hub.poll.side_effect = _result_poll("connected")

    result = await drop_in.handle_drop_in(
        _req(target_room="den"), _ctx(satellite="assist_satellite.jarvis_show")
    )

    assert result.status == "SUCCESS" and result.message == "Dropping in on Den."
    hub.call.assert_awaited_once_with(
        HUB, TOKEN, "jarvis_kiosk", "drop_in",
        service_data={"source": "jarvis-show", "target": "echo-den-1234",
                      "target_kind": "echo"},
    )
    assert result.detail["target"] == "den"


def test_link_hardware_marks_a_jarvis_kiosk():
    node = drop_in.DropInNode(node="jarvis_show", sensor="sensor.jarvis_show_drop_in")
    states = [{"entity_id": "assist_satellite.jarvis_show", "state": "idle", "attributes": {}}]
    drop_in._link_hardware(
        {"jarvis_show": node}, states,
        [{"entity_id": "sensor.jarvis_show_drop_in", "device_id": _KIOSK, "area_id": "kitchen"},
         {"entity_id": "assist_satellite.jarvis_show", "device_id": _KIOSK}],
        [{"id": _KIOSK, "name": "Jarvis Show", "manufacturer": "Jarvis",
          "model": "Jarvis Android Kiosk",
          "identifiers": [["jarvis_kiosk", "jarvis-show"]], "area_id": "kitchen"}],
    )
    assert node.device_id == _KIOSK
    assert node.is_kiosk is True


def test_link_hardware_marks_a_jarvis_kiosk_by_model_only():
    node = drop_in.DropInNode(node="jarvis_show", sensor="sensor.jarvis_show_drop_in")
    states = [{"entity_id": "assist_satellite.jarvis_show", "state": "idle", "attributes": {}}]
    drop_in._link_hardware(
        {"jarvis_show": node}, states,
        [{"entity_id": "sensor.jarvis_show_drop_in", "device_id": _KIOSK}],
        [{"id": _KIOSK, "name": "Jarvis Show", "model": "Jarvis Android Kiosk", "area_id": "kitchen"}],
    )
    assert node.is_kiosk is True


def test_link_hardware_does_not_mark_an_esphome_echo_as_kiosk():
    node = drop_in.DropInNode(node="echo_show", sensor="sensor.echo_show_drop_in")
    states = [{"entity_id": "assist_satellite.echo_show", "state": "idle", "attributes": {}}]
    drop_in._link_hardware(
        {"echo_show": node}, states,
        [{"entity_id": "sensor.echo_show_drop_in", "device_id": _SHOW}],
        [{"id": _SHOW, "name": "Echo Show 8 624568", "name_by_user": "Jarvis Show",
          "configuration_url": "http://echo-show-8-624568.local/", "area_id": "kitchen"}],
    )
    assert node.device_id == _SHOW
    assert node.is_kiosk is False



# --- a possessive room name, said the way people say it ------------------------
#
# The hub's area is "Boy's Room" (id boy_s_room) but it is asked for as
# "boys room". The index must resolve it, and the Echo in it must be found even
# when its entities carry no area_id of their own (the device registry does).

_BOY_ROOM_ECHO = "boys_room_echo"
_BOY_ROOM_DEVICE = "c0ffee00c0ffee00c0ffee00c0ffee00"
_BOY_ROOM_AREAS = [
    {"area_id": "boy_s_room", "name": "Boy's Room", "aliases": []},
    {"area_id": "den", "name": "Den", "aliases": []},
    {"area_id": "kitchen", "name": "Kitchen", "aliases": []},
]


def _boy_room_states() -> list[dict]:
    return _states(
        {"entity_id": f"sensor.{_BOY_ROOM_ECHO}_drop_in", "state": "idle", "attributes": {}},
        {"entity_id": f"button.{_BOY_ROOM_ECHO}_end_drop_in", "state": "unknown", "attributes": {}},
        {"entity_id": f"event.{_BOY_ROOM_ECHO}_drop_in_result", "state": OLD, "attributes": {}},
        {"entity_id": f"assist_satellite.{_BOY_ROOM_ECHO}", "state": "idle", "attributes": {}},
    )


def _boy_room_index() -> capability_index.CapabilityIndex:
    return capability_index.CapabilityIndex(
        [
            {"entity_id": "sensor.kitchen_drop_in", "domain": "sensor", "area_id": "kitchen"},
            {"entity_id": "sensor.den_drop_in", "domain": "sensor", "area_id": "den"},
        ],
        areas=_BOY_ROOM_AREAS,
    )


async def test_boys_room_selects_the_echo_whose_device_is_in_that_area(hub, monkeypatch):
    """Entity area_id null: the device registry's area still says where the Echo is."""
    hub.listed.return_value = _boy_room_states()
    hub.registry.entities, hub.registry.devices = (
        [{"entity_id": f"sensor.{_BOY_ROOM_ECHO}_drop_in", "device_id": _BOY_ROOM_DEVICE},
         {"entity_id": f"assist_satellite.{_BOY_ROOM_ECHO}", "device_id": _BOY_ROOM_DEVICE}],
        [{"id": _BOY_ROOM_DEVICE, "name": "Echo Dot 4 ABC123",
          "configuration_url": "http://echo-dot-4-abc123.local/", "area_id": "boy_s_room"}],
    )
    hub.poll.side_effect = _result_poll("connected")
    idx = _boy_room_index()
    monkeypatch.setattr(capability_index, "routing_index", AsyncMock(return_value=idx))

    result = await drop_in.handle_drop_in(_req(target_room="boys room"), _ctx())

    assert result.status == "SUCCESS", result.message
    hub.call.assert_awaited_once_with(
        HUB, TOKEN, "esphome", "kitchen_drop_in", service_data={"target": "echo-dot-4-abc123"}
    )
    assert result.detail["target"] == _BOY_ROOM_ECHO


async def test_boys_room_with_no_registries_matches_the_index_area(hub, monkeypatch):
    """The index alone answers when the registries are empty: its sensor names the area."""
    hub.listed.return_value = _boy_room_states()
    hub.poll.side_effect = _result_poll("connected")
    idx = capability_index.CapabilityIndex(
        [{"entity_id": f"sensor.{_BOY_ROOM_ECHO}_drop_in", "domain": "sensor", "area_id": "boy_s_room"}],
        areas=_BOY_ROOM_AREAS,
    )
    monkeypatch.setattr(capability_index, "routing_index", AsyncMock(return_value=idx))

    result = await drop_in.handle_drop_in(_req(target_room="boys room"), _ctx())

    assert result.status == "SUCCESS", result.message
    hub.call.assert_awaited_once_with(
        HUB, TOKEN, "esphome", "kitchen_drop_in", service_data={"target": _BOY_ROOM_ECHO}
    )


async def test_a_room_only_the_devices_know_still_finds_its_echo(hub, monkeypatch):
    """"boys room" absent from the hub's areas: the Echo's own registry area still matches."""
    hub.listed.return_value = _boy_room_states()
    hub.registry.entities, hub.registry.devices = (
        [{"entity_id": f"sensor.{_BOY_ROOM_ECHO}_drop_in", "device_id": _BOY_ROOM_DEVICE}],
        [{"id": _BOY_ROOM_DEVICE, "name": "Echo Dot 4 ABC123", "area_id": "boy_s_room"}],
    )
    hub.poll.side_effect = _result_poll("connected")
    monkeypatch.setattr(capability_index, "routing_index",
                        AsyncMock(return_value=capability_index.CapabilityIndex([], areas=[])))

    result = await drop_in.handle_drop_in(_req(target_room="boys room"), _ctx())

    assert result.status == "SUCCESS", result.message
    # The registry names the peer Echo even without a configuration_url.
    hub.call.assert_awaited_once_with(
        HUB, TOKEN, "esphome", "kitchen_drop_in", service_data={"target": "echo-dot-4-abc123"}
    )


async def test_a_room_nobody_has_still_fails_with_the_hubs_areas(hub, monkeypatch):
    hub.listed.return_value = _boy_room_states()
    monkeypatch.setattr(capability_index, "routing_index", AsyncMock(return_value=_boy_room_index()))

    result = await drop_in.handle_drop_in(_req(target_room="garage"), _ctx())

    assert result.status == "FAILURE"
    assert result.message.startswith("Drop In not started: There is no area")
    assert "Boy's Room" in result.message
    hub.call.assert_not_awaited()
