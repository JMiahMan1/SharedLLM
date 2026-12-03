"""Admin settings for camera state sensors (``camera_state_sensor.py``), for admins.

| Route | What |
|---|---|
| ``GET /hub/camera-state-sensors`` | The sensors, every camera and wired contact, limits and defaults |
| ``POST /hub/camera-state-sensors`` | Add a sensor (name, camera, region and the rest) |
| ``PUT /hub/camera-state-sensors/{sensor_id}`` | Change one; a new camera or region forgets its references |
| ``DELETE /hub/camera-state-sensors/{sensor_id}`` | Remove it and its reference pictures |
| ``POST /hub/camera-state-sensors/{sensor_id}/references`` | Capture a labelled reference from the live picture |
| ``DELETE /hub/camera-state-sensors/{sensor_id}/references/{ref_id}`` | Forget one reference |
| ``POST /hub/camera-state-sensors/{sensor_id}/detect`` | One detection now, for the live preview |

The last sensor removed also removes the integration entry. References live in
``<data>/camera-state-sensors/<sensor>/`` and never leave the box.
"""
from __future__ import annotations

import asyncio
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from services.homehub import camera_state_sensor as css
from services.homehub.auth import Auth, Principal, bearer
from services.homehub.core import UNAVAILABLE, ConfigEntry

#: Binary sensor device classes a wired door contact may carry.
CONTACT_CLASSES = ("door", "garage_door", "opening", "window")


def build_router(runtime: Any, auth: Auth) -> APIRouter:
    router = APIRouter()
    hub = runtime.hub

    def admin(request: Request) -> Principal:
        token = bearer(request.headers.get("authorization")) or request.headers.get("x-internal-secret")
        principal = auth.authenticate(token)
        if principal is None or not principal.is_admin:
            raise HTTPException(401, detail="Unauthorized")
        return principal

    def entry_of() -> ConfigEntry | None:
        return next((e for e in hub.config_entries.values() if e.domain == css.DOMAIN), None)

    def camera_ids() -> list[str]:
        return [e.entity_id for e in hub.entities.values() if e.domain == "camera" and not e.disabled_by]

    def twin_ids() -> list[str]:
        return [e.entity_id for e in hub.entities.values()
                if e.domain == "binary_sensor" and not e.disabled_by
                and (e.device_class in CONTACT_CLASSES or e.original_device_class in CONTACT_CLASSES)]

    def camera_name(entity_id: str) -> str:
        entity = hub.entities.get(entity_id)
        return hub.friendly_name(entity) if entity is not None else entity_id

    def entity_for(sensor_id: str):
        unique_id = f"{sensor_id}:visual"
        return next((e for e in hub.entities.values()
                     if e.platform == css.DOMAIN and e.config_entry_id == (entry_of().entry_id if entry_of() else None)
                     and str(e.unique_id) == unique_id), None)

    def current_of(sensor_id: str) -> dict[str, Any] | None:
        entity = entity_for(sensor_id)
        if entity is None:
            return None
        state = hub.states.get(entity.entity_id)
        if state is None:
            return None
        label = {"on": "open", "off": "closed"}.get(state.state, "unknown")
        return {"state": label, "confidence": state.attributes.get("confidence"),
                "matched_reference": state.attributes.get("matched_reference"),
                "last_snapshot_time": state.attributes.get("last_snapshot_time"),
                "reason": state.attributes.get("reason"),
                "state_text": state.state}

    def sensor_row(sensor_id: str, sensor: dict[str, Any]) -> dict[str, Any]:
        references = []
        for reference in css.references_from(sensor):
            row = reference.to_dict()
            row["thumbnail"] = css.thumbnail_data_url(hub, sensor_id, reference)
            references.append(row)
        entity = entity_for(sensor_id)
        return {
            "id": sensor_id,
            "name": sensor.get("name"),
            "entity_id": entity.entity_id if entity is not None else None,
            "camera_entity_id": sensor.get("camera_entity_id"),
            "camera_name": camera_name(str(sensor.get("camera_entity_id") or "")),
            "region": sensor.get("region"),
            "twin_sensor_entity_id": sensor.get("twin_sensor_entity_id"),
            "poll_interval": sensor.get("poll_interval", css.DEFAULT_POLL_S),
            "debounce_checks": sensor.get("debounce_checks", css.DEFAULT_DEBOUNCE_CHECKS),
            "device_class": sensor.get("device_class", "door"),
            "enabled": sensor.get("enabled", True),
            "references": references,
            "current": current_of(sensor_id),
        }

    def sensors_of(entry: ConfigEntry | None) -> dict[str, dict[str, Any]]:
        return css.sensors_from(entry.options) if entry is not None else {}

    def payload() -> dict[str, Any]:
        entry = entry_of()
        sensors = sensors_of(entry)
        cameras = [{"entity_id": eid, "name": camera_name(eid)} for eid in sorted(camera_ids())]
        twins = [{"entity_id": eid, "name": camera_name(eid)} for eid in sorted(twin_ids())]
        return {
            "configured": bool(sensors),
            "enabled": entry is not None and not entry.disabled_by,
            "state": entry.state if entry is not None else None,
            "reason": entry.reason if entry is not None else None,
            "cameras": cameras,
            "twins": twins,
            "defaults": {
                "region": {"x": 0.2, "y": 0.2, "width": 0.6, "height": 0.6},
                "poll_interval": css.DEFAULT_POLL_S,
                "debounce_checks": css.DEFAULT_DEBOUNCE_CHECKS,
                "device_class": "door",
                "twin_sensor_entity_id": None,
            },
            "limits": {"poll_interval": [css.MIN_POLL_S, css.MAX_POLL_S],
                       "debounce_checks": [css.MIN_DEBOUNCE, css.MAX_DEBOUNCE],
                       "device_classes": list(css.DEVICE_CLASSES)},
            "sensors": [sensor_row(sid, sensor) for sid, sensor in sorted(sensors.items())],
        }

    async def save(entry: ConfigEntry, sensors: dict[str, dict[str, Any]], *, create: bool = False) -> None:
        if create:
            entry.options = {"sensors": sensors}
        else:
            entry.options = {**(entry.options or {}), "sensors": sensors}
        try:
            runtime.store.save_config_entry(entry)
        except RuntimeError as exc:  # no FERNET_KEY: nothing is stored in the clear
            raise HTTPException(503, detail=str(exc)) from None
        if create:
            hub.config_entries[entry.entry_id] = entry
        else:
            await runtime.stop_entry(entry.entry_id)
        runtime.start_entry(entry)
        await wait_loaded(entry.entry_id)

    async def wait_loaded(entry_id: str, timeout: float = 20.0) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            entry = hub.config_entries.get(entry_id)
            if entry is None or entry.state != "not_loaded":
                return
            await asyncio.sleep(0.2)

    def drop_entity(sensor_id: str) -> None:
        entity = entity_for(sensor_id)
        if entity is None:
            return
        hub.entities.pop(entity.entity_id, None)
        if hub.store is not None:
            hub.store._exec("DELETE FROM entities WHERE entity_id=?", (entity.entity_id,))
        hub.states.remove(entity.entity_id)
        hub.bus.fire("entity_registry_updated", {"action": "remove", "entity_id": entity.entity_id})

    @router.get("/hub/camera-state-sensors")
    async def get_settings(request: Request) -> dict[str, Any]:
        admin(request)
        return payload()

    @router.post("/hub/camera-state-sensors")
    async def add_sensor(request: Request) -> Any:
        admin(request)
        body = await json_body(request)
        try:
            settings = css.clean_sensor(body, camera_ids=camera_ids(), twin_ids=twin_ids())
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None
        sensor_id = uuid.uuid4().hex
        entry = entry_of()
        sensors = sensors_of(entry)
        sensors[sensor_id] = {**settings, "references": []}
        if entry is None:
            entry = ConfigEntry(entry_id=uuid.uuid4().hex, domain=css.DOMAIN, title=css.TITLE, data={},
                                source="user", unique_id=css.DOMAIN)
            await save(entry, sensors, create=True)
        else:
            await save(entry, sensors)
        await wait_loaded(entry.entry_id)
        return JSONResponse({**payload(), "created_id": sensor_id})

    @router.put("/hub/camera-state-sensors/{sensor_id}")
    async def change_sensor(sensor_id: str, request: Request) -> Any:
        admin(request)
        entry = entry_of()
        sensors = sensors_of(entry)
        current = sensors.get(sensor_id)
        if entry is None or current is None:
            raise HTTPException(404, detail="No such camera state sensor")
        body = await json_body(request)
        try:
            settings = css.merge_sensor(current, body, camera_ids=camera_ids(), twin_ids=twin_ids())
        except ValueError as exc:
            raise HTTPException(400, detail=str(exc)) from None
        references = css.references_from(current)
        if (settings["camera_entity_id"] != current.get("camera_entity_id")
                or settings["region"] != current.get("region")):
            for reference in references:
                css.delete_reference_file(hub, sensor_id, reference)
            references = []
        sensors[sensor_id] = {**settings, "references": [r.to_dict() for r in references]}
        await save(entry, sensors)
        return JSONResponse(payload())

    @router.delete("/hub/camera-state-sensors/{sensor_id}")
    async def remove_sensor(sensor_id: str, request: Request) -> Any:
        admin(request)
        entry = entry_of()
        sensors = sensors_of(entry)
        if entry is None or sensor_id not in sensors:
            raise HTTPException(404, detail="No such camera state sensor")
        return await _remove(entry, sensors, sensor_id)

    async def _remove(entry: ConfigEntry, sensors: dict[str, dict[str, Any]], sensor_id: str) -> Any:
        sensors.pop(sensor_id, None)
        css.delete_sensor_files(hub, sensor_id)
        if not sensors:
            await runtime.stop_entry(entry.entry_id)
            drop_entity(sensor_id)
            hub.config_entries.pop(entry.entry_id, None)
            runtime.store.delete_config_entry(entry.entry_id)
            return JSONResponse(payload())
        await save(entry, sensors)
        drop_entity(sensor_id)
        return JSONResponse(payload())

    def sensor_or_404(sensor_id: str) -> tuple[ConfigEntry, dict[str, dict[str, Any]], dict[str, Any]]:
        entry = entry_of()
        sensors = sensors_of(entry)
        sensor = sensors.get(sensor_id)
        if entry is None or sensor is None:
            raise HTTPException(404, detail="No such camera state sensor")
        return entry, sensors, sensor

    async def json_body(request: Request) -> Any:
        try:
            body = await request.json()
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise HTTPException(400, detail="The body must be a JSON object")
        return body

    @router.post("/hub/camera-state-sensors/{sensor_id}/references")
    async def capture_reference(sensor_id: str, request: Request) -> Any:
        admin(request)
        entry, sensors, sensor = sensor_or_404(sensor_id)
        body = await json_body(request)
        label = str(body.get("label") or "")
        if label not in css.LABELS:
            raise HTTPException(400, detail="label must be open or closed")
        try:
            from services.homehub.drivers.camera_state_sensor import camera_image

            jpeg = await camera_image(hub, str(sensor["camera_entity_id"]))
        except Exception as exc:
            raise HTTPException(503, detail=f"The camera did not answer: {exc}") from None
        try:
            reference = css.save_reference(hub, sensor_id, label, jpeg, sensor["region"],
                                           str(body.get("description") or ""))
        except Exception as exc:
            raise HTTPException(400, detail=f"That picture could not be used: {exc}") from None
        references = css.references_from(sensor)
        references.append(reference)
        sensors[sensor_id] = {**sensor, "references": [r.to_dict() for r in references]}
        await save(entry, sensors)
        return JSONResponse(payload())

    @router.delete("/hub/camera-state-sensors/{sensor_id}/references/{ref_id}")
    async def forget_reference(sensor_id: str, ref_id: str, request: Request) -> Any:
        admin(request)
        entry, sensors, sensor = sensor_or_404(sensor_id)
        references = css.references_from(sensor)
        found = next((r for r in references if r.id == ref_id), None)
        if found is None:
            raise HTTPException(404, detail="No such reference")
        css.delete_reference_file(hub, sensor_id, found)
        sensors[sensor_id] = {**sensor, "references": [r.to_dict() for r in references if r.id != ref_id]}
        await save(entry, sensors)
        return JSONResponse(payload())

    @router.post("/hub/camera-state-sensors/{sensor_id}/detect")
    async def detect_now(sensor_id: str, request: Request) -> dict[str, Any]:
        admin(request)
        _entry, _sensors, sensor = sensor_or_404(sensor_id)
        from services.homehub.drivers.camera_state_sensor import detect_sensor

        references = css.reference_arrays(hub, sensor_id, css.references_from(sensor))
        detection = await detect_sensor(hub, sensor, references)
        state = detection.state
        entity = entity_for(sensor_id)
        live = hub.states.get(entity.entity_id) if entity is not None else None
        return {"sensor_id": sensor_id, "state": state,
                "confidence": detection.confidence,
                "matched_reference": detection.matched_label,
                "reason": detection.reason,
                "brightness": detection.brightness,
                "scores": detection.scores,
                "published_state": live.state if live is not None and live.state != UNAVAILABLE else None}

    return router
