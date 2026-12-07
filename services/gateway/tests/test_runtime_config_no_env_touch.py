"""Runtime config resolution must never read or write .env, and .dockerignore must exclude .env."""
from __future__ import annotations

from pathlib import Path

import aiohttp
import pytest

from services import config as cfg


def test_dockerignore_excludes_host_env_files():
    dockerignore = (Path(__file__).resolve().parents[3] / ".dockerignore").read_text()
    lines = [line.strip() for line in dockerignore.splitlines() if line.strip() and not line.strip().startswith("#")]
    assert ".env" in lines
    assert ".env.*" in lines


@pytest.mark.asyncio
async def test_resolve_runtime_config_succeeds_without_touching_env(tmp_path, monkeypatch):
    # Create an unreadable .env in CWD: resolve_runtime_config must ignore it completely.
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=should-never-be-read\n")
    env_file.chmod(0o000)
    monkeypatch.chdir(tmp_path)

    class _Resp:
        status = 200

        async def json(self):
            return [{"key": "llm_local_url", "value": "http://gpu.test:11434"}]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class _Session:
        def __init__(self, *args, **kwargs):
            pass

        async def get(self, url, headers=None):
            return _Resp()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(aiohttp, "ClientSession", _Session)
    monkeypatch.setattr(cfg, "_is_testing", lambda: False)
    monkeypatch.setattr(cfg, "RUNTIME_CONFIG_LOADED", False)
    monkeypatch.setattr(cfg, "LLM_URL", "")
    try:
        assert await cfg.resolve_runtime_config(max_retries=1) is True
        assert cfg.RUNTIME_CONFIG_LOADED is True
        assert cfg.LLM_URL == "http://gpu.test:11434"
    finally:
        env_file.chmod(0o600)
