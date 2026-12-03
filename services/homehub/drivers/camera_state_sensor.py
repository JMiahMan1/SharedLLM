"""The driver behind the camera state sensors (``camera_state_sensor.py``).

It creates one binary sensor per configured sensor, takes a snapshot on the
driver's poll (30 s) and on the camera's own motion events, and publishes on or
off (open or closed) with what it saw. When the camera is the visual twin of a
wired contact, a disagreement that lasts a day sends the admins one notice.
"""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from services.homehub import camera_state_sensor as css
from services.homehub.core import UNAVAILABLE, UNKNOWN, DeviceUnavailable, Driver, EntityEntry

#: A camera frame can take a few seconds over Wi-Fi; the runtime's poll timeout else applies.
FRAME_TIMEOUT_S = 20.0


async def camera_image(hub: Any, camera_entity_id: str) -> bytes:
    """One JPEG from a camera through the camera driver's snapshot contract."""
    entity = hub.entities.get(camera_entity_id)
    if entity is None or entity.disabled_by:
        raise DeviceUnavailable("the camera is not in the registry")
    driver = hub._driver_for(entity)
    if driver is None or not hasattr(driver, "async_camera_image"):
        raise DeviceUnavailable("the camera has no picture")
    image = await asyncio.wait_for(driver.async_camera_image(entity), FRAME_TIMEOUT_S)
    if not image:
        raise DeviceUnavailable("the camera returned no picture")
    return bytes(image)


async def detect_sensor(hub: Any, sensor: dict[str, Any], references: list[tuple[css.Reference, Any]],
                        *, when: datetime | None = None) -> css.Detection:
    """One detection for a configured sensor, from its camera and references."""
    if not references:
        return css.Detection("unknown", reason="no reference images")
    try:
        jpeg = await camera_image(hub, sensor["camera_entity_id"])
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        return css.Detection("unknown", reason=f"camera offline: {exc}")
    try:
        frame = await asyncio.to_thread(css.grey_array, jpeg, sensor["region"])
    except Exception as exc:
        return css.Detection("unknown", reason=f"the picture could not be read: {exc}")
    return css.classify(frame, references)


class CameraStateSensorDriver(Driver):
    """Watches the cameras its configured sensors name."""

    platform = css.DOMAIN
    poll_interval = css.DEFAULT_POLL_S
    #: Live detail that churns with every snapshot: the state and the reason are the history.
    unrecorded_attributes = frozenset({"confidence", "scores", "matched_reference", "last_snapshot_time"})

    def __init__(self, hub: Any, entry: Any) -> None:
        super().__init__(hub, entry)
        self._sensors: dict[str, dict[str, Any]] = {}
        self._references: dict[str, list[tuple[css.Reference, Any]]] = {}
        self._debouncers: dict[str, css.Debouncer] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._next_due: dict[str, float] = {}
        self._last: dict[str, dict[str, Any]] = {}
        self._tasks: set[asyncio.Task] = set()
        self._unsub = None

    # -- lifecycle -----------------------------------------------------------------
    def _load(self) -> None:
        self._sensors = css.sensors_from(self.entry.options)
        self._references = {}
        for sensor_id, sensor in self._sensors.items():
            refs = css.references_from(sensor)
            self._references[sensor_id] = css.reference_arrays(self.hub, sensor_id, refs)
        self._debouncers = {sid: css.Debouncer(sensor.get("debounce_checks", css.DEFAULT_DEBOUNCE_CHECKS))
                            for sid, sensor in self._sensors.items()}

    async def async_setup(self) -> None:
        self._load()
        wanted = {sid: self._ensure_entity(sid, sensor) for sid, sensor in self._sensors.items()}
        self._drop_stale(set(wanted.values()))
        self._unsub = self.hub.bus.subscribe(self._on_state_changed, "state_changed")
        now = asyncio.get_running_loop().time()
        for sensor_id, sensor in self._sensors.items():
            if sensor.get("enabled", True):
                self._next_due[sensor_id] = now + float(sensor.get("poll_interval", css.DEFAULT_POLL_S))
                self._spawn(self.detect_now(sensor_id))

    async def async_unload(self) -> None:
        if self._unsub is not None:
            self._unsub()
            self._unsub = None
        for task in list(self._tasks):
            task.cancel()
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)
        self._tasks.clear()

    async def async_poll(self) -> None:
        loop = asyncio.get_running_loop()
        now = loop.time()
        for sensor_id, sensor in self._sensors.items():
            if not sensor.get("enabled", True):
                continue
            due = self._next_due.get(sensor_id, 0.0)
            if now < due:
                continue
            interval = float(sensor.get("poll_interval", css.DEFAULT_POLL_S))
            self._next_due[sensor_id] = now + interval
            await self.detect_now(sensor_id)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # -- entities --------------------------------------------------------------------
    def _ensure_entity(self, sensor_id: str, sensor: dict[str, Any]) -> EntityEntry:
        unique_id = f"{sensor_id}:visual"
        entity = self.registry_entity("binary_sensor", unique_id)
        device_class = sensor.get("device_class", "door")
        if entity is not None:
            changed = False
            if entity.device_class != device_class:
                entity.device_class, entity.original_device_class, changed = device_class, device_class, True
            if entity.original_name != f"{sensor['name']} visual":
                entity.original_name, changed = f"{sensor['name']} visual", True
            if changed:
                self.hub._save("entity", entity)
            return entity
        from services.homehub.flows import free_entity_id, slugify

        base = slugify(f"{sensor['name']} visual")
        body = free_entity_id(self.hub, "binary_sensor", base, set())
        entity = EntityEntry(entity_id=body, platform=css.DOMAIN, unique_id=unique_id,
                             config_entry_id=self.entry.entry_id,
                             original_name=f"{sensor['name']} visual",
                             device_class=device_class, original_device_class=device_class)
        self.hub.entities[body] = entity
        self.hub._save("entity", entity)
        self.hub.bus.fire("entity_registry_updated", {"action": "create", "entity_id": body})
        self.log.info("%s: registered %s (%s)", self.entry.title, body, unique_id)
        return entity

    def _drop_stale(self, wanted: set[str]) -> None:
        for entity in list(self.hub.entities.values()):
            if entity.config_entry_id != self.entry.entry_id or entity.platform != css.DOMAIN:
                continue
            if entity.entity_id in wanted:
                continue
            self.hub.entities.pop(entity.entity_id, None)
            if self.hub.store is not None:
                self.hub.store._exec("DELETE FROM entities WHERE entity_id=?", (entity.entity_id,))
            self.hub.states.remove(entity.entity_id)
            self.hub.bus.fire("entity_registry_updated", {"action": "remove", "entity_id": entity.entity_id})
            self.log.info("%s: removed %s", self.entry.title, entity.entity_id)

    # -- detection -------------------------------------------------------------------
    async def detect_now(self, sensor_id: str) -> dict[str, Any] | None:
        """Take one snapshot and publish what it shows; None for an unknown sensor."""
        sensor = self._sensors.get(sensor_id)
        if sensor is None:
            return None
        lock = self._locks.setdefault(sensor_id, asyncio.Lock())
        if lock.locked():
            return self._last.get(sensor_id)
        async with lock:
            when = datetime.now(UTC)
            detection = await detect_sensor(self.hub, sensor, self._references.get(sensor_id, []))
            return await self._publish(sensor_id, sensor, detection, when)

    async def _publish(self, sensor_id: str, sensor: dict[str, Any],
                       detection: css.Detection, when: datetime) -> dict[str, Any]:
        debouncer = self._debouncers.setdefault(
            sensor_id, css.Debouncer(sensor.get("debounce_checks", css.DEFAULT_DEBOUNCE_CHECKS)))
        state, reason = debouncer.feed(detection)
        entity = self._ensure_entity(sensor_id, sensor)
        attrs: dict[str, Any] = {
            "camera_entity_id": sensor["camera_entity_id"],
            "region": sensor["region"],
            "last_snapshot_time": when.isoformat(),
            "confidence": detection.confidence,
            "scores": detection.scores,
            "device_class": sensor.get("device_class", "door"),
        }
        if detection.state != "unknown":
            attrs["matched_reference"] = detection.matched_label
        if reason:
            attrs["reason"] = reason
        if sensor.get("twin_sensor_entity_id"):
            attrs["wired_sensor"] = sensor["twin_sensor_entity_id"]
        published = {"open": "on", "closed": "off"}.get(state, UNKNOWN)
        self.publish(entity, published, attrs)
        result = {"sensor_id": sensor_id, "entity_id": entity.entity_id, "state": state,
                  "detection": detection.to_dict(), "reason": reason,
                  "last_snapshot_time": when.isoformat()}
        self._last[sensor_id] = result
        if state in css.LABELS:
            await self._check_twin(sensor_id, sensor, state)
        return result

    async def _check_twin(self, sensor_id: str, sensor: dict[str, Any], state: str) -> None:
        twin = sensor.get("twin_sensor_entity_id")
        if not twin:
            return
        twin_state = self.hub.states.get(twin)
        if twin_state is None or twin_state.state == UNAVAILABLE:
            return
        wired = css.binary_label(twin_state.state)
        if not css.check_stuck(self.hub.store, sensor_id, state, wired):
            return
        await self._notify_stuck(sensor, state, wired or "unknown")

    async def _notify_stuck(self, sensor: dict[str, Any], camera_state: str, wired_state: str) -> None:
        from services.common import notify

        name = sensor.get("name") or "A door"
        title = f"{name}: camera and wired sensor disagree"
        body = (f"The camera sees the door {camera_state}, but the wired sensor has read {wired_state} for over a day. "
                "The contact may be stuck; check its wiring.")
        try:
            payload = notify.notice("@admins", "admin", title, body, link=notify.link("devices", hash="devices"),
                                    priority=3, tag=f"admin:camera-state-{css.DOMAIN}",
                                    once=f"homehub:{css.DOMAIN}:stuck:{sensor.get('name')}", kind="admin",
                                    audience="parents")
            await notify.send(payload)
        except Exception:
            self.log.warning("could not tell the admins that %s disagrees with its wired sensor", name)

    # -- motion events ----------------------------------------------------------------
    def _is_motion_for(self, camera_entity_id: str, entity: EntityEntry, attributes: dict[str, Any]) -> bool:
        if ((entity.domain != "binary_sensor" or entity.device_class != "motion")
                and attributes.get("device_class") != "motion"):
            return False
        if attributes.get("camera") == camera_entity_id:
            return True
        return bool(entity.unique_id and entity.unique_id.startswith(f"{camera_entity_id}:"))

    def _on_state_changed(self, event: str, data: dict[str, Any]) -> None:
        if event != "state_changed":
            return
        new_state = data.get("new_state")
        if new_state is None or str(new_state.state) != "on":
            return
        entity = self.hub.entities.get(new_state.entity_id)
        if entity is None:
            return
        for sensor_id, sensor in self._sensors.items():
            if not sensor.get("enabled", True):
                continue
            if self._is_motion_for(sensor["camera_entity_id"], entity, new_state.attributes or {}):
                self._spawn(self.detect_now(sensor_id))
