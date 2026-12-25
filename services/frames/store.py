"""Persistent state for Frameo frames and the retry queue.

All state lives under ``data_dir`` (a mounted volume).  Each frame has its own
``unframeo`` config file (the private key that is this client's identity toward
that frame) stored with mode 0600.  Nothing here ever prints or returns the key.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# A queued picture is retried for this long before being dropped.
QUEUE_MAX_AGE_S = 3 * 24 * 60 * 60
# How often the background worker tries again.
QUEUE_RETRY_S = 180


def _now() -> float:
    return time.time()


def _atomic_write(path: Path, data: str, *, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
        os.replace(str(tmp), str(path))
    except Exception:
        try:
            os.unlink(str(tmp))
        except FileNotFoundError:
            pass
        raise
    os.chmod(str(path), mode)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except Exception:
        return default


def _safe_name(name: str) -> str:
    name = " ".join((name or "").split()).strip()
    if not name:
        raise ValueError("A frame name is required")
    if len(name) > 80:
        raise ValueError("The frame name is too long")
    return name


@dataclass
class FrameRecord:
    id: str
    name: str
    created_at: float
    paired_at: float | None = None
    last_result: str = ""
    last_error: str = ""
    last_sent_at: float | None = None
    last_confirmed: bool | None = None

    def public(self) -> dict[str, Any]:
        # Never expose config paths or keys.
        return {
            "id": self.id,
            "name": self.name,
            "paired": self.paired_at is not None,
            "paired_at": self.paired_at,
            "last_result": self.last_result,
            "last_error": self.last_error,
            "last_sent_at": self.last_sent_at,
            "last_confirmed": self.last_confirmed,
        }


@dataclass
class QueueItem:
    id: str
    frame_id: str
    created_at: float
    caption: str
    image_path: str
    attempts: int = 0
    last_attempt_at: float | None = None
    last_error: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "frame_id": self.frame_id,
            "created_at": self.created_at,
            "caption": self.caption,
            "attempts": self.attempts,
            "last_attempt_at": self.last_attempt_at,
            "last_error": self.last_error,
            "age_s": max(0, int(_now() - self.created_at)),
        }


class FrameStore:
    def __init__(self, data_dir: str | Path) -> None:
        self.data_dir = Path(data_dir)
        self.frames_dir = self.data_dir / "frames"
        self.queue_dir = self.data_dir / "queue"
        self.meta_path = self.data_dir / "frames.json"
        self._lock = threading.Lock()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        self.queue_dir.mkdir(parents=True, exist_ok=True)

    # -- metadata ---------------------------------------------------------

    def _load(self) -> dict[str, dict[str, Any]]:
        raw = _read_json(self.meta_path, {"frames": {}})
        frames = raw.get("frames")
        if not isinstance(frames, dict):
            frames = {}
        return frames

    def _save(self, frames: dict[str, dict[str, Any]]) -> None:
        _atomic_write(self.meta_path, json.dumps({"frames": frames}, indent=2) + "\n")

    def list_frames(self) -> list[FrameRecord]:
        with self._lock:
            frames = self._load()
            out = [FrameRecord(**v) for v in frames.values() if isinstance(v, dict) and v.get("id")]
        out.sort(key=lambda r: (r.created_at, r.name))
        return out

    def get_frame(self, frame_id: str) -> FrameRecord | None:
        with self._lock:
            frames = self._load()
            v = frames.get(frame_id)
            if not isinstance(v, dict):
                return None
            return FrameRecord(**v)

    def create_frame(self, name: str) -> FrameRecord:
        name = _safe_name(name)
        with self._lock:
            frames = self._load()
            for v in frames.values():
                if isinstance(v, dict) and v.get("name", "").lower() == name.lower():
                    raise ValueError("A frame with that name already exists")
            frame_id = secrets.token_hex(8)
            while frame_id in frames:
                frame_id = secrets.token_hex(8)
            rec = FrameRecord(id=frame_id, name=name, created_at=_now())
            frames[frame_id] = asdict(rec)
            self._save(frames)
        self._ensure_frame_dir(frame_id)
        return rec

    def mark_paired(self, frame_id: str) -> FrameRecord:
        with self._lock:
            frames = self._load()
            v = frames.get(frame_id)
            if not isinstance(v, dict):
                raise KeyError(frame_id)
            v["paired_at"] = _now()
            v["last_result"] = "Paired"
            v["last_error"] = ""
            frames[frame_id] = v
            self._save(frames)
            return FrameRecord(**v)

    def rename_frame(self, frame_id: str, name: str) -> FrameRecord:
        name = _safe_name(name)
        with self._lock:
            frames = self._load()
            v = frames.get(frame_id)
            if not isinstance(v, dict):
                raise KeyError(frame_id)
            for other_id, other in frames.items():
                if other_id != frame_id and isinstance(other, dict) and other.get("name", "").lower() == name.lower():
                    raise ValueError("A frame with that name already exists")
            v["name"] = name
            frames[frame_id] = v
            self._save(frames)
            return FrameRecord(**v)

    def record_result(self, frame_id: str, *, result: str, error: str = "", confirmed: bool | None = None, sent: bool = False) -> None:
        with self._lock:
            frames = self._load()
            v = frames.get(frame_id)
            if not isinstance(v, dict):
                return
            v["last_result"] = result
            v["last_error"] = error
            v["last_confirmed"] = confirmed
            if sent:
                v["last_sent_at"] = _now()
            frames[frame_id] = v
            self._save(frames)

    def delete_frame(self, frame_id: str) -> FrameRecord:
        with self._lock:
            frames = self._load()
            v = frames.pop(frame_id, None)
            if not isinstance(v, dict):
                raise KeyError(frame_id)
            self._save(frames)
        # remove queue items and config dir best-effort
        qdir = self.queue_dir / frame_id
        if qdir.exists():
            for p in sorted(qdir.glob("*")):
                try:
                    p.unlink()
                except Exception:
                    pass
            try:
                qdir.rmdir()
            except Exception:
                pass
        cfg_dir = self.frames_dir / frame_id
        if cfg_dir.exists():
            for p in sorted(cfg_dir.rglob("*")):
                try:
                    if p.is_file():
                        p.unlink()
                except Exception:
                    pass
            for p in sorted(cfg_dir.rglob("*"), reverse=True):
                try:
                    if p.is_dir():
                        p.rmdir()
                except Exception:
                    pass
            try:
                cfg_dir.rmdir()
            except Exception:
                pass
        return FrameRecord(**v)

    # -- config paths -----------------------------------------------------

    def _ensure_frame_dir(self, frame_id: str) -> Path:
        d = self.frames_dir / frame_id
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(str(d), 0o700)
        except Exception:
            pass
        return d

    def config_path(self, frame_id: str) -> Path:
        d = self._ensure_frame_dir(frame_id)
        return d / "config.json"

    def ensure_config_mode(self, frame_id: str) -> None:
        p = self.config_path(frame_id)
        if p.exists():
            try:
                os.chmod(str(p), 0o600)
            except Exception:
                pass
        try:
            os.chmod(str(p.parent), 0o700)
        except Exception:
            pass

    # -- queue ------------------------------------------------------------

    def _queue_item_path(self, frame_id: str, item_id: str) -> Path:
        return self.queue_dir / frame_id / f"{item_id}.json"

    def _queue_image_path(self, frame_id: str, item_id: str, ext: str) -> Path:
        ext = ext.lstrip(".") or "bin"
        return self.queue_dir / frame_id / f"{item_id}.{ext}"

    def enqueue(self, frame_id: str, *, caption: str, image_bytes: bytes, ext: str) -> QueueItem:
        item_id = secrets.token_hex(8)
        qdir = self.queue_dir / frame_id
        qdir.mkdir(parents=True, exist_ok=True)
        img_path = self._queue_image_path(frame_id, item_id, ext)
        _atomic_write(img_path, "", mode=0o600)  # placeholder to reserve; then write bytes
        tmp = img_path.with_suffix(img_path.suffix + ".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(image_bytes)
            os.replace(str(tmp), str(img_path))
        except Exception:
            try:
                os.unlink(str(tmp))
            except FileNotFoundError:
                pass
            raise
        os.chmod(str(img_path), 0o600)
        item = QueueItem(
            id=item_id,
            frame_id=frame_id,
            created_at=_now(),
            caption=caption or "",
            image_path=str(img_path),
        )
        _atomic_write(self._queue_item_path(frame_id, item_id), json.dumps(asdict(item), indent=2) + "\n")
        return item

    def list_queue(self, frame_id: str) -> list[QueueItem]:
        qdir = self.queue_dir / frame_id
        if not qdir.exists():
            return []
        items: list[QueueItem] = []
        for p in sorted(qdir.glob("*.json")):
            v = _read_json(p, None)
            if isinstance(v, dict) and v.get("id") and v.get("frame_id") == frame_id:
                try:
                    item = QueueItem(**{k: v.get(k) for k in QueueItem.__dataclass_fields__})
                except Exception:
                    continue
                # hide expired items from listing? they will be reaped by worker; still show them
                items.append(item)
        items.sort(key=lambda i: i.created_at)
        return items

    def get_queue_item(self, frame_id: str, item_id: str) -> QueueItem | None:
        v = _read_json(self._queue_item_path(frame_id, item_id), None)
        if not isinstance(v, dict) or v.get("frame_id") != frame_id:
            return None
        try:
            return QueueItem(**{k: v.get(k) for k in QueueItem.__dataclass_fields__})
        except Exception:
            return None

    def update_queue_item(self, item: QueueItem) -> None:
        _atomic_write(self._queue_item_path(item.frame_id, item.id), json.dumps(asdict(item), indent=2) + "\n")

    def remove_queue_item(self, frame_id: str, item_id: str) -> None:
        item = self.get_queue_item(frame_id, item_id)
        p = self._queue_item_path(frame_id, item_id)
        try:
            p.unlink()
        except FileNotFoundError:
            pass
        # remove image
        img = None
        if item and item.image_path:
            img = Path(item.image_path)
        if img and img.exists():
            try:
                img.unlink()
            except Exception:
                pass
        # also remove any stray image files for this id
        qdir = self.queue_dir / frame_id
        if qdir.exists():
            for fp in qdir.glob(f"{item_id}.*"):
                if fp.suffix == ".json":
                    continue
                try:
                    fp.unlink()
                except Exception:
                    pass

    def all_queue_items(self) -> list[QueueItem]:
        items: list[QueueItem] = []
        if not self.queue_dir.exists():
            return items
        for frame_dir in sorted(self.queue_dir.iterdir()):
            if not frame_dir.is_dir():
                continue
            for p in sorted(frame_dir.glob("*.json")):
                v = _read_json(p, None)
                if not isinstance(v, dict) or not v.get("id") or not v.get("frame_id"):
                    continue
                try:
                    items.append(QueueItem(**{k: v.get(k) for k in QueueItem.__dataclass_fields__}))
                except Exception:
                    continue
        items.sort(key=lambda i: i.created_at)
        return items

    def queue_due_items(self, *, max_age_s: int = QUEUE_MAX_AGE_S) -> list[QueueItem]:
        now = _now()
        out = []
        for item in self.all_queue_items():
            if now - item.created_at > max_age_s:
                continue
            out.append(item)
        return out

    def reap_expired(self, *, max_age_s: int = QUEUE_MAX_AGE_S) -> int:
        now = _now()
        removed = 0
        for item in self.all_queue_items():
            if now - item.created_at > max_age_s:
                self.remove_queue_item(item.frame_id, item.id)
                self.record_result(item.frame_id, result="Expired before the frame could be reached", error="expired", confirmed=False)
                removed += 1
        return removed
