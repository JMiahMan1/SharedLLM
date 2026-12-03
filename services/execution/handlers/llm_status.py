"""Read-only handler: live Alpaca runtime + persisted Identity model assignments."""
from __future__ import annotations

import os
import logging
from typing import Any

from services.common.http import get_client
from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET

log = logging.getLogger("execution.llm_status")

# Explicit allowlist of safe model assignment fields (no secrets ever).
ASSIGNED_MODEL_KEYS = [
    "active_llm_provider",
    "assistant_model",
    "coding_model",
    "librarian_model",
    "default_model",
    "vision_ocr_model",
    "embedding_model",
    "image_edit_model",
    "family_drawing_edit_model",
    "telemetry_model",
    "guardian_monitor_model",
    "trainer_model",
    "cloud_fallback_model",
    "stt_model",
    "rerank_model",
]


async def _fetch_identity_settings() -> tuple[dict[str, Any], str | None]:
    """Fetch Identity /api/settings; return (settings_map, error)."""
    settings_map: dict[str, Any] = {}
    try:
        async with get_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC_URL}/api/settings",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=5.0,
            )
            if resp.status != 200:
                return settings_map, f"Identity settings HTTP {resp.status}"
            data = await resp.json()
            # data is typically a list of {key, value, ...}
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and item.get("key"):
                        settings_map[str(item["key"])] = item.get("value")
            elif isinstance(data, dict):
                # Some APIs return a dict
                for k, v in data.items():
                    settings_map[str(k)] = v
            return settings_map, None
    except Exception as e:
        return settings_map, f"Identity settings fetch failed: {e}"


def _extract_assigned_models(settings_map: dict[str, Any]) -> dict[str, Any]:
    """Return only allowlisted keys; fill missing with None."""
    out: dict[str, Any] = {}
    for k in ASSIGNED_MODEL_KEYS:
        v = settings_map.get(k)
        # Treat empty string as None for cleanliness
        if v == "":
            v = None
        out[k] = v
    # Fallbacks from env vars if not present in settings
    if out.get("default_model") in (None, ""):
        env_dm = os.getenv("DEFAULT_MODEL")
        if env_dm:
            out["default_model"] = env_dm
    if out.get("assistant_model") in (None, ""):
        env_am = os.getenv("ASSISTANT_MODEL")
        if env_am:
            out["assistant_model"] = env_am
    if out.get("coding_model") in (None, ""):
        env_cm = os.getenv("CODING_MODEL")
        if env_cm:
            out["coding_model"] = env_cm
    if out.get("librarian_model") in (None, ""):
        env_lm = os.getenv("LIBRARIAN_MODEL")
        if env_lm:
            out["librarian_model"] = env_lm
    return out


def _resolve_alpaca_url(settings_map: dict[str, Any]) -> tuple[str | None, bool]:
    """Return (base_url_or_none, configured)."""
    # Prefer settings keys
    for key in ("llm_local_url", "ollama_url"):
        v = settings_map.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip().rstrip("/"), True
    # Env fallback
    env_url = os.getenv("OLLAMA_URL")
    if isinstance(env_url, str) and env_url.strip():
        return env_url.strip().rstrip("/"), True
    return None, False


def _round2(x: Any) -> float | None:
    try:
        if x is None:
            return None
        return round(float(x), 2)
    except Exception:
        return None


async def handle_llm_runtime_status(req: Any) -> dict[str, Any]:
    """Main handler for LlmRuntimeStatusQuery."""
    include_available = bool(getattr(req, "include_available", False))

    settings_map, settings_err = await _fetch_identity_settings()
    assigned_models = _extract_assigned_models(settings_map)

    alpaca_base, alpaca_configured = _resolve_alpaca_url(settings_map)
    result: dict[str, Any] = {
        "assigned_models": assigned_models,
        "alpaca_url_configured": alpaca_configured,
        "alpaca_url": alpaca_base if alpaca_configured else None,
        "alpaca_reachable": False,
        "loaded_models": [],
        "available_models": None,
        "summary": "",
    }
    if settings_err:
        result["identity_settings_error"] = settings_err

    if not alpaca_configured or not alpaca_base:
        result["summary"] = (
            f"Assigned: assistant={assigned_models.get('assistant_model')}, "
            f"coding={assigned_models.get('coding_model')}, "
            f"librarian={assigned_models.get('librarian_model')}. "
            "Alpaca/Ollama URL not configured."
        )
        return {"status": "SUCCESS", "message": "LLM runtime status (no Alpaca URL configured)", "service": "llm_status", "detail": result}

    # Query /admin/runtime
    alpaca_error_parts: list[str] = []
    try:
        async with get_client() as client:
            # admin/runtime
            try:
                r = await client.get(f"{alpaca_base}/admin/runtime", timeout=5.0)
                if r.status == 200:
                    data = await r.json()
                    raw_loaded = data.get("loaded_models") if isinstance(data, dict) else None
                    loaded_list = []
                    if isinstance(raw_loaded, list):
                        for item in raw_loaded:
                            if not isinstance(item, dict):
                                continue
                            name = item.get("name") or item.get("model") or item.get("backend_model")
                            # Try to extract fields defensively
                            engine = item.get("engine")
                            ar = item.get("active_requests")
                            qr = item.get("queued_requests")
                            size_gib = item.get("size_gib")
                            if size_gib is None and item.get("size_gb") is not None:
                                size_gib = item.get("size_gb")
                            if size_gib is None and item.get("size") is not None:
                                # sometimes bytes
                                try:
                                    size_gib = float(item.get("size")) / (1024 ** 3)
                                except Exception:
                                    size_gib = None
                            ctx_size = item.get("ctx_size") or item.get("context_length") or item.get("n_ctx")
                            parallel = item.get("parallel")
                            spec_type = item.get("spec_type")
                            spec_draft_n_max = item.get("spec_draft_n_max")
                            total_requests_processed = item.get("total_requests_processed")
                            loaded_list.append({
                                "name": name,
                                "engine": engine,
                                "active_requests": ar if ar is not None else 0,
                                "queued_requests": qr if qr is not None else 0,
                                "size_gib": _round2(size_gib),
                                "ctx_size": ctx_size,
                                "parallel": parallel,
                                "spec_type": spec_type,
                                "spec_draft_n_max": spec_draft_n_max,
                                "total_requests_processed": total_requests_processed,
                            })
                    result["loaded_models"] = loaded_list
                    result["alpaca_reachable"] = True
                else:
                    alpaca_error_parts.append(f"/admin/runtime HTTP {r.status}")
            except Exception as e:
                alpaca_error_parts.append(f"/admin/runtime error: {e}")

            # Optional: /api/tags
            if include_available:
                try:
                    r2 = await client.get(f"{alpaca_base}/api/tags", timeout=5.0)
                    if r2.status == 200:
                        tdata = await r2.json()
                        models = tdata.get("models") if isinstance(tdata, dict) else None
                        avail = []
                        if isinstance(models, list):
                            for m in models:
                                if not isinstance(m, dict):
                                    continue
                                mname = m.get("name")
                                meng = m.get("engine")  # rarely present in ollama tags, but try
                                msize = m.get("size")
                                size_gib = None
                                if msize is not None:
                                    try:
                                        size_gib = float(msize) / (1024 ** 3)
                                    except Exception:
                                        size_gib = None
                                avail.append({
                                    "name": mname,
                                    "engine": meng,
                                    "size_gib": _round2(size_gib),
                                })
                        result["available_models"] = avail
                    else:
                        alpaca_error_parts.append(f"/api/tags HTTP {r2.status}")
                except Exception as e:
                    alpaca_error_parts.append(f"/api/tags error: {e}")
    except Exception as e:
        alpaca_error_parts.append(str(e))

    if alpaca_error_parts:
        result["alpaca_reachable"] = False
        result["alpaca_error"] = "; ".join(alpaca_error_parts)

    # Build summary
    loaded_names = [lm.get("name") for lm in result.get("loaded_models", []) if lm.get("name")]
    loaded_str = ", ".join(loaded_names) if loaded_names else "none"
    result["summary"] = (
        f"Assigned: assistant={assigned_models.get('assistant_model')}, "
        f"coding={assigned_models.get('coding_model')}, "
        f"librarian={assigned_models.get('librarian_model')} | "
        f"Loaded on Alpaca: {loaded_str}"
    )

    return {"status": "SUCCESS", "message": "LLM runtime status", "service": "llm_status", "detail": result}