"""Camera state sensors: reference pictures, detection, debounce, the entity and the API.

Every picture here is synthetic: a grey scene with a bright or dark rectangle
where the door is. No network and no real camera.
"""
from __future__ import annotations

import asyncio
import io

import numpy as np
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from PIL import Image

from services.homehub import camera_state_sensor as css
from services.homehub.api import build_app
from services.homehub.auth import Auth
from services.homehub.core import ConfigEntry, DeviceUnavailable, Driver, EntityEntry
from services.homehub.drivers.camera_state_sensor import CameraStateSensorDriver, detect_sensor
from services.homehub.store import Store
from services.homehub.tests.conftest import make_hub

REGION = {"x": 0.3, "y": 0.2, "width": 0.4, "height": 0.5}


def jpeg(shade: int = 60, door: str = "open", size: tuple[int, int] = (320, 240)) -> bytes:
    """A flat grey picture with a bright (open) or dark (closed) doorway in the region."""
    array = np.full((size[1], size[0]), shade, dtype=np.uint8)
    left, top, right, bottom = css.crop_box(REGION, size[0], size[1])
    array[top:bottom, left:right] = 230 if door == "open" else 25
    buffer = io.BytesIO()
    Image.fromarray(array, "L").convert("RGB").save(buffer, "JPEG", quality=90)
    return buffer.getvalue()


def thumb(picture: str) -> np.ndarray:
    return css.grey_array(jpeg(door=picture), REGION)


def reference(label: str, ref_id: str = "r1", array: np.ndarray | None = None) -> tuple[css.Reference, np.ndarray]:
    return css.Reference(id=ref_id, label=label, filename=f"{ref_id}.png", created=""), \
        thumb(label) if array is None else array


# -- settings and the region ---------------------------------------------------------

def test_the_region_crops_to_pixels_and_fits_the_picture():
    assert css.crop_box({"x": 0.25, "y": 0.5, "width": 0.5, "height": 0.25}, 400, 300) == (100, 150, 300, 225)
    assert css.crop_box({"x": 0.0, "y": 0.0, "width": 1.0, "height": 1.0}, 10, 8) == (0, 0, 10, 8)
    assert css.clean_region({"x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4}) == {
        "x": 0.1, "y": 0.2, "width": 0.3, "height": 0.4}
    for bad in ({}, {"x": 0, "y": 0, "width": 0, "height": 0.5}, {"x": 0.8, "y": 0, "width": 0.5, "height": 1},
                {"x": "0", "y": 0, "width": 1, "height": 1}, {"x": 0, "y": 0, "width": True, "height": 1}):
        with pytest.raises(ValueError):
            css.clean_region(bad)


def test_a_sensor_is_checked_with_readable_reasons():
    got = css.clean_sensor({"name": "  Garage door ", "camera_entity_id": "camera.garage", "region": REGION})
    assert got["name"] == "Garage door" and got["device_class"] == "door"
    assert got["poll_interval"] == 30.0 and got["debounce_checks"] == 2 and got["enabled"] is True
    for bad in ({"name": "", "camera_entity_id": "camera.g", "region": REGION},
                {"name": "x", "camera_entity_id": "light.g", "region": REGION},
                {"name": "x", "camera_entity_id": "camera.g", "region": REGION, "poll_interval": 1},
                {"name": "x", "camera_entity_id": "camera.g", "region": REGION, "debounce_checks": 0},
                {"name": "x", "camera_entity_id": "camera.g", "region": REGION, "device_class": "garage"},
                {"name": "x", "camera_entity_id": "camera.g", "region": REGION, "twin_sensor_entity_id": "sensor.x"},
                {"name": "x", "camera_entity_id": "camera.g", "region": REGION, "nonsense": 1}):
        with pytest.raises(ValueError):
            css.clean_sensor(bad)
    assert css.clean_sensor({"name": "x", "camera_entity_id": "camera.g", "region": REGION}, camera_ids=["camera.g"])
    with pytest.raises(ValueError):
        css.clean_sensor({"name": "x", "camera_entity_id": "camera.other", "region": REGION}, camera_ids=["camera.g"])


# -- the picture comparison ----------------------------------------------------------

def test_nearest_state_wins_and_each_reference_counts():
    refs = [reference("open", "r1"), reference("open", "r2"),
            reference("closed", "r3"), reference("closed", "r4")]
    open_result = css.classify(thumb("open"), refs)
    closed_result = css.classify(thumb("closed"), refs)
    assert open_result.state == "open" and open_result.matched_label == "open"
    assert closed_result.state == "closed" and closed_result.matched_label == "closed"
    assert open_result.confidence > 0.9 and closed_result.confidence > 0.9
    assert open_result.scores["open"] > open_result.scores["closed"]


def test_an_unclear_frame_is_unknown_not_a_guess():
    open_ref, closed_ref = reference("open"), reference("closed")
    between = (open_ref[1] + closed_ref[1]) / 2
    result = css.classify(between, [open_ref, closed_ref])
    assert result.state == "unknown" and "low margin" in result.reason
    result = css.classify(np.zeros_like(open_ref[1]), [open_ref, closed_ref])
    assert result.state == "unknown" and result.reason == "too dark"
    bars = np.zeros((64, 64), dtype=np.float32)
    bars[:, ::8] = 255
    bars[:, 1::8] = 200
    across = np.zeros((64, 64), dtype=np.float32)
    across[::8, :] = 255
    across[1::8, :] = 200
    gradient = np.tile(np.linspace(0, 255, 64, dtype=np.float32), (64, 1))
    result = css.classify(gradient, [reference("open", "r1", bars), reference("closed", "r2", across)])
    assert result.state == "unknown" and "close enough" in result.reason


def test_one_state_or_no_references_is_unknown():
    assert css.classify(thumb("open"), []).reason == "no reference images"
    result = css.classify(thumb("open"), [reference("open")])
    assert result.state == "unknown" and "both open and closed" in result.reason


def test_debounce_needs_two_agreeing_checks_and_unknown_resets():
    debounce = css.Debouncer(2)
    open_reading = css.Detection("open", confidence=0.9, matched_label="open")
    closed_reading = css.Detection("closed", confidence=0.9, matched_label="closed")
    assert debounce.feed(open_reading) == ("unknown", "confirming open")
    assert debounce.feed(open_reading) == ("open", None)
    assert debounce.feed(closed_reading) == ("open", None)
    assert debounce.feed(closed_reading) == ("closed", None)
    assert debounce.feed(css.Detection("unknown", reason="too dark")) == ("unknown", "too dark")
    assert debounce.feed(open_reading) == ("unknown", "confirming open")


# -- references on disk --------------------------------------------------------------

def test_references_are_saved_loaded_and_deleted(tmp_path):
    hub, _entry = make_hub(css.DOMAIN)
    hub.data_dir = str(tmp_path)
    reference_image = css.save_reference(hub, "s1", "open", jpeg(door="open"), REGION)
    other = css.save_reference(hub, "s1", "closed", jpeg(door="closed"), REGION)
    assert reference_image.label == "open" and reference_image.filename.endswith(".png")
    assert css.reference_path(hub, "s1", reference_image).exists()
    arrays = css.reference_arrays(hub, "s1", [reference_image, other])
    assert len(arrays) == 2 and arrays[0][1].shape == css.THUMB_SIZE[::-1]
    assert css.thumbnail_data_url(hub, "s1", reference_image).startswith("data:image/png;base64,")
    css.delete_reference_file(hub, "s1", reference_image)
    assert not css.reference_path(hub, "s1", reference_image).exists()
    css.delete_sensor_files(hub, "s1")
    assert not (tmp_path / css.DATA_FOLDER / "s1").exists()
    with pytest.raises(ValueError):
        css.save_reference(hub, "s1", "ajar", jpeg(), REGION)


# -- the driver and its entity ---------------------------------------------------------

class FakeCamera(Driver):
    platform = "fakecam"

    def __init__(self, hub, entry):
        super().__init__(hub, entry)
        self.frame = jpeg(door="open")
        self.fail = False
        self.taken = 0

    async def async_camera_image(self, entity):
        self.taken += 1
        if self.fail:
            raise DeviceUnavailable("the camera is offline")
        return self.frame


def driver_fixture(tmp_path, *, twin: bool = False):
    hub, entry = make_hub(css.DOMAIN, entities=[
        {"entity_id": "camera.garage", "platform": "fakecam", "config_entry_id": "cam1"},
        {"entity_id": "binary_sensor.garage_door_sensor", "device_class": "garage_door",
         "original_device_class": "garage_door"},
    ])
    hub.data_dir = str(tmp_path)
    camera_entry = ConfigEntry(entry_id="cam1", domain="fakecam")
    camera = FakeCamera(hub, camera_entry)
    hub.drivers["cam1"] = camera
    open_ref = css.save_reference(hub, "s1", "open", jpeg(door="open"), REGION)
    closed_ref = css.save_reference(hub, "s1", "closed", jpeg(door="closed"), REGION)
    sensor = {"name": "Garage door", "camera_entity_id": "camera.garage", "region": REGION,
              "twin_sensor_entity_id": "binary_sensor.garage_door_sensor" if twin else None,
              "poll_interval": 30.0, "debounce_checks": 2, "device_class": "garage_door", "enabled": True,
              "references": [open_ref.to_dict(), closed_ref.to_dict()]}
    entry.options = {"sensors": {"s1": sensor}}
    driver = CameraStateSensorDriver(hub, entry)
    driver._load()
    driver._ensure_entity("s1", sensor)
    return hub, entry, driver, camera


async def test_the_entity_state_and_attributes(tmp_path):
    hub, _entry, driver, camera = driver_fixture(tmp_path)
    camera.frame = jpeg(door="open")
    first = await driver.detect_now("s1")
    assert first["state"] == "unknown" and first["reason"] == "confirming open"
    second = await driver.detect_now("s1")
    assert second["state"] == "open"
    entity = hub.entities["binary_sensor.garage_door_visual"]
    state = hub.states.get(entity.entity_id)
    assert state.state == "on" and state.attributes["device_class"] == "garage_door"
    assert state.attributes["matched_reference"] == "open"
    assert state.attributes["confidence"] > 0.9
    assert state.attributes["last_snapshot_time"] and "region" in state.attributes
    camera.frame = jpeg(door="closed")
    assert (await driver.detect_now("s1"))["state"] == "open"  # held while the change is confirmed
    assert (await driver.detect_now("s1"))["state"] == "closed"
    assert hub.states.get(entity.entity_id).state == "off"


@pytest.mark.asyncio
async def test_the_driver_starts_and_drops_a_removed_sensor(tmp_path):
    """Its set-up failed at every start: whole registry entries were put in a set."""
    hub, entry, driver, _camera = driver_fixture(tmp_path)
    old = EntityEntry(entity_id="binary_sensor.old_door_visual", platform=css.DOMAIN, unique_id="old:visual",
                      config_entry_id=entry.entry_id)
    hub.entities[old.entity_id] = old
    await driver.async_setup()
    try:
        mine = [e.unique_id for e in hub.entities.values() if e.platform == css.DOMAIN]
        assert len(mine) == 1 and mine[0] != "old:visual"
    finally:
        await driver.async_unload()


async def test_a_camera_failure_is_unknown_with_the_reason(tmp_path):
    hub, _entry, driver, camera = driver_fixture(tmp_path)
    camera.fail = True
    result = await driver.detect_now("s1")
    assert result["state"] == "unknown" and result["reason"].startswith("camera offline")
    entity = hub.entities["binary_sensor.garage_door_visual"]
    assert hub.states.get(entity.entity_id).state == "unknown"
    assert hub.states.get(entity.entity_id).attributes["reason"].startswith("camera offline")


async def test_a_camera_motion_event_takes_a_picture_at_once(tmp_path):
    hub, _entry, driver, camera = driver_fixture(tmp_path)
    driver._unsub = hub.bus.subscribe(driver._on_state_changed, "state_changed")
    hub.entities["binary_sensor.garage_motion"] = EntityEntry(
        entity_id="binary_sensor.garage_motion", platform="camera_recording", unique_id="camera.garage:motion",
        device_class="motion", original_device_class="motion")
    before = camera.taken
    hub.publish("binary_sensor.garage_motion", "on", {"camera": "camera.garage", "device_class": "motion"})
    for _ in range(100):
        if camera.taken > before:
            break
        await asyncio.sleep(0.01)
    assert camera.taken > before
    await driver.async_unload()


async def test_detect_sensor_reports_missing_references(tmp_path):
    hub, _entry = make_hub(css.DOMAIN)
    hub.data_dir = str(tmp_path)
    result = await detect_sensor(hub, {"camera_entity_id": "camera.garage", "region": REGION}, [])
    assert result.state == "unknown" and result.reason == "no reference images"


# -- a wired contact that disagrees -----------------------------------------------------

class FakeStore:
    def __init__(self):
        self.kv = {}

    def get_kv(self, key, default=None):
        return self.kv.get(key, default)

    def set_kv(self, key, value):
        self.kv[key] = value


def test_a_lasting_disagreement_warns_once_per_episode():
    store = FakeStore()
    from datetime import UTC, datetime, timedelta
    start = datetime(2026, 11, 30, 12, tzinfo=UTC)
    assert css.check_stuck(store, "s1", "closed", "open", start, after_s=0) is True
    assert css.check_stuck(store, "s1", "closed", "open", start + timedelta(days=1), after_s=0) is False
    assert css.check_stuck(store, "s1", "closed", "open", start + timedelta(days=2), after_s=0) is False
    assert css.check_stuck(store, "s1", "closed", "closed", start, after_s=0) is False
    assert css.stuck_info(store, "s1") == {}
    assert css.check_stuck(store, "s1", "open", "closed", start, after_s=0) is True


def test_a_disagreement_younger_than_the_threshold_waits():
    store = FakeStore()
    from datetime import UTC, datetime, timedelta
    start = datetime(2026, 11, 30, 12, tzinfo=UTC)
    assert css.check_stuck(store, "s1", "closed", "open", start, after_s=86400) is False
    assert css.stuck_info(store, "s1")["since"] == start.isoformat()
    assert css.check_stuck(store, "s1", "closed", "open", start + timedelta(hours=23), after_s=86400) is False
    assert css.check_stuck(store, "s1", "closed", "open", start + timedelta(hours=25), after_s=86400) is True


# -- the settings API -------------------------------------------------------------------

SECRET = "internal-secret"
H = {"Authorization": f"Bearer {SECRET}"}


class FakeRuntime:
    def __init__(self, hub, store):
        self.hub, self.store = hub, store

    async def stop_entry(self, entry_id):
        driver = self.hub.drivers.pop(entry_id, None)
        if driver is not None:
            await driver.async_unload()

    def start_entry(self, entry):
        entry.state = "loaded"


@pytest.fixture
def api(tmp_path):
    hub, _entry = make_hub(css.DOMAIN, entities=[
        {"entity_id": "camera.garage", "platform": "fakecam", "config_entry_id": "cam1"},
    ])
    hub.data_dir = str(tmp_path)
    camera = FakeCamera(hub, ConfigEntry(entry_id="cam1", domain="fakecam"))
    camera.frame = jpeg(door="open")
    hub.drivers["cam1"] = camera
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    hub.store = store
    runtime = FakeRuntime(hub, store)
    app = build_app(runtime, Auth(store, SECRET))
    with TestClient(app) as client:
        yield client, hub, store, camera


def test_calibration_needs_admin_and_lists_cameras(api):
    client, _hub, _store, _camera = api
    assert client.get("/hub/camera-state-sensors").status_code == 401
    body = client.get("/hub/camera-state-sensors", headers=H).json()
    assert body["configured"] is False
    assert [c["entity_id"] for c in body["cameras"]] == ["camera.garage"]
    assert body["defaults"]["poll_interval"] == 30.0


def test_add_capture_detect_and_delete_a_sensor(api, tmp_path):
    client, hub, _store, camera = api
    created = client.post("/hub/camera-state-sensors", headers=H, json={
        "name": "Garage door", "camera_entity_id": "camera.garage", "region": REGION,
        "device_class": "garage_door"})
    assert created.status_code == 200, created.text
    body = created.json()
    assert body["configured"] and body["sensors"][0]["name"] == "Garage door"
    sensor_id = body["sensors"][0]["id"]

    opened = client.post(f"/hub/camera-state-sensors/{sensor_id}/references", headers=H, json={"label": "open"})
    assert opened.status_code == 200, opened.text
    row = opened.json()["sensors"][0]
    assert len(row["references"]) == 1 and row["references"][0]["label"] == "open"
    assert row["references"][0]["thumbnail"].startswith("data:image/png;base64,")

    camera.frame = jpeg(door="closed")
    closed = client.post(f"/hub/camera-state-sensors/{sensor_id}/references", headers=H, json={"label": "closed"})
    assert closed.status_code == 200
    assert len(closed.json()["sensors"][0]["references"]) == 2

    camera.frame = jpeg(door="closed")
    preview = client.post(f"/hub/camera-state-sensors/{sensor_id}/detect", headers=H)
    assert preview.status_code == 200
    assert preview.json()["state"] == "closed" and preview.json()["confidence"] > 0.9

    ref_id = closed.json()["sensors"][0]["references"][0]["id"]
    removed = client.delete(f"/hub/camera-state-sensors/{sensor_id}/references/{ref_id}", headers=H)
    assert removed.status_code == 200 and len(removed.json()["sensors"][0]["references"]) == 1

    folder = tmp_path / css.DATA_FOLDER / sensor_id
    assert folder.exists()
    deleted = client.delete(f"/hub/camera-state-sensors/{sensor_id}", headers=H)
    assert deleted.status_code == 200
    assert deleted.json()["configured"] is False
    assert not folder.exists()
    assert not any(e.domain == css.DOMAIN for e in hub.config_entries.values())


def test_a_new_region_forgets_old_references(api):
    client, _hub, store, _camera = api
    created = client.post("/hub/camera-state-sensors", headers=H, json={
        "name": "Gate", "camera_entity_id": "camera.garage", "region": REGION}).json()
    sensor_id = created["sensors"][0]["id"]
    assert client.post(f"/hub/camera-state-sensors/{sensor_id}/references", headers=H,
                       json={"label": "open"}).status_code == 200
    changed = client.put(f"/hub/camera-state-sensors/{sensor_id}", headers=H, json={
        "region": {"x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5}})
    assert changed.status_code == 200, changed.text
    assert changed.json()["sensors"][0]["references"] == []
    options = store.load_config_entries()[0].options["sensors"][sensor_id]
    assert options["region"] == {"x": 0.1, "y": 0.1, "width": 0.5, "height": 0.5}
    assert options["references"] == []


def test_a_bad_capture_is_refused(api):
    client, _hub, _store, _camera = api
    sensor_id = client.post("/hub/camera-state-sensors", headers=H, json={
        "name": "Door", "camera_entity_id": "camera.garage", "region": REGION}).json()["sensors"][0]["id"]
    assert client.post(f"/hub/camera-state-sensors/{sensor_id}/references", headers=H,
                       json={"label": "ajar"}).status_code == 400
    camera = _camera
    camera.fail = True
    assert client.post(f"/hub/camera-state-sensors/{sensor_id}/references", headers=H,
                       json={"label": "open"}).status_code == 503
