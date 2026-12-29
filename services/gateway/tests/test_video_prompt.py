"""Tests for the VL -> LLM video prompt generator (/api/videos/suggest-prompt)."""

from __future__ import annotations

import base64
import json
from typing import Any
from unittest.mock import AsyncMock

import pytest

from services.gateway import video_prompt

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


class _FakeResp:
    def __init__(self, status: int, payload: dict[str, Any]):
        self.status = status
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self, content_type=None):
        return self._payload


class _FakeClient:
    def __init__(self, handler):
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def post(self, url, *, json=None, timeout=None):
        self.calls.append({"url": url, "json": json})
        status, body = self._handler(len(self.calls) - 1, json)
        return _FakeResp(status, body)


@pytest.mark.asyncio
async def test_suggest_video_prompt_describes_each_photo_and_stitches_scene():
    """VL pass describes 3 ordered keyframes, then LLM synthesizes prompt, timing, and 3 directions."""
    stitch_json = {
        "prompt": "Smooth sunlit transition from the bright kitchen into twilight and cozy evening lights.",
        "suggested_duration": 5,
        "directions": [
            {"label": "Natural & subtle", "prompt": "Gentle natural daylight fading softly into warm evening glow."},
            {"label": "Warm & cinematic", "prompt": "Slow cinematic push-in as golden sunset turns to starry night."},
            {"label": "Time-lapse shift", "prompt": "Crisp realistic time-lapse from afternoon sun to cozy night lighting."},
        ],
        "audio_prompt": "Soft evening ambience",
    }

    def handler(idx: int, payload: dict[str, Any]):
        if idx < 3:
            return 200, {"choices": [{"message": {"content": f"Scene description {idx + 1}"}}]}
        return 200, {"choices": [{"message": {"content": json.dumps(stitch_json)}}]}

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="Qwen4-35B-A3B-GSQ-RCO-Q4_K_S",
        vision_model="qwen3.5-vl:9b",
        mode="keyframes",
        images=[_TINY_PNG, _TINY_PNG, _TINY_PNG],
        current_prompt="make it cozy",
        output_format="video",
        with_audio=True,
    )

    assert len(client.calls) == 4
    assert res["status"] == "SUCCESS"
    assert res["prompt"] == stitch_json["prompt"]
    assert res["suggested_duration"] == 5
    assert "2 transitions" in res["duration_reason"]
    assert len(res["directions"]) == 3
    assert res["audio_prompt"] == "Soft evening ambience"
    assert res["photo_descriptions"] == ["Scene description 1", "Scene description 2", "Scene description 3"]
    # Synthesis call received all 3 descriptions plus the user's draft direction.
    synth_user = client.calls[3]["json"]["messages"][1]["content"]
    assert "Scene description 1" in synth_user
    assert "Scene description 3" in synth_user
    assert "make it cozy" in synth_user


@pytest.mark.asyncio
async def test_describe_photo_falls_back_to_vision_ocr_model_when_assistant_rejects_images():
    """If assistant_model rejects image_url input, vision_ocr_model handles the photo description."""
    def handler(idx: int, payload: dict[str, Any]):
        model = payload["model"]
        if model == "text-only-llm" and isinstance(payload["messages"][1]["content"], list):
            return 400, {"error": "vision not supported"}
        if model == "qwen3.5-vl:9b":
            return 200, {"choices": [{"message": {"content": "A smiling couple standing by a mountain lake."}}]}
        return 200, {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "prompt": "Gentle breeze moves their hair as they smile naturally by the mountain lake.",
                        "suggested_duration": 4,
                        "directions": [{"label": "Natural & subtle", "prompt": "Gentle breeze and warm smile."}],
                        "audio_prompt": "",
                    })
                }
            }]
        }

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="text-only-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
    )

    assert res["status"] == "SUCCESS"
    assert res["photo_descriptions"] == ["A smiling couple standing by a mountain lake."]
    assert res["suggested_duration"] == 4
    assert [c["json"]["model"] for c in client.calls] == ["text-only-llm", "qwen3.5-vl:9b", "text-only-llm"]


def test_suggest_prompt_route_validates_and_returns_result(monkeypatch):
    """POST /api/videos/suggest-prompt requires valid images and returns the synthesized prompt."""
    from fastapi.testclient import TestClient

    from services.gateway import main as gw

    monkeypatch.setattr(gw, "_sd_request_authorized", AsyncMock(return_value=True))
    monkeypatch.setattr(gw, "sd_proxy_base_url", AsyncMock(return_value="http://127.0.0.1:11434"))
    monkeypatch.setattr(
        gw,
        "get_llm_settings",
        AsyncMock(return_value={"assistant_model": "Qwen4-35B-A3B-GSQ-RCO-Q4_K_S", "vision_ocr_model": "qwen3.5-vl:9b"}),
    )
    stub = AsyncMock(
        return_value={
            "status": "SUCCESS",
            "prompt": "Smooth continuous walk through the garden.",
            "suggested_duration": 3,
            "duration_reason": "Matched 3s across 1 transition (~3.0s each)",
            "directions": [{"label": "Natural & subtle", "prompt": "Smooth continuous walk through the garden."}],
            "audio_prompt": "",
            "photo_descriptions": ["Photo A", "Photo B"],
        }
    )
    monkeypatch.setattr(video_prompt, "suggest_video_prompt", stub)

    client = TestClient(gw.app)
    png_b64 = "data:image/png;base64," + base64.b64encode(_TINY_PNG).decode("ascii")

    # Keyframes mode with only 1 photo is rejected cleanly.
    bad = client.post("/api/videos/suggest-prompt", json={"mode": "keyframes", "images": [png_b64]})
    assert bad.status_code == 400

    ok = client.post(
        "/api/videos/suggest-prompt",
        json={"mode": "keyframes", "images": [png_b64, png_b64], "current_prompt": "keep it warm"},
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["prompt"] == "Smooth continuous walk through the garden."
    assert body["suggested_duration"] == 3
    assert len(body["directions"]) == 1


@pytest.mark.asyncio
async def test_multi_photo_reference_mode_instructs_combining_people_and_places():
    """2+ photos in reference mode tell the LLM to combine separate people/places/things into one scene."""
    def handler(idx: int, payload: dict[str, Any]):
        if idx < 3:
            labels = ["Woman in red jacket", "Bearded man in green shirt", "Bright modern kitchen"]
            return 200, {"choices": [{"message": {"content": labels[idx]}}]}
        return 200, {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "prompt": "The couple embraces warmly in the bright modern kitchen.",
                        "suggested_duration": 4,
                        "directions": [{"label": "Warm embrace", "prompt": "Warm embrace in the kitchen."}],
                        "audio_prompt": "",
                    })
                }
            }]
        }

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="Qwen4-35B-A3B-GSQ-RCO-Q4_K_S",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG, _TINY_PNG, _TINY_PNG],
    )
    assert res["status"] == "SUCCESS"
    synth_user = client.calls[3]["json"]["messages"][1]["content"]
    assert "combine into ONE living memory scene" in synth_user
