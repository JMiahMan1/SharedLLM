"""Keep private studio media assets inside the Beloved video feature.

The Alpaca proxy owns the installed models and LoRAs. SharedLLM exposes only
the Beloved video studio, so the generic image and agent image paths must not
accept the Beloved-only studio assets. Alpaca Studio itself talks to the proxy
directly and is not affected by this guard.
"""
from __future__ import annotations

import json
from typing import Any

BELOVED_ONLY_MODELS = frozenset({
    "ltx-2.5-studio-kova-int8",
    "ltx-2.5-studio-vivid-int8",
})
BELOVED_ONLY_LORAS = frozenset({
    "studio_i2v_motion",
    "her_form_ltx",
    "swift_motion_ltx",
    "sulphur_kissing",
    "private_detail_v1",
    "studio_face_swap_ltx",
    "studio_face_motion_ltx",
    "studio_form_pose_ltx",
    "studio_finish_fullbody_ltx",
    "studio_finish_detail_ltx",
})


def _asset_name(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    name = value.strip().replace("\\", "/").rsplit("/", 1)[-1].strip()
    if name.lower().endswith(".safetensors"):
        name = name[: -len(".safetensors")]
    return name.strip().lower()


def is_beloved_only_model(value: Any) -> bool:
    return _asset_name(value) in BELOVED_ONLY_MODELS


def _lora_names(value: Any) -> set[str]:
    names: set[str] = set()
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return names
        try:
            parsed = json.loads(text)
        except (TypeError, ValueError):
            parsed = None
        if isinstance(parsed, (list, dict)):
            return _lora_names(parsed)
        for part in text.split(","):
            name = _asset_name(part)
            if name:
                names.add(name)
    elif isinstance(value, dict):
        name = value.get("name") or value.get("file") or value.get("path")
        if name:
            names.add(_asset_name(name))
    elif isinstance(value, (list, tuple, set)):
        for item in value:
            names.update(_lora_names(item))
    return names


def is_beloved_only_lora(value: Any) -> bool:
    return bool(_lora_names(value) & BELOVED_ONLY_LORAS)


def forbidden_reason(model: Any = None, lora: Any = None) -> str:
    """Why a generic SharedLLM image request is refused, or an empty string."""
    if is_beloved_only_model(model):
        return "That model is reserved for Beloved."
    if is_beloved_only_lora(lora):
        return "That add-on is reserved for Beloved."
    return ""


def filter_models_response(payload: Any) -> Any:
    """Hide Beloved-only models from SharedLLM's generic picture model list."""
    def kept(entry: Any) -> bool:
        if isinstance(entry, dict):
            return all(not is_beloved_only_model(entry.get(key)) for key in ("id", "name", "model"))
        return not is_beloved_only_model(entry)

    if isinstance(payload, list):
        return [entry for entry in payload if kept(entry)]
    if isinstance(payload, dict):
        result = dict(payload)
        for key in ("models", "data"):
            if isinstance(result.get(key), list):
                result[key] = [entry for entry in result[key] if kept(entry)]
        return result
    return payload
