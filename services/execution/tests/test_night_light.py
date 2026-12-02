"""Night light selection: one dimmable/built-in light, never a room fan-out."""
from __future__ import annotations

import pytest

from services.execution.handlers import night_light
from services.execution.schemas import ExecutionResult, NightLightRequest, UserContext

CTX = UserContext(user="alex", is_admin=True, ha_url="http://hub", ha_token="t")


def _req(**kwargs):
    data = {"user_context": CTX, "action": "turn_on"}
    data.update(kwargs)
    return NightLightRequest(**data)


class FakeCapabilityIndex:
    def __init__(self, entities, areas=None):
        self.by_entity = {e["entity_id"]: e for e in entities}
        self._areas = {a["area_id"]: a for a in (areas or [])}

    def __contains__(self, entity_id):
        return entity_id in self.by_entity

    def area_of(self, entity_id):
        cap = self.by_entity.get(entity_id)
        return (cap or {}).get("area_id")

    def device_of(self, entity_id):
        cap = self.by_entity.get(entity_id)
        return (cap or {}).get("device_id")

    def area_id_for(self, room):
        want = str(room or "").strip().lower().replace("_", " ")
        for aid, area in self._areas.items():
            names = [aid, area.get("name", ""), *(area.get("aliases") or [])]
            if want in {" ".join(str(n).lower().replace("_", " ").split()) for n in names}:
                return aid
        return None

    def area_in_text(self, text):
        return self.area_id_for(text)

    def area_name(self, area_id):
        area = self._areas.get(area_id)
        return area.get("name") if area else None

    def in_area(self, area_id, *abilities, any_of=(), domain=None, integration=None, available_only=False):
        del abilities, any_of, integration, available_only
        out = []
        for eid, cap in self.by_entity.items():
            if cap.get("area_id") != area_id:
                continue
            if domain and cap.get("domain") != domain:
                continue
            out.append(eid)
        return sorted(out)

    def nearby(self, entity_id, *, any_of=(), domain=None, integration=None):
        del any_of, integration
        cap = self.by_entity.get(entity_id)
        if not cap:
            return []
        dev = cap.get("device_id")
        area = cap.get("area_id")
        same_dev, same_area = [], []
        for eid, other in self.by_entity.items():
            if eid == entity_id:
                continue
            if domain and other.get("domain") != domain:
                continue
            if dev and other.get("device_id") == dev:
                same_dev.append(eid)
            elif area and other.get("area_id") == area:
                same_area.append(eid)
        return sorted(same_dev) + sorted(same_area)


@pytest.fixture
def calls(monkeypatch):
    asked: list[dict] = []

    async def fake_handle_light(req):
        asked.append(req.model_dump())
        name = req.entity_id.rsplit(".", 1)[-1].replace("_", " ").title()
        state = "off" if req.action == "turn_off" else "on"
        return ExecutionResult(status="SUCCESS", message=f"{name} is {state}.", service="light_control",
                               detail={"confirmed": True, "state": state, "name": name})

    async def fake_get_states(url, token):
        return []

    monkeypatch.setattr(night_light, "handle_light", fake_handle_light)
    monkeypatch.setattr(night_light.ha_client, "get_states", fake_get_states)
    return asked


async def test_priority1a_identity_builtin_ring_only(calls):
    devices = [{
        "entity_ids": ["assist_satellite.echo_den", "light.echo_den_led_ring"],
        "room": "den",
        "hub_area": "den",
    }]
    states = {
        "assist_satellite.echo_den": {"entity_id": "assist_satellite.echo_den", "state": "idle", "attributes": {}},
        "light.echo_den_led_ring": {"entity_id": "light.echo_den_led_ring", "state": "off", "attributes": {"brightness": 10, "supported_color_modes": ["brightness"]}},
        "light.den_lamp": {"entity_id": "light.den_lamp", "state": "off", "attributes": {"brightness": 50, "supported_color_modes": ["brightness"]}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "assist_satellite.echo_den", "domain": "assist_satellite", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.echo_den_led_ring", "domain": "light", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.den_lamp", "domain": "light", "device_id": "dev_lamp", "area_id": "den"},
    ], areas=[{"area_id": "den", "name": "Den"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t", voice_satellite="assist_satellite.echo_den"))
    res = await night_light.handle_night_light(req, identity_devices=devices, capability_index=idx)
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.echo_den_led_ring"
    assert calls[0]["brightness_pct"] == 10
    assert res.detail["selection_tier"] == "device_builtin"


async def test_priority1b_capability_index_builtin_light(calls):
    states = {
        "assist_satellite.kitchen_sat": {"entity_id": "assist_satellite.kitchen_sat", "state": "idle", "attributes": {}},
        "light.kitchen_sat_ring": {"entity_id": "light.kitchen_sat_ring", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 5}},
        "light.kitchen_ceiling": {"entity_id": "light.kitchen_ceiling", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 200}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "assist_satellite.kitchen_sat", "domain": "assist_satellite", "device_id": "dev_sat", "area_id": "kitchen"},
        {"entity_id": "light.kitchen_sat_ring", "domain": "light", "device_id": "dev_sat", "area_id": "kitchen"},
        {"entity_id": "light.kitchen_ceiling", "domain": "light", "device_id": "dev_other", "area_id": "kitchen"},
    ], areas=[{"area_id": "kitchen", "name": "Kitchen"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t", voice_satellite="assist_satellite.kitchen_sat"))
    res = await night_light.handle_night_light(req, identity_devices=[], capability_index=idx)
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.kitchen_sat_ring"
    assert res.detail["selection_tier"] == "device_builtin"


async def test_priority1c_screen_backlight_selected(calls):
    devices = [{
        "entity_ids": ["assist_satellite.wall_panel", "light.wall_panel_backlight"],
        "room": "hall",
    }]
    states = {
        "light.wall_panel_backlight": {"entity_id": "light.wall_panel_backlight", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 20}},
        "light.hall_lamp": {"entity_id": "light.hall_lamp", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 50}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "assist_satellite.wall_panel", "domain": "assist_satellite", "device_id": "dev_panel", "area_id": "hall"},
        {"entity_id": "light.wall_panel_backlight", "domain": "light", "device_id": "dev_panel", "area_id": "hall"},
        {"entity_id": "light.hall_lamp", "domain": "light", "device_id": "dev_lamp", "area_id": "hall"},
    ], areas=[{"area_id": "hall", "name": "Hall"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t", voice_satellite="assist_satellite.wall_panel"))
    await night_light.handle_night_light(req, identity_devices=devices, capability_index=idx)
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.wall_panel_backlight"


async def test_priority1_fallback_when_builtin_unavailable(calls):
    devices = [{
        "entity_ids": ["assist_satellite.echo_den", "light.echo_den_led_ring"],
        "room": "den",
    }]
    states = {
        "light.echo_den_led_ring": {"entity_id": "light.echo_den_led_ring", "state": "unavailable", "attributes": {"supported_color_modes": ["brightness"]}},
        "light.den_lamp": {"entity_id": "light.den_lamp", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 40}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "assist_satellite.echo_den", "domain": "assist_satellite", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.echo_den_led_ring", "domain": "light", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.den_lamp", "domain": "light", "device_id": "dev_lamp", "area_id": "den"},
    ], areas=[{"area_id": "den", "name": "Den"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t", voice_satellite="assist_satellite.echo_den"))
    res = await night_light.handle_night_light(req, identity_devices=devices, capability_index=idx)
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.den_lamp"
    assert res.detail["selection_tier"] == "room_dimmable"


async def test_priority2a_picks_one_dimmable_prefers_night_light(calls):
    states = {
        "light.kitchen_switch": {"entity_id": "light.kitchen_switch", "state": "off", "attributes": {"supported_color_modes": ["onoff"]}},
        "light.kitchen_ceiling": {"entity_id": "light.kitchen_ceiling", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 100}},
        "light.kitchen_night_light": {"entity_id": "light.kitchen_night_light", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 10}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "light.kitchen_switch", "domain": "light", "device_id": "d1", "area_id": "kitchen"},
        {"entity_id": "light.kitchen_ceiling", "domain": "light", "device_id": "d2", "area_id": "kitchen"},
        {"entity_id": "light.kitchen_night_light", "domain": "light", "device_id": "d3", "area_id": "kitchen"},
    ], areas=[{"area_id": "kitchen", "name": "Kitchen"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t", voice_satellite="assist_satellite.kitchen"))
    devices = [{"entity_ids": ["assist_satellite.kitchen"], "room": "Kitchen"}]
    res = await night_light.handle_night_light(req, identity_devices=devices, capability_index=idx)
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.kitchen_night_light"
    assert calls[0]["brightness_pct"] == 10


async def test_priority2b_explicit_room_ignores_satellite_builtin_and_no_fallback(calls):
    devices = [{"entity_ids": ["assist_satellite.echo_den", "light.echo_den_led_ring"], "room": "den"}]
    states = {
        "light.echo_den_led_ring": {"entity_id": "light.echo_den_led_ring", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 5}},
        "light.office_lamp": {"entity_id": "light.office_lamp", "state": "off", "attributes": {"supported_color_modes": ["onoff"]}},
        "light.den_lamp": {"entity_id": "light.den_lamp", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 20}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "assist_satellite.echo_den", "domain": "assist_satellite", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.echo_den_led_ring", "domain": "light", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.office_lamp", "domain": "light", "device_id": "d2", "area_id": "office"},
        {"entity_id": "light.den_lamp", "domain": "light", "device_id": "d3", "area_id": "den"},
    ], areas=[{"area_id": "den", "name": "Den"}, {"area_id": "office", "name": "Office"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(room="Office", user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t", voice_satellite="assist_satellite.echo_den"))
    res = await night_light.handle_night_light(req, identity_devices=devices, capability_index=idx)
    assert res.status == "FAILURE"
    assert len(calls) == 0
    assert "Office" in res.message
    assert res.detail["selected_entity"] is None


async def test_no_suitable_light_returns_failure_and_no_calls(calls):
    states = {
        "light.kitchen_switch": {"entity_id": "light.kitchen_switch", "state": "off", "attributes": {"supported_color_modes": ["onoff"]}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "light.kitchen_switch", "domain": "light", "device_id": "d1", "area_id": "kitchen"},
    ], areas=[{"area_id": "kitchen", "name": "Kitchen"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(room="Kitchen", user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t"))
    res = await night_light.handle_night_light(req, identity_devices=[], capability_index=idx)
    assert res.status == "FAILURE"
    assert len(calls) == 0
    assert res.detail["selection_tier"] is None


async def test_no_room_determined_returns_failure(calls):
    req = _req(user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t"))
    res = await night_light.handle_night_light(req, identity_devices=[], capability_index=None)
    assert res.status == "FAILURE"
    assert len(calls) == 0


async def test_may_control_skips_unauthorized(calls):
    states = {
        "light.room_night_light": {"entity_id": "light.room_night_light", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 20}},
        "light.room_lamp": {"entity_id": "light.room_lamp", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 20}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "light.room_night_light", "domain": "light", "device_id": "d1", "area_id": "bedroom"},
        {"entity_id": "light.room_lamp", "domain": "light", "device_id": "d2", "area_id": "bedroom"},
    ], areas=[{"area_id": "bedroom", "name": "Bedroom"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states

    async def may_control(entity_id):
        return entity_id != "light.room_night_light"

    req = _req(room="Bedroom", user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t"))
    res = await night_light.handle_night_light(req, may_control=may_control, identity_devices=[], capability_index=idx)
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.room_lamp"


async def test_turn_off_prefers_builtin_if_on(calls):
    devices = [{"entity_ids": ["assist_satellite.echo_den", "light.echo_den_led_ring"], "room": "den"}]
    states = {
        "light.echo_den_led_ring": {"entity_id": "light.echo_den_led_ring", "state": "on", "attributes": {"supported_color_modes": ["brightness"], "brightness": 10}},
        "light.den_night_light": {"entity_id": "light.den_night_light", "state": "on", "attributes": {"supported_color_modes": ["brightness"], "brightness": 10}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "assist_satellite.echo_den", "domain": "assist_satellite", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.echo_den_led_ring", "domain": "light", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.den_night_light", "domain": "light", "device_id": "d2", "area_id": "den"},
    ], areas=[{"area_id": "den", "name": "Den"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(action="turn_off", user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t", voice_satellite="assist_satellite.echo_den"))
    res = await night_light.handle_night_light(req, identity_devices=devices, capability_index=idx)
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.echo_den_led_ring"
    assert calls[0]["action"] == "turn_off"


async def test_turn_off_room_night_light_only_one(calls):
    states = {
        "light.bed_night_light": {"entity_id": "light.bed_night_light", "state": "on", "attributes": {"supported_color_modes": ["brightness"], "brightness": 20}},
        "light.bed_lamp": {"entity_id": "light.bed_lamp", "state": "on", "attributes": {"supported_color_modes": ["brightness"], "brightness": 200}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "light.bed_night_light", "domain": "light", "device_id": "d1", "area_id": "bedroom"},
        {"entity_id": "light.bed_lamp", "domain": "light", "device_id": "d2", "area_id": "bedroom"},
    ], areas=[{"area_id": "bedroom", "name": "Bedroom"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(action="turn_off", room="Bedroom", user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t"))
    res = await night_light.handle_night_light(req, identity_devices=[], capability_index=idx)
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.bed_night_light"


async def test_turn_off_no_night_light_on_reports_cleanly(calls):
    states = {
        "light.bed_lamp": {"entity_id": "light.bed_lamp", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 20}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "light.bed_lamp", "domain": "light", "device_id": "d1", "area_id": "bedroom"},
    ], areas=[{"area_id": "bedroom", "name": "Bedroom"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(action="turn_off", room="Bedroom", user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t"))
    res = await night_light.handle_night_light(req, identity_devices=[], capability_index=idx)
    assert res.status == "FAILURE"
    assert len(calls) == 0
    assert "night light" in res.message.lower() or "Bedroom" in res.message


def test_is_dimmable_light_rules():
    assert night_light.is_dimmable_light("light.x", {"attributes": {"supported_color_modes": ["onoff"]}}) is False
    assert night_light.is_dimmable_light("light.x", {"attributes": {"supported_color_modes": ["brightness"]}}) is True
    assert night_light.is_dimmable_light("light.x", {"attributes": {"supported_color_modes": ["hs"]}}) is True
    assert night_light.is_dimmable_light("light.x", {"attributes": {"supported_features": 1}}) is True
    assert night_light.is_dimmable_light("light.x", {"attributes": {"brightness": 12}}) is True
    assert night_light.is_dimmable_light("light.night_light_lamp", {"attributes": {}}) is True


async def test_priority1_onoff_only_builtin_passes_brightness_none(calls):
    devices = [{
        "entity_ids": ["assist_satellite.echo_den", "light.echo_den_led_ring"],
        "room": "den",
    }]
    states = {
        "assist_satellite.echo_den": {"entity_id": "assist_satellite.echo_den", "state": "idle", "attributes": {}},
        "light.echo_den_led_ring": {"entity_id": "light.echo_den_led_ring", "state": "off", "attributes": {"supported_color_modes": ["onoff"]}},
    }
    idx = FakeCapabilityIndex([
        {"entity_id": "assist_satellite.echo_den", "domain": "assist_satellite", "device_id": "dev_echo", "area_id": "den"},
        {"entity_id": "light.echo_den_led_ring", "domain": "light", "device_id": "dev_echo", "area_id": "den"},
    ], areas=[{"area_id": "den", "name": "Den"}])

    async def get_states(url, token):
        return list(states.values())

    night_light.ha_client.get_states = get_states
    req = _req(user_context=UserContext(user="alex", ha_url="http://hub", ha_token="t", voice_satellite="assist_satellite.echo_den"))
    res = await night_light.handle_night_light(req, identity_devices=devices, capability_index=idx)
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.echo_den_led_ring"
    assert calls[0]["brightness_pct"] is None
    assert res.detail["selection_tier"] == "device_builtin"


async def test_non_admin_uses_hub_pair_for_states(calls, monkeypatch):
    seen = {}

    def fake_hub_pair(ctx):
        seen["ctx"] = ctx
        return ("http://hub-pair", "hub-token")

    async def fake_get_states(url, token):
        seen["url"] = url
        seen["token"] = token
        return [
            {"entity_id": "light.den_night_light", "state": "off", "attributes": {"supported_color_modes": ["brightness"], "brightness": 10}},
        ]

    monkeypatch.setattr(night_light.hardware_router, "hub_pair", fake_hub_pair)
    monkeypatch.setattr(night_light.ha_client, "get_states", fake_get_states)
    idx = FakeCapabilityIndex([
        {"entity_id": "light.den_night_light", "domain": "light", "device_id": "d1", "area_id": "den"},
    ], areas=[{"area_id": "den", "name": "Den"}])
    req = _req(
        room="Den",
        user_context=UserContext(user="kid", is_admin=False, ha_url="http://user-ha", ha_token="user-token"),
    )
    res = await night_light.handle_night_light(req, identity_devices=[], capability_index=idx)
    assert seen["url"] == "http://hub-pair"
    assert seen["token"] == "hub-token"
    assert res.status == "SUCCESS"
    assert len(calls) == 1
    assert calls[0]["entity_id"] == "light.den_night_light"
