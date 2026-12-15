"""Roborock vacuums through python-roborock, with the cloud login HA kept.

``entry.data`` = ``{base_url, user_data, username}``; ``user_data`` is the
account's login token data (``UserData``) exactly as python-roborock returned it
to HA, so no new login (and no emailed code) is needed. The library fetches the
home's device list once from the cloud, then talks to each vacuum on the LAN
with the device's local key and falls back to the cloud MQTT broker only when
the LAN connection fails.

Entities, by unique_id (HA's roborock integration):
- ``{duid}``           the vacuum (HA lower-cases the duid in unique_ids)
- ``{key}_{duid}``     a sensor, binary sensor, select, number, switch or time
- ``{duid}_map_{name}`` a map image (HA's image entity: the state is when the
  picture was last drawn, ``entity_picture`` is ``/api/image_proxy/...`` with a
  rotating access token, like a camera's)

Status is polled every 30 s and also pushed by the device when it changes;
consumables, totals, volume, do-not-disturb and the rooms change slowly and are
re-read every five minutes.

**Maps and rooms.** The library's ``map_content`` trait asks the vacuum for the
map it is on now and renders it to a PNG. As HA's integration does, it is drawn
once the vacuum first answers and again at most every ``MAP_REFRESH_S`` while it
cleans or returns (and when someone looks at an older picture), so an image's
state is when its picture was drawn. A map image whose unique_id carries no map
name (``{duid}_map_``, an older HA format) shows the current map. Another saved map is served
only when the library already holds its picture (``home.home_map_content``):
drawing it would mean switching the vacuum to that map, which this driver never
does behind a person's back. The ``rooms`` trait gives the current map's rooms
(segment id and the name set in the Roborock app); they are published on the
vacuum as ``segments`` (``[{"id", "name"}]``) and ``vacuum.send_command`` with
``app_segment_clean`` checks the ids against them. When the vacuum's room mapping
is empty, the rooms the parsed map holds are used instead (segment id = the map
room's number). ``sensor.*_current_room`` is the room the parsed map places the
robot in (HA's enum sensor, its options the room names).

What each entity is comes from the vacuum and this driver, never from the
imported registry: the device's own mappings give the fan speeds, mop
intensities, mop routes and maps; ``SENSOR_INFO`` gives each reading's class,
unit and state class; the device record (``product.model``, ``device_info.fv`` /
``sn``) gives the model, firmware and serial (``confirm_device``).
"""
from __future__ import annotations

import asyncio
import contextlib
import re
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

from services.homehub.core import (
    UNKNOWN,
    AuthRequired,
    DeviceUnavailable,
    Driver,
    EntityEntry,
    HubError,
    ServiceNotFound,
    SetupError,
)
from services.homehub.drivers.mjpeg import CameraTokens

try:  # guarded so the tests can run the driver against fake devices
    from roborock.data import DnDTimer, UserData
    from roborock.devices.cache import InMemoryCache
    from roborock.devices.device_manager import UserParams, create_device_manager
    from roborock.exceptions import RoborockException, RoborockInvalidCredentials
except ImportError:  # pragma: no cover - the image installs python-roborock
    DnDTimer = UserData = InMemoryCache = UserParams = create_device_manager = None  # type: ignore[assignment,misc]

    class RoborockException(Exception):  # type: ignore[no-redef]
        pass

    class RoborockInvalidCredentials(RoborockException):  # type: ignore[no-redef]
        pass

SETUP_TIMEOUT = 90.0
COMMAND_TIMEOUT = 20.0
SLOW_REFRESH_S = 300.0
#: A map picture is asked for again only when the last one is older than this (rendering it is real work).
MAP_REFRESH_S = 60.0
#: The command HA's Roborock integration (and the Roborock app) sends to clean chosen rooms.
SEGMENT_CLEAN = "app_segment_clean"

# HA's roborock vacuum: device state name -> vacuum activity.
STATE_TO_ACTIVITY = {
    "starting": "idle", "charger_disconnected": "idle", "idle": "idle", "shutting_down": "idle",
    "remote_control_active": "cleaning", "cleaning": "cleaning", "manual_mode": "cleaning",
    "spot_cleaning": "cleaning", "going_to_target": "cleaning", "zoned_cleaning": "cleaning",
    "segment_cleaning": "cleaning", "mapping": "cleaning", "patrol": "cleaning",
    "returning_home": "returning", "docking": "returning", "going_to_wash_the_mop": "returning",
    "charging": "docked", "updating": "docked", "emptying_the_bin": "docked", "washing_the_mop": "docked",
    "charging_complete": "docked", "attaching_the_mop": "docked", "detaching_the_mop": "docked",
    "air_drying_stopping": "docked", "back_to_dock_washing_duster": "docked",
    "paused": "paused",
    "charging_problem": "error", "error": "error", "device_offline": "error", "locked": "error",
}

#: HA's VacuumEntityFeature bits for what this driver serves: pause, stop, return home, fan speed, send
#: command, locate, clean spot, state, start, and clean area (segment cleaning through send_command).
VACUUM_FEATURES = 4 | 8 | 16 | 32 | 256 | 512 | 1024 | 4096 | 8192 | 16384
#: Each sensor key's device class, unit and state class (the readings python-roborock returns).
SENSOR_INFO: dict[str, dict[str, Any]] = {
    "battery": {"device_class": "battery", "unit_of_measurement": "%", "state_class": "measurement"},
    "cleaning_time": {"device_class": "duration", "unit_of_measurement": "s"},
    "cleaning_area": {"unit_of_measurement": "m²"},
    "total_cleaning_time": {"device_class": "duration", "unit_of_measurement": "s",
                            "state_class": "total_increasing"},
    "total_cleaning_area": {"unit_of_measurement": "m²", "state_class": "total_increasing"},
    "total_cleaning_count": {"state_class": "total_increasing"},
    "last_clean_start": {"device_class": "timestamp"},
    "last_clean_end": {"device_class": "timestamp"},
    **{k: {"device_class": "duration", "unit_of_measurement": "s"} for k in (
        "main_brush_time_left", "side_brush_time_left", "filter_time_left", "sensor_time_left",
        "strainer_time_left", "dust_collection_time_left", "cleaning_brush_time_left", "mop_roller_time_left")},
    "status": {"device_class": "enum"},
}

VACUUM_COMMANDS = {
    "start": "app_start", "pause": "app_pause", "stop": "app_stop",
    "return_to_base": "app_charge", "locate": "find_me", "clean_spot": "app_spot",
}


def _get(obj: Any, *path: str) -> Any:
    for name in path:
        if obj is None:
            return None
        try:
            obj = getattr(obj, name)
        except Exception:
            return None
    return obj


def _iso(dt: Any) -> str | None:
    return dt.isoformat() if dt is not None else None


def _hhmm(hour: Any, minute: Any) -> str | None:
    if hour is None or minute is None:
        return None
    return f"{int(hour):02d}:{int(minute):02d}:00"


def _bool(v: Any) -> str:
    return UNKNOWN if v is None else ("on" if v else "off")


def activity(state_name: str | None) -> str:
    if not state_name:
        return UNKNOWN
    if state_name in STATE_TO_ACTIVITY:
        return STATE_TO_ACTIVITY[state_name]
    if "mopping" in state_name or "cleaning" in state_name:
        return "cleaning"
    return "idle"


def _charging(props: Any) -> Any:
    try:
        return props.status.is_battery_charging
    except Exception:
        name = _get(props, "status", "state_name")
        return None if name is None else name == "charging"


def _map_name(info: Any) -> str:
    return info.name or f"Map {info.map_flag}"


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def segments(props: Any) -> list[dict[str, Any]]:
    """The current map's rooms as ``[{"id", "name"}]``, in the vacuum's order.

    The ``rooms`` trait (the vacuum's room mapping with the names set in the app) first; when it has
    none, the rooms of the parsed map (``map_content.map_data.rooms``, keyed by segment number).
    """
    out = []
    for room in _get(props, "rooms", "rooms") or []:
        seg = getattr(room, "segment_id", None)
        if seg is None:
            continue
        out.append({"id": int(seg), "name": str(getattr(room, "name", None) or f"Room {seg}")})
    if out:
        return out
    map_rooms = _get(props, "map_content", "map_data", "rooms")
    if isinstance(map_rooms, dict):
        for number, room in sorted(map_rooms.items(), key=lambda kv: int(kv[0])):
            seg = getattr(room, "number", None)
            seg = int(number if seg is None else seg)
            out.append({"id": seg, "name": str(getattr(room, "name", None) or f"Room {seg}")})
    return out


def current_room(props: Any) -> str | None:
    """The room the parsed map places the robot in, by name; None without a map or a position."""
    data = _get(props, "map_content", "map_data")
    room = getattr(data, "vacuum_room", None) if data is not None else None
    if room is None:
        return None
    name = next((s["name"] for s in segments(props) if s["id"] == int(room)), None)
    return name or getattr(data, "vacuum_room_name", None) or f"Room {room}"


def segment_ids(params: Any) -> list[int]:
    """The room ids in ``app_segment_clean`` params: ``[16, 17]`` or ``[{"segments": [16, 17], "repeat": 1}]``."""
    items = params if isinstance(params, list) else [params]
    ids: list[int] = []
    for item in items:
        values = item.get("segments") if isinstance(item, dict) else item
        for v in values if isinstance(values, list) else [values]:
            try:
                ids.append(int(v))
            except (TypeError, ValueError) as exc:
                raise HubError(f"{SEGMENT_CLEAN} takes room ids (numbers), not {v!r}") from exc
    return ids


def _current_map_name(props: Any) -> str | None:
    info = _get(props, "maps", "current_map_info")
    if info is not None:
        return info.name or f"Map {info.map_flag}"
    flag = _get(props, "maps", "current_map")
    return None if flag is None else f"Map {flag}"


# key -> how to read the value from the device's v1 properties
SENSORS: dict[str, Any] = {
    "status": lambda p: _get(p, "status", "state_name"),
    "battery": lambda p: _get(p, "status", "battery"),
    "cleaning_time": lambda p: _get(p, "status", "clean_time"),
    "cleaning_area": lambda p: _get(p, "status", "square_meter_clean_area"),
    "vacuum_error": lambda p: _get(p, "status", "error_code_name"),
    "total_cleaning_time": lambda p: _get(p, "clean_summary", "clean_time"),
    "total_cleaning_area": lambda p: _get(p, "clean_summary", "square_meter_clean_area"),
    "total_cleaning_count": lambda p: _get(p, "clean_summary", "clean_count"),
    "last_clean_start": lambda p: _iso(_get(p, "clean_summary", "last_clean_record", "begin_datetime")),
    "last_clean_end": lambda p: _iso(_get(p, "clean_summary", "last_clean_record", "end_datetime")),
    "main_brush_time_left": lambda p: _get(p, "consumables", "main_brush_time_left"),
    "side_brush_time_left": lambda p: _get(p, "consumables", "side_brush_time_left"),
    "filter_time_left": lambda p: _get(p, "consumables", "filter_time_left"),
    "sensor_time_left": lambda p: _get(p, "consumables", "sensor_time_left"),
    "strainer_time_left": lambda p: _get(p, "consumables", "strainer_time_left"),
    "dust_collection_time_left": lambda p: _get(p, "consumables", "dust_collection_time_left"),
    "cleaning_brush_time_left": lambda p: _get(p, "consumables", "cleaning_brush_time_left"),
    "mop_roller_time_left": lambda p: _get(p, "consumables", "mop_roller_time_left"),
}
BINARY_SENSORS: dict[str, Any] = {
    "water_box_carriage_status": lambda p: _get(p, "status", "water_box_carriage_status"),
    "water_box_status": lambda p: _get(p, "status", "water_box_status"),
    "water_shortage": lambda p: _get(p, "status", "water_shortage_status"),
    "in_cleaning": lambda p: _get(p, "status", "in_cleaning"),
    "battery_charging": _charging,
}
SELECTS: dict[str, Any] = {
    "water_box_mode": lambda p: _get(p, "status", "water_mode_name"),
    "mop_mode": lambda p: _get(p, "status", "mop_route_name"),
    "cleaning_mode": lambda p: _get(p, "status", "current_cleaning_mode_name"),
    "selected_map": _current_map_name,
}
TIMES: dict[str, Any] = {
    "dnd_start_time": lambda p: _hhmm(_get(p, "dnd", "start_hour"), _get(p, "dnd", "start_minute")),
    "dnd_end_time": lambda p: _hhmm(_get(p, "dnd", "end_hour"), _get(p, "dnd", "end_minute")),
}


class RoborockDriver(Driver):
    platform = "roborock"
    poll_interval = 30.0

    def __init__(self, hub, entry) -> None:
        super().__init__(hub, entry)
        self.manager: Any = None
        self.devices: dict[str, Any] = {}  # lower-cased duid -> RoborockDevice
        self._slow_at: dict[str, float] = {}
        self._online: dict[str, bool] = {}
        self._unsubs: list[Any] = []
        self._tokens = CameraTokens()
        #: duid -> (monotonic time, UTC time) the current map was last drawn.
        self._map_drawn: dict[str, tuple[float, datetime]] = {}
        #: duid -> monotonic time of the last attempt to draw it (successful or not).
        self._map_tried: dict[str, float] = {}
        #: (duid, trait) pairs whose refresh failure was already logged as a warning.
        self._warned: set[tuple[str, str]] = set()

    # -- setup ---------------------------------------------------------------
    async def _create_manager(self) -> Any:
        if create_device_manager is None:
            raise SetupError("python-roborock is not installed")
        data = self.entry.data
        params = UserParams(username=data["username"], user_data=UserData.from_dict(data["user_data"]),
                            base_url=data.get("base_url"))
        return await create_device_manager(params, cache=InMemoryCache())

    async def async_setup(self) -> None:
        try:
            self.manager = await asyncio.wait_for(self._create_manager(), SETUP_TIMEOUT)
        except RoborockInvalidCredentials as exc:
            raise AuthRequired("Roborock no longer accepts the stored sign-in; sign in to the account again",
                               needs="login") from exc
        except RoborockException as exc:
            self.log.error("Roborock cloud login with the stored token failed for %s: %s "
                           "(if this persists the account must be signed in again)", self.entry.title, exc)
            raise
        except TimeoutError as exc:
            raise DeviceUnavailable("Roborock cloud did not answer in time") from exc
        devices = await self.manager.get_devices()
        self.devices = {d.duid.lower(): d for d in devices if getattr(d, "v1_properties", None) is not None}
        if not self.devices:
            raise HubError("no supported Roborock vacuum on this account")
        for duid, dev in self.devices.items():
            try:
                status = dev.v1_properties.status
            except Exception:
                status = None
            if status is not None:
                with contextlib.suppress(Exception):
                    self._unsubs.append(status.add_update_listener(lambda d=duid: self.publish_device(d)))
            await self.refresh_device(duid, slow=True)

    async def async_unload(self) -> None:
        for unsub in self._unsubs:
            with contextlib.suppress(Exception):
                unsub()
        self._unsubs.clear()
        if self.manager is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(self.manager.close(), 10)

    async def async_poll(self) -> None:
        for duid in list(self.devices):
            slow = time.monotonic() >= self._slow_at.get(duid, 0)
            await self.refresh_device(duid, slow=slow)

    async def refresh_device(self, duid: str, slow: bool = False) -> None:
        props = self.devices[duid].v1_properties
        try:
            await asyncio.wait_for(props.status.refresh(), COMMAND_TIMEOUT)
        except Exception as exc:
            if self._online.get(duid, True):
                self.log.warning("Roborock %s did not answer: %s", duid, exc)
            self._online[duid] = False
            self.mark_unavailable(self.device_entities(duid))
            return
        if not self._online.get(duid, False):
            self.confirm_device_info(duid)
        self._online[duid] = True
        if slow:
            self._slow_at[duid] = time.monotonic() + SLOW_REFRESH_S
            for name in ("consumables", "clean_summary", "sound_volume", "dnd", "maps", "rooms"):
                trait = getattr(props, name, None)
                if trait is None:
                    continue
                try:
                    await asyncio.wait_for(trait.refresh(), COMMAND_TIMEOUT)
                except Exception as exc:  # one slow trait must not hide the status
                    if name == "rooms" and (duid, name) not in self._warned:
                        # Without the room mapping room cleaning falls back to the map's rooms (or none).
                        self._warned.add((duid, name))
                        self.log.warning("Roborock %s did not send its room mapping: %s", duid, exc)
                    else:
                        self.log.debug("Roborock %s %s refresh failed: %s", duid, name, exc)
        self.publish_device(duid)
        if self._map_due(duid, props):
            await self.draw_map(duid)

    def _map_due(self, duid: str, props: Any) -> bool:
        """Draw the map once the vacuum answers, then again while it cleans (HA refreshes it then)."""
        if getattr(props, "map_content", None) is None or not self._has_map_image(duid):
            return False
        now = time.monotonic()
        tried = self._map_tried.get(duid)
        if tried is not None and now - tried < MAP_REFRESH_S:
            return False
        if duid not in self._map_drawn:
            return True
        return activity(_get(props, "status", "state_name")) in ("cleaning", "returning")

    def _has_map_image(self, duid: str) -> bool:
        return any(e.domain == "image" and self.split(e) == ("map", duid) for e in self.entities)

    async def draw_map(self, duid: str) -> bool:
        """Ask the vacuum for the map it is on now; publish its images. Never raises."""
        props = self.devices[duid].v1_properties
        trait = getattr(props, "map_content", None)
        if trait is None:
            return False
        self._map_tried[duid] = time.monotonic()
        try:
            await asyncio.wait_for(trait.refresh(), COMMAND_TIMEOUT)
        except Exception as exc:
            self.log.info("Roborock %s did not send its map: %s", duid, exc)
            return False
        if not getattr(trait, "image_content", None):
            return False
        self._map_drawn[duid] = (time.monotonic(), datetime.now(UTC))
        self.publish_device(duid)  # the images' state and the current room
        return True

    # -- entities ------------------------------------------------------------
    def split(self, entity: EntityEntry) -> tuple[str, str] | None:
        """unique_id -> (key, duid); key '' is the vacuum, 'map' an image."""
        uid = entity.unique_id.lower()
        for duid in self.devices:
            if uid == duid:
                return "", duid
            if uid.startswith(duid + "_map_"):
                return "map", duid
            if uid.endswith("_" + duid):
                return uid[: -len(duid) - 1], duid
        return None

    def device_entities(self, duid: str) -> list[EntityEntry]:
        return [e for e in self.entities if (s := self.split(e)) is not None and s[1] == duid]

    def publish_device(self, duid: str) -> None:
        if not self._online.get(duid, False):
            return
        props = self.devices[duid].v1_properties
        for ent in self.device_entities(duid):
            key = self.split(ent)[0]  # type: ignore[index]
            try:
                self.publish_entity(ent, key, props)
            except Exception:
                self.log.exception("publishing %s failed", ent.entity_id)

    def confirm_device_info(self, duid: str) -> None:
        """Model, firmware and serial as the account's device record has them."""
        dev = self.devices.get(duid)
        ents = self.device_entities(duid)
        if dev is None or not ents:
            return
        product = getattr(dev, "product", None)
        info = getattr(dev, "device_info", None)
        for dev_id in {e.device_id for e in ents if e.device_id}:
            self.confirm_device(dev_id, manufacturer="Roborock", model=getattr(product, "model", None),
                                sw_version=getattr(info, "fv", None), serial_number=getattr(info, "sn", None),
                                identifiers=[["roborock", getattr(dev, "duid", duid)]])

    @staticmethod
    def _options(key: str, props: Any) -> list[str]:
        """A select's options from the device's own mappings."""
        status = props.status
        if key == "water_box_mode":
            return list((_get(status, "water_mode_mapping") or {}).values())
        if key == "mop_mode":
            return list((_get(status, "mop_route_mapping") or {}).values())
        if key == "cleaning_mode":
            current = _get(status, "current_cleaning_mode_name")
            known = [m for m in (_get(status, "cleaning_mode_options") or [])]
            names = [getattr(m, "value", m) for m in known]
            return names or ([current] if current else [])
        if key == "selected_map":
            return [info.name or f"Map {info.map_flag}" for info in _get(props, "maps", "map_info") or []]
        return []

    def publish_entity(self, ent: EntityEntry, key: str, props: Any) -> None:
        attrs: dict[str, Any] = {}
        if ent.domain == "vacuum" and key == "":
            status = _get(props, "status")
            speeds = list((_get(status, "fan_speed_mapping") or {}).values()) or [
                getattr(m, "value", m) for m in _get(status, "fan_speed_options") or []]
            segs = segments(props)
            attrs.update({
                "fan_speed_list": speeds,
                "battery_level": _get(status, "battery"),
                "fan_speed": _get(status, "fan_speed_name"),
                "supported_features": VACUUM_FEATURES,
                "segments": segs,
            })
            current_room_id = None
            map_data = _get(props, "map_content", "map_data")
            if map_data is not None:
                room = getattr(map_data, "vacuum_room", None)
                if room is not None:
                    try:
                        current_room_id = int(room)
                    except (TypeError, ValueError):
                        current_room_id = None
            attrs["current_room_id"] = current_room_id
            resolved_room = None
            if current_room_id is not None:
                vr = getattr(self.hub, "vacuum_rooms", None)
                area_id = None
                if vr is not None:
                    area_id = vr.area_for_segment(ent.entity_id, current_room_id)
                if area_id is not None and hasattr(self.hub, "areas"):
                    area = self.hub.areas.get(area_id)
                    if area is not None and getattr(area, "name", None):
                        resolved_room = area.name
                if resolved_room is None:
                    for s in segs:
                        if int(s["id"]) == current_room_id:
                            resolved_room = s.get("name")
                            break
            attrs["current_room"] = resolved_room
            self.publish(ent, activity(_get(status, "state_name")), attrs)
        elif ent.domain == "sensor" and key in SENSORS:
            attrs.update(SENSOR_INFO.get(key, {}))
            if key == "status":
                attrs["options"] = sorted(STATE_TO_ACTIVITY)
            value = SENSORS[key](props)
            self.publish(ent, UNKNOWN if value is None else value, attrs)
        elif ent.domain == "sensor" and key == "current_room":
            names = [s["name"] for s in segments(props)]
            if names:
                attrs.update({"device_class": "enum", "options": names})
            room = current_room(props)
            self.publish(ent, UNKNOWN if room is None else room, attrs)
        elif ent.domain == "binary_sensor" and key in BINARY_SENSORS:
            self.publish(ent, _bool(BINARY_SENSORS[key](props)), attrs)
        elif ent.domain == "select" and key in SELECTS:
            attrs["options"] = self._options(key, props)
            value = SELECTS[key](props)
            self.publish(ent, UNKNOWN if value is None else value, attrs)
        elif ent.domain == "number" and key == "volume":
            attrs.update({"min": 0, "max": 100, "step": 1, "mode": "slider", "unit_of_measurement": "%"})
            value = _get(props, "sound_volume", "volume")
            self.publish(ent, UNKNOWN if value is None else value, attrs)
        elif ent.domain == "switch" and key == "dnd_switch":
            enabled = _get(props, "dnd", "enabled")
            self.publish(ent, _bool(None if enabled is None else enabled == 1), attrs)
        elif ent.domain == "time" and key in TIMES:
            value = TIMES[key](props)
            self.publish(ent, UNKNOWN if value is None else value, attrs)
        elif ent.domain == "image" and key == "map":
            self.publish_map(ent, props)
        else:
            self.mark_unavailable([ent])

    # -- map images (HA's image entity) ------------------------------------------
    def access_tokens(self, entity_id: str) -> list[str]:
        return self._tokens.valid(entity_id)

    def publish_map(self, ent: EntityEntry, props: Any = None) -> None:
        if self._tokens.due(ent.entity_id):
            self._tokens.rotate(ent.entity_id)
        token = self._tokens.current(ent.entity_id)
        split = self.split(ent)
        drawn = None
        if split is not None and split[1] in self.devices:
            props = props if props is not None else self.devices[split[1]].v1_properties
            with contextlib.suppress(ServiceNotFound):
                if self._is_current(self._map_info(ent, props), props):
                    drawn = self._map_drawn.get(split[1])
        self.publish(ent, drawn[1].isoformat() if drawn else UNKNOWN, {
            "access_token": token, "entity_picture": f"/api/image_proxy/{ent.entity_id}?token={token}",
        })

    def _map_info(self, ent: EntityEntry, props: Any) -> Any:
        """The saved map an image entity shows (its unique_id ends in the map's name, as HA wrote it).

        No name after ``_map_`` (an older HA format) means the map the vacuum is on now.
        """
        wanted = _slug(ent.unique_id.split("_map_", 1)[1]) if "_map_" in ent.unique_id else ""
        current = _get(props, "maps", "current_map")
        infos = _get(props, "maps", "map_info") or []
        if not wanted:
            info = next((i for i in infos if current is not None and i.map_flag == current), None)
            info = info or _get(props, "maps", "current_map_info")
            if info is not None:
                return info
            if current is not None:
                return SimpleNamespace(name=None, map_flag=current)
            raise ServiceNotFound(f"{ent.entity_id} shows the current map, and the vacuum has not said which it is")
        for info in infos:
            if wanted in (_slug(_map_name(info)), _slug(str(info.map_flag))):
                return info
        raise ServiceNotFound(f"{ent.entity_id} names a map this vacuum does not have")

    @staticmethod
    def _is_current(info: Any, props: Any) -> bool:
        current = _get(props, "maps", "current_map")
        if current is None:  # a vacuum that never said which map it is on has one map
            return True
        return info.map_flag == current

    async def async_image(self, entity: EntityEntry) -> tuple[bytes, str]:
        """The map picture (PNG) for an image entity."""
        split = self.split(entity)
        if split is None or split[0] != "map" or entity.domain != "image":
            raise ServiceNotFound(f"{entity.entity_id} is not a Roborock map")
        duid = split[1]
        if not self._online.get(duid, False):
            raise DeviceUnavailable("the vacuum is not answering")
        props = self.devices[duid].v1_properties
        info = self._map_info(entity, props)
        if self._is_current(info, props):
            trait = getattr(props, "map_content", None)
            if trait is None:
                raise ServiceNotFound("this version of python-roborock cannot draw the map")
            drawn = self._map_drawn.get(duid)
            if drawn is None or time.monotonic() - drawn[0] >= MAP_REFRESH_S or not trait.image_content:
                self._map_tried[duid] = time.monotonic()
                try:
                    await asyncio.wait_for(trait.refresh(), COMMAND_TIMEOUT)
                except Exception as exc:
                    raise DeviceUnavailable(f"the vacuum did not send its map: {exc}") from exc
                if trait.image_content:
                    self._map_drawn[duid] = (time.monotonic(), datetime.now(UTC))
                    self.publish_device(duid)
            image = trait.image_content
        else:
            content = (_get(props, "home", "home_map_content") or {}).get(info.map_flag)
            image = getattr(content, "image_content", None)
            if not image:
                raise DeviceUnavailable(f"the vacuum only sends the map it is on now; switch it to "
                                        f"{_map_name(info)!r} to see this one")
        if not image:
            raise DeviceUnavailable("the vacuum sent an empty map")
        return bytes(image), "image/png"

    # -- services ------------------------------------------------------------
    async def _send(self, props: Any, command: str, params: Any = None) -> Any:
        try:
            return await asyncio.wait_for(props.command.send(command, params=params), COMMAND_TIMEOUT)
        except TimeoutError as exc:
            raise DeviceUnavailable(f"vacuum did not answer {command}") from exc
        except RoborockException as exc:
            raise DeviceUnavailable(f"vacuum refused {command}: {exc}") from exc

    async def async_call(self, entity: EntityEntry, domain: str, service: str, data: dict[str, Any]) -> Any:
        split = self.split(entity)
        if split is None:
            raise ServiceNotFound(f"cannot map {entity.entity_id} to a Roborock device")
        key, duid = split
        props = self.devices[duid].v1_properties
        result: Any = None
        if entity.domain == "vacuum" and key == "":
            if service == "clean_area":
                result = await self._clean_area_call(props, entity, data)
            else:
                result = await self._vacuum_call(props, service, data)
        elif entity.domain == "select" and service == "select_option":
            await self._select(props, key, str(data.get("option", "")))
        elif entity.domain == "number" and key == "volume" and service == "set_value":
            await asyncio.wait_for(props.sound_volume.set_volume(int(float(data["value"]))), COMMAND_TIMEOUT)
        elif entity.domain == "switch" and key == "dnd_switch" and service in ("turn_on", "turn_off", "toggle"):
            on = service == "turn_on" or (service == "toggle" and _get(props, "dnd", "enabled") != 1)
            await asyncio.wait_for(props.dnd.enable() if on else props.dnd.disable(), COMMAND_TIMEOUT)
        elif entity.domain == "time" and key in TIMES and service == "set_value":
            await self._set_dnd_time(props, key, data.get("time"))
        else:
            raise ServiceNotFound(f"roborock cannot run {domain}.{service} on {entity.entity_id}")
        await self.refresh_device(duid, slow=entity.domain != "vacuum")
        return result

    async def _vacuum_call(self, props: Any, service: str, data: dict[str, Any]) -> Any:
        if service in VACUUM_COMMANDS:
            return await self._send(props, VACUUM_COMMANDS[service])
        if service == "set_fan_speed":
            wanted = str(data.get("fan_speed", ""))
            mapping = _get(props, "status", "fan_speed_mapping") or {}
            codes = {name: code for code, name in mapping.items()}
            if wanted not in codes:
                raise HubError(f"fan_speed must be one of {sorted(codes)}")
            return await self._send(props, "set_custom_mode", [codes[wanted]])
        if service == "send_command":
            command = data.get("command")
            if not command:
                raise HubError("send_command needs a command")
            if command == SEGMENT_CLEAN:
                ids = segment_ids(data.get("params"))
                known = {s["id"] for s in segments(props)}
                if not ids:
                    raise HubError(f"{SEGMENT_CLEAN} needs at least one room")
                if not known:
                    raise DeviceUnavailable("the vacuum has not said which rooms its map has yet")
                if unknown := sorted(set(ids) - known):
                    rooms = ", ".join(f"{s['id']} ({s['name']})" for s in segments(props))
                    raise HubError(f"this map has no room {', '.join(map(str, unknown))}; its rooms are {rooms}")
            return await self._send(props, str(command), data.get("params"))
        raise ServiceNotFound(f"roborock cannot run vacuum.{service}")

    async def _clean_area_call(self, props: Any, entity: EntityEntry, data: dict[str, Any]) -> Any:
        """``vacuum.clean_area``: clean the segments that back named areas/rooms.

        Accepts ``area_id``, ``area_ids``, ``room``, ``rooms``, ``segments``,
        ``exclude_occupied`` and ``repeat`` (1..3). Resolves segments through
        ``hub.vacuum_rooms.resolve_segments`` then runs ``app_segment_clean``.
        """
        vr = getattr(self.hub, "vacuum_rooms", None)
        if vr is None:
            raise HubError("vacuum room mapping is not available on this hub")
        area_ids = list(data.get("area_ids") or [])
        if data.get("area_id") is not None:
            area_ids.append(str(data.get("area_id")))
        rooms = list(data.get("rooms") or [])
        if data.get("room") is not None:
            rooms.append(str(data.get("room")))
        seg_ids = list(data.get("segments") or [])
        try:
            repeat = int(data.get("repeat", 1))
        except (TypeError, ValueError) as exc:
            raise HubError("repeat must be 1, 2 or 3") from exc
        if repeat < 1 or repeat > 3:
            raise HubError("repeat must be 1, 2 or 3")
        exclude_occupied = bool(data.get("exclude_occupied", False))
        resolved = vr.resolve_segments(
            entity.entity_id,
            area_ids=area_ids or None,
            rooms=rooms or None,
            segments=seg_ids or None,
            exclude_occupied=exclude_occupied,
        )
        ids = resolved["segment_ids"]
        wrong = resolved.get("wrong_floor_rooms") or []
        if wrong and not ids:
            vac_floor = wrong[0].get("vacuum_floor")
            named = ", ".join(f"{w.get('name')} ({w.get('room_floor')})" for w in wrong)
            raise HubError(
                f"{entity.entity_id} is on the {vac_floor} floor, so I did not start it for {named}."
            )
        if not ids:
            detail = "clean_area resolved no segments"
            unmapped = resolved["unmapped_rooms"]
            if unmapped:
                detail += f"; unmapped rooms: {', '.join(unmapped)}"
            elif resolved["skipped_occupied"]:
                detail += f"; all areas occupied: {', '.join(resolved['skipped_occupied'])}"
            raise HubError(detail)
        known = {s["id"] for s in segments(props)}
        if unknown := sorted(set(ids) - known):
            rooms_desc = ", ".join(f"{s['id']} ({s['name']})" for s in segments(props))
            raise HubError(f"this map has no room {', '.join(map(str, unknown))}; its rooms are {rooms_desc}")
        return await self._send(props, SEGMENT_CLEAN, [{"segments": ids, "repeat": repeat}])

    async def _set_dnd_time(self, props: Any, key: str, value: Any) -> None:
        """``time.set_value`` on the do-not-disturb start or end: the device takes the whole window at once."""
        m = re.fullmatch(r"(\d{1,2}):(\d{2})(?::\d{2})?", str(value or "").strip())
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise HubError(f"time must be HH:MM or HH:MM:SS, not {value!r}")
        if DnDTimer is None:
            raise HubError("python-roborock is not installed")
        dnd = props.dnd
        window = {"start_hour": dnd.start_hour, "start_minute": dnd.start_minute,
                  "end_hour": dnd.end_hour, "end_minute": dnd.end_minute}
        side = "start" if key == "dnd_start_time" else "end"
        window[f"{side}_hour"], window[f"{side}_minute"] = int(m.group(1)), int(m.group(2))
        if any(v is None for v in window.values()):
            raise DeviceUnavailable("the vacuum has not said its do-not-disturb window yet")
        await asyncio.wait_for(dnd.set_dnd_timer(DnDTimer(**window, enabled=dnd.enabled)), COMMAND_TIMEOUT)

    async def _select(self, props: Any, key: str, option: str) -> None:
        status = props.status
        if key == "water_box_mode":
            codes = {name: code for code, name in (_get(status, "water_mode_mapping") or {}).items()}
            if option not in codes:
                raise HubError(f"option must be one of {sorted(codes)}")
            await self._send(props, "set_water_box_custom_mode", [codes[option]])
        elif key == "mop_mode":
            codes = {name: code for code, name in (_get(status, "mop_route_mapping") or {}).items()}
            if option not in codes:
                raise HubError(f"option must be one of {sorted(codes)}")
            await self._send(props, "set_mop_mode", [codes[option]])
        elif key == "cleaning_mode":
            await asyncio.wait_for(status.set_cleaning_mode(option), COMMAND_TIMEOUT)
        elif key == "selected_map":
            for info in _get(props, "maps", "map_info") or []:
                if option in (info.name, f"Map {info.map_flag}"):
                    await asyncio.wait_for(props.maps.set_current_map(info.map_flag), COMMAND_TIMEOUT)
                    return
            raise HubError(f"no map named {option!r}")
        else:
            raise ServiceNotFound(f"roborock cannot set {key}")
