"""Roborock driver against fake python-roborock devices (no network)."""
from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import ClassVar

import pytest

from services.homehub.core import HubError
from services.homehub.drivers import roborock as rr
from services.homehub.drivers.roborock import RoborockDriver, activity

DUID = "jjaZEMhLagWnMPW9tRxzg"   # the device's real casing
LDUID = DUID.lower()               # HA lower-cases it in unique_ids


class Trait(SimpleNamespace):
    async def refresh(self):
        self.refreshes = getattr(self, "refreshes", 0) + 1
        if getattr(self, "fail", False):
            raise TimeoutError("no answer")


class Status(Trait):
    fan_speed_mapping: ClassVar[dict[int, str]] = {101: "quiet", 102: "balanced", 103: "turbo", 104: "max", 105: "gentle"}
    water_mode_mapping: ClassVar[dict[int, str]] = {200: "off", 201: "low", 202: "medium", 203: "high"}
    mop_route_mapping: ClassVar[dict[int, str]] = {300: "standard", 301: "deep"}

    def add_update_listener(self, cb):
        self.listener = cb
        return lambda: None

    @property
    def fan_speed_name(self):
        return self.fan_speed_mapping.get(self.fan_power)

    @property
    def water_mode_name(self):
        return self.water_mode_mapping.get(self.water_box_mode)

    @property
    def mop_route_name(self):
        return self.mop_route_mapping.get(self.mop_mode)

    @property
    def is_battery_charging(self):
        return self.state_name == "charging"

    async def set_cleaning_mode(self, mode):
        self.current_cleaning_mode_name = mode


class Command:
    def __init__(self):
        self.sent = []

    async def send(self, command, params=None):
        self.sent.append((command, params))
        return "ok"


class Volume(Trait):
    async def set_volume(self, v):
        self.volume = v


class Dnd(Trait):
    async def enable(self):
        self.enabled = 1

    async def disable(self):
        self.enabled = 0

    async def set_dnd_timer(self, timer):
        self.set_to = timer
        self.start_hour, self.start_minute = timer.start_hour, timer.start_minute
        self.end_hour, self.end_minute = timer.end_hour, timer.end_minute


PNG = b"\x89PNG\r\n\x1a\nfake-map"


class MapContent(Trait):
    async def refresh(self):
        await super().refresh()
        self.image_content = PNG


def make_props():
    return SimpleNamespace(
        status=Status(state_name="charging", battery=100, clean_time=5967, square_meter_clean_area=21.8,
                      error_code_name="none", fan_power=104, water_box_mode=202, mop_mode=300,
                      water_box_status=1, water_box_carriage_status=0, water_shortage_status=0,
                      in_cleaning=0, current_cleaning_mode_name="vacuum"),
        clean_summary=Trait(clean_time=360000, square_meter_clean_area=1234.5, clean_count=88,
                            last_clean_record=SimpleNamespace(
                                begin_datetime=datetime(2026, 11, 11, 6, 27, 49, tzinfo=UTC),
                                end_datetime=datetime(2026, 11, 11, 8, 7, 16, tzinfo=UTC))),
        consumables=Trait(main_brush_time_left=1054721, side_brush_time_left=500000,
                          filter_time_left=400000, sensor_time_left=100000),
        sound_volume=Volume(volume=60),
        dnd=Dnd(enabled=1, start_hour=22, start_minute=0, end_hour=8, end_minute=30),
        maps=Trait(current_map_info=SimpleNamespace(name="Map 0", map_flag=0), current_map=0,
                   map_info=[SimpleNamespace(name="Map 0", map_flag=0), SimpleNamespace(name="Upstairs", map_flag=1)]),
        rooms=Trait(rooms=[SimpleNamespace(segment_id=16, name="Kitchen"),
                           SimpleNamespace(segment_id=17, name="Hallway")]),
        map_content=MapContent(image_content=None),
        command=Command(),
    )


class FakeManager:
    def __init__(self, props):
        self.device = SimpleNamespace(duid=DUID, v1_properties=props)
        self.closed = False

    async def get_devices(self):
        return [self.device]

    async def close(self):
        self.closed = True


def ent(entity_id, key, **kw):
    uid = LDUID if key == "" else f"{key}_{LDUID}"
    return {"entity_id": entity_id, "unique_id": uid, **kw}


ENTITIES = [
    ent("vacuum.roborock_s5_max", "", supported_features=30524,
        capabilities={"fan_speed_list": ["quiet", "balanced", "turbo", "max", "gentle"]}),
    ent("sensor.roborock_s5_max_status", "status", capabilities={"options": ["charging", "cleaning"]}),
    ent("sensor.roborock_s5_max_battery", "battery", unit_of_measurement="%"),
    ent("sensor.roborock_s5_max_cleaning_time", "cleaning_time", unit_of_measurement="s"),
    ent("sensor.roborock_s5_max_cleaning_area", "cleaning_area", unit_of_measurement="m²"),
    ent("sensor.roborock_s5_max_total_cleaning_count", "total_cleaning_count",
        capabilities={"state_class": "total_increasing"}),
    ent("sensor.roborock_s5_max_main_brush_time_left", "main_brush_time_left", unit_of_measurement="s"),
    ent("sensor.roborock_s5_max_last_clean_begin", "last_clean_start"),
    ent("sensor.roborock_s5_max_vacuum_error", "vacuum_error"),
    ent("sensor.roborock_s5_max_current_room", "current_room"),
    ent("binary_sensor.roborock_s5_max_mop_attached", "water_box_carriage_status"),
    ent("binary_sensor.roborock_s5_max_water_box_attached", "water_box_status"),
    ent("binary_sensor.roborock_s5_max_charging", "battery_charging"),
    ent("binary_sensor.living_room_s5_max_water_shortage", "water_shortage"),
    ent("select.roborock_s5_max_mop_intensity", "water_box_mode",
        capabilities={"options": ["off", "low", "medium", "high", "custom_water_flow"]}),
    ent("select.s5_max_mop_mode", "mop_mode", capabilities={"options": ["standard", "deep"]}),
    ent("select.roborock_s5_max_selected_map", "selected_map", capabilities={"options": ["Map 0"]}),
    ent("number.roborock_s5_max_volume", "volume", capabilities={"min": 0, "max": 100, "step": 1.0}),
    ent("switch.roborock_s5_max_do_not_disturb", "dnd_switch"),
    ent("time.roborock_s5_max_do_not_disturb_begin", "dnd_start_time"),
    {"entity_id": "image.roborock_s5_max_map_0", "unique_id": f"{LDUID}_map_Map 0"},
    {"entity_id": "image.roborock_s5_max_upstairs", "unique_id": f"{LDUID}_map_Upstairs"},
    {"entity_id": "image.roborock_s5_max_gone", "unique_id": f"{LDUID}_map_Old Map"},
]

DATA = {"base_url": "https://usiot.roborock.com", "username": "someone@example.com",
        "user_data": {"rriot": {"u": "u", "s": "s", "h": "h", "k": "k", "r": {"r": "US", "a": "", "m": "", "l": ""}},
                      "token": "t", "rruid": "r"}}


async def setup(props=None):
    from services.homehub.tests.conftest import make_hub
    hub, entry = make_hub("roborock", DATA, ENTITIES, options={"drawables": {}})
    props = props or make_props()
    manager = FakeManager(props)
    driver = RoborockDriver(hub, entry)

    async def create():
        return manager

    driver._create_manager = create
    await driver.async_setup()
    hub.drivers[entry.entry_id] = driver
    return hub, driver, props, manager


def test_activity_mapping():
    assert activity("charging") == "docked"
    assert activity("cleaning") == "cleaning"
    assert activity("segment_cleaning") == "cleaning"
    assert activity("returning_home") == "returning"
    assert activity("paused") == "paused"
    assert activity("error") == "error"
    assert activity("idle") == "idle"
    assert activity("zoned_clean_mop_mopping") == "cleaning"
    assert activity(None) == "unknown"


async def test_states_published_like_ha():
    hub, _driver, _props, _ = await setup()
    v = hub.states.get("vacuum.roborock_s5_max")
    assert v.state == "docked"
    assert v.attributes["fan_speed"] == "max" and v.attributes["battery_level"] == 100
    assert v.attributes["fan_speed_list"][0] == "quiet"
    assert v.attributes["supported_features"] == 30524
    def s(e):
        return hub.states.get(e).state

    assert s("sensor.roborock_s5_max_status") == "charging"
    # Options, ranges and features are the device's and the driver's own, not the imported registry's.
    assert {"charging", "cleaning"} <= set(hub.states.get("sensor.roborock_s5_max_status").attributes["options"])
    assert hub.states.get("select.roborock_s5_max_mop_intensity").attributes["options"] == [
        "off", "low", "medium", "high"]
    assert hub.states.get("sensor.roborock_s5_max_battery").attributes["unit_of_measurement"] == "%"
    assert s("sensor.roborock_s5_max_battery") == "100"
    assert s("sensor.roborock_s5_max_cleaning_time") == "5967"
    assert s("sensor.roborock_s5_max_cleaning_area") == "21.8"
    assert s("sensor.roborock_s5_max_total_cleaning_count") == "88"
    assert s("sensor.roborock_s5_max_main_brush_time_left") == "1054721"
    assert s("sensor.roborock_s5_max_last_clean_begin") == "2026-11-11T06:27:49+00:00"
    assert s("sensor.roborock_s5_max_vacuum_error") == "none"
    assert s("sensor.roborock_s5_max_current_room") == "unknown"
    assert s("binary_sensor.roborock_s5_max_mop_attached") == "off"
    assert s("binary_sensor.roborock_s5_max_water_box_attached") == "on"
    assert s("binary_sensor.roborock_s5_max_charging") == "on"
    assert s("binary_sensor.living_room_s5_max_water_shortage") == "off"
    assert s("select.roborock_s5_max_mop_intensity") == "medium"
    assert s("select.s5_max_mop_mode") == "standard"
    assert s("select.roborock_s5_max_selected_map") == "Map 0"
    assert s("number.roborock_s5_max_volume") == "60"
    assert s("switch.roborock_s5_max_do_not_disturb") == "on"
    assert s("time.roborock_s5_max_do_not_disturb_begin") == "22:00:00"
    # The current map is drawn once the vacuum answers (HA does too): its state is when it was drawn.
    assert s("image.roborock_s5_max_map_0").startswith("20")
    assert s("image.roborock_s5_max_upstairs") == "unknown"  # another saved map is never drawn by switching
    assert v.attributes["segments"] == [{"id": 16, "name": "Kitchen"}, {"id": 17, "name": "Hallway"}]


@pytest.mark.parametrize("service,command", [
    ("start", "app_start"), ("pause", "app_pause"), ("stop", "app_stop"),
    ("return_to_base", "app_charge"), ("locate", "find_me"), ("clean_spot", "app_spot"),
])
async def test_vacuum_commands(service, command):
    hub, _driver, props, _ = await setup()
    await hub.call_service("vacuum", service, {"entity_id": "vacuum.roborock_s5_max"})
    assert props.command.sent[-1] == (command, None)
    assert props.status.refreshes >= 2  # read back after the command


async def test_fan_speed_and_send_command():
    hub, _driver, props, _ = await setup()
    await hub.call_service("vacuum", "set_fan_speed", {"entity_id": "vacuum.roborock_s5_max", "fan_speed": "turbo"})
    assert props.command.sent[-1] == ("set_custom_mode", [103])
    with pytest.raises(HubError):
        await hub.call_service("vacuum", "set_fan_speed", {"entity_id": "vacuum.roborock_s5_max", "fan_speed": "warp"})
    await hub.call_service("vacuum", "send_command", {"entity_id": "vacuum.roborock_s5_max",
                                                      "command": "app_segment_clean", "params": [16, 17]})
    assert props.command.sent[-1] == ("app_segment_clean", [16, 17])


async def test_segment_clean_takes_only_the_rooms_the_map_has():
    hub, _driver, props, _ = await setup()
    params = [{"segments": [17], "repeat": 1}]
    await hub.call_service("vacuum", "send_command", {"entity_id": "vacuum.roborock_s5_max",
                                                      "command": "app_segment_clean", "params": params})
    assert props.command.sent[-1] == ("app_segment_clean", params)
    sent = len(props.command.sent)
    with pytest.raises(HubError, match=r"no room 99.*16 \(Kitchen\)"):
        await hub.call_service("vacuum", "send_command", {"entity_id": "vacuum.roborock_s5_max",
                                                          "command": "app_segment_clean", "params": [99]})
    with pytest.raises(HubError, match="at least one room"):
        await hub.call_service("vacuum", "send_command", {"entity_id": "vacuum.roborock_s5_max",
                                                          "command": "app_segment_clean", "params": []})
    with pytest.raises(HubError, match="room ids"):
        await hub.call_service("vacuum", "send_command", {"entity_id": "vacuum.roborock_s5_max",
                                                          "command": "app_segment_clean", "params": ["kitchen"]})
    assert len(props.command.sent) == sent  # nothing reached the vacuum


async def test_segment_clean_is_refused_before_the_rooms_are_known():
    props = make_props()
    props.rooms.rooms = []
    hub, _driver, props, _ = await setup(props)
    with pytest.raises(HubError, match="not said which rooms"):
        await hub.call_service("vacuum", "send_command", {"entity_id": "vacuum.roborock_s5_max",
                                                          "command": "app_segment_clean", "params": [16]})


async def test_clean_area_is_an_ability_with_the_rooms():
    from services.homehub import capabilities

    hub, _driver, props, _ = await setup()
    cap = capabilities.entity_capabilities(hub, "vacuum.roborock_s5_max")
    assert {"clean_area", "remote_command"} <= set(cap["abilities"])
    assert cap["details"]["segments"][0] == {"id": 16, "name": "Kitchen"}
    props.rooms.rooms = []
    props.status.listener()
    assert "clean_area" not in capabilities.entity_capabilities(hub, "vacuum.roborock_s5_max")["abilities"]


async def test_the_current_map_is_served_as_an_image_with_a_token():
    hub, driver, props, _ = await setup()
    ent = hub.entities["image.roborock_s5_max_map_0"]
    st = hub.states.get(ent.entity_id)
    token = st.attributes["access_token"]
    assert st.attributes["entity_picture"] == f"/api/image_proxy/{ent.entity_id}?token={token}"
    assert token in driver.access_tokens(ent.entity_id)
    body, ctype = await driver.async_image(ent)
    assert (body, ctype) == (PNG, "image/png")
    assert hub.states.get(ent.entity_id).state.startswith("20")  # when it was drawn
    await driver.async_image(ent)
    assert props.map_content.refreshes == 1  # drawn at setup; looks within a minute reuse the picture
    driver._map_drawn[LDUID] = (-1e9, driver._map_drawn[LDUID][1])
    await driver.async_image(ent)
    assert props.map_content.refreshes == 2


async def test_other_maps_are_not_drawn_by_switching_the_vacuum():
    from services.homehub.core import DeviceUnavailable, ServiceNotFound

    hub, driver, props, _ = await setup()
    with pytest.raises(DeviceUnavailable, match="only sends the map it is on"):
        await driver.async_image(hub.entities["image.roborock_s5_max_upstairs"])
    assert props.command.sent == []
    props.home = SimpleNamespace(home_map_content={1: SimpleNamespace(image_content=b"upstairs-png")})
    assert (await driver.async_image(hub.entities["image.roborock_s5_max_upstairs"]))[0] == b"upstairs-png"
    with pytest.raises(ServiceNotFound, match="map this vacuum does not have"):
        await driver.async_image(hub.entities["image.roborock_s5_max_gone"])


async def test_a_map_the_vacuum_does_not_send_is_unavailable():
    from services.homehub.core import DeviceUnavailable

    hub, driver, props, _ = await setup()
    props.map_content.fail = True
    driver._map_drawn[LDUID] = (-1e9, driver._map_drawn[LDUID][1])  # the picture from setup is old
    with pytest.raises(DeviceUnavailable, match="did not send its map"):
        await driver.async_image(hub.entities["image.roborock_s5_max_map_0"])


async def test_do_not_disturb_times_are_set_as_one_window(monkeypatch):
    monkeypatch.setattr(rr, "DnDTimer", lambda **kw: SimpleNamespace(**kw))
    hub, _driver, props, _ = await setup()
    await hub.call_service("time", "set_value", {"entity_id": "time.roborock_s5_max_do_not_disturb_begin",
                                                 "time": "21:15:00"})
    t = props.dnd.set_to
    assert (t.start_hour, t.start_minute, t.end_hour, t.end_minute, t.enabled) == (21, 15, 8, 30, 1)
    assert hub.states.get("time.roborock_s5_max_do_not_disturb_begin").state == "21:15:00"
    with pytest.raises(HubError, match="HH:MM"):
        await hub.call_service("time", "set_value", {"entity_id": "time.roborock_s5_max_do_not_disturb_begin",
                                                     "time": "25:00"})


async def test_config_entities():
    hub, _driver, props, _ = await setup()
    await hub.call_service("select", "select_option",
                           {"entity_id": "select.roborock_s5_max_mop_intensity", "option": "high"})
    assert props.command.sent[-1] == ("set_water_box_custom_mode", [203])
    await hub.call_service("select", "select_option", {"entity_id": "select.s5_max_mop_mode", "option": "deep"})
    assert props.command.sent[-1] == ("set_mop_mode", [301])
    await hub.call_service("number", "set_value", {"entity_id": "number.roborock_s5_max_volume", "value": 40})
    assert hub.states.get("number.roborock_s5_max_volume").state == "40"
    await hub.call_service("switch", "turn_off", {"entity_id": "switch.roborock_s5_max_do_not_disturb"})
    assert hub.states.get("switch.roborock_s5_max_do_not_disturb").state == "off"


async def test_push_update_republishes():
    hub, _driver, props, _ = await setup()
    props.status.state_name = "cleaning"
    props.status.listener()
    assert hub.states.get("vacuum.roborock_s5_max").state == "cleaning"


async def test_unanswered_status_marks_unavailable_and_recovers():
    hub, driver, props, _ = await setup()
    props.status.fail = True
    await driver.async_poll()
    assert hub.states.get("vacuum.roborock_s5_max").state == "unavailable"
    assert hub.states.get("sensor.roborock_s5_max_battery").state == "unavailable"
    props.status.fail = False
    await driver.async_poll()
    assert hub.states.get("vacuum.roborock_s5_max").state == "docked"


async def test_slow_traits_only_every_few_minutes():
    _hub, driver, props, _ = await setup()
    before = props.consumables.refreshes
    await driver.async_poll()
    assert props.consumables.refreshes == before
    driver._slow_at[LDUID] = 0
    await driver.async_poll()
    assert props.consumables.refreshes == before + 1


async def test_login_failure_is_raised_for_retry_and_logged(caplog):
    from services.homehub.tests.conftest import make_hub
    hub, entry = make_hub("roborock", DATA, ENTITIES)
    driver = RoborockDriver(hub, entry)

    async def create():
        raise rr.RoborockException("token expired")

    driver._create_manager = create
    with pytest.raises(rr.RoborockException):
        await driver.async_setup()
    assert "login with the stored token failed" in caplog.text


async def test_revoked_credentials_need_a_new_login_instead_of_retrying():
    from services.homehub.tests.conftest import make_hub
    hub, entry = make_hub("roborock", DATA, ENTITIES)
    driver = RoborockDriver(hub, entry)

    async def create():
        raise rr.RoborockInvalidCredentials("invalid credentials")

    driver._create_manager = create
    with pytest.raises(rr.AuthRequired) as raised:
        await driver.async_setup()
    assert raised.value.needs == "login"


async def test_real_library_builds_params_from_ha_user_data(monkeypatch):
    """The stored ``user_data`` dict goes through UserData.from_dict unchanged."""
    if rr.create_device_manager is None:
        pytest.skip("python-roborock not installed")
    from services.homehub.tests.conftest import make_hub
    seen = {}

    async def fake_create(params, cache=None):
        seen["params"] = params
        return FakeManager(make_props())

    monkeypatch.setattr(rr, "create_device_manager", fake_create)
    hub, entry = make_hub("roborock", DATA, ENTITIES)
    driver = RoborockDriver(hub, entry)
    await driver.async_setup()
    p = seen["params"]
    assert p.username == "someone@example.com" and p.base_url == "https://usiot.roborock.com"
    assert p.user_data.rriot.k == "k" and p.user_data.token == "t"


async def test_unload_closes_manager():
    _hub, driver, _props, manager = await setup()
    await driver.async_unload()
    assert manager.closed


ROOMS_MAP = SimpleNamespace(
    rooms={16: SimpleNamespace(number=16, name=None), 18: SimpleNamespace(number=18, name="Den")},
    vacuum_room=18, vacuum_room_name=None)


async def test_an_image_with_no_map_name_shows_the_current_map():
    hub, driver, props, _ = await setup()
    from services.homehub.core import EntityEntry

    e = EntityEntry(entity_id="image.roborock_s5_max", platform="roborock", unique_id=f"{LDUID}_map_",
                    config_entry_id=driver.entry.entry_id, device_id="dev1")
    hub.entities[e.entity_id] = e
    driver.publish_device(LDUID)
    assert hub.states.get(e.entity_id).state.startswith("20")
    assert await driver.async_image(e) == (PNG, "image/png")
    props.maps.map_info, props.maps.current_map_info = [], None  # a vacuum that lists no saved maps
    assert (await driver.async_image(e))[0] == PNG


async def test_a_failed_first_drawing_is_not_fatal_and_is_retried_later(caplog):
    props = make_props()
    props.map_content.fail = True
    hub, driver, props, _ = await setup(props)
    assert hub.states.get("vacuum.roborock_s5_max").state == "docked"
    assert hub.states.get("image.roborock_s5_max_map_0").state == "unknown"
    await driver.async_poll()
    assert props.map_content.refreshes == 1  # not asked again within MAP_REFRESH_S
    props.map_content.fail = False
    driver._map_tried[LDUID] = -1e9
    await driver.async_poll()
    assert hub.states.get("image.roborock_s5_max_map_0").state.startswith("20")


async def test_the_map_is_redrawn_while_cleaning_but_not_while_docked():
    _hub, driver, props, _ = await setup()
    assert props.map_content.refreshes == 1
    driver._map_tried[LDUID] = -1e9
    await driver.async_poll()
    assert props.map_content.refreshes == 1  # docked: the picture does not change
    props.status.state_name = "segment_cleaning"
    await driver.async_poll()
    assert props.map_content.refreshes == 2
    await driver.async_poll()
    assert props.map_content.refreshes == 2  # at most every MAP_REFRESH_S
    driver._map_tried[LDUID] = -1e9
    await driver.async_poll()
    assert props.map_content.refreshes == 3


async def test_rooms_fall_back_to_the_parsed_map_and_the_robot_is_placed_in_one(caplog):
    props = make_props()
    props.rooms.rooms = []
    props.rooms.fail = True
    props.map_content.map_data = ROOMS_MAP
    with caplog.at_level("WARNING"):
        hub, _driver, props, _ = await setup(props)
    assert "did not send its room mapping" in caplog.text
    v = hub.states.get("vacuum.roborock_s5_max")
    assert v.attributes["segments"] == [{"id": 16, "name": "Room 16"}, {"id": 18, "name": "Den"}]
    room = hub.states.get("sensor.roborock_s5_max_current_room")
    assert room.state == "Den"
    assert room.attributes["device_class"] == "enum" and room.attributes["options"] == ["Room 16", "Den"]
    await hub.call_service("vacuum", "send_command", {"entity_id": "vacuum.roborock_s5_max",
                                                      "command": "app_segment_clean", "params": [18]})
    assert props.command.sent[-1] == ("app_segment_clean", [18])


async def test_the_current_room_uses_the_apps_room_names():
    props = make_props()
    props.map_content.map_data = SimpleNamespace(rooms={}, vacuum_room=17, vacuum_room_name=None)
    hub, *_ = await setup(props)
    assert hub.states.get("sensor.roborock_s5_max_current_room").state == "Hallway"


def make_e4_props():
    """Props for an optical (non-LiDAR) Roborock E4: no rooms, no map content."""
    return SimpleNamespace(
        status=Status(state_name="charging", battery=100, clean_time=0,
                      square_meter_clean_area=0, error_code_name="none", fan_power=101,
                      water_box_mode=200, mop_mode=300, water_box_status=0,
                      water_box_carriage_status=0, water_shortage_status=0, in_cleaning=0,
                      current_cleaning_mode_name="vacuum"),
        clean_summary=Trait(),
        consumables=Trait(),
        sound_volume=Volume(volume=60),
        dnd=Dnd(enabled=1, start_hour=22, start_minute=0, end_hour=8, end_minute=30),
        maps=Trait(current_map_info=SimpleNamespace(name="Map 0", map_flag=0), current_map=0,
                   map_info=[SimpleNamespace(name="Map 0", map_flag=0)]),
        rooms=None,
        map_content=None,
        command=Command(),
    )


def test_segments_empty_when_rooms_and_map_content_none():
    props = make_e4_props()
    assert rr.segments(props) == []


def test_current_room_none_when_map_data_none():
    props = make_e4_props()
    assert rr.current_room(props) is None


async def test_publish_device_does_not_crash_without_rooms_or_map():
    hub, driver, props, _ = await setup(make_e4_props())
    # Must not raise and must not drop the vacuum device.
    driver.publish_device(DUID)
    v = hub.states.get("vacuum.roborock_s5_max")
    assert v is not None
    assert v.attributes["segments"] == []


async def test_async_setup_discovers_all_vacuums():
    from services.homehub.tests.conftest import make_hub

    e4_duid = "AAAA1111BBBB2222CCCC3333"

    class MultiManager:
        def __init__(self):
            self.device1 = SimpleNamespace(duid=DUID, v1_properties=make_props())
            self.device2 = SimpleNamespace(duid=e4_duid, v1_properties=make_e4_props())
            self.closed = False

        async def get_devices(self):
            return [self.device1, self.device2]

        async def close(self):
            self.closed = True

    hub, entry = make_hub("roborock", DATA, ENTITIES, options={"drawables": {}})
    driver = RoborockDriver(hub, entry)
    manager = MultiManager()

    async def create():
        return manager

    driver._create_manager = create
    await driver.async_setup()

    assert len(driver.devices) == 2
    assert DUID.lower() in driver.devices
    assert e4_duid.lower() in driver.devices
    await driver.async_unload()
    assert manager.closed

