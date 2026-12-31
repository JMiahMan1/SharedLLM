from __future__ import annotations

import importlib
import json
import stat
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FAKE_UNFRAMEO = r"""#!/usr/bin/env python3
import json, os, sys, pathlib

args = sys.argv[1:]

# Go-like parsing: options (with values) until the first non-option token,
# then command, then positional args (files).  This matches how unframeo reads
# args (flag package stops at the first non-flag).
flags_with_value = {"-config", "-frame", "-timeout", "-caption", "-id", "-taken", "-out", "-size", "-wait", "-net", "-discover", "-addr", "-server"}
bool_flags = {"-json", "-ack", "-fit", "-single-segment", "-v"}

config = None
frame = None
caption = None
cmd = None
positionals = []
i = 0
while i < len(args):
    a = args[i]
    if cmd is None:
        if a in flags_with_value:
            if i + 1 >= len(args):
                sys.stderr.write(f"missing value for {a}\n"); sys.exit(2)
            if a == "-config":
                config = args[i+1]
            if a == "-frame":
                frame = args[i+1]
            if a == "-caption":
                caption = args[i+1]
            i += 2
            continue
        if a in bool_flags:
            i += 1
            continue
        if a.startswith("-"):
            sys.stderr.write(f"unknown option {a}\n"); sys.exit(2)
        # first non-option token is the command
        cmd = a
        i += 1
        continue
    else:
        # after command: everything is positional (files/ids/args)
        positionals.append(a)
        i += 1

state_file = os.environ.get("FAKE_UNFRAMEO_STATE_FILE")
state = os.environ.get("FAKE_UNFRAMEO_STATE", "ok")
if not state_file:
    home = os.environ.get("HOME")
    if home:
        candidate = os.path.join(home, ".fake_unframeo_state")
        if os.path.exists(candidate):
            state_file = candidate
if state_file and os.path.exists(state_file):
    state = pathlib.Path(state_file).read_text().strip() or state

if cmd == "pair":
    if len(positionals) != 1:
        sys.stderr.write("usage: pair <code>\n"); sys.exit(2)
    code = positionals[0]
    if state == "refuse_code":
        sys.stderr.write("that code was not accepted: check the digits and try again\n")
        sys.exit(1)
    if config:
        p = pathlib.Path(config)
        p.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if p.exists():
            try:
                data = json.loads(p.read_text())
            except Exception:
                data = {}
        frames = data.get("frames") or {}
        if frame:
            frames[frame] = {"peer_id": "fake-peer", "name": frame}
        data["private_key"] = data.get("private_key") or "FAKE-PRIVATE-KEY"
        data["frames"] = frames
        p.write_text(json.dumps(data))
        os.chmod(p, 0o600)
    print("Paired.")
    sys.exit(0)

if cmd == "send":
    # every positional after command is a file that must exist
    if not positionals:
        sys.stderr.write("no file\n"); sys.exit(2)
    for f in positionals:
        if not os.path.exists(f):
            sys.stderr.write(f"file does not exist: {f}\n"); sys.exit(2)
    # record the frame used for assertions
    if config and frame:
        p = pathlib.Path(config)
        data = {}
        if p.exists():
            try:
                data = json.loads(p.read_text())
            except Exception:
                data = {}
        data["last_send_frame"] = frame
        data["last_caption"] = caption or ""
        data.setdefault("private_key", "FAKE-PRIVATE-KEY")
        p.write_text(json.dumps(data))
    if state == "offline":
        sys.stderr.write("frame did not answer: it may be switched off or off the network\n")
        sys.exit(1)
    print(json.dumps({"sent": True, "frame": frame}))
    sys.exit(0)

if cmd == "forget":
    sys.exit(0)

sys.exit(0)
"""


def _make_fake_unframeo(tmp_path: Path) -> Path:
    p = tmp_path / "fake-unframeo"
    p.write_text(FAKE_UNFRAMEO)
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


def _png_bytes() -> bytes:
    # Minimal valid PNG (1x1 red pixel).
    import struct
    import zlib
    def chunk(t, d):
        c = struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
        return c
    raw = b'\x89PNG\r\n\x1a\n'
    raw += chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
    raw += chunk(b'IDAT', zlib.compress(b'\x00\xff\x00\x00'))
    raw += chunk(b'IEND', b'')
    return raw


def _jpeg_bytes() -> bytes:
    # Create a real JPEG via Pillow for orientation/resize tests.
    import io

    from PIL import Image
    im = Image.new('RGB', (100, 50), color=(255, 0, 0))
    buf = io.BytesIO()
    im.save(buf, format='JPEG')
    return buf.getvalue()


@pytest.fixture()
def frames_app(tmp_path, monkeypatch):
    fake = _make_fake_unframeo(tmp_path)
    data_dir = tmp_path / "data"
    state_file = tmp_path / ".fake_unframeo_state"
    state_file.write_text("ok")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("FRAMES_DATA_DIR", str(data_dir))
    monkeypatch.setenv("UNFRAMEO_BIN", str(fake))
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")
    monkeypatch.setenv("FAKE_UNFRAMEO_STATE_FILE", str(state_file))
    monkeypatch.setenv("FRAME_QUEUE_RETRY_S", "1")
    monkeypatch.setenv("FRAME_QUEUE_MAX_AGE_S", str(3 * 24 * 60 * 60))

    # Reload modules so they pick up env.
    import services.frames.main as main_mod
    import services.frames.store as store_mod
    import services.frames.unframeo as unframeo_mod
    importlib.reload(store_mod)
    importlib.reload(unframeo_mod)
    importlib.reload(main_mod)

    # Point the running module globals at the temp dir / stateful objects.
    main_mod.DATA_DIR = data_dir
    main_mod.store = store_mod.FrameStore(data_dir)
    main_mod.QUEUE_RETRY_SECONDS = 1
    main_mod.QUEUE_MAX_AGE_SECONDS = 3 * 24 * 60 * 60
    # also patch unframeo bin
    unframeo_mod.DEFAULT_BIN = str(fake)

    with TestClient(main_mod.app) as client:
        yield client, main_mod, state_file, data_dir

    # cleanup: nothing outside tmp_path


HEADERS = {"X-Internal-Secret": "test-secret"}


def test_pair_refused_code(frames_app):
    client, _main_mod, state_file, _data_dir = frames_app
    state_file.write_text("refuse_code")
    r = client.post("/frames", json={"name": "Living room", "code": "00000000"}, headers=HEADERS)
    assert r.status_code == 400
    body = r.json()
    assert "code" in body["detail"].lower() or "not accepted" in body["detail"].lower()
    # no frame stored
    r2 = client.get("/frames", headers=HEADERS)
    assert r2.status_code == 200
    assert r2.json()["frames"] == []


def test_pair_list_rename_delete(frames_app):
    client, _main_mod, state_file, _data_dir = frames_app
    state_file.write_text("ok")
    r = client.post("/frames", json={"name": "Kitchen", "code": "12345678"}, headers=HEADERS)
    assert r.status_code == 200
    frame = r.json()["frame"]
    assert frame["name"] == "Kitchen"
    assert frame["paired"] is True
    assert "private_key" not in json.dumps(frame).lower()
    frame_id = frame["id"]

    r = client.get("/frames", headers=HEADERS)
    assert r.status_code == 200
    names = [f["name"] for f in r.json()["frames"]]
    assert names == ["Kitchen"]

    r = client.patch(f"/frames/{frame_id}", json={"name": "Hall"}, headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["frame"]["name"] == "Hall"

    r = client.delete(f"/frames/{frame_id}", headers=HEADERS)
    assert r.status_code == 200
    r = client.get("/frames", headers=HEADERS)
    assert r.json()["frames"] == []


def test_send_picture_confirmed(frames_app):
    client, _main_mod, state_file, _data_dir = frames_app
    state_file.write_text("ok")
    frame = client.post("/frames", json={"name": "Den", "code": "12345678"}, headers=HEADERS).json()["frame"]
    frame_id = frame["id"]

    img = _jpeg_bytes()
    r = client.post(f"/frames/{frame_id}/pictures?caption=Hello", content=img, headers={**HEADERS, "Content-Type": "image/jpeg"})
    assert r.status_code == 200
    body = r.json()
    assert body["confirmed"] is True
    assert body["status"] == "sent"

    listed = client.get("/frames", headers=HEADERS).json()["frames"][0]
    assert listed["last_confirmed"] is True
    assert listed["last_result"]

    cfg = _main_mod.store.config_path(frame_id)
    saved = json.loads(cfg.read_text())
    assert saved.get("last_caption") == "Hello"


def test_wrong_file_type_rejected(frames_app):
    client, _main_mod, state_file, _data_dir = frames_app
    state_file.write_text("ok")
    frame = client.post("/frames", json={"name": "Office", "code": "12345678"}, headers=HEADERS).json()["frame"]
    frame_id = frame["id"]

    r = client.post(f"/frames/{frame_id}/pictures", content=b"not an image at all", headers={**HEADERS, "Content-Type": "application/octet-stream"})
    assert r.status_code == 400
    detail = r.json()["detail"].lower()
    assert "jpeg" in detail or "png" in detail or "webp" in detail


def test_frame_offline_queues_and_restart_delivers(frames_app, tmp_path, monkeypatch):
    client, _main_mod, state_file, data_dir = frames_app
    state_file.write_text("ok")
    frame = client.post("/frames", json={"name": "Bedroom", "code": "12345678"}, headers=HEADERS).json()["frame"]
    frame_id = frame["id"]

    # Frame is off.
    state_file.write_text("offline")
    img = _png_bytes()
    r = client.post(f"/frames/{frame_id}/pictures?caption=Hi", content=img, headers={**HEADERS, "Content-Type": "image/png"})
    assert r.status_code == 202
    body = r.json()
    assert body["confirmed"] is False
    assert body["status"] == "queued"
    assert "saved" in body["message"].lower() or "will be sent" in body["message"].lower()

    q = client.get(f"/frames/{frame_id}/queue", headers=HEADERS).json()
    assert len(q["items"]) == 1
    assert q["items"][0]["caption"] == "Hi"

    # Simulate restart: new store/app instance pointed at same data dir, frame now online.
    state_file.write_text("ok")
    import services.frames.main as main_mod2
    import services.frames.store as store_mod
    import services.frames.unframeo as unframeo_mod
    importlib.reload(store_mod)
    importlib.reload(unframeo_mod)
    importlib.reload(main_mod2)

    main_mod2.DATA_DIR = data_dir
    main_mod2.store = store_mod.FrameStore(data_dir)
    main_mod2.QUEUE_RETRY_SECONDS = 1
    main_mod2.QUEUE_MAX_AGE_SECONDS = 3 * 24 * 60 * 60
    unframeo_mod.DEFAULT_BIN = str(tmp_path / "fake-unframeo")

    # The queue item is still there after "restart".
    items = main_mod2.store.list_queue(frame_id)
    assert len(items) == 1

    # Run one drain tick (what the worker does) and confirm delivery.
    import asyncio
    asyncio.run(main_mod2._drain_queue_once())

    items_after = main_mod2.store.list_queue(frame_id)
    assert items_after == []
    frames = main_mod2.store.list_frames()
    assert frames[0].last_confirmed is True
    assert "delivered" in frames[0].last_result.lower()


def test_requires_internal_secret(frames_app):
    client, _main_mod, _state_file, _data_dir = frames_app
    r = client.get("/frames")
    assert r.status_code == 403
    r = client.get("/health")
    assert r.status_code == 200


def test_image_normalization_rotates_exif_and_caps_longest_side(tmp_path):

    from PIL import Image

    from services.frames.images import normalize_image_file

    # EXIF orientation 6 means the stored pixels need 90 CW rotation to be upright.
    im = Image.new('RGB', (100, 50), color=(255, 0, 0))
    exif = im.getexif()
    exif[274] = 6
    src = tmp_path / "rot.jpg"
    im.save(src, format='JPEG', exif=exif)

    out = normalize_image_file(src)
    try:
        with Image.open(out.path) as got:
            assert got.size == (50, 100)
    finally:
        out.path.unlink(missing_ok=True)

    # Longest side capped at 2048.
    big = Image.new('RGB', (3000, 1000), color=(0, 255, 0))
    src2 = tmp_path / "big.jpg"
    big.save(src2, format='JPEG')
    out2 = normalize_image_file(src2)
    try:
        with Image.open(out2.path) as got:
            assert max(got.size) == 2048
            assert got.size == (2048, 683)
    finally:
        out2.path.unlink(missing_ok=True)


def test_oversized_picture_rejected(frames_app):
    client, _main_mod, state_file, _data_dir = frames_app
    state_file.write_text("ok")
    frame = client.post("/frames", json={"name": "Big", "code": "12345678"}, headers=HEADERS).json()["frame"]
    frame_id = frame["id"]

    # Just over the 30 MB cap; starts with JPEG magic so content-type is irrelevant.
    too_big = b"\xff\xd8\xff" + (b"0" * (30 * 1024 * 1024))
    r = client.post(f"/frames/{frame_id}/pictures", content=too_big, headers={**HEADERS, "Content-Type": "image/jpeg"})
    assert r.status_code == 400
    assert "30" in r.json()["detail"]


def test_pair_code_must_be_eight_digits(frames_app):
    client, _main_mod, state_file, _data_dir = frames_app
    state_file.write_text("ok")
    # spaces/dashes are accepted and removed
    r = client.post("/frames", json={"name": "CodeOK", "code": "1234-5678"}, headers=HEADERS)
    assert r.status_code == 200
    # wrong lengths / non-digits rejected
    for bad in ["1234567", "123456789", "abcdefgh", "12 34 56 7", ""]:
        r = client.post("/frames", json={"name": "Bad", "code": bad}, headers=HEADERS)
        assert r.status_code == 400


def test_rename_then_send_uses_fixed_frame_id(frames_app):
    client, _main_mod, state_file, data_dir = frames_app
    state_file.write_text("ok")
    frame = client.post("/frames", json={"name": "Old name", "code": "12345678"}, headers=HEADERS).json()["frame"]
    frame_id = frame["id"]

    r = client.patch(f"/frames/{frame_id}", json={"name": "New name"}, headers=HEADERS)
    assert r.status_code == 200
    assert r.json()["frame"]["name"] == "New name"

    img = _jpeg_bytes()
    r = client.post(f"/frames/{frame_id}/pictures?caption=After rename", content=img, headers={**HEADERS, "Content-Type": "image/jpeg"})
    assert r.status_code == 200
    assert r.json()["confirmed"] is True

    # The fake unframeo records which -frame id it was called with.
    cfg = data_dir / "frames" / frame_id / "config.json"
    saved = json.loads(cfg.read_text())
    assert saved.get("last_send_frame") == frame_id
    assert saved.get("last_send_frame") != "New name"


def test_safe_env_does_not_leak_internal_secret(monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", "super-secret")
    monkeypatch.setenv("PATH", "/usr/bin")
    monkeypatch.setenv("HOME", "/tmp")
    monkeypatch.setenv("TZ", "UTC")
    import importlib

    from services.frames import unframeo as unframeo_mod
    importlib.reload(unframeo_mod)
    env = unframeo_mod._safe_env()
    assert "INTERNAL_SECRET" not in env
    assert env.get("PATH") == "/usr/bin"
    assert env.get("HOME") == "/tmp"
    assert env.get("TZ") == "UTC"
