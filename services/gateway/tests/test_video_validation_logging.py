"""Video validation 400 failures log field name and reason only, without leaking sensitive data.

The brief requires: log only field name and reason for validation failures (no prompt text,
image bytes, names, or secrets), so future failures are diagnosable.
"""
import logging
import re

from services.gateway import main as gateway_main

# One tiny valid PNG (2x2), matches test_beloved_video_jobs.py
_TINY_PNG = (
    "iVBORw0KGgoAAAANSUhEUgAAAAIAAAACCAIAAAD91JpzAAAAFklEQVR4nGO8ZBPFwMDAxMDAwMDAAAARggFsweWAzgAAAABJRU5ErkJggg=="
)


def _png_url() -> str:
    return f"data:image/png;base64,{_TINY_PNG}"


def _faces() -> list[list[str]]:
    return [[_png_url()], [_png_url()]]


class _BackendPatcher:
    """Helper to patch the video backend during tests."""

    def __init__(self, monkeypatch, status: int, payload: dict | str | bytes):
        self.seen = {}
        self.status = status
        self.payload = payload
        self._patch(monkeypatch)

    def _patch(self, monkeypatch):
        from contextlib import asynccontextmanager

        class _Resp:
            def __init__(
                self,
                response_payload=None,
                response_content_type: str | None = None,
            ):
                self.status = self.__class__.status
                self.headers = {
                    "Content-Type": response_content_type or "application/json"
                }
                self.content_type = response_content_type or "application/json"
                self._payload = (
                    self.payload if response_payload is None else response_payload
                )

            async def json(self, content_type=None):
                return self._payload

            async def text(self):
                return str(self._payload)

            async def read(self):
                return (
                    self._payload if isinstance(self._payload, bytes) else b""
                )

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _Client:
            def get(self, url, timeout=None):
                self.seen.setdefault("get_urls", []).append(url)
                return _Resp({"model": {"name": "alpaca-video-1"}})

            async def post(self, url, **kwargs):
                self.seen["url"] = url
                self.seen["json"] = kwargs.get("json")
                self.seen["headers"] = kwargs.get("headers")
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

        monkeypatch.setattr(gateway_main, "sd_proxy_base_url", fake_proxy_url)
        monkeypatch.setattr(gateway_main, "shared_http_client", fake_shared_client)


def _assert_caplog_contains_field_reason(caplog, field: str, reason_substring: str):
    """Assert that at least one caplog record matches 'field=<field> reason=<reason_substring>'.

    The structured log line format is:
        [video_validation] 400 validation failure: field=X reason=Y
    """
    pattern = re.compile(
        rf"\[video_validation\] 400 validation failure: field={re.escape(field)} reason=.*{re.escape(reason_substring)}"
    )
    matches = [r for r in caplog.records if pattern.search(r.getMessage())]
    assert matches, (
        f"Expected caplog record matching field={field} reason={reason_substring!r} "
        f"but none found. Log records: {[r.getMessage() for r in caplog.records]}"
    )


def test_video_validation_400_logs_field_and_reason_not_sensitive_data(client, monkeypatch, caplog):
    """Video validation 400s log field=X reason=Y via caplog, not prompt/image/secrets.

    The gateway structured logging for video validation failures records:
    - field: the name of the failing parameter
    - reason: a generic validation message (not the actual prompt/image content)

    This ensures logs are diagnosable without leaking sensitive content.
    """
    caplog.set_level(logging.INFO)

    # Patch backend to accept everything (we're testing validation, not job execution)
    _BackendPatcher(monkeypatch, 200, {"status": "SUCCESS"})
    monkeypatch.setattr(gateway_main, "_schedule_video_job", lambda job_id: None)

    # Use a unique prompt phrase to check it's not in logs
    secret_prompt = "SECRET_PROMPT_PHRASE_DO_NOT_LOG_12345"
    # Use a unique base64 image to check image bytes aren't logged
    secret_image = "data:image/png;base64,U0VDUkVUX0lNU0dF"  # base64 of "SECRET_IMAGE"

    # Submit a valid request first (to ensure the system works)
    client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": secret_prompt,
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
        },
    )
    # Clear logs from the valid request
    caplog.clear()

    # Test 1: Invalid mode should return 400 and log field=mode
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "invalid_mode_value",
            "prompt": secret_prompt,
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
        },
    )
    assert resp.status_code == 400, resp.text
    assert "mode" in resp.json()["message"].lower() or "invalid" in resp.json()["message"].lower()
    _assert_caplog_contains_field_reason(caplog, "mode", "mode must be")

    # Verify no sensitive content leaked in logs
    log_text = caplog.text
    assert secret_prompt not in log_text, f"Prompt text leaked in log: {log_text}"
    assert secret_image not in log_text, f"Image bytes leaked in log: {log_text}"
    assert _TINY_PNG not in log_text, f"Image bytes leaked in log: {log_text}"

    # Test 2: Missing prompt should return 400 and log field=prompt
    caplog.clear()
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
        },
    )
    assert resp.status_code == 400, resp.text
    assert "prompt" in resp.json()["message"].lower()
    _assert_caplog_contains_field_reason(caplog, "prompt", "prompt is required")

    # Verify no sensitive content leaked in logs
    log_text = caplog.text
    assert secret_prompt not in log_text, f"Prompt text leaked in log: {log_text}"

    # Test 3: Invalid finish value should return 400 and log field=finish
    caplog.clear()
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "test prompt",
            "ref_images": [_png_url()],
            "face_profiles": _faces(),
            "finish": "invalid_finish",
        },
    )
    assert resp.status_code == 400, resp.text
    assert "finish" in resp.json()["message"].lower() or "invalid" in resp.json()["message"].lower()
    _assert_caplog_contains_field_reason(caplog, "finish", "finish must be")

    # Verify no sensitive content leaked in logs
    log_text = caplog.text
    # The validation error reason should not contain the secret value
    assert "invalid_finish" not in log_text, f"Invalid value leaked in log: {log_text}"

    # Test 4: Missing face_profiles should return 400 and log field=face_profiles
    caplog.clear()
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "test prompt",
            "ref_images": [_png_url()],
        },
    )
    assert resp.status_code == 400, resp.text
    _assert_caplog_contains_field_reason(caplog, "face_profiles", "Both saved face profiles")

    # Verify no sensitive content leaked in logs
    log_text = caplog.text
    assert secret_prompt not in log_text, f"Prompt text leaked in log: {log_text}"

    # Test 5: Invalid image bytes should return 400 and log field=ref_images
    caplog.clear()
    resp = client.post(
        "/api/videos/jobs",
        json={
            "mode": "reference",
            "prompt": "test prompt",
            "ref_images": ["not-valid-base64"],
            "face_profiles": _faces(),
        },
    )
    assert resp.status_code == 400, resp.text
    _assert_caplog_contains_field_reason(caplog, "ref_images", "base64")

    # Verify no sensitive content leaked in logs
    log_text = caplog.text
    assert secret_prompt not in log_text, f"Prompt text leaked in log: {log_text}"
    assert secret_image not in log_text, f"Image bytes leaked in log: {log_text}"


def test_video_validation_400_keyframes_insufficient_images_logs_field_keyframes(client, monkeypatch, caplog):
    """Keyframes mode with fewer than two images must log field=keyframes.

    The error message is "keyframes mode needs at least two photos." and the
    expected field extraction is "keyframes" (word-boundary match, not "mode").
    """
    caplog.set_level(logging.INFO)
    _BackendPatcher(monkeypatch, 200, {"status": "SUCCESS"})
    monkeypatch.setattr(gateway_main, "_schedule_video_job", lambda job_id: None)

    resp = client.post(
        "/api/videos/suggest-prompt",
        json={
            "mode": "keyframes",
            "images": [_png_url()],
        },
    )
    assert resp.status_code == 400, resp.text
    assert "keyframes mode needs at least two photos" in resp.json()["message"]
    _assert_caplog_contains_field_reason(
        caplog, "keyframes", "keyframes mode needs at least two photos"
    )
