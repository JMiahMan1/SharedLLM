"""Beloved-only Studio media assets are kept out of SharedLLM's generic image tools."""
from __future__ import annotations

import pytest

from services.gateway import studio_assets, tool_registry
from services.gateway.studio import media


def test_beloved_only_models_and_loras_are_recognized_in_common_shapes():
    assert studio_assets.is_beloved_only_model("ltx-2.5-studio-kova-int8")
    assert studio_assets.is_beloved_only_model("models/ltx-2.5-studio-vivid-int8.safetensors")
    assert not studio_assets.is_beloved_only_model("ltx-2.5-22b-distilled--q4_k_m")

    assert studio_assets.is_beloved_only_lora("studio_i2v_motion")
    assert studio_assets.is_beloved_only_lora("/router-models/companions/lora/Her_Form_LTX.safetensors")
    assert studio_assets.is_beloved_only_lora('[{"name": "studio_i2v_motion", "strength": 0.8}]')
    assert studio_assets.is_beloved_only_lora("swift_motion_ltx, add_detail")
    assert not studio_assets.is_beloved_only_lora("add_detail, better_human_motion_ltx")

    for name in (
        "studio_face_swap_ltx",
        "studio_face_motion_ltx",
        "studio_form_pose_ltx",
        "studio_finish_fullbody_ltx",
        "studio_finish_detail_ltx",
    ):
        assert studio_assets.is_beloved_only_lora(name)
        assert studio_assets.is_beloved_only_lora(
            f"/router-models/companions/lora/{name}.safetensors"
        )
        assert studio_assets.is_beloved_only_lora(
            f'[{{"name": "{name}", "strength": 0.8}}]'
        )
        assert studio_assets.forbidden_reason(lora=name) == (
            "That add-on is reserved for Beloved."
        )


def test_forbidden_reason_keeps_generic_media_allowed():
    assert studio_assets.forbidden_reason(model="ltx-2.5-studio-kova-int8") == (
        "That model is reserved for Beloved."
    )
    assert studio_assets.forbidden_reason(lora="studio_i2v_motion") == (
        "That add-on is reserved for Beloved."
    )
    assert studio_assets.forbidden_reason(model="ltx-2.5-22b-distilled--q4_k_m", lora="add_detail") == ""


def test_filter_models_response_hides_restricted_assets_and_preserves_the_rest():
    filtered = studio_assets.filter_models_response(
        {
            "object": "list",
            "data": [
                {"id": "ltx-2.5-studio-kova-int8"},
                {"id": "qwen-image-edit-rapid-aio:q4_k"},
                {"id": "ltx-2.5-studio-vivid-int8"},
            ],
            "extra": "kept",
        }
    )
    assert [entry["id"] for entry in filtered["data"]] == ["qwen-image-edit-rapid-aio:q4_k"]
    assert filtered["extra"] == "kept"

    models = studio_assets.filter_models_response(
        {"models": ["ltx-2.5-studio-kova-int8", "ltx-2.5-22b-distilled--q4_k_m"]}
    )
    assert models["models"] == ["ltx-2.5-22b-distilled--q4_k_m"]


def test_image_tools_refuse_restricted_studio_assets():
    with pytest.raises(ValueError, match="reserved for Beloved"):
        tool_registry.resolve_tool_call(
            tool_registry.TOOL_IMAGE_GENERATE,
            {"prompt": "a cat", "model": "ltx-2.5-studio-kova-int8"},
        )
    with pytest.raises(ValueError, match="reserved for Beloved"):
        tool_registry.resolve_tool_call(
            tool_registry.TOOL_IMAGE_EDIT,
            {"prompt": "brighten", "image": "abc", "model": "ltx-2.5-studio-vivid-int8"},
        )
    for name in (
        "studio_face_swap_ltx",
        "studio_face_motion_ltx",
        "studio_form_pose_ltx",
        "studio_finish_fullbody_ltx",
        "studio_finish_detail_ltx",
    ):
        with pytest.raises(ValueError, match="reserved for Beloved"):
            tool_registry.resolve_tool_call(
                tool_registry.TOOL_IMAGE_GENERATE,
                {"prompt": "a cat", "lora": name},
            )
        with pytest.raises(ValueError, match="reserved for Beloved"):
            tool_registry.resolve_tool_call(
                tool_registry.TOOL_IMAGE_EDIT,
                {"prompt": "brighten", "image": "abc", "lora": name},
            )


def test_image_edit_payload_refuses_restricted_studio_assets():
    from services.gateway import main

    payload, error = main._image_edit_payload(
        {"image": "data:image/png;base64,AA==", "prompt": "brighten", "model": "ltx-2.5-studio-vivid-int8"}
    )
    assert payload is None
    assert error == "That model is reserved for Beloved."

    for name in (
        "studio_face_swap_ltx",
        "studio_face_motion_ltx",
        "studio_form_pose_ltx",
        "studio_finish_fullbody_ltx",
        "studio_finish_detail_ltx",
    ):
        payload, error = main._image_edit_payload(
            {"image": "data:image/png;base64,AA==", "prompt": "brighten", "lora": name}
        )
        assert payload is None
        assert error == "That add-on is reserved for Beloved."


@pytest.mark.asyncio
async def test_studio_media_generate_image_refuses_restricted_model_before_proxy():
    with pytest.raises(media.MediaError, match="reserved for Beloved"):
        await media.generate_image(
            "workspace-1",
            "a quiet lake at sunrise",
            model="ltx-2.5-studio-vivid-int8",
            user="sam",
        )
