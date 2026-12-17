"""Live Alpaca, Curator, and SharedLLM service hub summary for Workspaces.

Aggregates a fast, bounded snapshot of:
- Alpaca local inference engine (loaded model, available chat models, GPU/VRAM)
- Alpaca Curator (health, privacy/Zero-Secret Auth-Broker readiness, recent jobs)
- SharedLLM household & engineering services (HomeHub, Bible, Studio, ESPHome,
  Notes/Nextcloud, Calibre, RAG/Trainer, Control Plane, Media/Health/Garden)

Every external probe is bounded and isolated: an offline service degrades to
``status="offline"`` and never blocks the Workspace UI.
"""
from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

import aiohttp

from services.gateway.trainer import alpaca as trainer_alpaca

log = logging.getLogger(__name__)

_PROBE_TIMEOUT_S = 2.5


async def _probe_http(url: str, *, headers: dict[str, str] | None = None) -> tuple[bool, Any]:
    if not url:
        return False, None
    try:
        timeout = aiohttp.ClientTimeout(total=_PROBE_TIMEOUT_S)
        async with aiohttp.ClientSession(timeout=timeout) as session, session.get(url, headers=headers or {}) as resp:
            if resp.status >= 400:
                return False, {"http_status": resp.status}
            try:
                return True, await resp.json()
            except Exception:
                return True, {"ok": True}
    except Exception:
        return False, None


async def _alpaca_snapshot(settings: dict[str, Any]) -> dict[str, Any]:
    base = trainer_alpaca.proxy_base(settings)
    if not base:
        return {
            "status": "unconfigured",
            "proxy_url": "",
            "loaded_models": [],
            "models": [],
            "gpu": None,
        }
    hw_task = trainer_alpaca.probe(settings)
    models_task = _probe_http(f"{base}/admin/models")
    hw, (models_ok, models_body) = await asyncio.gather(hw_task, models_task, return_exceptions=True)

    hw_dict = hw if isinstance(hw, dict) else {}
    gpu = hw_dict.get("gpu") if isinstance(hw_dict.get("gpu"), dict) else None
    if gpu is None:
        sys_info = hw_dict.get("system") if isinstance(hw_dict.get("system"), dict) else {}
        gpus = sys_info.get("gpus") if isinstance(sys_info.get("gpus"), list) else []
        if gpus and isinstance(gpus[0], dict):
            g0 = gpus[0]
            gpu = {
                "name": g0.get("name"),
                "vram_used_mb": g0.get("vram_used_mb") or g0.get("used_mb"),
                "vram_total_mb": g0.get("vram_total_mb") or g0.get("total_mb"),
            }
        elif hw_dict.get("total_vram_mb"):
            total = hw_dict.get("total_vram_mb")
            free = hw_dict.get("free_vram_mb")
            gpu = {
                "name": sys_info.get("hostname") or "GPU",
                "vram_total_mb": total,
                "vram_used_mb": (total - free) if isinstance(total, (int, float)) and isinstance(free, (int, float)) else None,
            }

    raw_loaded = hw_dict.get("loaded_models") if isinstance(hw_dict.get("loaded_models"), list) else []
    loaded: list[str] = []
    for item in raw_loaded:
        if isinstance(item, str) and item.strip():
            loaded.append(item.strip())
        elif isinstance(item, dict):
            name = str(item.get("model") or item.get("name") or item.get("backend_model") or "").strip()
            if name:
                loaded.append(name)
    loaded_norm = {m.lower().split("--")[0] for m in loaded} | {m.lower() for m in loaded}

    raw_models: list[Any] = []
    if not isinstance(models_ok, Exception) and models_ok and isinstance(models_body, dict):
        raw_models = models_body.get("models") or models_body.get("data") or []
    elif isinstance(hw_dict.get("models"), list):
        raw_models = hw_dict["models"]

    chat_models: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_models:
        if isinstance(item, str):
            mid = item.strip()
            meta: dict[str, Any] = {}
        elif isinstance(item, dict):
            mid = str(item.get("name") or item.get("id") or item.get("model") or "").strip()
            meta = item
        else:
            continue
        if not mid or mid in seen:
            continue
        low = mid.lower()
        # Skip image/embedding-only models from the Workspace Chat model picker.
        if any(tok in low for tok in ("image", "flux", "sdxl", "embed", "rerank", "whisper", "tts", "piper")):
            continue
        seen.add(mid)
        chat_models.append({
            "id": mid,
            "loaded": bool(meta.get("loaded") or mid.lower() in loaded_norm or mid.lower().split("--")[0] in loaded_norm),
            "context": meta.get("ctx_size") or meta.get("context_length") or meta.get("context"),
            "size_gb": meta.get("size_gb"),
        })

    online = bool(hw_dict.get("reachable") or hw_dict.get("status") == "ok" or chat_models or loaded)
    return {
        "status": "online" if online else "offline",
        "proxy_url": base,
        "loaded_models": loaded[:6],
        "models": chat_models[:24],
        "gpu": gpu,
    }


async def _curator_snapshot(
    workspace: dict[str, Any],
    *,
    is_admin: bool,
) -> dict[str, Any]:
    privacy = str(workspace.get("privacy") or "private").lower()
    sync_mode = str(workspace.get("sync_mode") or "").lower()
    worktree = workspace.get("curator_worktree") or workspace.get("id")
    enabled_for_workspace = privacy == "dev" and sync_mode != "nextcloud"
    curator_url = os.environ.get("CURATOR_URL", "").strip().rstrip("/")
    curator_token = os.environ.get("CURATOR_TOKEN", "").strip()

    base_info: dict[str, Any] = {
        "status": "unconfigured" if not curator_url else "unknown",
        "configured": bool(curator_url),
        "privacy": privacy,
        "enabled_for_workspace": enabled_for_workspace,
        "auth_broker_ready": enabled_for_workspace,
        "worktree": worktree,
        "jobs": [],
        "workspace_jobs": [],
    }
    if not curator_url:
        return base_info

    headers = {"Authorization": f"Bearer {curator_token}"} if curator_token else {}
    health_ok, _ = await _probe_http(f"{curator_url}/health")
    base_info["status"] = "online" if health_ok else "offline"
    if not health_ok or not is_admin:
        return base_info

    jobs_ok, jobs_body = await _probe_http(f"{curator_url}/api/jobs", headers=headers)
    if jobs_ok and isinstance(jobs_body, dict):
        raw_jobs = jobs_body.get("jobs") or []
        compact: list[dict[str, Any]] = []
        ws_jobs: list[dict[str, Any]] = []
        wt_suffix = f"/{worktree}" if worktree else ""
        for j in raw_jobs[:15]:
            if not isinstance(j, dict):
                continue
            entry = {
                "id": j.get("id"),
                "state": j.get("state"),
                "kind": j.get("kind"),
                "model": j.get("model"),
                "worktree": j.get("worktree"),
                "updated_at": j.get("updated_at"),
                "summary": j.get("summary"),
            }
            compact.append(entry)
            if wt_suffix and str(j.get("worktree") or "").endswith(wt_suffix):
                ws_jobs.append(entry)
        base_info["jobs"] = compact[:8]
        base_info["workspace_jobs"] = ws_jobs[:6]
    return base_info


async def _sharedllm_services_snapshot(workspace: dict[str, Any]) -> list[dict[str, Any]]:
    homehub_url = os.environ.get("HOMEHUB_URL", "http://homehub:8123").rstrip("/")
    bible_url = os.environ.get("BIBLE_SVC_URL", "http://bible:8010").rstrip("/")
    control_url = os.environ.get("CONTROL_PLANE_URL", "http://control_plane:8008").rstrip("/")
    rag_url = os.environ.get("RAG_SVC_URL", "http://rag:8002").rstrip("/")

    probes = await asyncio.gather(
        _probe_http(f"{homehub_url}/health"),
        _probe_http(f"{bible_url}/health"),
        _probe_http(f"{control_url}/health"),
        _probe_http(f"{rag_url}/health"),
        return_exceptions=True,
    )

    def _ok(idx: int) -> str:
        res = probes[idx]
        if isinstance(res, tuple) and res[0]:
            return "online"
        return "standby"

    sync_mode = str(workspace.get("sync_mode") or "local_git_authoritative")
    return [
        {
            "id": "homehub",
            "name": "HomeHub & Echo Satellites",
            "category": "home",
            "status": _ok(0),
            "description": "Devices, sensors, automations, and Echo voice satellites",
            "default_mode": "single_task",
            "prompt": "Check HomeHub device status, active automations, and Echo satellites for ",
            "route": "/devices",
        },
        {
            "id": "esphome",
            "name": "ESPHome Studio",
            "category": "hardware",
            "status": _ok(0),
            "description": "Validate YAML configs, inspect logs, and OTA flash devices",
            "default_mode": "single_task",
            "prompt": "Validate the ESPHome YAML configuration in this workspace and list any warnings.",
            "action": "open_tools",
        },
        {
            "id": "bible",
            "name": "Bible & Sermons",
            "category": "knowledge",
            "status": _ok(1),
            "description": "Scripture lookup, lexicons, study notes, and sermon outlines (100% local)",
            "default_mode": "librarian",
            "prompt": "Look up scripture passages and cross-references in my local library for ",
            "route": "/bible",
        },
        {
            "id": "notes_nextcloud",
            "name": "Notes & Nextcloud",
            "category": "knowledge",
            "status": "online" if "nextcloud" in sync_mode else "ready",
            "description": "Pull household notes or import files from Nextcloud into this workspace",
            "default_mode": "librarian",
            "action": "pull_notes",
            "route": "/notes",
        },
        {
            "id": "studio",
            "name": "Studio & Alpaca Media",
            "category": "creative",
            "status": "online",
            "description": "Create slide decks, canvas games, Alpaca images, and TTS narration",
            "default_mode": "single_task",
            "prompt": "Use Studio tools to build a polished ",
            "action": "open_studio",
        },
        {
            "id": "rag_trainer",
            "name": "RAG Memory & Jarvis Trainer",
            "category": "ai",
            "status": _ok(3),
            "description": "Search learned lessons, run trainer checks, and validate local model rules",
            "default_mode": "librarian",
            "prompt": "Search stored Jarvis lessons and workspace memory for ",
            "route": "/admin",
        },
        {
            "id": "ops_logs",
            "name": "Docker Logs & Control Plane",
            "category": "ops",
            "status": _ok(2),
            "description": "Inspect container logs, service health, and deployment diagnostics",
            "default_mode": "single_task",
            "prompt": "Check SharedLLM service health and recent container error logs for ",
            "route": "/admin",
        },
        {
            "id": "household",
            "name": "Household Hub (Calendar · Health · Media)",
            "category": "home",
            "status": "online",
            "description": "Read-only household lookups across calendar, recipes, garden, and media (100% local)",
            "default_mode": "librarian",
            "prompt": "Look up household info (calendar, media, recipes, or garden) for ",
            "route": "/",
        },
    ]


async def build_workspace_integrations(
    workspace: dict[str, Any],
    settings: dict[str, Any],
    *,
    is_admin: bool = False,
) -> dict[str, Any]:
    """Assemble the complete Alpaca + Curator + SharedLLM integrations snapshot."""
    alpaca_info, curator_info, services_info = await asyncio.gather(
        _alpaca_snapshot(settings),
        _curator_snapshot(workspace, is_admin=is_admin),
        _sharedllm_services_snapshot(workspace),
    )
    return {
        "workspace_id": workspace.get("id"),
        "alpaca": alpaca_info,
        "curator": curator_info,
        "services": services_info,
    }
