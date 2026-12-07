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


@pytest.mark.asyncio
async def test_services_resolve_migrated_settings_from_identity_with_empty_env(monkeypatch):
    """Prove migrated runtime settings work purely from Identity with no runtime env vars."""
    from services.common import ha_redirect
    from services.control_plane import osrm_map
    from services.execution import piper_tts, wyoming_stt
    from services.gateway import config as gw_cfg
    from services.gateway.trainer import alpaca as trainer_alpaca
    from services.gateway.trainer import teacher as trainer_teacher
    from services.homehub import tts as hh_tts
    from services.homehub import voice_pipeline

    env_keys = (
        "ALPACA_WEB_URL",
        "ALPACA_ARCADE_URL",
        "ALPACA_ARCADE_PUBLIC_URL",
        "ARCADE_ADMIN_TOKEN",
        "ALPACA_AUDIO_URL",
        "ALPACA_API_KEY",
        "JARVIS_HOST",
        "EXECUTION_EXTERNAL_HOST",
        "HA_URL_REDIRECTS",
        "VOICE_STT_UPSTREAM",
        "PIPER_TTS",
        "HOMEHUB_VOICE_STT",
        "HOMEHUB_VOICE_JARVIS_URL",
        "HOMEHUB_EXTERNAL_URL",
        "GITHUB_REPOSITORY",
        "OSRM_MAP_BRANCH",
        "THINKING_HARNESSES",
        "TRAINER_TEACHER_UPLOADERS",
        "FAMILY_CHAT_TOKEN",
        "JARVIS_BOT_NC_USER",
        "JARVIS_BOT_NC_PASS",
    )
    for k in env_keys:
        monkeypatch.delenv(k, raising=False)
        monkeypatch.setattr(cfg, k, "")

    identity_rows = [
        {"key": "alpaca_web_url", "value": "http://gpu.id:5000/"},
        {"key": "alpaca_arcade_url", "value": "http://gpu.id:5001/"},
        {"key": "alpaca_arcade_public_url", "value": "https://games.id.test/"},
        {"key": "arcade_admin_token", "value": "id-arcade-token"},
        {"key": "alpaca_audio_url", "value": "http://gpu.id:8082/"},
        {"key": "alpaca_api_key", "value": "id-alpaca-key"},
        {"key": "jarvis_host", "value": "https://jarvis.id.test/"},
        {"key": "execution_external_host", "value": "192.0.2.99"},
        {"key": "ha_url_redirects", "value": "https://old.ha=http://hub.id:8123"},
        {"key": "ha_url", "value": "https://old.ha"},
        {"key": "voice_stt_upstream", "value": "192.0.2.43:10300,127.0.0.1:10300"},
        {"key": "piper_tts", "value": "127.0.0.1:10200"},
        {"key": "homehub_voice_stt", "value": "127.0.0.1:10310"},
        {"key": "homehub_voice_jarvis_url", "value": "http://127.0.0.1:11435/"},
        {"key": "homehub_external_url", "value": "http://192.0.2.99:8123/"},
        {"key": "github_repository", "value": "owner/sharedllm"},
        {"key": "osrm_map_branch", "value": "microservices"},
        {"key": "thinking_harnesses", "value": "raven,mission"},
        {"key": "trainer_teacher_uploaders", "value": "mac-bot"},
        {"key": "family_chat_token", "value": "room-xyz"},
        {"key": "jarvis_bot_nc_user", "value": "jarvis-bot"},
        {"key": "jarvis_bot_nc_pass", "value": "bot-secret"},
    ]

    class _Resp:
        status = 200

        async def json(self):
            return identity_rows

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

    assert await cfg.resolve_runtime_config(max_retries=1) is True
    assert cfg.RUNTIME_CONFIG_LOADED is True
    assert cfg.HA_URL == "http://hub.id:8123"
    assert ha_redirect.redirect("https://old.ha/api") == "http://hub.id:8123"

    gw_cfg.sync_runtime_config()
    assert gw_cfg.ALPACA_WEB_URL == "http://gpu.id:5000"
    assert gw_cfg.ALPACA_ARCADE_URL == "http://gpu.id:5001"
    assert gw_cfg.ALPACA_ARCADE_PUBLIC_URL == "https://games.id.test"
    assert gw_cfg.ARCADE_ADMIN_TOKEN == "id-arcade-token"
    assert gw_cfg.ALPACA_AUDIO_URL == "http://gpu.id:8082"
    assert gw_cfg.thinking_harnesses() == frozenset({"raven", "mission"})

    assert trainer_alpaca.dashboard_base() == "http://gpu.id:5000"
    assert trainer_alpaca._headers() == {"X-API-Key": "id-alpaca-key"}
    trainer_teacher.sync_runtime_config()
    assert set(trainer_teacher.UPLOADERS) == {"mac-bot"}

    wyoming_stt.refresh_from_runtime_config()
    assert wyoming_stt.UPSTREAMS == ["192.0.2.43:10300", "127.0.0.1:10300"]
    piper_tts.refresh_from_runtime_config()
    assert piper_tts.SERVER == "127.0.0.1:10200"

    hh_tts.refresh_from_runtime_config()
    assert hh_tts.ALPACA_WEB_URL == "http://gpu.id:5000"
    assert hh_tts._base_url() == "http://192.0.2.99:8123"
    voice_pipeline.refresh_from_runtime_config()
    vs = voice_pipeline.current_settings()
    assert vs.stt == "127.0.0.1:10310"
    assert vs.jarvis_url == "http://127.0.0.1:11435"

    assert osrm_map._config() == ("owner/sharedllm", "microservices")
