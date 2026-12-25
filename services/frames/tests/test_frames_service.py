from __future__ import annotations

import importlib
import json
import os
import stat
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


FAKE_UNFRAMEO = r"""#!/usr/bin/env python3
import json, os, sys, pathlib

args = sys.argv[1:]
# extract --config
config = None
i = 0
rest = []
while i < len(args):
    if args[i] == "-config" and i + 1 < len(args):
        config = args[i+1]
        i += 2
        continue
    rest.append(args[i])
    i += 1

state_file = os.environ.get("FAKE_UNFRAMEO_STATE_FILE")
state = os.environ.get("FAKE_UNFRAMEO_STATE", "ok")
if state_file and os.path.exists(state_file):
    state = pathlib.Path(state_file).read_text().strip() or state

# find the command
cmd = None
for a in rest:
    if not a.startswith("-") and a not in ("local", "relay", "auto"):
        # skip values for flags that take a value
        cmd = a
        break
# better: look for known commands
known = {"pair","send","send-batch","frames","forget","info","list"}
cmd = None
skip_next = False
flags_with_value = {"-frame","-timeout","-caption","-id","-taken","-out","-size","-wait","-net","-discover","-addr","-server"}
for idx, a in enumerate(rest):
    if skip_next:
        skip_next = False
        continue
    if a in flags_with_value:
        skip_next = True
        continue
    if a in known:
        cmd = a
        break

if cmd == "pair":
    if state == "refuse_code":
        sys.stderr.write("that code was not accepted: check the digits and try again\n")
        sys.exit(1)
    # create a fake config file so the service sees it exists
    if config:
        p = pathlib.Path(config)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"private_key":"FAKE-PRIVATE-KEY","frames":{}}))
        os.chmod(p, 0o600)
    print("Paired.")
    sys.exit(0)

if cmd == "send":
    if state == "offline":
        sys.stderr.write("frame did not answer: it may be switched off or off the network\n")
        sys.exit(1)
    # confirm send
    print(json.dumps({"sent": True}))
    sys.exit(0)

if cmd == "forget":
    sys.exit(0)

# default
sys.exit(0)
"""


def _make_fake_unframeo(tmp_path: Path) -> Path:
    p = tmp_path / "fake-unframeo"
    p.write_text(FAKE_UNFRAMEO)
    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return p


def _png_bytes() -> bytes:
    # Minimal valid PNG (1x1 red pixel).
    import zlib, struct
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
    from PIL import Image
    import io
    im = Image.new('RGB', (100, 50), color=(255, 0, 0))
    buf = io.BytesIO()
    im.save(buf, format='JPEG')
    return buf.getvalue()


@pytest.fixture()
def frames_app(tmp_path, monkeypatch):
    fake = _make_fake_unframeo(tmp_path)
    data_dir = tmp_path / "data"
    state_file = tmp_path / "state.txt"
    state_file.write_text("ok")
    monkeypatch.setenv("FRAMES_DATA_DIR", str(data_dir))
    monkeypatch.setenv("UNFRAMEO_BIN", str(fake))
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")
    monkeypatch.setenv("FAKE_UNFRAMEO_STATE_FILE", str(state_file))
    monkeypatch.setenv("FRAME_QUEUE_RETRY_S", "1")
    monkeypatch.setenv("FRAME_QUEUE_MAX_AGE_S", str(3 * 24 * 60 * 60))

    # Reload modules so they pick up env.
    import services.frames.store as store_mod
    import services.frames.unframeo as unframeo_mod
    import services.frames.main as main_mod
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
    client, main_mod, state_file, data_dir = frames_app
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
    client, main_mod, state_file, data_dir = frames_app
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
    client, main_mod, state_file, data_dir = frames_app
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


def test_wrong_file_type_rejected(frames_app):
    client, main_mod, state_file, data_dir = frames_app
    state_file.write_text("ok")
    frame = client.post("/frames", json={"name": "Office", "code": "12345678"}, headers=HEADERS).json()["frame"]
    frame_id = frame["id"]

    r = client.post(f"/frames/{frame_id}/pictures", content=b"not an image at all", headers={**HEADERS, "Content-Type": "application/octet-stream"})
    assert r.status_code == 400
    detail = r.json()["detail"].lower()
    assert "jpeg" in detail or "png" in detail or "webp" in detail


def test_frame_offline_queues_and_restart_delivers(frames_app, tmp_path, monkeypatch):
    client, main_mod, state_file, data_dir = frames_app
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
    import services.frames.store as store_mod
    import services.frames.unframeo as unframeo_mod
    import services.frames.main as main_mod2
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
    client, main_mod, state_file, data_dir = frames_app
    r = client.get("/frames")
    assert r.status_code == 403
    r = client.get("/health")
    assert r.status_code == 200


def test_image_normalization_rotates_exif_and_caps_longest_side(tmp_path):
    from PIL import Image
    import io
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
    client, main_mod, state_file, data_dir = frames_app
    state_file.write_text("ok")
    frame = client.post("/frames", json={"name": "Big", "code": "12345678"}, headers=HEADERS).json()["frame"]
    frame_id = frame["id"]

    # Just over the 30 MB cap; starts with JPEG magic so content-type is irrelevant.
    too_big = b"\xff\xd8\xff" + (b"0" * (30 * 1024 * 1024))
    r = client.post(f"/frames/{frame_id}/pictures", content=too_big, headers={**HEADERS, "Content-Type": "image/jpeg"})
    assert r.status_code == 400
    assert "30" in r.json()["detail"]
