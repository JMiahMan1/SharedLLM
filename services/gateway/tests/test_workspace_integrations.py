"""Unit tests for Workspace Alpaca, Curator, and SharedLLM integrations hub."""
from __future__ import annotations

from services.gateway import workspace_integrations as wi


async def test_build_workspace_integrations_returns_alpaca_curator_and_services(monkeypatch):
    monkeypatch.setenv("CURATOR_URL", "http://192.168.2.43:11436")
    monkeypatch.setenv("CURATOR_TOKEN", "test-token")

    async def fake_probe(settings):
        return {
            "status": "ok",
            "reachable": True,
            "loaded_models": ["Qwen4-35B-A3B-UD-Q4_K_XL"],
            "gpu": {"name": "RTX 3070", "vram_used_mb": 6700, "vram_total_mb": 8188},
        }

    async def fake_http(url, *, headers=None):
        if url.endswith("/admin/models"):
            return True, {
                "models": [
                    {"name": "Qwen4-35B-A3B-UD-Q4_K_XL", "loaded": True, "ctx_size": 131072},
                    {"name": "Qwen-Image-2.1-GGUF", "loaded": False},
                    {"name": "Qwen3-30B-Q4_K_M", "loaded": False, "ctx_size": 32768},
                ]
            }
        if url.endswith("/health"):
            return True, {"status": "ok"}
        if url.endswith("/api/jobs"):
            return True, {
                "jobs": [
                    {"id": "job_1", "state": "running", "kind": "backend_agentic", "worktree": "/app/data/curator/worktrees/SharedLLM"},
                    {"id": "job_2", "state": "done", "kind": "frontend_ui", "worktree": "/app/data/curator/worktrees/alpaca"},
                ]
            }
        return False, None

    monkeypatch.setattr(wi.trainer_alpaca, "probe", fake_probe)
    monkeypatch.setattr(wi.trainer_alpaca, "proxy_base", lambda _s: "http://192.168.2.43:11434")
    monkeypatch.setattr(wi, "_probe_http", fake_http)

    ws = {"id": "sharedllm-dev", "privacy": "dev", "curator_worktree": "SharedLLM", "sync_mode": "local_git_authoritative"}
    snap = await wi.build_workspace_integrations(ws, {"llm_local_url": "http://192.168.2.43:11434"}, is_admin=True)

    assert snap["alpaca"]["status"] == "online"
    model_ids = [m["id"] for m in snap["alpaca"]["models"]]
    assert "Qwen4-35B-A3B-UD-Q4_K_XL" in model_ids
    assert "Qwen3-30B-Q4_K_M" in model_ids
    # Image-only model filtered out of Workspace Chat model picker.
    assert "Qwen-Image-2.1-GGUF" not in model_ids

    assert snap["curator"]["status"] == "online"
    assert snap["curator"]["enabled_for_workspace"] is True
    assert snap["curator"]["auth_broker_ready"] is True
    assert len(snap["curator"]["jobs"]) == 2
    assert [j["id"] for j in snap["curator"]["workspace_jobs"]] == ["job_1"]

    service_ids = {s["id"] for s in snap["services"]}
    assert {"homehub", "esphome", "bible", "notes_nextcloud", "studio", "rag_trainer", "ops_logs", "household"} <= service_ids


async def test_curator_snapshot_hides_jobs_for_non_admin_and_disables_private_workspace(monkeypatch):
    monkeypatch.setenv("CURATOR_URL", "http://192.168.2.43:11436")

    async def fake_http(url, *, headers=None):
        return True, {"jobs": [{"id": "job_secret"}]}

    monkeypatch.setattr(wi, "_probe_http", fake_http)
    ws = {"id": "sermons", "privacy": "private", "sync_mode": "nextcloud"}
    snap = await wi._curator_snapshot(ws, is_admin=False)
    assert snap["enabled_for_workspace"] is False
    assert snap["auth_broker_ready"] is False
    assert snap["jobs"] == []


async def test_alpaca_snapshot_normalizes_dict_loaded_models(monkeypatch):
    async def fake_probe(_settings):
        return {
            "reachable": True,
            "loaded_models": [
                {"model": "Qwen4-35B-A3B-UD-Q4_K_XL--latest", "expires_at": "9999-12-31T23:59:59Z"},
            ],
            "total_vram_mb": 24576,
            "free_vram_mb": 4096,
            "system": {"hostname": "alpaca-host", "gpus": []},
        }

    async def fake_http(url, *, headers=None):
        if url.endswith("/admin/models"):
            return True, {"models": [{"name": "Qwen4-35B-A3B-UD-Q4_K_XL", "loaded": False}]}
        return False, None

    monkeypatch.setattr(wi.trainer_alpaca, "probe", fake_probe)
    monkeypatch.setattr(wi.trainer_alpaca, "proxy_base", lambda _s: "http://192.168.2.43:11434")
    monkeypatch.setattr(wi, "_probe_http", fake_http)

    snap = await wi._alpaca_snapshot({"llm_local_url": "http://192.168.2.43:11434"})
    assert snap["loaded_models"] == ["Qwen4-35B-A3B-UD-Q4_K_XL--latest"]
    assert snap["models"][0]["loaded"] is True
    assert snap["gpu"]["vram_total_mb"] == 24576
    assert snap["gpu"]["vram_used_mb"] == 20480
