"""Household (local) wake word models: resolve, validate, serve, upload/delete (hermetic)."""
from __future__ import annotations

import hashlib
import json
import os

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from services.homehub import hassmic
from services.homehub.api import build_app
from services.homehub.auth import Auth
from services.homehub.core import Hub
from services.homehub.runtime import Runtime
from services.homehub.store import Store

SECRET = "internal-secret"


def _tflite(tag: str = "model") -> bytes:
    return bytes(4) + b"TFL3" + tag.encode() * 40  # flatbuffer file identifier at 4-8


def _manifest(model_id: str, wake_word: str = "Hey Jarvis Family", model_file: str | None = None) -> bytes:
    return json.dumps({
        "type": "micro", "wake_word": wake_word, "author": "test", "version": 2,
        "trained_languages": ["en"], "model": model_file or f"{model_id}.tflite",
        "micro": {"probability_cutoff": 0.97, "feature_step_size": 10, "sliding_window_size": 5},
    }).encode()


def _write_local(local_dir: str, model_id: str, manifest: bytes | None = None, model: bytes | None = None,
                 model_file: str | None = None) -> tuple[bytes, bytes]:
    os.makedirs(local_dir, exist_ok=True)
    m = manifest if manifest is not None else _manifest(model_id, model_file=model_file)
    t = model if model is not None else _tflite(model_id)
    try:
        doc = json.loads(m)
        tname = model_file or doc.get("model") or f"{model_id}.tflite"
    except Exception:
        tname = model_file or f"{model_id}.tflite"
    with open(os.path.join(local_dir, f"{model_id}.json"), "wb") as f:
        f.write(m)
    with open(os.path.join(local_dir, tname), "wb") as f:
        f.write(t)
    return m, t


@pytest.fixture
def hub(tmp_path):
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    h = Hub(time_zone="UTC", location={"latitude": 1.0, "longitude": 2.0})
    h.store = store
    h.data_dir = str(tmp_path / "data")
    os.makedirs(h.data_dir, exist_ok=True)
    return h


@pytest.fixture
def app_client(hub):
    runtime = Runtime(hub, hub.store)
    auth = Auth(hub.store, SECRET)
    app = build_app(runtime, auth)
    with TestClient(app, client=("192.168.1.5", 12345)) as client:
        yield client, hub


def _admin(c: TestClient):
    return {"X-Internal-Secret": SECRET}


async def test_local_model_resolved_before_github(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"
    local_dir = data_dir / "wake_models"
    cache_dir = data_dir / "hassmic_wake_models"
    _manifest_bytes, model = _write_local(str(local_dir), "hey_jarvis_family")
    cache = hassmic.WakeModelCache(str(cache_dir), local_dir=str(local_dir))

    async def boom(self, url):
        raise AssertionError(f"GitHub fetch should not be called for local model: {url}")

    monkeypatch.setattr(hassmic.WakeModelCache, "_fetch", boom)
    got_m, got_t = await cache.get("hey_jarvis_family")
    assert got_t == model
    assert json.loads(got_m)["wake_word"] == "Hey Jarvis Family"


async def test_invalid_local_models_rejected(tmp_path):
    local_dir = tmp_path / "wake_models"
    cache_dir = tmp_path / "cache"
    cache = hassmic.WakeModelCache(str(cache_dir), local_dir=str(local_dir))

    # invalid manifest
    _write_local(str(local_dir), "bad_manifest", manifest=b"not json")
    with pytest.raises(hassmic.HassmicError, match="not JSON"):
        await cache.get("bad_manifest")

    # path traversal in model field
    _write_local(str(local_dir), "bad_path", manifest=_manifest("bad_path", model_file="../evil.tflite"),
                 model_file="../evil.tflite")
    with pytest.raises(hassmic.HassmicError, match=r"plain \.tflite filename"):
        await cache.get("bad_path")

    # bad tflite
    _write_local(str(local_dir), "bad_tflite", model=b"NOTTFL3")
    with pytest.raises(hassmic.HassmicError, match="TensorFlow Lite"):
        await cache.get("bad_tflite")

    # oversize
    big = bytes(4) + b"TFL3" + b"x" * (hassmic.MODEL_MAX_BYTES)
    _write_local(str(local_dir), "too_big", model=big)
    with pytest.raises(hassmic.HassmicError, match=r"over 1 MiB|TensorFlow Lite"):
        await cache.get("too_big")


async def test_local_model_sha256_recorded(tmp_path):
    local_dir = tmp_path / "wake_models"
    cache_dir = tmp_path / "cache"
    _manifest_bytes, model = _write_local(str(local_dir), "hey_jarvis_family")
    cache = hassmic.WakeModelCache(str(cache_dir), local_dir=str(local_dir))
    await cache.get("hey_jarvis_family")
    digest = (cache_dir / "hey_jarvis_family.sha256").read_text().strip()
    assert digest == hashlib.sha256(model).hexdigest()


def test_serving_route_requires_valid_token_and_filename(app_client):
    client, hub = app_client
    local_dir = os.path.join(hub.data_dir, "wake_models")
    _manifest_bytes, model = _write_local(local_dir, "hey_jarvis_family")
    token = hassmic.wake_models_token(hub)

    ok = client.get(f"/api/wake_models/{token}/hey_jarvis_family.json")
    assert ok.status_code == 200
    assert ok.headers["content-type"].startswith("application/json")
    assert ok.json()["model"] == "hey_jarvis_family.tflite"

    ok_t = client.get(f"/api/wake_models/{token}/hey_jarvis_family.tflite")
    assert ok_t.status_code == 200
    assert ok_t.headers["content-type"].startswith("application/octet-stream")
    assert ok_t.content == model

    assert client.get("/api/wake_models/wrong-token/hey_jarvis_family.json").status_code == 404
    assert client.get(f"/api/wake_models/{token}/../hey_jarvis_family.json").status_code == 404
    assert client.get(f"/api/wake_models/{token}/hey_jarvis_family.txt").status_code == 404
    assert client.get(f"/api/wake_models/{token}/bad%2Fname.json").status_code == 404


def test_serving_route_rejects_non_lan_client(app_client):
    _client, hub = app_client
    local_dir = os.path.join(hub.data_dir, "wake_models")
    _write_local(local_dir, "hey_jarvis_family")
    token = hassmic.wake_models_token(hub)

    runtime = Runtime(hub, hub.store)
    auth = Auth(hub.store, SECRET)
    app = build_app(runtime, auth)
    with TestClient(app, client=("8.8.8.8", 54321)) as external:
        r = external.get(f"/api/wake_models/{token}/hey_jarvis_family.json")
        assert r.status_code == 404
        r_t = external.get(f"/api/wake_models/{token}/hey_jarvis_family.tflite")
        assert r_t.status_code == 404


def test_upload_and_delete_admin_only(app_client, monkeypatch):
    client, hub = app_client
    model_id = "hey_jarvis_family"
    manifest = _manifest(model_id)
    model = _tflite(model_id)

    # no auth / wrong auth
    r = client.post("/hub/wake_models/upload", files={
        "manifest": ("hey_jarvis_family.json", manifest, "application/json"),
        "model": ("hey_jarvis_family.tflite", model, "application/octet-stream"),
    })
    assert r.status_code in (401, 403)

    # admin upload
    r = client.post("/hub/wake_models/upload", headers=_admin(client), files={
        "manifest": ("hey_jarvis_family.json", manifest, "application/json"),
        "model": ("hey_jarvis_family.tflite", model, "application/octet-stream"),
    })
    assert r.status_code == 200
    body = r.json()
    assert body["model_id"] == model_id

    local_dir = os.path.join(hub.data_dir, "wake_models")
    assert os.path.isfile(os.path.join(local_dir, "hey_jarvis_family.json"))
    assert os.path.isfile(os.path.join(local_dir, "hey_jarvis_family.tflite"))

    # list shows it as household
    listed = client.get("/hub/wake_models", headers=_admin(client))
    assert listed.status_code == 200
    models = listed.json()["models"]
    local = [m for m in models if m["id"] == model_id]
    assert local and local[0]["label"] == "Household"

    # satellite URL uses the LAN base, never the external host
    monkeypatch.setenv("EXECUTION_EXTERNAL_HOST", "192.168.1.10")
    monkeypatch.delenv("HOMEHUB_EXTERNAL_URL", raising=False)
    url = client.get(f"/hub/wake_models/{model_id}/satellite_url", headers=_admin(client))
    assert url.status_code == 200
    body = url.json()
    assert body["path"].endswith("/hey_jarvis_family.json")
    assert body["url"] == f"http://192.168.1.10:8123{body['path']}"
    assert "external" not in body["url"]

    # delete requires admin
    r = client.delete(f"/hub/wake_models/{model_id}")
    assert r.status_code in (401, 403)

    r = client.delete(f"/hub/wake_models/{model_id}", headers=_admin(client))
    assert r.status_code == 200
    assert not os.path.exists(os.path.join(local_dir, "hey_jarvis_family.json"))
    assert not os.path.exists(os.path.join(local_dir, "hey_jarvis_family.tflite"))


class _FakeWeb:
    def __init__(self):
        self.calls = []
        self.mww = {"models": []}

    async def json(self, method, path, body=b"", timeout=None):
        self.calls.append((method, path, body))
        if method == "POST" and path.startswith("/api/mww/add/"):
            mid = path.rsplit("/", 1)[1]
            self.mww["models"].append({"id": mid, "cutoff": 0.97, "window": 5})
            return {"ok": True}
        if method == "POST" and path.startswith("/api/mww/edit/"):
            mid = path.rsplit("/", 1)[1]
            for m in self.mww["models"]:
                if m["id"] == mid and b"cutoff=" in body:
                    for line in body.decode().splitlines():
                        if line.startswith("cutoff="):
                            m["cutoff"] = float(line.split("=", 1)[1])
                        if line.startswith("window="):
                            m["window"] = int(line.split("=", 1)[1])
            return {"ok": True}
        if method == "GET" and path == "/api/mww":
            return dict(self.mww)
        return {"ok": True}


class _FakeDriver:
    def __init__(self, entry):
        self.entry = entry
        self.hub = None


async def test_ensure_and_tune_push_local_model(tmp_path):
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    hub = Hub(time_zone="UTC", location={"latitude": 1.0, "longitude": 2.0})
    hub.store = store
    hub.data_dir = str(tmp_path / "data")
    os.makedirs(hub.data_dir, exist_ok=True)

    local_dir = os.path.join(hub.data_dir, "wake_models")
    _write_local(local_dir, "hey_jarvis_family")

    entry = type("E", (), {"entry_id": "e1", "options": {"echo_wake_models": ["hey_jarvis_family"], "echo_wake_sensitivity": "more"}, "state": "loaded"})()
    driver = _FakeDriver(entry)
    driver.hub = hub
    driver.device_name = "echo"

    mgr = hassmic.HassmicManager.__new__(hassmic.HassmicManager)
    mgr.driver = driver
    mgr.hub = hub
    mgr.log = __import__("logging").getLogger("test")
    mgr.web = _FakeWeb()
    mgr.logged_in = True
    mgr.model_cache = None
    mgr.mww = {"models": []}
    mgr.models_reason = None
    mgr.sensitivity_reason = None
    mgr.engine = "microwakeword"
    mgr._sensitivity_level = lambda: "more"
    mgr._publish_models = lambda: None
    mgr._publish_sensitivity = lambda: None
    mgr.installed_models = lambda: [m["id"] for m in mgr.mww.get("models", [])]
    mgr._installed = lambda: {str(m.get("id")): m for m in mgr.mww.get("models") or [] if isinstance(m, dict) and m.get("id")}

    added = await mgr.ensure_models()
    assert added == ["hey_jarvis_family"]
    assert any(c[1] == "/api/mww/add/hey_jarvis_family" for c in mgr.web.calls)
    # tuned to "more": hey_jarvis default cutoff 0.97 -> 0.94, window 5
    assert any(c[1] == "/api/mww/edit/hey_jarvis_family" and b"cutoff=0.94" in c[2] for c in mgr.web.calls)
