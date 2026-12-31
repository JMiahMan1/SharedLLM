"""Keep private studio media assets inside the Beloved video feature.

The Alpaca proxy owns the installed models and LoRAs and their metadata. SharedLLM
loads the protected LoRA names from that live catalog (any video add-on or one
marked ``beloved_only``) instead of keeping a list in code. SharedLLM exposes
the generic image and agent image paths, so those paths must not accept the
protected studio assets. Alpaca Studio itself talks to the proxy directly and is
not affected by this guard.
"""
from __future__ import annotations

import json
import logging
import time
from typing import Any

import aiohttp

log = logging.getLogger("gateway.studio_assets")

BELOVED_ONLY_MODELS = frozenset({
    "ltx-2.5-studio-kova-int8",
    "ltx-2.5-studio-vivid-int8",
})

_BELOVED_ONLY_LORAS: frozenset[str] = frozenset()
_BELOVED_ONLY_LORAS_AT = 0.0
_BELOVED_ONLY_LORAS_TTL = 30.0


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


def _catalog_entries(payload: Any) -> list[dict[str, Any]] | None:
    if isinstance(payload, list):
        return [entry for entry in payload if isinstance(entry, dict)]
    if isinstance(payload, dict):
        for key in ("loras", "data", "models"):
            value = payload.get(key)
            if isinstance(value, list):
                return [entry for entry in value if isinstance(entry, dict)]
    return None


def beloved_only_loras_from_catalog(payload: Any) -> frozenset[str]:
    """Names protected from SharedLLM's generic paths, from live proxy metadata."""
    entries = _catalog_entries(payload)
    if entries is None:
        raise ValueError("LoRA catalog must be a list or an object with a loras list.")
    protected: set[str] = set()
    for entry in entries:
        if not (bool(entry.get("beloved_only")) or bool(entry.get("video"))):
            continue
        name = _asset_name(entry.get("name") or entry.get("file") or entry.get("path") or "")
        if name:
            protected.add(name)
    return frozenset(protected)


def set_beloved_only_loras(values: Any) -> frozenset[str]:
    """Set the cached protected set directly (used by tests and catalog refresh)."""
    global _BELOVED_ONLY_LORAS, _BELOVED_ONLY_LORAS_AT
    if isinstance(values, (str, dict)):
        raw = [values]
    else:
        raw = list(values or [])
    names = frozenset(name for name in (_asset_name(item) for item in raw) if name)
    _BELOVED_ONLY_LORAS = names
    _BELOVED_ONLY_LORAS_AT = time.monotonic()
    return names


def forbidden_lora_names() -> frozenset[str]:
    return _BELOVED_ONLY_LORAS


async def _get_json(client: aiohttp.ClientSession, url: str) -> Any:
    request = client.get(url, timeout=aiohttp.ClientTimeout(total=5.0))
    if hasattr(request, "__aenter__"):
        async with request as resp:
            if getattr(resp, "status", 0) != 200:
                raise RuntimeError(f"catalog answered HTTP {getattr(resp, 'status', 0)}")
            try:
                return await resp.json(content_type=None)
            except TypeError:
                return await resp.json()
    resp = await request
    if getattr(resp, "status", 0) != 200:
        raise RuntimeError(f"catalog answered HTTP {getattr(resp, 'status', 0)}")
    try:
        return await resp.json(content_type=None)
    except TypeError:
        return await resp.json()


async def refresh_beloved_only_loras(
    client: aiohttp.ClientSession,
    base_url: str,
    *,
    force: bool = False,
    ttl: float = _BELOVED_ONLY_LORAS_TTL,
) -> frozenset[str]:
    """Refresh the protected LoRA set from the proxy catalog, keeping failures harmless."""
    global _BELOVED_ONLY_LORAS, _BELOVED_ONLY_LORAS_AT
    now = time.monotonic()
    if not force and _BELOVED_ONLY_LORAS_AT and now - _BELOVED_ONLY_LORAS_AT < ttl:
        return _BELOVED_ONLY_LORAS
    base = str(base_url or "").rstrip("/")
    if not base:
        return _BELOVED_ONLY_LORAS
    try:
        payload = await _get_json(client, f"{base}/v1/images/loras")
        names = beloved_only_loras_from_catalog(payload)
    except Exception as exc:
        log.warning("[studio_assets] LoRA catalog refresh failed: %s", exc.__class__.__name__)
        _BELOVED_ONLY_LORAS_AT = now
        return _BELOVED_ONLY_LORAS
    _BELOVED_ONLY_LORAS = names
    _BELOVED_ONLY_LORAS_AT = now
    return names


def is_beloved_only_lora(value: Any) -> bool:
    return bool(_lora_names(value) & _BELOVED_ONLY_LORAS)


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
