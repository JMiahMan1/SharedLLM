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
async def test_face_profile_groups_only_describe_the_first_spouse_photo():
    """Extra face-profile photos do not add vision calls that push prompt ideas past the timeout."""
    def handler(idx: int, payload: dict[str, Any]):
        if idx < 3:
            return 200, {"choices": [{"message": {"content": f"Description {idx + 1}"}}]}
        if idx == 3:
            return 200, _faces_payload(["spouse1", "spouse2"])
        return 200, {"choices": [{"message": {"content": json.dumps({
            "prompt": "The wife and husband share a warm evening at home.",
            "suggested_duration": 4,
            "directions": [{"label": "Warm evening", "prompt": "The wife and husband at home."}],
            "audio_prompt": "",
        })}}]}

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        face_profiles=[[_TINY_PNG, _TINY_PNG, _TINY_PNG], [_TINY_PNG, _TINY_PNG]],
    )
    assert res["status"] == "SUCCESS"
    # 1 chosen photo + 1 face photo per spouse + 1 synthesis call.
    assert len(client.calls) == 5  # 3 model calls, the cast lookup, then the synthesis call
    assert client.calls[3]["url"].endswith("/vision/faces")
    stitch_user = client.calls[4]["json"]["messages"][1]["content"]
    assert "Face reference (spouse 1, photo 1)" in stitch_user
    assert "Face reference (spouse 2, photo 1)" in stitch_user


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
    catalog = [{"name": "kiss_addon", "label": "Kissing", "about": "Gentle kissing.", "video": True}]
    monkeypatch.setattr(gw, "_load_video_loras", AsyncMock(return_value=catalog))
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
            "lora": ["kiss_addon"],
            "lora_details": [{"name": "kiss_addon", "label": "Kissing", "strength": 0.7}],
            "warnings": ["Inactive cue skipped."],
        }
    )
    monkeypatch.setattr(video_prompt, "suggest_video_prompt", stub)

    client = TestClient(gw.app)
    png_b64 = "data:image/png;base64," + base64.b64encode(_TINY_PNG).decode("ascii")
    face_profiles = [[png_b64], [png_b64]]

    # Keyframes mode with only 1 photo is rejected cleanly.
    bad = client.post(
        "/api/videos/suggest-prompt",
        json={"mode": "keyframes", "images": [png_b64], "face_profiles": face_profiles},
    )
    assert bad.status_code == 400

    # Both saved face profiles are mandatory for suggestions too.
    missing_faces = client.post(
        "/api/videos/suggest-prompt",
        json={"mode": "keyframes", "images": [png_b64, png_b64]},
    )
    assert missing_faces.status_code == 400
    assert "face_profiles" in missing_faces.json()["message"]

    ok = client.post(
        "/api/videos/suggest-prompt",
        json={
            "mode": "keyframes",
            "images": [png_b64, png_b64],
            "face_profiles": face_profiles,
            "current_prompt": "keep it warm",
            "romance_level": 3,
        },
    )
    assert ok.status_code == 200
    body = ok.json()
    assert body["prompt"] == "Smooth continuous walk through the garden."
    assert body["suggested_duration"] == 3
    assert len(body["directions"]) == 1
    assert body["lora"] == ["kiss_addon"]
    assert body["lora_details"][0]["label"] == "Kissing"
    assert body["warnings"] == ["Inactive cue skipped."]
    assert stub.await_args.kwargs.get("romance_level") == 3
    assert stub.await_args.kwargs.get("finish") == "standard"
    assert stub.await_args.kwargs.get("available_loras") == catalog
    sent_faces = stub.await_args.kwargs.get("face_profiles")
    assert len(sent_faces) == 2 and all(group for group in sent_faces)
    for invalid in (0, 7, "3", True):
        answer = client.post(
            "/api/videos/suggest-prompt",
            json={
                "mode": "keyframes",
                "images": [png_b64, png_b64],
                "face_profiles": face_profiles,
                "romance_level": invalid,
            },
        )
        assert answer.status_code == 400
        assert answer.json()["message"] == "romance_level must be an integer from 1 to 6"
    assert stub.call_count == 1


@pytest.mark.asyncio
async def test_suggest_video_prompt_uses_live_catalog_for_lora_and_finish():
    catalog = [
        {"name": "kiss_addon", "label": "Kissing", "about": "Gentle couple kissing and embrace motion.", "video": True, "strength": 0.7},
        {"name": "motion_addon", "label": "Smoother motion", "about": "Smoother natural hand and arm movement.", "video": True, "strength": 0.6},
    ]

    def handler(idx: int, payload: dict[str, Any]):
        if idx == 0:
            return 200, {"choices": [{"message": {"content": "A married couple sharing a gentle kiss."}}]}
        return 200, {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "prompt": "The married couple share a gentle kiss.",
                        "suggested_duration": 4,
                        "directions": [{"label": "Natural", "prompt": "The couple share a gentle kiss."}],
                        "audio_prompt": "",
                        "lora": ["kiss_addon"],
                    })
                }
            }]
        }

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        current_prompt="a gentle kiss",
        finish="tender",
        available_loras=catalog,
    )
    assert res["status"] == "SUCCESS"
    assert res["lora"] == ["kiss_addon"]
    stitch_user = client.calls[-1]["json"]["messages"][1]["content"]
    assert "Finish setting: tender" in stitch_user
    assert "- kiss_addon: Kissing" in stitch_user
    assert "choose zero to three" in stitch_user


@pytest.mark.asyncio
async def test_suggest_video_prompt_falls_back_to_metadata_when_llm_invents_lora():
    catalog = [
        {"name": "kiss_addon", "label": "Kissing", "about": "Gentle couple kissing and embrace motion.", "video": True, "strength": 0.7},
    ]

    def handler(idx: int, payload: dict[str, Any]):
        if idx == 0:
            return 200, {"choices": [{"message": {"content": "A married couple sharing a gentle kiss."}}]}
        return 200, {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "prompt": "The married couple share a gentle kiss.",
                        "suggested_duration": 4,
                        "directions": [{"label": "Natural", "prompt": "The couple share a gentle kiss."}],
                        "audio_prompt": "",
                        "lora": ["invented_name"],
                    })
                }
            }]
        }

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        current_prompt="a gentle kiss",
        finish="tender",
        available_loras=catalog,
    )
    assert res["lora"] == ["kiss_addon"]
    assert res["lora_details"][0]["name"] == "kiss_addon"
    assert any("invented_name" in warning for warning in res["warnings"])


@pytest.mark.asyncio
async def test_user_direction_is_treated_as_the_scene_story_to_recreate():
    """The written direction is passed as the scene/moment to recreate, not as camera motion."""
    def handler(idx: int, payload: dict[str, Any]):
        if idx < 2:
            return 200, {"choices": [{"message": {"content": f"Description {idx + 1}"}}]}
        return 200, {"choices": [{"message": {"content": json.dumps({
            "prompt": "The recreated evening unfolds gently in the warm kitchen light.",
            "suggested_duration": 4,
            "directions": [{"label": "Calm evening", "prompt": "A calm retelling of that kitchen evening."}],
            "audio_prompt": "",
        })}}]}

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG, _TINY_PNG],
        current_prompt="The evening we danced in the kitchen while dinner cooked",
    )

    assert res["status"] == "SUCCESS"
    system_msg = client.calls[2]["json"]["messages"][0]["content"]
    user_msg = client.calls[2]["json"]["messages"][1]["content"]
    # The synthesis framing treats the words as the scene or moment to recreate.
    assert "scene or moment they want to recreate" in system_msg
    assert "scene or moment they want to recreate" in user_msg
    assert "The evening we danced in the kitchen while dinner cooked" in user_msg
    # People and places stay grounded in the photos (identity and place details preserved).
    assert "identities" in system_msg
    assert "place" in system_msg


@pytest.mark.asyncio
async def test_romance_level_guides_the_prompt_writer():
    """A chosen romance level adds clear guidance to the prompt writer's system prompt."""
    def handler(idx: int, payload: dict[str, Any]):
        if idx < 1:
            return 200, {"choices": [{"message": {"content": "Description 1"}}]}
        return 200, {"choices": [{"message": {"content": json.dumps({
            "prompt": "A warm evening together on the sofa.",
            "suggested_duration": 4,
            "directions": [{"label": "Warm", "prompt": "A warm evening together on the sofa."}],
            "audio_prompt": "",
        })}}]}

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        output_format="video",
        with_audio=False,
        romance_level=3,
    )

    assert res["status"] == "SUCCESS"
    system_msg = client.calls[1]["json"]["messages"][0]["content"]
    user_msg = client.calls[1]["json"]["messages"][1]["content"]
    assert "Romance level: 3 (Warm moment)" in user_msg
    assert "Romance level guidance (3, Warm moment)" in system_msg
    assert video_prompt.ROMANCE_LEVELS[3] in system_msg
    assert "Generic scene rules for every romance level" in system_msg
    assert "Keep clothing and appearance consistent" in system_msg
    assert "short declarative sentences" in system_msg
    assert "three direction presets within the chosen romance level" in system_msg
    assert video_prompt.normalize_romance_level("unknown") == 1
    assert video_prompt.normalize_romance_level("") == 1
    assert video_prompt.normalize_romance_level(9) == 1
    assert video_prompt.normalize_romance_level(True) == 1


@pytest.mark.asyncio
async def test_long_multi_photo_prompt_is_not_cut_mid_sentence():
    """A 5-photo scene prompt longer than the old 700-char budget comes back whole."""
    sentences = [
        "The couple stands together on the warm sand as the evening tide slips in around their feet.",
        "She laughs and leans into his shoulder while the last sunlight gilds the water behind them.",
        "He lifts the lantern they carried on their first trip and its glow mixes with the dusk.",
        "Gentle wind moves her hair and the loose ribbon on the picnic basket beside them.",
        "They stay close and unhurried as the sky turns from gold to soft lavender above the bay.",
        "Footprints trail behind them along the waterline, filling slowly with the incoming tide.",
        "A pair of gulls settles nearby, and the beach feels quiet and entirely their own.",
        "The scene holds on the two of them as the first evening stars begin to appear.",
        "Their shadows stretch long across the sand, close together from years of shared walks.",
        "The clip ends with them still there, warm and easy, as the lantern glows steadily.",
    ]
    long_prompt = " ".join(sentences)
    assert len(long_prompt) > 700  # guards the fixture: it must exceed the old budget
    long_direction = long_prompt + " They walk slowly along the water's edge as the light fades."
    stitch_json = {
        "prompt": long_prompt,
        "suggested_duration": 6,
        "directions": [
            {"label": "Evening walk", "prompt": long_direction},
            {"label": "Quiet moment", "prompt": "A quiet close embrace as the waves settle."},
            {"label": "Warm glow", "prompt": "The lantern light warms their faces in the dusk."},
        ],
        "audio_prompt": "",
    }

    def handler(idx: int, payload: dict[str, Any]):
        if idx < 5:
            return 200, {"choices": [{"message": {"content": f"Description {idx + 1}"}}]}
        return 200, {"choices": [{"message": {"content": json.dumps(stitch_json)}}]}

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG] * 5,
        current_prompt="Recreate the evening we walked the beach with the lantern",
    )

    assert res["status"] == "SUCCESS"
    # The whole multi-sentence scene prompt survives: no cut at 700, no mid-sentence trim.
    assert res["prompt"] == long_prompt
    assert len(res["prompt"]) > 700
    assert res["prompt"].endswith(".")
    # The synthesis call carries a token budget that fits the longer reply.
    assert client.calls[5]["json"]["max_tokens"] == video_prompt._PROMPT_MAX_TOKENS
    assert client.calls[5]["json"]["max_tokens"] > 700
    # The long direction preset is returned cleanly as well.
    assert res["directions"][0]["prompt"] == long_direction


def test_clean_text_trims_at_sentence_or_word_boundary():
    """Long synthesis text is trimmed cleanly, never mid-word or mid-sentence."""
    # Ordinary text passes through untouched (only whitespace is collapsed).
    assert video_prompt._clean_text("  A  calm  evening.  ", 100) == "A calm evening."

    # Multi-sentence text keeps whole sentences that fit the budget.
    multi = "First sentence ends here. Second sentence keeps going well past the budget. Third one follows."
    assert video_prompt._clean_text(multi, 40) == "First sentence ends here."

    # A single long sentence with no break cuts at a word edge, never inside a word.
    no_break = " ".join(["sunlit"] * 300)
    trimmed = video_prompt._clean_text(no_break, 100)
    assert len(trimmed) <= 100
    assert trimmed.endswith("sunlit")


def test_build_composition_prompt_contains_couple_guard_and_image_roles():
    composition = video_prompt.build_composition_prompt("share a gentle kiss", 1, 2)
    assert "share a gentle kiss" in composition
    assert "<image1> is the main people/scene reference photo." in composition
    assert "<image2> is the authoritative face reference photo of the wife" in composition
    assert "<image3> is the authoritative face reference photo of the husband" in composition
    assert "opposite-sex married couple" in composition
    assert "Never depict two women kissing." in composition
    assert "Never depict two men kissing." in composition
    assert "Never depict a same-sex couple" in composition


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


@pytest.mark.asyncio
async def test_prompt_suggestion_knows_the_married_couple_and_never_adds_anyone_else():
    """The prompt suggestion knows the photos are one wife and one husband and excludes anyone else."""
    def handler(idx: int, payload: dict[str, Any]):
        if idx < 3:
            return 200, {"choices": [{"message": {"content": f"Description {idx + 1}"}}]}
        if idx == 3:
            return 200, _faces_payload(["spouse1", "spouse2"])
        return 200, {"choices": [{"message": {"content": json.dumps({
            "prompt": "The wife and husband share a quiet moment in the kitchen.",
            "suggested_duration": 4,
            "directions": [{"label": "Quiet moment", "prompt": "The wife and husband in the kitchen."}],
            "audio_prompt": "",
        })}}]}

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        face_profiles=[[_TINY_PNG], [_TINY_PNG]],
    )
    assert res["status"] == "SUCCESS"
    assert len(client.calls) == 5  # 3 model calls, the cast lookup, then the synthesis call
    assert client.calls[3]["url"].endswith("/vision/faces")
    describe_system = client.calls[0]["json"]["messages"][0]["content"]
    describe_user = client.calls[0]["json"]["messages"][1]["content"][0]["text"]
    stitch_system = client.calls[4]["json"]["messages"][0]["content"]
    stitch_user = client.calls[4]["json"]["messages"][1]["content"]
    assert "one married couple" in describe_system
    assert "the wife" in describe_system and "the husband" in describe_system
    assert "Never invent or describe any other people" in describe_system
    assert "never describe a same-sex couple" in describe_system
    assert "identify only the wife, the husband, or both" in describe_user
    assert "never describe a same-sex couple" in describe_user
    assert "the woman is the wife and the man is the husband" in stitch_system
    assert "Never include, add, or keep any other person" in stitch_system
    assert "one woman and one man" in stitch_system
    assert "never write same-sex kissing" in stitch_system
    assert "3-5 sentences" in stitch_system
    assert "one married couple" in stitch_user
    assert "Use only the wife and husband" in stitch_user
    assert "never include or invent any other person" in stitch_user
    assert "All affection and kissing is only between the wife and husband" in stitch_user
    assert "never write same-sex kissing" in stitch_user
    assert "one group per spouse" in stitch_user
    for text in (describe_system, describe_user, stitch_system, stitch_user):
        assert "multiple photos" in text
        assert "same person, the wife" in text
        assert "same person, the husband" in text


def test_prompt_overrides_can_be_loaded_from_a_local_file(tmp_path):
    """A server-local JSON file can supply the detailed prompt without committing it."""
    path = tmp_path / "beloved-video-prompt.local.json"
    path.write_text(
        json.dumps(
            {
                "describe_system": "Local describe prompt",
                "stitch_system": "Local stitch prompt",
                "romance_level_names": {str(i): f"Level {i}" for i in range(1, 7)},
                "romance_levels": {str(i): f"Guidance {i}" for i in range(1, 7)},
            }
        ),
        encoding="utf-8",
    )
    overrides = video_prompt._read_prompt_overrides(str(path))
    assert overrides["describe_system"] == "Local describe prompt"
    assert overrides["stitch_system"] == "Local stitch prompt"
    assert overrides["romance_level_names"][6] == "Level 6"
    assert overrides["romance_levels"][4] == "Guidance 4"


def test_prompt_overrides_ignore_missing_or_broken_files(tmp_path):
    """Missing or invalid local overrides leave the generic committed prompts in place."""
    assert video_prompt._read_prompt_overrides(str(tmp_path / "missing.json")) == {}
    broken = tmp_path / "broken.json"
    broken.write_text("not json", encoding="utf-8")
    assert video_prompt._read_prompt_overrides(str(broken)) == {}


@pytest.mark.asyncio
async def test_local_stitch_override_still_gets_dynamic_live_addon_contract(monkeypatch):
    """Server-local prompt overrides keep their wording but always receive metadata add-on rules."""
    monkeypatch.setattr(video_prompt, "_STITCH_SYSTEM", "Server-local custom stitch prompt.")
    catalog = [
        {
            "name": "kiss_addon",
            "label": "Kissing",
            "about": "Gentle couple kissing and embrace motion.",
            "video": True,
            "strength": 0.7,
            "words": "soft kiss cue",
        },
    ]

    def handler(idx: int, payload: dict[str, Any]):
        if idx < 3:
            return 200, {"choices": [{"message": {"content": "A married couple sharing a gentle kiss."}}]}
        return 200, {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "prompt": "The married couple share a gentle kiss.",
                        "suggested_duration": 4,
                        "directions": [{"label": "Natural", "prompt": "The couple share a gentle kiss."}],
                        "audio_prompt": "",
                    })
                }
            }]
        }

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        current_prompt="a gentle kiss",
        finish="tender",
        face_profiles=[[_TINY_PNG], [_TINY_PNG]],
        available_loras=catalog,
    )
    assert res["status"] == "SUCCESS"
    assert res["lora"] == ["kiss_addon"]
    assert res["lora_details"][0]["label"] == "Kissing"
    assert res["lora_details"][0]["words"] == "soft kiss cue"
    system_msg = client.calls[-1]["json"]["messages"][0]["content"]
    assert "Server-local custom stitch prompt." in system_msg
    assert "Video add-on contract" in system_msg
    assert "lora" in system_msg
    assert "kiss_addon" in system_msg
    assert "default strength 0.7" in system_msg
    assert 'trigger phrase "soft kiss cue"' in system_msg
    assert "Never sanitize, censor, tone down, or omit" in system_msg


@pytest.mark.asyncio
async def test_suggest_video_prompt_warns_and_falls_back_for_unavailable_or_excess_addons():
    catalog = [
        {"name": "kiss_addon", "label": "Kissing", "about": "Gentle kissing.", "video": True, "strength": 0.7},
        {"name": "motion_addon", "label": "Smoothed motion", "about": "Natural motion.", "video": True, "strength": 0.6},
        {"name": "pose_addon", "label": "Form and pose", "about": "Full-body pose.", "video": True, "strength": 0.8},
        {"name": "face_addon", "label": "Face consistency", "about": "Face identity.", "video": True, "strength": 0.8},
    ]

    def handler(idx: int, payload: dict[str, Any]):
        if idx == 0:
            return 200, {"choices": [{"message": {"content": "A couple."}}]}
        return 200, {
            "choices": [{
                "message": {
                    "content": json.dumps({
                        "prompt": "A couple shares a gentle kiss.",
                        "suggested_duration": 4,
                        "directions": [{"label": "Natural", "prompt": "Gentle kiss."}],
                        "audio_prompt": "",
                        "lora": ["kiss_addon", "motion_addon", "pose_addon", "face_addon", "gone_addon"],
                    })
                }
            }]
        }

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        current_prompt="a gentle kiss",
        available_loras=catalog,
    )
    assert res["lora"] == ["kiss_addon", "motion_addon", "pose_addon"]
    assert len(res["lora_details"]) == 3
    joined = " ".join(res["warnings"])
    assert "gone_addon" in joined
    assert "Only 3 add-ons" in joined


def _faces_payload(names: list[str]) -> dict[str, Any]:
    return {"faces": [{"name": name, "score": 0.83} for name in names]}


@pytest.mark.asyncio
async def test_matched_spouse_names_reports_the_found_spouses():
    client = _FakeClient(lambda idx, payload: (200, _faces_payload(["spouse1"])))
    names = await video_prompt._matched_spouse_names(
        client,  # type: ignore[arg-type]
        "http://127.0.0.1:11434",
        _TINY_PNG,
        [[_TINY_PNG], [_TINY_PNG]],
    )
    assert names == {"spouse1"}
    assert client.calls[0]["url"].endswith("/vision/faces")
    assert client.calls[0]["json"]["references"][0]["name"] == "spouse1"


@pytest.mark.asyncio
async def test_matched_spouse_names_fails_open_on_errors():
    def boom(idx: int, payload: dict[str, Any]):
        raise RuntimeError("vision endpoint down")

    for handler in (
        lambda idx, payload: (503, {}),
        lambda idx, payload: (200, {"faces": []}),
        boom,
    ):
        client = _FakeClient(handler)
        names = await video_prompt._matched_spouse_names(
            client,  # type: ignore[arg-type]
            "http://127.0.0.1:11434",
            _TINY_PNG,
            [[_TINY_PNG], [_TINY_PNG]],
        )
        assert names == {"spouse1", "spouse2"}


@pytest.mark.asyncio
async def test_matched_spouse_names_needs_two_groups():
    client = _FakeClient(lambda idx, payload: (200, _faces_payload(["spouse1"])))
    names = await video_prompt._matched_spouse_names(
        client,  # type: ignore[arg-type]
        "http://127.0.0.1:11434",
        _TINY_PNG,
        [[_TINY_PNG]],
    )
    assert names == {"spouse1", "spouse2"}
    assert client.calls == []


@pytest.mark.asyncio
async def test_suggest_video_prompt_auto_detects_a_solo_scene():
    """One matched spouse in the opening photo shapes the scene for that person alone."""
    stitch_json = {
        "prompt": "She lingers by the window in the quiet evening light.",
        "suggested_duration": 4,
        "directions": [{"label": "Warm & quiet", "prompt": "A quiet private evening, just her."}],
        "audio_prompt": "",
    }

    def handler(idx: int, payload: dict[str, Any]):
        if idx < 3:
            return 200, {"choices": [{"message": {"content": f"Scene description {idx + 1}"}}]}
        if idx == 3:
            return 200, _faces_payload(["spouse1"])
        return 200, {"choices": [{"message": {"content": json.dumps(stitch_json)}}]}

    client = _FakeClient(handler)
    res = await video_prompt.suggest_video_prompt(
        client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        face_profiles=[[_TINY_PNG], [_TINY_PNG]],
    )
    assert len(client.calls) == 5
    assert client.calls[3]["url"].endswith("/vision/faces")
    assert res["scene_cast"] == "solo"
    synth_user = client.calls[4]["json"]["messages"][1]["content"]
    assert "only the first saved spouse" in synth_user


@pytest.mark.asyncio
async def test_suggest_video_prompt_explicit_cast_skips_the_lookup():
    stitch_json = {
        "prompt": "The couple share a slow dance in the kitchen.",
        "suggested_duration": 4,
        "directions": [{"label": "Warm", "prompt": "The couple in the kitchen."}],
        "audio_prompt": "",
    }

    def handler(idx: int, payload: dict[str, Any]):
        if idx < 3:
            return 200, {"choices": [{"message": {"content": f"Scene description {idx + 1}"}}]}
        return 200, {"choices": [{"message": {"content": json.dumps(stitch_json)}}]}

    solo_client = _FakeClient(handler)
    solo = await video_prompt.suggest_video_prompt(
        solo_client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        face_profiles=[[_TINY_PNG], [_TINY_PNG]],
        scene_cast="solo2",
    )
    assert len(solo_client.calls) == 4  # no portrait lookup when the cast is explicit
    assert solo["scene_cast"] == "solo2"
    assert "only the second saved spouse" in solo_client.calls[3]["json"]["messages"][1]["content"]

    couple_client = _FakeClient(handler)
    couple = await video_prompt.suggest_video_prompt(
        couple_client,  # type: ignore[arg-type]
        base_url="http://127.0.0.1:11434",
        assistant_model="assistant-llm",
        vision_model="qwen3.5-vl:9b",
        mode="reference",
        images=[_TINY_PNG],
        face_profiles=[[_TINY_PNG], [_TINY_PNG]],
        scene_cast="couple",
    )
    assert len(couple_client.calls) == 4
    assert couple["scene_cast"] == "couple"
    assert "only the first saved spouse" not in couple_client.calls[3]["json"]["messages"][1]["content"]


def test_identify_cast_route_reports_found_names(monkeypatch):
    """POST /api/videos/identify-cast forwards to the portrait-vision endpoint in memory only."""
    from fastapi.testclient import TestClient

    from services.gateway import main as gw

    monkeypatch.setattr(gw, "_sd_request_authorized", AsyncMock(return_value=True))
    monkeypatch.setattr(gw, "sd_proxy_base_url", AsyncMock(return_value="http://127.0.0.1:11434"))

    class _FakeHttp:
        def __init__(self, handler):
            self._handler = handler

        def post(self, url, *, json=None, timeout=None):
            status, body = self._handler(json)
            return _FakeResp(status, body)

    monkeypatch.setattr(
        gw,
        "get_http_client",
        lambda: _FakeHttp(lambda payload: (200, _faces_payload(["spouse2", "spouse1"]))),
    )

    client = TestClient(gw.app)
    png_b64 = "data:image/png;base64," + base64.b64encode(_TINY_PNG).decode("ascii")
    profiles = [[png_b64], [png_b64]]

    res = client.post("/api/videos/identify-cast", json={"image": png_b64, "face_profiles": profiles})
    assert res.status_code == 200
    body = res.json()
    assert body["names"] == ["spouse1", "spouse2"]
    assert body["cast"] == "couple"
    assert body["found"][0]["name"] == "spouse2"

    solo = client.post("/api/videos/identify-cast", json={"image": png_b64, "face_profiles": profiles})
    assert solo.status_code == 200

    bad_image = client.post("/api/videos/identify-cast", json={"face_profiles": profiles})
    assert bad_image.status_code == 400

    missing = client.post("/api/videos/identify-cast", json={"image": png_b64})
    assert missing.status_code == 400
    assert "face_profiles" in missing.json()["message"]

    one_group = client.post("/api/videos/identify-cast", json={"image": png_b64, "face_profiles": [png_b64]})
    assert one_group.status_code == 400
    assert "Both saved face profiles are required" in one_group.json()["message"]


def test_identify_cast_route_reports_proxy_outage(monkeypatch):
    from fastapi.testclient import TestClient

    from services.gateway import main as gw

    monkeypatch.setattr(gw, "_sd_request_authorized", AsyncMock(return_value=True))
    monkeypatch.setattr(gw, "sd_proxy_base_url", AsyncMock(return_value="http://127.0.0.1:11434"))

    class _DeadHttp:
        def post(self, url, *, json=None, timeout=None):
            raise RuntimeError("connection refused")

    monkeypatch.setattr(gw, "get_http_client", lambda: _DeadHttp())

    client = TestClient(gw.app)
    png_b64 = "data:image/png;base64," + base64.b64encode(_TINY_PNG).decode("ascii")
    res = client.post("/api/videos/identify-cast", json={"image": png_b64, "face_profiles": [[png_b64], [png_b64]]})
    assert res.status_code == 502
    assert res.json()["message"] == "Portrait lookup unavailable."
