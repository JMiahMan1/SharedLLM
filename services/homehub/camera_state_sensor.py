"""A camera tells whether a door, gate or shutter is open: simple image comparison.

No machine learning. Each sensor has a camera and a region of interest (a
rectangle in relative coordinates) showing the door or the opening. A person
captures labelled reference pictures for each state (open, closed), several per
state to cover daylight, night and infrared. The hub keeps small grey
thumbnails of the region beside the sensor's settings, in its data folder.

Every poll (30 s by default) and on the camera's motion events the hub takes a
snapshot, crops the region, shrinks it to grey, and compares it with every
reference: mean brightness difference plus structural correlation. The nearest
state wins only when its margin over the other state is clear; otherwise the
answer is unknown. A state must agree for two checks (debounce) before it is
published, so headlights or a person walking past do not flicker the sensor.

References and snapshots never leave the box. Deleting a sensor deletes its
references.

The sensor is a normal HomeHub binary sensor (``binary_sensor.<name>_visual``)
with ``confidence``, ``matched_reference``, ``last_snapshot_time`` and, when
unknown, ``reason``. The driver is at ``drivers/camera_state_sensor.py`` and the
admin API at ``camera_state_sensor_api.py``.
"""
from __future__ import annotations

import base64
import io
import logging
import math
import shutil
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("homehub.camera_state_sensor")

DOMAIN = "camera_state_sensor"
TITLE = "Camera state sensors"
DATA_FOLDER = "camera-state-sensors"

LABELS = ("open", "closed")
STATES = ("open", "closed", "unknown")
DEVICE_CLASSES = ("door", "garage_door", "opening", "window")

#: Shrunk grey size references and snapshots are compared at. Small enough to
#: be cheap, large enough to see the opening.
THUMB_SIZE = (64, 64)
#: A frame darker than this (mean grey, 0-255) is night with no infrared: nothing to see.
DARK_MEAN = 6.0
#: The nearest state needs at least this similarity before it counts.
MIN_SCORE = 0.55
#: ... and this much more than the other state.
MIN_MARGIN = 0.05
#: Checks a state must agree for before it is published.
DEFAULT_DEBOUNCE_CHECKS = 2
DEFAULT_POLL_S = 30.0
MIN_POLL_S = 5.0
MAX_POLL_S = 3600.0
MIN_DEBOUNCE = 1
MAX_DEBOUNCE = 10
#: How long the camera may disagree with a wired contact before one notice.
STUCK_AFTER_S = 24 * 3600.0

SENSOR_FIELDS = frozenset({
    "name", "camera_entity_id", "region", "twin_sensor_entity_id", "poll_interval",
    "debounce_checks", "device_class", "enabled",
})


# -- settings -------------------------------------------------------------------

def sensors_from(options: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """The configured sensors by id, from a config entry's options."""
    got = (options or {}).get("sensors")
    return dict(got) if isinstance(got, dict) else {}


def clean_region(region: Any) -> dict[str, float]:
    """A validated region of interest in relative coordinates (0-1)."""
    if not isinstance(region, dict):
        raise ValueError("region must be an object with x, y, width and height")
    values: dict[str, float] = {}
    for key in ("x", "y", "width", "height"):
        if key not in region:
            raise ValueError(f"region is missing {key}")
        value = region[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
            raise ValueError(f"region {key} must be a number")
        values[key] = float(value)
    x, y, width, height = values["x"], values["y"], values["width"], values["height"]
    if x < 0 or y < 0 or x > 1 or y > 1:
        raise ValueError("region x and y must be between 0 and 1")
    if width <= 0 or height <= 0:
        raise ValueError("region width and height must be more than 0")
    if x + width > 1.000001 or y + height > 1.000001:
        raise ValueError("the region must fit inside the picture")
    width, height = min(width, 1.0 - x), min(height, 1.0 - y)
    return {key: round(value, 6) for key, value in
            (("x", x), ("y", y), ("width", width), ("height", height))}


def crop_box(region: dict[str, float], width: int, height: int) -> tuple[int, int, int, int]:
    """The pixel box (left, top, right, bottom) of a relative region in a picture."""
    left = round(float(region["x"]) * width)
    top = round(float(region["y"]) * height)
    right = round((float(region["x"]) + float(region["width"])) * width)
    bottom = round((float(region["y"]) + float(region["height"])) * height)
    left, top = max(0, min(left, width - 1)), max(0, min(top, height - 1))
    right, bottom = max(left + 1, min(right, width)), max(top + 1, min(bottom, height))
    return left, top, right, bottom


def clean_sensor(data: Any, *, camera_ids: Iterable[str] | None = None,
                 twin_ids: Iterable[str] | None = None) -> dict[str, Any]:
    """One sensor's settings, checked, with defaults filled in."""
    if not isinstance(data, dict):
        raise ValueError("a sensor must be an object")
    unknown = set(data) - SENSOR_FIELDS
    if unknown:
        raise ValueError(f"unknown sensor setting: {sorted(unknown)[0]}")
    name = str(data.get("name") or "").strip()
    if not name:
        raise ValueError("a sensor needs a name")
    if len(name) > 80:
        raise ValueError("the sensor name is too long")
    camera = str(data.get("camera_entity_id") or "").strip()
    if not camera.startswith("camera."):
        raise ValueError("choose a camera")
    if camera_ids is not None and camera not in set(camera_ids):
        raise ValueError("that camera does not exist")
    twin = data.get("twin_sensor_entity_id")
    twin = str(twin).strip() if twin else None
    if twin:
        if not twin.startswith("binary_sensor."):
            raise ValueError("the wired twin must be a binary sensor")
        if twin_ids is not None and twin not in set(twin_ids):
            raise ValueError("that wired sensor does not exist")
    device_class = str(data.get("device_class") or "door")
    if device_class not in DEVICE_CLASSES:
        raise ValueError("device class must be door, garage_door, opening or window")
    poll = data.get("poll_interval", DEFAULT_POLL_S)
    if isinstance(poll, bool) or not isinstance(poll, (int, float)) or not math.isfinite(float(poll)):
        raise ValueError("the poll interval must be a number of seconds")
    poll = float(poll)
    if not MIN_POLL_S <= poll <= MAX_POLL_S:
        raise ValueError(f"the poll interval must be between {MIN_POLL_S:g} and {MAX_POLL_S:g} seconds")
    debounce = data.get("debounce_checks", DEFAULT_DEBOUNCE_CHECKS)
    if isinstance(debounce, bool) or not isinstance(debounce, int):
        raise ValueError("the debounce count must be a whole number")
    if not MIN_DEBOUNCE <= debounce <= MAX_DEBOUNCE:
        raise ValueError(f"the debounce count must be between {MIN_DEBOUNCE} and {MAX_DEBOUNCE}")
    enabled = data.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be true or false")
    return {
        "name": name,
        "camera_entity_id": camera,
        "region": clean_region(data.get("region")),
        "twin_sensor_entity_id": twin,
        "poll_interval": poll,
        "debounce_checks": debounce,
        "device_class": device_class,
        "enabled": enabled,
    }


def merge_sensor(current: dict[str, Any], patch: Any, **checks: Any) -> dict[str, Any]:
    """``current`` with a partial change applied, checked; references are kept by the caller."""
    if not isinstance(patch, dict):
        raise ValueError("the change must be an object")
    merged = {key: value for key, value in current.items() if key in SENSOR_FIELDS}
    merged.update(patch)
    return clean_sensor(merged, **checks)


# -- pictures ---------------------------------------------------------------------

def _to_grey(jpeg_or_image: Any) -> Any:
    """A PIL grey picture from JPEG bytes or an existing picture."""
    from PIL import Image

    image = (Image.open(io.BytesIO(bytes(jpeg_or_image))) if isinstance(jpeg_or_image, (bytes, bytearray))
             else jpeg_or_image)
    return image.convert("L")


def grey_array(jpeg_or_image: Any, region: dict[str, float], size: tuple[int, int] = THUMB_SIZE) -> Any:
    """The region of a picture as a small grey float array (0-255)."""
    import numpy as np
    from PIL import Image

    image = _to_grey(jpeg_or_image)
    left, top, right, bottom = crop_box(region, image.width, image.height)
    image = image.crop((left, top, right, bottom)).resize(size, Image.BILINEAR)
    return np.asarray(image, dtype=np.float32)


def grey_png(jpeg: bytes, region: dict[str, float], size: tuple[int, int] = THUMB_SIZE) -> bytes:
    """A reference thumbnail: the region as a small grey PNG."""
    from PIL import Image

    array = grey_array(jpeg, region, size).round().clip(0, 255).astype("uint8")
    out = io.BytesIO()
    Image.fromarray(array, "L").save(out, "PNG", optimize=True)
    return out.getvalue()


def brightness(array: Any) -> float:
    """Mean grey of a thumbnail, 0-255."""
    return float(array.mean())


def similarity(frame: Any, reference: Any) -> float:
    """How alike two grey thumbnails are, 0-1 (brightness and structure)."""
    import numpy as np

    if frame.shape != reference.shape:
        return 0.0
    difference = 1.0 - float(np.abs(frame - reference).mean()) / 255.0
    # A flat part of a picture has no structure to compare: brightness is all there is.
    if float(frame.std()) < 1.0 or float(reference.std()) < 1.0:
        return round(max(0.0, min(1.0, difference)), 6)
    a = frame - float(frame.mean())
    b = reference - float(reference.mean())
    denom = math.sqrt(float((a * a).sum()) * float((b * b).sum()))
    correlation = 0.0 if denom < 1e-9 else float((a * b).sum()) / denom
    structure = (correlation + 1.0) / 2.0
    return round(max(0.0, min(1.0, 0.5 * difference + 0.5 * structure)), 6)


@dataclass
class Reference:
    """One labelled reference picture of the region."""
    id: str
    label: str
    filename: str
    created: str
    description: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "filename": self.filename,
                "created": self.created, "description": self.description}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Reference:
        return cls(id=str(data["id"]), label=str(data["label"]), filename=str(data["filename"]),
                   created=str(data.get("created") or ""), description=str(data.get("description") or ""))


@dataclass
class Detection:
    """What one snapshot looked like."""
    state: str
    confidence: float = 0.0
    margin: float = 0.0
    matched_label: str | None = None
    matched_reference: str | None = None
    scores: dict[str, float] = field(default_factory=dict)
    reason: str | None = None
    brightness: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {"state": self.state, "confidence": self.confidence, "margin": self.margin,
                "matched_label": self.matched_label, "matched_reference": self.matched_reference,
                "scores": self.scores, "reason": self.reason, "brightness": self.brightness}


def classify(frame: Any, references: list[tuple[Reference, Any]], *, min_score: float = MIN_SCORE,
             min_margin: float = MIN_MARGIN, dark_mean: float = DARK_MEAN) -> Detection:
    """The nearest state for one frame, unknown when it is not clear."""
    mean = brightness(frame)
    if not references:
        return Detection("unknown", reason="no reference images", brightness=mean)
    labels = {ref.label for ref, _array in references}
    if not set(LABELS) <= labels:
        return Detection("unknown", reason="references are needed for both open and closed", brightness=mean)
    if mean <= dark_mean:
        return Detection("unknown", reason="too dark", brightness=mean)
    best: dict[str, tuple[float, str]] = {}
    for ref, array in references:
        score = similarity(frame, array)
        if ref.label not in best or score > best[ref.label][0]:
            best[ref.label] = (score, ref.id)
    if len(best) < 2:
        return Detection("unknown", reason="references are needed for both open and closed", brightness=mean)
    order = sorted(best.items(), key=lambda item: item[1][0], reverse=True)
    (winner, (best_score, ref_id)), (_other, (other_score, _other_id)) = order[0], order[1]
    margin = round(best_score - other_score, 6)
    scores = {label: round(score, 6) for label, (score, _ref) in best.items()}
    if best_score < min_score:
        return Detection("unknown", confidence=best_score, margin=margin, scores=scores,
                         reason="no reference is close enough", brightness=mean)
    if margin < min_margin:
        return Detection("unknown", confidence=best_score, margin=margin, scores=scores,
                         reason="low margin between open and closed", brightness=mean)
    return Detection(winner, confidence=best_score, margin=margin, matched_label=winner,
                     matched_reference=ref_id, scores=scores, brightness=mean)


class Debouncer:
    """The published state: a new one only after ``checks`` agreeing snapshots."""

    def __init__(self, checks: int = DEFAULT_DEBOUNCE_CHECKS) -> None:
        self.checks = max(1, int(checks))
        self.state = "unknown"
        self.pending: str | None = None
        self.count = 0

    def feed(self, detection: Detection) -> tuple[str, str | None]:
        """(the state to publish, a reason when it stays unknown)."""
        if detection.state == "unknown":
            self.pending, self.count, self.state = None, 0, "unknown"
            return "unknown", detection.reason
        if detection.state == self.state:
            self.pending, self.count = None, 0
            return self.state, None
        if detection.state == self.pending:
            self.count += 1
        else:
            self.pending, self.count = detection.state, 1
        if self.count >= self.checks:
            self.state, self.pending, self.count = detection.state, None, 0
            return self.state, None
        if self.state == "unknown":
            return "unknown", f"confirming {detection.state}"
        return self.state, None


# -- a wired contact beside the camera ---------------------------------------------

def binary_label(state: str | None) -> str | None:
    """A binary sensor's on/off as open/closed."""
    return {"on": "open", "off": "closed"}.get(str(state or ""))


def stuck_key(sensor_id: str) -> str:
    return f"{DOMAIN}:stuck:{sensor_id}"


def stuck_info(store: Any, sensor_id: str) -> dict[str, Any]:
    """What the box remembers about the camera and wired sensor disagreeing."""
    got = store.get_kv(stuck_key(sensor_id), {}) if store is not None else {}
    return dict(got) if isinstance(got, dict) else {}


def check_stuck(store: Any, sensor_id: str, camera_state: str, wired_state: str | None,
                now: datetime | None = None, after_s: float = STUCK_AFTER_S) -> bool:
    """Whether to warn now that the camera and the wired sensor have disagreed for ``after_s``.

    One warning per episode: agreeing again forgets the episode, so a later one warns again.
    """
    if store is None:
        return False
    now = now or datetime.now(UTC)
    if camera_state not in LABELS or wired_state not in LABELS or camera_state == wired_state:
        if stuck_info(store, sensor_id):
            store.set_kv(stuck_key(sensor_id), {})
        return False
    record = stuck_info(store, sensor_id)
    if not record.get("since"):
        record["since"] = now.isoformat()
    if record.get("notified"):
        store.set_kv(stuck_key(sensor_id), record)
        return False
    since = record["since"]
    try:
        started = datetime.fromisoformat(since)
    except (TypeError, ValueError):
        started = now
        record["since"] = now.isoformat()
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    if (now - started).total_seconds() < after_s:
        store.set_kv(stuck_key(sensor_id), record)
        return False
    record["notified"] = now.isoformat()
    store.set_kv(stuck_key(sensor_id), record)
    return True


# -- references kept beside the sensor ---------------------------------------------

def sensor_folder(hub: Any, sensor_id: str) -> Path:
    base = Path(hub.data_dir or ".") / DATA_FOLDER / sensor_id
    base.mkdir(parents=True, exist_ok=True)
    return base


def reference_path(hub: Any, sensor_id: str, reference: Reference | dict[str, Any]) -> Path:
    filename = reference.filename if isinstance(reference, Reference) else str(reference["filename"])
    return sensor_folder(hub, sensor_id) / filename


def save_reference(hub: Any, sensor_id: str, label: str, jpeg: bytes, region: dict[str, float],
                   description: str = "", now: datetime | None = None) -> Reference:
    """Save one labelled reference thumbnail; the caller keeps its dict in the sensor settings."""
    if label not in LABELS:
        raise ValueError("a reference is open or closed")
    ref_id = uuid.uuid4().hex
    filename = f"{ref_id}.png"
    path = sensor_folder(hub, sensor_id) / filename
    path.write_bytes(grey_png(jpeg, region))
    return Reference(id=ref_id, label=label, filename=filename,
                     created=(now or datetime.now(UTC)).isoformat(), description=description)


def delete_reference_file(hub: Any, sensor_id: str, reference: Reference | dict[str, Any]) -> None:
    path = reference_path(hub, sensor_id, reference)
    path.unlink(missing_ok=True)


def delete_sensor_files(hub: Any, sensor_id: str) -> None:
    shutil.rmtree(Path(hub.data_dir or ".") / DATA_FOLDER / sensor_id, ignore_errors=True)


def reference_array(hub: Any, sensor_id: str, reference: Reference) -> Any:
    """A reference's stored thumbnail as a float array."""
    import numpy as np
    from PIL import Image

    with Image.open(reference_path(hub, sensor_id, reference)) as image:
        return np.asarray(image.convert("L"), dtype=np.float32)


def reference_arrays(hub: Any, sensor_id: str, references: list[Reference]) -> list[tuple[Reference, Any]]:
    out: list[tuple[Reference, Any]] = []
    for ref in references:
        try:
            out.append((ref, reference_array(hub, sensor_id, ref)))
        except (OSError, ValueError):
            log.warning("camera state sensor %s: reference %s is missing or unreadable", sensor_id, ref.id)
    return out


def references_from(sensor: dict[str, Any]) -> list[Reference]:
    rows = sensor.get("references")
    if not isinstance(rows, list):
        return []
    out = []
    for row in rows:
        try:
            out.append(Reference.from_dict(row))
        except (KeyError, TypeError):
            continue
    return out


def thumbnail_data_url(hub: Any, sensor_id: str, reference: Reference) -> str | None:
    """A stored reference as a data URL for the settings page."""
    try:
        body = reference_path(hub, sensor_id, reference).read_bytes()
    except OSError:
        return None
    return "data:image/png;base64," + base64.b64encode(body).decode("ascii")
