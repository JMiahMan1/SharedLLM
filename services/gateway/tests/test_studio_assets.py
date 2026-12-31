"""Protected Studio media assets are loaded from live metadata, not a name list."""
from __future__ import annotations

import pytest

from services.gateway import studio_assets, tool_registry
from services.gateway.studio import media


@pytest.fixture(autouse=True)
def _protected_loras():
    studio_assets.set_beloved_only_loras(["video_only_lora", "beloved_only_lora", "private_studio_lora"])
    yield
    studio_assets.set_beloved_only_loras([])


def test_beloved_only_models_and_dynamic_loras_are_recognized_in_common_shapes():
    assert studio_assets.is_beloved_only_model("ltx-2.5-studio-kova-int8")
    assert studio_assets.is_beloved_only_model("models/ltx-2.5-studio-vivid-int8.safetensors")
    assert not studio_assets.is_beloved_only_model("ltx-2.5-22b-distilled--q4_k_m")

    assert studio_assets.is_beloved_only_lora("video_only_lora")
    assert studio_assets.is_beloved_only_lora("/router-models/companions/lora/Beloved_Only_Lora.safetensors")
    assert studio_assets.is_beloved_only_lora('[{"name": "video_only_lora", "strength": 0.8}]')
    assert studio_assets.is_beloved_only_lora("beloved_only_lora, generic_addon")
    assert not studio_assets.is_beloved_only_lora("generic_addon, some_other_addon")

    for name in ("video_only_lora", "beloved_only_lora", "private_studio_lora"):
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


def test_catalog_metadata_marks_video_and_beloved_only_addons_protected():
    names = studio_assets.beloved_only_loras_from_catalog(
        {
            "loras": [
                {"name": "video_only_lora", "video": True, "beloved_only": False},
                {"name": "beloved_only_lora", "video": False, "beloved_only": True},
                {"name": "generic_addon", "video": False, "beloved_only": False},
            ]
        }
    )
    assert names == frozenset({"video_only_lora", "beloved_only_lora"})
    with pytest.raises(ValueError):
        studio_assets.beloved_only_loras_from_catalog({"unexpected": []})


@pytest.mark.asyncio
async def test_refresh_loads_protected_names_from_proxy_catalog():
    class _Resp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def json(self, content_type=None):
            return {
                "loras": [
                    {"name": "video_only_lora", "video": True},
                    {"name": "beloved_only_lora", "beloved_only": True},
                    {"name": "generic_addon", "video": False, "beloved_only": False},
                ]
            }

    class _Client:
        def get(self, url, timeout=None):
            assert url == "http://127.0.0.1:11434/v1/images/loras"
            return _Resp()

    studio_assets.set_beloved_only_loras([])
    names = await studio_assets.refresh_beloved_only_loras(
        _Client(),  # type: ignore[arg-type]
        "http://127.0.0.1:11434",
        force=True,
    )
    assert names == frozenset({"video_only_lora", "beloved_only_lora"})
    assert studio_assets.is_beloved_only_lora("video_only_lora")
    assert not studio_assets.is_beloved_only_lora("generic_addon")


def test_forbidden_reason_keeps_generic_media_allowed():
    assert studio_assets.forbidden_reason(model="ltx-2.5-studio-kova-int8") == (
        "That model is reserved for Beloved."
    )
    assert studio_assets.forbidden_reason(lora="video_only_lora") == (
        "That add-on is reserved for Beloved."
    )
    assert studio_assets.forbidden_reason(model="ltx-2.5-22b-distilled--q4_k_m", lora="generic_addon") == ""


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
    for name in ("video_only_lora", "beloved_only_lora", "private_studio_lora"):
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

    for name in ("video_only_lora", "beloved_only_lora", "private_studio_lora"):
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
