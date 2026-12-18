"""Runtime settings that Identity seeds and the runtime config map resolves."""
import pytest
from sqlmodel import select

from services.identity.models import DEFAULT_GLOBAL_SETTINGS, GlobalSetting
from services.identity.seed import seed_from_env

_RUNTIME_DEFAULTS = {
    "workspace_root": "",
    "workspace_runtime_root": "/workspaces",
    "models_dir": "",
    "phrasebook_path": "",
    "announcement_blacklist": "",
    "gateway_internal_url": "",
    "artifact_local_quota_bytes": "5368709120",
}

_RUNTIME_ENV = {
    "WORKSPACE_ROOT": "/srv/workspaces",
    "WORKSPACE_RUNTIME_ROOT": "/srv/runtime-workspaces",
    "MODELS_DIR": "/srv/models",
    "PHRASEBOOK_PATH": "/srv/phrasebook.json",
    "ANNOUNCEMENT_BLACKLIST": "doorbell,garage",
    "GATEWAY_INTERNAL_URL": "http://gateway.internal:11435",
}


def _default_settings() -> dict[str, dict]:
    return {row["key"]: row for row in DEFAULT_GLOBAL_SETTINGS}


def _stored_settings(session) -> dict[str, str]:
    return {row.key: row.value for row in session.exec(select(GlobalSetting)).all()}


def test_runtime_settings_have_safe_defaults():
    defaults = _default_settings()

    for key, value in _RUNTIME_DEFAULTS.items():
        assert key in defaults, f"{key} must be inserted by _ensure_default_settings"
        assert defaults[key]["value"] == value
        assert defaults[key].get("description"), f"{key} needs a description for the settings UI"

    # The two workspace roots are separate settings, not aliases: the
    # execution service and the workspace runtime each have their own mount.
    assert "workspace_runtime_root" in defaults["workspace_root"]["description"]
    assert "workspace_root" in defaults["workspace_runtime_root"]["description"]


def test_runtime_env_values_are_seeded(monkeypatch, identity_db_session):
    for key, value in _RUNTIME_ENV.items():
        monkeypatch.setenv(key, value)

    seed_from_env(identity_db_session)
    stored = _stored_settings(identity_db_session)

    expected = {
        "workspace_root": _RUNTIME_ENV["WORKSPACE_ROOT"],
        # /workspaces is a real shipped default in the database; .env fills
        # only blank settings, so it never overrides that existing value.
        "workspace_runtime_root": _default_settings()["workspace_runtime_root"]["value"],
        "models_dir": _RUNTIME_ENV["MODELS_DIR"],
        "phrasebook_path": _RUNTIME_ENV["PHRASEBOOK_PATH"],
        "announcement_blacklist": _RUNTIME_ENV["ANNOUNCEMENT_BLACKLIST"],
        "gateway_internal_url": _RUNTIME_ENV["GATEWAY_INTERNAL_URL"],
    }
    assert {key: stored[key] for key in expected} == expected


def test_runtime_env_never_overwrites_a_stored_default(monkeypatch, identity_db_session):
    # First startup seeds the shipped default into the database.
    seed_from_env(identity_db_session)
    assert _stored_settings(identity_db_session)["workspace_runtime_root"] == "/workspaces"

    # A later restart with an env value must leave the existing DB value alone.
    monkeypatch.setenv("WORKSPACE_RUNTIME_ROOT", "/srv/runtime-workspaces")
    seed_from_env(identity_db_session)
    assert _stored_settings(identity_db_session)["workspace_runtime_root"] == "/workspaces"


def test_runtime_env_seed_does_not_overwrite_operator_values(monkeypatch, identity_db_session):
    for key, value in _RUNTIME_ENV.items():
        monkeypatch.setenv(key, value)

    identity_db_session.add(
        GlobalSetting(key="workspace_runtime_root", value="/operator/workspaces")
    )
    identity_db_session.add(
        GlobalSetting(key="gateway_internal_url", value="http://operator-gateway:11435")
    )
    identity_db_session.commit()

    seed_from_env(identity_db_session)
    stored = _stored_settings(identity_db_session)

    assert stored["workspace_runtime_root"] == "/operator/workspaces"
    assert stored["gateway_internal_url"] == "http://operator-gateway:11435"
    assert stored["workspace_root"] == _RUNTIME_ENV["WORKSPACE_ROOT"]


@pytest.mark.asyncio
async def test_startup_inserts_missing_runtime_defaults(identity_db_session):
    from services.identity.main import _ensure_default_settings

    await _ensure_default_settings(identity_db_session)
    stored = _stored_settings(identity_db_session)

    assert {key: stored[key] for key in _RUNTIME_DEFAULTS} == _RUNTIME_DEFAULTS


def test_migrated_runtime_settings_seed_without_logging_secrets(monkeypatch, identity_db_session, caplog):
    import logging

    from services.identity.main import _MASKED_SETTINGS

    monkeypatch.setenv("ALPACA_WEB_URL", "http://gpu.test:5000")
    monkeypatch.setenv("ALPACA_ARCADE_URL", "http://gpu.test:5001")
    monkeypatch.setenv("ALPACA_ARCADE_PUBLIC_URL", "https://games.example.test")
    monkeypatch.setenv("ALPACA_AUDIO_URL", "http://gpu.test:8082")
    monkeypatch.setenv("ARCADE_ADMIN_TOKEN", "super-secret-arcade-token")
    monkeypatch.setenv("ALPACA_API_KEY", "super-secret-alpaca-key")
    monkeypatch.setenv("JARVIS_BOT_NC_USER", "jarvis-bot")
    monkeypatch.setenv("JARVIS_BOT_NC_PASS", "super-secret-bot-pass")
    monkeypatch.setenv("BIBLE_API_KEY", "super-secret-bible-key")
    monkeypatch.setenv("JARVIS_HOST", "https://jarvis.example.test")
    monkeypatch.setenv("EXECUTION_EXTERNAL_HOST", "192.0.2.205")
    monkeypatch.setenv("KOKORO_GPU_URL", "http://gpu.test:8082/")
    monkeypatch.delenv("SPEECH_SERVER_URL", raising=False)
    monkeypatch.setenv("BLB_BASE_URL", "https://blb.example.test")
    monkeypatch.setenv("HOMEHUB_URL", "http://127.0.0.1:8123/")
    monkeypatch.setenv("HOMEHUB_VOICE_STT", "127.0.0.1:10310")
    monkeypatch.setenv("HOMEHUB_VOICE_JARVIS_URL", "http://127.0.0.1:11435")
    monkeypatch.setenv("VOICE_STT_UPSTREAM", "192.0.2.43:10300,127.0.0.1:10300")
    monkeypatch.setenv("PIPER_TTS", "127.0.0.1:10200")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setenv("OSRM_MAP_BRANCH", "microservices")
    monkeypatch.setenv("HOUSEHOLD_PHONE_COUNTRY_CODE", "1")
    monkeypatch.setenv("HA_URL_REDIRECTS", "https://ha.old=http://hub.local:8123")
    monkeypatch.setenv("THINKING_HARNESSES", "raven,mission")
    monkeypatch.setenv("TRAINER_TEACHER_UPLOADERS", "trainer-bot")

    with caplog.at_level(logging.INFO, logger="identity.seed"):
        seed_from_env(identity_db_session)

    stored = _stored_settings(identity_db_session)
    assert stored["alpaca_web_url"] == "http://gpu.test:5000"
    assert stored["alpaca_arcade_url"] == "http://gpu.test:5001"
    assert stored["alpaca_arcade_public_url"] == "https://games.example.test"
    assert stored["alpaca_audio_url"] == "http://gpu.test:8082"
    assert stored["arcade_admin_token"] == "super-secret-arcade-token"
    assert stored["alpaca_api_key"] == "super-secret-alpaca-key"
    assert stored["jarvis_bot_nc_user"] == "jarvis-bot"
    assert stored["jarvis_bot_nc_pass"] == "super-secret-bot-pass"
    assert stored["bible_api_key"] == "super-secret-bible-key"
    assert stored["jarvis_host"] == "https://jarvis.example.test"
    assert stored["execution_external_host"] == "192.0.2.205"
    assert stored["speech_server_url"] == "http://gpu.test:8082"
    assert stored["blb_base_url"] == "https://blb.example.test"
    assert stored["homehub_url"] == "http://127.0.0.1:8123"
    assert stored["homehub_voice_stt"] == "127.0.0.1:10310"
    assert stored["homehub_voice_jarvis_url"] == "http://127.0.0.1:11435"
    assert stored["voice_stt_upstream"] == "192.0.2.43:10300,127.0.0.1:10300"
    assert stored["piper_tts"] == "127.0.0.1:10200"
    assert stored["github_repository"] == "owner/repo"
    assert stored["osrm_map_branch"] == "microservices"
    assert stored["household_phone_country_code"] == "1"
    assert stored["ha_url_redirects"] == "https://ha.old=http://hub.local:8123"
    assert stored["thinking_harnesses"] == "raven,mission"
    assert stored["trainer_teacher_uploaders"] == "trainer-bot"

    logged = "\n".join(r.getMessage() for r in caplog.records)
    for secret in (
        "super-secret-arcade-token",
        "super-secret-alpaca-key",
        "super-secret-bot-pass",
        "super-secret-bible-key",
    ):
        assert secret not in logged

    for key in ("arcade_admin_token", "alpaca_api_key", "jarvis_bot_nc_pass", "bible_api_key", "git_webhook_secret"):
        assert key in _MASKED_SETTINGS


def test_seed_preserves_explicit_blank_homehub_url(monkeypatch, identity_db_session):
    monkeypatch.setenv("HOMEHUB_URL", "http://127.0.0.1:8123")
    identity_db_session.add(GlobalSetting(key="homehub_url", value=""))
    identity_db_session.commit()

    seed_from_env(identity_db_session)
    stored = _stored_settings(identity_db_session)
    assert stored["homehub_url"] == ""
