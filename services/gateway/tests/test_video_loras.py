"""Video add-ons are discovered and chosen from live metadata, never hardcoded names."""
from __future__ import annotations

import pytest

from services.gateway import video_loras

_CATALOG = [
    {
        "name": "soft_motion_addon",
        "label": "Smoother human motion",
        "about": "Smoother full-body motion and natural hand and arm movement.",
        "models": ["ltx"],
        "strength": 0.6,
        "video": True,
        "beloved_only": False,
    },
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
        "name": "pose_addon",
        "label": "Form and pose",
        "about": "Full-body form and pose motion.",
        "models": ["ltx"],
        "strength": 0.8,
        "video": True,
        "beloved_only": True,
    },
    {
        "name": "finish_addon",
        "label": "Finish detail",
        "about": "Close-up finishing motion.",
        "models": ["ltx"],
        "strength": 0.7,
        "video": True,
        "beloved_only": True,
    },
    {
        "name": "face_addon",
        "label": "Face swap",
        "about": "Face consistency and identity transfer.",
        "models": ["ltx"],
        "strength": 0.8,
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
    {
        "name": "wrong_model_addon",
        "label": "Smooth motion",
        "about": "Smooth movement.",
        "video": True,
        "fits": False,
    },
]


def test_normalize_catalog_keeps_usable_video_metadata_and_drops_non_video_or_unfit():
    catalog = video_loras.normalize_lora_catalog({"loras": _CATALOG})
    names = [entry["name"] for entry in catalog]
    assert "soft_motion_addon" in names
    assert "kiss_addon" in names
    assert "still_addon" not in names
    assert "wrong_model_addon" not in names
    assert catalog[0]["strength"] == 0.6
    assert catalog[0]["video"] is True


def test_choose_video_loras_matches_live_metadata_to_prompt_and_finish():
    catalog = video_loras.normalize_lora_catalog({"loras": _CATALOG})
    assert video_loras.choose_video_loras(catalog, "a gentle kiss", finish="tender") == ["kiss_addon"]
    assert video_loras.choose_video_loras(catalog, "a close-up finishing detail", finish="standard") == ["finish_addon"]
    assert video_loras.choose_video_loras(catalog, "smooth hand movement", finish="smooth") == ["soft_motion_addon"]
    assert video_loras.choose_video_loras(catalog, "hold their pose", finish="standard") == ["pose_addon"]
    assert video_loras.choose_video_loras(catalog, "keep their faces consistent", finish="standard", with_faces=True) == ["face_addon"]
    assert video_loras.choose_video_loras(catalog, "a quiet landscape", finish="standard") == []


def test_validate_selected_loras_accepts_only_exact_catalog_names():
    catalog = video_loras.normalize_lora_catalog({"loras": _CATALOG})
    assert video_loras.validate_selected_loras(["kiss_addon", "invented_name"], catalog) == ["kiss_addon"]
    assert video_loras.validate_selected_loras("KISS_ADDON, face_addon", catalog) == ["kiss_addon", "face_addon"]
    assert video_loras.validate_selected_loras([{"name": "soft_motion_addon"}], catalog) == ["soft_motion_addon"]
    assert video_loras.validate_selected_loras([], catalog) == []
    assert video_loras.validate_selected_loras("not-a-real-addon", catalog) == []


def test_format_catalog_for_prompt_uses_live_labels_and_descriptions():
    catalog = video_loras.normalize_lora_catalog({"loras": _CATALOG})
    text = video_loras.format_catalog_for_prompt(catalog)
    assert "- kiss_addon: Kissing - Gentle couple kissing and embrace motion." in text
    assert "still_addon" not in text
    assert "wrong_model_addon" not in text


@pytest.mark.asyncio
async def test_fetch_video_lora_catalog_reads_current_model_and_catalog():
    class _Resp:
        status = 200

        def __init__(self, payload):
            self._payload = payload

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def json(self, content_type=None):
            return self._payload

    class _Client:
        def __init__(self):
            self.urls = []

        def get(self, url, timeout=None):
            self.urls.append(url)
            if url.endswith("/v1/videos/models"):
                return _Resp({"model": {"name": "ltx-test-model"}})
            return _Resp({"loras": _CATALOG})

    client = _Client()
    catalog = await video_loras.fetch_video_lora_catalog(client, "http://127.0.0.1:9999")  # type: ignore[arg-type]
    assert [entry["name"] for entry in catalog] == [
        "soft_motion_addon",
        "kiss_addon",
        "pose_addon",
        "finish_addon",
        "face_addon",
    ]
    assert client.urls == [
        "http://127.0.0.1:9999/v1/videos/models",
        "http://127.0.0.1:9999/v1/images/loras?model=ltx-test-model",
    ]


def test_current_model_prefers_selectable_video_model_over_runtime_hash():
    payload = {
        "model": {"name": "sha256-abc123"},
        "data": [
            {"id": "ltx-2.5-22b-distilled--q4_k_m"},
            {"id": "ltx-2.5-studio-kova-int8"},
        ],
    }
    assert video_loras._current_model_from_payload(payload) == "ltx-2.5-22b-distilled--q4_k_m"


@pytest.mark.asyncio
async def test_fetch_catalog_failure_returns_empty_instead_of_raising():
    class _Broken:
        def get(self, url, timeout=None):
            raise RuntimeError("proxy unavailable")

    assert await video_loras.fetch_video_lora_catalog(_Broken(), "http://127.0.0.1:9999") == []  # type: ignore[arg-type]


def test_format_catalog_includes_strength_and_trigger_phrase_from_live_metadata():
    catalog = video_loras.normalize_lora_catalog({"loras": [
        {
            "name": "cue_addon",
            "label": "Cue example",
            "about": "Example live metadata.",
            "video": True,
            "strength": 0.75,
            "words": "soft cue phrase",
            "with": ["companion_addon"],
            "change": "Pose change",
        },
    ]})
    assert catalog[0]["words"] == "soft cue phrase"
    assert catalog[0]["with"] == ["companion_addon"]
    assert catalog[0]["change"] == "Pose change"
    text = video_loras.format_catalog_for_prompt(catalog)
    assert "- cue_addon: Cue example - Example live metadata." in text
    assert "[default strength 0.75; trigger phrase \"soft cue phrase\"]" in text


def test_choose_video_loras_prioritizes_explicit_natural_language_request():
    catalog = video_loras.normalize_lora_catalog({"loras": _CATALOG})
    assert video_loras.choose_video_loras(catalog, "use the kiss addon in this clip") == ["kiss_addon"]
    assert video_loras.choose_video_loras(catalog, "please use Form and Pose for this scene") == ["pose_addon"]
    assert video_loras.choose_video_loras(catalog, "use swipe_addon", finish="standard") == []


def test_validate_lora_selection_reports_unavailable_and_caps_at_three():
    catalog = video_loras.normalize_lora_catalog({"loras": _CATALOG})
    result = video_loras.validate_lora_selection(
        ["kiss_addon", "invented_name", "pose_addon", "finish_addon", "face_addon"],
        catalog,
    )
    assert result["names"] == ["kiss_addon", "pose_addon", "finish_addon"]
    assert result["items"] == ["kiss_addon", "pose_addon", "finish_addon"]
    assert [detail["name"] for detail in result["details"]] == ["kiss_addon", "pose_addon", "finish_addon"]
    joined = " ".join(result["warnings"])
    assert "invented_name" in joined
    assert "Only 3 add-ons" in joined
    assert "face_addon" in joined


def test_validate_lora_selection_preserves_explicit_strength_and_metadata_details():
    catalog = video_loras.normalize_lora_catalog({"loras": _CATALOG})
    result = video_loras.validate_lora_selection([{"name": "kiss_addon", "strength": 0.95}], catalog)
    assert result["names"] == ["kiss_addon"]
    assert result["items"] == [{"name": "kiss_addon", "strength": 0.95}]
    assert result["details"][0] == {
        "name": "kiss_addon",
        "label": "Kissing",
        "about": "Gentle couple kissing and embrace motion.",
        "strength": 0.7,
        "words": "",
    }


def test_video_quality_normalization_defaults_high_and_validates():
    assert video_loras.normalize_video_quality(None) == "high"
    assert video_loras.normalize_video_quality("draft") == "draft"
    assert video_loras.normalize_video_quality("HIGH") == "high"
    assert video_loras.normalize_video_quality("ultra") == "high"
    with pytest.raises(ValueError, match="quality must be"):
        video_loras.normalize_video_quality("ultra", strict=True)
