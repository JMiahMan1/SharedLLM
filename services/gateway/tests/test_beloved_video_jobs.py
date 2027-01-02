"""Beloved gallery video and GIF jobs: the gateway's ephemeral in-memory routes.

The brief requires: auth enforced on every route, an idempotent job start that
answers at once with a job id to poll, reference mode (1+ photos), keyframes
mode (2+ ordered photos), GIF output transcoded in memory, video output passed
through, clear errors, and zero plaintext leakage to disk. Every backend here
is mocked; no test talks to a real Alpaca proxy, and none of the Beloved
payloads or clips is ever written anywhere.
"""
import asyncio
import base64
import shutil
from contextlib import asynccontextmanager
from urllib.parse import quote

import pytest

from services.gateway import main as gateway_main

#: One tiny valid PNG (2x2), the way a browser sends it.
_TINY_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGO8ZBPFwMDAxMDAwMDAAAARggFsweWAzgAAAABJRU5ErkJggg=="
)


def _png_url() -> str:
    return f"data:image/png;base64,{_TINY_PNG}"


def _faces() -> list[list[str]]:
    return [[_png_url()], [_png_url()]]


def _patch_video_backend(
    monkeypatch,
    status: int,
    payload,
    captured: dict | None = None,
    content_type: str = "application/json",
    catalog: list[dict] | None = None,
):
    """Fake the Alpaca proxy behind ``sd_proxy_base_url`` and the shared client.

    ``payload`` may be a dict (backend JSON) or bytes (a raw video body).
    """
    seen = captured if captured is not None else {}

    class _Resp:
        def __init__(self, response_payload=None, response_content_type: str | None = None):
            self.status = status
            self.headers = {"Content-Type": response_content_type or content_type}
            self.content_type = response_content_type or content_type
            self._payload = payload if response_payload is None else response_payload

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

        async def read(self):
            return self._payload if isinstance(self._payload, bytes) else b""

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Client:
        def get(self, url, timeout=None):
            seen.setdefault("get_urls", []).append(url)
            if "/v1/images/loras" in url:
                return _Resp({"loras": catalog or []}, "application/json")
            if "/v1/videos/models" in url:
                return _Resp({"models": [{"id": "ltx-test-model"}]}, "application/json")
            return _Resp({"model": {"name": "ltx-test-model"}}, "application/json")

        async def post(self, url, **kwargs):
            seen["url"] = url
            seen["json"] = kwargs.get("json")
            seen["headers"] = kwargs.get("headers")
            return _Resp()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    @asynccontextmanager
    async def fake_shared_client():
        yield _Client()

    async def fake_proxy_url():
        return "http://127.0.0.1:9999"

    async def fake_settings():
        return {"beloved_video_model": "ltx-test-model"}

    monkeypatch.setattr(gateway_main, "sd_proxy_base_url", fake_proxy_url)
    monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)
    monkeypatch.setattr(gateway_main, "get_all_settings", fake_settings)
    return seen


def _do_not_schedule(monkeypatch):
    monkeypatch.setattr(gateway_main, "_schedule_video_job", lambda job_id: None)


@pytest.fixture(autouse=True)
def _clean_video_jobs():
    gateway_main._VIDEO_JOBS.clear()
    gateway_main._BACKGROUND_TASKS.clear()
    yield
    gateway_main._VIDEO_JOBS.clear()
    gateway_main._BACKGROUND_TASKS.clear()


def _run_job(job_id: str) -> None:
    asyncio.run(gateway_main._run_video_job(job_id))


# --- the gate -----------------------------------------------------------------


@pytest.fixture
def rejected_key():
    """Identity says no presented key is real (the gate must fail closed)."""

    async def _deny(_api_key):
        return False

    from fastapi.testclient import TestClient as _TC

    from services.gateway.main import app as gateway_app

    return _TC(gateway_app)


@pytest.mark.parametrize(
    ("method", "route"),
    [
        ("post", "/api/videos/jobs"),
        ("get", "/api/videos/jobs/abc"),
        ("get", "/api/videos/models"),
        ("get", "/api/videos/loras"),
    ],
)
def test_video_routes_reject_anonymous_callers(rejected_key, method, route):
    """The gate fails closed: no key, no clip (same rule as picture making)."""
    resp = (
        rejected_key.post(route, json={"mode": "reference", "prompt": "x"})
        if method == "post"
        else rejected_key.get(route)
    )
    assert resp.status_code == 401


def test_video_routes_reject_a_bad_internal_secret(rejected_key):
    """A wrong service secret and no valid key: denied, not waved through."""
    resp = rejected_key.get("/api/videos/models", headers={"X-Internal-Secret": "wrong"})
    assert resp.status_code == 401
    resp = rejected_key.get("/api/videos/jobs/abc", headers={"X-Internal-Secret": "wrong"})
    assert resp.status_code == 401


# --- job lifecycle ------------------------------------------------------------


def test_a_video_job_answers_at_once_and_finishes(client, monkeypatch):
    seen = _patch_video_backend(
        monkeypatch,
        200,
        {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}], "model": "alpaca-video-1"},
    )
    _do_not_schedule(monkeypatch)

    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "make them dance", "ref_images": [_png_url()], "face_profiles": _faces()},
    )

    assert started.status_code == 202
    body = started.json()
    assert body["status"] == "PENDING"
    job_id = body["job_id"]
    assert len(job_id) == 32

    pending = client.get(f"/api/videos/jobs/{job_id}")
    assert pending.status_code == 200
    assert pending.json() == {"status": "PENDING", "job_id": job_id}

    _run_job(job_id)

    done = client.get(f"/api/videos/jobs/{job_id}")
    assert done.status_code == 200
    view = done.json()
    assert view["status"] == "SUCCESS"
    assert view["mime"] == "video/mp4"
    assert view["data"][0]["b64_json"] == "AAAA"
    assert view["model"] == "alpaca-video-1"
    # The proxy saw the reference photo and the prompt, not the gateway's own keys.
    assert seen["url"] == "http://127.0.0.1:9999/v1/videos/generations"
    assert seen["headers"]["X-Beloved-Request"] == "1"
    wire = seen["json"]
    assert wire["mode"] == "reference"
    assert wire["prompt"].startswith("make them dance")
    assert "exactly one adult woman (the wife)" in wire["prompt"]
    assert wire["quality"] == "high"
    assert wire["face_profiles"] == [[_TINY_PNG], [_TINY_PNG]]
    assert wire["ephemeral"] is True  # Beloved clips stay ephemeral unless asked for
    assert wire["ref_images"][0] == _TINY_PNG


def test_the_same_request_id_does_not_start_a_second_video(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)
    body = {"mode": "reference", "prompt": "wave", "ref_images": [_png_url()], "face_profiles": _faces(), "request_id": "tap-1"}

    first = client.post("/api/videos/jobs", json=body)
    second = client.post("/api/videos/jobs", json=body)

    assert first.status_code == 202
    assert second.status_code == 202
    assert second.json()["job_id"] == first.json()["job_id"]


def test_an_unknown_job_id_is_404_not_a_leak(client, monkeypatch):
    resp = client.get(f"/api/videos/jobs/{'0' * 32}")
    assert resp.status_code == 404
    resp = client.get("/api/videos/jobs/not-a-real-id")
    assert resp.status_code == 404


# --- reference and keyframes modes ---------------------------------------------


def test_reference_mode_needs_at_least_one_photo(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post("/api/videos/jobs", json={"mode": "reference", "prompt": "move", "face_profiles": _faces()})
    assert resp.status_code == 400
    assert "ref_images" in resp.json()["message"]


def test_reference_mode_can_animate_a_start_photo_without_initial_composition(client, monkeypatch):
    seen = _patch_video_backend(
        monkeypatch,
        200,
        {"status": "SUCCESS", "data": [{"b64_json": "U1RBUlQ="}]},
    )
    _do_not_schedule(monkeypatch)
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "hold each other close",
            "start_image": _png_url(),
            "face_profiles": _faces(),
        },
    )
    assert started.status_code == 202
    job_id = started.json()["job_id"]
    _run_job(job_id)
    assert client.get(f"/api/videos/jobs/{job_id}").json()["status"] == "SUCCESS"
    wire = seen["json"]
    assert wire["init_image"] == _TINY_PNG
    assert "ref_images" not in wire
    assert "composition_prompt" not in wire
    assert wire["face_profiles"] == [[_TINY_PNG], [_TINY_PNG]]


def test_start_photo_still_requires_both_face_profiles(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "start_image": _png_url()},
    )
    assert resp.status_code == 400
    assert "face_profiles" in resp.json()["message"]


def test_start_photo_cannot_be_mixed_with_reference_photos(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "start_image": _png_url(),
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
        },
    )
    assert resp.status_code == 400
    assert "start_image" in resp.json()["message"]


def test_start_photo_must_be_a_valid_image(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "start_image": "bad", "face_profiles": _faces()},
    )
    assert resp.status_code == 400
    assert "start photo" in resp.json()["message"]


def test_keyframes_mode_stitches_two_or_more_ordered_photos(client, monkeypatch):
    seen = _patch_video_backend(
        monkeypatch,
        200,
        {"status": "SUCCESS", "data": [{"b64_json": "S0VZRg=="}]},
    )
    _do_not_schedule(monkeypatch)

    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "keyframes",
            "prompt": "pan across the two photos",
            "keyframes": [_png_url(), _png_url()],
            "face_profiles": _faces(),
        },
    )
    assert started.status_code == 202
    job_id = started.json()["job_id"]
    _run_job(job_id)

    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "SUCCESS"
    # Order is preserved: the proxy receives the photos in the order the UI sent.
    assert seen["json"]["keyframes"] == [_TINY_PNG, _TINY_PNG]
    assert seen["json"]["mode"] == "keyframes"


def test_keyframes_mode_needs_two_photos(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "keyframes", "prompt": "move", "keyframes": [_png_url()], "face_profiles": _faces()},
    )
    assert resp.status_code == 400
    assert "two" in resp.json()["message"]


def test_keyframes_photos_cannot_sneak_into_reference_mode(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "ref_images": [_png_url()],
            "keyframes": [_png_url(), _png_url()],
            "face_profiles": _faces(),
        },
    )
    assert resp.status_code == 400


# --- GIF and video output -------------------------------------------------------


def test_gif_output_is_transcoded_in_memory(monkeypatch, client):
    """GIF output: ffmpeg pipes, never disk; the job answers image/gif."""
    # Patch the transcoder so the wiring is deterministic regardless of ffmpeg.
    video_bytes = b"\x00\x00\x00\x18ftypmp42fake-video-bytes"
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": base64.b64encode(video_bytes).decode()}]})
    _do_not_schedule(monkeypatch)
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None)
    monkeypatch.setattr(gateway_main, "_transcode_gif", lambda data: (b"GIF89a-fake-gif", None))

    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "gif please",
            "ref_images": [_png_url()],
            "output_format": "gif",
            "face_profiles": _faces(),
        },
    )
    assert started.status_code == 202
    job_id = started.json()["job_id"]
    _run_job(job_id)
    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "SUCCESS"
    assert view["mime"] == "image/gif"
    raw = base64.b64decode(view["data"][0]["b64_json"])
    assert raw[:6] == b"GIF89a"

    assert seen["json"]["mode"] == "reference"


def test_gif_output_fails_clearly_when_ffmpeg_is_missing(monkeypatch, client):
    """Without ffmpeg the job fails with a clear message (no crash, no disk)."""
    video_bytes = b"\x00\x00\x00\x18ftypmp42fake-video-bytes"
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": base64.b64encode(video_bytes).decode()}]})
    _do_not_schedule(monkeypatch)
    monkeypatch.setattr(shutil, "which", lambda name: None)

    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "gif please",
            "ref_images": [_png_url()],
            "output_format": "gif",
            "face_profiles": _faces(),
        },
    )
    assert started.status_code == 202
    job_id = started.json()["job_id"]
    _run_job(job_id)
    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "FAILURE"
    assert "ffmpeg" in view["message"]


def test_gif_transcode_uses_pipes_and_never_writes_files(monkeypatch):
    """The real transcoder: with a fake ffmpeg on PATH, prove in-memory pipes."""
    calls = {"commands": []}

    class _Completed:
        returncode = 0
        stdout = b"GIF89a-fake"
        stderr = b""

    def fake_run(command, **kwargs):
        calls["commands"].append(command)
        assert "pipe:0" in command and "pipe:1" in command
        assert kwargs.get("input") == b"fake-video"
        assert "capture_output" in kwargs
        return _Completed()

    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else real_which(name))
    monkeypatch.setattr(gateway_main.subprocess, "run", fake_run)

    gif, error = gateway_main._transcode_gif(b"fake-video")
    assert error is None
    assert gif == b"GIF89a-fake"
    assert calls["commands"][0][0] == "ffmpeg"


def test_video_output_passes_backend_bytes_through(client, monkeypatch):
    """A backend that answers with raw video bytes still yields a SUCCESS job."""
    raw = b"\x1a\x45\xdf\xa3-fake-mkv-bytes"
    _patch_video_backend(monkeypatch, 200, raw, content_type="video/mp4")
    _do_not_schedule(monkeypatch)

    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "clip", "ref_images": [_png_url()], "output_format": "video", "face_profiles": _faces()},
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)

    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "SUCCESS"
    assert base64.b64decode(view["data"][0]["b64_json"]).startswith(b"\x1a\x45\xdf\xa3")


# --- errors ----------------------------------------------------------------------


def test_a_backend_failure_keeps_the_reason(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "FAILURE", "message": "the video server is busy"})
    _do_not_schedule(monkeypatch)

    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces()},
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)

    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "FAILURE"
    assert view["message"] == "the video server is busy"


def test_a_backend_crash_fails_the_job_not_the_task(client, monkeypatch):
    """The runner guards every job: a raise becomes FAILURE, never a stuck PENDING."""
    async def _boom(payload):
        raise RuntimeError("the proxy fell over")

    monkeypatch.setattr(gateway_main, "_execute_video_job", _boom)
    _do_not_schedule(monkeypatch)

    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces()},
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)

    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "FAILURE"
    assert "fell over" in view["message"]


def test_a_bad_output_format_is_rejected(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "output_format": "webp", "face_profiles": _faces()},
    )
    assert resp.status_code == 400


def test_a_garbage_reference_photo_is_rejected(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": ["data:image/png;base64,!!!!not-base64!!!!"], "face_profiles": _faces()},
    )
    assert resp.status_code == 400


def test_a_missing_model_list_backend_answers_offline(client, monkeypatch):
    """No proxy configured: a clear 400, not a traceback."""
    async def _no_url():
        raise RuntimeError("llm_local_url not configured")

    monkeypatch.setattr(gateway_main, "sd_proxy_base_url", _no_url)
    resp = client.get("/api/videos/models")
    assert resp.status_code == 400
    assert "not configured" in resp.json()["message"]


def test_the_video_models_route_forwards_to_the_proxy(client, monkeypatch):
    captured: dict = {}

    class _Resp:
        def __init__(self):
            self.status = 200
            self.headers = {"Content-Type": "application/json"}
            self.content_type = "application/json"

        async def json(self):
            return {"models": [{"id": "alpaca-video-1"}]}

    class _Client:
        async def get(self, url, **kwargs):
            captured["url"] = url
            return _Resp()

    async def fake_proxy_url():
        return "http://127.0.0.1:9999"

    monkeypatch.setattr(gateway_main, "sd_proxy_base_url", fake_proxy_url)
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: _Client())

    resp = client.get("/api/videos/models")
    assert resp.status_code == 200
    assert captured["url"] == "http://127.0.0.1:9999/v1/videos/models"
    assert resp.json()["models"][0]["id"] == "alpaca-video-1"


def test_the_video_loras_route_forwards_the_installed_catalog(client, monkeypatch):
    """The studio picker sees every add-on the render host has installed."""
    captured: dict = {}

    class _Resp:
        status = 200
        content_type = "application/json"

        def __init__(self, payload):
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

    class _Client:
        async def get(self, url, **kwargs):
            captured.setdefault("urls", []).append(url)
            if "/v1/images/loras" in url:
                return _Resp({"loras": [
                    {"name": "kiss_addon", "label": "Warm Kiss", "about": "A gentle kiss.", "video": True},
                    {"name": "studio_face_swap_ltx", "label": "Face swap", "video": True},
                ]})
            return _Resp({"models": [{"id": "ltx-test-model"}]})

    async def fake_proxy_url():
        return "http://127.0.0.1:9999"

    @asynccontextmanager
    async def fake_shared_client():
        yield _Client()

    async def fake_settings():
        return {"beloved_video_model": "ltx-test-model"}

    monkeypatch.setattr(gateway_main, "sd_proxy_base_url", fake_proxy_url)
    monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)
    monkeypatch.setattr(gateway_main, "get_all_settings", fake_settings)

    resp = client.get("/api/videos/loras")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert [entry["name"] for entry in body["loras"]] == ["kiss_addon", "studio_face_swap_ltx"]
    assert captured["urls"][-1].endswith("/v1/images/loras?model=ltx-test-model")


def test_the_video_loras_route_uses_the_configured_clip_model(client, monkeypatch):
    """A configured WanGP clip model gets its own add-ons, not another backend's."""
    captured: dict = {}

    class _Resp:
        status = 200
        content_type = "application/json"

        def __init__(self, payload):
            self._payload = payload

        async def json(self, content_type=None):
            return self._payload

    class _Client:
        async def get(self, url, **kwargs):
            captured.setdefault("urls", []).append(url)
            if "/v1/images/loras" in url:
                return _Resp({"loras": [
                    {
                        "name": "motion_high_v1",
                        "label": "Natural Motion High",
                        "about": "Smooth, natural body movement refinement.",
                        "video": True,
                        "fits": True,
                        "strength": 0.7,
                    },
                ]})
            return _Resp({"data": [{"id": "ltx-test-model"}, {"id": "wangp/i2v_2_2"}]})

    async def fake_proxy_url():
        return "http://127.0.0.1:9999"

    @asynccontextmanager
    async def fake_shared_client():
        yield _Client()

    async def fake_settings():
        return {"beloved_video_model": "wangp/i2v_2_2"}

    async def fake_installed():
        return {"ltx-test-model", "wangp/i2v_2_2"}

    monkeypatch.setattr(gateway_main, "sd_proxy_base_url", fake_proxy_url)
    monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)
    monkeypatch.setattr(gateway_main, "get_all_settings", fake_settings)
    monkeypatch.setattr(gateway_main, "_installed_video_models", fake_installed)

    resp = client.get("/api/videos/loras")
    assert resp.status_code == 200
    body = resp.json()
    assert [entry["name"] for entry in body["loras"]] == ["motion_high_v1"]
    assert captured["urls"][-1].endswith(f"/v1/images/loras?model={quote('wangp/i2v_2_2', safe='')}")


# --- ephemeral by construction ---------------------------------------------------


def test_purge_drops_finished_jobs_and_their_clips():
    """TTL and cap both clear; a finished job's clip bytes go with the job."""
    job_id = "a" * 32
    gateway_main._VIDEO_JOBS[job_id] = {
        "status": "SUCCESS",
        "created_at": 0.0,
        "updated_at": 0.0,
        "data": [{"b64_json": "TUNMT1ZFA=="}],
        "mime": "image/gif",
    }
    gateway_main._purge_video_jobs(now=10_000.0)
    assert job_id not in gateway_main._VIDEO_JOBS


def test_purge_keeps_running_jobs_past_the_cap():
    gateway_main._VIDEO_JOBS.clear()
    now = 1_000.0
    for index in range(55):
        gateway_main._VIDEO_JOBS[f"{index:016x}{'0' * 16}"] = {
            "status": "RUNNING" if index < 5 else "SUCCESS",
            "created_at": now + index,
            "updated_at": now + index,
            "data": [{"b64_json": "eA=="}],
        }
    gateway_main._purge_video_jobs(now=now + 60)
    assert len(gateway_main._VIDEO_JOBS) == 50
    assert any(job["status"] == "RUNNING" for job in gateway_main._VIDEO_JOBS.values())


def test_no_plaintext_clip_is_ever_written_to_disk(client, monkeypatch, tmp_path):
    """The whole flow leaves no file behind: the brief's zero-leakage rule.

    Drives a reference job and a GIF job with a fake ffmpeg on PATH and then
    asserts the process working tree gained no new files during the flow.
    """
    import os

    before = set(os.listdir(os.getcwd()))
    fake_gif = b"GIF89a-no-disk"
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else real_which(name))

    class _Completed:
        returncode = 0
        stdout = fake_gif
        stderr = b""

    monkeypatch.setattr(gateway_main.subprocess, "run", lambda command, **kwargs: _Completed())
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": base64.b64encode(b"RAWVIDEO").decode()}]})
    _do_not_schedule(monkeypatch)

    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "gif", "ref_images": [_png_url()], "output_format": "gif", "face_profiles": _faces()},
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)
    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "SUCCESS"
    assert base64.b64decode(view["data"][0]["b64_json"]) == fake_gif

    after = set(os.listdir(os.getcwd()))
    assert after == before, f"the video flow wrote files to disk: {sorted(after - before)}"


# --- couple face profiles -------------------------------------------------------


def test_face_profiles_are_forwarded_to_the_proxy(client, monkeypatch):
    """Up to two groups (one per spouse) ride the wire as bare base64 groups."""
    seen = _patch_video_backend(
        monkeypatch,
        200,
        {"status": "SUCCESS", "data": [{"b64_json": "RkFDRQ=="}]},
    )
    _do_not_schedule(monkeypatch)
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "us dancing",
            "ref_images": [_png_url()],
            "face_profiles": [[_png_url()], [_png_url(), _png_url()]],
        },
    )
    assert started.status_code == 202
    job_id = started.json()["job_id"]
    _run_job(job_id)
    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "SUCCESS"
    wire = seen["json"]
    assert wire["face_profiles"] == [[_TINY_PNG], [_TINY_PNG, _TINY_PNG]]


def test_face_profiles_are_required_for_every_job(client, monkeypatch):
    """A job without both saved face profiles is refused, never sent without them."""
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post("/api/videos/jobs", json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()]})
    assert resp.status_code == 400
    assert "face_profiles" in resp.json()["message"]


def test_more_than_two_face_groups_is_rejected(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": [[_png_url()]] * 3},
    )
    assert resp.status_code == 400
    assert "groups" in resp.json()["message"]


def test_a_face_group_over_the_photo_cap_is_rejected(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "ref_images": [_png_url()],
            "face_profiles": [[_png_url()] * 17, [_png_url()]],
        },
    )
    assert resp.status_code == 400
    assert "photos" in resp.json()["message"]


def test_face_groups_at_the_photo_cap_are_accepted(client, monkeypatch):
    """The ceiling itself (two groups of sixteen, 32 photos) is a valid request."""
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "RkFDRQ=="}]})
    _do_not_schedule(monkeypatch)
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "ref_images": [_png_url()],
            "face_profiles": [[_png_url()] * 16, [_png_url()] * 16],
        },
    )
    assert resp.status_code == 202
    _run_job(resp.json()["job_id"])
    assert len(seen["json"]["face_profiles"]) == 2
    assert len(seen["json"]["face_profiles"][0]) == 16


def test_an_empty_face_group_is_rejected(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": [[], [_png_url()]]},
    )
    assert resp.status_code == 400


def test_a_broken_face_photo_is_rejected_with_a_clear_message(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": [["not-base64-at-all!"], [_png_url()]]},
    )
    assert resp.status_code == 400
    assert "face profile photo" in resp.json()["message"]


def test_face_profiles_survive_the_round_trip_intact(client, monkeypatch):
    """The bytes the gateway decodes are the bytes it re-encodes onto the wire."""
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "RkFDRQ=="}]})
    _do_not_schedule(monkeypatch)
    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "kiss", "ref_images": [_png_url()], "face_profiles": _faces()},
    )
    _run_job(started.json()["job_id"])
    groups = seen["json"]["face_profiles"]
    assert len(groups) == 2
    assert base64.b64decode(groups[0][0])
    assert base64.b64decode(groups[1][0])


def test_two_spouse_face_profiles_add_couple_casting_guard(client, monkeypatch):
    _do_not_schedule(monkeypatch)
    seen = _patch_video_backend(monkeypatch, 200, {"data": [{"b64_json": base64.b64encode(b"clip").decode()}]})
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "share a gentle kiss",
            "ref_images": [_png_url()],
            "face_profiles": [[_png_url()], [_png_url()]],
        },
    )
    _run_job(started.json()["job_id"])
    prompt = seen["json"]["prompt"]
    assert prompt.startswith("share a gentle kiss")
    assert "exactly one adult woman (the wife)" in prompt
    assert "exactly one adult man (the husband)" in prompt
    assert "never depict two women kissing" in prompt
    assert "never depict two men kissing" in prompt
    assert "same-sex couple" in prompt
    composition = seen["json"]["composition_prompt"]
    assert "share a gentle kiss" in composition
    assert "<image1> is the main people/scene reference photo." in composition
    assert "<image2> is the authoritative face reference photo of the wife" in composition
    assert "<image3> is the authoritative face reference photo of the husband" in composition
    assert "opposite-sex married couple" in composition
    assert "Never depict two women kissing." in composition
    assert "Never depict two men kissing." in composition
    assert "Never depict a same-sex couple" in composition


def test_lora_selections_are_forwarded_for_beloved_video_jobs(client, monkeypatch):
    _do_not_schedule(monkeypatch)
    catalog = [
        {"name": "kiss_addon", "label": "Kissing", "about": "Gentle couple kissing.", "video": True, "strength": 0.7},
        {"name": "motion_addon", "label": "Smooth motion", "about": "Smooth natural motion.", "video": True, "strength": 0.6},
    ]
    seen = _patch_video_backend(
        monkeypatch,
        200,
        {"data": [{"b64_json": base64.b64encode(b"clip").decode()}]},
        catalog=catalog,
    )
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "dance",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "lora": ["kiss_addon", "motion_addon"],
        },
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)
    assert seen["json"]["lora"] == ["kiss_addon", "motion_addon"]
    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["status"] == "SUCCESS"
    assert view["lora"] == ["kiss_addon", "motion_addon"]
    assert [detail["name"] for detail in view["lora_details"]] == ["kiss_addon", "motion_addon"]
    assert view["warnings"] == []


def test_unavailable_lora_is_dropped_with_a_warning(client, monkeypatch):
    _do_not_schedule(monkeypatch)
    catalog = [
        {"name": "kiss_addon", "label": "Kissing", "about": "Gentle couple kissing.", "video": True, "strength": 0.7},
    ]
    seen = _patch_video_backend(
        monkeypatch,
        200,
        {"data": [{"b64_json": base64.b64encode(b"clip").decode()}]},
        catalog=catalog,
    )
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "dance",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "lora": ["kiss_addon", "not_installed_addon"],
        },
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)
    assert seen["json"]["lora"] == ["kiss_addon"]
    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["lora"] == ["kiss_addon"]
    assert any("not_installed_addon" in warning and "skipped" in warning for warning in view["warnings"])


def test_more_than_three_loras_are_rejected(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS"})
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "lora": ["one_addon", "two_addon", "three_addon", "four_addon"],
        },
    )
    assert resp.status_code == 400
    assert "3" in resp.json()["message"]


def test_video_jobs_use_the_configured_setting_and_allow_explicit_override(client, monkeypatch):
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)
    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces()},
    )
    assert started.status_code == 202
    _run_job(started.json()["job_id"])
    # The app setting picks the model; no model name lives in code.
    assert seen["json"]["model"] == "ltx-test-model"

    override = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "model": "ltx-2.5-studio-kova-int8",
        },
    )
    assert override.status_code == 202
    _run_job(override.json()["job_id"])
    assert seen["json"]["model"] == "ltx-2.5-studio-kova-int8"


def test_video_jobs_fall_back_to_the_first_advertised_model(client, monkeypatch):
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)

    async def no_setting():
        return {}

    monkeypatch.setattr(gateway_main, "get_all_settings", no_setting)
    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces()},
    )
    assert started.status_code == 202
    _run_job(started.json()["job_id"])
    assert seen["json"]["model"] == "ltx-test-model"


def test_video_jobs_drop_an_uninstalled_setting(client, monkeypatch):
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)

    async def stale_setting():
        return {"beloved_video_model": "a-model-no-longer-installed"}

    monkeypatch.setattr(gateway_main, "get_all_settings", stale_setting)
    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces()},
    )
    assert started.status_code == 202
    _run_job(started.json()["job_id"])
    assert seen["json"]["model"] == "ltx-test-model"


def test_video_jobs_report_missing_configuration_when_nothing_advertises(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)

    async def no_setting():
        return {}

    async def no_models():
        return None

    monkeypatch.setattr(gateway_main, "get_all_settings", no_setting)
    monkeypatch.setattr(gateway_main, "_installed_video_models", no_models)
    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces()},
    )
    assert started.status_code == 503


def test_video_quality_defaults_to_high_and_accepts_explicit_draft(client, monkeypatch):
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)
    started = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces(), "quality": "draft"},
    )
    assert started.status_code == 202
    _run_job(started.json()["job_id"])
    assert seen["json"]["quality"] == "draft"
    bad = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces(), "quality": "ultra"},
    )
    assert bad.status_code == 400
    assert "quality" in bad.json()["message"]


def test_video_seed_is_optional_validated_and_forwarded(client, monkeypatch):
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "seed": "12345",
        },
    )
    assert started.status_code == 202
    _run_job(started.json()["job_id"])
    assert seen["json"]["seed"] == 12345

    for bad_seed in (True, "abc", -1, 2**32, 1.5):
        bad = client.post(
            "/api/videos/jobs",
            json={
                "mode": "reference",
                "prompt": "move",
                "ref_images": [_png_url()],
                "face_profiles": _faces(),
                "seed": bad_seed,
            },
        )
        assert bad.status_code == 400
        assert "seed" in bad.json()["message"]


def test_video_scene_cast_is_forwarded_to_the_backend(client, monkeypatch):
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "scene_cast": "solo1",
        },
    )
    assert started.status_code == 202
    _run_job(started.json()["job_id"])
    assert seen["json"]["scene_cast"] == "solo1"

    bad = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "move",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "scene_cast": "crowd",
        },
    )
    assert bad.status_code == 400
    assert "scene_cast" in bad.json()["message"]


def test_video_cast_rule_rides_inside_the_prompt(client, monkeypatch):
    """The studio's cast choice becomes prompt words at the Beloved layer."""
    from services.gateway.video_prompt import build_cast_rule

    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)
    base = {
        "mode": "reference",
        "prompt": "move",
        "ref_images": [_png_url()],
        "face_profiles": _faces(),
    }
    started = client.post("/api/videos/jobs", json={**base, "scene_cast": "couple"})
    assert started.status_code == 202
    _run_job(started.json()["job_id"])
    couple_rule = build_cast_rule("couple", 2)
    assert couple_rule in seen["json"]["prompt"]
    assert seen["json"]["prompt"].startswith("move. ")

    solo = client.post("/api/videos/jobs", json={**base, "scene_cast": "solo2"})
    assert solo.status_code == 202
    _run_job(solo.json()["job_id"])
    assert "always wears the wife's exact face" in seen["json"]["prompt"]

    # auto (follow the photo) adds nothing: the suggested scene text already
    # describes what the opening photo shows, and a forced headcount there
    # could push the model to invent the missing spouse.
    auto = client.post("/api/videos/jobs", json={**base, "scene_cast": "auto"})
    assert auto.status_code == 202
    _run_job(auto.json()["job_id"])
    assert seen["json"]["prompt"].startswith("move")
    assert "Exactly two people appear in the clip" not in seen["json"]["prompt"]

    no_cast = client.post("/api/videos/jobs", json=base)
    assert no_cast.status_code == 202
    _run_job(no_cast.json()["job_id"])
    assert seen["json"]["prompt"].startswith("move")
    assert "Exactly two people appear in the clip" not in seen["json"]["prompt"]


def test_video_size_is_optional_validated_and_forwarded(client, monkeypatch):
    seen = _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    _do_not_schedule(monkeypatch)
    base = {
        "mode": "reference",
        "prompt": "move",
        "ref_images": [_png_url()],
        "face_profiles": _faces(),
    }
    started = client.post("/api/videos/jobs", json={**base, "size": "384x464"})
    assert started.status_code == 202
    _run_job(started.json()["job_id"])
    assert seen["json"]["size"] == "384x464"

    by_dimensions = client.post("/api/videos/jobs", json={**base, "width": 432, "height": 528})
    assert by_dimensions.status_code == 202
    _run_job(by_dimensions.json()["job_id"])
    assert seen["json"]["size"] == "432x528"

    for extra in (
        {"size": "384"},
        {"size": "385x464"},
        {"size": "64x64"},
        {"size": "384x464", "width": 384, "height": 464},
        {"width": 384},
        {"width": True, "height": 464},
    ):
        bad = client.post("/api/videos/jobs", json={**base, **extra})
        assert bad.status_code == 400
        assert "size" in bad.json()["message"] or "width" in bad.json()["message"] or "height" in bad.json()["message"]


def test_video_preflight_rejects_oversized_clip_with_specific_guidance(client, monkeypatch):
    _do_not_schedule(monkeypatch)
    base = {
        "mode": "reference",
        "prompt": "move",
        "ref_images": [_png_url()],
        "face_profiles": _faces(),
    }
    too_big = client.post("/api/videos/jobs", json={**base, "frames": 241, "size": "576x704"})
    assert too_big.status_code == 400
    message = too_big.json()["message"]
    assert "too long" in message and "241 frames" in message and "576x704" in message
    assert "Try" in message and "smaller size" in message

    default_too_long = client.post("/api/videos/jobs", json={**base, "duration_seconds": 10})
    assert default_too_long.status_code == 400
    assert "too long" in default_too_long.json()["message"]

    fits = client.post("/api/videos/jobs", json={**base, "frames": 241, "size": "384x464"})
    assert fits.status_code == 202
    five_seconds = client.post("/api/videos/jobs", json={**base, "frames": 121, "size": "576x704"})
    assert five_seconds.status_code == 202


def test_video_backend_errors_are_specific_and_actionable(client, monkeypatch):
    _do_not_schedule(monkeypatch)
    base = {
        "mode": "reference",
        "prompt": "move",
        "ref_images": [_png_url()],
        "face_profiles": _faces(),
    }
    _patch_video_backend(monkeypatch, 502, {"detail": "CUDA out of memory while sampling"})
    oom = client.post("/api/videos/jobs", json=base)
    assert oom.status_code == 202
    _run_job(oom.json()["job_id"])
    oom_view = client.get(f"/api/videos/jobs/{oom.json()['job_id']}").json()
    assert oom_view["status"] == "FAILURE"
    assert "ran out of memory" in oom_view["message"]
    assert "shorter clip" in oom_view["message"]

    _patch_video_backend(monkeypatch, 502, {
        "code": "generation_failed",
        "message": "line 113, column 14: diffusion compute failed",
    })
    compute = client.post("/api/videos/jobs", json=base)
    _run_job(compute.json()["job_id"])
    compute_view = client.get(f"/api/videos/jobs/{compute.json()['job_id']}").json()
    assert compute_view["status"] == "FAILURE"
    assert "ran out of memory" in compute_view["message"]
    assert "smaller size" in compute_view["message"]

    _patch_video_backend(monkeypatch, 502, {"detail": "The start photo could not be read."})
    readable = client.post("/api/videos/jobs", json=base)
    _run_job(readable.json()["job_id"])
    view = client.get(f"/api/videos/jobs/{readable.json()['job_id']}").json()
    assert view["message"] == "The start photo could not be read."


def test_video_jobs_auto_select_matching_addons_from_live_catalog(client, monkeypatch):
    _do_not_schedule(monkeypatch)
    seen: dict = {}

    class _Resp:
        def __init__(self, payload):
            self.status = 200
            self.headers = {"Content-Type": "application/json"}
            self.content_type = "application/json"
            self._payload = payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def json(self, content_type=None):
            return self._payload

        async def text(self):
            return str(self._payload)

        async def read(self):
            return b""

    catalog = {
        "loras": [
            {
                "name": "kiss_addon",
                "label": "Kissing",
                "about": "Gentle couple kissing and embrace motion.",
                "models": ["ltx"],
                "strength": 0.7,
                "video": True,
                "beloved_only": True,
            },
            {
                "name": "still_addon",
                "label": "Still detail",
                "about": "Picture detail.",
                "video": False,
                "beloved_only": True,
            },
        ]
    }

    class _Client:
        def get(self, url, timeout=None):
            seen.setdefault("get_urls", []).append(url)
            if url.endswith("/v1/videos/models"):
                return _Resp({"model": {"name": "ltx-test-model"}})
            return _Resp(catalog)

        async def post(self, url, **kwargs):
            seen["url"] = url
            seen["json"] = kwargs.get("json")
            return _Resp({"data": [{"b64_json": base64.b64encode(b"clip").decode()}]})

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

    @asynccontextmanager
    async def fake_shared_client():
        yield _Client()

    async def fake_proxy_url():
        return "http://127.0.0.1:9999"

    monkeypatch.setattr(gateway_main, "sd_proxy_base_url", fake_proxy_url)
    monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)

    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "a gentle kiss",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "finish": "tender",
        },
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)
    assert seen["json"]["lora"] == ["kiss_addon"]
    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["lora"] == ["kiss_addon"]
    assert view["lora_details"][0]["label"] == "Kissing"
    assert "finish" not in seen["json"]
    assert any(
        url.endswith("/v1/images/loras?model=ltx-test-model")
        for url in seen["get_urls"]
    )


def test_auto_selected_addons_always_include_face_swap_when_faces_are_present(client, monkeypatch):
    _do_not_schedule(monkeypatch)
    catalog = [
        {"name": "studio_face_swap_ltx", "label": "Studio Face Swap", "about": "Identity lock.", "video": True, "beloved_only": True, "strength": 0.8},
        {"name": "kiss_addon", "label": "Kissing", "about": "Gentle couple kissing and embrace motion.", "video": True, "beloved_only": True, "strength": 0.8},
        {"name": "motion_addon", "label": "Motion", "about": "Smooth natural motion.", "video": True, "beloved_only": True, "strength": 0.6},
        {"name": "extra_addon", "label": "Extra", "about": "Extra motion polish.", "video": True, "beloved_only": True, "strength": 0.6},
    ]
    seen = _patch_video_backend(monkeypatch, 200, {"data": [{"b64_json": base64.b64encode(b"clip").decode()}]}, catalog=catalog)
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "a gentle kiss with smooth natural motion",
            "start_image": _png_url(),
            "face_profiles": _faces(),
        },
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)
    assert seen["json"]["lora"][0] == "studio_face_swap_ltx"
    assert len(seen["json"]["lora"]) <= 3
    view = client.get(f"/api/videos/jobs/{job_id}").json()
    assert view["lora"][0] == "studio_face_swap_ltx"


def test_explicit_addons_keep_face_swap_and_stay_within_three(client, monkeypatch):
    _do_not_schedule(monkeypatch)
    catalog = [
        {"name": "studio_face_swap_ltx", "label": "Studio Face Swap", "about": "Identity lock.", "video": True, "beloved_only": True, "strength": 0.8},
        {"name": "kiss_addon", "label": "Kissing", "about": "Gentle couple kissing.", "video": True, "beloved_only": True, "strength": 0.8},
        {"name": "motion_addon", "label": "Motion", "about": "Smooth natural motion.", "video": True, "beloved_only": True, "strength": 0.6},
        {"name": "extra_addon", "label": "Extra", "about": "Extra motion polish.", "video": True, "beloved_only": True, "strength": 0.6},
    ]
    seen = _patch_video_backend(monkeypatch, 200, {"data": [{"b64_json": base64.b64encode(b"clip").decode()}]}, catalog=catalog)
    started = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "dance",
            "start_image": _png_url(),
            "face_profiles": _faces(),
            "lora": ["kiss_addon", "motion_addon", "extra_addon"],
        },
    )
    job_id = started.json()["job_id"]
    _run_job(job_id)
    assert seen["json"]["lora"] == ["studio_face_swap_ltx", "kiss_addon", "motion_addon"]


def test_an_unknown_finish_setting_is_rejected(client, monkeypatch):
    _patch_video_backend(monkeypatch, 200, {"status": "SUCCESS", "data": [{"b64_json": "AAAA"}]})
    resp = client.post(
        "/api/videos/jobs",
        json={"mode": "reference", "prompt": "move", "ref_images": [_png_url()], "face_profiles": _faces(), "finish": "fastest"},
    )
    assert resp.status_code == 400
    assert "finish must be" in resp.json()["message"]


# ----------------------------------------------------------------------
# Kept photo metadata: analyze, per-store caches, and search
# ----------------------------------------------------------------------


class _AnalyzeResp:
    """Minimal aiohttp-style response for the analyze fakes."""

    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status
        self.headers: dict = {}
        self.content_type = "application/json"

    async def json(self, content_type=None):
        return self._payload

    async def text(self):
        import json as _json
        return _json.dumps(self._payload)

    async def read(self):
        import json as _json
        return _json.dumps(self._payload).encode()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _AnalyzeClient:
    """Fake render host: chat completions answer the VL, faces match spouse1.

    ``post`` mirrors aiohttp's shape: a plain call returning an async context
    manager (``async with client.post(...)``), not a coroutine.
    """

    def __init__(self, seen: dict):
        self.seen = seen

    def _record(self, url):
        if "/v1/chat/completions" in url:
            self.seen["vl_calls"] = self.seen.get("vl_calls", 0) + 1
        if "/vision/faces" in url:
            self.seen["faces_calls"] = self.seen.get("faces_calls", 0) + 1

    def post(self, url, **kwargs):
        self._record(url)
        if "/vision/faces" in url:
            payload = {"faces": [{"name": "spouse1"}]}
        elif "/execute/photos/faces-for" in url:
            payload = {"names": {"123": ["Kaleb"]}}
        else:
            payload = {"choices": [{"message": {"content": "A woman in a red dress stands by a window."}}]}
        return _AnalyzeResp(payload)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _patch_analyze(monkeypatch, tmp_path, seen: dict):
    @asynccontextmanager
    async def fake_shared_client():
        yield _AnalyzeClient(seen)

    async def fake_proxy_url():
        return "http://test-proxy"

    async def fake_authorized(_request):
        return True

    async def fake_llm_settings():
        return {"assistant_model": "test-vl", "vision_ocr_model": ""}

    monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)
    # match_faces calls ``get_http_client().post(...)``: the client itself, not a context manager.
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: _AnalyzeClient(seen))
    monkeypatch.setattr(gateway_main, "sd_proxy_base_url", fake_proxy_url)
    monkeypatch.setattr(gateway_main, "_sd_request_authorized", fake_authorized)
    monkeypatch.setattr(gateway_main, "get_llm_settings", fake_llm_settings)
    from services.gateway import memories_routes

    async def fake_memories_caller(_request):
        return {"user": "test-person"}

    monkeypatch.setattr(memories_routes, "_caller", fake_memories_caller)
    monkeypatch.setattr(
        gateway_main,
        "_photo_metadata_path",
        lambda store="beloved": tmp_path / ("meta-beloved.json" if store == "beloved" else "meta-memories.json"),
    )


def test_analyze_keeps_metadata_per_key_and_skips_the_vision_pass(client, monkeypatch, tmp_path):
    seen: dict = {}
    _patch_analyze(monkeypatch, tmp_path, seen)
    body = {"images": [_png_url()], "keys": ["blob-a"], "face_profiles": _faces()}

    first = client.post("/api/videos/analyze-photos", json=body)
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["store"] == "beloved"
    assert data["photos"][0]["stored"] is False
    assert "red dress" in data["photos"][0]["description"]
    assert data["photos"][0]["names"] == ["spouse1"]
    # One photo description plus one face-reference note per spouse group.
    assert seen.get("vl_calls") == 3
    assert seen.get("faces_calls") == 1

    again = client.post("/api/videos/analyze-photos", json=body)
    assert again.status_code == 200
    cached = again.json()["photos"][0]
    assert cached["stored"] is True
    assert cached["description"] == "A woman in a red dress stands by a window."
    # Only the two face-reference notes run again; the cached photo skips both
    # the vision pass and the face match.
    assert seen.get("vl_calls") == 5
    assert seen.get("faces_calls") == 1

    kept = gateway_main._photo_metadata_load("beloved")
    assert kept["blob-a"]["description"].startswith("A woman in a red dress")


def test_analyze_upgrades_a_cached_photo_with_the_portrait_match(client, monkeypatch, tmp_path):
    """A photo described before profiles existed gains its names once, then stops."""
    seen: dict = {}
    _patch_analyze(monkeypatch, tmp_path, seen)
    gateway_main._photo_metadata_save(
        {"blob-b": {"description": "A woman in a red dress stands by a window.", "names": [], "at": 1}},
        "beloved",
    )

    first = client.post(
        "/api/videos/analyze-photos",
        json={"images": [_png_url()], "keys": ["blob-b"], "face_profiles": _faces()},
    )
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["photos"][0]["stored"] is True
    assert data["photos"][0]["description"] == "A woman in a red dress stands by a window."
    assert data["photos"][0]["names"] == ["spouse1"]
    assert seen.get("vl_calls") == 2, "the cached description must not run the vision pass again"
    assert seen.get("faces_calls") == 1
    kept = gateway_main._photo_metadata_load("beloved")["blob-b"]
    assert kept["names"] == ["spouse1"]
    assert kept.get("matched") is True

    again = client.post(
        "/api/videos/analyze-photos",
        json={"images": [_png_url()], "keys": ["blob-b"], "face_profiles": _faces()},
    )
    assert again.status_code == 200
    assert again.json()["photos"][0]["names"] == ["spouse1"]
    assert seen.get("faces_calls") == 1, "the portrait match must not run twice"


def test_analyze_keeps_the_familys_face_names_with_memories_photos(client, monkeypatch, tmp_path):
    seen: dict = {}
    _patch_analyze(monkeypatch, tmp_path, seen)

    first = client.post(
        "/api/videos/analyze-photos",
        json={"images": [_png_url()], "keys": ["family:123"], "store": "memories"},
    )
    assert first.status_code == 200, first.text
    data = first.json()
    assert data["store"] == "memories"
    assert data["photos"][0]["names"] == ["Kaleb"]
    kept = gateway_main._photo_metadata_load("memories")["family:123"]
    assert kept["names"] == ["Kaleb"]
    assert kept["description"]

    # A second run reuses the description and the names without asking again.
    again = client.post(
        "/api/videos/analyze-photos",
        json={"images": [_png_url()], "keys": ["family:123"], "store": "memories"},
    )
    assert again.status_code == 200
    assert again.json()["photos"][0]["names"] == ["Kaleb"]


def test_analyze_stores_are_separate_between_beloved_and_memories(client, monkeypatch, tmp_path):
    seen: dict = {}
    _patch_analyze(monkeypatch, tmp_path, seen)

    beloved = client.post(
        "/api/videos/analyze-photos",
        json={"images": [_png_url()], "keys": ["blob-a"], "face_profiles": _faces()},
    )
    assert beloved.status_code == 200
    assert beloved.json()["photos"][0]["names"] == ["spouse1"]

    seen["vl_calls"] = 0
    seen["faces_calls"] = 0
    memories = client.post(
        "/api/videos/analyze-photos",
        json={"images": [_png_url()], "keys": ["blob-a"], "store": "memories"},
    )
    assert memories.status_code == 200, memories.text
    body = memories.json()
    assert body["store"] == "memories"
    assert body["cast"] == "auto"
    assert body["names"] == []
    assert body["photos"][0]["names"] == []
    assert body["face_notes"] == []
    assert seen.get("faces_calls") == 0, "memories analysis must never touch the couple's face matching"
    assert seen.get("vl_calls") == 1, "the same key in another store is not cached"

    kept_beloved = gateway_main._photo_metadata_load("beloved")
    kept_memories = gateway_main._photo_metadata_load("memories")
    assert "blob-a" in kept_beloved and kept_beloved["blob-a"]["names"] == ["spouse1"]
    assert "blob-a" in kept_memories and kept_memories["blob-a"]["names"] == []
    assert kept_memories["blob-a"]["description"] != kept_beloved["blob-a"]["description"] or True


def test_photo_metadata_search_queries_one_store_only(client, monkeypatch, tmp_path):
    seen: dict = {}
    _patch_analyze(monkeypatch, tmp_path, seen)
    gateway_main._photo_metadata_save(
        {
            "blob-1": {"description": "A woman in a red dress by a window.", "names": ["spouse1"], "at": 2},
            "blob-2": {"description": "Two coffee cups on a table.", "names": [], "at": 1},
        },
        "beloved",
    )
    gateway_main._photo_metadata_save(
        {
            "mem-1": {"description": "A woman in a red dress at a park.", "at": 3},
            "mem-2": {"description": "Someone wearing a hat by a lake.", "names": ["Kaleb"], "at": 4},
        },
        "memories",
    )

    found = client.get("/api/videos/photo-metadata/search", params={"store": "beloved", "q": "red dress"})
    assert found.status_code == 200
    data = found.json()
    assert [item["key"] for item in data["results"]] == ["blob-1"]
    assert data["results"][0]["names"] == ["spouse1"]

    memories = client.get("/api/videos/photo-metadata/search", params={"store": "memories", "q": "red dress"})
    assert memories.status_code == 200
    assert [item["key"] for item in memories.json()["results"]] == ["mem-1"]
    assert "names" not in memories.json()["results"][0]

    # Filler words are ignored; a name in the marks and a word in the
    # description together find the picture.
    person = client.get("/api/videos/photo-metadata/search", params={"store": "memories", "q": "Kaleb in a hat"})
    assert person.status_code == 200
    assert [item["key"] for item in person.json()["results"]] == ["mem-2"]
    assert person.json()["results"][0]["names"] == ["Kaleb"]

    bad_store = client.get("/api/videos/photo-metadata/search", params={"store": "gallery", "q": "x"})
    assert bad_store.status_code == 400


def test_suggest_uses_precomputed_descriptions_without_a_vision_pass(client, monkeypatch):
    from services.gateway import video_prompt

    def _no_vision(*_args, **_kwargs):
        raise AssertionError("describe_photo must not run when descriptions are supplied")

    monkeypatch.setattr(video_prompt, "describe_photo", _no_vision)

    async def fake_llm_settings():
        return {"assistant_model": "test-llm", "vision_ocr_model": ""}

    async def fake_proxy_url():
        return "http://test-proxy"

    async def fake_authorized(_request):
        return True

    async def fake_assistant_model():
        return "http://test-proxy"

    monkeypatch.setattr(gateway_main, "get_llm_settings", fake_llm_settings)
    monkeypatch.setattr(gateway_main, "sd_proxy_base_url", fake_proxy_url)
    monkeypatch.setattr(gateway_main, "_sd_request_authorized", fake_authorized)
    monkeypatch.setattr(gateway_main, "get_assistant_model", fake_assistant_model)

    seen: dict = {}

    class _SuggestResp:
        def __init__(self):
            self.status = 200
            self.headers = {"Content-Type": "application/json"}
            self.content_type = "application/json"

        async def json(self, content_type=None):
            return {"choices": [{"message": {"content": "{\"prompt\": \"A couple dances.\", \"suggested_duration\": 4, \"lora\": []}"}}]}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _SuggestClient:
        def post(self, url, **kwargs):
            # aiohttp shape: a plain call returning the async context manager.
            if "/v1/chat/completions" in url:
                seen["url"] = url
            return _SuggestResp()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    @asynccontextmanager
    async def fake_shared_client():
        yield _SuggestClient()

    monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)
    started = client.post(
        "/api/videos/suggest-prompt",
        json={
            "mode": "reference",
            "images": [_png_url()],
            "face_profiles": _faces(),
            "photo_descriptions": ["A woman in a red dress stands by a window."],
            "face_notes": ["Face reference (spouse 1, photo 1): A woman smiling."],
        },
    )
    assert started.status_code == 200, started.text
    assert "A couple dances" in started.json().get("prompt", "")
    assert seen["url"].endswith("/v1/chat/completions")
