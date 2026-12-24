# services/identity/seed.py
"""
Migration / seed script for the Identity Service.

Reads the legacy USER_{USERNAME}_{SETTING} environment variables from the
monolith's .env and seeds the SQL database if it is empty. Run once on
first startup or call via the /api/admin/seed endpoint.
"""
import hashlib
import hmac
import logging
import os

from dotenv import dotenv_values, load_dotenv
from sqlmodel import Session, select

from services.identity import prompt_seed
from services.identity.crypto import encrypt
from services.identity.models import DEFAULT_GLOBAL_SETTINGS, DnsRecord, GlobalSetting, User


def system_service_urls() -> dict[str, str | None]:
    """The household's service addresses from the system config (.env).

    The one place their precedence is written down: the default user is seeded
    from it, and login forms are prefilled from it.
    """
    return {
        "nextcloud_url": os.getenv("NEXTCLOUD_URL"),
        "ha_url": os.getenv("HA_URL") or os.getenv("HOME_ASSISTANT_URL"),
        "github_url": os.getenv("GITHUB_URL") or os.getenv("GIT_URL"),
        "gitlab_url": os.getenv("GITLAB_URL"),
        "git_url": os.getenv("GIT_URL"),
        "audiobookshelf_url": os.getenv("AUDIOBOOKSHELF_URL"),
        # No Music Assistant URL: the household's comes from HomeHub's Music Assistant integration
        # (services/identity/music_assistant.py), and a person's own server is theirs to type.
    }


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    pwd_hash = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 260000)
    return f"pbkdf2_sha256${salt.hex()}${pwd_hash.hex()}"

def verify_password(password: str, stored: str) -> bool:
    if not stored or not stored.startswith("pbkdf2_sha256$"):
        return False
    parts = stored.split("$")
    salt = bytes.fromhex(parts[1])
    pwd_hash = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 260000)
    stored_hash = bytes.fromhex(parts[2])
    # Constant time: a plain == leaks how many leading bytes matched.
    return hmac.compare_digest(pwd_hash, stored_hash)

# Load legacy .env if available
import sys  # noqa: E402

if "PYTEST_CURRENT_TEST" not in os.environ and "pytest" not in sys.modules:
    from services.config import LEGACY_ENV_PATH as _LEGACY_ENV_PATH

    _legacy_env = _LEGACY_ENV_PATH
    if _legacy_env and os.path.exists(_legacy_env):
        load_dotenv(_legacy_env)
    elif os.path.exists(".env"):
        load_dotenv(".env")
    else:
        # Try loading .env from current directory as last resort
        load_dotenv(".env", override=True)

log = logging.getLogger("identity.seed")


def _parse_env_users() -> dict:
    """
    Replicate the legacy get_all_users() logic from app/users.py.
    Returns a dict keyed by lowercase username.
    """
    users: dict[str, dict] = {}

    # Always include the DEFAULT system user from bare env vars
    default = {
        "username": "default",
        "display_name": "Shared/Default User",
        "is_system_default": True,
        **system_service_urls(),
        "nextcloud_user": os.getenv("NEXTCLOUD_USER"),
        "nextcloud_pass": os.getenv("NEXTCLOUD_PASS"),
        "ha_token": os.getenv("HA_TOKEN") or os.getenv("HOME_ASSISTANT_TOKEN"),
        "github_user": os.getenv("GITHUB_USER") or os.getenv("GIT_USER"),
        "github_token": os.getenv("GITHUB_TOKEN") or os.getenv("GIT_TOKEN"),
        "gitlab_user": os.getenv("GITLAB_USER"),
        "gitlab_token": os.getenv("GITLAB_TOKEN"),
        "audiobookshelf_user": os.getenv("AUDIOBOOKSHELF_USER"),
        "audiobookshelf_pass": os.getenv("AUDIOBOOKSHELF_PASS"),
        "audiobookshelf_api_key": os.getenv("AUDIOBOOKSHELF_API_KEY"),
        "mass_token": os.getenv("MA_TOKEN") or os.getenv("MUSIC_ASSISTANT_TOKEN"),
        "skylight_url": os.getenv("SKYLIGHT_URL"),
        "skylight_email": os.getenv("SKYLIGHT_EMAIL"),
        "skylight_pass": os.getenv("SKYLIGHT_PASS"),
        "huggingface_token": os.getenv("HF_TOKEN") or os.getenv("HUGGING_FACE_TOKEN"),
    }
    users["default"] = default

    # Parse USER_{USERNAME}_{SETTING} vars
    for key, value in os.environ.items():
        if not key.startswith("USER_"):
            continue
        parts = key.split("_", 2)
        if len(parts) < 3:
            continue
        username = parts[1].lower()
        setting = parts[2].lower()

        if username not in users:
            users[username] = {
                "username": username,
                "display_name": f"User: {username}",
                "is_admin": False,
                "is_system_default": False,
            }

        mapping = {
            "is_admin": "is_admin",
            "admin": "is_admin",
            "display_name": "display_name",
            "name": "display_name",
            "nextcloud_user": "nextcloud_user",
            "nextcloud_pass": "nextcloud_pass",
            "nextcloud_password": "nextcloud_pass",
            "ha_url": "ha_url",
            "ha_token": "ha_token",
            "home_assistant_token": "ha_token",
            "github_url": "github_url",
            "github_user": "github_user",
            "github_token": "github_token",
            "git_url": "github_url",
            "git_user": "github_user",
            "git_token": "github_token",
            "gitlab_url": "gitlab_url",
            "gitlab_user": "gitlab_user",
            "gitlab_token": "gitlab_token",
            "audiobookshelf_url": "audiobookshelf_url",
            "audiobookshelf_user": "audiobookshelf_user",
            "audiobookshelf_pass": "audiobookshelf_pass",
            "audiobookshelf_password": "audiobookshelf_pass",
            "audiobookshelf_api_key": "audiobookshelf_api_key",
            "mass_url": "mass_url",
            "mass_token": "mass_token",
            "music_assistant_url": "mass_url",
            "music_assistant_token": "mass_token",
            "skylight_url": "skylight_url",
            "skylight_email": "skylight_email",
            "skylight_pass": "skylight_pass",
            "api_key": "api_key",
        }
        if setting in mapping:
            mapped = mapping[setting]
            if mapped == "is_admin":
                users[username][mapped] = str(value).strip().lower() in {"1", "true", "yes", "on"}
            else:
                users[username][mapped] = value

    return users


def ha_integration_enabled(session: Session, env_url: str | None) -> bool:
    """Is the Home Assistant integration on?

    The ``ha_url`` global setting decides once someone has saved it (blank =
    off); until then the HA_URL from .env does. This is the same rule
    ``services.config`` applies at every other service's startup, so identity
    and the services agree on whether HA is set up.
    """
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == "ha_url")).first()
    if row is not None:
        return bool((row.value or "").strip())
    return bool((env_url or "").strip())


def _is_empty_setting(value: str | None) -> bool:
    return not (value or "").strip() or (value or "").strip() in ("{}", "[]")


def seed_from_env(session: Session, force: bool = False) -> int:
    """
    Seed the database from environment variables.
    Only creates records that do not already exist; never overwrites or deletes.
    """
    count = 0
    existing: GlobalSetting | None = None
    # The household account is nobody: with only that one left, the administrator is still to be made.
    has_users = session.exec(select(User).where(User.username != "household")).first() is not None
    if not has_users:
        env_users = _parse_env_users()
        for udata in env_users.values():
            # Set default password for 'default' user if not already set
            password_hash = None
            is_admin = udata.get("is_admin", False)
            if udata["username"] == "default":
                raw_pwd = None
                # Check os.environ first (for CI/tests), then fall back to .env file
                raw_pwd = os.environ.get("DEFAULT_ADMIN_PASSWORD", "")
                if not raw_pwd:
                    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env")
                    if os.path.exists(env_path):
                        env_vals = dotenv_values(env_path)
                        raw_pwd = env_vals.get("DEFAULT_ADMIN_PASSWORD", "")
                if not raw_pwd:
                    raise OSError(
                        "DEFAULT_ADMIN_PASSWORD is not set in .env.\n"
                        "The default admin user cannot be created without a password.\n"
                        "Set DEFAULT_ADMIN_PASSWORD in the .env file before starting the identity service."
                    )
                if len(raw_pwd) > 72:
                    raw_pwd = raw_pwd[:72]
                password_hash = hash_password(raw_pwd)
                is_admin = True # Default user should be admin for first setup

            user = User(
                username=udata["username"],
                display_name=udata.get("display_name", ""),
                is_admin=is_admin,
                is_system_default=udata.get("is_system_default", False),
                password_hash=password_hash,
                api_key=udata.get("api_key") or os.urandom(24).hex(), # Ensure API key exists
                nextcloud_url=udata.get("nextcloud_url"),
                nextcloud_user=udata.get("nextcloud_user"),
                ha_url=udata.get("ha_url"),
                github_url=udata.get("github_url"),
                github_user=udata.get("github_user"),
                gitlab_url=udata.get("gitlab_url"),
                gitlab_user=udata.get("gitlab_user"),
                audiobookshelf_url=udata.get("audiobookshelf_url"),
                audiobookshelf_user=udata.get("audiobookshelf_user"),
                mass_url=udata.get("mass_url"),
                skylight_url=udata.get("skylight_url"),
                skylight_email=udata.get("skylight_email"),
                # Encrypt sensitive fields
                nextcloud_pass_enc=encrypt(udata.get("nextcloud_pass")),
                ha_token_enc=encrypt(udata.get("ha_token")),
                github_token_enc=encrypt(udata.get("github_token")),
                gitlab_token_enc=encrypt(udata.get("gitlab_token")),
                audiobookshelf_pass_enc=encrypt(udata.get("audiobookshelf_pass")),
                audiobookshelf_api_key_enc=encrypt(udata.get("audiobookshelf_api_key")),
                mass_token_enc=encrypt(udata.get("mass_token")),
                skylight_pass_enc=encrypt(udata.get("skylight_pass")),
                huggingface_token_enc=encrypt(udata.get("huggingface_token")),
            )
            session.add(user)
            count += 1
        session.commit()
    else:
        log.info("[seed] Users already exist, skipping user seeding.")

    # Reconcile default system user's integration secrets from .env
    # The default user is created only once. If the .env token wasn't present in
    # the container PROCESS environment at first-seed time (it usually isn't:
    # `os.getenv` is empty inside containers), the credentials stay blank and
    # downstream services can't resolve them at runtime. Backfill any empty
    # integration secrets directly from the .env FILE so Identity is the single
    # source of truth for runtime secrets. Non-destructive: only fills blanks.
    _default_user = session.exec(select(User).where(User.username == "default")).first()
    if _default_user:
        _env_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            ".env",
        )
        _env_vals = dotenv_values(_env_path) if os.path.exists(_env_path) else {}
        _secret_map = {
            "github_token_enc": "GITHUB_TOKEN",
            "github_user": "GITHUB_USER",
            "github_url": "GITHUB_URL",
            "gitlab_token_enc": "GITLAB_TOKEN",
            "gitlab_user": "GITLAB_USER",
            "gitlab_url": "GITLAB_URL",
            "ha_token_enc": "HA_TOKEN",
            "ha_url": "HA_URL",
            "nextcloud_pass_enc": "NEXTCLOUD_PASS",
            "nextcloud_user": "NEXTCLOUD_USER",
            "nextcloud_url": "NEXTCLOUD_URL",
            # The household account's Music Assistant login; its server is HomeHub's integration (no MA_URL).
            "mass_token_enc": "MA_TOKEN",
            "huggingface_token_enc": "HF_TOKEN",
        }
        # The default user's HA login is only refilled while the Home Assistant
        # integration is on. With HA_URL blank (or the ha_url setting saved
        # blank) HA is off: refilling it here would quietly turn it back on.
        # What is already stored is left alone; it is simply not used.
        _ha_env_url = _env_vals["HA_URL"] if "HA_URL" in _env_vals else os.getenv("HA_URL")
        if not ha_integration_enabled(session, _ha_env_url):
            _secret_map = {k: v for k, v in _secret_map.items() if k not in ("ha_url", "ha_token_enc")}
            log.info("[seed] Home Assistant integration is off; the default user's HA login is not refilled")
        _reconciled = False
        for _field, _envkey in _secret_map.items():
            _val = _env_vals.get(_envkey)
            if not _val:
                continue
            _val = _val.strip()
            if _field.endswith("_enc"):
                if not getattr(_default_user, _field):
                    setattr(_default_user, _field, encrypt(_val))
                    _reconciled = True
            else:
                if not getattr(_default_user, _field):
                    setattr(_default_user, _field, _val)
                    _reconciled = True
        if _reconciled:
            session.add(_default_user)
            session.commit()
            log.info("[seed] Reconciled default system user integration secrets from .env")

    # Seed Global Settings
    for ds in DEFAULT_GLOBAL_SETTINGS:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == ds["key"])).first()
        if not existing:
            setting = GlobalSetting(key=ds["key"], value=ds["value"])
            if "description" in ds:
                setting.description = ds.get("description")
            session.add(setting)

    # Seed LLM_URL from .env (seed-only, not in DEFAULT_GLOBAL_SETTINGS)
    env_llm_url = os.getenv("LLM_URL")
    if not env_llm_url:
        env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env")
        if os.path.exists(env_path):
            env_vals = dotenv_values(env_path)
            env_llm_url = env_vals.get("LLM_URL", "")
    if env_llm_url:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == "llm_local_url")).first()
        if not existing:
            session.add(GlobalSetting(key="llm_local_url", value=env_llm_url, description="Base URL for local LLM inference (Ollama, llama.cpp server, or compatible API). Seeded from .env LLM_URL on first startup."))
            log.info(f"[seed] Seeded LLM_URL from .env: {env_llm_url}")
        elif not existing.value:
            existing.value = env_llm_url
            session.add(existing)
            log.info(f"[seed] Backfilled empty llm_local_url from .env: {env_llm_url}")

    # Seed additional .env vars into GlobalSettings
    env_to_global = {
        "SEARXNG_URL": "searxng_url",
        "RAG_HOSTNAME": "rag_hostname",
        "RAG_ADDRESS": "rag_address",
        "HA_DEFAULT_USER": "ha_default_user",
        "SKYLIGHT_URL": "skylight_url",
        "SKYLIGHT_EMAIL": "skylight_email",
        "HF_TOKEN": "huggingface_token",
        "HUGGING_FACE_TOKEN": "huggingface_token",
        "DNS_MAPPINGS": "dns_mappings",
        "DNS_FAILOVER_ENABLED": "dns_failover_enabled",
        "DNS_HEALTH_PORTS": "dns_health_ports",
        "DNS_HEALTH_PATH": "dns_health_path",
        # Mail (Mailcow alongside Nextcloud). Seeded once so every runtime
        # caller reads the database, not this file.
        "MAIL_URL": "mail_url",
        "MAIL_ADMIN_URL": "mail_admin_url",
        "MAIL_ADMIN": "mail_admin",
        # Alpaca non-LLM backends and benchmarks
        "ALPACA_WEB_URL": "alpaca_web_url",
        "ALPACA_ARCADE_URL": "alpaca_arcade_url",
        "ALPACA_ARCADE_PUBLIC_URL": "alpaca_arcade_public_url",
        "ALPACA_AUDIO_URL": "alpaca_audio_url",
        "ALPACA_BENCHMARKS_PATH": "alpaca_benchmarks_path",
        "ALPACA_BENCHMARK_RESULTS_DIR": "alpaca_benchmark_results_dir",
        "ALPACA_SHARED_BENCHMARK_RESULTS_DIR": "alpaca_shared_benchmark_results_dir",
        # Host, network, geo, Bible/Calibre, chat, voice, and trainer settings
        "JARVIS_HOST": "jarvis_host",
        "EXECUTION_EXTERNAL_HOST": "execution_external_host",
        "HOUSEHOLD_PHONE_COUNTRY_CODE": "household_phone_country_code",
        "HA_URL_REDIRECTS": "ha_url_redirects",
        "UPSTREAM_DNS": "upstream_dns",
        "OSRM_URL": "osrm_url",
        "OSRM_FOOT_URL": "osrm_foot_url",
        "NOMINATIM_URL": "nominatim_url",
        "GITHUB_REPOSITORY": "github_repository",
        "OSRM_MAP_BRANCH": "osrm_map_branch",
        "JARVIS_BOT_NC_USER": "jarvis_bot_nc_user",
        "FAMILY_CHAT_TOKEN": "family_chat_token",
        "VOICE_STT_UPSTREAM": "voice_stt_upstream",
        "PIPER_TTS": "piper_tts",
        "HOMEHUB_VOICE_STT": "homehub_voice_stt",
        "HOMEHUB_VOICE_JARVIS_URL": "homehub_voice_jarvis_url",
        "HOMEHUB_VOICE_JARVIS_TIMEOUT_S": "homehub_voice_jarvis_timeout_s",
        "HOMEHUB_VOICE_VAD_MIN_RMS": "homehub_voice_vad_min_rms",
        "HOMEHUB_EXTERNAL_URL": "homehub_external_url",
        "THINKING_HARNESSES": "thinking_harnesses",
        "TRAINER_TEACHER_UPLOADERS": "trainer_teacher_uploaders",
        "BLB_BASE_URL": "blb_base_url",
        "CALIBRE_LIBRARY_PATH": "calibre_library_path",
        "BIBLE_DEVOTIONAL_DIR": "bible_devotional_dir",
        "BIBLE_IMPORT_DIR": "bible_import_dir",
        "BIBLE_BOOKS_PATH": "bible_books_path",
        "BIBLE_PROVIDER_CACHE": "bible_provider_cache",
        "BIBLE_PROVIDER_CALL_BUDGET": "bible_provider_call_budget",
    }
    # Secrets are seeded into the same settings table but must never be logged
    # or echoed back, so they are listed separately from the plain values above.
    env_to_global_secret = {
        "MAIL_PASS": "mail_pass",
        "ARCADE_ADMIN_TOKEN": "arcade_admin_token",
        "ALPACA_API_KEY": "alpaca_api_key",
        "JARVIS_BOT_NC_PASS": "jarvis_bot_nc_pass",
        "BIBLE_API_KEY": "bible_api_key",
        "GIT_WEBHOOK_SECRET": "git_webhook_secret",
    }
    for env_key, global_key in {**env_to_global, **env_to_global_secret}.items():
        env_val = os.getenv(env_key)
        if env_val:
            existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == global_key)).first()
            shown = "***" if env_key in env_to_global_secret else env_val
            if not existing:
                session.add(GlobalSetting(key=global_key, value=env_val))
                log.info(f"[seed] Seeded {env_key} -> {global_key}: {shown}")
            elif _is_empty_setting(existing.value):
                # The database is the authority: .env only fills a value that
                # is empty. "{}" and "[]" are empty too: dns_mappings starts as
                # "{}", so DNS_MAPPINGS never reached a new database.
                existing.value = env_val
                session.add(existing)
                log.info(f"[seed] Backfilled {global_key} from {env_key}: {shown}")

    # Seed speech_server_url from SPEECH_SERVER_URL or legacy KOKORO_GPU_URL (only when blank).
    env_speech_url = (os.getenv("SPEECH_SERVER_URL") or os.getenv("KOKORO_GPU_URL") or "").strip().rstrip("/")
    if env_speech_url:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == "speech_server_url")).first()
        if not existing:
            session.add(GlobalSetting(key="speech_server_url", value=env_speech_url))
            log.info(f"[seed] Seeded speech_server_url: {env_speech_url}")
        elif _is_empty_setting(existing.value):
            existing.value = env_speech_url
            session.add(existing)
            log.info(f"[seed] Backfilled empty speech_server_url: {env_speech_url}")

    # Seed homehub_url ONLY when no row exists yet: an existing blank row means
    # an admin intentionally turned the HomeHub integration off (_BLANK_CLEARS).
    env_homehub_url = (os.getenv("HOMEHUB_URL") or "").strip().rstrip("/")
    if env_homehub_url:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == "homehub_url")).first()
        if existing is None:
            session.add(
                GlobalSetting(
                    key="homehub_url",
                    value=env_homehub_url,
                    description="HomeHub integration URL (blank disables HomeHub). Seeded once from .env HOMEHUB_URL.",
                )
            )
            log.info(f"[seed] Seeded homehub_url from HOMEHUB_URL: {env_homehub_url}")

    # Per-user mailbox credentials
    # MAIL_USER / MAIL_USER_PASS belong to one person, not the whole system, so
    # they are applied to the Jarvis user with that username. A value that
    # matches nobody is reported rather than parked in global settings, where
    # it would silently become a shared account.
    mail_user = os.getenv("MAIL_USER")
    mail_pass = os.getenv("MAIL_USER_PASS")
    if mail_user:
        owner = session.exec(select(User).where(User.username == mail_user.lower())).first()
        if owner is None:
            log.warning(
                "[seed] MAIL_USER=%s matches no Jarvis user; not seeded. "
                "Create that user first, or set mail credentials on their account.",
                mail_user,
            )
        else:
            changed = False
            if not owner.mail_user:
                owner.mail_user = mail_user
                changed = True
            if mail_pass and not owner.mail_pass_enc:
                owner.mail_pass_enc = encrypt(mail_pass)
                changed = True
            if changed:
                session.add(owner)
                log.info("[seed] Applied MAIL_USER credentials to Jarvis user '%s'", owner.username)

    # Mail client server settings: the read-only mail service resolves the
    # IMAP/SMTP host, port and TLS choice from Identity at request time. Seeded
    # only from .env; with nothing set the service refuses to guess, naming the
    # missing setting.
    env_mail = {
        "MAIL_IMAP_HOST": "mail_imap_host",
        "MAIL_IMAP_PORT": "mail_imap_port",
        "MAIL_IMAP_TLS": "mail_imap_tls",
        "MAIL_SMTP_HOST": "mail_smtp_host",
        "MAIL_SMTP_PORT": "mail_smtp_port",
        "MAIL_SMTP_TLS": "mail_smtp_tls",
    }
    for env_key, global_key in env_mail.items():
        env_val = os.getenv(env_key)
        if env_val:
            existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == global_key)).first()
            if not existing:
                session.add(GlobalSetting(key=global_key, value=env_val, description=f"Mail client setting {global_key}. Seeded from .env {env_key} on first startup."))
                log.info(f"[seed] Seeded {env_key} -> {global_key}")
            elif not existing.value:
                existing.value = env_val
                session.add(existing)
                log.info(f"[seed] Backfilled empty {global_key} from {env_key}")

    # Seed network-aware service URLs (BRIDGE_*/HOST_*)
    # Two explicit sets so the same variable is never reused for different
    # network URLs. Each service detects its network at runtime and reads the
    # correct set; these are the transparent source of truth in the Config DB.
    env_to_global_svc = {
        "BRIDGE_IDENTITY_SVC_URL": "bridge_identity_svc_url",
        "HOST_IDENTITY_SVC_URL": "host_identity_svc_url",
        "BRIDGE_EXECUTION_SVC_URL": "bridge_execution_svc_url",
        "HOST_EXECUTION_SVC_URL": "host_execution_svc_url",
        "BRIDGE_RAG_SVC_URL": "bridge_rag_svc_url",
        "HOST_RAG_SVC_URL": "host_rag_svc_url",
        "BRIDGE_STORAGE_SVC_URL": "bridge_storage_svc_url",
        "HOST_STORAGE_SVC_URL": "host_storage_svc_url",
        "BRIDGE_LOGGING_SVC_URL": "bridge_logging_svc_url",
        "HOST_LOGGING_SVC_URL": "host_logging_svc_url",
        "BRIDGE_WORKSPACE_RUNTIME_SVC_URL": "bridge_workspace_runtime_svc_url",
        "HOST_WORKSPACE_RUNTIME_SVC_URL": "host_workspace_runtime_svc_url",
        "BRIDGE_BIBLE_SVC_URL": "bridge_bible_svc_url",
        "HOST_BIBLE_SVC_URL": "host_bible_svc_url",
        "BRIDGE_GEO_SVC_URL": "bridge_geo_svc_url",
        "HOST_GEO_SVC_URL": "host_geo_svc_url",
        "BRIDGE_HEALTH_SVC_URL": "bridge_health_svc_url",
        "HOST_HEALTH_SVC_URL": "host_health_svc_url",
        "BRIDGE_TELEMETRY_SVC_URL": "bridge_telemetry_svc_url",
        "HOST_TELEMETRY_SVC_URL": "host_telemetry_svc_url",
        "BRIDGE_GARDEN_SVC_URL": "bridge_garden_svc_url",
        "HOST_GARDEN_SVC_URL": "host_garden_svc_url",
        "BRIDGE_MAIL_SVC_URL": "bridge_mail_svc_url",
        "HOST_MAIL_SVC_URL": "host_mail_svc_url",
        "BRIDGE_REDIS_URL": "bridge_redis_url",
        "HOST_REDIS_URL": "host_redis_url",
        "BRIDGE_SEARXNG_URL": "bridge_searxng_url",
        "HOST_SEARXNG_URL": "host_searxng_url",
    }
    for env_key, global_key in env_to_global_svc.items():
        env_val = os.getenv(env_key)
        if env_val:
            existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == global_key)).first()
            if not existing:
                session.add(GlobalSetting(key=global_key, value=env_val, description=f"Network-aware service URL ({env_key}). Seeded from .env on first startup."))
                log.info(f"[seed] Seeded {env_key} -> {global_key}: {env_val}")
            elif not existing.value:
                existing.value = env_val
                session.add(existing)
                log.info(f"[seed] Backfilled empty {global_key} from {env_key}: {env_val}")

    # Seed models from .env (seed-only, overrides DEFAULT_GLOBAL_SETTINGS)
    env_models = {
        "ASSISTANT_MODEL": "assistant_model",
        "CODING_MODEL": "coding_model",
        "LIBRARIAN_MODEL": "librarian_model",
        "TELEMETRY_MODEL": "telemetry_model",
        "EMBEDDING_MODEL": "embedding_model",
        "RERANK_MODEL": "rerank_model",
        "STT_MODEL": "stt_model",
    }
    for env_key, global_key in env_models.items():
        env_val = os.getenv(env_key)
        if env_val:
            existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == global_key)).first()
            if not existing:
                session.add(GlobalSetting(key=global_key, value=env_val, description=f"Global {global_key} model. Seeded from .env {env_key} on first startup."))
                log.info(f"[seed] Seeded {env_key} -> {global_key}: {env_val}")
            elif not existing.value:
                existing.value = env_val
                session.add(existing)
                log.info(f"[seed] Backfilled empty {global_key} from {env_key}: {env_val}")

    # Seed execution service paths and runtime values from .env
    env_paths = {
        "TEMP_MEDIA_DIR": "temp_media_dir",
        "WORKSPACE_ROOT": "workspace_root",
        "WORKSPACE_RUNTIME_ROOT": "workspace_runtime_root",
        "MODELS_DIR": "models_dir",
        "LOCAL_NOTES_ROOT": "local_notes_root",
        "PHRASEBOOK_PATH": "phrasebook_path",
        "ANNOUNCEMENT_BLACKLIST": "announcement_blacklist",
        "GATEWAY_INTERNAL_URL": "gateway_internal_url",
    }
    for env_key, global_key in env_paths.items():
        env_val = os.getenv(env_key)
        if env_val:
            existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == global_key)).first()
            if not existing:
                session.add(GlobalSetting(key=global_key, value=env_val, description=f"Runtime setting. Seeded from .env {env_key} on first startup."))
                log.info(f"[seed] Seeded {env_key} -> {global_key}: {env_val}")
            elif _is_empty_setting(existing.value):
                # Only an empty stored value is filled from .env. Any existing
                # non-empty value, including a shipped default, is the DB's.
                existing.value = env_val
                session.add(existing)
                log.info(f"[seed] Backfilled {global_key} from {env_key}: {env_val}")

    # Seed SKYLIGHT_PASS (encrypted)
    skylight_pass = os.getenv("SKYLIGHT_PASS")
    if skylight_pass:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == "skylight_pass_enc")).first()
        if not existing:
            session.add(GlobalSetting(key="skylight_pass_enc", value=encrypt(skylight_pass) or ""))
            log.info("[seed] Seeded SKYLIGHT_PASS (encrypted)")
        elif not existing.value:
            existing.value = encrypt(skylight_pass) or ""
            session.add(existing)
            log.info("[seed] Backfilled empty skylight_pass_enc")

    # Prompts from prompts/*.md: the filename (minus .md) is the setting key. A
    # prompt nobody edited follows the repo; an edited one is kept and reported
    # (prompt_seed.py). force=True overwrites every one.
    try:
        prompt_seed.sync_prompts(session, force=force)
    except Exception as e:
        log.warning(f"[seed] Failed to seed prompts from .md files: {e}")

    # Seed DNS records from INITIAL_DNS_RECORDS env var
    env_dns_records = os.getenv("INITIAL_DNS_RECORDS", "")
    if env_dns_records:
        has_dns_records = session.exec(select(DnsRecord)).first() is not None
        force_dns = os.getenv("FORCE_DNS_SEED", "").lower() in {"1", "true", "yes"}

        if not has_dns_records or force_dns:
            import json as json_lib
            try:
                dns_records = json_lib.loads(env_dns_records)
                if isinstance(dns_records, list):
                    for record_data in dns_records:
                        domain = record_data.get("domain")
                        record_type = record_data.get("type", "A")
                        values = record_data.get("values", [])
                        ttl = record_data.get("ttl", 300)

                        if domain:
                            # Ensure values is a list
                            if isinstance(values, str):
                                try:
                                    values = json_lib.loads(values)
                                    if not isinstance(values, list):
                                        values = [values]
                                except (json_lib.JSONDecodeError, TypeError):
                                    values = [values]
                            elif not isinstance(values, list):
                                values = [values]

                            existing_dns = session.exec(
                                select(DnsRecord).where(DnsRecord.domain_name == domain)
                            ).first()

                            if not existing_dns or force_dns:
                                record = DnsRecord(
                                    domain_name=domain,
                                    record_type=record_type,
                                    values=json_lib.dumps(values),
                                    ttl=ttl,
                                    is_active=True,
                                )
                                if existing_dns:
                                    existing_dns.values = record.values
                                    existing_dns.record_type = record.record_type
                                    existing_dns.ttl = record.ttl
                                    existing_dns.is_active = record.is_active
                                    session.add(existing_dns)
                                else:
                                    session.add(record)
                                log.info(f"[seed] Seeded DNS record: {domain} ({record_type}) -> {values}")
            except Exception as e:
                log.warning(f"[seed] Failed to parse INITIAL_DNS_RECORDS: {e}")

        session.commit()

    session.commit()
    log.info(f"[seed] Seeded {count} user(s) and default settings.")
    return count
