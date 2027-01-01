# services/identity/main.py
"""
Microservice 1: Identity & Profile Service
Manages user profiles, device assignments, and secure credential resolution.
"""
import asyncio
import base64
import binascii
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import UTC, date, datetime, timedelta
from datetime import datetime as dt
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urlparse
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import aiohttp
from dotenv import dotenv_values
from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from pydantic import Field as PydField
from sqlalchemy import delete, inspect, text
from sqlmodel import Session, SQLModel, create_engine, select

from services.common import app_vetting, book_metadata, device_noun, ha_redirect, household_tz, video_calls
from services.common import concern_monitor as concern_levels
from services.common.audit import audit as central_audit
from services.common.http import get_client, get_client_insecure
from services.common.screen_time import (
    LOCKED_SECTIONS,
    PERMISSION_GROUPS,
    WEB_FILTER_CATEGORIES,
    locked_section_choices,
    normalize_phone,
    parent_contacts,
)
from services.common.secrets import secret_matches
from services.common.sqlite import apply_sqlite_pragmas
from services.common.task_permissions import HOUSEHOLD_TASKS
from services.config import (
    HOUSEHOLD_PHONE_COUNTRY_CODE,
    IDENTITY_CORS_ORIGINS,
    IDENTITY_DATABASE_URL,
    INTERNAL_SECRET,
    TELEMETRY_SVC_URL,
)
from services.identity import (
    abuse_ch,
    alarm_settings,
    audit,
    battery_alerts,
    book_metadata_check,
    device_archive,
    device_identity,
    household_account,
    hub_devices,
    music_assistant,
    nearby_settings,
    new_voices,
    oauth,
    onboarding,
    persona,
    profile_sharing,
    prompt_seed,
    push,
    roles,
    screen_metrics,
    sign_in_reset,
    user_cleanup,
    user_purge,
    voice,
    wake_voice,
)
from services.identity.crypto import decrypt, digest_candidates, digest_secret, encrypt
from services.identity.models import (
    DEFAULT_GLOBAL_SETTINGS,
    DEVICE_KINDS,
    GUARD_DEVICE_EVENTS,
    MOBILE_DEVICE_KINDS,
    NO_OPT_IN_EVENTS,
    SELF_REGISTER_KINDS,
    APIKey,
    AuditEvent,
    CapabilityInventory,
    ChoreCheck,
    Device,
    DeviceAssignment,
    DeviceEvent,
    DnsRecord,
    EntityProtection,
    GlobalSetting,
    GuardianNote,
    GuardOfflineCode,
    GuardRequest,
    GuardUnlockRequest,
    LinkedAccount,
    PromptSeed,
    RavenMission,
    RecommendationLanes,
    Role,
    ScreenRules,
    ScreenTimeRequest,
    User,
    UserActivitySharing,
    UserAvatarImage,
    UserCalendarSetting,
    UserCredentialShare,
    UserMailAccount,
    UserRole,
    UserThemeSetting,
    UserWeatherSetting,
    UserWidget,
    UserWorkspaceSession,
    UserWritingVoice,
    VoiceCandidate,
    VoicePendingEnrolment,
    VoiceSignature,
    WorkspaceChat,
    WorkspaceChatMessage,
)
from services.identity.schemas import (
    CREDENTIAL_COLUMNS,
    WRITE_ONLY_CREDENTIALS,
    BatteryReading,
    ChangePasswordRequest,
    CredentialSharesRead,
    CredentialSharesUpdate,
    DeviceActivity,
    DeviceAdminCreate,
    DeviceAssign,
    DeviceAssignmentCreate,
    DeviceAssignmentRead,
    DeviceClaim,
    DeviceDuplicatePair,
    DeviceDuplicates,
    DeviceEventRead,
    DeviceMergeRequest,
    DeviceRead,
    DeviceSelfRegister,
    DiscoverResponse,
    DiscoverUser,
    EntityProtectionRead,
    EntityProtectionUpdate,
    FamilyMemberRead,
    FamilyUpdate,
    GlobalSettingRead,
    GlobalSettingUpdate,
    ImportResponse,
    LoginRequest,
    LoginResponse,
    MailAccountCreate,
    MailAccountRead,
    MailAccountUpdate,
    RavenMissionCreate,
    RavenMissionListItem,
    RavenMissionRead,
    RavenMissionUpdate,
    ResolvedCredentials,
    ResolveRequest,
    RoleRead,
    RoleWrite,
    ShareRecipient,
    TelemetryIngest,
    UserCreate,
    UserRead,
    UserRolesUpdate,
    UserUpdate,
    UserWidgetRead,
    UserWidgetUpdate,
    WidgetSettingsRead,
    forbidden_branch_list,
)
from services.identity.seed import (
    ha_integration_enabled,
    hash_password,
    seed_from_env,
    system_service_urls,
    verify_password,
)
from services.shared.info_endpoint import info_router

# Config

log = logging.getLogger("identity")

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("identity")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s")


def _require_internal_secret(x_internal_secret: str | None) -> None:
    expected = os.getenv("INTERNAL_SECRET", INTERNAL_SECRET)
    if not x_internal_secret or not (
        (expected and secret_matches(x_internal_secret, expected))
        or (INTERNAL_SECRET and secret_matches(x_internal_secret, INTERNAL_SECRET))
    ):
        raise HTTPException(status_code=403, detail="Forbidden")

DATABASE_URL = IDENTITY_DATABASE_URL or "sqlite:///default.db"

if "sqlite" in DATABASE_URL:
    # The small deployment runs file-backed SQLite. Its branch kept the
    # default 5 + 10 connection pool: a phone's parallel location posts could
    # exhaust it and the wait turned into 500s. Widen it like the server
    # database branch. An in-memory database (the tests) uses SQLAlchemy's
    # single-threaded pool, which has no size knobs.
    sqlite_kwargs: dict = {
        "connect_args": {"check_same_thread": False, "timeout": 30},
        "pool_pre_ping": True,
    }
    if DATABASE_URL != "sqlite://" and ":memory:" not in DATABASE_URL:
        sqlite_kwargs.update(pool_size=20, max_overflow=40, pool_timeout=60)
    engine = create_engine(DATABASE_URL, **sqlite_kwargs)
else:
    engine = create_engine(
        DATABASE_URL,
        pool_size=20,
        max_overflow=40,
        pool_timeout=60,
        pool_pre_ping=True
    )



# WAL, a busy timeout and NORMAL sync on every connection. Without them a
# burst of parallel phone writes on the rollback journal became
# "database is locked".
apply_sqlite_pragmas(engine)


#: Additive schema repairs for an existing identity database. ``create_all`` creates
#: missing tables and never adds a column to one that exists, so every column added
#: after the first release has to be listed here or an old install crashes with
#: "no such column". ``(table, column, ALTER statement)``; additive only.
SCHEMA_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("user", "is_admin", "ALTER TABLE user ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0"),
    ("user", "family_role", "ALTER TABLE user ADD COLUMN family_role VARCHAR NOT NULL DEFAULT 'other'"),
    ("user", "mother_username", "ALTER TABLE user ADD COLUMN mother_username VARCHAR"),
    ("user", "account_scope", "ALTER TABLE user ADD COLUMN account_scope VARCHAR NOT NULL DEFAULT 'family'"),
    ("user", "allowed_apps", "ALTER TABLE user ADD COLUMN allowed_apps VARCHAR"),
    ("user", "invited_by", "ALTER TABLE user ADD COLUMN invited_by VARCHAR"),
    ("user", "expires_at", "ALTER TABLE user ADD COLUMN expires_at VARCHAR"),
    ("user", "birth_date", "ALTER TABLE user ADD COLUMN birth_date VARCHAR"),
    ("user", "phone_number", "ALTER TABLE user ADD COLUMN phone_number VARCHAR"),
    ("user", "password_hash", "ALTER TABLE user ADD COLUMN password_hash VARCHAR"),
    ("user", "api_key", "ALTER TABLE user ADD COLUMN api_key VARCHAR"),
    ("user", "api_key_enc", "ALTER TABLE user ADD COLUMN api_key_enc VARCHAR"),
    ("user", "api_key_hash", "ALTER TABLE user ADD COLUMN api_key_hash VARCHAR"),
    ("user", "github_url", "ALTER TABLE user ADD COLUMN github_url VARCHAR"),
    ("user", "github_user", "ALTER TABLE user ADD COLUMN github_user VARCHAR"),
    ("user", "github_token_enc", "ALTER TABLE user ADD COLUMN github_token_enc VARCHAR"),
    ("user", "huggingface_token_enc", "ALTER TABLE user ADD COLUMN huggingface_token_enc VARCHAR"),
    ("user", "gitlab_url", "ALTER TABLE user ADD COLUMN gitlab_url VARCHAR"),
    ("user", "gitlab_user", "ALTER TABLE user ADD COLUMN gitlab_user VARCHAR"),
    ("user", "gitlab_token_enc", "ALTER TABLE user ADD COLUMN gitlab_token_enc VARCHAR"),
    ("user", "audiobookshelf_url", "ALTER TABLE user ADD COLUMN audiobookshelf_url VARCHAR"),
    ("user", "audiobookshelf_user", "ALTER TABLE user ADD COLUMN audiobookshelf_user VARCHAR"),
    ("user", "audiobookshelf_pass_enc", "ALTER TABLE user ADD COLUMN audiobookshelf_pass_enc VARCHAR"),
    ("user", "audiobookshelf_api_key_enc", "ALTER TABLE user ADD COLUMN audiobookshelf_api_key_enc VARCHAR"),
    ("user", "mailcow_url", "ALTER TABLE user ADD COLUMN mailcow_url VARCHAR"),
    ("user", "mailcow_api_key_enc", "ALTER TABLE user ADD COLUMN mailcow_api_key_enc VARCHAR"),
    ("user", "mail_user", "ALTER TABLE user ADD COLUMN mail_user VARCHAR"),
    ("user", "mailcow_address", "ALTER TABLE user ADD COLUMN mailcow_address VARCHAR"),
    ("usermailaccount", "dav_url", "ALTER TABLE usermailaccount ADD COLUMN dav_url VARCHAR NOT NULL DEFAULT ''"),
    ("user", "mail_pass_enc", "ALTER TABLE user ADD COLUMN mail_pass_enc VARCHAR"),
    ("user", "email", "ALTER TABLE user ADD COLUMN email VARCHAR"),
    ("user", "mass_url", "ALTER TABLE user ADD COLUMN mass_url VARCHAR"),
    ("user", "mass_token_enc", "ALTER TABLE user ADD COLUMN mass_token_enc VARCHAR"),
    ("user", "mass_user_id", "ALTER TABLE user ADD COLUMN mass_user_id VARCHAR"),
    ("user", "mass_abs_provider_id", "ALTER TABLE user ADD COLUMN mass_abs_provider_id VARCHAR"),
    ("user", "skylight_enabled", "ALTER TABLE user ADD COLUMN skylight_enabled BOOLEAN NOT NULL DEFAULT 1"),
    ("user", "skylight_url", "ALTER TABLE user ADD COLUMN skylight_url VARCHAR"),
    ("user", "avatar", "ALTER TABLE user ADD COLUMN avatar VARCHAR"),
    ("user", "persona", "ALTER TABLE user ADD COLUMN persona VARCHAR"),
    ("user", "reading_level", "ALTER TABLE user ADD COLUMN reading_level VARCHAR"),
    ("user", "chat_default_token", "ALTER TABLE user ADD COLUMN chat_default_token VARCHAR"),
    ("user", "push_topic", "ALTER TABLE user ADD COLUMN push_topic VARCHAR"),
    ("user", "skylight_email", "ALTER TABLE user ADD COLUMN skylight_email VARCHAR"),
    ("user", "skylight_pass_enc", "ALTER TABLE user ADD COLUMN skylight_pass_enc VARCHAR"),
    ("user", "git_url", "ALTER TABLE user ADD COLUMN git_url VARCHAR"),
    ("user", "git_user", "ALTER TABLE user ADD COLUMN git_user VARCHAR"),
    ("user", "git_token_enc", "ALTER TABLE user ADD COLUMN git_token_enc VARCHAR"),
    ("user", "forbidden_branches", "ALTER TABLE user ADD COLUMN forbidden_branches VARCHAR"),
    ("user", "router_url", "ALTER TABLE user ADD COLUMN router_url VARCHAR"),
    ("user", "router_user", "ALTER TABLE user ADD COLUMN router_user VARCHAR"),
    ("user", "router_pass_enc", "ALTER TABLE user ADD COLUMN router_pass_enc VARCHAR"),
    ("user", "router_cert_sha256", "ALTER TABLE user ADD COLUMN router_cert_sha256 VARCHAR"),
    ("user", "voice_fingerprint", "ALTER TABLE user ADD COLUMN voice_fingerprint VARCHAR"),
    ("user", "preferred_tts_voice", "ALTER TABLE user ADD COLUMN preferred_tts_voice VARCHAR"),
    ("user", "language", "ALTER TABLE user ADD COLUMN language VARCHAR"),
    ("user", "malwarebazaar_key_enc", "ALTER TABLE user ADD COLUMN malwarebazaar_key_enc VARCHAR"),
    ("user", "google_books_key_enc", "ALTER TABLE user ADD COLUMN google_books_key_enc VARCHAR"),
    ("user", "book_metadata", "ALTER TABLE user ADD COLUMN book_metadata VARCHAR"),
    ("user", "instagram_account_id", "ALTER TABLE user ADD COLUMN instagram_account_id VARCHAR"),
    ("user", "instagram_access_token_enc", "ALTER TABLE user ADD COLUMN instagram_access_token_enc VARCHAR"),
    ("user", "facebook_page_id", "ALTER TABLE user ADD COLUMN facebook_page_id VARCHAR"),
    ("user", "facebook_access_token_enc", "ALTER TABLE user ADD COLUMN facebook_access_token_enc VARCHAR"),
    ("user", "threads_user_id", "ALTER TABLE user ADD COLUMN threads_user_id VARCHAR"),
    ("user", "threads_access_token_enc", "ALTER TABLE user ADD COLUMN threads_access_token_enc VARCHAR"),
    ("user", "is_test_account", "ALTER TABLE user ADD COLUMN is_test_account BOOLEAN NOT NULL DEFAULT 0"),
    ("apikey", "key_hash", "ALTER TABLE apikey ADD COLUMN key_hash VARCHAR"),
    ("apikey", "key_prefix", "ALTER TABLE apikey ADD COLUMN key_prefix VARCHAR"),
    ("ravenmission", "slug", "ALTER TABLE ravenmission ADD COLUMN slug VARCHAR"),
    ("ravenmission", "provider", "ALTER TABLE ravenmission ADD COLUMN provider VARCHAR"),
    ("ravenmission", "queued_at", "ALTER TABLE ravenmission ADD COLUMN queued_at VARCHAR"),
    ("ravenmission", "started_at", "ALTER TABLE ravenmission ADD COLUMN started_at VARCHAR"),
    ("ravenmission", "completed_at", "ALTER TABLE ravenmission ADD COLUMN completed_at VARCHAR"),
    ("ravenmission", "duration", "ALTER TABLE ravenmission ADD COLUMN duration INTEGER"),
    ("ravenmission", "workspace_id", "ALTER TABLE ravenmission ADD COLUMN workspace_id VARCHAR"),
    ("ravenmission", "last_llm_reply", "ALTER TABLE ravenmission ADD COLUMN last_llm_reply TEXT"),
    ("ravenmission", "artifacts", "ALTER TABLE ravenmission ADD COLUMN artifacts TEXT"),
    ("device", "agent_key_hash", "ALTER TABLE device ADD COLUMN agent_key_hash VARCHAR NOT NULL DEFAULT ''"),
    ("device", "agent_key_created_at", "ALTER TABLE device ADD COLUMN agent_key_created_at VARCHAR"),
    ("device", "archived_at", "ALTER TABLE device ADD COLUMN archived_at VARCHAR"),
    ("device", "hardware_id", "ALTER TABLE device ADD COLUMN hardware_id VARCHAR"),
    ("device", "hub_device_id", "ALTER TABLE device ADD COLUMN hub_device_id VARCHAR"),
    ("device", "entity_ids", "ALTER TABLE device ADD COLUMN entity_ids VARCHAR NOT NULL DEFAULT '[]'"),
    ("device", "room", "ALTER TABLE device ADD COLUMN room VARCHAR"),
    ("device", "hub_area", "ALTER TABLE device ADD COLUMN hub_area VARCHAR"),
    ("device", "build_channel", "ALTER TABLE device ADD COLUMN build_channel VARCHAR NOT NULL DEFAULT 'stable'"),
    ("device", "guard_version", "ALTER TABLE device ADD COLUMN guard_version VARCHAR"),
    ("device", "desktop_client_version", "ALTER TABLE device ADD COLUMN desktop_client_version VARCHAR"),
    ("device", "windows_profile_user", "ALTER TABLE device ADD COLUMN windows_profile_user VARCHAR"),
    ("device", "windows_profile_sid", "ALTER TABLE device ADD COLUMN windows_profile_sid VARCHAR"),
    ("deviceevent", "client_id", "ALTER TABLE deviceevent ADD COLUMN client_id VARCHAR DEFAULT ''"),
    ("useravatarimage", "original", "ALTER TABLE useravatarimage ADD COLUMN original BLOB"),
    ("useravatarimage", "original_mime", "ALTER TABLE useravatarimage ADD COLUMN original_mime VARCHAR"),
    ("useravatarimage", "crop", "ALTER TABLE useravatarimage ADD COLUMN crop VARCHAR"),
    ("deviceassignment", "revoked", "ALTER TABLE deviceassignment ADD COLUMN revoked BOOLEAN NOT NULL DEFAULT 0"),
    # The app a child installed, as the phone described it: version, source, size, what it can
    # reach, its signer and file hash. An install already holding an answer keeps an empty one.
    ("guardrequest", "meta", "ALTER TABLE guardrequest ADD COLUMN meta VARCHAR NOT NULL DEFAULT ''"),
    # New voice enrolment takes taught at a shared satellite record whether the
    # owner must approve them before they reach a voice profile.
    ("voicependingenrolment", "require_approval", "ALTER TABLE voicependingenrolment ADD COLUMN require_approval BOOLEAN NOT NULL DEFAULT 0"),
    # A lock is bound to its entity id; area_id is the stable cross-reference
    # used to re-bind the lock when HA renames the entity (new entity id, same
    # area/device). Additive: locks without an area keep working as before.
    ("entityprotection", "area_id", "ALTER TABLE entityprotection ADD COLUMN area_id VARCHAR"),
)


def _ensure_schema_upgrades() -> None:
    _table_columns: dict[str, set[str]] = {}
    _known_tables: set[str] = set()

    def _table_exists(table_name: str) -> bool:
        if table_name not in _known_tables:
            try:
                _known_tables.add(table_name) if table_name in inspect(engine).get_table_names() else None
            except Exception:
                return False
        return table_name in _known_tables

    def _has_column(table_name: str, col_name: str) -> bool:
        key = table_name
        if key not in _table_columns:
            _table_columns[key] = {c["name"] for c in inspect(engine).get_columns(table_name)} if _table_exists(table_name) else set()
        return col_name in _table_columns[key]

    def _add_column(table_name: str, col_name: str, sql: str) -> None:
        if not _has_column(table_name, col_name):
            with engine.connect() as conn:
                conn.execute(text(sql))
                conn.commit()

    for table, column, ddl in SCHEMA_COLUMNS:
        if _table_exists(table):
            _add_column(table, column, ddl)

    if _table_exists("deviceassignment"):
        # A device used to have one user (unique device_id); now it can have
        # several, unique per (device, user).
        indexes = {ix["name"]: ix for ix in inspect(engine).get_indexes("deviceassignment")}
        if indexes.get("ix_deviceassignment_device_id", {}).get("unique"):
            with engine.connect() as conn:
                conn.execute(text("DROP INDEX ix_deviceassignment_device_id"))
                conn.execute(text("CREATE INDEX ix_deviceassignment_device_id ON deviceassignment (device_id)"))
                conn.commit()
        if "uq_deviceassignment_device_user" not in indexes:
            with engine.connect() as conn:
                conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_deviceassignment_device_user ON deviceassignment (device_id, user_id)"
                ))
                conn.commit()

    if not _table_exists("user_widgets"):
        with engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE user_widgets (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username VARCHAR NOT NULL,
                    widget_key VARCHAR NOT NULL,
                    visibility VARCHAR NOT NULL DEFAULT 'visible',
                    order_index INTEGER NOT NULL DEFAULT 0,
                    size VARCHAR NOT NULL DEFAULT 'medium',
                    is_pinned BOOLEAN NOT NULL DEFAULT 0,
                    sort_mode VARCHAR,
                    pinned_devices VARCHAR NOT NULL DEFAULT '[]',
                    config VARCHAR NOT NULL DEFAULT '{}',
                    updated_at INTEGER NOT NULL
                )
            """))
            conn.commit()

    if not _table_exists("userthemesetting"):
        with engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE userthemesetting (
                    username VARCHAR PRIMARY KEY,
                    data VARCHAR NOT NULL DEFAULT '{}'
                )
            """))
            conn.commit()

    if not _table_exists("useractivitysharing"):
        with engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE useractivitysharing (
                    username VARCHAR PRIMARY KEY,
                    data VARCHAR NOT NULL DEFAULT '{}'
                )
            """))
            conn.commit()

    if not _table_exists("usercredentialshare"):
        with engine.connect() as conn:
            conn.execute(text("""
                CREATE TABLE usercredentialshare (
                    username VARCHAR PRIMARY KEY,
                    services VARCHAR NOT NULL DEFAULT '[]',
                    granted_by VARCHAR,
                    granted_at VARCHAR,
                    note VARCHAR
                )
            """))
            conn.commit()


# Credential sharing policy
# Every user resolves a service with their OWN credentials. The system default
# user ("User 1": is_system_default, or id 1, or username "default"; it may
# have been renamed) additionally owns the shared credentials.
#
# Audiobookshelf and Music Assistant always fall back to the system default
# login when the person has no usable login of their own (see
# ``_resolve_audiobookshelf_creds`` and ``_resolve_music_assistant_locked``).
# The remaining services ("home_assistant", "nextcloud") may borrow the shared
# credentials only when an admin granted that service to them
# (UserCredentialShare); ungranted + unconfigured resolves to None so the
# consumer fails loudly rather than acting as the shared account.
SHARED_CREDENTIAL_SERVICES = (
    "home_assistant",
    "music_assistant",
    "audiobookshelf",
    "nextcloud",
)

# Services whose system default user's credentials are the household default:
# every user who has not set their own uses them, with no admin grant. Only
# the abuse.ch Auth-Key app vetting looks app file hashes up with
# (services/identity/abuse_ch.py) and the Google Books key the library looks
# books up with (services/common/book_metadata.py): lookup keys, not personal accounts.
HOUSEHOLD_DEFAULT_SERVICES = (abuse_ch.SERVICE, book_metadata.KEY_SERVICE)


#: The identity a kiosk or voice satellite acts as when it names no person
#: (resolve_identity's household mode), and the account that holds its shared logins (household_account.py).
HOUSEHOLD_IDENTITY = household_account.HOUSEHOLD

#: household_device_access values (Admin > Users & Devices > Voice satellites).
HOUSEHOLD_ACCESS_CHOICES = ("unlocked", "none")


def household_device_access(session: Session) -> str:
    """The admin's choice for the household; an unknown value is refused, not guessed."""
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == "household_device_access")).first()
    value = (row.value if row else "unlocked").strip().lower()
    if value not in HOUSEHOLD_ACCESS_CHOICES:
        log.error("household_device_access is %r, not one of %s: the household may use nothing", value,
                  ", ".join(HOUSEHOLD_ACCESS_CHOICES))
        return "none"
    return value


def _not_a_person(user: User) -> bool:
    """A test account or the household account: never listed, counted or notified as a member."""
    return bool(getattr(user, "is_test_account", False)) or household_account.is_household(user)


def _is_system_default_user(user: User | None) -> bool:
    """True for the "User 1" account that owns the shared credentials."""
    if user is None:
        return False
    return bool(user.is_system_default or user.id == 1 or user.username == "default")


def _system_default_user(session: Session) -> User | None:
    """The shared-credential owner: is_system_default first, then the legacy keys."""
    user = session.exec(select(User).where(User.is_system_default == True)).first()  # noqa: E712
    if user:
        return user
    user = session.exec(select(User).where(User.id == 1)).first()
    if user:
        return user
    return session.exec(select(User).where(User.username == "default")).first()


def _granted_services(session: Session, username: str) -> list[str]:
    row = session.exec(
        select(UserCredentialShare).where(UserCredentialShare.username == username)
    ).first()
    if not row or not row.services:
        return []
    try:
        parsed = json.loads(row.services)
    except (ValueError, TypeError):
        log.warning(f"[credentials] Grant row for {username} is not valid JSON: {row.services!r}; ignoring")
        return []
    if not isinstance(parsed, list):
        return []
    return [s for s in parsed if isinstance(s, str)]


#: Whether the Home Assistant integration is on, decided once at startup (lifespan)
#: from the ha_url setting, else HA_URL. None until then (tests): asked per call.
HA_INTEGRATION_ENABLED: bool | None = None


def _ha_enabled(session: Session) -> bool:
    """Is the Home Assistant integration on? (See ``seed.ha_integration_enabled``.)"""
    if HA_INTEGRATION_ENABLED is not None:
        return HA_INTEGRATION_ENABLED
    from services import config

    return ha_integration_enabled(session, config.HA_URL)


def _decrypt_field(enc: str | None) -> str | None:
    return decrypt(enc) if enc else None


def _own_service_creds(user: User, service: str) -> dict[str, str | None]:
    """The user's own plaintext credentials for one service."""
    if service == "home_assistant":
        # A retired HA host answers through homehub (HA_URL_REDIRECTS); the
        # stored URL is left as the user set it.
        return {"ha_url": ha_redirect.redirect(user.ha_url), "ha_token": _decrypt_field(user.ha_token_enc)}
    if service == "music_assistant":
        # Music Assistant ran on the same retired host; same redirect map.
        return {"mass_url": ha_redirect.redirect(user.mass_url), "mass_token": _decrypt_field(user.mass_token_enc)}
    if service == "audiobookshelf":
        return {
            "audiobookshelf_url": user.audiobookshelf_url,
            "audiobookshelf_user": user.audiobookshelf_user,
            "audiobookshelf_pass": _decrypt_field(user.audiobookshelf_pass_enc),
            "audiobookshelf_api_key": _decrypt_field(user.audiobookshelf_api_key_enc),
        }
    if service == "nextcloud":
        return {
            "nextcloud_url": user.nextcloud_url,
            "nextcloud_user": user.nextcloud_user,
            "nextcloud_pass": _decrypt_field(user.nextcloud_pass_enc),
        }
    if service == abuse_ch.SERVICE:
        return {abuse_ch.FIELD: _decrypt_field(user.malwarebazaar_key_enc)}
    if service == book_metadata.KEY_SERVICE:
        return {book_metadata.KEY_FIELD: _decrypt_field(user.google_books_key_enc)}
    raise ValueError(f"Unknown credential service: {service}")


def _abs_login_usable(values: dict[str, str | None]) -> bool:
    return bool(
        (values.get("audiobookshelf_api_key") or "").strip()
        or (
            (values.get("audiobookshelf_user") or "").strip()
            and (values.get("audiobookshelf_pass") or "").strip()
        )
    )


def _resolve_audiobookshelf_creds(
    session: Session, user: User
) -> tuple[dict[str, str | None], str, str | None]:
    """Audiobookshelf login: the person's own when usable, else the system default's.

    A person who saved their own API key or username/password keeps it; if
    they omitted the server URL, the household default's URL is filled in.
    With no usable login of their own, the system default login is used as a
    fallback with no admin grant. The default user itself has only its own.
    """
    own = _own_service_creds(user, "audiobookshelf")
    default_user = None if _is_system_default_user(user) else _system_default_user(session)
    shared = _own_service_creds(default_user, "audiobookshelf") if default_user and user.id != default_user.id else None
    if _abs_login_usable(own):
        merged = dict(own)
        if not (merged.get("audiobookshelf_url") or "").strip() and shared:
            default_url = (shared.get("audiobookshelf_url") or "").strip()
            if default_url:
                merged["audiobookshelf_url"] = default_url
        return merged, "own", None
    if shared and _abs_login_usable(shared):
        return shared, "household", None
    return own, "absent", None


def _resolve_household_default_creds(
    session: Session, user: User, service: str
) -> tuple[dict[str, str | None], str]:
    """(values, source) for a HOUSEHOLD_DEFAULT_SERVICES service: the user's
    own ("own"), else the system default user's ("household"), else "absent".
    No grant is involved; the default user itself has only its own."""
    own = _own_service_creds(user, service)
    if any(own.values()):
        return own, "own"
    if _is_system_default_user(user):
        return own, "absent"
    default_user = _system_default_user(session)
    if default_user is None:
        return own, "absent"
    shared = _own_service_creds(default_user, service)
    if any(shared.values()):
        return shared, "household"
    return own, "absent"


def abuse_ch_status(session: Session, user: User) -> str:
    """"own", "household" or "not_set_up" for the account page; never the key."""
    if user.malwarebazaar_key_enc:
        return "own"
    default_user = None if _is_system_default_user(user) else _system_default_user(session)
    return abuse_ch.status_for(None, default_user.malwarebazaar_key_enc if default_user else None)


def book_metadata_for(session: Session, user: User) -> dict:
    """The book catalogue integrations as they apply to ``user``, the Google Books key included.

    Each choice is the user's own, else the system default user's (the household
    default), else book_metadata's default; the key the same way, with no grant.
    """
    values, source = _resolve_household_default_creds(session, user, book_metadata.KEY_SERVICE)
    default_user = None if _is_system_default_user(user) else _system_default_user(session)
    return book_metadata.resolve(user.book_metadata, default_user.book_metadata if default_user else None,
                                 key=values.get(book_metadata.KEY_FIELD), key_source=source)


def _merge_book_metadata(user: User, update_data: dict) -> None:
    """Turn a book_metadata update into the JSON stored on the row, merged over what is saved."""
    if "book_metadata" not in update_data:
        return
    update = update_data.pop("book_metadata")
    if update is None:
        return
    try:
        user.book_metadata = book_metadata.clean_update(update, user.book_metadata)
    except book_metadata.SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


def _check_abuse_ch_key(update_data: dict) -> None:
    """Refuse to save an abuse.ch Auth-Key abuse.ch does not accept (or cannot be asked about)."""
    value = update_data.get(abuse_ch.FIELD)
    if not isinstance(value, str) or not value.strip():
        return
    try:
        abuse_ch.check_key(value.strip())
    except abuse_ch.KeyRefused as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except abuse_ch.Unreachable as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from None


#: username -> monotonic time of the last failed Music Assistant account provisioning (retried later).
_MA_PROVISION_FAILED: dict[str, float] = {}
MA_PROVISION_RETRY_S = 300.0
#: username -> the lock that makes a person's account provisioning single-flight. Identity's routes run
#: in a thread pool, and a page load sends several requests that each resolve the same person at once;
#: without it each one asked the hub for an account and a token, and Music Assistant kept them all.
_MA_PROVISION_LOCKS: dict[str, threading.Lock] = {}
_MA_PROVISION_LOCKS_GUARD = threading.Lock()


def _ma_provision_lock(username: str) -> threading.Lock:
    with _MA_PROVISION_LOCKS_GUARD:
        return _MA_PROVISION_LOCKS.setdefault(username, threading.Lock())


def _ma_never_provisioned(user: User) -> bool:
    """Accounts that never get a Music Assistant account of their own: the household (system default)
    account, which is not a person, and dedicated test accounts."""
    return _is_system_default_user(user) or _not_a_person(user)


def _ma_reload_login(session: Session, user: User) -> None:
    """Copy ``user``'s saved Music Assistant login from the database, as another request may just
    have saved one. A fresh session, so this request's own transaction cannot hide that commit."""
    with Session(session.get_bind()) as fresh:
        row = fresh.exec(select(User.mass_url, User.mass_token_enc, User.mass_user_id)
                         .where(User.id == user.id)).first()
    if row is None:
        return
    mass_url, token_enc, user_id = row
    if token_enc and token_enc != user.mass_token_enc:
        user.mass_url, user.mass_token_enc, user.mass_user_id = mass_url, token_enc, user_id


def _resolve_music_assistant(session: Session, user: User, granted: set[str], *,
                             may_provision: bool = True) -> music_assistant.Resolution:
    """The Music Assistant server and login ``user`` uses (services/identity/music_assistant.py).

    A login made for them on the household server is saved on their account at once, so it is
    made once, and only one request at a time may make it (``_MA_PROVISION_LOCKS``): a request
    that waited re-reads the saved login and uses it. The system default (household) account and
    test accounts are never given one.
    """
    may_provision = may_provision and not _ma_never_provisioned(user)
    if not may_provision or (user.mass_url or "").strip() or user.mass_token_enc:
        return _resolve_music_assistant_locked(session, user, granted, may_provision=may_provision)
    with _ma_provision_lock(user.username):
        _ma_reload_login(session, user)
        return _resolve_music_assistant_locked(session, user, granted, may_provision=may_provision)


def _resolve_music_assistant_locked(session: Session, user: User, granted: set[str], *,
                                    may_provision: bool) -> music_assistant.Resolution:
    shared_login = None
    if not _is_system_default_user(user):
        owner = _system_default_user(session)
        if owner is not None:
            shared = _own_service_creds(owner, "music_assistant")
            if shared["mass_url"] or shared["mass_token"]:
                shared_login = (shared["mass_url"], shared["mass_token"])
    grant = shared_login if ("music_assistant" in granted and shared_login) else None
    failed_at = _MA_PROVISION_FAILED.get(user.username)
    recently_failed = failed_at is not None and time.monotonic() - failed_at < MA_PROVISION_RETRY_S
    res = music_assistant.resolve(
        username=user.username,
        own_url=ha_redirect.redirect(user.mass_url),
        own_token=_decrypt_field(user.mass_token_enc),
        own_user_id=user.mass_user_id,
        display_name=user.display_name,
        grant=grant,
        fallback=shared_login,
        may_provision=may_provision and not recently_failed,
    )
    if res.login == "provisioned" and res.token:
        _MA_PROVISION_FAILED.pop(user.username, None)
        user.mass_token_enc = encrypt(res.token)
        user.mass_user_id = res.user_id
        session.add(user)
        session.commit()
        session.refresh(user)
        log.info(f"[music_assistant] {user.username} now has their own Music Assistant account "
                 f"({'made' if res.provisioned.get(user.username) else 'existing'}, new token saved)")
    elif res.error and not res.token and res.server == "household" and may_provision and not recently_failed:
        _MA_PROVISION_FAILED[user.username] = time.monotonic()
    return res


def _resolve_service_creds(
    session: Session, user: User, service: str, granted: set[str]
) -> tuple[dict[str, str | None], str, str | None]:
    """Return (values, source, shared_owner) for one shared-able service."""
    own = _own_service_creds(user, service)
    if service == "home_assistant" and not _ha_enabled(session):
        # The Home Assistant integration is off, so no HA login is used for calls: not the
        # household account's (often left over from .env), not one shared by a grant, and not a
        # person's own. Callers fall through to HomeHub (services.common.hub_login). The stored
        # logins are kept as they are, ready for when HA is switched back on.
        return {key: None for key in own}, "absent", None
    if any(own.values()):
        return own, "own", None

    # The shared account uses its own entry; nothing to borrow.
    if _is_system_default_user(user):
        return own, "absent", None

    if service not in granted:
        return own, "absent", None

    shared_user = _system_default_user(session)
    if shared_user is None:
        log.warning(
            f"[credentials] {user.username} is granted the shared {service} credentials "
            f"but no system default user exists; nothing to borrow"
        )
        return own, "absent", None

    shared = _own_service_creds(shared_user, service)
    if not any(shared.values()):
        log.warning(
            f"[credentials] {user.username} is granted the shared {service} credentials "
            f"but the system default user ({shared_user.username}) has none configured"
        )
        return own, "absent", None

    log.info(
        f"[credentials] {user.username} is using the shared {service} credentials "
        f"granted to them (owner={shared_user.username})"
    )
    return shared, "granted", shared_user.username


async def _ensure_default_settings(session: Session) -> None:
    existing_keys = {
        setting.key
        for setting in session.exec(select(GlobalSetting)).all()
    }

    # Insert missing defaults exactly as defined in DEFAULT_GLOBAL_SETTINGS.
    # Model settings default to "" (unconfigured); they MUST be set explicitly
    # via the UI before inference will work. No auto-resolution is performed here
    # because silently picking the wrong model causes OOMs and load failures.
    inserted = False
    for setting in DEFAULT_GLOBAL_SETTINGS:
        if setting["key"] in existing_keys:
            continue
        session.add(GlobalSetting(key=setting["key"], value=setting["value"], description=setting.get("description")))
        inserted = True
    if inserted:
        session.commit()
    _drop_retired_settings(session)


#: Settings that moved elsewhere. The Common Sense switch is a homehub integration now
#: (services/homehub/app_checks_migration.py: the hub copies it once and empties it); the
#: abuse.ch key is the household default in Accounts & Integrations, moved here at start
#: (_move_retired_abuse_ch_key). An emptied row is deleted; one that still holds a value
#: has not been moved yet and is kept.
_RETIRED_SETTINGS = ("malwarebazaar_auth_key", "app_vetting_common_sense_enabled")


def _move_retired_abuse_ch_key(session: Session) -> None:
    """The oldest home of the abuse.ch key, a global setting, goes to the household default.

    An install that never ran the hub's move (app_checks_migration) still has
    it here. It becomes the system default user's key when that user has none,
    and the setting is emptied (then deleted below). Never logged.
    """
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == "malwarebazaar_auth_key")).first()
    value = (row.value or "").strip() if row else ""
    if not row or not value or value == "***":
        return
    user = _system_default_user(session)
    if user is None:
        return  # kept for a later start, once the default user exists
    if not user.malwarebazaar_key_enc:
        user.malwarebazaar_key_enc = encrypt(value)
        session.add(user)
        log.info("[identity] the old abuse.ch key setting moved to %s's Accounts & Integrations", user.username)
    row.value = ""
    session.add(row)
    session.commit()


def _drop_retired_settings(session: Session) -> None:
    _move_retired_abuse_ch_key(session)
    rows = session.exec(select(GlobalSetting).where(GlobalSetting.key.in_(_RETIRED_SETTINGS))).all()
    gone = [r for r in rows if not (r.value or "").strip()]
    for row in gone:
        session.delete(row)
    if gone:
        session.commit()
        log.info("[identity] removed moved settings: %s", ", ".join(sorted(r.key for r in gone)))

# A short or obvious DEFAULT_ADMIN_PASSWORD is the one credential a stranger can
# guess at the login page, and an account with no password can never sign in.
# Both used to be invisible: the seed wrote the first and imported accounts got
# the second, and nothing said so.
_PLACEHOLDER_ADMIN_PASSWORDS = frozenset(
    {"changeme", "change_me", "password", "passw0rd", "admin", "administrator", "jarvis", "test", "default", "letmein"}
)
_ADMIN_PASSWORD_MIN_LENGTH = 12


def _admin_password_from_env() -> str | None:
    """The seeded admin password, from the environment or the .env file."""
    raw = os.environ.get("DEFAULT_ADMIN_PASSWORD", "")
    if not raw:
        env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env")
        if os.path.exists(env_path):
            raw = dotenv_values(env_path).get("DEFAULT_ADMIN_PASSWORD", "") or ""
    raw = (raw or "").strip()
    return raw or None


def _warn_about_sign_in(session: Session) -> None:
    """Say, at boot, who cannot sign in and whether the admin password is a guess."""
    raw = _admin_password_from_env()
    if raw and (len(raw) < _ADMIN_PASSWORD_MIN_LENGTH or raw.lower() in _PLACEHOLDER_ADMIN_PASSWORDS):
        log.warning(
            "[identity] DEFAULT_ADMIN_PASSWORD is short or obvious (%d characters). "
            "Change the administrator's password in the app; this value only seeds a new database.",
            len(raw),
        )
    default_user = session.exec(select(User).where(User.username == "default")).first()
    if raw and default_user and default_user.password_hash and verify_password(raw, default_user.password_hash):
        log.warning(
            "[identity] the administrator account still signs in with DEFAULT_ADMIN_PASSWORD. "
            "Change it in the app (Settings) or set a new value and reseed; the .env value is a "
            "starting point, not a password to keep."
        )
    passwordless = [
        user.username
        for user in session.exec(select(User)).all()
        if not user.password_hash and not user.is_system_default and not household_account.is_household(user)
    ]
    if passwordless:
        log.warning(
            "[identity] %d account(s) have no password and cannot sign in: %s. "
            "Set one from the Admin page (Set password).",
            len(passwordless),
            ", ".join(sorted(passwordless)),
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Check DB file state before initialization
    db_path = DATABASE_URL.replace("sqlite:///", "") if "sqlite" in DATABASE_URL else "unknown"
    try:
        import os.path as osp
        db_exists = osp.exists(db_path)
        db_size = osp.getsize(db_path) if db_exists else 0
        log.info(f"[lifespan] DB file: path={db_path}, exists={db_exists}, size={db_size} bytes")
    except Exception as e:
        log.warning(f"[lifespan] Could not check DB file state: {e}")

    # Ensure tables exist
    log.info("[lifespan] Creating tables via SQLModel.metadata.create_all()...")
    SQLModel.metadata.create_all(engine)
    log.info("[lifespan] Tables creation complete")

    _ensure_schema_upgrades()
    log.info("[lifespan] Schema upgrades applied")

    # Run initial seed if needed
    with Session(engine) as session:
        # Check actual DB state before seeding
        user_count = session.exec(select(User)).count() if hasattr(session.exec(select(User)), "count") else len(session.exec(select(User)).all())
        log.info(f"[lifespan] User count before seed: {user_count}")

        force_reseed = os.getenv("FORCE_RESEED", "false").lower() == "true"
        if force_reseed:
            log.info("[lifespan] FORCE_RESEED=true, re-seeding all data")
        seed_from_env(session, force=force_reseed)
        global HA_INTEGRATION_ENABLED
        from services import config as _config

        HA_INTEGRATION_ENABLED = ha_integration_enabled(session, _config.HA_URL)
        if not HA_INTEGRATION_ENABLED:
            log.info("[lifespan] Home Assistant integration is off (ha_url / HA_URL blank); its logins are not used")
        _warn_about_sign_in(session)
        await _ensure_default_settings(session)
        _apply_identity_runtime_settings(session)
        _migrate_api_key_material(session)
        _migrate_device_kinds(session)
        _migrate_unchosen_voices(session)
        _migrate_approved_apps(session)
        roles.seed_default_roles(session)
        family_synced = False
        auto_synced = False
        for existing in session.exec(select(User)).all():
            family_synced = roles.sync_family_role(session, existing) or family_synced
            auto_synced = roles.sync_auto_roles(session, existing) or auto_synced
        if family_synced or auto_synced:
            session.commit()
        household_account.ensure(session, _system_default_user(session))
    # Registered devices that stopped checking in are archived, and deleted a year later (device_archive.py).
    archive_task = asyncio.create_task(device_archive.run(engine), name="device-archive")
    # HomeHub's voice satellites, speakers and TVs, for assigning to people (hub_devices.py).
    hub_task = asyncio.create_task(hub_devices.run(engine), name="hub-devices")
    # Screen-time metrics: finalise yesterday after local midnight, so a
    # parent's page and the insights stay cheap and a missed telemetry day
    # remains visible. Reading the page recomputes today in any case.
    metrics_task = asyncio.create_task(
        screen_metrics.run(engine, _usage_for_metrics), name="screen-metrics"
    )
    # A service that was down when an account was deleted is retried here
    # until it confirms the person's data is gone.
    pending_purge_task = asyncio.create_task(user_purge.run(engine), name="pending-user-purges")
    try:
        yield
    finally:
        archive_task.cancel()
        hub_task.cancel()
        metrics_task.cancel()
        pending_purge_task.cancel()

from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(title="Jarvis OS Identity Service", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=IDENTITY_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(info_router)
# A key revoked by a sign-in reset is answered 401 {"code": "sign_in_reset"} (sign_in_reset.py).
sign_in_reset.install_handler(app)

# Dependencies

def get_session():
    with Session(engine) as session:
        yield session


def _api_key_prefix(key_value: str | None) -> str | None:
    if not key_value:
        return None
    return f"{key_value[:8]}..."


def _store_user_api_key(user: User, key_value: str | None) -> str | None:
    key_value = (key_value or "").strip() or None
    user.api_key_enc = encrypt(key_value) if key_value else None
    user.api_key_hash = digest_secret(key_value) if key_value else None
    user.api_key = None
    return key_value


def _get_user_api_key(user: User) -> str | None:
    return decrypt(user.api_key_enc) if user.api_key_enc else user.api_key


def _store_generated_api_key(record: APIKey, key_value: str | None) -> str | None:
    key_value = (key_value or "").strip() or None
    key_hash = digest_secret(key_value) if key_value else None
    record.key_hash = key_hash
    record.key_prefix = _api_key_prefix(key_value)
    record.key_value = key_hash
    return key_value


def _find_user_for_api_key(session: Session, key_value: str) -> User | None:
    if not key_value:
        return None
    key_hash = digest_secret(key_value)
    # During a Fernet key rotation a key hashed under the previous key is still
    # found (the hash is an HMAC keyed with FERNET_KEY) and re-hashed on this use.
    candidates = digest_candidates(key_value)

    api_key_obj = session.exec(select(APIKey).where(APIKey.key_hash.in_(candidates))).first() if candidates else None  # type: ignore[union-attr]
    if api_key_obj:
        if api_key_obj.key_hash != key_hash:
            _store_generated_api_key(api_key_obj, key_value)
            session.add(api_key_obj)
            session.commit()
            session.refresh(api_key_obj)
        log.info(f"[auth] API key lookup: matched by hash in APIKey table (user={api_key_obj.user.username})")
        return api_key_obj.user

    api_key_obj = session.exec(select(APIKey).where(APIKey.key_value == key_value)).first()
    if api_key_obj:
        if not api_key_obj.key_hash:
            _store_generated_api_key(api_key_obj, key_value)
            session.add(api_key_obj)
            session.commit()
            session.refresh(api_key_obj)
        log.info(f"[auth] API key lookup: matched by value in APIKey table (user={api_key_obj.user.username})")
        return api_key_obj.user

    user = session.exec(select(User).where(User.api_key_hash.in_(candidates))).first() if candidates else None  # type: ignore[union-attr]
    if user:
        if user.api_key_hash != key_hash:
            _store_user_api_key(user, key_value)
            session.add(user)
            session.commit()
            session.refresh(user)
        log.info(f"[auth] API key lookup: matched by hash in User table (user={user.username})")
        return user

    user = session.exec(select(User).where(User.api_key == key_value)).first()
    if user:
        if not user.api_key_hash:
            _store_user_api_key(user, key_value)
            session.add(user)
            session.commit()
            session.refresh(user)
        log.info(f"[auth] API key lookup: matched by value in User table (user={user.username})")
        return user

    log.warning("[auth] API key lookup: no match for provided key")
    return None


def _device_for_agent_key(session: Session, authorization: str | None) -> Device | None:
    """Resolve a Windows agent's device-scoped bearer key to its Device.

    The agent presents a key minted by an admin for one device only; it is not
    a user's API key and must never widen to one. Empty-mint devices never match.
    """
    if not authorization or not authorization.startswith("Bearer "):
        return None
    key = authorization.split(" ", 1)[1].strip()
    if not key:
        return None
    key_hash = digest_secret(key)
    if not key_hash:
        return None
    candidates = digest_candidates(key)
    device = session.exec(
        select(Device).where(Device.agent_key_hash.in_(candidates), Device.agent_key_hash != "")  # type: ignore[attr-defined]
    ).first()
    if device is None or device.revoked:
        return None
    if device.agent_key_hash != key_hash:
        # Hashed under the previous Fernet key (a rotation is under way): re-hash it now.
        device.agent_key_hash = key_hash
        session.add(device)
        session.commit()
        session.refresh(device)
    return device


def _device_for_caller(session: Session, authorization: str | None) -> Device | None:
    """The Device a presented agent key belongs to, if the header carries one.

    Routes that must report onto or about the exact machine (capabilities,
    no other PC's identifiers) call this alongside ``require_api_key``.
    """
    return _device_for_agent_key(session, authorization)


def _migrate_api_key_material(session: Session) -> None:
    dirty = False
    for user in session.exec(select(User)).all():
        if user.api_key and not user.api_key_hash:
            _store_user_api_key(user, user.api_key)
            session.add(user)
            dirty = True
    for key in session.exec(select(APIKey)).all():
        if key.key_value and not key.key_hash:
            _store_generated_api_key(key, key.key_value)
            session.add(key)
            dirty = True
    if dirty:
        session.commit()

def _matches_internal_secret(val: str | None) -> bool:
    if not val:
        return False
    expected = os.getenv("INTERNAL_SECRET", INTERNAL_SECRET)
    return bool(
        (expected and secret_matches(val, expected))
        or (INTERNAL_SECRET and secret_matches(val, INTERNAL_SECRET))
    )

def require_internal(x_internal_secret: str = Header(None, alias="X-Internal-Secret")):
    """Service-to-service only, and only via its own header.

    The secret used to be accepted as ``Authorization: Bearer <secret>`` too.
    That header is what every browser and phone sends their *own* key in, so
    the master secret could travel in the one header that gets logged, copied
    into a bug report and pasted into a curl example. It has its own header.
    """
    if _matches_internal_secret(x_internal_secret):
        return
    raise HTTPException(status_code=403, detail="Invalid internal token")

def require_admin_or_internal(
    authorization: str = Header(None),
    x_internal_secret: str = Header(None, alias="X-Internal-Secret"),
    session: Session = Depends(get_session)
):
    # Trust internal services, through their own header only - see
    # require_internal for why the secret is not accepted as a Bearer token.
    if _matches_internal_secret(x_internal_secret):
        return True

    # Otherwise a real administrator's own API key, which arrives as Bearer.
    # Check if user is admin via API key
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing authorization")

    token = authorization.split(" ")[1]
    user = _find_user_for_api_key(session, token)
    if not user:
        raise sign_in_reset.refusal(session, token)
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin access required")
    return True

@app.post("/api/users/{username}/password")
def admin_set_password(username: str, req: dict, request: Request, session: Session = Depends(get_session), admin: User = Depends(require_admin_or_internal)):
    new_password = req.get("new_password")
    if not new_password:
        raise HTTPException(status_code=400, detail="new_password is required")

    user = session.exec(select(User).where(User.username == username)).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    household_account.refuse_sign_in(user)
    user.password_hash = hash_password(new_password)
    # Rotate the session key, the same way changing your own password does.
    # Without this a reset left the old phone signed in and still reporting:
    # the whole point of a parent resetting a child's password is that the
    # device that had the old one stops working.
    _store_user_api_key(user, os.urandom(24).hex())
    session.add(user)
    session.commit()
    _audit(request, session, "user.password_reset", user.username, changes=[{"field": "password", "change": "changed", "secret": True}])
    return {"status": "SUCCESS", "message": f"Password for @{username} updated"}


@app.post("/api/admin/users/{username}/provision-accounts")
def admin_provision_accounts(
    username: str,
    request: Request,
    session: Session = Depends(get_session),
    admin_check: bool = Depends(require_admin_or_internal),
):
    """Trigger account provisioning for an existing user (admin only)."""
    target = session.exec(select(User).where(User.username == username.lower())).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    # Get the admin user for credential lookup (system default user if internal auth)
    admin_user = _system_default_user(session)

    def _resolve_ma(session: Session, user: User):
        granted = set(_granted_services(session, user.username))
        return _resolve_music_assistant(session, user, granted, may_provision=True)

    def _sync_ma_abs(session: Session, user: User):
        return _sync_user_ma_audiobookshelf(session, user, best_effort=True, remove_if_unconfigured=False)

    try:
        provisioning_results = onboarding.provision_new_user_accounts(
            session,
            target,
            admin=admin_user,
            raw_password=None,  # No raw password available for existing users
            resolve_ma_fn=_resolve_ma,
            sync_ma_abs_fn=_sync_ma_abs,
        )
        # Audit account provisioning if any service ran (status != 'skipped')
        ran_any = any(v.get("status") in ("created", "linked") for v in provisioning_results.values())
        if ran_any:
            changes = [
                {"field": f"provisioning.{svc}", "change": "set", "to": result.get("status")}
                for svc, result in provisioning_results.items()
                if result.get("status") in ("created", "linked")
            ]
            _audit(request, session, "user.accounts_provisioned", target.username, actor=admin_user, changes=changes)
    except Exception as exc:
        log.warning(f"[onboarding] Unexpected error during account provisioning for {target.username}: {exc}")
        provisioning_results = {"error": {"status": "error", "detail": str(exc)}}

    return {"username": target.username, "services": provisioning_results}


def require_api_key(authorization: str = Header(None), session: Session = Depends(get_session)) -> User:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing API Key")
    key = authorization.split(" ")[1]

    user = _find_user_for_api_key(session, key)
    if user:
        _require_active_account(user)
        return user
    # A Windows PC's agent key authenticates as the member the PC is assigned
    # to, with the administrator bit dropped: a device sitting on a desk is a
    # member's own credential minus the admin powers, never an admin route.
    device = _device_for_agent_key(session, authorization)
    if device and device.owner_username:
        owner = session.exec(select(User).where(User.username == device.owner_username)).first()
        if owner is not None:
            _require_active_account(owner)
            safe = User.model_validate(owner)
            safe.is_admin = False
            return safe
    # Say why (code sign_in_reset or api_key_invalid): the apps clear the key only on these.
    raise sign_in_reset.refusal(session, key)


# Push topics, notification preferences, UnifiedPush (docs/PUSH.md)
app.include_router(push.build_router(get_session, require_api_key, require_internal))

# Settings > Nearby & offline: the Bluetooth LE parts a person's phones run (a minor's set by their parents)
app.include_router(nearby_settings.build_router(
    get_session, require_api_key, lambda viewer, subject: _may_manage_screen_time(viewer, subject),
))

# Settings > Voice: keep my voice turns to help Jarvis hear me (a child's set by their parents)
app.include_router(wake_voice.build_router(
    get_session,
    require_api_key,
    require_internal,
    lambda viewer, subject: _may_manage_screen_time(viewer, subject),
))

# Assistant persona/character mode (a minor's set by their parents)
app.include_router(persona.build_router(
    get_session,
    require_api_key,
    require_internal,
    lambda *args, **kwargs: _audit(*args, **kwargs),
))

# Settings > Alarms: default snooze length and default wake music (used by every alarm surface)
app.include_router(alarm_settings.build_router(
    get_session,
    require_api_key,
    require_internal,
    lambda viewer, subject: _may_manage_screen_time(viewer, subject),
))

# Profile stats: the areas the family may see, and the admin's usage read (docs/PROFILE_STATS.md)
app.include_router(profile_sharing.build_router(get_session, require_api_key, require_internal))


def _require_admin_user(user: User = Depends(require_api_key)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")
    return user


# Sign everyone out and reset keys; the automated agents' test account (sign_in_reset.py).
# Registered before the /api/users/{username}/... routes so its fixed paths win.
sign_in_reset_router = sign_in_reset.build_router(
    get_session,
    _require_admin_user,
    lambda user, key: _store_user_api_key(user, key),
    lambda *args, **kwargs: _audit(*args, **kwargs),
)
app.include_router(sign_in_reset_router)

# Internal API

@app.post("/api/resolve", response_model=ResolvedCredentials)
def resolve_identity(req: ResolveRequest, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Downstream services call this to get decrypted credentials for a user.

    A request that names a user or presents a credential must resolve to that
    user. If it does not, this is a 401 -- it must never silently become the
    system default user, who is an administrator.

    A request with no identifier at all may ask for one of two explicit
    non-person identities:

    * ``anonymous`` -- no credentials at all, for an unauthenticated caller;
    * ``household`` -- the household's shared Home Assistant, media,
      audiobook, Nextcloud and Skylight credentials, with no administrator
      powers and no personal accounts. This is for kiosk and voice surfaces
      that need to control the house, not administer it.

    The one compatibility exception is a ``device_id`` that is genuinely
    assigned to more than one person: the device is real but cannot name a
    single speaker, so the household identity still answers.
    """
    if req.anonymous and req.household:
        raise HTTPException(
            status_code=400, detail="anonymous and household are mutually exclusive"
        )

    if not req.api_key and HOUSEHOLD_IDENTITY in (
        (req.rag_user or "").strip().lower(), (req.voice_id or "").strip().lower(),
    ):
        # Asked for by name (a timer or a reminder set by the household): the same limited identity.
        req = ResolveRequest(household=True)
    user = None
    log.debug(f"[resolve] Input: user_id={req.user_id}, api_key={'***' + req.api_key[-4:] if req.api_key and len(req.api_key) > 4 else req.api_key}, rag_user={req.rag_user}, voice_id={req.voice_id}, device_id={req.device_id}, anonymous={req.anonymous}, household={req.household}")

    # Resolve by user ID (integer primary key)
    if req.user_id is not None:
        user = session.exec(select(User).where(User.id == req.user_id)).first()
        if user:
            log.info(f"[resolve] Resolved by user_id={req.user_id}: user={user.username}")
        else:
            log.warning(f"[resolve] No user found for user_id={req.user_id}")

    # Resolve by API Key first (for OpenWebUI & UI clients)
    if not user and req.api_key is not None:
        user = _find_user_for_api_key(session, req.api_key)

    if not user and req.rag_user is not None:
        user = session.exec(select(User).where(User.username == req.rag_user.lower())).first()
        if user:
            log.info(f"[resolve] Resolved by rag_user={req.rag_user}: user={user.username}")
        else:
            log.warning(f"[resolve] No user found for rag_user={req.rag_user}")

    if not user and req.voice_id is not None:
        # Search for user by voice_id (username or biometric match)
        user = session.exec(select(User).where(User.username == req.voice_id.lower())).first()
        if user:
            log.info(f"[resolve] Resolved by voice_id={req.voice_id}: user={user.username}")
        else:
            log.warning(f"[resolve] No user found for voice_id={req.voice_id}")

    # A voice satellite (or another shared hub device) a spoken request came
    # from, when no voice was recognised: the person an admin assigned it to
    # (hub_devices.py). A shared or unknown satellite says nothing, and the
    # request goes on to the default user. A device stands in for a person it
    # cannot prove is speaking, so it never carries administrator powers.
    by_device = False
    if not user and req.voice_device:
        owner = hub_devices.owner_for(session, req.voice_device)
        if owner and owner.get("username"):
            user = session.exec(select(User).where(User.username == owner["username"])).first()
            by_device = user is not None
            if by_device:
                log.info(f"[resolve] Resolved by voice device {owner['device_key']}: user={owner['username']}")
        elif owner:
            assigned = owner.get("assigned_usernames") or []
            if len(assigned) > 1:
                log.info(
                    f"[resolve] Voice device {owner['device_key']} is assigned to {assigned}; "
                    "no confident speaker recognized, using the default account"
                )
            else:
                log.info(
                    f"[resolve] Voice device {owner['device_key']} is shared; "
                    "no confident speaker recognized, using the default account"
                )
        else:
            log.info(f"[resolve] Voice device {req.voice_device} is unknown; using the default account")

    device_known = False
    if not user and req.device_id is not None:
        # A device names its user only when exactly one person (other than
        # the household account) uses it; a shared one says nothing about
        # who is speaking. A device that is not assigned at all is not a
        # credential and must not silently become the administrator.
        assignments = _assignments_for(session, req.device_id)
        active = [a for a in assignments if not a.revoked]
        device_known = bool(active)
        users = {a.user.username: a.user for a in active if a.user and not a.user.is_system_default}
        if len(users) == 1:
            user = next(iter(users.values()))
            log.info(f"[resolve] Resolved by device_id={req.device_id}: user={user.username}")
        elif users:
            log.info(f"[resolve] Device {req.device_id} is shared by {sorted(users)}, not resolving by device")
        elif active:
            log.info(f"[resolve] Device {req.device_id} names no single user, skipping")
        else:
            log.warning(f"[resolve] No active device assignment found for device_id={req.device_id}")

    household = False
    if not user:
        unmatched = (
            req.user_id is not None
            or req.api_key is not None
            or req.rag_user is not None
            or req.voice_id is not None
            or (req.device_id is not None and not device_known)
        )
        if unmatched:
            log.warning("[resolve] Presented identity did not match a user; refusing fallback")
            raise HTTPException(status_code=401, detail="Invalid credentials")

        if req.anonymous:
            return ResolvedCredentials(user="anonymous", is_admin=False)

        # A real device shared by more than one person cannot name a speaker;
        # answer as the household, never as the administrator. An explicit
        # household request selects the same identity. Anything else is a
        # caller that failed to say who it is: refuse rather than inherit
        # administrator powers.
        shared_device = req.device_id is not None and device_known
        if not (req.household or shared_device):
            log.warning("[resolve] No identity and no household request; refusing default admin")
            raise HTTPException(status_code=401, detail="Identity required")

        household = True
        user = _system_default_user(session)
        if user is None:
            log.error("[resolve] No system default user found in database!")
            raise HTTPException(status_code=404, detail="No valid identity found")
        log.info(
            f"[resolve] Resolved household credentials from system default: user={user.username} "
            "(default-account fallback because no confident person identity was available)"
        )

    if not household:
        _require_active_account(user)

    # The household acts with the logins its own account holds (copies of the shared ones).
    house = household_account.account(session) if household else None
    login_owner = house or user

    # Per-service credential policy: the user's own credentials, else the
    # system default user's shared ones when an admin granted that service.
    granted = set(_granted_services(session, user.username))
    if granted:
        log.info(f"[resolve] {user.username} has shared-credential grants for: {sorted(granted)}")

    service_creds: dict[str, dict[str, str | None]] = {}
    credential_sources: dict[str, str] = {}
    shared_owner: str | None = None
    for service in SHARED_CREDENTIAL_SERVICES:
        if service == "audiobookshelf":
            values, source, owner = _resolve_audiobookshelf_creds(session, login_owner)
        else:
            values, source, owner = _resolve_service_creds(
                session, user if service == "music_assistant" else login_owner, service, granted)
        service_creds[service] = values
        credential_sources[service] = source
        if owner and shared_owner is None:
            shared_owner = owner

    ha = service_creds["home_assistant"]
    # Music Assistant has its own rules (their own server, else HomeHub's, with their own account on it).
    mass_res = _resolve_music_assistant(session, login_owner, granted)
    if house is not None and not mass_res.token:
        mass_res = _resolve_music_assistant(session, user, granted)
    mass = {"mass_url": mass_res.url, "mass_token": mass_res.token}
    abs_ = service_creds["audiobookshelf"]
    nextcloud = service_creds["nextcloud"]

    # Skylight is one shared system account, so every user logs in with the
    # configured system email, unless they configured an account of their own.
    if any((login_owner.skylight_url, login_owner.skylight_email, login_owner.skylight_pass_enc)):
        skylight_user: User | None = login_owner
        skylight_source = "own"
    else:
        default_owner = _system_default_user(session)
        skylight_user = default_owner
        skylight_source = "shared" if default_owner is not None and any(
            (default_owner.skylight_url, default_owner.skylight_email, default_owner.skylight_pass_enc)
        ) else "absent"
    credential_sources["skylight"] = skylight_source

    household_default: dict[str, dict[str, str | None]] = {}
    for service in HOUSEHOLD_DEFAULT_SERVICES:
        values, source = _resolve_household_default_creds(session, user, service)
        household_default[service] = values
        credential_sources[service] = source

    if household:
        # These are the system default's shared accounts, not the caller's own.
        credential_sources = {
            service: ("shared" if any(values.values()) else "absent")
            for service, values in service_creds.items()
        }
        credential_sources["skylight"] = (
            "shared" if skylight_source in ("own", "shared") else skylight_source
        )
        for service, values in household_default.items():
            credential_sources[service] = "household" if any(values.values()) else "absent"

    if mass_res.token:
        if household:
            credential_sources["music_assistant"] = "shared"
        elif mass_res.login == "granted":
            credential_sources["music_assistant"] = "granted"
        elif mass_res.login == "household":
            credential_sources["music_assistant"] = "household"
        else:
            credential_sources["music_assistant"] = "own"
    else:
        credential_sources["music_assistant"] = "absent"

    account_scope = FAMILY_ACCOUNT_SCOPE if household else str(getattr(user, "account_scope", FAMILY_ACCOUNT_SCOPE) or FAMILY_ACCOUNT_SCOPE)
    allowed_apps = [] if household else _normalize_allowed_apps(getattr(user, "allowed_apps", None))
    external_blocked = (account_scope == EXTERNAL_ACCOUNT_SCOPE)
    if external_blocked:
        # Fail closed: external accounts never receive household/LAN/Nextcloud/HomeHub/MailCow credentials.
        nextcloud = {"nextcloud_url": None, "nextcloud_user": None, "nextcloud_pass": None}
        ha = {"ha_url": None, "ha_token": None}
        abs_ = {"audiobookshelf_url": None, "audiobookshelf_user": None, "audiobookshelf_pass": None, "audiobookshelf_api_key": None}
        mass = {"mass_url": None, "mass_token": None}
        skylight_user = None
        skylight_source = "absent"
        household_default = {svc: {k: None for k in vals} for svc, vals in household_default.items()}
        credential_sources = {k: "absent" for k in credential_sources}

    if household:
        resolved_permissions: list[str] = (
            sorted(roles.user_permissions(session, house)) if house else sorted(HOUSEHOLD_TASKS))
        resolved_role_ids: list[int] = roles.user_role_ids(session, house) if house else []
        resolved_service_access: list[str] | None = roles.service_access(session, house) if house else None
    else:
        resolved_permissions = sorted(roles.user_permissions(session, user))
        resolved_role_ids = roles.user_role_ids(session, user)
        resolved_service_access = roles.service_access(session, user)

    log.info(
        f"[resolve] Returning credentials for user={user.username}, "
        f"credential_sources={credential_sources}, account_scope={account_scope}, "
        f"service_access={resolved_service_access}"
    )

    return ResolvedCredentials(
        user=HOUSEHOLD_IDENTITY if household else user.username,
        id=None if household else user.id,
        # External accounts can never be administrators; the validation on
        # create/update enforces it, and this keeps a bad row from escalating.
        is_admin=False if (household or by_device or external_blocked) else user.is_admin,
        is_minor=False if household else user.family_role in roles.MINOR_FAMILY_ROLES,
        family_role=None if household else user.family_role,
        account_scope=account_scope,
        allowed_apps=allowed_apps,
        permissions=resolved_permissions,
        service_access=resolved_service_access,
        role_ids=resolved_role_ids,
        identified_by="device" if by_device else None,
        api_key=None if household else (decrypt(user.api_key_enc) if user.api_key_enc else req.api_key),
        nextcloud_url=nextcloud["nextcloud_url"],
        nextcloud_user=nextcloud["nextcloud_user"],
        nextcloud_pass=nextcloud["nextcloud_pass"],
        ha_url=ha["ha_url"],
        ha_token=ha["ha_token"],
        github_url=None if household else user.github_url,
        github_user=None if household else user.github_user,
        github_token=None if household else (
            decrypt(user.github_token_enc) if user.github_token_enc else None
        ),
        gitlab_url=None if household else user.gitlab_url,
        gitlab_user=None if household else user.gitlab_user,
        gitlab_token=None if household else (
            decrypt(user.gitlab_token_enc) if user.gitlab_token_enc else None
        ),
        audiobookshelf_url=abs_["audiobookshelf_url"],
        audiobookshelf_user=abs_["audiobookshelf_user"],
        audiobookshelf_pass=abs_["audiobookshelf_pass"],
        audiobookshelf_api_key=abs_["audiobookshelf_api_key"],
        mailcow_url=None if (household or external_blocked) else user.mailcow_url,
        mailcow_api_key=None if (household or external_blocked) else (
            decrypt(user.mailcow_api_key_enc) if user.mailcow_api_key_enc else None
        ),
        mail_user=None if (household or external_blocked) else user.mail_user,
        mail_pass=None if (household or external_blocked) else (
            decrypt(user.mail_pass_enc) if user.mail_pass_enc else None
        ),
        mass_url=None if external_blocked else (mass["mass_url"] if mass_res.token else None),
        mass_token=None if external_blocked else mass["mass_token"],
        mass_server="absent" if external_blocked else mass_res.server,
        mass_user_id=None if external_blocked else mass_res.user_id,
        mass_error="External accounts cannot access household services" if external_blocked else mass_res.error,
        git_url=None if household else user.git_url,
        git_user=None if household else user.git_user,
        git_token=None if household else (
            decrypt(user.git_token_enc) if user.git_token_enc else None
        ),
        # Protected-branch patterns reach the workspace runtime through here
        # (services/workspace_runtime/main.py reads identity["forbidden_branches"]).
        forbidden_branches=[] if household else forbidden_branch_list(user.forbidden_branches),
        huggingface_token=None if household else (
            decrypt(user.huggingface_token_enc) if user.huggingface_token_enc else None
        ),
        instagram_account_id=None if household else user.instagram_account_id,
        instagram_access_token=None if household else (
            decrypt(user.instagram_access_token_enc) if user.instagram_access_token_enc else None
        ),
        facebook_page_id=None if household else user.facebook_page_id,
        facebook_access_token=None if household else (
            decrypt(user.facebook_access_token_enc) if user.facebook_access_token_enc else None
        ),
        threads_user_id=None if household else user.threads_user_id,
        threads_access_token=None if household else (
            decrypt(user.threads_access_token_enc) if user.threads_access_token_enc else None
        ),
        malwarebazaar_key=household_default[abuse_ch.SERVICE][abuse_ch.FIELD],
        book_metadata=book_metadata_for(session, user),
        skylight_url=skylight_user.skylight_url if skylight_user else None,
        skylight_email=(skylight_user.skylight_email if skylight_user else None) or user.username,
        skylight_pass=(
            decrypt(skylight_user.skylight_pass_enc)
            if skylight_user and skylight_user.skylight_pass_enc
            else None
        ),
        skylight_enabled=user.skylight_enabled,
        # None is Jarvis's own voice; the household has none of its own.
        preferred_tts_voice=None if household else (user.preferred_tts_voice or None),
        language=None if household else (user.language or None),
        persona=None if household else (user.persona or None),
        reading_level=None if household else (user.reading_level or None),
        calendar_settings={} if household else _load_calendar_settings(session, user.username),
        credential_sources=credential_sources,
        shared_credential_owner=user.username if household else shared_owner,
    )


def _load_calendar_settings(session: Session, username: str) -> dict:
    row = session.exec(
        select(UserCalendarSetting).where(UserCalendarSetting.username == username)
    ).first()
    if row and row.data:
        try:
            data = json.loads(row.data)
        except (ValueError, TypeError):
            return {}
        return _runtime_calendar_settings(data)
    return {}


#: Private-calendar connector kinds the execution calendar service understands.
#: Mirrors CALDAV_PRESETS in services/execution/calendar_connectors.py; kept
#: here as a plain list so Identity does not import the execution package.
#: (Outlook/Graph is an optional follow-up provider, not yet a connector kind.)
CALENDAR_CONNECTOR_KINDS = ("nextcloud", "mailcow", "sogo", "caldav")


def _runtime_calendar_settings(data: dict) -> dict:
    """The stored calendar settings with private-connector passwords decrypted.

    This is the runtime shape handed to the execution service: each
    ``private_calendars`` entry carries its plaintext ``password`` again (the
    stored form keeps only the encrypted ``password_enc``). Anything else is
    passed through untouched.
    """
    out = dict(data or {})
    entries = out.get("private_calendars")
    if isinstance(entries, list):
        runtime: list = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            rt = {k: v for k, v in entry.items() if k != "password_enc"}
            password = decrypt(entry.get("password_enc"))
            if password:
                rt["password"] = password
            runtime.append(rt)
        out["private_calendars"] = runtime
    return out


def _public_calendar_settings(data: dict) -> dict:
    """The stored calendar settings for the owner's own UI: never a password.

    ``private_calendars`` entries expose ``has_password`` instead of the
    encrypted blob (and any legacy plaintext ``password`` is stripped), so the
    settings page can round-trip an entry without re-sending its secret.
    """
    out = dict(data or {})
    entries = out.get("private_calendars")
    if isinstance(entries, list):
        public: list = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            pub = {k: v for k, v in entry.items() if k not in ("password_enc", "password")}
            pub["has_password"] = bool(entry.get("password_enc") or entry.get("password"))
            public.append(pub)
        out["private_calendars"] = public
    return out


def _seal_private_calendars(value, existing: list) -> list:
    """Validate incoming ``private_calendars`` and seal passwords for storage.

    Each entry is ``{kind, base_url, username, password?, read_only?, label?}``.
    The password is encrypted into ``password_enc`` and the plaintext is never
    stored. An entry that omits ``password`` keeps the stored secret of the
    existing entry with the same kind/base_url/username; a brand-new entry
    without a password is refused (fail fast, no silent placeholder).
    """
    if not isinstance(value, list):
        raise HTTPException(
            status_code=422,
            detail="private_calendars must be a list of {kind, base_url, username, password, read_only} entries",
        )
    existing_by_key = {}
    for old in existing:
        if isinstance(old, dict):
            key = (
                str(old.get("kind") or "").strip().lower(),
                str(old.get("base_url") or "").strip().rstrip("/"),
                str(old.get("username") or "").strip().lower(),
            )
            existing_by_key[key] = old
    out: list = []
    for idx, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise HTTPException(status_code=422, detail=f"private_calendars[{idx}] must be an object")
        kind = str(entry.get("kind") or "").strip().lower() or "caldav"
        if kind not in CALENDAR_CONNECTOR_KINDS:
            raise HTTPException(
                status_code=422,
                detail=f"private_calendars[{idx}].kind must be one of {', '.join(CALENDAR_CONNECTOR_KINDS)}",
            )
        base_url = str(entry.get("base_url") or "").strip()
        username = str(entry.get("username") or "").strip()
        if not (base_url and username):
            raise HTTPException(
                status_code=422,
                detail=f"private_calendars[{idx}] needs base_url and username (the calendar host and account are configured per user, never assumed)",
            )
        if not base_url.lower().startswith(("http://", "https://")):
            raise HTTPException(
                status_code=422,
                detail=f"private_calendars[{idx}].base_url must start with http:// or https://",
            )
        read_only = entry.get("read_only", False)
        if not isinstance(read_only, bool):
            raise HTTPException(status_code=422, detail=f"private_calendars[{idx}].read_only must be true or false")
        stored: dict = {"kind": kind, "base_url": base_url, "username": username, "read_only": read_only}
        label = str(entry.get("label") or "").strip()
        if label:
            stored["label"] = label[:80]
        password = entry.get("password")
        if isinstance(password, str) and password.strip():
            stored["password_enc"] = encrypt(password.strip())
        else:
            # Round-trip from the settings page: an entry that omits its
            # password keeps the secret already stored for that account.
            key = (kind, base_url.rstrip("/"), username.lower())
            old = existing_by_key.get(key) or {}
            plaintext = decrypt(old.get("password_enc")) if old.get("password_enc") else (
                str(old["password"]) if old.get("password") else None
            )
            if not plaintext:
                raise HTTPException(
                    status_code=422,
                    detail=f"private_calendars[{idx}] needs a password (none stored for that account)",
                )
            stored["password_enc"] = encrypt(plaintext)
        out.append(stored)
    return out


def _validate_ical_feed_visibility(value) -> dict:
    """Per-feed visibility map: feed URL (or index as a string) -> bool."""
    if not isinstance(value, dict):
        raise HTTPException(status_code=422, detail="ical_feed_visibility must be an object mapping feed URL to true/false")
    out: dict = {}
    for key, val in value.items():
        if not isinstance(val, bool):
            raise HTTPException(status_code=422, detail=f"ical_feed_visibility[{key!r}] must be true or false")
        out[str(key)] = val
    return out


def normalize_abs_url(value: str | None) -> str | None:
    """The Audiobookshelf server root, however it was pasted.

    ABS logs in at ``{root}/login`` and serves its API at ``{root}/api/...``,
    so a URL saved with ``/api`` or ``/login`` on the end (or a trailing slash)
    breaks every call built from it. A path prefix such as
    ``https://host/audiobookshelf`` is a real deployment and is kept.
    """
    if not value:
        return value
    url = value.strip().rstrip("/")
    for suffix in ("/login", "/api"):
        if url.lower().endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
    return url or None


def _apply_identity_runtime_settings(session: Session) -> None:
    """Apply Identity-stored settings that Identity itself reads at runtime."""
    global HOUSEHOLD_PHONE_COUNTRY_CODE
    from services import config as _config

    rows = {
        row.key: (row.value or "").strip()
        for row in session.exec(
            select(GlobalSetting).where(
                GlobalSetting.key.in_(
                    ["household_phone_country_code", "ha_url_redirects", "jarvis_host"]
                )
            )
        ).all()
    }
    phone_cc = rows.get("household_phone_country_code", "").lstrip("+")
    if phone_cc and phone_cc.isdigit() and 1 <= len(phone_cc) <= 3:
        HOUSEHOLD_PHONE_COUNTRY_CODE = phone_cc
        _config.HOUSEHOLD_PHONE_COUNTRY_CODE = phone_cc
    redirects_val = rows.get("ha_url_redirects", "")
    if redirects_val:
        _config.HA_URL_REDIRECTS = redirects_val
    jarvis_host = rows.get("jarvis_host", "").rstrip("/")
    if jarvis_host:
        _config.JARVIS_HOST = jarvis_host
        if jarvis_host != "*" and jarvis_host not in IDENTITY_CORS_ORIGINS:
            IDENTITY_CORS_ORIGINS.append(jarvis_host)


def _coerce_profile_value(key: str, value):
    """Normalize a profile update field without nulling valid falsy values.

    Booleans like False must stay False (NOT NULL columns). Only blank optional
    strings become None; display_name keeps "" so UserRead validation passes.
    """
    if isinstance(value, str):
        value = value.strip()
        if value == "" and key != "display_name":
            return None
        if key == "audiobookshelf_url":
            return normalize_abs_url(value)
        if key == "phone_number":
            number = normalize_phone(value, HOUSEHOLD_PHONE_COUNTRY_CODE)
            if number is None:
                hint = "" if HOUSEHOLD_PHONE_COUNTRY_CODE else " with its country code (+1 ...)"
                raise HTTPException(status_code=422, detail=f"phone_number must be a phone number{hint}")
            return number
        return value
    if key == "forbidden_branches" and isinstance(value, list):
        # A JSON array string on the User row (UserWidget.pinned_devices does
        # the same); an empty list is explicit and clears the patterns.
        return json.dumps([str(item).strip() for item in value if str(item).strip()])
    return value

START_TIME = time.time()

@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "identity",
        "git_sha": os.getenv("GIT_SHA", "unknown"),
        "start_time": START_TIME
    }

# Public/Admin API

@app.get("/api/users/me", response_model=UserRead)
def get_me(user: User = Depends(require_api_key), session: Session = Depends(get_session)):
    me = _user_read(session, user)
    me.skylight_status = skylight_status(session, user)
    me.abuse_ch_status = abuse_ch_status(session, user)
    me.book_metadata_status = book_metadata.public(book_metadata_for(session, user))
    return me


# username -> (password hash it was computed against, result). Keyed on the hash
# so a password change invalidates it without a restart, and so the expensive
# PBKDF2 comparison happens once per account rather than on every account list.
_PLACEHOLDER_PASSWORD_CACHE: dict[str, tuple[str, bool]] = {}


def _uses_seeded_password(user: User) -> bool:
    """Whether this account still signs in with DEFAULT_ADMIN_PASSWORD."""
    stored = user.password_hash or ""
    if not stored:
        return False
    cached = _PLACEHOLDER_PASSWORD_CACHE.get(user.username)
    if cached and cached[0] == stored:
        return cached[1]
    raw = _admin_password_from_env()
    result = bool(raw) and verify_password(raw, stored)
    _PLACEHOLDER_PASSWORD_CACHE[user.username] = (stored, result)
    return result


def _user_read(session: Session, user: User) -> UserRead:
    """A user as the API shows them, with their roles and what those allow."""
    read = UserRead.model_validate(user)
    read.has_password = bool(user.password_hash)
    read.is_household = household_account.is_household(user)
    read.has_default_password = _uses_seeded_password(user)
    read.family_role = user.family_role if user.family_role in roles.FAMILY_ROLES else "other"
    read.mother_username = user.mother_username or None
    read.is_minor = read.family_role in roles.MINOR_FAMILY_ROLES
    read.sharing_locked = read.is_minor
    read.role_ids = roles.user_role_ids(session, user)
    read.permissions = sorted(roles.user_permissions(session, user))
    return read


def skylight_status(session: Session, user: User) -> str:
    """Whether Skylight works for this user.

    Skylight is one household account kept on the system user (ID 1, the same
    account execution logs in with); each user can only switch it on or off
    for themselves. A normal user's own skylight_url is therefore always
    empty, which is why the account page showed everyone but the admin as
    "not linked".
    """
    system = session.get(User, 1)
    if not (system and system.skylight_email and system.skylight_pass_enc):
        return "not_set_up"
    return "connected" if user.skylight_enabled else "off"


# profile pictures

AVATAR_MAX_BYTES = 1_500_000
#: The original a crop is cut from: shrunk on the device to at most 1600 px, so a few hundred kB.
AVATAR_ORIGINAL_MAX_BYTES = 4_000_000
# Valid avatar/persona IDs from avatarPresets.ts (must match frontend)
_AVATAR_PRESET_IDS = {
    "balaams-donkey", "jonahs-whale", "noahs-ark", "daniels-lion",
    "davids-slingshot", "goliath", "zacchaeus", "burning-bush",
    "samsons-hair", "josephs-coat", "loaves-fishes", "peters-rooster",
    "lost-sheep", "frog-plague", "locusts", "jericho", "jacobs-ladder",
    "elijahs-chariot", "manna", "mustard-seed", "red-sea",
    "star-bethlehem", "water-wine", "walking-water", "gideons-fleece",
    "ravens-delivery",
}
_AVATAR_PRESET = re.compile(r"^[a-z0-9-]{1,40}$")
_IMAGE_MAGIC = {
    b"\x89PNG\r\n\x1a\n": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"RIFF": "image/webp",
}


class AvatarChoice(BaseModel):
    preset: str


class PersonaChoice(BaseModel):
    persona: str


class AvatarCrop(BaseModel):
    """Which square of the original the picture is: its centre and zoom."""

    x: float = PydField(ge=0, le=1)
    y: float = PydField(ge=0, le=1)
    zoom: float = PydField(ge=1, le=8)


class AvatarUpload(BaseModel):
    #: A data URL ("data:image/png;base64,...") as a canvas or file reader makes it.
    data_url: str
    #: The whole photo it was cut from, so the crop can be changed later. Sent with a new photo;
    #: left out when only the crop of the kept original changed.
    original_url: str | None = None
    #: Where in the original the square was cut. With no original_url, the kept original stays.
    crop: AvatarCrop | None = None


def _image_type(data: bytes) -> str | None:
    for magic, mime in _IMAGE_MAGIC.items():
        if data.startswith(magic):
            if mime == "image/webp" and data[8:12] != b"WEBP":
                return None
            return mime
    return None


def _decoded_image(data_url: str, limit: int, limit_text: str) -> tuple[bytes, str]:
    """The bytes and type of a base64 data URL holding a PNG, JPEG or WebP picture."""
    head, _, payload = data_url.partition(",")
    if not head.startswith("data:") or ";base64" not in head:
        raise HTTPException(status_code=422, detail="Send the picture as a base64 data URL.")
    try:
        data = base64.b64decode(payload, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HTTPException(status_code=422, detail="That picture could not be read.") from exc
    if len(data) > limit:
        raise HTTPException(status_code=413, detail=f"That picture is too large; the limit is {limit_text}.")
    mime = _image_type(data)
    if mime is None:
        raise HTTPException(status_code=415, detail="Use a PNG, JPEG or WebP picture.")
    return data, mime


@app.put("/api/users/me/avatar", response_model=UserRead)
def choose_avatar(
    body: AvatarChoice,
    request: Request,
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
):
    """Pick one of the built-in pictures. An uploaded photo is kept until the
    user removes it, so switching back to it later needs no re-upload."""
    if not _AVATAR_PRESET.match(body.preset):
        raise HTTPException(status_code=422, detail="Unknown picture.")
    user.avatar = f"preset:{body.preset}"
    session.add(user)
    session.commit()
    session.refresh(user)
    _audit(request, session, "user.avatar", user.username, actor=user, note=f"preset {body.preset}")
    return get_me(user, session)


@app.post("/api/users/me/avatar/image", response_model=UserRead)
def upload_avatar(
    body: AvatarUpload,
    request: Request,
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
):
    """Keep an uploaded photo as the profile picture (PNG, JPEG or WebP).

    ``data_url`` is the square everyone sees. A new photo also sends the
    original and where the square sits in it, so the picture can be moved or
    zoomed later; changing only the crop sends the new square and crop and
    keeps the original. An upload with neither is a photo with no original to
    go back to.
    """
    data, mime = _decoded_image(body.data_url, AVATAR_MAX_BYTES, "1.5 MB")
    row = session.get(UserAvatarImage, user.username)
    original = original_mime = None
    if body.original_url is not None:
        original, original_mime = _decoded_image(body.original_url, AVATAR_ORIGINAL_MAX_BYTES, "4 MB")
    elif body.crop is not None:
        if row is None or row.original is None:
            raise HTTPException(status_code=409, detail="There is no original photo to crop again; upload the photo.")
        original, original_mime = row.original, row.original_mime
    if row is None:
        row = UserAvatarImage(username=user.username, mime=mime, data=data)
    row.mime, row.data, row.updated_at = mime, data, datetime.now(UTC)
    row.original, row.original_mime = original, original_mime
    row.crop = body.crop.model_dump_json() if body.crop is not None and original is not None else None
    session.add(row)
    user.avatar = f"upload:{int(time.time())}"
    session.add(user)
    session.commit()
    session.refresh(user)
    _audit(request, session, "user.avatar", user.username, actor=user, note=f"uploaded {mime}, {len(data)} bytes")
    return get_me(user, session)


@app.delete("/api/users/me/avatar", response_model=UserRead)
def remove_avatar(request: Request, user: User = Depends(require_api_key), session: Session = Depends(get_session)):
    """Back to initials; an uploaded photo is deleted, not just hidden."""
    row = session.get(UserAvatarImage, user.username)
    if row is not None:
        session.delete(row)
    user.avatar = None
    session.add(user)
    session.commit()
    session.refresh(user)
    _audit(request, session, "user.avatar", user.username, actor=user, note="removed")
    return get_me(user, session)


@app.put("/api/users/me/persona", response_model=UserRead)
def choose_persona(
    body: PersonaChoice,
    request: Request,
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
):
    """Pick an assistant persona/character mode. Empty string clears to default."""
    if body.persona and body.persona not in _AVATAR_PRESET_IDS:
        raise HTTPException(status_code=422, detail="Unknown persona.")
    user.persona = body.persona if body.persona else None
    session.add(user)
    session.commit()
    session.refresh(user)
    _audit(request, session, "user.persona", user.username, actor=user, note=f"persona {body.persona or 'default'}")
    return get_me(user, session)


@app.get("/api/users/me/avatar/source")
def avatar_source(user: User = Depends(require_api_key), session: Session = Depends(get_session)):
    """Your own uploaded photo's original and crop, to move or zoom the picture.

    With no original kept (a photo uploaded before originals were), the
    picture itself is the original, uncropped.
    """
    row = session.get(UserAvatarImage, user.username)
    if row is None:
        raise HTTPException(status_code=404, detail="No uploaded picture.")
    if row.original is None:
        image, mime, crop = row.data, row.mime, None
    else:
        image, mime, crop = row.original, row.original_mime or row.mime, json.loads(row.crop) if row.crop else None
    return {
        "original_url": f"data:{mime};base64,{base64.b64encode(image).decode()}",
        "crop": crop,
        "kept_original": row.original is not None,
    }


@app.get("/api/users/{username}/avatar/image")
def avatar_image(username: str, _viewer: User = Depends(require_api_key), session: Session = Depends(get_session)):
    """A family member's uploaded picture, for anyone signed in to the household."""
    row = session.get(UserAvatarImage, username)
    if row is None:
        raise HTTPException(status_code=404, detail="No uploaded picture.")
    return Response(content=row.data, media_type=row.mime, headers={"Cache-Control": "private, max-age=86400"})

async def _voice_signature_of(file: UploadFile) -> dict:
    """The upload's voice signature, computed by the execution service.

    The audio goes no further than this server: execution decodes it and runs
    the local model, and only the resulting vector comes back to be stored.
    """
    from services.config import EXECUTION_SVC_URL

    audio = await file.read()
    if not audio:
        raise HTTPException(status_code=400, detail="The recording is empty.")
    form = aiohttp.FormData()
    form.add_field("file", audio, filename=file.filename or "voice.webm",
                   content_type=file.content_type or "application/octet-stream")
    try:
        async with aiohttp.ClientSession() as client:
            resp = await client.post(
                f"{EXECUTION_SVC_URL}/voice/signature",
                data=form,
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=120.0),
            )
            body = await resp.json(content_type=None)
    except (TimeoutError, aiohttp.ClientError, ValueError) as e:
        log.error(f"[voice] signature service unavailable: {type(e).__name__}: {e}")
        raise HTTPException(status_code=502, detail="The voice signature service is unavailable right now.") from None
    if resp.status == 422:
        raise HTTPException(status_code=422, detail=body.get("detail") or "That recording could not be used.")
    if resp.status != 200 or body.get("model") != voice.MODEL:
        log.error(f"[voice] signature service answered {resp.status}: {str(body)[:200]}")
        raise HTTPException(status_code=502, detail="The voice signature service gave an unusable answer.")
    try:
        body["embedding"] = voice.valid_embedding(body.get("embedding"))
    except ValueError as e:
        raise HTTPException(status_code=502, detail=f"The voice signature service gave an unusable answer: {e}") from None
    return body


def _voice_profiles(session: Session) -> list[dict]:
    names = {
        u.username: (u.display_name or u.username, getattr(u, "family_role", None))
        for u in session.exec(select(User)).all()
    }
    return [
        {"username": row.username, "name": names[row.username][0], "role": names[row.username][1],
         "samples": voice.load_samples(row.samples)}
        for row in session.exec(select(VoiceSignature).where(VoiceSignature.model == voice.MODEL)).all()
        if row.username in names
    ]


def _voice_status(row: VoiceSignature | None) -> dict:
    samples = voice.load_samples(row.samples) if row and row.model == voice.MODEL else []
    return {
        "enrolled": len(samples) >= voice.MIN_SAMPLES,
        "samples": len(samples),
        "min_samples": voice.MIN_SAMPLES,
        "max_samples": voice.MAX_SAMPLES,
        "consistency": voice.consistency(samples),
        "model": voice.MODEL,
        "updated_at": row.updated_at.isoformat() if row and samples else None,
    }


#: How long satellite takes wait for their owner's approval before they are dropped.
VOICE_PENDING_DAYS = 7


def _pending_enrolments(session: Session, username: str) -> list[VoicePendingEnrolment]:
    """The person's satellite takes awaiting approval; expired ones are deleted."""
    cutoff = datetime.now(UTC) - timedelta(days=VOICE_PENDING_DAYS)
    live = []
    for row in session.exec(select(VoicePendingEnrolment).where(VoicePendingEnrolment.username == username)).all():
        created = row.created_at if row.created_at.tzinfo else row.created_at.replace(tzinfo=UTC)
        if created < cutoff or row.model != voice.MODEL:
            session.delete(row)
            continue
        live.append(row)
    session.commit()
    return live


def _pending_read(row: VoicePendingEnrolment) -> dict:
    return {
        "id": row.session,
        "satellite": row.satellite,
        "samples": len(voice.load_samples(row.samples)),
        "created_at": row.created_at.isoformat(),
    }


def _my_voice(session: Session, username: str) -> dict:
    return {
        **_voice_status(session.get(VoiceSignature, username)),
        "pending": [_pending_read(r) for r in _pending_enrolments(session, username)],
    }


@app.get("/api/users/me/voice")
def my_voice(user: User = Depends(require_api_key), session: Session = Depends(get_session)):
    """How far the caller's voice enrollment has got, and satellite takes awaiting their approval."""
    return _my_voice(session, user.username)


@app.post("/api/users/me/voice/pending/{pending_id}")
def approve_pending_voice(
    pending_id: str,
    request: Request,
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
):
    """Approve satellite takes taught for the caller: they join the caller's profile.

    Only the person they were taught for can approve them (anyone else gets a
    404, as if there were nothing).

    Regular enrolments: takes already in the profile are never evicted to make
    room. If the caller enrolled elsewhere meanwhile, the pending takes must
    sound like that profile and fill only free places.

    Shared satellite enrolments (``require_approval``): newly approved takes
    always survive, so they may displace the oldest existing enrolled samples
    (oldest without per-window partials evicted first). Auto-added samples keep
    their own cap and are never evicted by enrolled ones.
    """
    live = {r.session: r for r in _pending_enrolments(session, user.username)}
    row = live.get(pending_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No such voice recording is waiting for you.")
    pending = voice.load_samples(row.samples)
    profile = session.get(VoiceSignature, user.username)
    existing = voice.load_samples(profile.samples) if profile and profile.model == voice.MODEL else []
    if existing and pending:
        score = voice.cosine(voice.centroid(pending), voice.centroid(existing))
        if score < voice.CONSISTENCY_FLOOR:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Those recordings do not sound like your voice profile (similarity {score:.2f}). "
                    "Discard them, or erase your profile first if it was not you."
                ),
            )
    enrolled = [x for x in existing if x.get("source") != voice.AUTO_SOURCE]
    if row.require_approval:
        # Shared satellite: newly approved takes always survive, so they may
        # displace the oldest existing enrolled samples (oldest without
        # partials evicted first). Auto-added samples keep their own cap and
        # are never evicted by enrolled ones.
        added = list(pending)[: voice.MAX_SAMPLES]
        room = voice.MAX_SAMPLES - len(added)
        kept_existing = []
        if room > 0:
            ranked = sorted(
                enrolled,
                key=lambda s: (bool(s.get("partials")), s.get("recorded_at") or ""),
            )
            kept_existing = ranked[-room:]
        auto = [x for x in existing if x.get("source") == voice.AUTO_SOURCE]
        samples = kept_existing + added + auto
    else:
        # Regular enrolment: never evict samples already in the profile;
        # pending takes fill only free places.
        added = pending[:max(0, voice.MAX_SAMPLES - len(enrolled))]
        samples = voice.trim(existing + added)
    if profile is None:
        profile = VoiceSignature(username=user.username, model=voice.MODEL)
    profile.model = voice.MODEL
    profile.samples = json.dumps(samples)
    profile.updated_at = datetime.now(UTC)
    session.add(profile)
    user.voice_fingerprint = voice.fingerprint(samples) if len(samples) >= voice.MIN_SAMPLES else None
    session.add(user)
    satellite = row.satellite
    session.delete(row)
    session.commit()
    _audit(request, session, "user.voice_enroll", user.username, actor=user,
           changes=[{"field": "voice_samples", "change": str(len(samples))}],
           note=f"approved {len(added)} of {len(pending)} takes from {satellite or 'a voice satellite'}")
    log.info(f"[voice] {user.username} approved {len(added)} satellite takes ({len(samples)} samples now)")
    _voice_profiles_changed(f"{user.username}: approved {len(added)} satellite takes")
    return {"status": "SUCCESS", "added": len(added), **_my_voice(session, user.username)}


@app.delete("/api/users/me/voice/pending/{pending_id}")
def discard_pending_voice(
    pending_id: str,
    request: Request,
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
):
    """Discard satellite takes taught for the caller without using them."""
    row = session.get(VoicePendingEnrolment, pending_id)
    if row is None or row.username != user.username:
        raise HTTPException(status_code=404, detail="No such voice recording is waiting for you.")
    satellite = row.satellite
    session.delete(row)
    session.commit()
    _audit(request, session, "user.voice_pending_discard", user.username, actor=user,
           note=f"discarded takes from {satellite or 'a voice satellite'}")
    return {"status": "SUCCESS", **_my_voice(session, user.username)}


@app.post("/api/users/me/enroll")
async def enroll_voice(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
):
    """Add one recording to the caller's voice profile.

    A take that does not sound like the person's earlier takes is refused
    rather than averaged in: a profile polluted by someone else's voice (or a
    noisy room) would make every later identification less certain.
    """
    signature = await _voice_signature_of(file)
    row = session.get(VoiceSignature, user.username)
    samples = voice.load_samples(row.samples) if row and row.model == voice.MODEL else []
    if samples:
        score = voice.cosine(signature["embedding"], voice.centroid(samples))
        if score < voice.CONSISTENCY_FLOOR:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"That take does not sound like your earlier ones (similarity {score:.2f}). "
                    "Record again somewhere quiet, or start over if the earlier takes were not you."
                ),
            )
    samples.append({
        "embedding": signature["embedding"],
        "speech_seconds": signature.get("speech_seconds"),
        "snr_db": signature.get("snr_db"),
        "recorded_at": datetime.now(UTC).isoformat(),
    })
    samples = voice.trim(samples)
    if row is None:
        row = VoiceSignature(username=user.username, model=voice.MODEL)
    row.model = voice.MODEL
    row.samples = json.dumps(samples)
    row.updated_at = datetime.now(UTC)
    session.add(row)
    user.voice_fingerprint = voice.fingerprint(samples) if len(samples) >= voice.MIN_SAMPLES else None
    session.add(user)
    session.commit()
    _audit(request, session, "user.voice_enroll", user.username, actor=user,
           changes=[{"field": "voice_samples", "change": str(len(samples))}])
    log.info(f"[voice] {user.username} enrolled sample {len(samples)} ({signature.get('speech_seconds')}s of speech)")
    _voice_profiles_changed(f"{user.username}: enrolled sample {len(samples)}")
    return {"status": "SUCCESS", "speech_seconds": signature.get("speech_seconds"), "snr_db": signature.get("snr_db"),
            **_voice_status(row)}


@app.delete("/api/users/me/voice")
def forget_my_voice(request: Request, user: User = Depends(require_api_key), session: Session = Depends(get_session)):
    """Erase the caller's voice profile entirely."""
    row = session.get(VoiceSignature, user.username)
    if row is not None:
        session.delete(row)
    for pending in session.exec(
        select(VoicePendingEnrolment).where(VoicePendingEnrolment.username == user.username)
    ).all():
        session.delete(pending)
    user.voice_fingerprint = None
    session.add(user)
    session.commit()
    _audit(request, session, "user.voice_forget", user.username, actor=user,
           changes=[{"field": "voice_samples", "change": "cleared"}])
    _voice_profiles_changed(f"{user.username}: voice profile erased")
    return {"status": "SUCCESS", **_voice_status(None), "pending": []}


@app.post("/api/users/me/voice/check")
async def check_my_voice(
    file: UploadFile = File(...),
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
):
    """Say something and see who the household thinks is talking.

    Scored against everyone enrolled, exactly as identification does, so a
    pass here means the caller would be recognised rather than merely that
    they resemble their own profile.
    """
    profiles = _voice_profiles(session)
    if not any(p["username"] == user.username and len(p["samples"]) >= voice.MIN_SAMPLES for p in profiles):
        raise HTTPException(status_code=409, detail=f"Record at least {voice.MIN_SAMPLES} samples before testing.")
    signature = await _voice_signature_of(file)
    calibration = _voice_calibration(session, profiles)
    result = voice.decide(
        voice.rank(signature["embedding"], profiles),
        calibration["threshold"],
        calibration["margin"],
        calibration.get("relative"),
        calibration.get("thresholds"),
    )
    return {**result, "is_me": result["matched_username"] == user.username}


class VoiceIdentifyRequest(BaseModel):
    embedding: list[float]
    #: The probe's own windows, when the caller kept them: a short or quiet command
    #: is one or two windows, and the mean of them is what scores badly.
    partials: list[list[float]] | None = None
    model: str = voice.MODEL
    threshold: float | None = None


class VoiceLearnRequest(BaseModel):
    username: str
    embedding: list[float]
    partials: list[list[float]] | None = None
    speech_seconds: float | None = None
    model: str = voice.MODEL


@app.post("/api/voice/learn", dependencies=[Depends(require_internal)])
def learn_voice(request: Request, req: VoiceLearnRequest, session: Session = Depends(get_session)):
    """Add a confidently recognised command to an enrolled profile (internal).

    The speech-to-text proxy calls this only while that person has an open
    learning session. A take is still checked against the profile they already
    have, so a misheard command or a television in the background is refused
    rather than averaged in.
    """
    if req.model != voice.MODEL:
        raise HTTPException(status_code=422, detail=f"Signatures are {voice.MODEL}, not {req.model}.")
    try:
        embedding = voice.valid_embedding(req.embedding)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    row = session.get(VoiceSignature, req.username)
    samples = voice.load_samples(row.samples) if row and row.model == voice.MODEL else []
    if len(samples) < voice.MIN_SAMPLES:
        raise HTTPException(
            status_code=409,
            detail="That voice does not have an enrolled profile yet; record the first samples in Settings.",
        )
    score = voice.cosine(embedding, voice.centroid(samples))
    if score < voice.CONSISTENCY_FLOOR:
        raise HTTPException(
            status_code=422,
            detail=f"That take does not sound like the enrolled voice (similarity {score:.2f}).",
        )
    if max(voice.cosine(embedding, s["embedding"]) for s in samples) >= voice.DUPLICATE_SAMPLE:
        return {"status": "SKIPPED", "reason": "already known", **_voice_status(row)}
    samples.append({
        "embedding": embedding,
        "partials": voice.valid_partials(req.partials),
        "speech_seconds": req.speech_seconds,
        "recorded_at": datetime.now(UTC).isoformat(),
        "source": "learned",
    })
    samples = voice.trim(samples)
    row.model = voice.MODEL
    row.samples = json.dumps(samples)
    row.updated_at = datetime.now(UTC)
    session.add(row)
    user = session.exec(select(User).where(User.username == req.username)).first()
    if user is not None:
        user.voice_fingerprint = voice.fingerprint(samples) if len(samples) >= voice.MIN_SAMPLES else None
        session.add(user)
    session.commit()
    _audit(request, session, "user.voice_learn", req.username, note=f"learned sample {len(samples)}")
    log.info(f"[voice] learned sample {len(samples)} for {req.username} ({req.speech_seconds}s of speech)")
    _voice_profiles_changed(f"{req.username}: learned sample {len(samples)}")
    return {"status": "STORED", "speech_seconds": req.speech_seconds, **_voice_status(row)}


class VoiceEnrollRequest(BaseModel):
    username: str
    embedding: list[float]
    speech_seconds: float | None = None
    model: str = voice.MODEL
    #: The teaching session the take belongs to (services/common/voice_enroll).
    session: str
    #: The satellite it was spoken at, for the audit trail.
    satellite: str | None = None
    #: When true (enrolling from a shared satellite), stage every take in
    #: ``VoicePendingEnrolment`` awaiting the owner's approval instead of writing
    #: it straight to the profile - even when the person already has one.
    require_approval: bool = False
    #: Per-window vectors the proxy kept for this take, preserved with the sample
    #: so they can later be used for matching (``voice.valid_partials``).
    partials: list[list[float]] | None = None


@app.post("/api/voice/enroll", dependencies=[Depends(require_internal)])
def enroll_voice_from_satellite(request: Request, req: VoiceEnrollRequest, session: Session = Depends(get_session)):
    """A take spoken at the person's own voice satellite (internal).

    The gateway calls this during a teaching session it opened for the one
    person the satellite is assigned to. Nothing proves who is speaking at a
    satellite, so a take is never simply added to that person's profile:

    * The person has a voice profile: the session's first take must sound
      like it (``CONSISTENCY_FLOOR``, the same check as every other take), and
      each later take like the session's earlier ones. Those takes are the
      person's and are stored (``STORED``).
    * The person has none: the takes are held apart, in
      ``VoicePendingEnrolment`` (``PENDING``), until the person approves them
      from their own signed-in app. Nothing in a profile is touched or evicted.

    When ``require_approval`` is true (a shared satellite), every take is staged
    in ``VoicePendingEnrolment`` awaiting approval - even if the person already
    has a voice profile - so nobody at a shared speaker can overwrite it without
    the owner tapping Approve in their own app.

    Either way someone else stepping in halfway is refused (422).
    """
    if req.model != voice.MODEL:
        raise HTTPException(status_code=422, detail=f"Signatures are {voice.MODEL}, not {req.model}.")
    try:
        embedding = voice.valid_embedding(req.embedding)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if not req.session.strip():
        raise HTTPException(status_code=422, detail="A teaching session is required.")
    user = session.exec(select(User).where(User.username == req.username)).first()
    if user is None:
        raise HTTPException(status_code=404, detail="No such person.")
    take = {
        "embedding": embedding,
        "speech_seconds": req.speech_seconds,
        "recorded_at": datetime.now(UTC).isoformat(),
        "source": "satellite",
        "session": req.session,
        "partials": voice.valid_partials(req.partials),
    }
    pending = session.get(VoicePendingEnrolment, req.session)
    if pending is not None and pending.username != req.username:
        raise HTTPException(status_code=409, detail="That teaching session belongs to someone else.")
    row = session.get(VoiceSignature, req.username)
    samples = voice.load_samples(row.samples) if row and row.model == voice.MODEL else []

    if not req.require_approval and row is not None and samples and pending is None:
        this_session = [s for s in samples if s.get("session") == req.session]
        reference, against = (this_session, "the earlier ones") if this_session else (samples, "your voice profile")
        score = voice.cosine(embedding, voice.centroid(reference))
        if score < voice.CONSISTENCY_FLOOR:
            raise HTTPException(
                status_code=422,
                detail=f"That take does not sound like {against} (similarity {score:.2f}).",
            )
        samples = voice.trim([*samples, take])
        row.model = voice.MODEL
        row.samples = json.dumps(samples)
        row.updated_at = datetime.now(UTC)
        session.add(row)
        user.voice_fingerprint = voice.fingerprint(samples) if len(samples) >= voice.MIN_SAMPLES else None
        session.add(user)
        session.commit()
        _audit(request, session, "user.voice_enroll", req.username,
               changes=[{"field": "voice_samples", "change": str(len(samples))}],
               note=f"taught at {req.satellite or 'a voice satellite'}, matched the profile")
        log.info(
            f"[voice] {req.username} taught sample {len(samples)} at {req.satellite or 'a satellite'} "
            f"({req.speech_seconds}s of speech)"
        )
        _voice_profiles_changed(f"{req.username}: taught sample {len(samples)}")
        return {"status": "STORED", "speech_seconds": req.speech_seconds, **_voice_status(row)}

    held = voice.load_samples(pending.samples) if pending else []
    if held:
        score = voice.cosine(embedding, voice.centroid(held))
        if score < voice.CONSISTENCY_FLOOR:
            raise HTTPException(
                status_code=422,
                detail=f"That take does not sound like the earlier ones (similarity {score:.2f}).",
            )
    held = [*held, take][-voice.MAX_SAMPLES:]
    if pending is None:
        pending = VoicePendingEnrolment(session=req.session, username=req.username,
                                        satellite=req.satellite, model=voice.MODEL,
                                        require_approval=req.require_approval)
    pending.samples = json.dumps(held)
    pending.require_approval = req.require_approval
    pending.updated_at = datetime.now(UTC)
    session.add(pending)
    session.commit()
    _audit(request, session, "user.voice_pending", req.username,
           note=f"take {len(held)} held for approval, taught at {req.satellite or 'a voice satellite'}")
    log.info(f"[voice] {req.username}: take {len(held)} at {req.satellite or 'a satellite'} held for approval")
    return {
        "status": "PENDING",
        "speech_seconds": req.speech_seconds,
        "pending": _pending_read(pending),
        **_voice_status(row),
    }


@app.get("/api/internal/satellite-owner", dependencies=[Depends(require_internal)])
def internal_satellite_owner(entity_id: str, session: Session = Depends(get_session)):
    """Internal: the people a voice satellite is assigned to, and who a request there uses.

    The assignment is the satellite's hub device rows (hub_devices.py), set in
    Admin, Users & Devices. ``username`` is the sole assigned person when there
    is exactly one, else null; ``owners`` is how many people are assigned (0 for
    shared/unknown); ``assigned_usernames`` lists them all. (It used to read
    ``DeviceAssignment``, which is who may *control* an entity: every discovered
    entity is granted to the default user there, so a satellite looked
    "assigned" to the default user.)
    """
    owner = hub_devices.owner_for(session, entity_id)
    person = owner.get("username") if owner else None
    assigned = list(owner.get("assigned_usernames") or []) if owner else []
    return {
        "username": person,
        "name": owner.get("name") if person else None,
        "owners": len(assigned),
        "assigned_usernames": assigned,
        "device_key": owner.get("device_key") if owner else None,
        "room": owner.get("room") if owner else None,
        "known": owner is not None,
    }


@app.get("/api/internal/person-devices", dependencies=[Depends(require_internal)])
def internal_person_devices(person: str, session: Session = Depends(get_session)):
    """Internal: a family member, by the name someone said, and the hub devices assigned to them.

    Execution announces "to <person>" on these (hub_devices.person_devices). 404
    when the name is no one in the household.
    """
    found = hub_devices.person_devices(session, person)
    if found is None:
        raise HTTPException(status_code=404, detail="No one in the household by that name.")
    return found


CALIBRATION_SETTING = "voice_calibration"
_calibration_cache: dict[str, Any] = {}


def _voice_profiles_changed(reason: str) -> None:
    """Drop the in-process calibration after a profile changed.

    The stored ``GlobalSetting`` row is keyed on the enrolled samples, so another
    worker's change is still noticed on the next request; this only makes the
    process that made the change redo it straight away instead of on the next
    identification.
    """
    if _calibration_cache:
        _calibration_cache.clear()
        log.info(f"[voice] calibration invalidated: {reason}")


def _voice_calibration(session: Session, profiles: list[dict] | None = None) -> dict:
    """The household's calibrated threshold and margin (``voice.calibrate``).

    Made again, and stored in ``GlobalSetting`` for the admin page, whenever a
    profile has changed since the last one; otherwise read from memory. The
    result also carries a floor per person (``thresholds``), so the household
    number never has to be every voice's number.
    """
    profiles = _voice_profiles(session) if profiles is None else profiles
    key = voice.profiles_key(profiles)
    cached = _calibration_cache.get("value")
    if voice.calibration_is_current(cached, key):
        return cached
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == CALIBRATION_SETTING)).first()
    stored = None
    if row is not None:
        try:
            stored = json.loads(row.value or "{}")
        except ValueError:
            stored = None
    if voice.calibration_is_current(stored, key):
        _calibration_cache["value"] = stored
        return stored
    result = {**voice.calibrate(profiles), "calibrated_at": datetime.now(UTC).isoformat()}
    if row is None:
        row = GlobalSetting(key=CALIBRATION_SETTING, value="{}",
                            description="Voice recognition threshold and margin, calibrated on the enrolled voices")
    row.value = json.dumps(result)
    session.add(row)
    session.commit()
    _calibration_cache["value"] = result
    names = sorted(p["username"] for p in profiles if len(p["samples"]) >= voice.MIN_SAMPLES)
    personal = result.get("thresholds") or {}
    log.info(
        f"[voice] calibrated on {result['people']} enrolled voice(s) [{', '.join(names) or 'none'}]: "
        f"threshold {result['threshold']}, margin {result['margin']} ({result['status']}); "
        f"per person {', '.join(f'{u} {t}' for u, t in personal.items()) or 'none'}; "
        f"key {result['key']} v{result['version']}"
    )
    return result


@app.post("/api/voice/identify", dependencies=[Depends(require_internal)])
def identify_voice(req: VoiceIdentifyRequest, session: Session = Depends(get_session)):
    """Which enrolled family member a signature belongs to (internal).

    The threshold and margin are the household's calibrated ones
    (``_voice_calibration``) unless the caller names a threshold.
    """
    if req.model != voice.MODEL:
        raise HTTPException(status_code=422, detail=f"Signatures are {voice.MODEL}, not {req.model}.")
    try:
        embedding = voice.valid_embedding(req.embedding)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    if req.threshold is not None and not 0.0 < req.threshold <= 1.0:
        raise HTTPException(status_code=422, detail="threshold must be in (0, 1].")
    profiles = _voice_profiles(session)
    candidates = voice.rank(embedding, profiles, voice.valid_partials(req.partials))
    if not candidates:
        raise HTTPException(status_code=404, detail="Nobody has enrolled a voice yet.")
    calibration = _voice_calibration(session, profiles)
    threshold = req.threshold if req.threshold is not None else calibration["threshold"]
    return {
        **voice.decide(candidates, threshold, calibration["margin"], calibration.get("relative"),
                       calibration.get("thresholds")),
        "calibration": calibration["status"],
    }


class VoiceCandidateRequest(BaseModel):
    #: The hub entity the command was spoken at; identity looks up whom it is assigned to.
    satellite: str
    embedding: list[float]
    speech_seconds: float | None = None
    model: str = voice.MODEL


@app.post("/api/voice/candidate", dependencies=[Depends(require_internal)])
def offer_voice_candidate(request: Request, req: VoiceCandidateRequest, session: Session = Depends(get_session)):
    """A command heard at a satellite assigned to one person that was not
    recognised: kept as a candidate sample of their voice for an admin to review
    (internal; the gateway offers it).

    Identity decides who it would belong to from the satellite's own assignment,
    never from the caller. It is kept only when it passes ``voice.candidate_gate``
    (enough speech, close to that person's profile, nobody else closer) and is
    not a near-duplicate of one already waiting; at most ``voice.MAX_CANDIDATES``
    wait per person, the oldest going first. Nothing touches the profile until an
    admin approves it.
    """
    if req.model != voice.MODEL:
        raise HTTPException(status_code=422, detail=f"Signatures are {voice.MODEL}, not {req.model}.")
    try:
        embedding = voice.valid_embedding(req.embedding)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    device = hub_devices.owner_for(session, req.satellite)
    username = device.get("username") if device else None
    if not username:
        return {"status": "SKIPPED", "reason": "the satellite is not assigned to one person"}
    ok, why, ranked = voice.candidate_gate(embedding, username, _voice_profiles(session), req.speech_seconds)
    if not ok:
        return {"status": "SKIPPED", "reason": why}
    waiting = session.exec(
        select(VoiceCandidate).where(VoiceCandidate.username == username).order_by(VoiceCandidate.created_at)  # type: ignore[arg-type]
    ).all()
    for row in waiting:
        try:
            if voice.cosine(embedding, json.loads(row.embedding)) >= voice.DUPLICATE_SAMPLE:
                return {"status": "SKIPPED", "reason": "already waiting"}
        except (ValueError, TypeError):
            continue
    for row in waiting[: max(0, len(waiting) - voice.MAX_CANDIDATES + 1)]:
        session.delete(row)
    mine = next(c for c in ranked if c["username"] == username)
    others = [c for c in ranked if c["username"] != username]
    candidate = VoiceCandidate(
        username=username, model=voice.MODEL, embedding=json.dumps(embedding),
        speech_seconds=req.speech_seconds, score=mine["score"],
        runner_up=others[0]["score"] if others else None, satellite=req.satellite.strip()[:120],
    )
    session.add(candidate)
    session.commit()
    _audit(request, session, "user.voice_candidate", username,
           note=f"candidate sample from {device.get('label') or req.satellite} (score {mine['score']})")
    log.info(f"[voice] candidate sample for {username} from {device.get('device_key')} (score {mine['score']}, "
             f"{req.speech_seconds}s of speech)")
    return {"status": "PENDING", "id": candidate.id, "score": mine["score"]}


_new_voice_redis: Any = None


def _voice_redis() -> Any:
    """Redis for the anonymous new-voice clusters (``new_voices``); made once, short timeouts."""
    global _new_voice_redis
    if _new_voice_redis is None:
        import redis as _redis_sync

        from services.config import REDIS_URL as _REDIS_URL

        _new_voice_redis = _redis_sync.from_url(
            _REDIS_URL, decode_responses=True, socket_timeout=1.0, socket_connect_timeout=1.0
        )
    return _new_voice_redis


class NewVoiceRequest(BaseModel):
    #: The hub entity the command was spoken at.
    satellite: str
    embedding: list[float]
    speech_seconds: float | None = None
    model: str = voice.MODEL


@app.post("/api/voice/new_voice", dependencies=[Depends(require_internal)])
def heard_new_voice(req: NewVoiceRequest, session: Session = Depends(get_session)):
    """A command whose voice sounds like nobody enrolled (internal; the gateway asks).

    Identity checks that against its own profiles (``voice.new_voice_gate``), then
    counts it in an anonymous cluster for the satellite (``new_voices``, Redis, a
    week) and says whether to invite the speaker to be learned: at most once a day
    per voice and satellite. ``learn_here`` is true when "learn my voice" would work
    at this satellite (it is assigned to one person who has no voice profile yet).
    Nothing here makes or changes a profile; no signature is returned or logged.
    """
    if req.model != voice.MODEL:
        raise HTTPException(status_code=422, detail=f"Signatures are {voice.MODEL}, not {req.model}.")
    try:
        embedding = voice.valid_embedding(req.embedding)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None
    satellite = req.satellite.strip()[:120]
    if not satellite:
        raise HTTPException(status_code=422, detail="satellite is required")
    profiles = _voice_profiles(session)
    calibration = _voice_calibration(session, profiles)
    ok, why, best = voice.new_voice_gate(embedding, profiles, calibration["threshold"], req.speech_seconds)
    if not ok:
        return {"status": "SKIPPED", "reason": why, "new_voice": False, "ask": False}
    device = hub_devices.owner_for(session, satellite)
    device_key = (device or {}).get("device_key") or satellite
    label = (device or {}).get("label") or None
    try:
        seen = new_voices.heard(_voice_redis(), device_key, label, embedding)
    except Exception as e:  # the clusters are a courtesy: no Redis means no invitation, never an error
        log.warning(f"[voice] new voice at {device_key} not counted: {type(e).__name__}")
        return {"status": "SKIPPED", "reason": "the new-voice store is unavailable", "new_voice": True, "ask": False}
    owner = (device or {}).get("username")
    enrolled = {p["username"] for p in profiles if len(p["samples"]) >= voice.MIN_SAMPLES}
    log.info(f"[voice] new voice at {device_key}: heard {seen['visits_week']} time(s) this week"
             f"{' (first time)' if seen['new'] else ''}; best score {best}; "
             f"{'inviting it' if seen['ask'] else 'already invited today'}")
    return {
        "status": "NEW_VOICE",
        "new_voice": True,
        "ask": seen["ask"],
        "visits_week": seen["visits_week"],
        "learn_here": bool(owner and owner not in enrolled),
    }


def _require_voice_admin(caller: User, session: Session) -> None:
    if not roles.has_permission(session, caller, "devices.assign"):
        raise HTTPException(status_code=403, detail="Only an admin can manage voice recognition")


def _candidate_read(row: VoiceCandidate, names: dict[str, str]) -> dict:
    return {
        "id": row.id,
        "username": row.username,
        "name": names.get(row.username, row.username),
        "score": row.score,
        "runner_up": row.runner_up,
        "speech_seconds": row.speech_seconds,
        "satellite": row.satellite,
        "created_at": row.created_at.isoformat(),
    }


@app.get("/api/admin/voice")
def admin_voice_overview(session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Admin: who is enrolled (counts only), the calibration, and candidates to review."""
    _require_voice_admin(caller, session)
    profiles = _voice_profiles(session)
    calibration = _voice_calibration(session, profiles)
    users = session.exec(select(User)).all()
    names = {u.username: (u.display_name or u.username) for u in users}
    by_user = {p["username"]: p for p in profiles}
    people = []
    for u in users:
        if u.is_system_default or _not_a_person(u):
            continue
        samples = by_user.get(u.username, {}).get("samples", [])
        people.append({
            "username": u.username,
            "name": names[u.username],
            "family_role": getattr(u, "family_role", None),
            "samples": len(samples),
            "auto_samples": sum(1 for x in samples if x.get("source") == voice.AUTO_SOURCE),
            "satellite_samples": sum(1 for x in samples if x.get("source") in ("satellite", "learned")),
            "enrolled": len(samples) >= voice.MIN_SAMPLES,
            "consistency": voice.consistency(samples),
        })
    candidates = session.exec(select(VoiceCandidate).order_by(VoiceCandidate.created_at.desc())).all()  # type: ignore[attr-defined]
    try:
        unknown = new_voices.overview(_voice_redis())
    except Exception as e:  # counts only, and optional
        log.warning(f"[voice] new voices could not be read: {type(e).__name__}")
        unknown = []
    return {
        "calibration": calibration,
        "min_samples": voice.MIN_SAMPLES,
        "people": sorted(people, key=lambda p: (not p["enrolled"], p["name"].lower())),
        "candidates": [_candidate_read(c, names) for c in candidates],
        "new_voices": [
            {**v, "last_heard": datetime.fromtimestamp(v["last_heard"], UTC).isoformat()} for v in unknown
        ],
    }


@app.delete("/api/admin/voice/new_voices/{cluster_id}")
def admin_forget_new_voice(
    cluster_id: str, device: str = Query(...), session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Admin: stop mentioning one unknown voice (its counts are dropped; it was never a profile)."""
    _require_voice_admin(caller, session)
    try:
        gone = new_voices.forget(_voice_redis(), device, cluster_id)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"The new-voice store is unavailable: {type(e).__name__}") from None
    if not gone:
        raise HTTPException(status_code=404, detail="That voice is no longer listed")
    return {"status": "SUCCESS"}


@app.post("/api/admin/voice/calibrate")
def admin_voice_calibrate(session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Admin: calibrate again now, from the enrolled voices as they are."""
    _require_voice_admin(caller, session)
    _calibration_cache.clear()
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == CALIBRATION_SETTING)).first()
    if row is not None:
        row.value = "{}"
        session.add(row)
        session.commit()
    return _voice_calibration(session)


@app.post("/api/admin/voice/candidates/{candidate_id}")
def admin_approve_voice_candidate(
    candidate_id: int,
    request: Request,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Admin: add a candidate to its person's profile as an auto sample.

    Auto samples have their own cap (``voice.MAX_AUTO_SAMPLES``) and never
    displace a sample the person recorded.
    """
    _require_voice_admin(caller, session)
    row = session.get(VoiceCandidate, candidate_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No such candidate sample.")
    profile = session.get(VoiceSignature, row.username)
    samples = voice.load_samples(profile.samples) if profile and profile.model == voice.MODEL else []
    if len(samples) < voice.MIN_SAMPLES:
        raise HTTPException(status_code=409, detail="That person no longer has an enrolled voice.")
    samples = voice.trim([*samples, {
        "embedding": json.loads(row.embedding),
        "speech_seconds": row.speech_seconds,
        "recorded_at": row.created_at.isoformat(),
        "source": voice.AUTO_SOURCE,
        "satellite": row.satellite,
    }])
    profile.samples = json.dumps(samples)
    profile.updated_at = datetime.now(UTC)
    session.add(profile)
    person = session.exec(select(User).where(User.username == row.username)).first()
    if person is not None:
        person.voice_fingerprint = voice.fingerprint(samples)
        session.add(person)
    username = row.username
    session.delete(row)
    session.commit()
    _audit(request, session, "user.voice_candidate_approve", username, actor=caller,
           changes=[{"field": "voice_samples", "change": str(len(samples))}])
    _voice_profiles_changed(f"{username}: approved a candidate sample")
    return {"status": "SUCCESS", "samples": len(samples)}


@app.delete("/api/admin/voice/candidates/{candidate_id}")
def admin_reject_voice_candidate(
    candidate_id: int,
    request: Request,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Admin: reject (delete) a candidate sample."""
    _require_voice_admin(caller, session)
    row = session.get(VoiceCandidate, candidate_id)
    if row is None:
        raise HTTPException(status_code=404, detail="No such candidate sample.")
    username = row.username
    session.delete(row)
    session.commit()
    _audit(request, session, "user.voice_candidate_reject", username, actor=caller)
    return {"status": "SUCCESS"}


@app.delete("/api/admin/voice/{username}/auto")
def admin_clear_auto_samples(
    username: str,
    request: Request,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Admin: remove every auto-added sample from a person's profile (enrolled ones stay)."""
    _require_voice_admin(caller, session)
    profile = session.get(VoiceSignature, username.strip().lower())
    if profile is None:
        raise HTTPException(status_code=404, detail="That person has no voice profile.")
    samples = [x for x in voice.load_samples(profile.samples) if x.get("source") != voice.AUTO_SOURCE]
    profile.samples = json.dumps(samples)
    profile.updated_at = datetime.now(UTC)
    session.add(profile)
    person = session.exec(select(User).where(User.username == profile.username)).first()
    if person is not None:
        person.voice_fingerprint = voice.fingerprint(samples) if len(samples) >= voice.MIN_SAMPLES else None
        session.add(person)
    session.commit()
    _audit(request, session, "user.voice_auto_clear", profile.username, actor=caller)
    _voice_profiles_changed(f"{profile.username}: removed auto-added samples")
    return {"status": "SUCCESS", "samples": len(samples)}


# --- Shared hub devices (hub_devices.py) ------------------------------------------------


@app.get("/api/internal/hub-devices")
def internal_hub_devices(session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: HomeHub's voice satellites, speakers and TVs for execution routing."""
    return {"devices": hub_devices.listing(session)}


@app.get("/api/admin/hub-devices")
def admin_hub_devices(session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Admin: HomeHub's voice satellites, speakers and TVs, with whom each is assigned to."""
    if not roles.has_permission(session, caller, "devices.assign"):
        raise HTTPException(status_code=403, detail="Only an admin can assign shared devices")
    return {"devices": hub_devices.listing(session)}


@app.post("/api/admin/hub-devices/refresh")
async def admin_hub_devices_refresh(session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Admin: read HomeHub's devices now instead of waiting for the next sync."""
    if not roles.has_permission(session, caller, "devices.assign"):
        raise HTTPException(status_code=403, detail="Only an admin can assign shared devices")
    try:
        devices = await asyncio.to_thread(hub_devices.fetch_from_hub)
    except hub_devices.HubDeviceError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    result = hub_devices.sync(session, devices)
    return {**result, "devices": hub_devices.listing(session)}


@app.patch("/api/admin/hub-devices/{device_key}")
async def admin_hub_device_assign(
    device_key: str,
    request: Request,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Admin: assign a shared device to one or more people and/or give it a room.

    Backward compatible with single-owner clients: ``owner_username`` sets one
    person (null shares it); ``assigned_usernames`` replaces the whole list;
    ``add_assigned_username``/``remove_assigned_username`` edit one person.
    """
    if not roles.has_permission(session, caller, "devices.assign"):
        raise HTTPException(status_code=403, detail="Only an admin can assign shared devices")
    try:
        body = await request.json()
    except ValueError:
        body = None
    assign_keys = {"owner_username", "assigned_usernames", "add_assigned_username",
                   "remove_assigned_username"}
    if not isinstance(body, dict) or not ({*assign_keys, "room"} & set(body)):
        raise HTTPException(
            status_code=422,
            detail="Send owner_username, assigned_usernames, add_assigned_username, "
                   "remove_assigned_username and/or room.",
        )
    try:
        row, changes = hub_devices.assign(session, device_key, body)
    except hub_devices.HubDeviceError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    if changes:
        assigned = hub_devices.assigned_usernames(session, row)
        target = row.owner_username or (",".join(assigned) if assigned else row.device_key)
        _audit(request, session, "device.hub_assign", target, actor=caller, changes=changes,
               note=row.device_key)
    names = {u.username: (u.display_name or u.username) for u in session.exec(select(User)).all()}
    return hub_devices.read(session, row, names)


@app.get("/api/voice/profiles", dependencies=[Depends(require_internal)])
def voice_profiles(session: Session = Depends(get_session)):
    """Who can be recognised by voice (internal; no signatures included)."""
    return {
        "profiles": [
            {"username": p["username"], "name": p["name"], "samples": len(p["samples"])}
            for p in _voice_profiles(session)
            if len(p["samples"]) >= voice.MIN_SAMPLES
        ]
    }


def _client_of(request: Request | None) -> tuple[str | None, str | None]:
    if request is None:
        return None, None
    forwarded = request.headers.get("X-Forwarded-For") or request.headers.get("X-Real-IP") or ""
    client = forwarded.split(",")[0].strip() or (request.client.host if request.client else None)
    return client, request.headers.get("User-Agent")


def _actor_of(request: Request | None, session: Session, fallback: User | None = None) -> tuple[str, str]:
    """Who is acting: the API key's user, an internal service, or nobody."""
    if fallback is not None:
        return fallback.username, "user"
    if request is None:
        return "internal", "internal"
    if _matches_internal_secret(request.headers.get("X-Internal-Secret")):
        return "internal", "internal"
    auth = request.headers.get("Authorization") or ""
    if auth.startswith("Bearer "):
        found = _find_user_for_api_key(session, auth.split(" ", 1)[1])
        if found:
            return found.username, "user"
    return "anonymous", "anonymous"


def _audit(
    request: Request | None,
    session: Session,
    action: str,
    target: str | None,
    *,
    actor: User | None = None,
    before: dict | None = None,
    after: dict | None = None,
    changes: list[dict] | None = None,
    note: str | None = None,
) -> None:
    """Record an account action. Never raises: losing an audit line must not
    undo the change it describes (the log line still records the failure)."""
    try:
        who, kind = _actor_of(request, session, actor)
        client, agent = _client_of(request)
        audit.record(
            session,
            actor=who,
            actor_kind=kind,
            action=action,
            target=target,
            changes=changes if changes is not None else audit.diff(before or {}, after or {}),
            source=f"{request.method} {request.url.path}" if request is not None else None,
            client=client,
            user_agent=agent,
            note=note,
        )
    except Exception as exc:  # pragma: no cover - defensive
        log.error(f"[audit] could not record {action} on {target}: {exc}")


# Granted only by an admin (PATCH /api/users/{username}), never self-assigned.
PRIVILEGE_FIELDS = ("is_admin", "is_system_default")


def _apply_user_update(user: User, update_data: dict, clear_fields: list[str] | None) -> None:
    """Apply a profile/credential update with the rules both PATCH routes share.

    A blank value means "leave it alone", never "erase it": every form loads
    secrets blank (they are never sent to the browser), so treating blank as
    erase wiped a saved password whenever anyone saved the form for any other
    reason. Erasing is explicit -- the field is named in ``clear_fields``.
    """
    ma_fields = {"mass_url", "mass_token"}
    if ma_fields & set(clear_fields or []) or any(str(update_data.get(k) or "").strip() for k in ma_fields):
        # A different Music Assistant server or login: the account id it was checked as no longer applies.
        user.mass_user_id = None
    for field in clear_fields or []:
        if field in CREDENTIAL_COLUMNS:
            setattr(user, CREDENTIAL_COLUMNS[field], None)
        elif field in User.model_fields and field not in ("id", "username", "password_hash", *PRIVILEGE_FIELDS):
            setattr(user, field, None)

    for plain, enc in CREDENTIAL_COLUMNS.items():
        if plain in update_data:
            val = update_data.pop(plain)
            val = val.strip() if isinstance(val, str) else val
            if val:
                setattr(user, enc, encrypt(val))

    for key, value in update_data.items():
        value = _coerce_profile_value(key, value)
        if value is None and key != "display_name":
            continue  # blank: unchanged (use clear_fields to erase)
        if isinstance(value, str) and not value.strip() and key != "display_name":
            # An empty string is blank too, and blank never erases. Writing it
            # stored "" on a plain field (a URL, a username), which then read as
            # "never set" everywhere except the database, where it was a value.
            continue
        setattr(user, key, value)


def _redacted(update_data: dict) -> list[str]:
    """Field names only, for logging what a request touched."""
    return sorted(update_data)


_ABS_CREDENTIAL_FIELDS = frozenset({
    "audiobookshelf_url",
    "audiobookshelf_user",
    "audiobookshelf_pass",
    "audiobookshelf_api_key",
})


def _sync_user_ma_audiobookshelf(
    session: Session,
    user: User,
    *,
    best_effort: bool = True,
    remove_if_unconfigured: bool = False,
    ma_username: str | None = None,
) -> dict[str, Any] | None:
    """Sync ``user``'s dedicated Audiobookshelf provider and provider_filter on the household MA.

    Only uses ``user``'s *own* Audiobookshelf credentials (never a borrowed household grant), so
    each person's MA account stays strictly bound to their own Audiobookshelf account.
    """
    if _not_a_person(user):
        return None
    # A person using their own separate MA server (not the household server) manages providers there.
    if (user.mass_url or "").strip():
        return None
    if _is_system_default_user(user) and not ma_username:
        return None

    own_abs = _own_service_creds(user, "audiobookshelf")
    target_ma_username = (ma_username or user.username).strip().lower()
    try:
        result = music_assistant.sync_audiobookshelf_provider(
            username=target_ma_username,
            display_name=user.display_name or user.username,
            abs_url=own_abs.get("audiobookshelf_url"),
            abs_api_key=own_abs.get("audiobookshelf_api_key"),
            abs_username=own_abs.get("audiobookshelf_user"),
            abs_password=own_abs.get("audiobookshelf_pass"),
            existing_instance_id=user.mass_abs_provider_id,
            remove_if_unconfigured=remove_if_unconfigured,
        )
    except music_assistant.HubUnavailable as exc:
        if best_effort:
            log.warning("[music_assistant] Could not sync Audiobookshelf provider for %s: %s", user.username, exc)
            return None
        raise

    changed = False
    new_inst = result.get("abs_instance_id")
    if new_inst != user.mass_abs_provider_id:
        user.mass_abs_provider_id = new_inst
        changed = True
    if result.get("user_id") and result["user_id"] != user.mass_user_id and not _is_system_default_user(user):
        user.mass_user_id = str(result["user_id"])
        changed = True
    if changed:
        session.add(user)
        session.commit()
        session.refresh(user)
    return result


@app.patch("/api/users/me", response_model=UserRead)
def update_me(body: UserUpdate, request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    update_data = body.model_dump(exclude_unset=True)
    clear_fields = update_data.pop("clear_fields", None)
    # Field names only: this line used to print the whole body, passwords included.
    log.info(f"[update_me] {user.username} updating {_redacted(update_data)} clearing {clear_fields or []}")

    # Privilege fields are never self-assignable here; admins use
    # PATCH /api/users/{username} which enforces is_admin.
    for privilege_field in PRIVILEGE_FIELDS:
        if privilege_field in update_data:
            log.warning(f"[update_me] {user.username} attempted self-update of '{privilege_field}'; ignored")
            del update_data[privilege_field]

    # Prevent non-default users from changing system skylight integration credentials
    if any(k in update_data for k in ["skylight_url", "skylight_email", "skylight_pass"]) and user.id != 1 and user.username != "default":
        raise HTTPException(status_code=403, detail="Only the default system user (User 1) can configure Skylight system integration.")

    _check_abuse_ch_key(update_data)
    before = audit.snapshot(user)
    _merge_book_metadata(user, update_data)
    _apply_user_update(user, update_data, clear_fields)
    session.add(user)
    session.commit()
    session.refresh(user)
    _audit(request, session, "user.self_update", user.username, actor=user, before=before, after=audit.snapshot(user))
    touched_abs = bool(_ABS_CREDENTIAL_FIELDS.intersection(update_data.keys()) or _ABS_CREDENTIAL_FIELDS.intersection(clear_fields or []))
    if touched_abs:
        _sync_user_ma_audiobookshelf(
            session,
            user,
            best_effort=True,
            remove_if_unconfigured=bool(_ABS_CREDENTIAL_FIELDS.intersection(clear_fields or [])),
        )
    return user

@app.post("/api/users/me/book-metadata/test")
def test_book_metadata(body: dict, user: User = Depends(require_api_key), session: Session = Depends(get_session)):
    """The Test button on the Google Books / Open Library cards: one lookup, the exact outcome.

    ``{"source": "google_books" | "open_library"}``, plus the ``api_key`` or
    ``contact_email`` being typed, which take the place of the saved (or
    household) ones. Nothing is saved. The answer never carries the key.
    """
    source = str((body or {}).get("source") or "")
    if source not in book_metadata.SOURCES:
        raise HTTPException(status_code=422, detail=f"source must be one of {', '.join(book_metadata.SOURCES)}")
    resolved = book_metadata_for(session, user)["sources"]
    typed_key = str((body or {}).get("api_key") or "").strip()
    typed_email = str((body or {}).get("contact_email") or "").strip()
    log.info("[book_metadata] %s tests %s (typed key: %s)", user.username, source, bool(typed_key))
    return book_metadata_check.test_source(
        source,
        api_key=typed_key or resolved[book_metadata.GOOGLE_BOOKS].get("api_key"),
        contact_email=typed_email or resolved[book_metadata.OPEN_LIBRARY].get("contact_email") or "",
    )


@app.patch("/api/users/{username}", response_model=UserRead)
def update_user(username: str, body: UserUpdate, request: Request, session: Session = Depends(get_session), admin: User = Depends(require_api_key)):
    if not admin.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")

    user = session.exec(select(User).where(User.username == username.lower())).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    update_data = body.model_dump(exclude_unset=True)
    clear_fields = update_data.pop("clear_fields", None)
    was_role = user.family_role

    # Prevent non-default users from changing system skylight integration credentials
    if any(k in update_data for k in ["skylight_url", "skylight_email", "skylight_pass"]) and user.id != 1 and user.username != "default":
        raise HTTPException(status_code=403, detail="Only the default system user (User 1) can configure Skylight system integration.")

    _check_abuse_ch_key(update_data)
    household_account.refuse_changes(user, update_data)
    sign_in_reset.refuse_test_account_privilege(
        user, is_admin=update_data.get("is_admin"), is_system_default=update_data.get("is_system_default"),
    )
    if "allowed_apps" in update_data:
        update_data["allowed_apps"] = _dump_allowed_apps(update_data.get("allowed_apps"))
    if "expires_at" in update_data:
        update_data["expires_at"] = _parse_expires_at(update_data.get("expires_at"))
    if "invited_by" in update_data and update_data["invited_by"] is not None:
        update_data["invited_by"] = str(update_data["invited_by"]).strip().lower() or None

    before = audit.snapshot(user)
    _merge_book_metadata(user, update_data)
    _apply_user_update(user, update_data, clear_fields)

    # Enforce external-account invariants on the resulting state (fail closed).
    scope = (getattr(user, "account_scope", FAMILY_ACCOUNT_SCOPE) or FAMILY_ACCOUNT_SCOPE).strip().lower()
    if scope not in ACCOUNT_SCOPES:
        raise HTTPException(status_code=422, detail="account_scope must be 'family' or 'external'")
    user.account_scope = scope
    if scope == EXTERNAL_ACCOUNT_SCOPE:
        if user.is_admin or user.is_system_default:
            raise HTTPException(status_code=422, detail="External accounts cannot be admin or system default")
        leaked = []
        for field in EXTERNAL_FORBIDDEN_CREDENTIAL_FIELDS:
            plain = field
            enc = CREDENTIAL_COLUMNS.get(plain)
            value = getattr(user, enc, None) if enc else str(getattr(user, plain, None) or "").strip()
            if value:
                leaked.append(plain)
        if leaked:
            raise HTTPException(
                status_code=422,
                detail=f"External accounts cannot receive household credentials ({', '.join(sorted(leaked))})",
            )
        if user.family_role not in ("other",):
            raise HTTPException(status_code=422, detail="External accounts cannot have a household family role")
        # External accounts must not hold household shared-credential grants.
        for share in session.exec(select(UserCredentialShare).where(UserCredentialShare.username == user.username)).all():
            session.delete(share)

    session.add(user)
    session.commit()
    session.refresh(user)
    _audit(request, session, "user.update", user.username, actor=admin, before=before, after=audit.snapshot(user))
    if user.family_role != was_role:
        # The age group is part of the calibrated key and of the cross-age rule.
        _voice_profiles_changed(f"{user.username}: family role {was_role} -> {user.family_role}")
    touched_abs = bool(_ABS_CREDENTIAL_FIELDS.intersection(update_data.keys()) or _ABS_CREDENTIAL_FIELDS.intersection(clear_fields or []))
    if touched_abs:
        _sync_user_ma_audiobookshelf(
            session,
            user,
            best_effort=True,
            remove_if_unconfigured=bool(_ABS_CREDENTIAL_FIELDS.intersection(clear_fields or [])),
        )
    return user


@app.post("/api/users/{username}/audiobookshelf-token")
def set_audiobookshelf_token(
    username: str,
    body: dict,
    request: Request,
    session: Session = Depends(get_session),
    authorization: str = Header(None),
    x_internal_secret: str = Header(None, alias="X-Internal-Secret"),
):
    """Store one member's own Audiobookshelf token.

    The token is issued by Audiobookshelf to the administrator credential the
    default account holds, so it is read as a secret and never returned: the
    gateway mints it, this stores it, and the person's own reads then use their
    own token instead of the household one. Internal calls (the gateway) send
    X-Internal-Secret; a user request must be an admin, because this writes a
    secret onto somebody's account.
    """
    is_internal = _matches_internal_secret(x_internal_secret)
    if not is_internal:
        if not authorization:
            raise HTTPException(status_code=401, detail="Missing authorization")
        caller = require_api_key(authorization, session)
        if not caller.is_admin and caller.username != username.lower():
            raise HTTPException(status_code=403, detail="Only the account owner or an admin can set this")
    target = session.exec(select(User).where(User.username == username.lower())).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    token = str(body.get("token") or "").strip()
    if not token:
        raise HTTPException(status_code=422, detail="token is required")
    before = audit.snapshot(target)
    target.audiobookshelf_api_key_enc = encrypt(token)
    abs_user = str(body.get("audiobookshelf_user") or "").strip()
    if abs_user:
        target.audiobookshelf_user = abs_user
    session.add(target)
    session.commit()
    session.refresh(target)
    _audit(
        request, session, "credential.set", target.username, actor=None,
        before=before, after=audit.snapshot(target),
    )
    return {
        "username": target.username,
        "stored": True,
        "audiobookshelf_user": target.audiobookshelf_user,
    }


@app.post("/api/users/{username}/reveal")
def reveal_credential(username: str, body: dict, request: Request, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A saved credential's value, for the show/hide eye on a password field.

    Only the account's owner or an admin may ask, one field at a time, and
    every reveal is audited (the value never is).
    """
    target = session.exec(select(User).where(User.username == username.lower())).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if not caller.is_admin and caller.username != target.username:
        raise HTTPException(status_code=403, detail="Only the account owner or an admin can reveal a credential")
    field = str(body.get("field") or "")
    if field not in CREDENTIAL_COLUMNS:
        raise HTTPException(status_code=422, detail=f"field must be one of {', '.join(sorted(CREDENTIAL_COLUMNS))}")
    if field in WRITE_ONLY_CREDENTIALS:
        raise HTTPException(status_code=422, detail=f"{field} is never shown once saved; enter a new one to replace it")
    stored = getattr(target, CREDENTIAL_COLUMNS[field], None)
    value = decrypt(stored) if stored else ""
    _audit(request, session, "credential.reveal", target.username, actor=caller, changes=[{"field": field, "change": "revealed", "secret": True}])
    return {"field": field, "value": value or ""}


@app.get("/api/admin/audit")
def list_audit(
    target: str | None = None,
    actor: str | None = None,
    action: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """The account audit trail, newest first. Admin only."""
    if not caller.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")
    query = select(AuditEvent)
    if target:
        query = query.where(AuditEvent.target == target.lower())
    if actor:
        query = query.where(AuditEvent.actor == actor.lower())
    if action:
        query = query.where(AuditEvent.action == action)
    rows = session.exec(query.order_by(AuditEvent.id.desc()).limit(limit)).all()
    return {"events": [audit.as_dict(r) for r in rows]}


@app.get("/api/users/me/audit")
def my_audit(limit: int = Query(100, ge=1, le=500), session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """What has been done to your account, and by whom."""
    rows = session.exec(
        select(AuditEvent).where(AuditEvent.target == user.username).order_by(AuditEvent.id.desc()).limit(limit)
    ).all()
    return {"events": [audit.as_dict(r) for r in rows]}

@app.get("/api/users/{username}/credential-shares")
def get_credential_shares(
    username: str, session: Session = Depends(get_session), caller: User = Depends(require_api_key)
):
    """Which shared (User 1) services this user may borrow. Self or admin."""
    target = session.exec(select(User).where(User.username == username.lower())).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if not caller.is_admin and caller.username != target.username:
        raise HTTPException(status_code=403, detail="Admin only")

    row = session.exec(
        select(UserCredentialShare).where(UserCredentialShare.username == target.username)
    ).first()
    shared_owner = _system_default_user(session)
    return CredentialSharesRead(
        username=target.username,
        services=_granted_services(session, target.username),
        granted_by=row.granted_by if row else None,
        granted_at=row.granted_at if row else None,
        note=row.note if row else None,
        shared_owner=shared_owner.username if shared_owner is not None else None,
    )


@app.put("/api/users/{username}/credential-shares")
def update_credential_shares(
    username: str,
    body: CredentialSharesUpdate,
    request: Request,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Grant (or revoke) a user's permission to use the shared credentials.

    Admin only. An admin may opt itself in, or grant another user; an empty
    ``services`` list revokes every grant for that user.
    """
    if not caller.is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only an admin can grant permission to use the shared credentials",
        )

    target = session.exec(select(User).where(User.username == username.lower())).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")

    requested = {str(s).strip().lower() for s in body.services if str(s).strip()}
    unknown = sorted(requested - set(SHARED_CREDENTIAL_SERVICES))
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Unknown service(s): {', '.join(unknown)}. "
                f"Valid services: {', '.join(SHARED_CREDENTIAL_SERVICES)}"
            ),
        )

    services = sorted(requested)
    existing = session.exec(
        select(UserCredentialShare).where(UserCredentialShare.username == target.username)
    ).first()
    before_services = _granted_services(session, target.username)
    before_note = existing.note if existing else None
    note = body.note.strip() if isinstance(body.note, str) and body.note.strip() else None

    # A no-op save must not manufacture a grant trail, but a real change must
    # never miss one either: ``existing`` (not the parsed list) decides whether
    # a grant row appeared or disappeared, so even a row whose stored JSON is
    # unreadable still gets its revocation recorded.
    changed = (
        set(services) != set(before_services)
        or note != before_note
        or bool(services) != bool(existing)
    )

    if not services:
        if existing:
            session.delete(existing)
            session.commit()
            log.info(
                f"[credentials] {caller.username} revoked {target.username}'s shared-credential grants"
            )
    else:
        if existing:
            existing.services = json.dumps(services)
            existing.granted_by = caller.username
            existing.granted_at = datetime.now(UTC).isoformat()
            existing.note = note
            row = existing
        else:
            row = UserCredentialShare(
                username=target.username,
                services=json.dumps(services),
                granted_by=caller.username,
                granted_at=datetime.now(UTC).isoformat(),
                note=note,
            )
        session.add(row)
        session.commit()
        log.info(
            f"[credentials] {caller.username} granted {target.username} permission to use "
            f"the shared {', '.join(services)} credentials"
        )

    # Record creation, update and revocation as distinct, structured audit
    # events: the actor, the target user and which shared services changed.
    # Service names are admin-visible facts (GET /api/users/{username}/credential-shares
    # returns them); no secret value ever reaches the audit trail.
    if changed:
        if not existing:
            action_changes = [{"field": "shared_services", "change": "created", "to": services}]
        elif not services:
            action_changes = [{"field": "shared_services", "change": "revoked", "from": before_services, "to": []}]
        else:
            action_changes = [{"field": "shared_services", "change": "updated", "from": before_services, "to": services}]
        _audit(request, session, "credential.share", target.username, actor=caller,
               changes=action_changes)
    shared_owner = _system_default_user(session)
    return CredentialSharesRead(
        username=target.username,
        services=_granted_services(session, target.username),
        granted_by=caller.username if services else None,
        granted_at=row.granted_at if (services and row) else None,
        note=body.note if services else None,
        shared_owner=shared_owner.username if shared_owner is not None else None,
    )


#: Redis keys a deleted user's phone and telemetry leave behind, as
#: ``<prefix><username>`` or ``<prefix><username>:...``.
_DELETED_USER_KEY_PREFIXES = (
    "tel:activity:", "tel:usage:", "tel:usagedev:", "tel:concerns:", "tel:concern-image:",
    "tel:concern-reviews:", "tel:recap:", "tel:night:", "tel:apps:devices:", "tel:apps:mb-state:",
    "tel:apps:inv:", "tel:devhealth:", "tel:arrivals:", "phone_beacon:",
    # Email settings are cached in the same Redis by the email library.
    "email:settings:", "email:template:",
)


@app.delete("/api/users/{username}")
async def delete_user(username: str, request: Request, session: Session = Depends(get_session), admin: User = Depends(require_api_key)):
    if not admin.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")

    user = session.exec(select(User).where(User.username == username.lower())).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    if user.is_system_default:
        raise HTTPException(status_code=400, detail="Cannot delete system default user")
    if household_account.is_household(user):
        raise HTTPException(status_code=400, detail="Cannot delete the household account: shared devices act as it")

    name = user.username

    # Per-user telemetry state lives in Redis (report jobs, reports,
    # notifications, push subscriptions). Remove it so a deleted user leaves
    # nothing behind that could still surface their data. The Telemetry
    # service also purges its own keys below; this direct sweep keeps working
    # if it is down and covers the shared email cache.
    try:
        import redis as _redis_sync

        from services.config import REDIS_URL as _REDIS_URL

        r = _redis_sync.from_url(_REDIS_URL, decode_responses=True)
        try:
            job_ids = r.smembers(f"tel:jobs:user:{name}") or set()
            for job_id in job_ids:
                r.delete(f"tel:job:{job_id}")
            r.delete(
                f"tel:jobs:user:{name}",
                f"tel:reports:user:{name}",
                f"tel:notify:{name}",
                f"tel:push:sub:{name}",
            )
            # What their phone reported: activity, screen time, concerns and
            # their kept images, recaps, the app inventory and the beacon.
            # Each is ``<prefix><user>`` or ``<prefix><user>:<more>``.
            for prefix in _DELETED_USER_KEY_PREFIXES:
                exact = f"{prefix}{name}"
                r.delete(exact)
                stale = list(r.scan_iter(match=f"{exact}:*", count=500))
                if stale:
                    r.delete(*stale)
        finally:
            r.close()
    except Exception as e:  # cleanup is best-effort; deletion must still succeed
        log.warning(f"Telemetry cleanup for deleted user {name} failed: {e}")

    # One registry decides what belongs to a person (user_cleanup.py); the
    # guard test fails if a table is added without being covered. Everything
    # below commits once, so a failure cannot leave a half-deleted account.
    gaps = user_cleanup.registry_gaps()
    if gaps:
        log.error(f"[delete_user] tables not covered by cleanup: {', '.join(gaps)}")
    user_cleanup.cleanup_user(session, user)
    session.commit()
    _voice_profiles_changed(f"{name}: account deleted")

    # The account is gone locally; now ask every other service to forget them.
    # Never block on a down service: failures land in PendingUserPurge and the
    # background loop retries until each one confirms.
    results = await user_purge.purge_services(name)
    try:
        user_purge.record_pending(session, name, results)
    except Exception as exc:  # pragma: no cover - the account is already deleted
        log.warning(f"Could not record pending purges for deleted user {name}: {exc}")
    pending = sorted(service for service, result in results.items() if not result.get("ok"))

    _audit(request, session, "user.delete", name, actor=admin,
           changes=[{"field": "account", "change": "cleared"}],
           note=f"purged: {', '.join(sorted(s for s, r in results.items() if r.get('ok'))) or 'none'}"
                + (f"; pending: {', '.join(pending)}" if pending else ""))
    return {"status": "SUCCESS", "services": results, "pending": pending}


# --- Orphans: rows and keys that outlived their account ----------------------
# Deleting through the API is the normal path, but an account removed by an
# older build, by hand, or by a service that was down can still leave rows
# behind. These two routes report them first (dry run) and only delete on the
# explicit clean call. The audit trail is never touched.

async def _orphan_report(request: Request, session: Session, *, clean: bool) -> dict:
    people = session.exec(select(User)).all()
    usernames = {person.username for person in people}
    ids = {person.id for person in people if person.id is not None}
    identity = user_cleanup.collect_orphans(session, usernames, ids, clean=clean)
    services = await user_purge.service_orphans(sorted(usernames), clean=clean)
    cleaned = sum(len(values) for values in identity.values())
    total = sum(len(values) for values in identity.values())
    for result in services.values():
        if not result.get("ok"):
            continue
        orphans = result.get("orphans") or {}
        total += sum(len(values) for values in orphans.values()) if isinstance(orphans, dict) else 0
        cleaned += int(result.get("cleaned") or 0)
    if clean:
        _audit(request, session, "user.orphan_clean", None,
               changes=[{"field": "orphans", "change": "cleared", "to": cleaned}],
               note=f"identity: {cleaned} rows; services: {', '.join(sorted(services))}")
    return {
        "clean": clean,
        "services": {"identity": {"ok": True, "orphans": identity, "cleaned": cleaned if clean else 0}, **services},
        "total": total,
        "cleaned": cleaned if clean else 0,
    }


@app.get("/api/internal/orphans", dependencies=[Depends(require_admin_or_internal)])
async def internal_orphans(request: Request, session: Session = Depends(get_session)):
    """Dry run: per service, per table/key, which owners no longer exist."""
    return await _orphan_report(request, session, clean=False)


@app.post("/api/internal/orphans/clean", dependencies=[Depends(require_admin_or_internal)])
async def internal_orphans_clean(request: Request, session: Session = Depends(get_session)):
    """Remove the rows/keys reported by the dry run, except KEEP tables."""
    return await _orphan_report(request, session, clean=True)

@app.get("/api/users", response_model=list[UserRead])
def list_users(
    include_test_accounts: bool = False,
    session: Session = Depends(get_session),
    _: bool = Depends(require_admin_or_internal),
):
    """Every account. Test accounts (automated agents) only with ``include_test_accounts=true``:
    every service that reads this as the household roster (notices, calls, the hub's users,
    the family pages) must never count or notify one."""
    return [
        _user_read(session, u)
        for u in session.exec(select(User)).all()
        if include_test_accounts or not _not_a_person(u)
    ]


# --- Roles (services/identity/roles.py) ---------------------------------------
# Only admins manage roles and who holds them: a role can grant control of
# every device in the house.

def _require_admin(user: User = Depends(require_api_key)) -> User:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")
    return user


def _role_read(session: Session, role: Role) -> RoleRead:
    members = session.exec(
        select(User.username).join(UserRole, UserRole.user_id == User.id).where(UserRole.role_id == role.id)
    ).all()
    return RoleRead(
        id=role.id or 0,
        name=role.name,
        description=role.description,
        permissions=roles.role_permissions(role),
        builtin=role.builtin is not None,
        builtin_key=role.builtin,
        auto_member=role.builtin in roles.AUTO_MEMBER_BUILTINS,
        members=sorted(members),
    )


def _write_role(session: Session, role: Role, body: RoleWrite) -> None:
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=422, detail="A role needs a name")
    clash = session.exec(select(Role).where(Role.name == name, Role.id != role.id)).first()
    if clash:
        raise HTTPException(status_code=409, detail=f"There is already a role called {name}")
    try:
        role.permissions = json.dumps(roles.clean_permissions(body.permissions))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    role.name = name
    role.description = body.description.strip()
    session.add(role)
    session.commit()
    session.refresh(role)


@app.get("/api/users/roles")
def list_roles(session: Session = Depends(get_session), _: User = Depends(_require_admin)):
    """Every role, and the permissions a role can be given."""
    return {
        "permissions": [{"key": k, "description": d} for k, d in roles.PERMISSIONS.items()],
        "household_permissions": list(roles.HOUSEHOLD_PERMISSIONS),
        "roles": [_role_read(session, r) for r in session.exec(select(Role).order_by(Role.name)).all()],
    }


@app.post("/api/users/roles", response_model=RoleRead)
def create_role(body: RoleWrite, request: Request, session: Session = Depends(get_session), admin: User = Depends(_require_admin)):
    role = Role(name="")
    _write_role(session, role, body)
    _audit(request, session, "role.create", role.name, actor=admin, before={}, after={"permissions": role.permissions})
    return _role_read(session, role)


@app.patch("/api/users/roles/{role_id}", response_model=RoleRead)
def update_role(role_id: int, body: RoleWrite, request: Request, session: Session = Depends(get_session), admin: User = Depends(_require_admin)):
    role = session.get(Role, role_id)
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    household_account.refuse_role(role.builtin, body.permissions)
    before = {"name": role.name, "permissions": role.permissions}
    _write_role(session, role, body)
    _audit(request, session, "role.update", role.name, actor=admin, before=before,
           after={"name": role.name, "permissions": role.permissions})
    return _role_read(session, role)


@app.delete("/api/users/roles/{role_id}")
def delete_role(role_id: int, request: Request, session: Session = Depends(get_session), admin: User = Depends(_require_admin)):
    role = session.get(Role, role_id)
    if not role:
        raise HTTPException(status_code=404, detail="Role not found")
    if role.builtin:
        raise HTTPException(status_code=409, detail="A built-in role can be changed but not deleted")
    for row in session.exec(select(UserRole).where(UserRole.role_id == role_id)).all():
        session.delete(row)
    session.delete(role)
    session.commit()
    _audit(request, session, "role.delete", role.name, actor=admin,
           changes=[{"field": "role", "change": "cleared"}])
    return {"status": "SUCCESS"}


@app.put("/api/users/{username}/roles", response_model=UserRead)
def set_user_roles(username: str, body: UserRolesUpdate, request: Request, session: Session = Depends(get_session), admin: User = Depends(_require_admin)):
    """Replace the roles a user holds."""
    user = session.exec(select(User).where(User.username == username.lower())).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if household_account.is_household(user):
        raise HTTPException(status_code=422, detail="Change what the household may do in the Household role")
    wanted = set(body.role_ids)
    sign_in_reset.refuse_test_account_privilege(user, role_ids=wanted)
    known = set(session.exec(select(Role.id).where(Role.id.in_(wanted))).all()) if wanted else set()  # type: ignore[union-attr]
    if wanted - known:
        raise HTTPException(status_code=404, detail="Role not found")
    before = roles.user_role_ids(session, user)
    for row in session.exec(select(UserRole).where(UserRole.user_id == (user.id or 0))).all():
        if row.role_id not in wanted:
            session.delete(row)
    for role_id in wanted - set(before):
        session.add(UserRole(user_id=user.id or 0, role_id=role_id))
    # A person's family built-in role mirrors their relationship and all-users
    # built-ins are automatic; re-assert both so a role edit cannot silently
    # strip them.
    roles.sync_family_role(session, user)
    roles.sync_auto_roles(session, user)
    session.commit()
    _audit(request, session, "user.roles", user.username, actor=admin,
           before={"role_ids": before}, after={"role_ids": sorted(wanted)})
    return _user_read(session, user)


@app.get("/api/users/service-defaults")
def service_defaults(session: Session = Depends(get_session), _caller: User = Depends(require_api_key)):
    """The household's service URLs, to prefill login forms.

    They come from the system config (.env, see seed.system_service_urls),
    falling back to the system default user's for any the config leaves blank.
    Addresses only, no credentials; any signed-in user may read them, and
    ``source`` says where each came from so the form can warn about changing it.
    """
    config = {k: (v or "").strip() or None for k, v in system_service_urls().items()}
    owner = _system_default_user(session)
    urls: dict[str, str | None] = {}
    source: dict[str, str] = {}
    for field, value in config.items():
        if value:
            urls[field], source[field] = value, "system_config"
        elif owner is not None and getattr(owner, field, None):
            urls[field], source[field] = getattr(owner, field), "default_user"
        else:
            urls[field] = None
    return {**urls, "source": source}


@app.get("/api/users/family-directory")
def family_directory(session: Session = Depends(get_session), _caller: User = Depends(require_api_key)):
    """Everyone in the household, as chat draws them: name, profile picture,
    the Nextcloud account their Talk messages arrive from, their family
    role, and their assistant persona.

    Profile pictures, names and the family role (mother/father/adult_child/
    child/teen/other) are meant to be seen by the family -- Garden uses it to
    decide who may be given a plant's care chore. Nothing else about an account
    (URLs, credentials, keys) is included.
    """
    return [
        {
            "username": u.username,
            "display_name": u.display_name or u.username,
            "nextcloud_user": u.nextcloud_user or None,
            "avatar": u.avatar or None,
            "family_role": u.family_role or None,
            "persona": u.persona or None,
        }
        for u in session.exec(select(User)).all()
        if not _not_a_person(u)
    ]


@app.get("/api/internal/name-roster")
def internal_name_roster(session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Every account's names, for services that must scrub them out of text.

    The gateway's trainer masks household names in mission logs before they
    become lessons or training rows; it has no user's key to read the family
    directory with. Only names: no avatar, role, URL or credential.
    """
    return [
        {
            "username": u.username,
            "display_name": u.display_name or u.username,
            "nextcloud_user": u.nextcloud_user or None,
        }
        for u in session.exec(select(User)).all()
        if not household_account.is_household(u)  # it borrows the default user's login: that name stays theirs
    ]


@app.get("/api/users/sharing-recipients", response_model=list[ShareRecipient])
def list_sharing_recipients(
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """List the accounts an activity-sharing grant may name.

    ``GET /api/users`` is admin-only, which left the sharing picker rendering
    zero people for every non-admin -- so the only choice available to a normal
    user was "Everyone", the opposite of the consent model we want.

    Any authenticated caller may read this: naming someone in a grant requires
    knowing they exist, and the response is deliberately just username +
    display name. It carries no integration URLs, no credential fields, no
    voice fingerprint and no API key, none of which ``UserRead`` omits.

    The caller is excluded: you cannot grant yourself anything.
    """
    people = session.exec(select(User)).all()
    return [
        ShareRecipient(username=u.username, display_name=u.display_name or u.username)
        for u in people
        if u.username != (caller.username or "").lower() and not _not_a_person(u)
    ]

# --- family roles and relationships ---------------------------------------

_FAMILY_ORDER = {"father": 0, "mother": 1, "adult_child": 2, "teen": 3, "child": 4, "other": 5}


def _family_read(user: User) -> FamilyMemberRead:
    role = user.family_role if user.family_role in roles.FAMILY_ROLES else "other"
    return FamilyMemberRead(
        username=user.username,
        display_name=user.display_name or user.username,
        family_role=role,  # type: ignore[arg-type]
        mother_username=user.mother_username or None,
        is_minor=role in roles.MINOR_FAMILY_ROLES,
        sharing_locked=role in roles.MINOR_FAMILY_ROLES,
        is_admin=bool(user.is_admin),
        avatar=user.avatar or None,
        persona=user.persona or None,
        reading_level=user.reading_level or None,
    )


def _require_family_manager(user: User, session: Session) -> None:
    if not (user.is_admin or roles.has_permission(session, user, "family.manage")):
        raise HTTPException(status_code=403, detail="Only a parent or household manager can change family roles")


def _check_mother(session: Session, target_username: str, mother_username: str) -> User:
    username = mother_username.strip().lower()
    if not username:
        raise HTTPException(status_code=422, detail="mother_username cannot be blank")
    if username == target_username.strip().lower():
        raise HTTPException(status_code=422, detail="A person cannot be their own mother")
    mother = session.exec(select(User).where(User.username == username)).first()
    if mother is None:
        raise HTTPException(status_code=422, detail="That mother account does not exist")
    if mother.family_role != "mother":
        raise HTTPException(status_code=422, detail="That account is not marked as a mother")
    return mother


def _force_minor_activity_sharing(session: Session, user: User) -> None:
    """Non-adult children cannot switch circle sharing off.

    This is separate from health/cycle sharing: it is the household safety
    rule that a minor's totals stay visible to the family circle. The row is
    written, not just projected, so the geo feed sees the same policy.
    """
    row = session.exec(
        select(UserActivitySharing).where(UserActivitySharing.username == user.username)
    ).first()
    if row is None:
        row = UserActivitySharing(username=user.username, data="{}")
        session.add(row)
    data = _activity_sharing_data(row)
    data["enabled"] = True
    data["audience"] = "circle"
    data["user_ids"] = []
    if not data["share"]:
        data["share"] = ["totals"]
    row.data = json.dumps(data)


@app.get("/api/users/family", response_model=list[FamilyMemberRead])
def list_family(
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """The household roster with relationship roles, for a parent/manager.

    It deliberately does not expose integration URLs, credentials, keys or the
    raw admin flag beyond what a family panel needs.
    """
    _require_family_manager(caller, session)
    people = [u for u in session.exec(select(User)).all() if not _not_a_person(u)]
    people.sort(key=lambda u: (_FAMILY_ORDER.get(u.family_role or "other", 9), (u.display_name or u.username).lower()))
    return [_family_read(u) for u in people]


@app.patch("/api/users/{username}/family", response_model=FamilyMemberRead)
def update_family(
    username: str,
    body: FamilyUpdate,
    request: Request,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Set a person's family role and (for a child/teen) their mother link.

    Only an admin or a household manager may call this. A mother cannot edit
    another parent or an admin, and cannot promote anyone to father/mother:
    that would be a privilege change, not a relationship edit.
    """
    _require_family_manager(caller, session)
    target = session.exec(select(User).where(User.username == username.strip().lower())).first()
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    previous_role = target.family_role

    if not caller.is_admin:
        if target.is_admin or target.family_role in ("father", "mother"):
            raise HTTPException(status_code=403, detail="Only an admin can change a parent account")
        if target.username == caller.username:
            raise HTTPException(status_code=403, detail="You cannot change your own family role")
        if body.family_role in ("father", "mother"):
            raise HTTPException(status_code=403, detail="Only an admin can make someone a parent")

    next_role = body.family_role if body.family_role is not None else (target.family_role or "other")
    sign_in_reset.refuse_test_account_privilege(target, family_role=next_role)
    if next_role == "father" and not target.is_admin:
        raise HTTPException(status_code=422, detail="Make this account an admin before marking it Father")

    mother_changed = "mother_username" in body.model_fields_set or body.clear_mother
    if mother_changed:
        if body.clear_mother or not (body.mother_username or "").strip():
            target.mother_username = None
        else:
            if next_role not in roles.MINOR_FAMILY_ROLES:
                raise HTTPException(status_code=422, detail="A mother link only applies to a child or teen")
            target.mother_username = _check_mother(session, target.username, body.mother_username or "").username

    if body.family_role is not None:
        target.family_role = next_role
        if target.family_role not in roles.MINOR_FAMILY_ROLES:
            target.mother_username = None

    if target.family_role in roles.MINOR_FAMILY_ROLES:
        _force_minor_activity_sharing(session, target)

    roles.sync_family_role(session, target)
    roles.sync_auto_roles(session, target)
    session.add(target)
    session.commit()
    session.refresh(target)
    if next_role != previous_role:
        _voice_profiles_changed(f"{target.username}: family role {previous_role} -> {next_role}")
    _audit(
        request,
        session,
        "user.family",
        target.username,
        actor=caller,
        changes=[
            {"field": "family_role", "change": "set", "value": target.family_role},
            {"field": "mother_username", "change": "set", "value": target.mother_username},
        ],
    )
    return _family_read(target)


EXTERNAL_ACCOUNT_SCOPE = "external"
FAMILY_ACCOUNT_SCOPE = "family"
ACCOUNT_SCOPES = {FAMILY_ACCOUNT_SCOPE, EXTERNAL_ACCOUNT_SCOPE}
# Household/LAN credential fields that an external account must never receive.
EXTERNAL_FORBIDDEN_CREDENTIAL_FIELDS = {
    "nextcloud_url", "nextcloud_user", "nextcloud_pass",
    "ha_url", "ha_token",
    "mailcow_url", "mailcow_api_key", "mail_user", "mail_pass", "mailcow_address",
}


def _normalize_allowed_apps(raw: Any) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return []
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = [part.strip() for part in raw.split(",")]
    if not isinstance(raw, list):
        return []
    out: list[str] = []
    for item in raw:
        name = str(item).strip().lower()
        if name and name not in out:
            out.append(name)
    return out


def _dump_allowed_apps(raw: Any) -> str | None:
    apps = _normalize_allowed_apps(raw)
    return json.dumps(apps) if apps else None


def _parse_expires_at(raw: Any) -> str | None:
    if raw is None:
        return None
    value = str(raw).strip()
    if not value:
        return None
    try:
        # Accept ISO 8601 datetimes; normalize to an explicit UTC ISO string.
        dt_value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="expires_at must be a valid ISO datetime") from exc
    if dt_value.tzinfo is None:
        dt_value = dt_value.replace(tzinfo=UTC)
    return dt_value.astimezone(UTC).isoformat()


def _is_account_expired(user: User, *, now: datetime | None = None) -> bool:
    raw = getattr(user, "expires_at", None)
    if not raw:
        return False
    try:
        expires = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        # Malformed expiry is fail-closed for external accounts.
        return str(getattr(user, "account_scope", FAMILY_ACCOUNT_SCOPE) or FAMILY_ACCOUNT_SCOPE) == EXTERNAL_ACCOUNT_SCOPE
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    current = now or datetime.now(UTC)
    return current >= expires.astimezone(UTC)


def _require_active_account(user: User) -> None:
    household_account.refuse_sign_in(user)
    if _is_account_expired(user):
        raise HTTPException(status_code=401, detail="Account expired")


def _validate_account_scope_fields(
    *,
    account_scope: str,
    is_admin: bool,
    is_system_default: bool,
    allowed_apps: list[str],
    invited_by: str | None,
    expires_at: str | None,
    credential_values: dict[str, Any],
) -> tuple[str, list[str], str | None, str | None]:
    scope = (account_scope or FAMILY_ACCOUNT_SCOPE).strip().lower()
    if scope not in ACCOUNT_SCOPES:
        raise HTTPException(status_code=422, detail="account_scope must be 'family' or 'external'")
    apps = _normalize_allowed_apps(allowed_apps)
    invited = (str(invited_by).strip().lower() or None) if invited_by is not None else None
    expires_norm = _parse_expires_at(expires_at)
    if scope == EXTERNAL_ACCOUNT_SCOPE:
        if is_admin or is_system_default:
            raise HTTPException(status_code=422, detail="External accounts cannot be admin or system default")
        leaked = [field for field in EXTERNAL_FORBIDDEN_CREDENTIAL_FIELDS if str(credential_values.get(field) or "").strip()]
        if leaked:
            raise HTTPException(
                status_code=422,
                detail=f"External accounts cannot receive household credentials ({', '.join(sorted(leaked))})",
            )
        # External accounts are outside the family; do not mark them as a family role.
    else:
        # Family accounts may carry allowed_apps field empty; keep normal.
        if expires_norm and is_system_default:
            raise HTTPException(status_code=422, detail="System default account cannot expire")
    return scope, apps, invited, expires_norm


@app.post("/api/users", response_model=UserRead)
def create_user(body: UserCreate, request: Request, session: Session = Depends(get_session), admin: User = Depends(require_api_key)):
    if not admin.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")

    def _coerce(val):
        if isinstance(val, str):
            val = val.strip()
        return val if val else None

    if any(_coerce(k) for k in [body.skylight_url, body.skylight_email, body.skylight_pass]) and admin.id != 1 and admin.username != "default":
        raise HTTPException(status_code=403, detail="Only the default system user (User 1) can configure Skylight system integration.")

    if body.family_role == "father" and not body.is_admin:
        raise HTTPException(status_code=422, detail="Make this account an admin before marking it Father")
    if body.mother_username and body.family_role not in roles.MINOR_FAMILY_ROLES:
        raise HTTPException(status_code=422, detail="A mother link only applies to a child or teen")
    if body.mother_username:
        _check_mother(session, body.username.lower(), body.mother_username)
    _check_abuse_ch_key({abuse_ch.FIELD: body.malwarebazaar_key})

    credential_values = {
        "nextcloud_url": body.nextcloud_url,
        "nextcloud_user": body.nextcloud_user,
        "nextcloud_pass": body.nextcloud_pass,
        "ha_url": body.ha_url,
        "ha_token": body.ha_token,
        "mailcow_url": body.mailcow_url,
        "mailcow_api_key": body.mailcow_api_key,
        "mail_user": body.mail_user,
        "mail_pass": body.mail_pass,
        "mailcow_address": body.mailcow_address,
    }
    account_scope, allowed_apps, invited_by, expires_at = _validate_account_scope_fields(
        account_scope=body.account_scope,
        is_admin=body.is_admin,
        is_system_default=body.is_system_default,
        allowed_apps=body.allowed_apps,
        invited_by=body.invited_by or admin.username,
        expires_at=body.expires_at,
        credential_values=credential_values,
    )
    if account_scope == EXTERNAL_ACCOUNT_SCOPE and body.family_role not in ("other",):
        # External accounts are not household family members.
        raise HTTPException(status_code=422, detail="External accounts cannot have a household family role")

    user = User(
        username=body.username.lower(),
        display_name=body.display_name,
        is_admin=body.is_admin,
        is_system_default=body.is_system_default,
        is_test_account=body.is_test_account,
        family_role=body.family_role,
        mother_username=(body.mother_username or "").strip().lower() or None,
        account_scope=account_scope,
        allowed_apps=_dump_allowed_apps(allowed_apps),
        invited_by=invited_by,
        expires_at=expires_at,
        password_hash=hash_password(body.password) if body.password else None,
        nextcloud_url=_coerce(body.nextcloud_url),
        nextcloud_user=_coerce(body.nextcloud_user),
        nextcloud_pass_enc=encrypt(_coerce(body.nextcloud_pass)) if _coerce(body.nextcloud_pass) else None,
        ha_url=_coerce(body.ha_url),
        ha_token_enc=encrypt(_coerce(body.ha_token)) if _coerce(body.ha_token) else None,
        github_url=_coerce(body.github_url),
        github_user=_coerce(body.github_user),
        github_token_enc=encrypt(_coerce(body.github_token)) if _coerce(body.github_token) else None,
        gitlab_url=_coerce(body.gitlab_url),
        gitlab_user=_coerce(body.gitlab_user),
        gitlab_token_enc=encrypt(_coerce(body.gitlab_token)) if _coerce(body.gitlab_token) else None,
        audiobookshelf_url=normalize_abs_url(_coerce(body.audiobookshelf_url)),
        audiobookshelf_user=_coerce(body.audiobookshelf_user),
        audiobookshelf_pass_enc=encrypt(_coerce(body.audiobookshelf_pass)) if _coerce(body.audiobookshelf_pass) else None,
        audiobookshelf_api_key_enc=encrypt(_coerce(body.audiobookshelf_api_key)) if _coerce(body.audiobookshelf_api_key) else None,
        mailcow_url=_coerce(body.mailcow_url),
        mailcow_api_key_enc=encrypt(_coerce(body.mailcow_api_key)) if _coerce(body.mailcow_api_key) else None,
        mail_user=_coerce(body.mail_user),
        mailcow_address=_coerce(body.mailcow_address),
        mail_pass_enc=encrypt(_coerce(body.mail_pass)) if _coerce(body.mail_pass) else None,
        email=_coerce(body.email),
        mass_url=_coerce(body.mass_url),
        mass_token_enc=encrypt(_coerce(body.mass_token)) if _coerce(body.mass_token) else None,
        huggingface_token_enc=encrypt(_coerce(body.huggingface_token)) if _coerce(body.huggingface_token) else None,
        malwarebazaar_key_enc=encrypt(_coerce(body.malwarebazaar_key)) if _coerce(body.malwarebazaar_key) else None,
        skylight_url=_coerce(body.skylight_url),
        skylight_email=_coerce(body.skylight_email),
        skylight_pass_enc=encrypt(_coerce(body.skylight_pass)) if _coerce(body.skylight_pass) else None,
        skylight_enabled=body.skylight_enabled
    )
    _store_user_api_key(user, body.api_key or os.urandom(24).hex())
    session.add(user)
    session.commit()
    session.refresh(user)
    if user.family_role in roles.MINOR_FAMILY_ROLES:
        _force_minor_activity_sharing(session, user)
        session.commit()
    family_changed = roles.sync_family_role(session, user)
    auto_changed = roles.sync_auto_roles(session, user)
    if family_changed or auto_changed:
        session.commit()
    _audit(request, session, "user.create", user.username, actor=admin, before={}, after=audit.snapshot(user))

    # Provision accounts for external services (best-effort, non-fatal)
    def _resolve_ma(session: Session, user: User):
        granted = set(_granted_services(session, user.username))
        return _resolve_music_assistant(session, user, granted, may_provision=True)

    def _sync_ma_abs(session: Session, user: User):
        return _sync_user_ma_audiobookshelf(session, user, best_effort=True, remove_if_unconfigured=False)

    try:
        if account_scope == EXTERNAL_ACCOUNT_SCOPE:
            provisioning_results = {}
        else:
            provisioning_results = onboarding.provision_new_user_accounts(
                session,
                user,
                admin=admin,
                raw_password=body.password,
                resolve_ma_fn=_resolve_ma,
                sync_ma_abs_fn=_sync_ma_abs,
            )
        # Audit account provisioning if any service ran (status != 'skipped')
        ran_any = any(v.get("status") in ("created", "linked") for v in provisioning_results.values())
        if ran_any:
            changes = [
                {"field": f"provisioning.{svc}", "change": "set", "to": result.get("status")}
                for svc, result in provisioning_results.items()
                if result.get("status") in ("created", "linked")
            ]
            _audit(request, session, "user.accounts_provisioned", user.username, actor=admin, changes=changes)
    except Exception as exc:
        log.warning(f"[onboarding] Unexpected error during account provisioning for {user.username}: {exc}")

    return user

def _require_assignment_admin(
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
) -> User:
    """Dependency: only someone with devices.assign may grant or revoke a device.

    Writing an assignment IS granting control of a real device. Without this
    any authenticated user could assign an entity to themselves and walk
    straight past both DeviceAssignment and entity protection.
    """
    if not roles.has_permission(session, user, "devices.assign"):
        raise HTTPException(status_code=403, detail="You can't assign devices to users.")
    return user


def _assignment_read(row: DeviceAssignment) -> DeviceAssignmentRead:
    return DeviceAssignmentRead(
        id=row.id or 0,
        device_id=row.device_id,
        user_id=row.user_id or 0,
        username=row.user.username if row.user else "",
        revoked=row.revoked,
    )


def _assignments_for(session: Session, device_id: str, username: str | None = None) -> list[DeviceAssignment]:
    """A device's assignments, or only the named user's."""
    query = select(DeviceAssignment).where(DeviceAssignment.device_id == device_id)
    if username:
        user = session.exec(select(User).where(User.username == username.lower())).first()
        if not user:
            return []
        query = query.where(DeviceAssignment.user_id == (user.id or 0))
    return list(session.exec(query).all())


def _grant_device(session: Session, body: DeviceAssignmentCreate, *, keep_revoked: bool = False) -> DeviceAssignmentRead:
    """Let one more user control a device; the others keep it.

    ``keep_revoked`` is for automatic grants: rediscovering an entity must not
    undo an admin's revoke.
    """
    target = session.exec(select(User).where(User.username == body.username.lower())).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    row = session.exec(
        select(DeviceAssignment).where(
            DeviceAssignment.device_id == body.device_id,
            DeviceAssignment.user_id == (target.id or 0),
        )
    ).first()
    if row is None:
        row = DeviceAssignment(device_id=body.device_id, user_id=target.id or 0, revoked=body.revoked)
    elif not keep_revoked:
        row.revoked = body.revoked
    session.add(row)
    session.commit()
    session.refresh(row)
    return _assignment_read(row)


@app.get("/api/devices", response_model=list[DeviceAssignmentRead])
def list_devices(session: Session = Depends(get_session), _: User = Depends(require_api_key)):
    return [_assignment_read(d) for d in session.exec(select(DeviceAssignment)).all()]


@app.post("/api/devices", response_model=DeviceAssignmentRead)
def add_device(
    body: DeviceAssignmentCreate,
    session: Session = Depends(get_session),
    admin: User = Depends(_require_assignment_admin),
):
    return _grant_device(session, body)


@app.delete("/api/devices/{device_id}")
def remove_device(
    device_id: str,
    username: str | None = None,
    session: Session = Depends(get_session),
    admin: User = Depends(_require_assignment_admin),
):
    """Take the device away from ``username``, or from everyone when omitted."""
    rows = _assignments_for(session, device_id, username)
    if not rows:
        raise HTTPException(status_code=404, detail="Device assignment not found.")
    for row in rows:
        session.delete(row)
    session.commit()
    return {"status": "SUCCESS"}


@app.post("/api/devices/{device_id}/revoke")
def revoke_device(
    device_id: str,
    username: str | None = None,
    session: Session = Depends(get_session),
    admin: User = Depends(_require_assignment_admin),
):
    """Revoke ``username``'s use of the device, or everyone's when omitted."""
    rows = _assignments_for(session, device_id, username)
    if not rows:
        raise HTTPException(status_code=404, detail="Device assignment not found.")
    revoked = [row for row in rows if not row.revoked]
    if not revoked:
        return {"status": "SUCCESS", "message": "Device already revoked."}
    for row in revoked:
        row.revoked = True
        session.add(row)
    session.commit()
    names = ", ".join(sorted(row.user.username for row in revoked if row.user)) or "unknown"
    return {"status": "SUCCESS", "message": f"Device '{device_id}' revoked (was assigned to {names})."}

# --- Entity Protection --------------------------------------------------------
# A protected entity is one whose physical state only admins (plus the users on
# its own permit list) may change. This is the single authority for that rule:
# Execution asks for it per request and hides the entity from users who have no
# permit, so a stale DeviceAssignment row cannot re-open a locked entity.

# A Home Assistant entity id is one `domain.object_id` segment, so the route
# deliberately uses the *default* path converter rather than ``:path``: an id
# containing ``/`` then fails to match the route at all. ``:path`` looked
# harmless, but URL normalisation resolves ``a/../b`` before routing, so it let
# a single request lock `light.kitchen` while naming `climate.hallway`. The
# pattern below is anchored for the same reason.
_ENTITY_ID_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")


def _permitted_usernames(row: EntityProtection) -> list[str]:
    """Decode the JSON permit list. A corrupt value is an error, not a grant."""
    raw = (row.permitted_usernames or "[]").strip()
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as e:
        raise HTTPException(
            status_code=500,
            detail=(
                f"Entity protection for '{row.entity_id}' has a corrupt "
                f"permitted_usernames value. Fix it in Identity -> Entity Protection."
            ),
        ) from e
    if not isinstance(parsed, list):
        raise HTTPException(
            status_code=500,
            detail=(
                f"Entity protection for '{row.entity_id}' has a non-list "
                f"permitted_usernames value. Fix it in Identity -> Entity Protection."
            ),
        )
    return [str(name).strip().lower() for name in parsed if str(name).strip()]


def _protection_read(row: EntityProtection) -> EntityProtectionRead:
    return EntityProtectionRead(
        entity_id=row.entity_id,
        permitted_usernames=_permitted_usernames(row),
        granted_by=row.granted_by,
        granted_at=row.granted_at,
        note=row.note,
        area_id=row.area_id,
    )


def _entity_protection_rows(session: Session) -> list[EntityProtection]:
    return list(session.exec(select(EntityProtection)).all())


def _permitted_protected_entity_ids(session: Session, user: User) -> list[str]:
    """Protected entity ids this user may control, beyond the admin bypass.

    The system default user is always permitted: it is the household's shared
    account and the one an admin uses to bootstrap the home.
    """
    rows = _entity_protection_rows(session)
    if roles.has_permission(session, user, "devices.use_locked") or _is_system_default_user(user):
        return [row.entity_id for row in rows]
    username = (user.username or "").lower()
    return [
        row.entity_id
        for row in rows
        if username in _permitted_usernames(row)
    ]


def _require_protection_admin(
    user: User = Depends(require_api_key),
    session: Session = Depends(get_session),
) -> User:
    """Dependency: entity protection is admin-only, for reads and writes alike.

    Protection is the only thing standing between a normal user and the house,
    so a non-admin must never be able to lock, unlock, or widen a permit list.
    """
    if not roles.has_permission(session, user, "devices.lock"):
        raise HTTPException(status_code=403, detail="You can't lock or unlock devices.")
    return user


@app.get("/api/entity-protection", response_model=list[EntityProtectionRead])
def list_entity_protection(
    session: Session = Depends(get_session),
    admin: User = Depends(_require_protection_admin),
):
    """Every protected entity and who may still control it. Admin only."""
    return [_protection_read(row) for row in _entity_protection_rows(session)]


def _protection_changes(before: dict, after: dict) -> list[dict]:
    """What changed in a lock, with the values that are safe to keep.

    ``audit.diff`` strips every non-boolean value; for a lock that is too little
    to answer "who may still open the front door?". A permission list and its
    note are admin-visible facts (``GET /api/entity-protection`` returns both),
    never secrets, so the before/after values are kept for the three lock fields.
    """
    changes = audit.diff(before, after)
    for entry in changes:
        field = entry["field"]
        if field in ("protected", "permitted_usernames", "note", "area_id"):
            entry["from"] = before.get(field)
            entry["to"] = after.get(field)
    return changes


@app.put("/api/entity-protection/{entity_id}", response_model=EntityProtectionRead)
def set_entity_protection(
    entity_id: str,
    body: EntityProtectionUpdate,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(_require_protection_admin),
):
    """Lock or release one entity. Admin only.

    `protected: false` releases the lock and forgets the permit list, so the
    entity reverts to plain DeviceAssignment rules with no stale state left.

    Every change is recorded as a structured audit event (``entity_protection.lock``
    for a new lock, ``entity_protection.update`` when an existing lock's permit
    list or note changes, ``entity_protection.release`` when it is unlocked), so
    an admin can query who changed which lock and what the state was before and
    after. Recording never raises: a failed audit line must not undo the change.
    """
    entity_id = entity_id.strip()
    if not _ENTITY_ID_RE.match(entity_id):
        raise HTTPException(
            status_code=400,
            detail=(
                f"'{entity_id}' is not a Home Assistant entity id "
                "(expected something like 'climate.hallway')."
            ),
        )

    row = session.exec(
        select(EntityProtection).where(EntityProtection.entity_id == entity_id)
    ).first()
    if row and not body.protected:
        # Snapshot the lock before deleting it: after commit the row is gone.
        before = {
            "protected": True,
            "permitted_usernames": _permitted_usernames(row),
            "note": row.note,
            "area_id": row.area_id,
        }
        session.delete(row)
        session.commit()
        after = {"protected": False, "permitted_usernames": [], "note": None, "area_id": None}
        _audit(
            request,
            session,
            "entity_protection.release",
            entity_id,
            actor=admin,
            changes=_protection_changes(before, after),
        )
        return EntityProtectionRead(
            entity_id=entity_id,
            permitted_usernames=[],
            note=f"Released by @{admin.username} on {dt.now(UTC).isoformat()}",
        )
    if row is None and not body.protected:
        # Releasing something that was never locked changes nothing. Falling
        # through to the create branch used to write a lock the caller never
        # asked for, so a stale "release" click could protect an entity.
        return EntityProtectionRead(entity_id=entity_id, permitted_usernames=[])

    # Unknown usernames are rejected rather than stored, so a typo cannot
    # silently hand a permit to nobody.
    wanted = [str(name).strip().lower() for name in body.permitted_usernames if str(name).strip()]
    unknown = [
        name for name in wanted
        if not session.exec(select(User).where(User.username == name)).first()
    ]
    if unknown:
        raise HTTPException(
            status_code=400,
            detail=f"Unknown username(s) in the permit list: {', '.join(sorted(unknown))}.",
        )

    now = dt.now(UTC).isoformat()
    if row is None:
        before = {"protected": False, "permitted_usernames": [], "note": None, "area_id": None}
        row = EntityProtection(
            entity_id=entity_id,
            permitted_usernames=json.dumps(wanted),
            granted_by=admin.username,
            granted_at=now,
            note=body.note,
            area_id=body.area_id,
        )
        session.add(row)
        action = "entity_protection.lock"
    else:
        before = {
            "protected": True,
            "permitted_usernames": _permitted_usernames(row),
            "note": row.note,
            "area_id": row.area_id,
        }
        row.permitted_usernames = json.dumps(wanted)
        row.granted_by = admin.username
        row.granted_at = now
        if body.note is not None:
            row.note = body.note
        # An omitted area_id leaves the stored binding alone (the admin panel
        # does not send it): only an explicit value -- or an explicit null, to
        # clear -- rewires the rename rebind.
        if "area_id" in body.model_fields_set:
            row.area_id = body.area_id
        session.add(row)
        action = "entity_protection.update"
    session.commit()
    session.refresh(row)
    result = _protection_read(row)
    _audit(
        request,
        session,
        action,
        entity_id,
        actor=admin,
        changes=_protection_changes(
            before,
            {
                "protected": True,
                "permitted_usernames": result.permitted_usernames,
                "note": result.note,
                "area_id": result.area_id,
            },
        ),
    )
    return result


# --- Device Matrix (UI Contract) ---
@app.get("/api/internal/router")
def internal_router(session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: the home router's read-only login for the control plane's
    monitor (docs/NETWORK.md). Kept out of /api/resolve, which hands a user's
    credentials to every service on every request."""
    user = session.get(User, 1)
    if not user or not user.router_url:
        return {"url": None, "user": None, "password": None, "cert_sha256": None}
    return {
        "url": user.router_url,
        "user": user.router_user,
        "password": decrypt(user.router_pass_enc) if user.router_pass_enc else None,
        "cert_sha256": user.router_cert_sha256,
    }


@app.get("/api/internal/owned-devices/{username}")
def internal_owned_devices(username: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: the phones and tablets assigned to a person (the sleep estimate
    joins their overnight use), and for each one the app build it runs and
    when it was last seen (telemetry's missed-update reminder reads those)."""
    rows = session.exec(
        select(Device).where(
            Device.owner_username == username.strip().lower(),
            Device.kind.in_(MOBILE_DEVICE_KINDS),
        )
    ).all()
    return {
        "devices": [row.device_key for row in rows],
        "details": [
            {
                "device_key": row.device_key,
                "kind": row.kind,
                "label": row.label or row.model or row.kind,
                "app_build": row.app_build,
                "last_seen_at": row.last_seen_at,
                "revoked": bool(row.revoked),
            }
            for row in rows
        ],
    }


@app.get("/api/internal/device-registered/{device_key}")
def internal_device_registered(device_key: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: whether a phone or tablet with this key has registered."""
    row = session.exec(select(Device).where(Device.device_key == device_key.strip())).first()
    return {
        "registered": bool(row and row.kind in MOBILE_DEVICE_KINDS),
        "owner": row.owner_username if row else None,
        "build_channel": (row.build_channel or "stable") if row else None,
        "kind": row.kind if row else None,
    }


@app.post("/api/internal/device-key/verify")
def internal_device_key_verify(body: dict, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: resolve a Windows agent's device-scoped key to its device.

    The gateway uses this to attribute the PC's usage and tamper reports to
    the member the device is assigned to; the agent itself never has to know
    any wider credential.
    """
    key = str((body or {}).get("key") or "").strip()
    device = _device_for_agent_key(session, f"Bearer {key}" if key else None)
    if device is None:
        raise HTTPException(status_code=401, detail="No such device key")
    return {"device_key": device.device_key, "owner_username": device.owner_username, "kind": device.kind}


@app.post("/api/internal/audit")
def internal_audit_event(body: dict, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: record an audit event (never secrets)."""
    payload = body or {}
    action = str(payload.get("action") or "").strip()
    if not action:
        raise HTTPException(status_code=400, detail="action is required")
    target = str(payload.get("target") or "").strip() or None
    actor = str(payload.get("actor") or "internal").strip() or "internal"
    actor_kind = str(payload.get("actor_kind") or "user").strip() or "user"
    changes = payload.get("changes") if isinstance(payload.get("changes"), list) else []
    note = str(payload.get("note") or "") or None
    source = str(payload.get("source") or "") or None
    audit.record(
        session,
        actor=actor,
        actor_kind=actor_kind,
        action=action,
        target=target,
        changes=changes,
        source=source,
        client=None,
        user_agent=None,
        note=note,
    )
    return {"ok": True}


@app.get("/api/internal/user-device-assignments")
def internal_user_device_assignments(
    username: str,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Internal: what this user may control.

    `device_ids` is the plain DeviceAssignment grant (unprotected entities).
    `protected_entity_ids` is every locked entity; a caller must not treat it
    as a grant, it only says the entity exists and is locked.
    `permitted_entity_ids` is the subset of locked entities this user may
    actually control. Admins and the system default user get all of them.
    """
    user = session.exec(select(User).where(User.username == username)).first()
    if username == HOUSEHOLD_IDENTITY:
        # The household is who a kiosk or a voice satellite acts as when no
        # speaker is recognised (resolve_credentials' household mode): the
        # shared home credentials, never an admin.
        # What it may use is an admin's choice (household_device_access):
        # "unlocked" is every device that is not locked, as anyone at home could
        # by hand, and a locked one (a door lock, the garage) still needs a
        # person it recognises; "none" is nothing. Before, the missing account
        # answered "nothing" whatever was wanted, and "turn off the piano lamp"
        # by voice got "Access denied".
        return {
            "device_ids": [],
            "protected_entity_ids": [p.entity_id for p in _entity_protection_rows(session)],
            "permitted_entity_ids": [],
            "all_unprotected": household_device_access(session) == "unlocked",
            "entity_scopes": [],
        }
    if not user:
        return {
            "device_ids": [],
            "protected_entity_ids": [],
            "permitted_entity_ids": [],
            "entity_scopes": [],
        }
    rows = session.exec(
        select(DeviceAssignment).where(
            DeviceAssignment.user_id == (user.id or 0),
            DeviceAssignment.revoked == False,  # noqa: E712
        )
    ).all()
    protections = _entity_protection_rows(session)
    return {
        "device_ids": [r.device_id for r in rows],
        "protected_entity_ids": [p.entity_id for p in protections],
        "permitted_entity_ids": _permitted_protected_entity_ids(session, user),
        # Every unlocked entity, assigned or not (role permission).
        "all_unprotected": roles.has_permission(session, user, "devices.use_all"),
        # Role-granted generic entity scopes (e.g. weather/sun for everyone).
        "entity_scopes": roles.entity_scopes(session, user),
    }


@app.get("/api/internal/voice-for")
def internal_voice_for(
    speaker: str | None = None,
    entity_id: str | None = None,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Internal: whose voice a spoken reply uses, and which.

    The recognised speaker's chosen voice first; else the one person the
    device (a voice satellite) is assigned to; else none, which means Jarvis's
    own voice. A device shared by several people speaks as Jarvis.
    """
    def chosen(user: User | None) -> str | None:
        return (user.preferred_tts_voice or None) if user else None

    if speaker:
        person = session.exec(select(User).where(User.username == speaker.strip().lower())).first()
        if chosen(person):
            return {"voice": chosen(person), "person": person.username, "why": "speaker"}
    if entity_id:
        device = hub_devices.owner_for(session, entity_id)
        if device and device.get("username"):
            owner = session.exec(select(User).where(User.username == device["username"])).first()
            if chosen(owner):
                return {"voice": chosen(owner), "person": owner.username, "why": "device"}
    return {"voice": None, "person": None, "why": "jarvis"}


@app.get("/api/internal/validate-api-key")
def internal_validate_api_key(
    api_key: str | None = Header(None, alias="X-Api-Key"),
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Internal: is this API key real, and whose is it?

    Deliberately has **no** fallback of any kind, which is what makes it safe
    to use as an authentication gate. `POST /api/resolve` still uses the
    system-default (admin) fallback for a request with no identifier at all, so
    a caller that validated a *missing* key through it would receive the
    administrator. This endpoint answers only "did this exact key
    authenticate", and 401s otherwise.

    Do not add a fallback here; that is the whole point of the endpoint.

    The key arrives in the ``X-Api-Key`` header, never the query string:
    a URL goes into the access log, and this is called ~1,000 times an hour.
    """
    if not api_key or not api_key.strip():
        raise HTTPException(status_code=400, detail="api_key is required")
    user = _find_user_for_api_key(session, api_key)
    if not user:
        raise sign_in_reset.refusal(session, api_key)
    # The gateway's strict auth gate calls this endpoint: an expired account's
    # key must fail here as well, not only later in /api/resolve.
    _require_active_account(user)
    return {
        "user": user.username,
        "user_id": user.id or 0,
        "is_admin": bool(user.is_admin),
        "is_system_default": bool(user.is_system_default),
        "is_test_account": bool(getattr(user, "is_test_account", False)),
        "family_role": getattr(user, "family_role", "other"),
    }


@app.get("/api/users/devices", response_model=list[DeviceAssignmentRead])
def list_devices_ui(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    query = select(DeviceAssignment)
    if not roles.has_permission(session, user, "devices.assign"):
        query = query.where(DeviceAssignment.user_id == (user.id or 0))
    return [_assignment_read(d) for d in session.exec(query).all()]

@app.post("/api/users/devices", response_model=DeviceAssignmentRead)
def add_device_ui(
    body: DeviceAssignmentCreate,
    session: Session = Depends(get_session),
    authorization: str = Header(None),
    x_internal_secret: str = Header(None, alias="X-Internal-Secret")
):
    # Internal calls (Gateway's entity auto-discovery) send only
    # X-Internal-Secret; a user request must be an admin or home manager,
    # because writing an assignment grants control of a real device.
    is_internal = _matches_internal_secret(x_internal_secret)
    if not is_internal:
        if not authorization:
            raise HTTPException(status_code=401, detail="Missing authorization")
        caller = require_api_key(authorization, session)
        if not roles.has_permission(session, caller, "devices.assign"):
            raise HTTPException(status_code=403, detail="You can't assign devices to users.")
    return _grant_device(session, body, keep_revoked=is_internal)

# Auth & Discovery

# Sign-in failures, pruned to a window. Kept in-process: this
# is one household on one server, and a restart clearing the counters is
# acceptable. Two keys are kept so neither a single username nor a single
# source can be hammered.
_LOGIN_FAILURES: dict[str, list[float]] = {}
_LOGIN_WINDOW_S = 900
_LOGIN_MAX_PER_USER = 5
_LOGIN_MAX_PER_IP = 20


def _recent_failures(key: str, now: float) -> list[float]:
    recent = [t for t in _LOGIN_FAILURES.get(key, []) if now - t < _LOGIN_WINDOW_S]
    _LOGIN_FAILURES[key] = recent
    return recent


@app.post("/api/auth/login", response_model=LoginResponse)
def login(req: LoginRequest, request: Request, session: Session = Depends(get_session)):
    now = time.monotonic()
    ip = (request.client.host if request.client else "") or "unknown"
    user_key = f"user:{req.username.strip().lower()}"
    ip_key = f"ip:{ip}"
    if (
        len(_recent_failures(user_key, now)) >= _LOGIN_MAX_PER_USER
        or len(_recent_failures(ip_key, now)) >= _LOGIN_MAX_PER_IP
    ):
        central_audit("auth.sign_in_blocked", user=req.username, origin=ip, service="identity", reason="too_many_attempts")
        raise HTTPException(
            status_code=429,
            detail="Too many sign-in attempts. Wait fifteen minutes, then try again.",
        )

    user = session.exec(select(User).where(User.username == req.username)).first()
    if not user or not user.password_hash:
        _recent_failures(user_key, now).append(now)
        _recent_failures(ip_key, now).append(now)
        central_audit("auth.sign_in_failed", user=req.username, origin=ip, service="identity", reason="unknown_user")
        raise HTTPException(status_code=401, detail="Invalid username or password")

    if not verify_password(req.password, user.password_hash):
        _recent_failures(user_key, now).append(now)
        _recent_failures(ip_key, now).append(now)
        central_audit("auth.sign_in_failed", user=user.username, origin=ip, service="identity", reason="bad_password")
        raise HTTPException(status_code=401, detail="Invalid username or password")
    # An expired account must not sign in and mint a session key, even though
    # every later API call would refuse it anyway.
    _require_active_account(user)

    _LOGIN_FAILURES.pop(user_key, None)
    _LOGIN_FAILURES.pop(ip_key, None)
    central_audit("auth.sign_in", user=user.username, origin=ip, service="identity")

    session_key = _get_user_api_key(user)
    if not session_key:
        session_key = _store_user_api_key(user, os.urandom(24).hex())
        session.add(user)
        session.commit()
        session.refresh(user)

    return LoginResponse(
        api_key=session_key or "",
        username=user.username,
        is_admin=user.is_admin,
        account_scope=str(getattr(user, "account_scope", "family") or "family"),
        allowed_apps=_normalize_allowed_apps(getattr(user, "allowed_apps", None)),
    )

_DUMMY_PASSWORD_HASH = "pbkdf2_sha256$" + "00" * 16 + "$" + "00" * 32


@app.post("/api/internal/verify-password")
def internal_verify_password(
    body: dict,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Internal: is this the account's password? For HomeHub's login with a Jarvis account.

    Answers ``{"ok": true, "id", "username"}`` or 401; never the password, its hash or an API key, and it
    issues no session. The same per-username failure counter as ``/api/auth/login`` applies (five failures in
    fifteen minutes lock the username out of both), so a caller cannot use this route to guess around it.
    There is no per-address limit: every request comes from the calling service, which keeps its own.
    """
    username = str((body or {}).get("username") or "").strip().lower()
    password = str((body or {}).get("password") or "")
    now = time.monotonic()
    user_key = f"user:{username}"
    if not username or len(username) > 128 or len(password) > 1024:
        raise HTTPException(status_code=401, detail="Invalid username or password")
    if len(_recent_failures(user_key, now)) >= _LOGIN_MAX_PER_USER:
        raise HTTPException(status_code=429, detail="Too many sign-in attempts. Wait fifteen minutes, then try again.")
    user = session.exec(select(User).where(User.username == username)).first()
    # An unknown username costs the same hashing time as a known one, so timing does not say which exist.
    stored = user.password_hash if user and user.password_hash else _DUMMY_PASSWORD_HASH
    if not verify_password(password, stored) or not user or not user.password_hash:
        _recent_failures(user_key, now).append(now)
        raise HTTPException(status_code=401, detail="Invalid username or password")
    _LOGIN_FAILURES.pop(user_key, None)
    return {"ok": True, "id": user.id, "username": user.username}


# -- Unified login: OAuth2 authorization code + PKCE (docs/UNIFIED_LOGIN.md) -------------------
#
# Jarvis is its own identity provider for household clients (HomeHub, Alpaca,
# Curator, the UI itself). A client sends the browser to the UI's
# /oauth/authorize page; the signed-in browser buys a short-lived single-use
# code here with its own API key; the client trades code + PKCE verifier at
# /api/oauth/token for a 15-minute access token. The user's long-lived API key
# never leaves the browser: no client ever receives it, and no secret is ever
# placed in a redirect. The registry and the signing secret are configuration
# (services/identity/oauth.py), never values from source.

class OAuthAuthorizeRequest(BaseModel):
    client_id: str
    redirect_uri: str
    state: str
    code_challenge: str | None = None
    code_challenge_method: str = "S256"
    response_type: str = "code"
    scope: str | None = None
    nonce: str | None = None


_oauth_codes = oauth.CodeStore()
#: Failed token exchanges per IP, pruned to the same window as sign-ins: the
#: codes are 256-bit and single-use, but the endpoint still gets a counter.
_OAUTH_TOKEN_FAILURES: dict[str, list[float]] = {}
_OAUTH_MAX_TOKEN_FAILURES_PER_IP = 30


def _oauth_recent_failures(key: str, now: float) -> list[float]:
    recent = [t for t in _OAUTH_TOKEN_FAILURES.get(key, []) if now - t < _LOGIN_WINDOW_S]
    _OAUTH_TOKEN_FAILURES[key] = recent
    return recent


def _oauth_resolve_email(session: Session, user: User) -> str:
    """The account's unique, non-empty email for OIDC email claims.

    Missing or shared addresses are refused with a clear error rather than
    linking a MailCow (or other OIDC) account to the wrong person.
    """
    email = (user.email or "").strip()
    if not email:
        raise oauth.OAuthError(
            "invalid_request",
            f"Account {user.username!r} has no email configured; an OIDC email claim requires a unique email address.",
            status=400,
        )
    normalized = email.casefold()
    matches = [
        row for row in session.exec(select(User)).all()
        if (row.email or "").strip() and (row.email or "").strip().casefold() == normalized
    ]
    if len(matches) != 1 or matches[0].id != user.id:
        raise oauth.OAuthError(
            "invalid_request",
            f"Account {user.username!r} has an email shared with another account; "
            "an OIDC email claim requires a unique email address.",
            status=400,
        )
    return email


def _parse_basic_client_auth(header: str | None) -> tuple[str, str] | None:
    """Parse RFC 6749 HTTP Basic client credentials (URL-decoded, never logged)."""
    if header is None:
        return None
    scheme, _, encoded = header.strip().partition(" ")
    if scheme.lower() != "basic" or not encoded.strip():
        raise oauth.OAuthError(
            "invalid_client",
            "Only HTTP Basic client authentication is supported on this endpoint",
            status=401,
        )
    try:
        decoded = base64.b64decode(encoded.strip(), validate=True).decode("utf-8")
    except (binascii.Error, ValueError, UnicodeDecodeError):
        raise oauth.OAuthError(
            "invalid_client", "Malformed HTTP Basic client credentials", status=401
        ) from None
    if ":" not in decoded:
        raise oauth.OAuthError(
            "invalid_client", "Malformed HTTP Basic client credentials", status=401
        )
    raw_id, raw_secret = decoded.split(":", 1)
    client_id = unquote_plus(raw_id).strip()
    client_secret = unquote_plus(raw_secret)
    if not client_id or not client_secret:
        raise oauth.OAuthError(
            "invalid_client", "Malformed HTTP Basic client credentials", status=401
        )
    return client_id, client_secret


@app.post("/api/oauth/authorize")
def oauth_authorize(
    req: OAuthAuthorizeRequest,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Issue a single-use authorization code for a signed-in user.

    Called by the Jarvis UI's /oauth/authorize page with the browser's own API
    key. Every parameter is validated before a code exists: a registered
    client, an exact (or RFC 8252 loopback) redirect, a required state echoed
    back unchanged, a supported response_type/scope/nonce, and PKCE S256 when
    the client requires it (always for public clients; optional for
    confidential clients unless pkce_required is set).
    """
    ip = (_client_ip(request) or "unknown")
    client_id = (req.client_id or "").strip()
    if not client_id or len(client_id) > 128:
        raise HTTPException(status_code=400, detail="client_id is required (at most 128 characters)")
    state = req.state or ""
    if not state or len(state) > 2048 or any(c.isspace() for c in state):
        raise HTTPException(
            status_code=400,
            detail="state is required (1-2048 characters, no whitespace); it is echoed back unchanged",
        )
    response_type = (req.response_type or "").strip() or "code"
    if response_type != "code":
        raise HTTPException(status_code=400, detail="response_type must be code")
    try:
        scopes = oauth.parse_scope(req.scope)
    except oauth.OAuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.description or exc.code) from exc
    nonce = req.nonce
    if nonce is not None:
        if nonce == "":
            nonce = None
        elif len(nonce) > 2048 or any(ord(c) < 32 or ord(c) == 127 for c in nonce):
            raise HTTPException(
                status_code=400,
                detail="nonce must be at most 2048 characters with no control characters",
            )
    method = (req.code_challenge_method or "").strip() or "S256"
    if method != "S256":
        raise HTTPException(
            status_code=400,
            detail="code_challenge_method must be S256: PKCE uses SHA-256 (plain is not accepted)",
        )
    challenger_present = bool((req.code_challenge or "").strip())
    if challenger_present:
        challenge = (req.code_challenge or "").strip()
        if not oauth.verify_challenge_shape(challenge):
            raise HTTPException(
                status_code=400,
                detail="code_challenge must be 43-128 base64url characters (the S256 digest of the verifier)",
            )
    else:
        challenge = ""
    try:
        clients, source = oauth.load_clients(session)
    except oauth.OAuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.description or exc.code) from exc
    if source != "built-in defaults":
        log.info("oauth: client registry loaded from %s", source)
    client = clients.get(client_id)
    if client is None:
        central_audit("oauth.authorize_denied", user=user.username, origin=ip, service="identity",
                      reason=f"unknown_client:{client_id}"[:200])
        raise HTTPException(
            status_code=404,
            detail=(f"Unknown client_id {client_id!r}. Register it in OAUTH_CLIENTS_JSON or the "
                    "oauth_clients setting (see docs/UNIFIED_LOGIN.md)."),
        )
    if not oauth.match_redirect_uri(client["redirect_uris"], req.redirect_uri):
        central_audit("oauth.authorize_denied", user=user.username, origin=ip, service="identity",
                      reason=f"redirect_mismatch:{client_id}"[:200])
        raise HTTPException(
            status_code=400,
            detail=(f"redirect_uri is not registered for {client_id}. Registered: "
                    + ", ".join(client["redirect_uris"])),
        )
    confidential = bool(client.get("confidential", False))
    pkce_required = bool(client.get("pkce_required", not confidential))
    if not challenge and pkce_required:
        raise HTTPException(
            status_code=400,
            detail="code_challenge is required for this client (PKCE S256)",
        )
    try:
        code = _oauth_codes.issue(
            client_id,
            str(user.id or ""),
            challenge,
            req.redirect_uri,
            scopes=scopes,
            nonce=nonce,
            require_challenge=pkce_required,
        )
    except oauth.OAuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.description or exc.code) from exc
    central_audit("oauth.code_issued", user=user.username, origin=ip, service="identity", reason=client_id)
    # No secret in the answer: the code is bound to this client and challenge,
    # and the caller's API key is not echoed anywhere.
    return {"code": code, "state": state, "redirect_uri": req.redirect_uri,
            "expires_in": oauth.CODE_TTL_S, "token_type": "authorization_code"}


def _oauth_authenticate_client(
    session: Session,
    request: Request,
    form: dict[str, str],
) -> tuple[str, dict[str, Any]]:
    """Resolve and authenticate the OAuth client for a token request.

    Supports ``client_secret_basic`` and ``client_secret_post`` for confidential
    clients and public clients with no secret (PKCE only). Secrets and malformed
    credentials are never included in the error text.
    """
    basic_headers = {"WWW-Authenticate": 'Basic realm="jarvis-oauth"'}
    try:
        basic_auth = _parse_basic_client_auth(request.headers.get("authorization"))
    except oauth.OAuthError as exc:
        raise oauth.OAuthError(
            exc.code, exc.description or exc.code, exc.status, basic_headers
        ) from exc
    form_client_secret = form.get("client_secret") or ""
    if basic_auth is not None and form_client_secret:
        raise oauth.OAuthError(
            "invalid_request", "Use only one client authentication method", status=400
        )
    basic_client_id = basic_auth[0] if basic_auth is not None else ""
    form_client_id = (form.get("client_id") or "").strip()
    if basic_auth is not None and form_client_id and form_client_id != basic_client_id:
        raise oauth.OAuthError(
            "invalid_client",
            "client_id does not match the HTTP Basic client credentials",
            status=401,
            headers=basic_headers,
        )
    client_id = basic_client_id if basic_auth is not None else form_client_id
    provided_secret = basic_auth[1] if basic_auth is not None else form_client_secret
    if not client_id:
        raise oauth.OAuthError("invalid_request", "client_id is required", status=400)
    clients, _source = oauth.load_clients(session)
    if client_id not in clients:
        raise oauth.OAuthError("invalid_client", f"Unknown client_id {client_id!r}", status=400)
    client = clients[client_id]
    confidential = bool(client.get("confidential", False))
    if confidential:
        if not provided_secret:
            raise oauth.OAuthError(
                "invalid_client",
                "This client is confidential and must authenticate with its client secret",
                status=401,
                headers=basic_headers,
            )
        if not oauth.verify_client_secret(str(client.get("client_secret") or ""), provided_secret):
            raise oauth.OAuthError(
                "invalid_client", "Invalid client credentials", status=401, headers=basic_headers
            )
    else:
        if basic_auth is not None or form_client_secret:
            raise oauth.OAuthError(
                "invalid_client",
                "This client is public and must not send a client secret; use PKCE S256",
                status=401,
            )
    return client_id, client


def _oauth_issue_tokens(
    session: Session,
    *,
    client_id: str,
    client: dict[str, Any],
    user: User,
    scopes: tuple[str, ...],
    nonce: str | None,
) -> dict[str, Any]:
    """Build the token response for an authenticated user and scope set.

    Access tokens keep the legacy HS256 JWT shape; OIDC scopes add ``id_token``
    for League OIDC clients. The ``mailcow_template`` scope adds that claim to
    both tokens (and userinfo reads it from the same resolution path). The
    account's canonical ``email`` is resolved fail-closed when the email scope
    is requested. No secret is returned except the signed tokens themselves.
    """
    secret = oauth.token_secret(session)
    issued = int(time.time())
    oidc = "openid" in scopes
    resolved_email: str | None = None
    if "email" in scopes:
        resolved_email = _oauth_resolve_email(session, user)
    template: str | None = None
    if oauth.MAILCOW_TEMPLATE_SCOPE in scopes:
        template = oauth.mailcow_template_value(session, client)
    claims: dict[str, Any] = {
        "iss": oauth.ISSUER,
        "sub": str(user.id) if oidc else user.username,
        "aud": client_id,
        "uid": str(user.id),
        "name": user.display_name or "",
        "is_admin": bool(user.is_admin),
        "account_scope": str(getattr(user, "account_scope", FAMILY_ACCOUNT_SCOPE) or FAMILY_ACCOUNT_SCOPE),
        "allowed_apps": _normalize_allowed_apps(getattr(user, "allowed_apps", None)),
        "iat": issued,
        "exp": issued + oauth.ACCESS_TOKEN_TTL_S,
        "jti": uuid.uuid4().hex,
    }
    if scopes:
        claims["scope"] = " ".join(scopes)
    if template is not None:
        claims["mailcow_template"] = template
    token = oauth.sign_jwt(claims, secret)
    response_body: dict[str, Any] = {
        "access_token": token,
        "token_type": "Bearer",
        "expires_in": oauth.ACCESS_TOKEN_TTL_S,
    }
    if scopes:
        response_body["scope"] = " ".join(scopes)
    if oidc:
        issuer = oauth.issuer_url(session, for_discovery=False)
        id_claims: dict[str, Any] = {
            "iss": issuer,
            "sub": str(user.id),
            "aud": client_id,
            "iat": issued,
            "exp": issued + oauth.ACCESS_TOKEN_TTL_S,
        }
        if nonce:
            id_claims["nonce"] = nonce
        if "profile" in scopes:
            id_claims["name"] = (user.display_name or user.username) or user.username
            id_claims["preferred_username"] = user.username
        if "email" in scopes:
            id_claims["email"] = resolved_email
            id_claims["email_verified"] = True
        if template is not None:
            id_claims["mailcow_template"] = template
        response_body["id_token"] = oauth.sign_jwt(id_claims, secret)
    return response_body


@app.post("/api/oauth/token")
async def oauth_token(request: Request, session: Session = Depends(get_session)):
    """Exchange a code (or a refresh token) for short-lived tokens.

    Form-encoded per RFC 6749, with client authentication via HTTP Basic
    (``client_secret_basic``) or form post (``client_secret_post``) for
    confidential clients; public clients use PKCE only and must not send a
    secret. ``grant_type=authorization_code`` exchanges a single-use code bound
    to its client_id, redirect_uri and PKCE challenge; ``grant_type=refresh_token``
    burns a stored hashed refresh token (rotating it in the same family) and
    returns fresh access/id tokens with preserved claims and scopes. A code or
    refresh token whose account was deleted in the meantime is refused, never
    signed for a nobody. Refresh tokens are issued for OIDC and confidential
    flows; the answer is a 15-minute HS256 JWT plus optional id_token and
    refresh token. Failures are counted per (trusted) client IP and audited;
    codes, verifiers, refresh tokens, secrets and form bodies never appear in a
    log line or an answer.
    """
    raw = await request.body()
    if len(raw) > 16 * 1024:
        raise HTTPException(status_code=400, detail="Request body too large")
    pairs = parse_qsl(raw.decode("utf-8", "replace"), keep_blank_values=True)
    form = dict(pairs)
    # Trusted client IP: the gateway forwards the browser's real address with
    # the stack's internal secret (see _client_ip); a direct caller (HomeHub)
    # is counted by its socket address.
    ip = (_client_ip(request) or "unknown")
    fail_key = f"oauth_token:{ip}"
    now = time.monotonic()
    if len(_oauth_recent_failures(fail_key, now)) >= _OAUTH_MAX_TOKEN_FAILURES_PER_IP:
        raise HTTPException(
            status_code=429,
            detail="Too many token requests. Wait fifteen minutes, then try again.",
        )

    def refuse(code: str, description: str, status: int = 400, headers: dict[str, str] | None = None) -> JSONResponse:
        _oauth_recent_failures(fail_key, now).append(now)
        central_audit("oauth.token_denied", user="", origin=ip, service="identity",
                      reason=f"{code}:{description}"[:200])
        response_headers = {"Cache-Control": "no-store"}
        if headers:
            response_headers.update(headers)
        return JSONResponse({"error": code, "error_description": description},
                            status_code=status, headers=response_headers)

    if len({k for k, _ in pairs}) != len(pairs):
        # An ambiguous form is a refusal like any other: counted and audited,
        # not an uncounted 400 a prober can spam for free.
        return refuse("invalid_request", "A parameter was given twice")
    grant = form.get("grant_type") or ""
    if grant not in ("authorization_code", "refresh_token"):
        return refuse("unsupported_grant_type",
                      "Supported grant types: authorization_code and refresh_token")
    try:
        client_id, client = _oauth_authenticate_client(session, request, form)
        confidential = bool(client.get("confidential", False))
        pkce_required = bool(client.get("pkce_required", not confidential))
        if grant == "authorization_code":
            code = form.get("code") or ""
            verifier = form.get("code_verifier") or ""
            redirect_uri = form.get("redirect_uri") or ""
            if not code or not redirect_uri:
                return refuse("invalid_request", "client_id, code and redirect_uri are all required")
            if pkce_required and not verifier:
                return refuse("invalid_request", "code_verifier is required for this PKCE client")
            # The code is only honourable for the exact redirect_uri it was issued
            # with (RFC 6749 4.1.3): a stolen code + verifier pair is useless to a
            # client that cannot also replay the authorization request's redirect.
            record = _oauth_codes.redeem_full(code, client_id, redirect_uri)  # single use: burned whatever happens next
            if record.challenge:
                if not verifier or not oauth.verify_pkce_s256(verifier, record.challenge):
                    return refuse("invalid_grant", "Invalid code verifier")
            else:
                if pkce_required:
                    return refuse("invalid_grant", "This client requires PKCE S256")
                if verifier:
                    return refuse("invalid_grant", "code_verifier was supplied but this authorization used no PKCE")
            user_id = record.user_id
            user_row = session.exec(select(User).where(User.id == int(user_id))).first() if user_id.isdigit() else None
            if user_row is None:
                # The account was renamed or deleted between code and exchange:
                # never sign a token for an account that no longer exists.
                return refuse("invalid_grant", "The account behind this code no longer exists")
            if _is_account_expired(user_row):
                return refuse("invalid_grant", "The account behind this code has expired", status=403)
            scopes = record.scopes
            nonce = record.nonce
            body = _oauth_issue_tokens(
                session, client_id=client_id, client=client, user=user_row,
                scopes=scopes, nonce=nonce,
            )
            oidc = "openid" in scopes
            if oidc or confidential:
                body["refresh_token"] = oauth.issue_refresh_token(
                    session, client_id=client_id, user_id=int(user_row.id), scopes=scopes
                )
            session.commit()
            audit_reason = client_id
        else:
            raw_refresh = form.get("refresh_token") or ""
            if not raw_refresh:
                return refuse("invalid_request", "refresh_token is required")
            requested_scope = form.get("scope")
            requested_scopes = (
                oauth.parse_scope(requested_scope)
                if requested_scope is not None and requested_scope.strip()
                else None
            )
            record = oauth.redeem_refresh_token(
                session, raw_refresh, client_id, requested_scopes=requested_scopes,
            )
            # Burn the presented token immediately so a replay cannot race a retry.
            session.commit()
            scopes = (
                requested_scopes
                if requested_scopes is not None
                else tuple((record.scopes or "").split())
            )
            user_row = session.exec(select(User).where(User.id == int(record.user_id))).first()
            if user_row is None:
                return refuse("invalid_grant", "The account behind this refresh token no longer exists")
            if _is_account_expired(user_row):
                return refuse("invalid_grant", "The account behind this refresh token has expired", status=403)
            body = _oauth_issue_tokens(
                session, client_id=client_id, client=client, user=user_row,
                scopes=scopes, nonce=None,
            )
            body["refresh_token"] = oauth.issue_refresh_token(
                session, client_id=client_id, user_id=int(user_row.id),
                scopes=scopes, family=record.family,
            )
            session.commit()
            audit_reason = f"refresh:{client_id}"
        _OAUTH_TOKEN_FAILURES.pop(fail_key, None)  # a good exchange clears the counter
        central_audit("oauth.token_issued", user=user_row.username, origin=ip,
                      service="identity", reason=audit_reason)
        return JSONResponse(body, headers={"Cache-Control": "no-store"})
    except oauth.OAuthError as exc:
        return refuse(exc.code, exc.description or exc.code, exc.status, exc.headers)


@app.get("/api/oauth/userinfo")
def oauth_userinfo(
    request: Request,
    session: Session = Depends(get_session),
    authorization: str = Header(None),
):
    """Who the access token belongs to: ``uid``, ``username``, ``is_admin``, display ``name``.

    The token is verified (signature, expiry, issuer, audience) and the user
    is re-read **by uid** so a renamed or de-admined account answers with
    today's values, not the ones from fifteen minutes ago. A token whose
    account was deleted is refused with 401 - claims are never trusted for an
    account that no longer exists. OIDC-scoped tokens add the stable numeric
    ``sub`` (matching the id_token), ``preferred_username`` for profile, and a
    unique ``email``/``email_verified`` for email. ``persist=False``: this GET
    must not create the signing secret as a side effect (only a token exchange
    does that).
    """
    ip = (_client_ip(request) or "unknown")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="A Bearer access token is required",
                            headers={"WWW-Authenticate": "Bearer"})
    token = authorization.split(" ", 1)[1].strip()
    try:
        claims = oauth.verify_jwt(token, oauth.token_secret(session, persist=False))
    except oauth.OAuthError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.description or exc.code,
                            headers={"WWW-Authenticate": f'Bearer error="{exc.code}"'}) from exc
    uid = str(claims.get("uid") or "")
    user = session.exec(select(User).where(User.id == int(uid))).first() if uid.isdigit() else None
    if user is None:
        # Renamed accounts still resolve (the uid is stable); deleted ones do not.
        raise HTTPException(status_code=401, detail="The account behind this token no longer exists",
                            headers={"WWW-Authenticate": 'Bearer error="invalid_grant"'})
    username = user.username
    scope_claim = claims.get("scope")
    scopes = tuple(str(scope_claim).split()) if isinstance(scope_claim, str) and scope_claim else ()
    who: dict[str, Any] = {
        "sub": str(claims.get("sub") or username),
        "uid": str(user.id),
        "username": username,
        "is_admin": bool(user.is_admin),
        "account_scope": str(getattr(user, "account_scope", FAMILY_ACCOUNT_SCOPE) or FAMILY_ACCOUNT_SCOPE),
        "allowed_apps": _normalize_allowed_apps(getattr(user, "allowed_apps", None)),
        "name": (user.display_name or str(claims.get("name") or "")) or username,
        "client_id": claims.get("aud"),
    }
    if "openid" in scopes:
        who["sub"] = str(user.id)
    if "profile" in scopes:
        who["name"] = (user.display_name or username) or username
        who["preferred_username"] = username
    if "email" in scopes:
        try:
            email = _oauth_resolve_email(session, user)
        except oauth.OAuthError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail=exc.description or exc.code,
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            ) from exc
        who["email"] = email
        who["email_verified"] = True
    if oauth.MAILCOW_TEMPLATE_SCOPE in scopes:
        client_entry: dict[str, Any] | None = None
        try:
            clients, _source = oauth.load_clients(session)
            client_entry = clients.get(str(claims.get("aud") or ""))
        except oauth.OAuthError:
            # An unreadable client registry must not break userinfo for an
            # already-issued token; fall back to env/setting/default below.
            client_entry = None
        try:
            who["mailcow_template"] = oauth.mailcow_template_value(session, client_entry)
        except oauth.OAuthError as exc:
            raise HTTPException(
                status_code=exc.status,
                detail=exc.description or exc.code,
                headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
            ) from exc
    central_audit("oauth.userinfo", user=username, origin=ip, service="identity",
                  reason=str(claims.get("aud") or ""))
    return who


@app.get("/.well-known/openid-configuration")
@app.get("/api/oauth/.well-known/openid-configuration")
def oidc_discovery(session: Session = Depends(get_session)):
    """Standard OIDC discovery metadata for the configured public issuer."""
    try:
        return oauth.discovery_document(session, for_discovery=True)
    except oauth.OAuthError as exc:
        if exc.code == "not_configured":
            # Issuer not configured at all: discovery not available -> 404 Not Found
            return JSONResponse(
                {
                    "error": "not_found",
                    "error_description": "OIDC discovery not available; configure OAUTH_ISSUER_URL or oauth_issuer_url setting to the public base URL of Jarvis Identity.",
                },
                status_code=404,
            )
        if exc.code == "temporarily_unavailable":
            # Issuer configured but malformed: -> 503 Service Unavailable
            return JSONResponse(
                {"error": exc.code, "error_description": exc.description or exc.code},
                status_code=503,
                headers=exc.headers,
            )
        return JSONResponse(
            {"error": exc.code, "error_description": exc.description or exc.code},
            status_code=exc.status,
            headers=exc.headers,
        )


@app.post("/api/auth/change-password")
def change_password(body: ChangePasswordRequest, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    # Body model, not query param: the gateway proxies JSON bodies here and a
    # bare scalar would put the new password in URLs/access logs.
    user.password_hash = hash_password(body.new_password)
    # Rotate the session key. The key used to survive a password change, so
    # changing it did not sign anybody out - which is the one thing a person
    # expects it to do. The caller gets the new key back so the device they are
    # on stays signed in.
    new_key = _store_user_api_key(user, os.urandom(24).hex())
    session.add(user)
    session.commit()
    return {"status": "SUCCESS", "message": "Password updated", "api_key": new_key or ""}

def _is_secret_config_key(key: str) -> bool:
    """A test-connection field whose value must never reach a log line.

    Everything that holds a credential is masked: ``*_token``, ``*_pass``,
    ``*_api_key``, ``*_key`` and a bare ``api_key``. A field that does not look
    like a secret but was filled from a saved ``*_enc`` column is masked by the
    caller as well.
    """
    lowered = key.lower()
    return lowered == "api_key" or lowered.endswith(("_token", "_pass", "_api_key", "_key"))


#: Public SaaS git hosts, whose TLS certificate must be verified. A self-hosted
#: GitHub Enterprise / GitLab host keeps the insecure client for its own cert.
_PUBLIC_GIT_HOSTS = {"github.com", "api.github.com", "gitlab.com"}


def _test_connection_client(service: str, config: dict):
    """The pooled client a connection test should use for ``service``.

    GitHub and GitLab on their public SaaS hosts use the verifying
    ``get_client()``; private self-hosted services (Home Assistant, Nextcloud,
    Audiobookshelf, Music Assistant, Skylight) keep ``get_client_insecure()``
    for their self-signed certificates (services/common/http.py).
    """
    if service in ("Instagram", "Facebook", "Threads"):
        return get_client()
    url = {
        "GitHub": config.get("github_url") or "https://api.github.com",
        "GitLab": config.get("gitlab_url") or "https://gitlab.com",
    }.get(service)
    if url and (urlparse(url).hostname or "").lower() in _PUBLIC_GIT_HOSTS:
        return get_client()
    return get_client_insecure()


@app.post("/api/auth/test-connection")
async def test_connection(req: dict, session: Session = Depends(get_session), admin: User = Depends(require_api_key)):
    """Test a connection before saving."""
    service = req.get("service")
    config = dict(req.get("config") or {})
    # Saved secrets are never sent to the browser, so "Test" on an already
    # connected integration arrives with the token/password blank. Test with
    # the caller's own saved value instead of failing "Token is required".
    filled_from_saved: set[str] = set()
    for key in list(config):
        if not config.get(key) and isinstance(getattr(admin, f"{key}_enc", None), str):
            config[key] = _decrypt_field(getattr(admin, f"{key}_enc"))
            filled_from_saved.add(key)
    # Never log a secret: mask anything named like one, plus anything just
    # filled from a saved *_enc column (a decrypted value must not be logged).
    log.info(
        f"[test_connection] Testing {service} with config: "
        f"{ {k: '***' if _is_secret_config_key(k) or k in filled_from_saved else v for k, v in config.items()} }"
    )

    if service == "HomeHub" and not admin.is_admin:
        # HomeHub is the household's hub, set up as the homehub_url setting: an admin's job.
        raise HTTPException(status_code=403, detail="Only an admin can set up HomeHub")

    try:
        async with _test_connection_client(service, config) as client:
            if service == "HomeHub":
                # Only /health, which needs no login: the stack's own secret is never sent to
                # an address typed into a form. Saving it as homehub_url is what trusts it.
                url = str(config.get("homehub_url") or "").strip()
                if not url:
                    return {"status": "ERROR", "message": "The HomeHub address is required"}
                if urlparse(url).scheme not in ("http", "https") or not urlparse(url).hostname:
                    return {"status": "ERROR", "message": "The HomeHub address must start with http:// or https://"}
                resp = await client.get(f"{url.rstrip('/')}/health", timeout=aiohttp.ClientTimeout(total=5.0))
                if resp.status != 200:
                    return {"status": "ERROR", "message": f"That address answered {resp.status}, not as a HomeHub"}
                try:
                    payload = await resp.json(content_type=None)
                except (ValueError, aiohttp.ContentTypeError):
                    payload = None
                if not isinstance(payload, dict) or payload.get("service") != "homehub":
                    return {"status": "ERROR", "message": "Something answered at that address, but it is not a HomeHub"}
                loaded = payload.get("loaded")
                devices = payload.get("entities")
                parts = []
                if isinstance(loaded, int):
                    parts.append(f"{loaded} integrations loaded")
                if isinstance(devices, int):
                    parts.append(f"{devices} entities")
                suffix = f" ({', '.join(parts)})" if parts else ""
                return {"status": "SUCCESS", "message": f"Connected to HomeHub{suffix}"}

            if service == "Home Assistant":
                url = config.get("ha_url")
                token = config.get("ha_token")
                if not url or not token:
                    return {"status": "ERROR", "message": "URL and Token are required"}

                resp = await client.get(
                    f"{url.rstrip('/')}/api/config",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=aiohttp.ClientTimeout(total=5.0),
                )
                log.info(f"[test_connection] HA response: {resp.status}")
                if resp.status == 200:
                    return {"status": "SUCCESS", "message": "Connected to Home Assistant"}
                else:
                    return {"status": "ERROR", "message": f"HA returned {resp.status}: {(await resp.text())[:100]}"}

            elif service == "Nextcloud":
                url = config.get("nextcloud_url")
                user = config.get("nextcloud_user")
                password = config.get("nextcloud_pass")
                if not url or not user or not password:
                    return {"status": "ERROR", "message": "URL, User, and Password are required"}

                # /ocs/v1.php/cloud/users is admin-only provisioning and
                # reports a permission failure as HTTP 200 with
                # ocs.meta.statuscode 997/998, so read the caller's own account
                # and check the OCS status code instead (the same parse as
                # execution's nextcloud_client).
                resp = await client.get(
                    f"{url.rstrip('/')}/ocs/v2.php/cloud/user?format=json",
                    headers={"OCS-APIRequest": "true"},
                    auth=aiohttp.BasicAuth(user, password),
                    timeout=aiohttp.ClientTimeout(total=5.0),
                )
                if resp.status != 200:
                    return {"status": "ERROR", "message": f"Nextcloud returned {resp.status}"}
                try:
                    payload = await resp.json()
                    meta = (payload.get("ocs") or {}).get("meta") or {}
                    statuscode = int(meta.get("statuscode") or 0)
                except (AttributeError, TypeError, ValueError):
                    return {"status": "ERROR", "message": "Nextcloud returned an unexpected response"}
                if statuscode in (100, 200):
                    return {"status": "SUCCESS", "message": "Connected to Nextcloud"}
                return {"status": "ERROR", "message": f"Nextcloud returned OCS status {statuscode}"}

            elif service == "GitHub":
                url = config.get("github_url") or "https://api.github.com"
                token = config.get("github_token")
                if not token:
                    return {"status": "ERROR", "message": "Personal Token is required"}

                resp = await client.get(
                    f"{url.rstrip('/')}/user",
                    headers={"Authorization": f"token {token}"},
                    timeout=aiohttp.ClientTimeout(total=5.0),
                )
                if resp.status == 200:
                    json_data = await resp.json()
                    return {"status": "SUCCESS", "message": f"Connected to GitHub as {json_data.get('login')}"}
                else:
                    return {"status": "ERROR", "message": f"GitHub returned {resp.status}"}

            elif service == "GitLab":
                url = config.get("gitlab_url") or "https://gitlab.com"
                token = config.get("gitlab_token")
                if not token:
                    return {"status": "ERROR", "message": "Access Token is required"}

                resp = await client.get(
                    f"{url.rstrip('/')}/api/v4/user",
                    headers={"PRIVATE-TOKEN": token},
                    timeout=aiohttp.ClientTimeout(total=5.0),
                )
                if resp.status == 200:
                    json_data = await resp.json()
                    return {"status": "SUCCESS", "message": f"Connected to GitLab as {json_data.get('username')}"}
                else:
                    return {"status": "ERROR", "message": f"GitLab returned {resp.status}"}

            elif service == "Audiobookshelf":
                url = config.get("audiobookshelf_url") or config.get("abs_url")
                api_key = config.get("audiobookshelf_api_key")
                username = config.get("audiobookshelf_user") or config.get("abs_user")
                password = config.get("audiobookshelf_pass") or config.get("abs_pass")
                if not url:
                    return {"status": "ERROR", "message": "URL is required"}
                if api_key:
                    # An API key is enough on its own: ABS accepts it as a
                    # Bearer token on the authenticated /api/me route
                    # (verified live 2026-09-28; a bad key gets 401).
                    resp = await client.get(
                        f"{url.rstrip('/')}/api/me",
                        headers={"Authorization": f"Bearer {api_key}"},
                        timeout=aiohttp.ClientTimeout(total=5.0),
                    )
                    if resp.status == 200:
                        data = await resp.json()
                        return {"status": "SUCCESS", "message": f"Connected to Audiobookshelf as {data.get('username')}"}
                    return {"status": "ERROR", "message": f"Audiobookshelf returned {resp.status}: {(await resp.text())[:100]}"}
                if not username or not password:
                    return {"status": "ERROR", "message": "An API key, or username and password, are required"}

                # ABS logs in at the root /login, not /api/login (verified
                # live: /login -> 200, /api/login -> 401; see abs_client.py).
                resp = await client.post(
                    f"{url.rstrip('/')}/login",
                    json={"username": username, "password": password},
                    timeout=aiohttp.ClientTimeout(total=5.0),
                )
                if resp.status == 200:
                    data = await resp.json()
                    user_info = data.get("user", {})
                    return {"status": "SUCCESS", "message": f"Connected to Audiobookshelf as {user_info.get('username')}"}
                else:
                    return {"status": "ERROR", "message": f"Audiobookshelf returned {resp.status}: {(await resp.text())[:100]}"}

            elif service == "Music Assistant":
                # MA is token-only. Its JSON-RPC endpoint rejects a bad Bearer
                # token with 401 (verified live against MA 2.10.4 on
                # 2026-09-28), so one cheap read proves both reachability and
                # the token.
                url = config.get("mass_url")
                token = config.get("mass_token")
                if not url or not token:
                    return {"status": "ERROR", "message": "mass_url and mass_token are required"}

                resp = await client.post(
                    f"{url.rstrip('/')}/api",
                    json={
                        "message_id": uuid.uuid4().hex,
                        "command": "music/playlists/library_items",
                        "args": {},
                    },
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if resp.status == 200:
                    return {"status": "SUCCESS", "message": "Connected to Music Assistant"}
                return {"status": "ERROR", "message": f"Music Assistant returned {resp.status}: {(await resp.text())[:100]}"}

            elif service == "Instagram":
                token = config.get("instagram_access_token")
                account_id = (config.get("instagram_account_id") or "").strip()
                if not token:
                    return {"status": "ERROR", "message": "Instagram access token is required"}
                # Graph API: verify token by reading the IG user identity. Works for
                # Instagram Graph (Business/Creator) long-lived tokens.
                target = account_id or "me"
                resp = await client.get(
                    f"https://graph.facebook.com/v20.0/{target}",
                    params={"fields": "id,username", "access_token": token},
                    timeout=aiohttp.ClientTimeout(total=8.0),
                )
                if resp.status == 200:
                    data = await resp.json()
                    name = data.get("username") or data.get("id") or "account"
                    return {"status": "SUCCESS", "message": f"Connected to Instagram as {name}"}
                body = (await resp.text())[:160]
                return {"status": "ERROR", "message": f"Instagram returned {resp.status}: {body}"}

            elif service == "Facebook":
                token = config.get("facebook_access_token")
                page_id = (config.get("facebook_page_id") or "").strip()
                if not token:
                    return {"status": "ERROR", "message": "Facebook access token is required"}
                target = page_id or "me"
                resp = await client.get(
                    f"https://graph.facebook.com/v20.0/{target}",
                    params={"fields": "id,name", "access_token": token},
                    timeout=aiohttp.ClientTimeout(total=8.0),
                )
                if resp.status == 200:
                    data = await resp.json()
                    name = data.get("name") or data.get("id") or "account"
                    return {"status": "SUCCESS", "message": f"Connected to Facebook as {name}"}
                body = (await resp.text())[:160]
                return {"status": "ERROR", "message": f"Facebook returned {resp.status}: {body}"}

            elif service == "Threads":
                token = config.get("threads_access_token")
                user_id = (config.get("threads_user_id") or "").strip()
                if not token:
                    return {"status": "ERROR", "message": "Threads access token is required"}
                target = user_id or "me"
                resp = await client.get(
                    f"https://graph.threads.net/v1.0/{target}",
                    params={"fields": "id,username", "access_token": token},
                    timeout=aiohttp.ClientTimeout(total=8.0),
                )
                if resp.status == 200:
                    data = await resp.json()
                    name = data.get("username") or data.get("id") or "account"
                    return {"status": "SUCCESS", "message": f"Connected to Threads as {name}"}
                body = (await resp.text())[:160]
                return {"status": "ERROR", "message": f"Threads returned {resp.status}: {body}"}

            return {"status": "ERROR", "message": f"Service {service} not testable yet"}

    except aiohttp.InvalidURL:
        # A URL with no scheme (or otherwise unparseable) reaches here; tell the
        # user what to fix instead of echoing aiohttp's InvalidURL internals.
        log.error(f"[test_connection] {service}: invalid URL")
        return {"status": "ERROR", "message": "URL must start with http:// or https://"}
    except Exception as e:
        # Log the detail server-side; never echo exception text (it can carry
        # hosts, URLs or other request internals) back to the client.
        log.error(f"[test_connection] {service} failed: {type(e).__name__}: {e}")
        return {"status": "ERROR", "message": f"Could not connect to {service}. Check the URL and credentials."}


# Music Assistant: status for Accounts & Integrations, accounts and stale-URL migration (admin)

@app.get("/api/auth/music-assistant/status")
def music_assistant_status(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Which Music Assistant this person uses and whether it answers; never a token."""
    granted = set(_granted_services(session, user.username))
    res = _resolve_music_assistant(session, user, granted)
    household = music_assistant.household_server()
    out: dict[str, Any] = {
        "server": res.server, "login": res.login, "url": res.url, "own_url": user.mass_url or None,
        "household_url": household.get("url"), "household_error": household.get("error"),
        "can_use_household": bool(user.mass_url) and bool(household.get("url")),
        "note": music_assistant.FAVORITES_NOTE, "ma_username": None,
    }
    if not res.token:
        return {**out, "state": "not_set_up", "message": res.error or music_assistant.NO_MA_MESSAGE}
    found = music_assistant.probe(res.url or "", res.token)
    state = found["state"]
    if state == "ok":
        if res.server == "household" and found.get("ma_user_id") and found["ma_user_id"] != user.mass_user_id \
                and res.login != "granted":
            user.mass_user_id = found["ma_user_id"]
            session.add(user)
            session.commit()
        message = f"Connected as {found.get('ma_username') or 'your account'}."
        if res.login == "granted":
            message += " This is the household's shared login, not an account of your own."
        return {**out, "state": "ok", "message": message, "ma_username": found.get("ma_username")}
    if state == "unreachable":
        return {**out, "state": state, "message": music_assistant.unreachable_message(res, found["message"])}
    where = "your own Music Assistant" if res.server == "own" else "the household Music Assistant"
    return {**out, "state": state, "message": f"{found['message']} Update the token for {where} in Accounts & "
                                              "Integrations" + (", or ask an admin to renew your account."
                                                                if res.server == "household" else ".")}


def _ma_accounts_plan(session: Session) -> list[dict[str, Any]]:
    """Each person and what giving everyone their own Music Assistant account would do (names only).

    The household account and test accounts are not people and are left out."""
    rows = []
    for u in session.exec(select(User)).all():
        if _ma_never_provisioned(u):
            continue
        if (u.mass_url or "").strip():
            action = "own_server"
        elif u.mass_token_enc:
            action = "has_login"
        else:
            action = "needs_account"
        rows.append({"username": u.username, "action": action})
    return sorted(rows, key=lambda r: r["username"])


def _ma_provision(session: Session, usernames: list[str] | None = None) -> list[dict[str, Any]]:
    """Give each person who needs one their own household Music Assistant account (idempotent)."""
    wanted = {n.lower() for n in usernames} if usernames else None
    out = []
    for row in _ma_accounts_plan(session):
        if row["action"] != "needs_account" or (wanted is not None and row["username"] not in wanted):
            out.append({**row, "result": "unchanged"})
            continue
        u = session.exec(select(User).where(User.username == row["username"])).first()
        _MA_PROVISION_FAILED.pop(u.username, None)
        res = _resolve_music_assistant(session, u, set())
        out.append({**row, "result": "provisioned" if res.login == "provisioned" else "failed",
                    "message": None if res.login == "provisioned" else res.error})
    return out


def _ma_retired_hosts(given: list[str] | None) -> list[str]:
    """The hosts to treat as retired: the ones given, else the sources of HA_URL_REDIRECTS (retired hosts)."""
    hosts = [h.strip().lower() for h in (given or []) if h and h.strip()]
    if hosts:
        return hosts
    return sorted({(urlparse(src).hostname or "").lower() for src in ha_redirect.redirects()} - {""})


def _ma_clear_stale(session: Session, hosts: list[str]) -> list[dict[str, Any]]:
    """Clear saved Music Assistant URLs on a retired host, so those people follow the household's."""
    plan = music_assistant.stale_url_plan(list(session.exec(select(User)).all()), hosts)
    for row in plan:
        u = session.exec(select(User).where(User.username == row["username"])).first()
        u.mass_url = None
        u.mass_user_id = None  # it was an account on the old server's id space; checked again on use
        session.add(u)
    session.commit()
    return plan


@app.get("/api/admin/music-assistant/accounts")
def music_assistant_accounts(session: Session = Depends(get_session), _: Any = Depends(require_admin_or_internal)):
    """Dry run: who already has a Music Assistant login and who would get their own account."""
    return {"users": _ma_accounts_plan(session), "household": music_assistant.household_server()}


@app.post("/api/admin/music-assistant/accounts")
def music_assistant_provision(body: dict, request: Request, session: Session = Depends(get_session),
                              _: Any = Depends(require_admin_or_internal)):
    """``{"confirm": true, "usernames"?: [...]}``: make the missing accounts (never shows a token)."""
    if body.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="Send confirm: true after reviewing the dry run (GET).")
    results = _ma_provision(session, body.get("usernames"))
    _audit(request, session, "music_assistant.accounts_provisioned", None,
           changes=[{"field": r["username"], "change": r["result"]} for r in results if r["result"] != "unchanged"])
    return {"users": results}


@app.get("/api/admin/music-assistant/stale-urls")
def music_assistant_stale_urls(retired: str | None = None, session: Session = Depends(get_session),
                               _: Any = Depends(require_admin_or_internal)):
    """Dry run: whose saved Music Assistant URL is on a retired host (``?retired=host1,host2``)."""
    hosts = _ma_retired_hosts((retired or "").split(","))
    return {"retired_hosts": hosts,
            "users": music_assistant.stale_url_plan(list(session.exec(select(User)).all()), hosts)}


@app.post("/api/admin/music-assistant/stale-urls")
def music_assistant_clear_stale_urls(body: dict, request: Request, session: Session = Depends(get_session),
                                     _: Any = Depends(require_admin_or_internal)):
    """``{"confirm": true, "retired_hosts"?: [...]}``: clear those URLs; the tokens are kept."""
    if body.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="Send confirm: true after reviewing the dry run (GET).")
    hosts = _ma_retired_hosts(body.get("retired_hosts"))
    if not hosts:
        raise HTTPException(status_code=400, detail="Name the retired host(s): retired_hosts.")
    cleared = _ma_clear_stale(session, hosts)
    _audit(request, session, "music_assistant.stale_urls_cleared", None,
           changes=[{"field": r["username"], "change": f"cleared {r['host']}"} for r in cleared])
    return {"retired_hosts": hosts, "cleared": cleared}


def _ma_audiobookshelf_plan(session: Session) -> list[dict[str, Any]]:
    """Dry run: what per-user MA Audiobookshelf provider & filter reconciliation would do."""
    rows: list[dict[str, Any]] = []
    for u in session.exec(select(User)).all():
        if _ma_never_provisioned(u):
            continue
        own_abs = _own_service_creds(u, "audiobookshelf")
        has_abs = bool(
            (own_abs.get("audiobookshelf_url") or "").strip()
            and (
                (own_abs.get("audiobookshelf_api_key") or "").strip()
                or ((own_abs.get("audiobookshelf_user") or "").strip() and (own_abs.get("audiobookshelf_pass") or "").strip())
            )
        )
        if (u.mass_url or "").strip():
            action = "own_server"
        elif has_abs:
            action = "update_provider" if u.mass_abs_provider_id else "create_provider"
        else:
            action = "scope_shared_only"
        rows.append({
            "username": u.username,
            "has_abs_credentials": has_abs,
            "mass_abs_provider_id": u.mass_abs_provider_id,
            "action": action,
        })
    return sorted(rows, key=lambda r: r["username"])


@app.get("/api/admin/music-assistant/audiobookshelf")
def music_assistant_audiobookshelf_plan(session: Session = Depends(get_session),
                                        _: Any = Depends(require_admin_or_internal)):
    """Dry run: each person's dedicated MA Audiobookshelf provider status and planned action."""
    return {"users": _ma_audiobookshelf_plan(session), "household": music_assistant.household_server()}


@app.post("/api/admin/music-assistant/audiobookshelf")
def music_assistant_audiobookshelf_sync(body: dict, request: Request, session: Session = Depends(get_session),
                                        _: Any = Depends(require_admin_or_internal)):
    """``{"confirm": true, "usernames"?: [...], "remove_if_unconfigured"?: false}``:
    reconcile per-user Audiobookshelf providers and provider_filters on the household MA.
    """
    if body.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="Send confirm: true after reviewing the dry run (GET).")
    wanted = {str(n).strip().lower() for n in (body.get("usernames") or []) if str(n).strip()} or None
    remove_unconfigured = bool(body.get("remove_if_unconfigured", False))
    results: list[dict[str, Any]] = []
    for row in _ma_audiobookshelf_plan(session):
        if wanted is not None and row["username"] not in wanted:
            continue
        if row["action"] == "own_server":
            results.append({**row, "result": "skipped_own_server"})
            continue
        u = session.exec(select(User).where(User.username == row["username"])).first()
        if u is None:
            continue
        try:
            synced = _sync_user_ma_audiobookshelf(
                session,
                u,
                best_effort=False,
                remove_if_unconfigured=remove_unconfigured,
            )
            results.append({
                "username": u.username,
                "result": (synced or {}).get("action", "unchanged"),
                "abs_instance_id": (synced or {}).get("abs_instance_id"),
                "filter_updated": (synced or {}).get("filter_updated"),
            })
        except music_assistant.HubUnavailable as exc:
            results.append({"username": u.username, "result": "failed", "message": str(exc)})
    _audit(request, session, "music_assistant.audiobookshelf_synced", None,
           changes=[{"field": r["username"], "change": str(r["result"])} for r in results])
    return {"users": results}

# Credential Seeding

SEEDABLE_CREDENTIALS = {
    "nextcloud_pass": ("nextcloud_pass_enc", "nextcloud_pass"),
    "ha_token": ("ha_token_enc", "ha_token"),
    "github_token": ("github_token_enc", "github_token"),
    "gitlab_token": ("gitlab_token_enc", "gitlab_token"),
    "audiobookshelf_url": ("audiobookshelf_url", "audiobookshelf_url"),
    "audiobookshelf_user": ("audiobookshelf_user", "audiobookshelf_user"),
    "audiobookshelf_pass": ("audiobookshelf_pass_enc", "audiobookshelf_pass"),
    "audiobookshelf_api_key": ("audiobookshelf_api_key_enc", "audiobookshelf_api_key"),
    "mailcow_url": ("mailcow_url", "mailcow_url"),
    "mailcow_api_key": ("mailcow_api_key_enc", "mailcow_api_key"),
    "mail_user": ("mail_user", "mail_user"),
    "mail_pass": ("mail_pass_enc", "mail_pass"),
    "mass_token": ("mass_token_enc", "mass_token"),
    "git_token": ("git_token_enc", "git_token"),
    "huggingface_token": ("huggingface_token_enc", "huggingface_token"),
    "skylight_pass": ("skylight_pass_enc", "skylight_pass"),
    "router_url": ("router_url", "router_url"),
    "router_user": ("router_user", "router_user"),
    "router_pass": ("router_pass_enc", "router_pass"),
    "router_cert_sha256": ("router_cert_sha256", "router_cert_sha256"),
}

@app.post("/api/admin/seed-credential")
def seed_credential(body: dict, request: Request, session: Session = Depends(get_session), _allowed: bool = Depends(require_admin_or_internal)):
    """Seed a single credential for the default user (User 1) without re-seeding the entire DB.

    Accepts a credential field name and its plain text value. The value is encrypted and stored.
    ``require_admin_or_internal`` admits only an admin or an internal caller; it
    returns True, not a user, so the old ``admin.is_admin`` check here raised on
    every call and the endpoint never worked.
    """

    field = body.get("field")
    value = body.get("value")

    if not field:
        raise HTTPException(status_code=400, detail="field is required")
    if field not in SEEDABLE_CREDENTIALS:
        raise HTTPException(
            status_code=400,
            detail=f"Invalid field. Valid fields: {', '.join(SEEDABLE_CREDENTIALS.keys())}"
        )
    if value is None:
        raise HTTPException(status_code=400, detail="value is required")

    enc_field, _plain_field = SEEDABLE_CREDENTIALS[field]

    # Get the default user
    user = session.exec(select(User).where(User.id == 1)).first()
    if not user:
        # Fall back to 'default' username
        user = session.exec(select(User).where(User.username == "default")).first()

    if not user:
        raise HTTPException(status_code=404, detail="Default user (ID 1) not found in database. Run full seed first.")

    # Encrypt credentials only. Plain fields (URLs, usernames) are stored as
    # given: encrypting them stored ciphertext as User 1's Audiobookshelf URL.
    secret = enc_field.endswith("_enc")
    if field == "router_url" and value != user.router_url:
        # Another router: its certificate is pinned afresh on first contact.
        user.router_cert_sha256 = None
    if value:
        setattr(user, enc_field, encrypt(value) if secret else value)
        log.info(f"[seed-credential] Updated {field} for user {user.username}")
    else:
        setattr(user, enc_field, None)
        log.info(f"[seed-credential] Cleared {field} for user {user.username}")

    session.add(user)
    session.commit()
    session.refresh(user)
    _audit(request, session, "credential.seed", user.username,
           changes=[{"field": field, "change": "set" if value else "cleared", **({"secret": True} if secret else {})}])

    return {
        "status": "SUCCESS",
        "message": f"Seeded {field} for user {user.username}",
        "field": field,
        "has_value": bool(value)
    }

@app.post("/api/internal/household-abuse-ch-key")
def set_household_abuse_ch_key(body: dict, request: Request, session: Session = Depends(get_session),
                               _: None = Depends(require_internal)):
    """Give the household default abuse.ch Auth-Key (the system default user's) a value, unless it has one.

    The hub's one-time move of its old abuse.ch integration calls this
    (services/homehub/abuse_ch_move.py). It never overwrites a key already
    set, and does not ask abuse.ch: the hub checked the key when it was
    entered, and telemetry says so if abuse.ch refuses it later. The key is
    never logged or returned.
    """
    key = str(body.get("key") or "").strip()
    if not key:
        raise HTTPException(status_code=422, detail="key is required")
    user = _system_default_user(session)
    if user is None:
        raise HTTPException(status_code=404, detail="No system default user")
    if user.malwarebazaar_key_enc:
        return {"status": "kept", "user": user.username}
    user.malwarebazaar_key_enc = encrypt(key)
    session.add(user)
    session.commit()
    _audit(request, session, "credential.seed", user.username,
           changes=[{"field": abuse_ch.FIELD, "change": "set", "secret": True}],
           note="moved from the hub's abuse.ch integration")
    log.info("[credentials] the household abuse.ch Auth-Key was moved to %s", user.username)
    return {"status": "set", "user": user.username}

# API Key Management

@app.get("/api/users/me/keys")
def get_my_keys(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Return list of API keys for the current user.

    Admin users see all keys with associated usernames.
    Non-admin users see only their own keys.
    """
    from sqlmodel import select

    if user.is_admin:
        # Admin sees all keys with associated usernames
        all_keys = session.exec(select(APIKey, User).join(User, APIKey.user_id == User.id)).all()  # type: ignore[arg-type]
        result = []
        for api_key, user_obj in all_keys:
            result.append({
                "id": api_key.id,
                "label": api_key.label,
                "prefix": api_key.key_prefix or _api_key_prefix(api_key.key_value) or "unavailable",
                "created_at": api_key.created_at,
                "owner_username": user_obj.username,
                "owner_id": user_obj.id
            })
        return result
    else:
        # Non-admin users see only their own keys
        return [
            {
                "id": k.id,
                "label": k.label,
                "prefix": k.key_prefix or _api_key_prefix(k.key_value) or "unavailable",
                "created_at": k.created_at,
                "owner_username": user.username,
                "owner_id": user.id
            } for k in user.api_keys
        ]

@app.post("/api/users/me/keys")
def generate_key(body: dict, request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Generate a new API key for the current user."""
    import secrets
    new_key_value = "sk-" + secrets.token_hex(24)
    new_key = APIKey(label=body.get("label", "New Key"), user_id=user.id or 0)
    _store_generated_api_key(new_key, new_key_value)
    session.add(new_key)
    session.commit()
    session.refresh(new_key)
    _audit(request, session, "api_key.create", user.username, actor=user,
           changes=[{"field": "api_key", "change": "set", "secret": True}], note=f"label: {new_key.label}")
    return {"id": new_key.id, "label": new_key.label, "key": new_key_value} # Only show full key once!

@app.delete("/api/users/me/keys/{key_id}")
def revoke_key(key_id: int, request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Revoke an API key."""
    key = session.exec(select(APIKey).where(APIKey.id == key_id, APIKey.user_id == user.id)).first()
    if not key:
        raise HTTPException(status_code=404, detail="Key not found")
    session.delete(key)
    session.commit()
    _audit(request, session, "api_key.revoke", user.username, actor=user,
           changes=[{"field": "api_key", "change": "cleared", "secret": True}], note=f"label: {key.label}")
    return {"success": True}

@app.get("/api/auth/discover", response_model=DiscoverResponse)
async def discover_users(session: Session = Depends(get_session), admin: User = Depends(require_api_key)):
    """Scan Home Assistant, Nextcloud, Audiobookshelf and Mailcow for users to import.

    Sources are scanned with the admin's own credentials, falling back to the
    default user's, so one admin can onboard the whole family without typing
    every service's login. Usernames are merged across sources and existing
    Jarvis users are always skipped.
    """
    if not admin.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")

    warnings: list[str] = []
    errors: list[str] = []

    # Resolve credentials to use (prefer admin's, fallback to default)
    default_user = session.exec(select(User).where(User.username == "default")).first()

    def _pick(attr: str, encrypted: bool = False):
        mine = getattr(admin, attr, None)
        if mine:
            return decrypt(mine) if encrypted and mine else mine
        theirs = getattr(default_user, attr, None) if default_user else None
        if not theirs:
            return None
        return decrypt(theirs) if encrypted and theirs else theirs

    ha_url = _pick("ha_url")
    ha_token = _pick("ha_token_enc", encrypted=True)
    if not _ha_enabled(session):
        ha_url = ha_token = None  # The Home Assistant integration is off: never scanned.

    nc_url = _pick("nextcloud_url")
    nc_user = _pick("nextcloud_user")
    nc_pass = _pick("nextcloud_pass_enc", encrypted=True)

    abs_url = _pick("audiobookshelf_url")
    abs_user = _pick("audiobookshelf_user")
    abs_pass = _pick("audiobookshelf_pass_enc", encrypted=True)
    abs_key = _pick("audiobookshelf_api_key_enc", encrypted=True)

    # Mailcow lives beside Nextcloud, but the address is configuration, not a
    # guess: without a URL the scan is skipped with a warning rather than
    # silently probing somewhere.
    mailcow_url = _pick("mailcow_url")
    mailcow_key = _pick("mailcow_api_key_enc", encrypted=True)
    if not (mailcow_url and mailcow_key):
        household_mailcow = _mail_setup.stored_connection(session)
        if household_mailcow and household_mailcow["auth"] == "key":
            mailcow_url, mailcow_key = household_mailcow["url"], household_mailcow["secret"]

    log.info(f"[discovery] Starting scan. HA_URL: {ha_url}, NC_URL: {nc_url}, ABS_URL: {abs_url}, MAILCOW_URL: {mailcow_url}")

    # Collect users from each source into dicts keyed by lowercase username
    ha_users: dict[str, dict] = {}
    nc_users: dict[str, dict] = {}
    abs_users: dict[str, dict] = {}
    mail_users: dict[str, dict] = {}

    # 1. Scan Home Assistant (Person entities)
    if ha_url and ha_token:
        try:
            async with get_client() as client:
                resp = await client.get(
                    f"{ha_url.rstrip('/')}/api/states",
                    headers={"Authorization": f"Bearer {ha_token}"},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if resp.status == 200:
                    for state in await resp.json():
                        if state['entity_id'].startswith('person.'):
                            username = state['entity_id'].split('.')[1]
                            ha_users[username] = {
                                "display_name": state.get('attributes', {}).get('friendly_name', username),
                                "entity_id": state['entity_id'],
                            }
        except Exception as e:
            log.error(f"[discovery] HA Error: {e!s}")
            errors.append(f"Home Assistant: {e!s}")

    # 2. Scan Nextcloud (Provisioning API)
    if nc_url and nc_user and nc_pass:
        try:
            async with get_client() as client:
                resp = await client.get(
                    f"{nc_url.rstrip('/')}/ocs/v1.php/cloud/users?format=json",
                    headers={"OCS-APIRequest": "true"},
                    auth=aiohttp.BasicAuth(nc_user, nc_pass),
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if resp.status == 200:
                    data = await resp.json()
                    # Handle Nextcloud API error responses
                    meta = data.get("ocs", {}).get("meta", {})
                    if meta.get("status") == "failure":
                        msg = meta.get("message", "Unknown error")
                        warn_text = f"Nextcloud: {msg}"
                        log.warning(f"[discovery] {warn_text}")
                        warnings.append(warn_text)
                    else:
                        usernames = data.get("ocs", {}).get("data", {}).get("users", [])
                        for username in usernames:
                            nc_users[username.lower()] = {"nc_username": username}
                            # Fetch detailed info for each user
                            try:
                                detail_resp = await client.get(
                                    f"{nc_url.rstrip('/')}/ocs/v1.php/cloud/users/{username}",
                                    headers={"OCS-APIRequest": "true", "Accept": "application/json"},
                                    auth=aiohttp.BasicAuth(nc_user, nc_pass),
                                    params={"format": "json"}
                                )
                                if detail_resp.status == 200:
                                    nc_data = (await detail_resp.json()).get("ocs", {}).get("data", {})
                                    nc_users[username.lower()]["display_name"] = nc_data.get("display-name") or nc_data.get("displayname")
                                    nc_users[username.lower()]["email"] = nc_data.get("email")
                            except Exception:
                                pass
        except Exception as e:
            log.error(f"[discovery] Nextcloud Error: {e!s}")
            errors.append(f"Nextcloud: {e!s}")

    # 3. Scan Audiobookshelf (library users): basic auth, or the API key header
    if abs_url and (abs_key or (abs_user and abs_pass)):
        try:
            headers = {"Authorization": f"Bearer {abs_key}"} if abs_key else {}
            auth = None if abs_key else aiohttp.BasicAuth(abs_user, abs_pass)
            async with get_client() as client:
                resp = await client.get(
                    f"{abs_url.rstrip('/')}/api/users",
                    headers=headers,
                    auth=auth,
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if resp.status == 200:
                    payload = await resp.json()
                    for entry in payload.get("users", []):
                        username = (entry.get("username") or "").strip()
                        if not username:
                            continue
                        abs_users[username.lower()] = {
                            "abs_username": username,
                            "display_name": entry.get("name") or username,
                        }
                else:
                    warnings.append(f"Audiobookshelf returned {resp.status}")
        except Exception as e:
            log.error(f"[discovery] ABS Error: {e!s}")
            errors.append(f"Audiobookshelf: {e!s}")

    # 4. Scan Mailcow (mailboxes become the user's mail address).
    #    MailCow's API lists mailboxes at GET /api/v1/get/mailbox/all with an
    #    X-API-Key header; the payload is a JSON list of mailbox objects with
    #    username/local_part/domain/name/active (there is no ``email`` key).
    if mailcow_url and mailcow_key:
        try:
            async with get_client() as client:
                resp = await client.get(
                    f"{mailcow_url.rstrip('/')}/api/v1/get/mailbox/all",
                    headers={"X-API-Key": mailcow_key, "Accept": "application/json"},
                    timeout=aiohttp.ClientTimeout(total=10.0),
                )
                if resp.status == 200:
                    payload = await resp.json()
                    if not isinstance(payload, list):
                        warnings.append("Mailcow returned an unexpected mailbox list response")
                        payload = []
                    for entry in payload:
                        if not isinstance(entry, dict):
                            continue
                        local_part = (entry.get("local_part") or "").strip()
                        domain = (entry.get("domain") or "").strip()
                        raw_username = (entry.get("username") or "").strip()
                        if raw_username:
                            address = raw_username
                        elif local_part and domain:
                            address = f"{local_part}@{domain}"
                        else:
                            continue
                        if "@" not in address:
                            continue
                        key_local = (local_part or address.split("@", 1)[0]).strip().lower()
                        if not key_local or key_local in ("admin", "postmaster"):
                            continue
                        mail_users[key_local] = {
                            "mail_address": address,
                            "mailcow_address": address,
                            "display_name": (entry.get("name") or "").strip() or address,
                            "active": bool(entry.get("active", True)),
                        }
                else:
                    warnings.append(f"Mailcow returned {resp.status}")
        except Exception as e:
            log.error(f"[discovery] Mailcow Error: {e!s}")
            errors.append(f"Mailcow: {e!s}")
    elif not mailcow_url:
        warnings.append("Mailcow: not configured; set mailcow_url to include mailboxes in onboarding")

    # 5. Merge users: one entry per username, combining every source.
    #    Display names are matched loosely (case/punctuation) so "Mom" in HA
    #    and "mom" in Nextcloud land on the same person instead of two rows.
    all_usernames = set(ha_users) | set(nc_users) | set(abs_users) | set(mail_users)
    def _norm(name: str) -> str:
        return "".join(ch for ch in str(name).lower() if ch.isalnum())

    known_norms = {_norm(u) for u in all_usernames}
    aliases: dict[str, str] = {}
    for username in sorted(all_usernames):
        bucket = {**ha_users.get(username, {}), **nc_users.get(username, {}),
                  **abs_users.get(username, {}), **mail_users.get(username, {})}
        for candidate in (bucket.get("display_name"), *sorted(all_usernames)):
            if not candidate or username == candidate:
                continue
            # Never alias onto something that is itself a discovered login;
            # otherwise "Mom" and "kiddo" can collapse into a single person.
            if _norm(candidate) in known_norms and _norm(candidate) != _norm(username):
                continue
            aliases.setdefault(_norm(candidate), username)

    buckets: dict[str, dict] = {}
    for username in all_usernames:
        canonical = aliases.get(_norm(username), username)
        merged = buckets.setdefault(canonical, {"sources": [], "ha": {}, "nc": {}, "abs": {}, "mail": {}})
        for key, store in (("ha", ha_users), ("nc", nc_users), ("abs", abs_users), ("mail", mail_users)):
            if username in store:
                merged[key] = store[username]
                merged["sources"].append(key)

    discovered = []
    backfilled = False
    for username, merged in sorted(buckets.items()):
        existing = session.exec(select(User).where(User.username == username)).first()
        if existing:
            # Existing accounts are synced rather than skipped: a discovered
            # mailbox fills the MailCow fields and an empty canonical email.
            # A different non-empty email is the member's own choice, so it is
            # reported as a conflict for an admin instead of being overwritten.
            mail_data = merged["mail"]
            mailbox = (mail_data.get("mailcow_address") or "").strip()
            if mailbox:
                touched = False
                if existing.mailcow_address != mailbox:
                    existing.mailcow_address = mailbox
                    touched = True
                if not (existing.mail_user or "").strip():
                    existing.mail_user = mailbox
                    touched = True
                if mailcow_url and not (existing.mailcow_url or "").strip():
                    existing.mailcow_url = mailcow_url
                    touched = True
                current_email = (existing.email or "").strip()
                if not current_email:
                    existing.email = mailbox
                    touched = True
                elif current_email.casefold() != mailbox.casefold():
                    conflict = (
                        f"Mailcow: existing user {existing.username!r} keeps email "
                        f"{current_email!r}, which differs from mailbox address {mailbox!r}; "
                        "resolve the conflict in the user's profile"
                    )
                    warnings.append(conflict)
                    log.warning(f"[discovery] {conflict}")
                if touched:
                    session.add(existing)
                    backfilled = True
            continue

        ha_data = merged["ha"]
        nc_data = merged["nc"]
        abs_data = merged["abs"]
        mail_data = merged["mail"]

        labels = {"ha": "Home Assistant", "nc": "Nextcloud", "abs": "Audiobookshelf", "mail": "Mailcow"}
        source = " + ".join(labels[s] for s in merged["sources"])

        # Prefer a real human name over a login handle
        display_name = (
            nc_data.get("display_name")
            or ha_data.get("display_name")
            or abs_data.get("display_name")
            or mail_data.get("display_name")
            or username.capitalize()
        )
        email = nc_data.get("email") or mail_data.get("mail_address")

        discovered.append(DiscoverUser(
            username=username,
            source=source,
            display_name=display_name,
            email=email,
            ha_person_id=ha_data.get("entity_id"),
            nc_username=nc_data.get("nc_username"),
            abs_username=abs_data.get("abs_username"),
            mail_address=mail_data.get("mail_address"),
            mailcow_address=mail_data.get("mailcow_address"),
            mail_active=mail_data.get("active"),
        ))

    if backfilled:
        session.commit()
    log.info(f"[discovery] Discovery complete. Found {len(discovered)} users.")
    return DiscoverResponse(users=discovered, warnings=warnings, errors=errors)

# Onboarding: one-time password -> per-user token

# The services the token flow can exchange for. home_assistant and audiobookshelf
# trade a password the user typed once for a long-lived token (never stored);
# nextcloud and music_assistant need no password -- an admin connection mints the
# credential. Every exchange ends with a long-lived token Jarvis can use.
_TOKEN_EXCHANGES = ("home_assistant", "nextcloud", "audiobookshelf", "music_assistant")

HA_CLIENT_ID = "http://homeassistant.local/"
HA_REDIRECT_URI = "homeassistant://auth-callback"


async def _exchange_home_assistant_token(url: str, username: str, password: str) -> str:
    """HA's documented native-app login flow, ending in a long-lived token.

    HA has no admin API to mint tokens for other users, so the only automation
    available is trading the user's own password for one. Any HA refusal is
    surfaced verbatim instead of being papered over.
    """
    base = url.rstrip("/")
    auth: dict = {"client_id": HA_CLIENT_ID, "handler": ["homeassistant", "credential"]}
    async with get_client_insecure() as client:
        resp = await client.post(
            f"{base}/auth/login_flow",
            json={
                **auth,
                "redirect_uri": HA_REDIRECT_URI,
                "type": "credentials",
                "username": username,
                "password": password,
            },
            timeout=aiohttp.ClientTimeout(total=15.0),
        )
        if resp.status != 200:
            raise HTTPException(status_code=400, detail=f"Home Assistant rejected the login ({resp.status})")
        flow = await resp.json()
        result_id = flow.get("result_id")
        if not result_id:
            # Wrong username/password: HA answers 400 with an auth_invalid marker.
            raise HTTPException(status_code=400, detail="Home Assistant did not accept those credentials")

        resp = await client.post(f"{base}/auth/login_flow/{result_id}", json=auth, timeout=aiohttp.ClientTimeout(total=15.0))
        if resp.status != 200:
            raise HTTPException(status_code=400, detail="Home Assistant did not complete the login flow")
        auth_code = (await resp.json()).get("result")
        if not auth_code:
            raise HTTPException(status_code=400, detail="Home Assistant did not return an authorization code")

        resp = await client.post(
            f"{base}/auth/token",
            data={"client_id": HA_CLIENT_ID, "grant_type": "authorization_code", "code": auth_code},
            timeout=aiohttp.ClientTimeout(total=15.0),
        )
        if resp.status != 200:
            raise HTTPException(status_code=400, detail=f"Home Assistant refused the token exchange ({resp.status})")
        token = (await resp.json()).get("access_token")
        if not token:
            raise HTTPException(status_code=400, detail="Home Assistant returned no access token")
        return token


async def _exchange_audiobookshelf_token(url: str, username: str, password: str) -> str:
    """ABS issues a bearer token from a plain login."""
    async with get_client_insecure() as client:
        resp = await client.post(
            f"{url.rstrip('/')}/login",
            json={"username": username, "password": password},
            timeout=aiohttp.ClientTimeout(total=15.0),
        )
        if resp.status != 200:
            raise HTTPException(status_code=400, detail=f"Audiobookshelf rejected the login ({resp.status})")
        token = (await resp.json()).get("token")
        if not token:
            raise HTTPException(status_code=400, detail="Audiobookshelf returned no token")
        return token


async def _create_nextcloud_app_password(admin: User, nc_username: str) -> str:
    """Nextcloud lets an admin mint an app password for any user.

    No password from the user is needed at all here; this is the one service
    where onboarding is fully hands-off.
    """
    base = (admin.nextcloud_url or "").rstrip("/")
    admin_user = admin.nextcloud_user
    admin_pass = decrypt(admin.nextcloud_pass_enc) if admin.nextcloud_pass_enc else None
    if not base or not admin_user or not admin_pass:
        raise HTTPException(status_code=400, detail="Nextcloud is not configured on this admin account")
    async with get_client_insecure() as client:
        resp = await client.post(
            f"{base}/ocs/v1.php/cloud/users/{nc_username}/app-passwords",
            data={"name": "jarvis-onboarding"},
            headers={"OCS-APIRequest": "true", "Accept": "application/json"},
            auth=aiohttp.BasicAuth(admin_user, admin_pass),
            timeout=aiohttp.ClientTimeout(total=15.0),
        )
        if resp.status != 200:
            raise HTTPException(status_code=400, detail=f"Nextcloud refused to create an app password ({resp.status})")
        body = await resp.json()
        meta = body.get("ocs", {}).get("meta", {})
        if meta.get("status") == "failure":
            raise HTTPException(status_code=400, detail=f"Nextcloud: {meta.get('message', 'unknown error')}")
        password = body.get("ocs", {}).get("data", {}).get("password")
        if not password:
            raise HTTPException(status_code=400, detail="Nextcloud returned no app password")
        return password


def _exchange_music_assistant_token(username: str, display_name: str | None = None) -> dict[str, Any]:
    """Give ``username`` their own Music Assistant account on the household server, with a fresh token.

    Music Assistant has no password login an exchange could trade: the hub's admin
    connection makes the account (with a random password nobody knows) and mints a
    long-lived token for it, so -- like Nextcloud's app password -- no password is
    needed. Unlike the resolve path this never falls back to the household default
    login: the person gets an account of their own, or this fails loudly. It runs
    under the same per-person lock the resolve path uses, so two requests cannot
    each make a token at once.
    """
    with _ma_provision_lock(username):
        return music_assistant.provision_account(username, display_name)


@app.post("/api/users/{username}/service-token")
async def create_service_token(
    username: str,
    body: dict,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_api_key),
):
    """Trade a one-time password for a long-lived per-user token.

    `service` is home_assistant, nextcloud, audiobookshelf or music_assistant.
    The password is used once inside the exchange and never persisted: only the
    resulting token is stored (encrypted). home_assistant and audiobookshelf need
    the typed password; nextcloud and music_assistant need none -- an admin
    connection mints the credential. The music_assistant exchange gives the person
    their own account on the household server instead of the household-default
    fallback. Callers may be the user themselves or an admin onboarding them.
    """
    service = str(body.get("service") or "").strip()
    if service not in _TOKEN_EXCHANGES:
        raise HTTPException(status_code=422, detail=f"service must be one of {', '.join(_TOKEN_EXCHANGES)}")

    target = session.exec(select(User).where(User.username == username.lower())).first()
    if not target:
        raise HTTPException(status_code=404, detail="User not found")
    if not admin.is_admin and admin.username != target.username:
        raise HTTPException(status_code=403, detail="You can only set up your own account")

    password = str(body.get("password") or "")

    if service == "home_assistant":
        if not password:
            raise HTTPException(status_code=422, detail="A password is required to exchange for a Home Assistant token")
        ha_url = body.get("ha_url") or target.ha_url or (admin.ha_url if admin.is_admin else None)
        if not ha_url:
            raise HTTPException(status_code=422, detail="Home Assistant is not configured (set ha_url first)")
        token = await _exchange_home_assistant_token(ha_url, body.get("source_username") or target.username, password)
        target.ha_token_enc = encrypt(token)
    elif service == "audiobookshelf":
        if not password:
            raise HTTPException(status_code=422, detail="A password is required to exchange for an Audiobookshelf token")
        abs_url = body.get("audiobookshelf_url") or target.audiobookshelf_url or (admin.audiobookshelf_url if admin.is_admin else None)
        if not abs_url:
            raise HTTPException(status_code=422, detail="Audiobookshelf is not configured (set audiobookshelf_url first)")
        token = await _exchange_audiobookshelf_token(abs_url, body.get("source_username") or target.username, password)
        if not target.audiobookshelf_url:
            target.audiobookshelf_url = normalize_abs_url(abs_url)
        target.audiobookshelf_api_key_enc = encrypt(token)
    elif service == "music_assistant":
        # No password: Music Assistant keeps only a hash, so there is nothing to
        # trade one for. The hub's admin connection makes the account and mints
        # its token; the household-default login is never the outcome here.
        if _is_system_default_user(target):
            raise HTTPException(status_code=422, detail=(
                "The household account uses the household Music Assistant login and does not "
                "get an account of its own"))
        if _not_a_person(target):
            raise HTTPException(status_code=422, detail="Test accounts and the household do not get Music Assistant accounts")
        if (target.mass_url or "").strip():
            raise HTTPException(status_code=422, detail=(
                f"{target.username} has their own Music Assistant server, and the household hub can "
                "only issue tokens for the household server; add that server's token in Accounts & "
                "Integrations"))
        try:
            made = await asyncio.to_thread(
                _exchange_music_assistant_token,
                target.username,
                target.display_name,
            )
        except music_assistant.HubUnavailable as exc:
            # Fail loudly rather than leaving the person on the household default.
            raise HTTPException(status_code=502, detail=f"Music Assistant account provisioning failed: {exc}") from exc
        if not made.get("token"):
            raise HTTPException(status_code=502, detail="Music Assistant issued no token")
        _MA_PROVISION_FAILED.pop(target.username, None)
        target.mass_token_enc = encrypt(made["token"])
        if made.get("user_id"):
            target.mass_user_id = str(made["user_id"])
    else:  # nextcloud
        nc_username = body.get("source_username") or target.nextcloud_user or target.username
        app_password = await _create_nextcloud_app_password(admin, nc_username)
        target.nextcloud_user = nc_username
        target.nextcloud_pass_enc = encrypt(app_password)

    session.add(target)
    session.commit()
    _audit(request, session, "credential.service_token", target.username, actor=admin,
           changes=[{"field": f"{service}_token", "change": "set", "secret": True}])
    if service in ("audiobookshelf", "music_assistant"):
        # A fresh Music Assistant account starts shared-providers-only; bind its
        # Audiobookshelf provider (if the person has one) right away, as onboarding does.
        session.refresh(target)
        _sync_user_ma_audiobookshelf(session, target, best_effort=True)

    return {
        "success": True,
        "username": target.username,
        "service": service,
        "message": (
            f"Music Assistant account ready for {target.username} on the household server; "
            "their own token is stored (no password was involved)"
            if service == "music_assistant"
            else f"{service} token stored for {target.username}; the password was not saved"
        ),
    }


# Admin

@app.get("/api/settings", response_model=list[GlobalSettingRead])
def get_settings(
    session: Session = Depends(get_session),
    x_internal_secret: str = Header(None, alias="X-Internal-Secret"),
    auth: bool = Depends(require_admin_or_internal)
):
    settings = session.exec(select(GlobalSetting)).all()
    # Mask sensitive keys for non-internal (UI) requests
    if not _matches_internal_secret(x_internal_secret):
        for s in settings:
            if s.key == "llm_cloud_api_key" and s.value:
                s.value = "sk-***"
            if s.key in _MASKED_SETTINGS and s.value:
                s.value = "***"
    return settings

#: Global settings that are secrets: shown to the UI as "***" only, and a
#: write of "***" back (an editor saving the masked value) keeps the secret.
#: malwarebazaar_auth_key is the household default abuse.ch key now, but its row
#: stays until identity has moved it (_RETIRED_SETTINGS), so it stays masked.
_MASKED_SETTINGS = {
    "spotify_client_secret",
    "malwarebazaar_auth_key",
    "arcade_admin_token",
    "alpaca_api_key",
    "jarvis_bot_nc_pass",
    "bible_api_key",
    "git_webhook_secret",
    "mail_pass",
    "mailcow_secret_enc",
}


def _keeps_masked(key: str, value: str | None) -> bool:
    return key in _MASKED_SETTINGS and (value or "").strip() == "***"

# Keys that must never be written with a blank/empty value.
# The UI dropdowns are always populated with real values, so a blank write
# here means a UI bug or a bad direct API call; both must fail loudly.
_MODEL_KEYS = {
    "assistant_model", "librarian_model", "coding_model", "vision_ocr_model",
    "telemetry_model",
}

@app.post("/api/settings")
def update_settings_bulk(
    body: dict[str, str],
    request: Request = None,
    session: Session = Depends(get_session),
    auth: bool = Depends(require_admin_or_internal)
):
    """
    Securely accept raw keys and commit them to the database without logging the raw payload.
    """
    changed_keys: list[str] = []
    for key, value in body.items():
        if key in _MODEL_KEYS and not (value or "").strip():
            raise HTTPException(
                status_code=400,
                detail=f"Model setting '{key}' cannot be blank. Select a valid model from the dropdown."
            )
        if _keeps_masked(key, value):
            continue
        setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not setting:
            setting = GlobalSetting(key=key, value=value)
        else:
            setting.value = value
        session.add(setting)
        changed_keys.append(key)

    session.commit()
    # Names only: a value can be a credential, so it never reaches the audit
    # streams. One event per key keeps "who changed which setting" searchable.
    if request is not None:
        for key in changed_keys:
            _audit(
                request,
                session,
                "setting.update",
                key,
                changes=[{"field": "value", "change": "changed"}],
                note="bulk settings save",
            )
    return {"status": "SUCCESS"}

@app.get("/api/settings/{key}", response_model=GlobalSettingRead)
def get_setting(
    key: str,
    session: Session = Depends(get_session),
    auth: bool = Depends(require_admin_or_internal),
    x_internal_secret: str = Header(None, alias="X-Internal-Secret")
):
    setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
    if not setting:
        raise HTTPException(status_code=404, detail="Setting not found")

    # Mask sensitive keys for non-internal (UI) requests
    if not _matches_internal_secret(x_internal_secret) and key == "llm_cloud_api_key" and setting.value:
        setting.value = "sk-***"
    if not _matches_internal_secret(x_internal_secret) and key in _MASKED_SETTINGS and setting.value:
        setting.value = "***"

    return setting

@app.patch("/api/settings/{key}", response_model=GlobalSettingRead)
def update_setting(key: str, body: GlobalSettingUpdate, request: Request = None, session: Session = Depends(get_session), auth: bool = Depends(require_admin_or_internal)):
    if key in _MODEL_KEYS and not (body.value or "").strip():
        raise HTTPException(
            status_code=400,
            detail=f"Model setting '{key}' cannot be blank. Select a valid model from the dropdown."
        )

    setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
    if _keeps_masked(key, body.value):
        # The editor sent the mask back: the secret is kept as it is.
        if setting is None:
            raise HTTPException(status_code=400, detail=f"'{key}' is a secret; send its value, not the mask")
        return GlobalSettingRead(key=key, value="***", description=setting.description)
    if not setting:
        setting = GlobalSetting(key=key, value=body.value)
    else:
        setting.value = body.value

    session.add(setting)
    session.commit()
    session.refresh(setting)
    if request is not None:
        _audit(
            request,
            session,
            "setting.update",
            key,
            changes=[{"field": "value", "change": "changed"}],
        )
    if key in _MASKED_SETTINGS:
        return GlobalSettingRead(key=key, value="***" if setting.value else "", description=setting.description)
    return setting

class _SeedRequest(BaseModel):
    force: bool = False

@app.post("/api/admin/seed", dependencies=[Depends(require_internal)])
def manual_seed(body: _SeedRequest | None = None, force: bool = False, session: Session = Depends(get_session)):
    # Accept force from either JSON body or query param
    should_force = (body.force if body else False) or force
    count = seed_from_env(session, force=should_force)
    return {"status": "SUCCESS", "count": count}


@app.get("/api/admin/prompts")
def list_prompt_seeds(session: Session = Depends(get_session), _auth: bool = Depends(require_admin_or_internal)):
    """Each prompts/*.md setting against its repo file.

    ``state`` is current, outdated (untouched; replaced at the next start), edited or
    missing; ``repo_has_newer_version`` marks an edited prompt whose repo file changed
    since it was seeded.
    """
    return {"prompts": prompt_seed.prompt_statuses(session)}


@app.get("/api/admin/prompts/{key}")
def view_prompt_seed(key: str, session: Session = Depends(get_session), _auth: bool = Depends(require_admin_or_internal)):
    """One prompt's live value beside the repo's text, to compare before replacing."""
    repo_text = prompt_seed.repo_prompts().get(key)
    if repo_text is None:
        raise HTTPException(status_code=404, detail=f"No prompts/{key}.md in the repo")
    setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
    live = setting.value if setting else None
    status = prompt_seed.status_of(live, repo_text, session.get(PromptSeed, key))
    return {"key": key, **status, "live": live, "repo": repo_text}


@app.post("/api/admin/prompts/{key}/replace")
def replace_prompt_seed(key: str, session: Session = Depends(get_session), _auth: bool = Depends(require_admin_or_internal)):
    """Replace an edited prompt with the repo's version; it follows the repo again after."""
    result = prompt_seed.replace_with_repo(session, key)
    if result is None:
        raise HTTPException(status_code=404, detail=f"No prompts/{key}.md in the repo")
    return result

# DNS Management

def validate_ip(value: str) -> bool:
    """Validate IPv4 address."""
    pattern = r'^(\d{1,3}\.){3}\d{1,3}$'
    if not re.match(pattern, value):
        return False
    parts = value.split('.')
    return all(0 <= int(part) <= 255 for part in parts)

def validate_hostname(value: str) -> bool:
    """Validate hostname."""
    pattern = r'^[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?(\.[a-zA-Z0-9]([a-zA-Z0-9\-]{0,61}[a-zA-Z0-9])?)*$'
    return bool(re.match(pattern, value))

def validate_value(value: str, record_type: str) -> bool:
    """Validate a DNS record value based on type."""
    if record_type == "A":
        return validate_ip(value)
    elif record_type == "CNAME":
        return validate_hostname(value)
    return True

class DnsRecordCreate(BaseModel):
    domain: str
    record_type: str = "A"
    values: list[str] = [""]
    ttl: int = 300

class DnsRecordRead(BaseModel):
    id: int
    domain: str
    record_type: str
    values: list[str]
    ttl: int
    is_active: bool
    created_at: str
    updated_at: str

class DnsRecordUpdate(BaseModel):
    domain: str | None = None
    record_type: str | None = None
    values: list[str] | None = None
    ttl: int | None = None
    is_active: bool | None = None

@app.get("/api/dns", response_model=list[DnsRecordRead])
def list_dns_records(session: Session = Depends(get_session), auth: bool = Depends(require_admin_or_internal)):
    """List all DNS records."""
    records = session.exec(select(DnsRecord)).all()
    result = []
    for r in records:
        try:
            values = json.loads(r.values) if r.values else []
        except (json.JSONDecodeError, TypeError):
            values = []
        result.append(DnsRecordRead(
            id=r.id,
            domain=r.domain_name,
            record_type=r.record_type,
            values=values,
            ttl=r.ttl,
            is_active=r.is_active,
            created_at=r.created_at,
            updated_at=r.updated_at,
        ))
    return result

@app.post("/api/dns", response_model=DnsRecordRead, status_code=201)
def create_dns_record(body: DnsRecordCreate, session: Session = Depends(get_session), auth: bool = Depends(require_admin_or_internal)):
    """Create a new DNS record."""
    if not body.domain:
        raise HTTPException(status_code=400, detail="Domain is required")

    if body.record_type not in ["A", "CNAME"]:
        raise HTTPException(status_code=400, detail="Record type must be A or CNAME")

    # Validate values
    if body.record_type == "A":
        if not body.values or body.values == [""]:
            raise HTTPException(status_code=400, detail="At least one IP address is required for A records")
        for value in body.values:
            if not validate_value(value, "A"):
                raise HTTPException(status_code=400, detail=f"Invalid IP address: {value}")
    elif body.record_type == "CNAME":
        if not body.values or body.values == [""] or len(body.values) > 1:
            raise HTTPException(status_code=400, detail="CNAME records require exactly one hostname")
        if not validate_value(body.values[0], "CNAME"):
            raise HTTPException(status_code=400, detail=f"Invalid hostname: {body.values[0]}")

    # Check for duplicate domain
    existing = session.exec(select(DnsRecord).where(DnsRecord.domain_name == body.domain)).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"DNS record for '{body.domain}' already exists")

    record = DnsRecord(
        domain_name=body.domain,
        record_type=body.record_type,
        values=json.dumps(body.values),
        ttl=body.ttl,
        is_active=True,
        created_at=dt.now().isoformat(),
        updated_at=dt.now().isoformat(),
    )
    session.add(record)
    session.commit()
    session.refresh(record)

    return DnsRecordRead(
        id=record.id,
        domain=record.domain_name,
        record_type=record.record_type,
        values=body.values,
        ttl=record.ttl,
        is_active=record.is_active,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )

@app.put("/api/dns/{record_id}", response_model=DnsRecordRead)
def update_dns_record(record_id: int, body: DnsRecordUpdate, session: Session = Depends(get_session), auth: bool = Depends(require_admin_or_internal)):
    """Update a DNS record."""
    record = session.exec(select(DnsRecord).where(DnsRecord.id == record_id)).first()
    if not record:
        raise HTTPException(status_code=404, detail="DNS record not found")

    if body.domain is not None:
        if body.domain != record.domain_name:
            existing = session.exec(select(DnsRecord).where(DnsRecord.domain_name == body.domain)).first()
            if existing:
                raise HTTPException(status_code=409, detail=f"DNS record for '{body.domain}' already exists")
        record.domain_name = body.domain

    if body.record_type is not None:
        if body.record_type not in ["A", "CNAME"]:
            raise HTTPException(status_code=400, detail="Record type must be A or CNAME")
        record.record_type = body.record_type

    if body.values is not None:
        if body.record_type == "A":
            if not body.values or body.values == [""]:
                raise HTTPException(status_code=400, detail="At least one IP address is required for A records")
            for value in body.values:
                if not validate_value(value, "A"):
                    raise HTTPException(status_code=400, detail=f"Invalid IP address: {value}")
        elif body.record_type == "CNAME":
            if not body.values or body.values == [""] or len(body.values) > 1:
                raise HTTPException(status_code=400, detail="CNAME records require exactly one hostname")
            if not validate_value(body.values[0], "CNAME"):
                raise HTTPException(status_code=400, detail=f"Invalid hostname: {body.values[0]}")
        record.values = json.dumps(body.values)

    if body.ttl is not None:
        record.ttl = body.ttl

    if body.is_active is not None:
        record.is_active = body.is_active

    record.updated_at = dt.now().isoformat()
    session.add(record)
    session.commit()
    session.refresh(record)

    values = json.loads(record.values) if record.values else []
    return DnsRecordRead(
        id=record.id,
        domain=record.domain_name,
        record_type=record.record_type,
        values=values,
        ttl=record.ttl,
        is_active=record.is_active,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )

@app.delete("/api/dns/{record_id}")
def delete_dns_record(record_id: int, session: Session = Depends(get_session), auth: bool = Depends(require_admin_or_internal)):
    """Delete a DNS record."""
    record = session.exec(select(DnsRecord).where(DnsRecord.id == record_id)).first()
    if not record:
        raise HTTPException(status_code=404, detail="DNS record not found")

    session.delete(record)
    session.commit()
    return {"status": "SUCCESS", "message": f"DNS record for '{record.domain_name}' deleted"}

# Every dashboard widget in display order with its default size. Mirrors
# `defaultWidgetDefs` in the UI's widgetStore: a key missing here is saved by
# the PUT but never read back, so the user's change reverts on the next load.
WIDGET_DEFAULT_SIZES: dict[str, str] = {
    'energy_insights': 'medium',
    'ambient_timer': 'medium',
    'quick_notes': 'medium',
    'active_media': 'wide',
    'chores_progress': 'tall',
    'upcoming_events': 'wide',
    'quick_assistant': 'medium',
    'device_control': 'tall',
    'workspaces': 'medium',
    'health_activity': 'medium',
    'health_today': 'medium',
    'garden_today': 'medium',
    'climate': 'medium',
    'presence': 'medium',
    'bible_daily': 'medium',
    'recommendations': 'medium',
    'weather': 'medium',
    # Home Assistant's markdown and picture cards: a note in markdown and one
    # picture, both empty until the person fills them, so off by default.
    'note': 'medium',
    'picture': 'medium',
}
_WIDGET_ORDER = {key: index for index, key in enumerate(WIDGET_DEFAULT_SIZES)}
WIDGET_SIZES = frozenset({'small', 'medium', 'wide', 'tall'})
WIDGET_VISIBILITIES = frozenset({'visible', 'hidden', 'removed'})

#: Widgets a child sees before they touch the dashboard: chores, calendar,
#: music/media, notes, the verse of the day, their own suggestions, the
#: weather and device control for the devices they are assigned.
CHILD_WIDGETS = frozenset({
    'chores_progress', 'upcoming_events', 'active_media', 'quick_notes',
    'bible_daily', 'recommendations', 'device_control', 'weather',
})
#: Teens get the child set plus climate control.
TEEN_WIDGETS = CHILD_WIDGETS | {'climate'}
#: Adults see everything except these: Workspaces is opt-in for anyone who is
#: not an admin, and the assistant is governed by its own enabled flag.
ADULT_HIDDEN_WIDGETS = frozenset({'workspaces', 'quick_assistant'})


#: Widgets that start empty and only mean something once the person fills
#: them in: hidden for everyone until added from the widget sheet.
OPT_IN_WIDGETS = frozenset({'note', 'picture'})
#: The note widget's markdown, and the picture widget's image: an https:// URL
#: or a small uploaded image kept inline as a data URL.
NOTE_MAX_CHARS = 10_000
PICTURE_URL_MAX_CHARS = 2_000
PICTURE_DATA_MAX_CHARS = 700_000
_PICTURE_DATA_URL = re.compile(r'^data:image/(png|jpeg|webp|gif);base64,[A-Za-z0-9+/]+={0,2}$')


def widget_config_error(widget_key: str, config: dict | None) -> str | None:
    """Why a note or picture widget's settings cannot be saved, or None when they can.

    The page renders the note as markdown without raw HTML and shows the
    picture in an ``<img>``, but the store is where a script or a huge blob is
    refused, so no client can save one.
    """
    if not isinstance(config, dict):
        return None
    if widget_key == 'note':
        text = config.get('markdown', '')
        title = config.get('title', '')
        if not isinstance(text, str) or not isinstance(title, str):
            return 'The note must be text'
        if len(text) > NOTE_MAX_CHARS:
            return f'The note is longer than {NOTE_MAX_CHARS} characters'
        if len(title) > 80:
            return 'The title is longer than 80 characters'
    if widget_key == 'picture':
        src = config.get('src', '')
        for key in ('caption', 'alt'):
            if not isinstance(config.get(key, ''), str) or len(config.get(key, '')) > 200:
                return f'The {key} must be text of at most 200 characters'
        if not isinstance(src, str):
            return 'The picture must be a link or an uploaded image'
        if src.startswith('data:'):
            if len(src) > PICTURE_DATA_MAX_CHARS:
                return 'The uploaded picture is too large'
            if not _PICTURE_DATA_URL.match(src):
                return 'Only PNG, JPEG, WebP or GIF pictures can be uploaded'
        elif src and (len(src) > PICTURE_URL_MAX_CHARS or not src.lower().startswith('https://') or any(c in src for c in ' "<>')):
            return 'A picture link must be an https:// address'
    return None


def _default_widget_visibility(widget_key: str, user: User) -> str:
    """The default for one widget when the person has no saved row for it.

    Only a default: any row the person saves wins, and Workspaces can be added
    back from the dashboard's widget sheet by anyone.
    """
    if widget_key == 'quick_assistant' or widget_key in OPT_IN_WIDGETS:
        return 'hidden'
    if user.is_admin:
        return 'visible'
    role = user.family_role or 'other'
    if role == 'child':
        return 'visible' if widget_key in CHILD_WIDGETS else 'hidden'
    if role == 'teen':
        return 'visible' if widget_key in TEEN_WIDGETS else 'hidden'
    return 'hidden' if widget_key in ADULT_HIDDEN_WIDGETS else 'visible'


@app.get("/api/widgets/settings", response_model=WidgetSettingsRead)
def get_widget_settings(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Get all widget settings for the current user."""
    widgets = session.exec(select(UserWidget).where(UserWidget.username == user.username)).all()

    # Build settings dict keyed by widget_key
    settings_map = {}
    for w in widgets:
        parsed_pinned = []
        if w.pinned_devices:
            try:
                parsed_pinned = json.loads(w.pinned_devices)
                if not isinstance(parsed_pinned, list):
                    parsed_pinned = []
            except (json.JSONDecodeError, TypeError):
                parsed_pinned = []

        parsed_config = {}
        if w.config:
            try:
                parsed_config = json.loads(w.config)
                if not isinstance(parsed_config, dict):
                    parsed_config = {}
            except (json.JSONDecodeError, TypeError):
                parsed_config = {}

        settings_map[w.widget_key] = UserWidgetRead(
            widget_key=w.widget_key,
            visibility=w.visibility,
            order_index=w.order_index,
            size=w.size,
            is_pinned=w.is_pinned,
            sort_mode=w.sort_mode,
            pinned_devices=parsed_pinned,
            config=parsed_config,
            updated_at=w.updated_at,
        )

    # Return as list, ensure every known widget key has an entry
    result = []
    for index, key in enumerate(WIDGET_DEFAULT_SIZES):
        if key in settings_map:
            result.append(settings_map[key])
        else:
            result.append(UserWidgetRead(
                widget_key=key,
                visibility=_default_widget_visibility(key, user),
                order_index=index,
                size=WIDGET_DEFAULT_SIZES[key],
                is_pinned=False,
                sort_mode=None,
                pinned_devices=[],
                config={},
                updated_at=0,
            ))

    # Check if quick_assistant is enabled
    quick_assistant_enabled = any(
        w.widget_key == 'quick_assistant' and w.visibility == 'visible' for w in widgets
    )

    return {"widgets": result, "quick_assistant_enabled": quick_assistant_enabled}

@app.put("/api/widgets/settings/{widget_key}")
def update_widget_settings(
    widget_key: str,
    body: UserWidgetUpdate,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key)
):
    """Update widget settings for the current user."""
    if widget_key not in WIDGET_DEFAULT_SIZES:
        raise HTTPException(status_code=404, detail=f"Unknown widget '{widget_key}'")
    if body.size is not None and body.size not in WIDGET_SIZES:
        raise HTTPException(status_code=400, detail=f"Invalid widget size '{body.size}'")
    if body.visibility is not None and body.visibility not in WIDGET_VISIBILITIES:
        raise HTTPException(status_code=400, detail=f"Invalid widget visibility '{body.visibility}'")
    config_error = widget_config_error(widget_key, body.config)
    if config_error:
        raise HTTPException(status_code=400, detail=config_error)
    if body.quick_assistant_enabled is not None:
        setting = session.exec(
            select(UserWidget).where(
                UserWidget.username == user.username,
                UserWidget.widget_key == 'quick_assistant'
            )
        ).first()
        visibility = 'visible' if body.quick_assistant_enabled else 'hidden'
        if setting:
            setting.visibility = visibility
        else:
            setting = UserWidget(
                username=user.username,
                widget_key='quick_assistant',
                visibility=visibility,
                order_index=_WIDGET_ORDER['quick_assistant'],
                size=WIDGET_DEFAULT_SIZES['quick_assistant'],
                is_pinned=False,
                sort_mode=None,
                pinned_devices='[]',
                config='{}',
                updated_at=int(datetime.now().timestamp() * 1000),
            )
        session.add(setting)
        session.commit()
        return {"status": "SUCCESS"}

    existing = session.exec(
        select(UserWidget).where(
            UserWidget.username == user.username,
            UserWidget.widget_key == widget_key
        )
    ).first()

    # Not columns: `quick_assistant_enabled` is handled above, `user_id` is
    # never trusted (the row always belongs to the caller).
    update_data = body.model_dump(exclude_unset=True, exclude={'quick_assistant_enabled', 'user_id'})

    if not update_data:
        return {"status": "SUCCESS"}

    # Serialize JSON fields
    if 'pinned_devices' in update_data:
        update_data['pinned_devices'] = json.dumps(update_data['pinned_devices'])
    if 'config' in update_data:
        update_data['config'] = json.dumps(update_data['config'])

    # Creating a quick_assistant row without an explicit visibility must not
    # reveal the widget (model default is 'visible'). An existing row keeps its
    # visibility: resizing an enabled assistant must not switch it off.
    if widget_key == 'quick_assistant' and 'visibility' not in update_data and not existing:
        update_data['visibility'] = 'hidden'

    if existing:
        for key, value in update_data.items():
            setattr(existing, key, value)
        existing.updated_at = int(datetime.now().timestamp() * 1000)
        session.add(existing)
    else:
        # The first change to a widget creates its row. Fields the change does
        # not name keep the widget's defaults: the model's own defaults (size
        # 'medium', order 0) silently resized and reordered every widget the
        # first time anything about it was saved.
        update_data.setdefault('size', WIDGET_DEFAULT_SIZES.get(widget_key, 'medium'))
        update_data.setdefault('order_index', _WIDGET_ORDER.get(widget_key, len(_WIDGET_ORDER)))
        new_widget = UserWidget(
            username=user.username,
            widget_key=widget_key,
            **update_data,
        )
        session.add(new_widget)

    session.commit()
    return {"status": "SUCCESS"}

# Raven Missions (Autonomous Ops & User Tasks)

# Calendar Integration Settings (per-user)

@app.get("/api/calendar/settings")
def get_calendar_settings(
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Get the current user's calendar integration preferences.

    Private-calendar entries never carry their password (encrypted or plain);
    they expose ``has_password`` so the settings page can round-trip them.
    """
    row = session.exec(
        select(UserCalendarSetting).where(UserCalendarSetting.username == user.username)
    ).first()
    data = json.loads(row.data) if row and row.data else {}
    return {"status": "SUCCESS", "settings": _public_calendar_settings(data)}


@app.put("/api/calendar/settings")
def update_calendar_settings(
    body: dict,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Update the current user's calendar integration preferences.

    Accepted keys: default (integration name), disabled (list[str]),
    priority (dict[name->int]), priority_wins (bool: when collapsing
    cross-source duplicates, the highest-priority source wins), ical_urls
    (list[str]), ical_feed_visibility (dict: feed URL/index -> bool, external
    feeds hidden from the household when false), people (list of
    calendar-owner person records: {id, name, color, accounts}),
    private_calendars (list of owner-only CalDAV connector entries
    {kind, base_url, username, password?, read_only?, label?}; passwords are
    encrypted at rest and never returned), reminder_minutes (int, minutes
    before an event its phone reminder goes out; 0 = off, unset = 30) and
    timezone (IANA name the reminders use; unset = the household's).
    Unknown keys are ignored; missing keys are preserved.
    """
    row = session.exec(
        select(UserCalendarSetting).where(UserCalendarSetting.username == user.username)
    ).first()
    if row is None:
        row = UserCalendarSetting(username=user.username, data={})
        session.add(row)

    data = json.loads(row.data) if (row and row.data) else {}
    allowed = {
        "default", "disabled", "priority", "priority_wins", "ical_urls",
        "ical_feed_visibility", "people", "private_calendars",
        "reminder_minutes", "timezone",
    }
    if "reminder_minutes" in (body or {}):
        minutes = body["reminder_minutes"]
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 0 <= minutes <= 1440:
            raise HTTPException(status_code=422, detail="reminder_minutes must be a whole number from 0 to 1440")
    if (body or {}).get("timezone"):
        try:
            ZoneInfo(str(body["timezone"]))
        except (ZoneInfoNotFoundError, ValueError):
            raise HTTPException(status_code=422, detail=f"Unknown timezone: {body['timezone']}") from None
    if "priority_wins" in (body or {}) and not isinstance(body["priority_wins"], bool):
        raise HTTPException(status_code=422, detail="priority_wins must be true or false")
    if "ical_feed_visibility" in (body or {}):
        data["ical_feed_visibility"] = _validate_ical_feed_visibility(body["ical_feed_visibility"])
    if "private_calendars" in (body or {}):
        existing = data.get("private_calendars") if isinstance(data.get("private_calendars"), list) else []
        data["private_calendars"] = _seal_private_calendars(body["private_calendars"], existing)
    for key, value in (body or {}).items():
        if key in allowed and key not in ("ical_feed_visibility", "private_calendars"):
            data[key] = value
    row.data = json.dumps(data)
    session.add(row)
    session.commit()
    return {"status": "SUCCESS", "settings": _public_calendar_settings(data)}


# Where each user left off in a workspace (private, per user + workspace)


# Workspace chats (one conversation per tab, owned by its user)

_CHAT_MAX_PARTS_BYTES = 512 * 1024
_CHAT_ROLES = ("user", "assistant")


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _own_chat(session: Session, user: User, chat_id: str) -> WorkspaceChat:
    chat = session.get(WorkspaceChat, chat_id)
    # Someone else's chat is "not found", not "forbidden": its existence is private too.
    if not chat or chat.username != user.username:
        raise HTTPException(status_code=404, detail="Chat not found")
    return chat


def _chat_summary(chat: WorkspaceChat, count: int | None = None) -> dict:
    data = {"id": chat.id, "workspace_id": chat.workspace_id, "title": chat.title,
            "created_at": chat.created_at, "updated_at": chat.updated_at}
    if count is not None:
        data["message_count"] = count
    return data


def _message_dict(m: WorkspaceChatMessage) -> dict:
    return {"id": m.id, "role": m.role, "parts": json.loads(m.parts or "[]"),
            "meta": json.loads(m.meta or "{}"), "created_at": m.created_at}


@app.get("/api/users/me/workspace-chats")
def list_workspace_chats(workspace_id: str, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    chats = session.exec(
        select(WorkspaceChat)
        .where(WorkspaceChat.username == user.username, WorkspaceChat.workspace_id == workspace_id)
        .order_by(WorkspaceChat.updated_at.desc())
        .limit(100)
    ).all()
    out = []
    for chat in chats:
        count = len(session.exec(select(WorkspaceChatMessage.id).where(WorkspaceChatMessage.chat_id == chat.id)).all())
        out.append(_chat_summary(chat, count))
    return {"chats": out}


@app.post("/api/users/me/workspace-chats")
def create_workspace_chat(body: dict, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    workspace_id = str(body.get("workspace_id") or "").strip()
    if not workspace_id:
        raise HTTPException(status_code=422, detail="workspace_id is required")
    now = _now_iso()
    chat = WorkspaceChat(
        id=uuid.uuid4().hex,
        workspace_id=workspace_id,
        username=user.username,
        title=(str(body.get("title") or "").strip() or "New chat")[:120],
        created_at=now,
        updated_at=now,
    )
    session.add(chat)
    session.commit()
    return _chat_summary(chat, 0)


@app.get("/api/users/me/workspace-chats/{chat_id}")
def get_workspace_chat(chat_id: str, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    chat = _own_chat(session, user, chat_id)
    messages = session.exec(
        select(WorkspaceChatMessage).where(WorkspaceChatMessage.chat_id == chat.id).order_by(WorkspaceChatMessage.id)
    ).all()
    return {**_chat_summary(chat, len(messages)), "messages": [_message_dict(m) for m in messages]}


@app.patch("/api/users/me/workspace-chats/{chat_id}")
def rename_workspace_chat(chat_id: str, body: dict, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    chat = _own_chat(session, user, chat_id)
    title = str(body.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=422, detail="title is required")
    chat.title = title[:120]
    chat.updated_at = _now_iso()
    session.add(chat)
    session.commit()
    return _chat_summary(chat)


@app.delete("/api/users/me/workspace-chats/{chat_id}")
def delete_workspace_chat(chat_id: str, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    chat = _own_chat(session, user, chat_id)
    for m in session.exec(select(WorkspaceChatMessage).where(WorkspaceChatMessage.chat_id == chat.id)).all():
        session.delete(m)
    session.delete(chat)
    session.commit()
    return {"status": "SUCCESS"}


@app.post("/api/users/me/workspace-chats/{chat_id}/messages")
def append_workspace_chat_message(chat_id: str, body: dict, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    chat = _own_chat(session, user, chat_id)
    role = str(body.get("role") or "")
    if role not in _CHAT_ROLES:
        raise HTTPException(status_code=422, detail="role must be user or assistant")
    parts = body.get("parts")
    if not isinstance(parts, list):
        raise HTTPException(status_code=422, detail="parts must be a list")
    encoded = json.dumps(parts)
    if len(encoded) > _CHAT_MAX_PARTS_BYTES:
        raise HTTPException(status_code=413, detail="message too large")
    message = WorkspaceChatMessage(
        chat_id=chat.id, role=role, parts=encoded, meta=json.dumps(body.get("meta") or {}), created_at=_now_iso()
    )
    chat.updated_at = message.created_at
    # The first thing asked names the chat, the way most chat apps title a thread.
    if role == "user" and chat.title == "New chat":
        first = next((p.get("text", "") for p in parts if isinstance(p, dict) and p.get("type") == "text"), "")
        if first.strip():
            chat.title = " ".join(first.split())[:60]
    session.add(message)
    session.add(chat)
    session.commit()
    session.refresh(message)
    return _message_dict(message)


@app.get("/api/users/me/workspace-sessions")
def get_workspace_sessions(
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Every workspace session this user has saved, keyed by workspace id.

    A row whose JSON cannot be parsed is skipped rather than failing the whole
    list: one corrupt entry should cost that entry, not the other workspaces.
    """
    rows = session.exec(
        select(UserWorkspaceSession).where(UserWorkspaceSession.username == user.username)
    ).all()
    sessions: dict[str, object] = {}
    for row in rows:
        try:
            sessions[row.workspace_id] = json.loads(row.data) if row.data else {}
        except (TypeError, ValueError):
            log.warning(
                f"[workspace-session] skipping unreadable entry for "
                f"{user.username}/{row.workspace_id}"
            )
    return {"status": "SUCCESS", "sessions": sessions}


@app.put("/api/users/me/workspace-sessions/{workspace_id}")
def put_workspace_session(
    workspace_id: str,
    body: dict,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Save where this user left off in one workspace.

    The body is the session blob the client produced; it is stored whole
    because the client is the only thing that knows its shape and it validates
    every field again on the way back in.
    """
    row = session.exec(
        select(UserWorkspaceSession).where(
            UserWorkspaceSession.username == user.username,
            UserWorkspaceSession.workspace_id == workspace_id,
        )
    ).first()
    if row is None:
        row = UserWorkspaceSession(username=user.username, workspace_id=workspace_id, data="{}")
        session.add(row)
    row.data = json.dumps(body or {})
    row.updated_at = datetime.now(UTC).isoformat()
    session.add(row)
    session.commit()
    return {"status": "SUCCESS", "workspace_id": workspace_id}


@app.delete("/api/users/me/workspace-sessions/{workspace_id}")
def delete_workspace_session(
    workspace_id: str,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Forget one workspace session for this user."""
    row = session.exec(
        select(UserWorkspaceSession).where(
            UserWorkspaceSession.username == user.username,
            UserWorkspaceSession.workspace_id == workspace_id,
        )
    ).first()
    if row is not None:
        session.delete(row)
        session.commit()
    return {"status": "SUCCESS", "workspace_id": workspace_id}


# Per-user website/widget theme (same pack schema as the web client)
#: A phone fix older than this is not "where they are" for the weather.
WEATHER_LIVE_MAX_AGE_S = 6 * 3600
#: What each person may switch off for weather notices (docs/WEATHER.md).
WEATHER_NOTIFICATION_KEYS = ("storms", "warnings", "outlook", "reminders")
WEATHER_OUTLOOK_TIME = "06:30"
#: The weather events a personal reminder may watch (the execution rule kinds).
WEATHER_REMINDER_KINDS = frozenset({
    "rain", "snow", "freeze", "heat", "wind", "thunderstorm", "heavy_rain",
    "freezing_rain", "cold", "temperature_drop", "combined", "warning",
})
WEATHER_CONDITION_OPS = frozenset({">=", "<=", "==", "!=", ">", "<", "is", "is_not"})
WEATHER_MAX_REMINDERS = 20


def _clean_weather_reminder(item: object) -> dict | None:
    """One personal reminder: the fields the execution rules understand.

    Personal reminders only ever notify their owner, so recipient and action
    fields are deliberately not stored here (docs/WEATHER.md).
    """
    if not isinstance(item, dict):
        return None
    kind = str(item.get("kind") or "").strip()
    if kind not in WEATHER_REMINDER_KINDS:
        return None
    out: dict = {"kind": kind}
    rid = str(item.get("id") or "").strip()
    if rid:
        out["id"] = rid[:40]
    title = str(item.get("title") or "").strip()
    if title:
        out["title"] = title[:80]
    note = str(item.get("note") or "").strip()
    if note:
        out["note"] = note[:200]
    for key, low, high in (("hours", 1, 168), ("lead_time", 0, 168), ("priority", 1, 5)):
        value = item.get(key)
        if value in (None, ""):
            continue
        try:
            out[key] = max(low, min(int(value), high))
        except (TypeError, ValueError):
            continue
    threshold = item.get("threshold")
    if threshold not in (None, ""):
        with suppress(TypeError, ValueError):
            out["threshold"] = float(threshold)
    for key in ("when_started", "acknowledge", "quiet_hours"):
        if isinstance(item.get(key), bool):
            out[key] = item[key]
    conditions = item.get("conditions")
    if isinstance(conditions, dict):
        items = []
        for cond in conditions.get("items") if isinstance(conditions.get("items"), list) else []:
            if not isinstance(cond, dict):
                continue
            field = str(cond.get("field") or "").strip().lower()[:24]
            op = str(cond.get("op") or "").strip()
            value = cond.get("value")
            if not field or op not in WEATHER_CONDITION_OPS or value is None:
                continue
            if isinstance(value, bool):
                items.append({"field": field, "op": op, "value": value})
                continue
            try:
                items.append({"field": field, "op": op, "value": float(value)})
            except (TypeError, ValueError):
                continue
        if items:
            out["conditions"] = {"match": "any" if conditions.get("match") == "any" else "all", "items": items[:12]}
    followup = item.get("followup")
    if isinstance(followup, dict):
        try:
            hours = float(followup.get("hours") or 3)
        except (TypeError, ValueError):
            hours = 3.0
        out["followup"] = {"hours": max(0.25, min(hours, 72)),
                           "title": str(followup.get("title") or "").strip()[:80],
                           "note": str(followup.get("note") or "").strip()[:200]}
    warning_event = str(item.get("warning_event") or item.get("event_type") or "").strip()
    if warning_event:
        out["warning_event"] = warning_event[:120]
    warning_severity = str(item.get("warning_severity") or item.get("min_severity") or "").strip().title()
    if warning_severity in {"Minor", "Moderate", "Severe", "Extreme"}:
        out["warning_severity"] = warning_severity
    return out


def _clean_weather_reminders(raw: object) -> list[dict]:
    out = []
    for item in raw if isinstance(raw, list) else []:
        cleaned = _clean_weather_reminder(item)
        if cleaned is not None:
            out.append(cleaned)
        if len(out) >= WEATHER_MAX_REMINDERS:
            break
    return out


def _weather_prefs(session: Session, username: str) -> dict:
    """What the person chose: ``follow`` their phone, their own ``location``, ``units``,
    and their weather notice settings with the defaults for their age."""
    row = session.exec(select(UserWeatherSetting).where(UserWeatherSetting.username == username)).first()
    try:
        data = json.loads(row.data) if row and row.data else {}
    except (ValueError, TypeError):
        data = {}
    user = session.exec(select(User).where(User.username == username)).first()
    minor = bool(user and (user.family_role or "other") in roles.MINOR_FAMILY_ROLES)
    notifications = {"storms": True, "warnings": True, "outlook": not minor, "reminders": True}
    saved = data.get("notifications")
    if isinstance(saved, dict):
        for key in WEATHER_NOTIFICATION_KEYS:
            if isinstance(saved.get(key), bool):
                notifications[key] = saved[key]
    outlook_time = data.get("outlook_time")
    if not isinstance(outlook_time, str) or not _valid_outlook_time(outlook_time):
        outlook_time = WEATHER_OUTLOOK_TIME
    return {"location": data.get("location"), "units": data.get("units"), "follow": data.get("follow") is True,
            "notifications": notifications, "outlook_time": outlook_time,
            "reminders": _clean_weather_reminders(data.get("reminders"))}


def _valid_outlook_time(value: str) -> bool:
    """``HH:MM`` on a 24 hour clock."""
    try:
        hour, minute = (int(part) for part in value.split(":", 1))
    except (TypeError, ValueError):
        return False
    return 0 <= hour <= 23 and 0 <= minute <= 59 and len(value) == 5


def _weather_live_location(session: Session, username: str, now: float | None = None) -> dict | None:
    """Where the person's phone last reported, for their forecast; None when
    sharing is paused, the fix is over ``WEATHER_LIVE_MAX_AGE_S`` old, or there
    is none. Rounded to about a kilometre: plenty for weather, and nearby
    fixes share one cached forecast."""
    now = now or time.time()
    if _location_paused(session, username, now) is not None:
        return None
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == f"user_location:{username.lower()}")).first()
    try:
        fix = json.loads(row.value) if row and row.value else {}
        lat, lon = float(fix["latitude"]), float(fix["longitude"])
        at = float(fix.get("timestamp") or fix.get("updated_at") or 0)
    except (TypeError, ValueError, KeyError):
        return None
    if now - at > WEATHER_LIVE_MAX_AGE_S or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return {"name": "Where you are", "latitude": round(lat, 2), "longitude": round(lon, 2)}


@app.get("/api/users/me/weather")
def get_user_weather(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """This person's weather choice; null means the household default (docs/WEATHER.md).

    ``live``: they follow their phone and it reported recently enough to use.
    """
    return _my_weather(session, user.username)


def _my_weather(session: Session, username: str) -> dict:
    prefs = _weather_prefs(session, username)
    live = prefs["follow"] and _weather_live_location(session, username) is not None
    return {"status": "SUCCESS", **prefs, "live": live}


@app.put("/api/users/me/weather")
def update_user_weather(body: dict, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Set or clear this person's weather location and units.

    ``location``: ``{name, latitude, longitude}`` or null (back to the
    household default the admin set). ``follow``: true to use where their
    phone is (falling back to ``location``, then the household's). ``units``:
    "imperial", "metric" or null. ``notifications``: an object with any of
    ``storms``, ``warnings``, ``outlook`` and ``reminders`` set true or false.
    ``outlook_time``: "HH:MM" local, or null for 06:30. Missing keys are
    preserved.
    """
    row = session.exec(select(UserWeatherSetting).where(UserWeatherSetting.username == user.username)).first()
    if row is None:
        row = UserWeatherSetting(username=user.username, data="{}")
        session.add(row)
    try:
        data = json.loads(row.data) if row.data else {}
    except (ValueError, TypeError):
        data = {}
    body = body or {}
    if "location" in body:
        loc = body["location"]
        if loc is None:
            data.pop("location", None)
        else:
            try:
                lat, lon = float(loc["latitude"]), float(loc["longitude"])
            except (TypeError, ValueError, KeyError):
                raise HTTPException(status_code=422, detail="location needs latitude and longitude") from None
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise HTTPException(status_code=422, detail="latitude must be -90 to 90 and longitude -180 to 180")
            name = str(loc.get("name") or "").strip()[:60]
            data["location"] = {"name": name or None, "latitude": round(lat, 4), "longitude": round(lon, 4)}
    if "follow" in body:
        if body["follow"] is True:
            data["follow"] = True
        elif body["follow"] in (False, None):
            data.pop("follow", None)
        else:
            raise HTTPException(status_code=422, detail="follow must be true or false")
    if "units" in body:
        if body["units"] is None:
            data.pop("units", None)
        elif body["units"] in ("imperial", "metric"):
            data["units"] = body["units"]
        else:
            raise HTTPException(status_code=422, detail="units must be imperial or metric")
    if "notifications" in body:
        raw = body["notifications"]
        if raw is None:
            data.pop("notifications", None)
        elif not isinstance(raw, dict):
            raise HTTPException(status_code=422, detail="notifications must be an object")
        else:
            saved = data.get("notifications")
            saved = dict(saved) if isinstance(saved, dict) else {}
            for key, value in raw.items():
                if key not in WEATHER_NOTIFICATION_KEYS:
                    raise HTTPException(status_code=422, detail=f"unknown weather notification {key!r}")
                if not isinstance(value, bool):
                    raise HTTPException(status_code=422, detail=f"{key} must be true or false")
                saved[key] = value
            data["notifications"] = saved
    if "outlook_time" in body:
        value = body["outlook_time"]
        if value is None:
            data.pop("outlook_time", None)
        elif isinstance(value, str) and _valid_outlook_time(value):
            data["outlook_time"] = value
        else:
            raise HTTPException(status_code=422, detail="outlook_time must be HH:MM")
    if "reminders" in body:
        raw = body["reminders"]
        if raw is None:
            data.pop("reminders", None)
        elif not isinstance(raw, list):
            raise HTTPException(status_code=422, detail="reminders must be a list")
        else:
            data["reminders"] = _clean_weather_reminders(raw)
    row.data = json.dumps(data)
    session.add(row)
    session.commit()
    return _my_weather(session, user.username)


@app.get("/api/internal/weather/prefs", dependencies=[Depends(require_internal)])
def internal_weather_prefs(username: str, session: Session = Depends(get_session)):
    """The place a person's forecast is for, for execution (docs/WEATHER.md).

    ``location`` is the effective one: where their phone is when they follow
    it and it reported recently, else the place they chose, else null (the
    household's). ``live`` says it came from the phone.
    """
    name = username.strip().lower()
    prefs = _weather_prefs(session, name)
    live = _weather_live_location(session, name) if prefs["follow"] else None
    return {"status": "SUCCESS", **prefs, "location": live or prefs["location"], "live": live is not None}


@app.get("/api/users/me/theme")
def get_user_theme(
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Get the current user's website/widget theme preference."""
    row = session.exec(
        select(UserThemeSetting).where(UserThemeSetting.username == user.username)
    ).first()
    data = json.loads(row.data) if row and row.data else {}
    return {
        "status": "SUCCESS",
        "theme_id": data.get("theme_id") or "aurora",
        "packs": data.get("packs") or [],
    }


@app.put("/api/users/me/theme")
def update_user_theme(
    body: dict,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Update theme_id and/or imported user theme packs for this user.

    Packs must satisfy the web schematic (kind=jarvis.health-theme-pack).
    Unknown keys are ignored; missing keys are preserved.
    """
    row = session.exec(
        select(UserThemeSetting).where(UserThemeSetting.username == user.username)
    ).first()
    if row is None:
        row = UserThemeSetting(username=user.username, data="{}")
        session.add(row)

    data = json.loads(row.data) if row and row.data else {}
    allowed = {"theme_id", "packs"}
    for key, value in (body or {}).items():
        if key not in allowed:
            continue
        if key == "theme_id":
            if not isinstance(value, str) or not value.strip():
                raise HTTPException(status_code=422, detail="theme_id must be a non-empty string")
            data["theme_id"] = value.strip()
        elif key == "packs":
            if not isinstance(value, list):
                raise HTTPException(status_code=422, detail="packs must be a list of theme packs")
            for pack in value:
                if not isinstance(pack, dict) or pack.get("kind") != "jarvis.health-theme-pack":
                    raise HTTPException(
                        status_code=422,
                        detail='each pack must be an object with kind "jarvis.health-theme-pack"',
                    )
                if pack.get("schemaVersion") != 1:
                    raise HTTPException(status_code=422, detail="pack.schemaVersion must be 1")
            data["packs"] = value
    row.data = json.dumps(data)
    session.add(row)
    session.commit()
    return {
        "status": "SUCCESS",
        "theme_id": data.get("theme_id") or "aurora",
        "packs": data.get("packs") or [],
    }


# Per-user opt-in activity sharing (private by default)

ACTIVITY_SHARE_SCOPES = {"totals", "workouts", "achievements", "bible"}
ACTIVITY_AUDIENCES = {"circle", "users"}


def _activity_sharing_data(row: UserActivitySharing | None) -> dict:
    raw = json.loads(row.data) if row and row.data else {}
    share = raw.get("share")
    if not isinstance(share, list):
        share = ["totals"]
    user_ids = raw.get("user_ids")
    if not isinstance(user_ids, list):
        user_ids = []
    return {
        "enabled": bool(raw.get("enabled", False)),
        "audience": raw.get("audience") if raw.get("audience") in ACTIVITY_AUDIENCES else "circle",
        "user_ids": [str(u).strip() for u in user_ids if str(u).strip()],
        "share": [s for s in share if s in ACTIVITY_SHARE_SCOPES],
    }


@app.get("/api/users/me/activity-sharing")
def get_activity_sharing(
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Current user's activity-sharing preference (defaults to off).

    A child or teen is projected as locked-on to the family circle even if
    they have no row yet, so the UI and the geo feed agree before the first
    save. Adult children and other adults keep the private default.
    """
    row = session.exec(
        select(UserActivitySharing).where(UserActivitySharing.username == user.username)
    ).first()
    data = _activity_sharing_data(row)
    if user.family_role in roles.MINOR_FAMILY_ROLES:
        data.update({"enabled": True, "audience": "circle", "user_ids": []})
    return {"status": "SUCCESS", "sharing_locked": user.family_role in roles.MINOR_FAMILY_ROLES, **data}


@app.put("/api/users/me/activity-sharing")
def update_activity_sharing(
    body: dict,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    """Opt in/out of sharing activity. Nothing is visible to others until enabled."""
    row = session.exec(
        select(UserActivitySharing).where(UserActivitySharing.username == user.username)
    ).first()
    if row is None:
        row = UserActivitySharing(username=user.username, data="{}")
        session.add(row)

    data = _activity_sharing_data(row)
    minor = user.family_role in roles.MINOR_FAMILY_ROLES
    for key, value in (body or {}).items():
        if key == "enabled":
            if not isinstance(value, bool):
                raise HTTPException(status_code=422, detail="enabled must be a boolean")
            if minor and value is False:
                raise HTTPException(status_code=403, detail="A child or teen's family sharing cannot be turned off")
            data["enabled"] = value
        elif key == "audience":
            if value not in ACTIVITY_AUDIENCES:
                raise HTTPException(status_code=422, detail='audience must be "circle" or "users"')
            data["audience"] = value
        elif key == "user_ids":
            if not isinstance(value, list) or not all(isinstance(u, str) and u.strip() for u in value):
                raise HTTPException(status_code=422, detail="user_ids must be a list of usernames")
            data["user_ids"] = [u.strip() for u in value]
        elif key == "share":
            if (
                not isinstance(value, list)
                or not value
                or any(s not in ACTIVITY_SHARE_SCOPES for s in value)
            ):
                raise HTTPException(
                    status_code=422,
                    detail=f"share must be a non-empty subset of {sorted(ACTIVITY_SHARE_SCOPES)}",
                )
            data["share"] = sorted(set(value))
    if minor:
        data.update({"enabled": True, "audience": "circle", "user_ids": []})
    row.data = json.dumps(data)
    session.add(row)
    session.commit()
    return {"status": "SUCCESS", "sharing_locked": minor, **data}


def may_view_raw_data(viewer: User | None, subject: User | None) -> bool:
    """Whether ``viewer`` may see ``subject``'s collected raw data (phone usage,
    the activity stream) -- the Phase 11 visibility rule (docs/HEALTH_HUB.md).

    A minor's raw data is open to the parents and no one else: an admin, the
    father, and the linked mother (any mother when none is linked). The minor
    sees their suggestions, not the stream behind them, and siblings never see
    each other's. The father and the mother share theirs with each other;
    any other adult's raw data is their own.
    """
    if viewer is None or subject is None:
        return False
    parents = {"father", "mother"}
    if viewer.family_role in parents and subject.family_role in parents and viewer.username != subject.username:
        return True
    if (subject.family_role or "other") in roles.MINOR_FAMILY_ROLES:
        if viewer.username == subject.username:
            return False
        if viewer.is_admin or viewer.family_role == "father":
            return True
        if viewer.family_role == "mother":
            return not subject.mother_username or subject.mother_username == viewer.username
        return False
    return viewer.username == subject.username


def may_view_comms(viewer: User | None, subject: User | None) -> bool:
    """Whether ``viewer`` may see ``subject``'s calls, texts and message
    notifications: the parents', which is the raw-data rule
    (:func:`may_view_raw_data`): a minor's are an admin's (every admin is a
    parent), the father's and the linked mother's; the father's and the
    mother's are each other's; a grown member's are their own.
    """
    return may_view_raw_data(viewer, subject)


def may_view_technical_data(viewer: User | None, subject: User | None) -> bool:
    """Whether ``viewer`` may also see the technical side of ``subject``'s data
    (devices, app versions, guard and permission states, sync times; the
    family member page, docs/FAMILY_MEMBER_PAGE.md).

    Narrower than :func:`may_view_raw_data`: the mother sees every personal
    detail of her children's and the father's data, while the device and
    configuration side stays with the father and admins. A member always sees
    their own.
    """
    if viewer is None or subject is None:
        return False
    if viewer.username == subject.username:
        return True
    if viewer.is_admin or viewer.family_role == "father":
        return may_view_raw_data(viewer, subject)
    return False


# --- screen time: budgets, routines, more-time requests (Phase 11 step 4) ---

_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
_WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def _may_manage_screen_time(viewer: User | None, subject: User | None) -> bool:
    """Budgets are for minors, and set by their parents (the same rule as
    their collected data)."""
    return (
        subject is not None
        and (subject.family_role or "other") in roles.MINOR_FAMILY_ROLES
        and may_view_raw_data(viewer, subject)
    )


def _is_household_owner(viewer: User | None, subject: User | None) -> bool:
    """The parents own every device in the household: an admin, the father or
    the mother may lock or unlock any member's phone or tablet."""
    return (
        viewer is not None
        and subject is not None
        and (bool(viewer.is_admin) or viewer.family_role in ("father", "mother"))
    )


def _may_edit_screen_time(viewer: User | None, subject: User | None) -> bool:
    """Who may change a member's screen-time rules: a minor's parents, or a
    grown member themselves (to clear or turn off their own rules after
    coming of age)."""
    if viewer is None or subject is None:
        return False
    if (subject.family_role or "other") not in roles.MINOR_FAMILY_ROLES:
        return viewer.username == subject.username
    return _may_manage_screen_time(viewer, subject)


def _screen_subject(session: Session, username: str) -> User:
    subject = session.exec(select(User).where(User.username == username.strip().lower())).first()
    if subject is None:
        raise HTTPException(status_code=404, detail="No such member")
    return subject


def _screen_rules(session: Session, username: str) -> dict:
    row = session.get(ScreenRules, username)
    try:
        return json.loads(row.data) if row and row.data else {}
    except ValueError:
        return {}


def _save_screen_rules(session: Session, username: str, rules: dict, by: str) -> None:
    """Replace a member's rules (the caller commits)."""
    row = session.get(ScreenRules, username) or ScreenRules(username=username)
    row.data = json.dumps(rules)
    row.updated_by = by
    row.updated_at = datetime.now(UTC).isoformat()
    session.add(row)


def _visible_requests(session: Session, caller: User, rows: list) -> list:
    """Of a list of requests (more time, ask-a-parent), the caller's own and
    those of the children they manage, newest first, at most 100."""
    people = {u.username: u for u in session.exec(select(User)).all()}
    visible = [
        r for r in rows
        if r.username == caller.username or _may_manage_screen_time(caller, people.get(r.username))
    ]
    visible.sort(key=lambda r: r.created_at, reverse=True)
    return visible[:100]


def _granted_minutes(session: Session, username: str, day: str) -> int:
    rows = session.exec(
        select(ScreenTimeRequest).where(
            ScreenTimeRequest.username == username,
            ScreenTimeRequest.day == day,
            ScreenTimeRequest.status == "granted",
        )
    ).all()
    return sum(r.granted_minutes for r in rows)


def _granted_until(session: Session, username: str, day: str) -> str | None:
    """When the latest time a parent gave on ``day`` runs out (ISO, UTC), or
    None: given minutes count from the moment they were given, so a grant at
    bedtime or in school hours opens the phone for that long."""
    rows = session.exec(
        select(ScreenTimeRequest).where(
            ScreenTimeRequest.username == username,
            ScreenTimeRequest.day == day,
            ScreenTimeRequest.status == "granted",
        )
    ).all()
    ends = []
    for r in rows:
        try:
            given = datetime.fromisoformat(str(r.decided_at))
        except ValueError:
            continue
        if given.tzinfo is None:
            given = given.replace(tzinfo=UTC)
        ends.append(given + timedelta(minutes=r.granted_minutes or 0))
    return max(ends).isoformat() if ends else None


def _household_day(value: datetime | None = None) -> str:
    """The local household day, falling back to UTC when no zone is set."""
    now = value or datetime.now(UTC)
    try:
        return now.astimezone(household_tz.zoneinfo()).date().isoformat()
    except Exception:
        return now.astimezone(UTC).date().isoformat()


def _expire_screen_time_requests(session: Session, now: datetime | None = None) -> None:
    """Unanswered asks from an earlier day become expired, so approval rates
    do not quietly count them as still waiting forever (the caller commits)."""
    stamp = now or datetime.now(UTC)
    today = _household_day(stamp)
    rows = session.exec(
        select(ScreenTimeRequest).where(ScreenTimeRequest.status == "pending")
    ).all()
    for row in rows:
        if row.day < today:
            row.status = "expired"
            session.add(row)


def _expire_unlock_requests(session: Session, username: str, now: datetime | None = None) -> None:
    """Mark this child's overdue unlock requests expired (the caller commits)."""
    stamp = now or datetime.now(UTC)
    rows = session.exec(
        select(GuardUnlockRequest).where(
            GuardUnlockRequest.username == username, GuardUnlockRequest.status == "pending"
        )
    ).all()
    for row in rows:
        _expire_if_due(session, row, stamp)
    session.commit()


# An Android package name: dotted segments of letters, digits and underscores.
_PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
# A domain the web filter matches (and every name under it).
_DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}\.?$")


# Each earning setting's allowed range: steps per block, minutes of exercise
# per block, and the minutes each earns; the daily cap.
_EARN_LIMITS = {
    "steps_every": (100, 50000),
    "steps_min": (1, 240),
    "exercise_every": (1, 240),
    "exercise_min": (1, 240),
    "chore_min": (1, 240),
    "max_min": (1, 720),
}


def _clean_screen_rules(body: dict) -> dict:
    """Only known keys, in range; a bad value is a 422, never silently kept."""
    out: dict = {}
    for key in ("daily_limit_min", "weekend_limit_min"):
        if body.get(key) is not None:
            value = body[key]
            if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 1440:
                raise HTTPException(status_code=422, detail=f"{key} must be whole minutes from 0 to 1440")
            out[key] = value
    # The weekly schedule (a limit per day): {weekday: minutes},
    # each day overriding the daily and weekend limits.
    if body.get("day_limits") is not None:
        days = body["day_limits"]
        if not isinstance(days, dict) or any(
            d not in _WEEKDAYS or not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 1440 for d, v in days.items()
        ):
            raise HTTPException(status_code=422, detail="day_limits must map mon..sun to whole minutes from 0 to 1440")
        out["day_limits"] = {d: days[d] for d in _WEEKDAYS if d in days}
    for key in ("bedtime_start", "bedtime_end", "school_start", "school_end"):
        if body.get(key):
            if not isinstance(body[key], str) or not _HHMM.match(body[key]):
                raise HTTPException(status_code=422, detail=f"{key} must be HH:MM")
            out[key] = body[key]
    if body.get("school_days") is not None:
        days = body["school_days"]
        if not isinstance(days, list) or any(d not in _WEEKDAYS for d in days):
            raise HTTPException(status_code=422, detail="school_days must be mon..sun")
        out["school_days"] = list(dict.fromkeys(days))
    if body.get("always_allowed") is not None:
        apps = body["always_allowed"]
        if not isinstance(apps, list) or any(not isinstance(a, str) or not a.strip() for a in apps):
            raise HTTPException(status_code=422, detail="always_allowed must be package names")
        out["always_allowed"] = [a.strip() for a in apps][:50]
    # App control (step 5): apps blocked outright, per-app daily minutes,
    # remote install/uninstall lists, and COSU kiosk mode.
    for pkg_list_key in ("blocked_apps", "uninstall_apps", "install_apps", "kiosk_apps", "lock_suspend_apps"):
        if body.get(pkg_list_key) is not None:
            apps = body[pkg_list_key]
            if not isinstance(apps, list) or any(not isinstance(a, str) or not _PACKAGE.match(a.strip()) for a in apps):
                raise HTTPException(status_code=422, detail=f"{pkg_list_key} must be package names")
            out[pkg_list_key] = list(dict.fromkeys(a.strip() for a in apps))[:200]
    if body.get("kiosk_mode") is not None:
        if not isinstance(body["kiosk_mode"], bool):
            raise HTTPException(status_code=422, detail="kiosk_mode must be true or false")
        out["kiosk_mode"] = body["kiosk_mode"]
    # What a locked child can still use inside Jarvis (chat is always in).
    if body.get("locked_sections") is not None:
        sections = body["locked_sections"]
        if not isinstance(sections, list) or any(not isinstance(x, str) or x not in LOCKED_SECTIONS for x in sections):
            raise HTTPException(status_code=422, detail=f"locked_sections must be among {', '.join(LOCKED_SECTIONS)}")
        out["locked_sections"] = list(dict.fromkeys(sections))
    # Earned time (docs/HEALTH_HUB.md, "Earning time and chores first"): minutes for steps,
    # exercise and chores, with a daily cap; and "chores first", which locks
    # the phone until today's chores are ticked off.
    if body.get("earn") is not None:
        earn = body["earn"]
        if not isinstance(earn, dict) or any(k not in _EARN_LIMITS for k in earn):
            raise HTTPException(status_code=422, detail=f"earn may only set {', '.join(_EARN_LIMITS)}")
        clean_earn: dict = {}
        for key, (low, high) in _EARN_LIMITS.items():
            value = earn.get(key)
            if value is None:
                continue
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise HTTPException(status_code=422, detail=f"earn.{key} must be a whole number from {low} to {high}")
            clean_earn[key] = value
        for every, minutes, what in (("steps_every", "steps_min", "steps"), ("exercise_every", "exercise_min", "exercise")):
            if (every in clean_earn) != (minutes in clean_earn):
                raise HTTPException(status_code=422, detail=f"earning for {what} needs both how much and how many minutes")
        if clean_earn:
            out["earn"] = clean_earn
    if body.get("chores_first") is not None:
        if not isinstance(body["chores_first"], bool):
            raise HTTPException(status_code=422, detail="chores_first must be true or false")
        if body["chores_first"]:
            out["chores_first"] = True
    if body.get("app_limits") is not None:
        limits = body["app_limits"]
        if not isinstance(limits, dict) or any(
            not isinstance(k, str) or not _PACKAGE.match(k.strip())
            or not isinstance(v, int) or isinstance(v, bool) or not 0 <= v <= 1440
            for k, v in limits.items()
        ):
            raise HTTPException(status_code=422, detail="app_limits must map package names to whole minutes from 0 to 1440")
        out["app_limits"] = {k.strip(): v for k, v in list(limits.items())[:200]}
    if body.get("app_allow_until") is not None:
        until = body["app_allow_until"]
        if not isinstance(until, dict) or any(
            not isinstance(p, str) or not _PACKAGE.match(p.strip()) or not isinstance(v, str) for p, v in until.items()
        ):
            raise HTTPException(status_code=422, detail="app_allow_until must map package names to ISO times")
        now = datetime.now(UTC)
        kept_apps: dict = {}
        for p, v in until.items():
            try:
                ends = datetime.fromisoformat(v)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="app_allow_until must map package names to ISO times") from exc
            if (ends if ends.tzinfo else ends.replace(tzinfo=UTC)) > now:
                kept_apps[p.strip()] = v
        out["app_allow_until"] = kept_apps
    # The phone's web filter (step 5): on/off, the family-safe resolver for adult
    # and malware sites, safe search, and the parent's own block and allow lists.
    if body.get("web_filter") is not None:
        wf = body["web_filter"]
        if not isinstance(wf, dict):
            raise HTTPException(status_code=422, detail="web_filter must be an object")
        clean: dict = {}
        for key in ("enabled", "adult", "safe_search", "lockdown"):
            if wf.get(key) is not None:
                if not isinstance(wf[key], bool):
                    raise HTTPException(status_code=422, detail=f"web_filter.{key} must be true or false")
                clean[key] = wf[key]
        # P4: Web filter mode for Windows Guard (off/report/enforce)
        if wf.get("mode") is not None:
            mode = wf["mode"]
            if not isinstance(mode, str) or mode not in ("off", "report", "enforce"):
                raise HTTPException(status_code=422, detail="web_filter.mode must be off, report, or enforce")
            clean["mode"] = mode
        for key in ("block", "allow"):
            if wf.get(key) is not None:
                domains = wf[key]
                if not isinstance(domains, list) or any(not isinstance(d, str) or not _DOMAIN.match(d.strip().lower()) for d in domains):
                    raise HTTPException(status_code=422, detail=f"web_filter.{key} must be domain names")
                clean[key] = list(dict.fromkeys(d.strip().lower().rstrip(".") for d in domains))[:500]
        if wf.get("categories") is not None:
            cats = wf["categories"]
            if not isinstance(cats, list) or any(c not in WEB_FILTER_CATEGORIES for c in cats):
                raise HTTPException(
                    status_code=422,
                    detail=f"web_filter.categories must be among {', '.join(WEB_FILTER_CATEGORIES)}",
                )
            clean["categories"] = list(dict.fromkeys(cats))
        # Sites a parent allowed for a while ("ask a parent"): {domain: ISO end}.
        # Ones that already ran out are dropped here, so the list stays short.
        if wf.get("allow_until") is not None:
            until = wf["allow_until"]
            if not isinstance(until, dict) or any(
                not isinstance(d, str) or not _DOMAIN.match(d.strip().lower()) or not isinstance(v, str) for d, v in until.items()
            ):
                raise HTTPException(status_code=422, detail="web_filter.allow_until must map domain names to ISO times")
            now = datetime.now(UTC)
            kept: dict = {}
            for d, v in until.items():
                try:
                    ends = datetime.fromisoformat(v)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail="web_filter.allow_until must map domain names to ISO times") from exc
                if (ends if ends.tzinfo else ends.replace(tzinfo=UTC)) > now:
                    kept[d.strip().lower().rstrip(".")] = v
            clean["allow_until"] = kept
        out["web_filter"] = clean
    # Install approvals (step 5): on unless a parent switches them off.
    if body.get("install_approval") is not None:
        if not isinstance(body["install_approval"], bool):
            raise HTTPException(status_code=422, detail="install_approval must be true or false")
        out["install_approval"] = body["install_approval"]
    # Permissions a new grant of which waits for a parent (camera, location, ...).
    if body.get("permission_gating") is not None:
        groups = body["permission_gating"]
        if not isinstance(groups, list) or any(g not in PERMISSION_GROUPS for g in groups):
            raise HTTPException(status_code=422, detail=f"permission_gating must be among {', '.join(PERMISSION_GROUPS)}")
        out["permission_gating"] = list(dict.fromkeys(groups))
    # Content monitoring (step 6): what pages a parent at once.
    if body.get("monitoring") is not None:
        if body["monitoring"] not in concern_levels.NOTIFY_LEVELS:
            raise HTTPException(
                status_code=422, detail=f"monitoring must be one of {', '.join(concern_levels.NOTIFY_LEVELS)}"
            )
        out["monitoring"] = body["monitoring"]
    # Photo & video safety scanning for children (step 7)
    if body.get("photo_scan") is not None:
        if not isinstance(body["photo_scan"], bool):
            raise HTTPException(status_code=422, detail="photo_scan must be true or false")
        out["photo_scan"] = body["photo_scan"]
    # Video call checks and the Video calls block (services/common/video_calls.py).
    if body.get("video_calls") is not None:
        try:
            out["video_calls"] = video_calls.clean(body["video_calls"])
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    # Geofence presence alerts per child (step 7): {zone_id: {"arrive": bool, "depart": bool}}
    if body.get("geofence_alerts") is not None:
        ga = body["geofence_alerts"]
        if not isinstance(ga, dict):
            raise HTTPException(status_code=422, detail="geofence_alerts must be an object")
        clean_ga: dict = {}
        for zid, cfg in ga.items():
            # A Home Assistant zone or a Wander saved place (geo's ``place.<id>``).
            if not isinstance(zid, str) or not re.fullmatch(r"zone\.[a-z0-9_]+|place\.[0-9a-f]{32}", zid.strip()):
                raise HTTPException(status_code=422, detail="geofence_alerts keys must be zone or place ids (e.g. zone.home)")
            if not isinstance(cfg, dict):
                raise HTTPException(status_code=422, detail="geofence_alerts values must be objects")
            clean_ga[zid.strip()] = {
                "arrive": bool(cfg.get("arrive", False)),
                "depart": bool(cfg.get("depart", False)),
            }
        out["geofence_alerts"] = clean_ga
    # Notice categories a minor may switch off for themselves (a parent
    # allow-list; the safety notices are never allowed).
    if body.get("notification_toggle_allowed") is not None:
        raw = body["notification_toggle_allowed"]
        if not isinstance(raw, list):
            raise HTTPException(status_code=422, detail="notification_toggle_allowed must be a list of notice category ids")
        allowed: list[str] = []
        for item in raw:
            if not isinstance(item, str):
                raise HTTPException(status_code=422, detail="notification_toggle_allowed must be notice category ids")
            c = item.strip()
            if c not in push.CATEGORIES:
                raise HTTPException(status_code=422, detail=f"Unknown notification category: {c}")
            if c in push.MINOR_NEVER_TOGGLE or c in push.ADMIN_ONLY:
                raise HTTPException(status_code=422, detail=f"{c} cannot be switched off by a minor")
            if c not in allowed:
                allowed.append(c)
        out["notification_toggle_allowed"] = allowed[:32]
    # Notice categories a parent has disabled (switched off) for a minor
    # (safety notices are never allowed to be disabled).
    if body.get("notification_disabled") is not None:
        raw_dis = body["notification_disabled"]
        if not isinstance(raw_dis, list):
            raise HTTPException(status_code=422, detail="notification_disabled must be a list of notice category ids")
        disabled: list[str] = []
        for item in raw_dis:
            if not isinstance(item, str):
                raise HTTPException(status_code=422, detail="notification_disabled must be notice category ids")
            c = item.strip()
            if c not in push.CATEGORIES:
                raise HTTPException(status_code=422, detail=f"Unknown notification category: {c}")
            if c in push.MINOR_NEVER_TOGGLE or c in push.ADMIN_ONLY:
                raise HTTPException(status_code=422, detail=f"{c} cannot be disabled for a minor")
            if c not in disabled:
                disabled.append(c)
        out["notification_disabled"] = disabled[:32]
    # Batch (8): OS-update policy, Wi-Fi networks, CA certs, and VPN lockdown
    if body.get("os_update_policy") is not None:
        oup = body["os_update_policy"]
        if not isinstance(oup, dict):
            raise HTTPException(status_code=422, detail="os_update_policy must be an object")
        clean_oup: dict = {}
        if oup.get("policy") is not None:
            if oup["policy"] not in ("default", "automatic", "windowed", "postpone"):
                raise HTTPException(status_code=422, detail="os_update_policy.policy must be default, automatic, windowed or postpone")
            clean_oup["policy"] = oup["policy"]
        for key in ("window_start_min", "window_end_min"):
            if oup.get(key) is not None:
                val = oup[key]
                if not isinstance(val, int) or isinstance(val, bool) or not 0 <= val <= 1440:
                    raise HTTPException(status_code=422, detail=f"os_update_policy.{key} must be whole minutes from 0 to 1440")
                clean_oup[key] = val
        out["os_update_policy"] = clean_oup
    if body.get("wifi_networks") is not None:
        raw_wifi = body["wifi_networks"]
        if not isinstance(raw_wifi, list):
            raise HTTPException(status_code=422, detail="wifi_networks must be a list")
        clean_wifi: list[dict] = []
        for item in raw_wifi:
            if not isinstance(item, dict) or not isinstance(item.get("ssid"), str) or not item["ssid"].strip():
                raise HTTPException(status_code=422, detail="wifi_networks items must have a non-empty ssid")
            clean_wifi.append({
                "ssid": item["ssid"].strip()[:32],
                "password": str(item.get("password") or ""),
                "hidden": bool(item.get("hidden", False)),
                "security": item.get("security") if item.get("security") in ("open", "wpa2", "wpa3", "wep") else "wpa2",
            })
        out["wifi_networks"] = clean_wifi[:20]
    if body.get("ca_certs") is not None:
        raw_certs = body["ca_certs"]
        if not isinstance(raw_certs, list):
            raise HTTPException(status_code=422, detail="ca_certs must be a list")
        clean_certs: list[dict] = []
        for item in raw_certs:
            if not isinstance(item, dict) or not isinstance(item.get("alias"), str) or not isinstance(item.get("cert_pem"), str):
                raise HTTPException(status_code=422, detail="ca_certs items must have alias and cert_pem")
            alias = item["alias"].strip()[:64]
            pem = item["cert_pem"].strip()
            if not alias or not pem:
                raise HTTPException(status_code=422, detail="ca_certs alias and cert_pem cannot be empty")
            clean_certs.append({
                "alias": alias,
                "cert_pem": pem,
                "enabled": bool(item.get("enabled", True)),
            })
        out["ca_certs"] = clean_certs[:20]
    if body.get("vpn_lockdown") is not None:
        if not isinstance(body["vpn_lockdown"], bool):
            raise HTTPException(status_code=422, detail="vpn_lockdown must be true or false")
        out["vpn_lockdown"] = body["vpn_lockdown"]
    # Voice feature gates for a child's assigned satellite (Phase 11: kids voice controls).
    # Allows parents to disable voice features entirely, or allow/block specific features.
    # Features: "commands" (voice commands), "drop_in" (drop-in calls), "announcements",
    # "music" (music playback), "home_control" (home assistant device control).
    if "voice_features" in body:
        vf = body["voice_features"]
        # Explicit null clears the voice_features gate (reset to household default)
        if vf is None:
            out["voice_features"] = None
        else:
            if not isinstance(vf, dict):
                raise HTTPException(status_code=422, detail="voice_features must be an object")
            clean_vf: dict = {}
            allowed_features = {"commands", "drop_in", "announcements", "music", "home_control"}
            if vf.get("enabled") is not None:
                if not isinstance(vf["enabled"], bool):
                    raise HTTPException(status_code=422, detail="voice_features.enabled must be true or false")
                clean_vf["enabled"] = vf["enabled"]
            for key in ("allowed", "blocked"):
                if vf.get(key) is not None:
                    features = vf[key]
                    if not isinstance(features, list) or any(
                        not isinstance(f, str) or f not in allowed_features for f in features
                    ):
                        raise HTTPException(
                            status_code=422,
                            detail=f"voice_features.{key} must be among {', '.join(sorted(allowed_features))}",
                        )
                    clean_vf[key] = list(dict.fromkeys(features))
            # Reject overlap between allowed and blocked
            if "allowed" in clean_vf and "blocked" in clean_vf:
                overlap = set(clean_vf["allowed"]) & set(clean_vf["blocked"])
                if overlap:
                    raise HTTPException(
                        status_code=422,
                        detail=f"voice_features.allowed and .blocked must not overlap: {', '.join(sorted(overlap))}",
                    )
            out["voice_features"] = clean_vf
    return out


def _parents_of(session: Session, subject: User) -> list[str]:
    """Who hears a child's request: the people the rule lets manage them."""
    return [u.username for u in session.exec(select(User)).all() if _may_manage_screen_time(u, subject)]


def _parent_contacts(session: Session, subject: User) -> list[dict[str, str]]:
    """Who a locked child may still call: the father, and the mother the
    child belongs to, each with their own number (E.164, "" when they saved
    none). Not an admin who is not a parent: "call home" means a parent.
    Only a minor's phone locks, so anyone else has none."""
    if (subject.family_role or "other") not in roles.MINOR_FAMILY_ROLES:
        return []
    parents = sorted(
        (u for u in session.exec(select(User)).all()
         if u.family_role in ("father", "mother") and _may_manage_screen_time(u, subject)),
        key=lambda u: (u.family_role != "father", u.username),
    )
    return parent_contacts([{"name": u.display_name or u.username, "phone": u.phone_number} for u in parents])


def _device_kinds(session: Session, username: str) -> list[str]:
    """The kinds of a member's phones and tablets that are not revoked, sorted
    (["tablet"], ["phone", "tablet"], or [] for none), so text names them right."""
    rows = session.exec(
        select(Device.kind).where(
            Device.owner_username == username.strip().lower(),
            Device.kind.in_(MOBILE_DEVICE_KINDS),
            Device.revoked == False,  # noqa: E712
        )
    ).all()
    return device_noun.mobile_kinds(rows)


def _device_word(session: Session, username: str, device_key: str = "") -> str:
    """What to call the member's device: the one that sent the event when it
    is known, else from every phone and tablet they have ("device" for none)."""
    if device_key:
        row = session.exec(select(Device).where(Device.device_key == device_key)).first()
        if row is not None and row.kind in MOBILE_DEVICE_KINDS:
            return row.kind
        if row is not None and row.kind == "windows-pc":
            # The family PC (agent/jarvis-guard): not the member's phone.
            return "PC"
    return device_noun.noun(_device_kinds(session, username))


@app.get("/api/screen-time/{username}/rules")
def get_screen_rules(
    username: str,
    day: str = "",
    device_key: str = "",
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """A member's rules: theirs to read, their parents' to read and change,
    and readable (not changeable) by the other parent for the father and the
    mother, whose collected data they share.

    A Windows agent holding a device-scoped key resolves as the member the
    device is assigned to.

    The member's own registered device (a phone naming its ``device_key``,
    or a PC with its own agent key) also gets the parents' offline-code
    verifiers (``offline_codes``, never a code), so a parent's offline code
    works on it without an unlock request first. Nobody else gets them."""
    subject = _screen_subject(session, username)
    if caller.username != subject.username and not may_view_raw_data(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can see this")
    own_device = _own_device_asking(session, caller, subject, authorization, device_key)
    if own_device is not None:
        _note_device_seen(session, subject, own_device)
    theme_row = session.get(UserThemeSetting, subject.username)
    try:
        theme_data = json.loads(theme_row.data) if theme_row and theme_row.data else {}
    except (ValueError, TypeError):
        theme_data = {}
    return {
        "username": subject.username,
        "rules": _screen_rules(session, subject.username),
        "bonus_min": _granted_minutes(session, subject.username, day) if day else 0,
        "granted_until": _granted_until(session, subject.username, day) if day else None,
        # A grown member manages their own rules; a minor's are their parents'.
        "can_manage": _may_edit_screen_time(caller, subject),
        # Whether the caller sees the technical side (the page's Devices section).
        "technical": may_view_technical_data(caller, subject),
        # Whether the caller may see calls, texts and message notifications
        # (the parents only; the Calls & messages tab shows for them).
        "comms": may_view_comms(caller, subject),
        # A minor's phone keeps Jarvis protected (no uninstall, no switching
        # the guard off) whether or not any time rules are set.
        "protected": (subject.family_role or "other") in roles.MINOR_FAMILY_ROLES,
        # The subject's selected Jarvis site theme so the lock screen matches it.
        "theme_id": (theme_data.get("theme_id") or "clean-athletic"),
        # The parents' answers on new apps and permissions, for the phone's guard.
        "approvals": _guard_approvals(session, subject.username),
        # What the member carries, so the page says "tablet" for a tablet.
        "device_kinds": _device_kinds(session, subject.username),
        # The parts of Jarvis a parent can leave open while the phone is locked.
        "locked_section_choices": locked_section_choices(),
        # Who a locked phone may still call (emergency numbers always go
        # through): the parents, with their own numbers.
        "parent_contacts": _parent_contacts(session, subject),
        # The parents' offline-code verifiers, for the member's own device only.
        **({"offline_codes": _offline_verifiers(session, _parents_of(session, subject))} if own_device else {}),
        # A minor's Nearby & offline parts, set by their parents: the phone's
        # guard applies them on its next status read, with no app open.
        **({"nearby": nearby_settings.stored(session, subject.username)} if nearby_settings.is_minor(subject) else {}),
    }


def _find_member_by_name_or_username(session: Session, raw: str) -> User | None:
    needle = (raw or "").strip().lower()
    if not needle:
        return None
    exact = session.exec(select(User).where(User.username == needle)).first()
    if exact is not None:
        return exact
    for user in session.exec(select(User)).all():
        disp = (user.display_name or "").strip().lower()
        if household_account.is_household(user):
            continue
        if disp == needle or (disp and disp.split()[0] == needle):
            return user
    return None


@app.get("/api/internal/screen-time/readonly")
def internal_screen_time_readonly(
    requester: str = Query(...),
    subject: str = Query(""),
    day: str = Query(""),
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Strictly read-only Guardian schedule/rules lookup for Jarvis chat/Family bot.

    Enforces a strict privacy boundary: a non-admin may ONLY read their own
    Guardian rules/status; only an admin (``caller.is_admin``) may query
    another member's. Never returns offline unlock codes, comms, or sensitive
    device credentials.
    """
    caller = _find_member_by_name_or_username(session, requester)
    if caller is None:
        raise HTTPException(status_code=404, detail="Unknown requester")
    target = _find_member_by_name_or_username(session, subject or caller.username)
    if target is None:
        raise HTTPException(status_code=404, detail="No such member")
    if caller.username != target.username and not bool(caller.is_admin):
        raise HTTPException(status_code=403, detail="Only an admin can view another member's Guardian settings")
    return {
        "username": target.username,
        "display_name": target.display_name or target.username,
        "rules": _screen_rules(session, target.username),
        "bonus_min": _granted_minutes(session, target.username, day) if day else 0,
        "granted_until": _granted_until(session, target.username, day) if day else None,
        "protected": (target.family_role or "other") in roles.MINOR_FAMILY_ROLES,
        "device_kinds": _device_kinds(session, target.username),
    }


def _own_device_asking(
    session: Session, caller: User, subject: User, authorization: str | None, device_key: str
) -> Device | None:
    """The subject's own registered, not revoked device making this call, or
    None: a PC by its own agent key, a phone by the subject's own key plus its
    ``device_key``. A parent reading the child's rules never matches, even
    naming the child's device key."""
    if caller.username != subject.username:
        return None
    agent = _device_for_agent_key(session, authorization)
    if agent is not None:
        return agent if (agent.owner_username or "").lower() == subject.username else None
    key = (device_key or "").strip()
    if not key:
        return None
    device = session.exec(select(Device).where(Device.device_key == key)).first()
    if device is None or device.revoked or (device.owner_username or "").lower() != subject.username:
        return None
    return device


def _note_device_seen(session: Session, subject: User, device: Device) -> None:
    """Remember that a device asked for its status today, once.

    It is the proof the metrics rollup needs to tell a genuine zero-use day
    (the phone reported 0 minutes) from a day where usage never arrived (the
    phone was still polling but its Usage Access, or its upload, was broken).
    """
    now = datetime.now(UTC)
    try:
        day = now.astimezone(household_tz.zoneinfo()).date().isoformat()
    except Exception:
        day = now.date().isoformat()
    client_id = f"status:{day}"
    existing = session.exec(
        select(DeviceEvent).where(
            DeviceEvent.device_key == device.device_key,
            DeviceEvent.event == "device_seen",
            DeviceEvent.client_id == client_id,
        )
    ).first()
    if existing is not None:
        return
    session.add(DeviceEvent(
        device_key=device.device_key, username=subject.username, event="device_seen",
        extra=json.dumps({"day": day}), client_id=client_id,
    ))
    session.commit()


@app.put("/api/screen-time/{username}/rules")
def put_screen_rules(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    subject = _screen_subject(session, username)
    if not _may_edit_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can set a minor's screen time")
    rules = _clean_screen_rules(body or {})
    current = _screen_rules(session, subject.username)
    # A pause, a temporary app unblock and each parent's own notification
    # level survive a rules edit (the last is set per parent, below).
    for key in ("paused", "paused_until", "paused_at", "app_allow_until", "notify_levels", "app_policy"):
        if key in current and key not in rules:
            rules[key] = current[key]
    _apply_app_changes(current, rules)
    _save_screen_rules(session, subject.username, rules, caller.username)
    session.commit()
    return {"username": subject.username, "rules": rules}


@app.put("/api/screen-time/{username}/notify-level")
def put_notify_level(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """How serious a concern on this child's device must be before the
    calling parent is notified: ``{"level": "all"|"high"|"severe"|"off"}``,
    or ``{"level": null}`` to follow the child's default. Each parent sets
    their own; self-harm and exploitation always notify."""
    subject = _screen_subject(session, username)
    if caller.username not in _parents_of(session, subject):
        raise HTTPException(status_code=403, detail="Only this child's parents are notified about them")
    level = (body or {}).get("level")
    if level is not None and level not in concern_levels.NOTIFY_LEVELS:
        raise HTTPException(status_code=422, detail=f"level must be one of {', '.join(concern_levels.NOTIFY_LEVELS)}")
    rules = _screen_rules(session, subject.username)
    levels = dict(rules.get("notify_levels") or {})
    if level is None:
        levels.pop(caller.username, None)
    else:
        levels[caller.username] = level
    rules["notify_levels"] = levels
    _save_screen_rules(session, subject.username, rules, caller.username)
    session.commit()
    return {
        "username": subject.username,
        "level": levels.get(caller.username),
        "effective": levels.get(caller.username) or rules.get("monitoring") or concern_levels.DEFAULT_NOTIFY_LEVEL,
    }


# --- app vetting: the age rule and the parents' choices per app -------------
# (services/common/app_vetting.py; telemetry looks the apps up, the gateway
# puts the Apps card together). A child's parents and admins only, the same
# rule as their screen time: the child never reads or changes it.


def _app_subject(session: Session, username: str, caller: User) -> User:
    subject = _screen_subject(session, username)
    if not _may_manage_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only this child's parents can see or change their apps")
    return subject


def _can_uninstall(session: Session, username: str) -> bool:
    """Whether any of the child's devices last reported Jarvis as its device
    owner: only then does a removal queued in ``uninstall_apps`` happen."""
    devices = session.exec(select(Device).where(Device.owner_username == username, Device.revoked == False)).all()  # noqa: E712
    for device in devices:
        try:
            caps = json.loads(device.capabilities or "{}")
        except (TypeError, ValueError):
            continue
        guard = caps.get("guard") if isinstance(caps, dict) else None
        if isinstance(guard, dict) and guard.get("deviceOwner") is True:
            return True
    return False


def _app_policy_read(session: Session, subject: User, caller: User) -> dict:
    rules = _screen_rules(session, subject.username)
    policy = app_vetting.effective_policy(rules.get("app_policy"), subject.birth_date, date.today())
    levels = rules.get("notify_levels") or {}
    return {
        "username": subject.username,
        "display_name": subject.display_name or subject.username,
        **policy,
        "ratings": list(app_vetting.RATINGS),
        "blocked_apps": rules.get("blocked_apps") or [],
        "uninstall_apps": rules.get("uninstall_apps") or [],
        "can_uninstall": _can_uninstall(session, subject.username),
        # The caller's own notify level decides what is put first for them.
        "notify_level": levels.get(caller.username) or rules.get("monitoring") or concern_levels.DEFAULT_NOTIFY_LEVEL,
    }


def _allow_app(rules: dict, package: str) -> None:
    """A parent said yes to an app, wherever they said it: it opens on every
    device and is not raised with them again. One answer in one place, or an
    app approved on the request stays on the list of apps to look at, and one
    allowed on the list stays closed on the child's device. "Always flag" stays:
    that parent asked to go on hearing about it."""
    policy = app_vetting.clean_policy(rules.get("app_policy"))
    if policy["apps"].get(package) != "flag":
        policy["apps"][package] = "allow"
    rules["app_policy"] = policy
    for key in ("blocked_apps", "uninstall_apps"):
        if package in (rules.get(key) or []):
            rules[key] = [p for p in rules[key] if p != package]


def _refuse_app(rules: dict, package: str) -> None:
    """A parent said no to an app: no earlier yes stands, whether it was "always
    allow", a place on the always-allowed list or an unblock for a while."""
    policy = app_vetting.clean_policy(rules.get("app_policy"))
    if policy["apps"].get(package) == "allow":
        policy["apps"].pop(package)
        rules["app_policy"] = policy
    if package in (rules.get("always_allowed") or []):
        rules["always_allowed"] = [p for p in rules["always_allowed"] if p != package]
    if package in (rules.get("app_allow_until") or {}):
        rules["app_allow_until"] = {p: until for p, until in rules["app_allow_until"].items() if p != package}


def _answer_open_requests(session: Session, subject: User, caller: User, package: str) -> None:
    """A parent allowed the app somewhere else: a request that still waits has its answer."""
    for asked in session.exec(select(GuardRequest).where(
            GuardRequest.username == subject.username, GuardRequest.kind.in_(("app", "app_unblock")),
            GuardRequest.target == package, GuardRequest.status == "pending")).all():
        asked.status = "approved"
        asked.decided_by = caller.username
        asked.decided_at = datetime.now(UTC).isoformat()
        session.add(asked)


def _closed_apps(rules: dict) -> set[str]:
    return {*(rules.get("blocked_apps") or []), *(rules.get("uninstall_apps") or [])}


def _apply_app_changes(before: dict, rules: dict) -> None:
    """A parent edited the lists of blocked and allowed apps: what they changed
    is their latest word on those apps and replaces every earlier answer."""
    closed, was_closed = _closed_apps(rules), _closed_apps(before)
    opened = set(rules.get("always_allowed") or []) - set(before.get("always_allowed") or [])
    for package in closed - was_closed - opened:
        _refuse_app(rules, package)
    for package in was_closed - closed:
        _allow_app(rules, package)


def _save_app_policy(session: Session, subject: User, policy: dict, by: str) -> None:
    rules = _screen_rules(session, subject.username)
    rules["app_policy"] = {k: v for k, v in policy.items() if k in ("max_rating", "apps", "unused_days", "dismissed", "kept")}
    _save_screen_rules(session, subject.username, rules, by)


@app.get("/api/apps/{username}/policy")
def get_app_policy(username: str, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """The child's age, the rating limit (from the age, or a parent's choice),
    the per-app choices and dismissals, and what removal can do."""
    return _app_policy_read(session, _app_subject(session, username, caller), caller)


@app.put("/api/apps/{username}/policy")
def put_app_policy(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """``{"birth_date": "YYYY-MM-DD"|null, "max_rating": rating|null,
    "unused_days": n}``; any key left out is unchanged, null clears it."""
    subject = _app_subject(session, username, caller)
    body = body or {}
    policy = app_vetting.clean_policy(_screen_rules(session, subject.username).get("app_policy"))
    if "birth_date" in body:
        if body["birth_date"] is None:
            subject.birth_date = None
        else:
            try:
                subject.birth_date = app_vetting.parse_birth_date(body["birth_date"], date.today()).isoformat()
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        session.add(subject)
    if "max_rating" in body:
        if body["max_rating"] is None:
            policy.pop("max_rating", None)
        elif body["max_rating"] in app_vetting.RATINGS:
            policy["max_rating"] = body["max_rating"]
        else:
            raise HTTPException(status_code=422, detail=f"max_rating must be one of {', '.join(app_vetting.RATINGS)}")
    if "unused_days" in body:
        days = body["unused_days"]
        low, high = app_vetting.UNUSED_DAYS_RANGE
        if not isinstance(days, int) or isinstance(days, bool) or not low <= days <= high:
            raise HTTPException(status_code=422, detail=f"unused_days must be whole days from {low} to {high}")
        policy["unused_days"] = days
    _save_app_policy(session, subject, policy, caller.username)
    session.commit()
    session.refresh(subject)
    return _app_policy_read(session, subject, caller)


@app.put("/api/apps/{username}/policy/apps/{package}")
def put_app_override(username: str, package: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A parent's choice for one app: ``{"mode": "allow"}`` (it opens on the
    child's devices, also when it was blocked or waiting, and is not flagged),
    ``{"mode": "flag"}`` (always flag it) or ``{"mode": null}`` (the rules decide)."""
    subject = _app_subject(session, username, caller)
    if not app_vetting.is_package(package):
        raise HTTPException(status_code=422, detail="package must be an app package")
    mode = (body or {}).get("mode")
    if mode is not None and mode not in app_vetting.APP_OVERRIDES:
        raise HTTPException(status_code=422, detail="mode must be allow, flag or null")
    rules = _screen_rules(session, subject.username)
    policy = app_vetting.clean_policy(rules.get("app_policy"))
    if mode is None:
        policy["apps"].pop(package, None)
    else:
        policy["apps"][package] = mode
    rules["app_policy"] = policy
    if mode == "allow":
        _allow_app(rules, package)
        _answer_open_requests(session, subject, caller, package)
    _save_screen_rules(session, subject.username, rules, caller.username)
    session.commit()
    return _app_policy_read(session, subject, caller)


@app.post("/api/apps/{username}/policy/dismiss")
def dismiss_app(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """"Reviewed, keep": ``{"package", "kind": "flag", "fingerprint"}`` keeps a
    flagged app off the top until its verdict changes; ``{"package", "kind":
    "unused"}`` drops a removal suggestion until the app is used again.
    ``"undo": true`` takes either back."""
    subject = _app_subject(session, username, caller)
    body = body or {}
    package, kind = body.get("package"), body.get("kind")
    if not app_vetting.is_package(package):
        raise HTTPException(status_code=422, detail="package must be an app package")
    if kind not in ("flag", "unused"):
        raise HTTPException(status_code=422, detail="kind must be flag or unused")
    policy = app_vetting.clean_policy(_screen_rules(session, subject.username).get("app_policy"))
    bucket = policy["dismissed" if kind == "flag" else "kept"]
    if body.get("undo"):
        bucket.pop(package, None)
    elif kind == "flag":
        fingerprint = body.get("fingerprint")
        if not isinstance(fingerprint, str) or not re.fullmatch(r"[0-9a-f]{16}", fingerprint):
            raise HTTPException(status_code=422, detail="fingerprint must be the verdict being dismissed")
        bucket[package] = fingerprint
    else:
        bucket[package] = datetime.now(UTC).isoformat()
    _save_app_policy(session, subject, policy, caller.username)
    session.commit()
    return _app_policy_read(session, subject, caller)


#: What a parent can do about one app from the Apps card, and the rule list
#: each one edits (the phone's guard enforces both lists already).
APP_ACTIONS = {
    "block": ("blocked_apps", True),
    "unblock": ("blocked_apps", False),
    "remove": ("uninstall_apps", True),
    "cancel_remove": ("uninstall_apps", False),
}


@app.post("/api/apps/{username}/policy/action")
def app_action(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """``{"package", "action": "block"|"unblock"|"remove"|"cancel_remove"}``.
    Block keeps the app from opening on every device; remove uninstalls it,
    which only a device with Jarvis as its device owner can do (refused, 409,
    when none is)."""
    subject = _app_subject(session, username, caller)
    if not _may_edit_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only this child's parents can change their apps")
    body = body or {}
    package, action = body.get("package"), body.get("action")
    if not app_vetting.is_package(package):
        raise HTTPException(status_code=422, detail="package must be an app package")
    if action not in APP_ACTIONS:
        raise HTTPException(status_code=422, detail=f"action must be one of {', '.join(APP_ACTIONS)}")
    if action == "remove" and not _can_uninstall(session, subject.username):
        raise HTTPException(
            status_code=409,
            detail="None of this child's devices has Jarvis as its device owner, so an app cannot be removed "
            "remotely. Block it instead, or remove it on the device.",
        )
    key, add = APP_ACTIONS[action]
    rules = _screen_rules(session, subject.username)
    listed = [p for p in rules.get(key) or [] if p != package]
    rules[key] = [*listed, package] if add else listed
    # The parent's latest word: a block ends an earlier yes, an unblock an earlier no.
    if add:
        _refuse_app(rules, package)
    elif action == "unblock":
        _allow_app(rules, package)
        _answer_open_requests(session, subject, caller, package)
    _save_screen_rules(session, subject.username, rules, caller.username)
    session.commit()
    return _app_policy_read(session, subject, caller)


@app.post("/api/screen-time/{username}/pause")
def pause_screen_time(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Lock the phone now: ``{"until": ISO}`` for a while, ``{}`` until lifted,
    ``{"resume": true}`` to lift it."""
    subject = _screen_subject(session, username)
    if not (_may_edit_screen_time(caller, subject) or _is_household_owner(caller, subject)):
        raise HTTPException(
            status_code=403, detail=f"Only a parent can pause a minor's {_device_word(session, subject.username)}"
        )
    rules = _screen_rules(session, subject.username)
    was_paused = bool(rules.get("paused") or rules.get("paused_until"))
    rules.pop("paused", None)
    rules.pop("paused_until", None)
    rules.pop("paused_at", None)
    resuming = bool((body or {}).get("resume"))
    if resuming and was_paused:
        _record_guardian_unlock(session, subject, caller.username, "pause_lifted")
    if not resuming:
        until = (body or {}).get("until")
        if until:
            try:
                datetime.fromisoformat(str(until))
            except ValueError as exc:
                raise HTTPException(status_code=422, detail="until must be an ISO time") from exc
            rules["paused_until"] = str(until)
        else:
            rules["paused"] = True
        rules["paused_at"] = datetime.now(UTC).isoformat()
    _save_screen_rules(session, subject.username, rules, caller.username)
    session.commit()
    # "device" names it in the gateway's paused notice ("Tablet paused").
    return {"username": subject.username, "rules": rules, "device": _device_word(session, subject.username)}


def _request_read(r: ScreenTimeRequest) -> dict:
    return {
        "id": r.id, "username": r.username, "day": r.day, "minutes": r.minutes, "note": r.note,
        "status": r.status, "granted_minutes": r.granted_minutes, "decided_by": r.decided_by,
        "created_at": r.created_at, "decided_at": r.decided_at,
    }


@app.post("/api/screen-time/requests")
def ask_for_screen_time(body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A member asks for more time today; the answer names who to tell."""
    minutes = (body or {}).get("minutes")
    day = str((body or {}).get("day") or "")
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 5 <= minutes <= 240:
        raise HTTPException(status_code=422, detail="minutes must be 5 to 240")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
        raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD")
    pending = session.exec(
        select(ScreenTimeRequest).where(
            ScreenTimeRequest.username == caller.username,
            ScreenTimeRequest.day == day,
            ScreenTimeRequest.status == "pending",
        )
    ).first()
    if pending is not None:
        raise HTTPException(status_code=409, detail="You already asked; a parent will answer soon")
    request = ScreenTimeRequest(
        username=caller.username, day=day, minutes=minutes, note=str((body or {}).get("note") or "")[:200]
    )
    session.add(request)
    session.commit()
    session.refresh(request)
    return {"request": _request_read(request), "notify": _parents_of(session, caller)}


@app.get("/api/screen-time/requests")
def list_screen_time_requests(status: str = "pending", session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """The caller's own requests and those of the children they manage."""
    rows = session.exec(select(ScreenTimeRequest).where(ScreenTimeRequest.status == status)).all()
    return {"requests": [_request_read(r) for r in _visible_requests(session, caller, rows)]}


#: What a parent may give when answering a request for more time (the same
#: range a child may ask for; the parent can give less or more than asked).
GRANT_MIN_MINUTES = 5
GRANT_MAX_MINUTES = 240


@app.post("/api/screen-time/requests/{request_id}")
def decide_screen_time_request(request_id: int, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A parent grants or declines a request. ``minutes`` (optional, 5 to 240)
    is what they give: fewer than asked (asked 60, give 30) or more; without
    it the asked amount is given."""
    request = session.get(ScreenTimeRequest, request_id)
    if request is None:
        raise HTTPException(status_code=404, detail="No such request")
    subject = _screen_subject(session, request.username)
    if not _may_manage_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can answer")
    if request.status != "pending":
        raise HTTPException(status_code=409, detail="Already answered")
    grant = bool((body or {}).get("grant"))
    minutes = (body or {}).get("minutes", request.minutes)
    if grant and (not isinstance(minutes, int) or isinstance(minutes, bool)
                  or not GRANT_MIN_MINUTES <= minutes <= GRANT_MAX_MINUTES):
        raise HTTPException(status_code=422,
                            detail=f"minutes must be a whole number from {GRANT_MIN_MINUTES} to {GRANT_MAX_MINUTES}")
    request.status = "granted" if grant else "declined"
    request.granted_minutes = minutes if grant else 0
    request.decided_by = caller.username
    request.decided_at = datetime.now(UTC).isoformat()
    session.add(request)
    if grant:
        _record_guardian_unlock(
            session, subject, caller.username, "time_request", minutes=minutes, at=request.decided_at,
            requested_minutes=request.minutes, requested_at=request.created_at,
        )
    session.commit()
    return {"request": _request_read(request), "notify": [request.username]}


@app.post("/api/screen-time/{username}/bonus")
def give_screen_time_bonus(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A parent adds minutes to today without being asked (bonus time); a
    grown member may add their own."""
    subject = _screen_subject(session, username)
    if not _may_edit_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can add a minor's time")
    minutes = (body or {}).get("minutes")
    day = str((body or {}).get("day") or "")
    if not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 240:
        raise HTTPException(status_code=422, detail="minutes must be 1 to 240")
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", day):
        raise HTTPException(status_code=422, detail="day must be YYYY-MM-DD")
    now = datetime.now(UTC).isoformat()
    bonus = ScreenTimeRequest(
        username=subject.username, day=day, minutes=minutes, note="Bonus time from a parent",
        status="granted", granted_minutes=minutes, decided_by=caller.username, decided_at=now,
    )
    session.add(bonus)
    if caller.username != subject.username:
        _record_guardian_unlock(
            session, subject, caller.username, "bonus", minutes=minutes, at=now
        )
    session.commit()
    session.refresh(bonus)
    return {"request": _request_read(bonus), "notify": [subject.username]}


# --- earned time: a parent says a ticked-off chore was done right ---------------


def _chore_check_read(c: ChoreCheck) -> dict:
    return {
        "id": c.id, "username": c.username, "day": c.day, "chore_id": c.chore_id, "title": c.title,
        "status": c.status, "decided_by": c.decided_by, "created_at": c.created_at, "decided_at": c.decided_at,
    }


def _bonus_by_day(session: Session, username: str, since: str) -> dict[str, int]:
    rows = session.exec(
        select(ScreenTimeRequest).where(
            ScreenTimeRequest.username == username,
            ScreenTimeRequest.day >= since,
            ScreenTimeRequest.status == "granted",
        )
    ).all()
    out: dict[str, int] = {}
    for r in rows:
        out[r.day] = out.get(r.day, 0) + (r.granted_minutes or 0)
    return out


@app.post("/api/internal/chore-checks/{username}/sync")
def internal_sync_chore_checks(username: str, body: dict, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: line up today's ticked-off chores with the checks waiting on a parent.

    ``done`` is today's ticked-off chores ([{id, title}]), or null when the
    chore chart could not be read (then nothing changes). A chore newly ticked
    off, or ticked off again after "not done right", waits for a parent; one
    unticked before a parent looked stops waiting. Answers with the week's
    checks (from ``week_start``), the new ones and who to tell, and the time
    parents gave each day of the week (for carrying earned time over).
    """
    subject = session.exec(select(User).where(User.username == username.strip().lower())).first()
    day = str((body or {}).get("day") or "")
    week_start = str((body or {}).get("week_start") or day)
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", day) or not re.match(r"^\d{4}-\d{2}-\d{2}$", week_start):
        raise HTTPException(status_code=422, detail="day and week_start must be YYYY-MM-DD")
    if subject is None:
        return {"checks": [], "new": [], "parents": [], "bonus_by_day": {}}
    done = (body or {}).get("done")
    new: list[ChoreCheck] = []
    if isinstance(done, list):
        today = session.exec(
            select(ChoreCheck).where(ChoreCheck.username == subject.username, ChoreCheck.day == day)
        ).all()
        latest: dict[str, ChoreCheck] = {}
        for c in sorted(today, key=lambda c: c.id or 0):
            latest[c.chore_id] = c
        ticked = {}
        for item in done:
            if isinstance(item, dict) and str(item.get("id") or "").strip():
                ticked[str(item["id"]).strip()[:120]] = str(item.get("title") or "")[:200]
        for chore_id, title in ticked.items():
            have = latest.get(chore_id)
            if have is None or have.status == "declined":
                check = ChoreCheck(username=subject.username, day=day, chore_id=chore_id, title=title)
                session.add(check)
                new.append(check)
        for chore_id, have in latest.items():
            if chore_id not in ticked and have.status == "pending":
                session.delete(have)
        session.commit()
        for check in new:
            session.refresh(check)
    week = session.exec(
        select(ChoreCheck).where(ChoreCheck.username == subject.username, ChoreCheck.day >= week_start)
    ).all()
    week.sort(key=lambda c: (c.day, c.id or 0))
    return {
        "checks": [_chore_check_read(c) for c in week],
        "new": [_chore_check_read(c) for c in new],
        "parents": _parents_of(session, subject) if new else [],
        "bonus_by_day": _bonus_by_day(session, subject.username, week_start),
    }


@app.get("/api/screen-time/chore-checks")
def list_chore_checks(status: str = "pending", session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Ticked-off chores waiting on a parent: the caller's own and those of the
    children they manage, newest first."""
    rows = session.exec(select(ChoreCheck).where(ChoreCheck.status == status)).all()
    return {"checks": [_chore_check_read(c) for c in _visible_requests(session, caller, rows)]}


def _decide_chore_check(session: Session, check_id: int, caller: User, approve: object) -> dict:
    """A parent's answer on a ticked-off chore; the app and the assistant both come here."""
    check = session.get(ChoreCheck, check_id)
    if check is None:
        raise HTTPException(status_code=404, detail="No such chore")
    subject = _screen_subject(session, check.username)
    if not _may_manage_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can answer")
    if check.status != "pending":
        raise HTTPException(status_code=409, detail="Already answered")
    if not isinstance(approve, bool):
        raise HTTPException(status_code=422, detail="approve must be true or false")
    check.status = "approved" if approve else "declined"
    check.decided_by = caller.username
    check.decided_at = datetime.now(UTC).isoformat()
    session.add(check)
    session.commit()
    session.refresh(check)
    # Every chore of that day approved so far, oldest first: the child gets one
    # notice that grows ("3 chores approved") instead of one per chore.
    approved_today = [
        c.title for c in sorted(
            session.exec(select(ChoreCheck).where(
                ChoreCheck.username == check.username, ChoreCheck.day == check.day,
                ChoreCheck.status == "approved")).all(),
            key=lambda c: c.decided_at or "")
    ] if approve else []
    return {
        "check": _chore_check_read(check), "notify": [check.username], "untick": not approve,
        "approved_today": approved_today,
        "display_name": subject.display_name or subject.username,
        "parents": _parents_of(session, subject),
    }


@app.post("/api/screen-time/chore-checks/{check_id}")
def decide_chore_check(check_id: int, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A parent says a chore was done right (it earns its minutes) or not (it
    goes back on the list: the gateway unticks it on Skylight)."""
    return _decide_chore_check(session, check_id, caller, (body or {}).get("approve"))


def _internal_viewer(session: Session, username: str) -> User:
    viewer = session.exec(select(User).where(User.username == (username or "").strip().lower())).first()
    if viewer is None:
        raise HTTPException(status_code=404, detail="No such member")
    return viewer


@app.get("/api/internal/chore-checks")
def internal_list_chore_checks(viewer: str, status: str = "pending", session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal (the assistant): the checks ``viewer`` may answer or see, with
    each child's display name so a spoken first name finds them."""
    caller = _internal_viewer(session, viewer)
    rows = session.exec(select(ChoreCheck).where(ChoreCheck.status == status)).all()
    names = {u.username: (u.display_name or u.username) for u in session.exec(select(User)).all()}
    return {"checks": [
        {**_chore_check_read(c), "display_name": names.get(c.username, c.username)}
        for c in _visible_requests(session, caller, rows)
    ]}


@app.post("/api/internal/chore-checks/{check_id}/decide")
def internal_decide_chore_check(check_id: int, body: dict, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal (the assistant): ``by`` answers, under the same rule as the app."""
    caller = _internal_viewer(session, str((body or {}).get("by") or ""))
    return _decide_chore_check(session, check_id, caller, (body or {}).get("approve"))


# --- asking a parent first: new apps, permissions, blocked sites (Phase 11 step 5) ---

GUARD_REQUEST_KINDS = ("app", "app_unblock", "permission", "site")


def _guard_request_meta(r: GuardRequest) -> dict:
    """The app profile the phone sent, or {} when there was none (or it is unreadable)."""
    if not r.meta:
        return {}
    try:
        value = json.loads(r.meta)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _guard_request_read(r: GuardRequest) -> dict:
    return {
        "id": r.id, "username": r.username, "kind": r.kind, "target": r.target, "label": r.label,
        "note": r.note, "meta": _guard_request_meta(r), "status": r.status, "until": r.until,
        "decided_by": r.decided_by, "created_at": r.created_at, "decided_at": r.decided_at,
    }


def _guard_approvals(session: Session, username: str) -> dict:
    """The latest answer per app and per app permission: {"apps": {pkg: status},
    "permissions": {"pkg|group": status}}. Pending counts as an answer too, so
    the phone knows it already asked."""
    rows = session.exec(
        select(GuardRequest).where(GuardRequest.username == username, GuardRequest.kind.in_(("app", "permission")))
    ).all()
    out: dict = {"apps": {}, "permissions": {}}
    for r in sorted(rows, key=lambda r: (r.created_at, r.id or 0)):
        out["apps" if r.kind == "app" else "permissions"][r.target] = r.status
    # "Always allow" on the Apps card is a yes as well, also for an app nobody asked about.
    policy = app_vetting.clean_policy(_screen_rules(session, username).get("app_policy"))
    out["apps"].update({pkg: "approved" for pkg, mode in policy["apps"].items() if mode == "allow"})
    return out


def _clean_guard_target(kind: str, target: str) -> str:
    target = target.strip()
    if kind in ("app", "app_unblock"):
        if not _PACKAGE.match(target):
            raise HTTPException(status_code=422, detail="target must be an app package")
        return target
    if kind == "permission":
        pkg, _, group = target.partition("|")
        if not _PACKAGE.match(pkg) or group not in PERMISSION_GROUPS:
            raise HTTPException(status_code=422, detail="target must be package|permission group")
        return f"{pkg}|{group}"
    domain = target.lower().rstrip(".")
    domain = domain[4:] if domain.startswith("www.") else domain
    if not _DOMAIN.match(domain):
        raise HTTPException(status_code=422, detail="target must be a domain name")
    return domain


#: The version fields a phone sends with an app request; bounded, never trusted raw.
_GUARD_PROFILE_VERSION_CHARS = 40


def _clean_guard_profile(kind: str, raw: object, target: str) -> dict:
    """The app profile on a request, cleaned by the same rules as an inventory row.

    A phone sends what its package manager knows about the app it just installed
    (version, installer, size, what it can reach, who signed it) so the parent is
    deciding about the app, not its package name. Anything unrecognised is
    dropped: the scan and the age rating are computed from these fields, so a
    made-up one must not reach them.
    """
    if kind not in ("app", "app_unblock") or not isinstance(raw, dict):
        return {}
    cleaned = app_vetting.clean_inventory_app({**raw, "package": target})
    if not cleaned:
        return {}
    version_name = raw.get("version_name")
    version_code = raw.get("version_code")
    cleaned["version_name"] = str(version_name)[:_GUARD_PROFILE_VERSION_CHARS] if version_name else None
    cleaned["version_code"] = (int(version_code) if isinstance(version_code, int) and not isinstance(version_code, bool)
                              and 0 <= version_code < 10 ** 12 else None)
    return cleaned


@app.post("/api/guard/requests")
def ask_a_parent(body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A child asks a parent first: ``{"kind": "app"|"app_unblock"|"permission"|"site", "target", "label"?, "note"?}``.

    The phone asks again after a restart, so a request already waiting is
    returned as it is (``notify`` empty: the parents heard the first time), and
    an app or permission a parent already answered is not asked again.
    """
    kind = str((body or {}).get("kind") or "")
    if kind not in GUARD_REQUEST_KINDS:
        raise HTTPException(status_code=422, detail="kind must be app, app_unblock, permission or site")
    target = _clean_guard_target(kind, str((body or {}).get("target") or ""))
    parents = _parents_of(session, caller)
    if not parents:
        raise HTTPException(status_code=409, detail="There is no parent to ask")
    existing = session.exec(
        select(GuardRequest).where(
            GuardRequest.username == caller.username, GuardRequest.kind == kind, GuardRequest.target == target
        )
    ).all()
    profile = _clean_guard_profile(kind, (body or {}).get("profile"), target)
    latest = max(existing, key=lambda r: (r.created_at, r.id or 0)) if existing else None
    if latest is not None and (latest.status == "pending" or kind not in ("site", "app_unblock")):
        # The answer already stands, but a request made before the phone sent a
        # profile gains one now: the parent may not have looked at it yet.
        if profile and not latest.meta:
            latest.meta = json.dumps(profile)
            session.add(latest)
            session.commit()
            session.refresh(latest)
        return {"request": _guard_request_read(latest), "notify": []}
    request = GuardRequest(
        username=caller.username,
        kind=kind,
        target=target,
        label=str((body or {}).get("label") or "")[:120],
        note=str((body or {}).get("note") or "")[:200],
        meta=json.dumps(profile) if profile else "",
    )
    session.add(request)
    session.commit()
    session.refresh(request)
    return {"request": _guard_request_read(request), "notify": parents}


@app.get("/api/guard/requests")
def list_guard_requests(status: str = "pending", session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """The caller's own requests and those of the children they manage."""
    if status not in ("pending", "approved", "denied"):
        raise HTTPException(status_code=422, detail="status must be pending, approved or denied")
    rows = session.exec(select(GuardRequest).where(GuardRequest.status == status)).all()
    return {"requests": [_guard_request_read(r) for r in _visible_requests(session, caller, rows)]}


@app.post("/api/guard/requests/{request_id}")
def decide_guard_request(request_id: int, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A parent answers: ``{"approve": bool}``; a site or app_unblock may add
    ``{"minutes": n}`` (allowed for a while) or ``{"always": true}``."""
    request = session.get(GuardRequest, request_id)
    if request is None:
        raise HTTPException(status_code=404, detail="No such request")
    subject = _screen_subject(session, request.username)
    if not _may_manage_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can answer")
    if request.status != "pending":
        raise HTTPException(status_code=409, detail="Already answered")
    approve = bool((body or {}).get("approve"))
    now = datetime.now(UTC)
    if approve and request.kind == "site":
        minutes = (body or {}).get("minutes")
        always = bool((body or {}).get("always"))
        if not always and (not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 1440):
            raise HTTPException(status_code=422, detail="Allow a site for 1 to 1440 minutes, or always")
        rules = _screen_rules(session, subject.username)
        wf = dict(rules.get("web_filter") or {})
        until = dict(wf.get("allow_until") or {})
        if always:
            wf["allow"] = list(dict.fromkeys([*(wf.get("allow") or []), request.target]))
            wf["block"] = [d for d in wf.get("block") or [] if d != request.target]
            until.pop(request.target, None)
        else:
            request.until = (now + timedelta(minutes=minutes)).isoformat()
            until[request.target] = request.until
        wf["allow_until"] = until
        rules["web_filter"] = wf
        _save_screen_rules(session, subject.username, rules, caller.username)
        _record_guardian_unlock(
            session, subject, caller.username, "allow_for_a_while",
            minutes=None if always else minutes, app=request.target, until=request.until or None,
            requested_at=request.created_at,
        )
    elif approve and request.kind == "app_unblock":
        minutes = (body or {}).get("minutes")
        always = bool((body or {}).get("always"))
        if minutes is None and not always:
            minutes = 60
        if not always and (not isinstance(minutes, int) or isinstance(minutes, bool) or not 1 <= minutes <= 1440):
            raise HTTPException(status_code=422, detail="Allow an app for 1 to 1440 minutes, or always")
        rules = _screen_rules(session, subject.username)
        until = dict(rules.get("app_allow_until") or {})
        if always:
            _allow_app(rules, request.target)
            limits = dict(rules.get("app_limits") or {})
            limits.pop(request.target, None)
            if limits:
                rules["app_limits"] = limits
            else:
                rules.pop("app_limits", None)
            until.pop(request.target, None)
        else:
            request.until = (now + timedelta(minutes=minutes)).isoformat()
            until[request.target] = request.until
        if until:
            rules["app_allow_until"] = until
        else:
            rules.pop("app_allow_until", None)
        _save_screen_rules(session, subject.username, rules, caller.username)
        _record_guardian_unlock(
            session, subject, caller.username, "app_unblock",
            minutes=None if always else minutes, app=request.target, until=request.until or None,
            requested_at=request.created_at,
        )
    if request.kind == "app":
        rules = _screen_rules(session, subject.username)
        (_allow_app if approve else _refuse_app)(rules, request.target)
        _save_screen_rules(session, subject.username, rules, caller.username)
    request.status = "approved" if approve else "denied"
    request.decided_by = caller.username
    request.decided_at = now.isoformat()
    session.add(request)
    session.commit()
    return {"request": _guard_request_read(request), "notify": [request.username]}


# --- linked outside accounts: Spotify's recently played (Phase 11, music everywhere) ---

LINK_PROVIDERS = ("spotify",)


def _linked_read(row: LinkedAccount | None) -> dict:
    """What the member sees about their own link (never the tokens)."""
    if row is None:
        return {"linked": False}
    return {
        "linked": True, "account_name": row.account_name, "linked_at": row.linked_at,
        "last_sync_at": row.last_sync_at, "last_error": row.last_error,
    }


def _link_provider(provider: str) -> str:
    if provider not in LINK_PROVIDERS:
        raise HTTPException(status_code=404, detail="No such provider")
    return provider


@app.get("/api/linked-accounts/{provider}")
def get_my_linked_account(provider: str, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """The caller's own link: linked or not, the account's name, the last sync."""
    return _linked_read(session.get(LinkedAccount, (caller.username, _link_provider(provider))))


@app.delete("/api/linked-accounts/{provider}")
def unlink_my_account(provider: str, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Unlink: the tokens are deleted and nothing more is read."""
    row = session.get(LinkedAccount, (caller.username, _link_provider(provider)))
    if row is not None:
        session.delete(row)
        session.commit()
    return {"linked": False}


@app.put("/api/internal/linked-accounts/{provider}/{username}")
def store_linked_account(provider: str, username: str, body: dict, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal (the gateway's OAuth callback): keep a member's new tokens, encrypted."""
    subject = _screen_subject(session, username)
    if not (body or {}).get("access_token") or not (body or {}).get("refresh_token"):
        raise HTTPException(status_code=422, detail="access_token and refresh_token required")
    row = session.get(LinkedAccount, (subject.username, _link_provider(provider))) or LinkedAccount(
        username=subject.username, provider=provider
    )
    row.access_token_enc = encrypt(str(body["access_token"]))
    row.refresh_token_enc = encrypt(str(body["refresh_token"]))
    row.expires_at = int(body.get("expires_at") or 0)
    row.scope = str(body.get("scope") or "")
    row.account_id = str(body.get("account_id") or "")[:120]
    row.account_name = str(body.get("account_name") or "")[:120]
    row.linked_at = datetime.now(UTC).isoformat()
    row.last_error = None
    session.add(row)
    session.commit()
    return _linked_read(row)


@app.get("/api/internal/linked-accounts/{provider}")
def list_linked_accounts(provider: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal (telemetry's sync): every link of this provider, with its tokens."""
    rows = session.exec(select(LinkedAccount).where(LinkedAccount.provider == _link_provider(provider))).all()
    return {"accounts": [
        {
            "username": r.username, "access_token": decrypt(r.access_token_enc), "refresh_token": decrypt(r.refresh_token_enc),
            "expires_at": r.expires_at, "cursor_ms": r.cursor_ms,
        }
        for r in rows
    ]}


@app.patch("/api/internal/linked-accounts/{provider}/{username}")
def update_linked_account(provider: str, username: str, body: dict, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal (telemetry's sync): a refreshed token, the new cursor, the sync's outcome."""
    row = session.get(LinkedAccount, (username.strip().lower(), _link_provider(provider)))
    if row is None:
        raise HTTPException(status_code=404, detail="Not linked")
    body = body or {}
    if body.get("access_token"):
        row.access_token_enc = encrypt(str(body["access_token"]))
        row.expires_at = int(body.get("expires_at") or 0)
    if body.get("refresh_token"):
        row.refresh_token_enc = encrypt(str(body["refresh_token"]))
    if body.get("cursor_ms") is not None:
        row.cursor_ms = max(row.cursor_ms, int(body["cursor_ms"]))
    if "last_error" in body:
        row.last_error = (str(body["last_error"])[:300] or None) if body["last_error"] else None
    if body.get("synced"):
        row.last_sync_at = datetime.now(UTC).isoformat()
    session.add(row)
    session.commit()
    return _linked_read(row)


RECOMMENDATION_LANES = ("music", "video", "podcast", "book", "game", "activity")


def _blocked_lanes(session: Session, username: str) -> list[str]:
    row = session.get(RecommendationLanes, username)
    try:
        data = json.loads(row.data) if row and row.data else {}
    except ValueError:
        data = {}
    return [lane for lane in data.get("blocked") or [] if lane in RECOMMENDATION_LANES]


@app.get("/api/recommendation-lanes/{username}")
def get_recommendation_lanes(username: str, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Which suggestion lanes are on for a member: theirs to read; a minor's
    are their parents' to change, a grown member's their own."""
    subject = _screen_subject(session, username)
    if caller.username != subject.username and not _may_manage_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can see this")
    blocked = _blocked_lanes(session, subject.username)
    return {
        "username": subject.username,
        "lanes": {lane: lane not in blocked for lane in RECOMMENDATION_LANES},
        # A grown member manages their own lanes; a minor's are their parents'.
        "can_manage": _may_edit_screen_time(caller, subject),
    }


@app.put("/api/recommendation-lanes/{username}")
def put_recommendation_lanes(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """``{"lanes": {"game": false, ...}}``: false blocks a lane, true blesses it.

    A minor's lanes are set by their parents; a grown member may set their own
    (the same rule as their screen-time rules, ``_may_edit_screen_time``)."""
    subject = _screen_subject(session, username)
    if not _may_edit_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can change suggestions")
    lanes = (body or {}).get("lanes")
    if not isinstance(lanes, dict) or any(k not in RECOMMENDATION_LANES or not isinstance(v, bool) for k, v in lanes.items()):
        raise HTTPException(status_code=422, detail="lanes must map music/video/podcast/book/game/activity to true or false")
    blocked = set(_blocked_lanes(session, subject.username))
    for lane, on in lanes.items():
        if on:
            blocked.discard(lane)
        else:
            blocked.add(lane)
    row = session.get(RecommendationLanes, subject.username) or RecommendationLanes(username=subject.username)
    row.data = json.dumps({"blocked": sorted(blocked)})
    row.updated_by = caller.username
    row.updated_at = datetime.now(UTC).isoformat()
    session.add(row)
    session.commit()
    return {"username": subject.username, "lanes": {lane: lane not in blocked for lane in RECOMMENDATION_LANES}}


@app.get("/api/internal/recommendation-lanes/{username}")
def internal_recommendation_lanes(username: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: the lanes a member's parents blocked (the gateway skips them)."""
    return {"blocked": _blocked_lanes(session, username.strip().lower())}


# --- locks, app blocks and parent unlocks on a child's device -----------------

GUARD_LOCK_EVENTS = frozenset(GUARD_DEVICE_EVENTS - {"guardian_unlock"})
GUARD_HISTORY_EVENTS = tuple(sorted(GUARD_DEVICE_EVENTS))
GUARD_LOCK_REASONS = ("bedtime", "school", "limit", "paused", "chores", "offline", "kiosk")
GUARD_LOCK_ENDINGS = (
    "expired", "parent_unlock", "time_granted", "pause_lifted", "offline_code",
    "bluetooth", "rules_changed", "unknown",
)
GUARD_APP_WHYS = ("limit", "blocked", "uninstall", "video_calls", "kiosk", "install_wait")
#: How long lock history is kept; the events endpoint prunes older rows.
GUARD_EVENT_RETENTION_DAYS = max(1, int(os.environ.get("GUARD_EVENT_RETENTION_DAYS", "180")))


def _prune_guard_events(session: Session) -> None:
    """Forget lock history older than the configured retention window."""
    cutoff = (datetime.now(UTC) - timedelta(days=GUARD_EVENT_RETENTION_DAYS)).isoformat()
    session.exec(delete(DeviceEvent).where(
        DeviceEvent.event.in_(GUARD_HISTORY_EVENTS),
        DeviceEvent.at < cutoff,
    ))


def _guard_extra(event: DeviceEvent) -> dict:
    try:
        extra = json.loads(event.extra or "{}")
    except (TypeError, ValueError):
        return {}
    return extra if isinstance(extra, dict) else {}


def _active_lock(session: Session, username: str) -> tuple[str, str]:
    """The lock reason and device in force now (``("", "")`` when none).

    The newest ``lock_started`` still open: no later ``lock_ended`` for the
    same device. Used to tag a parent's unlock with what it lifted.
    """
    rows = session.exec(
        select(DeviceEvent)
        .where(DeviceEvent.username == username, DeviceEvent.event.in_(("lock_started", "lock_ended")))
        .order_by(DeviceEvent.at.desc())
        .limit(20)
    ).all()
    ended: set[str] = set()
    for row in rows:
        device = row.device_key or ""
        if row.event == "lock_ended":
            ended.add(device)
            continue
        if device not in ended:
            return str(_guard_extra(row).get("reason") or ""), device
    return "", ""


def _record_guardian_unlock(
    session: Session,
    subject: User,
    parent: str,
    kind: str,
    *,
    minutes: int | None = None,
    lock_reason: str | None = None,
    device_key: str = "",
    app: str | None = None,
    until: str | None = None,
    at: str | None = None,
    requested_minutes: int | None = None,
    requested_at: str | None = None,
) -> DeviceEvent:
    """Keep one authoritative parent-unlock/grant row (the caller commits).

    Written on the server for every way a parent can open a child's device or
    give extra time, so the history is complete even when the device itself is
    offline. The lock in force at the time is recorded when it is known, and
    an ask that led to the grant carries what was asked and how long the
    parent took to answer.
    """
    stamp = at or datetime.now(UTC).isoformat()
    if lock_reason is None or not device_key:
        reason, locked_device = _active_lock(session, subject.username)
        lock_reason = reason if lock_reason is None else lock_reason
        device_key = device_key or locked_device
    extra: dict[str, Any] = {
        "parent": parent, "child": subject.username, "kind": kind, "at": stamp, "lock_reason": lock_reason,
    }
    if minutes is not None:
        extra["minutes"] = int(minutes)
    if device_key:
        extra["device_key"] = device_key
    if app:
        extra["app"] = app
    if until:
        extra["until"] = until
    if requested_minutes is not None:
        extra["requested_minutes"] = int(requested_minutes)
    if requested_at:
        extra["requested_at"] = requested_at
        try:
            asked = datetime.fromisoformat(str(requested_at).replace("Z", "+00:00"))
            given = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if asked.tzinfo is None:
                asked = asked.replace(tzinfo=UTC)
            if given.tzinfo is None:
                given = given.replace(tzinfo=UTC)
            extra["latency_s"] = max(0, round((given - asked).total_seconds()))
        except ValueError:
            pass
    row = DeviceEvent(
        device_key=device_key,
        username=subject.username,
        event="guardian_unlock",
        extra=json.dumps(extra),
        at=stamp,
    )
    session.add(row)
    _prune_guard_events(session)
    return row


# --- asking a parent to unlock a locked device (a family PC or a child's phone) ---
#
# The child's device sends a request; both parents get an actionable notice
# (Approve for N minutes / Deny) in their Jarvis app; the device polls its own
# request and unlocks only on an approval read from here. No password is ever
# typed on the child's device. docs/WINDOWS_LOCK_SCREEN.md.

#: How long a request waits for a parent before it expires.
UNLOCK_REQUEST_TTL = timedelta(minutes=10)
#: The shortest and longest unlock a request may ask for, or a parent give.
UNLOCK_MIN_MINUTES = 5
UNLOCK_MAX_MINUTES = 240
#: One device may ask at most once in this many seconds ...
UNLOCK_REQUEST_GAP_S = 30
#: ... and at most this many times an hour.
UNLOCK_REQUESTS_PER_HOUR = 10
UNLOCK_LOCK_REASONS = ("bedtime", "limit", "paused", "school", "chores", "")


def _unlock_minutes(value: object, what: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or not UNLOCK_MIN_MINUTES <= value <= UNLOCK_MAX_MINUTES:
        raise HTTPException(status_code=422, detail=f"{what} must be {UNLOCK_MIN_MINUTES} to {UNLOCK_MAX_MINUTES} minutes")
    return value


def _unlock_request_read(r: GuardUnlockRequest) -> dict:
    return {
        "id": r.id, "username": r.username, "device": "PC" if r.device_kind == "windows-pc" else (r.device_kind or "device"),
        "lock_reason": r.lock_reason, "note": r.note, "minutes_asked": r.minutes_asked, "status": r.status,
        "minutes_granted": r.minutes_granted, "until": r.until, "decided_by": r.decided_by,
        "created_at": r.created_at, "expires_at": r.expires_at, "decided_at": r.decided_at,
    }


def _expire_if_due(session: Session, r: GuardUnlockRequest, now: datetime) -> None:
    """A pending request past its time is expired (the caller commits)."""
    if r.status == "pending" and datetime.fromisoformat(r.expires_at) <= now:
        r.status = "expired"
        session.add(r)


def _offline_verifiers(session: Session, parents: list[str]) -> list[dict]:
    """The parents' offline-code verifiers (never a code), for the child's own
    device: its status refresh and a parent's approval of its unlock request."""
    if not parents:
        return []
    return [
        {"parent": row.username, "salt": row.salt, "iterations": row.iterations, "hash": row.hash}
        for row in session.exec(select(GuardOfflineCode).where(GuardOfflineCode.username.in_(parents))).all()
    ]


def _asking_device(session: Session, caller: User, authorization: str | None, body: dict) -> Device:
    """The device a request comes from: a PC's own device key, or the phone
    the child names (it must be one of their own, registered and not revoked)."""
    device = _device_for_agent_key(session, authorization)
    if device is not None:
        return device
    key = str(body.get("device_key") or "").strip()
    if not key:
        raise HTTPException(status_code=422, detail="device_key is required: the device that asks is the one a parent unlocks")
    device = session.exec(select(Device).where(Device.device_key == key)).first()
    if device is None or device.revoked or device.owner_username != caller.username:
        raise HTTPException(status_code=403, detail="This device is not registered to you")
    return device


@app.post("/api/guard/unlock-requests")
def ask_to_unlock(
    body: dict,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """A locked child's device asks a parent to unlock it:
    ``{"minutes", "note"?, "lock_reason"?, "device_key"?}``.

    A family PC asks with its own device key; a phone with the child's key
    and its registered ``device_key``. A newer request from the same device
    supersedes one still waiting. A device asks at most once every
    ``UNLOCK_REQUEST_GAP_S`` seconds and ``UNLOCK_REQUESTS_PER_HOUR`` times an hour.
    """
    body = body or {}
    device = _asking_device(session, caller, authorization, body)
    if (caller.family_role or "other") not in roles.MINOR_FAMILY_ROLES:
        raise HTTPException(status_code=409, detail="Only a child's device asks a parent to unlock it")
    parents = _parents_of(session, caller)
    if not parents:
        raise HTTPException(status_code=409, detail="There is no parent to ask")
    minutes = _unlock_minutes(body.get("minutes"), "minutes")
    lock_reason = str(body.get("lock_reason") or "")
    if lock_reason not in UNLOCK_LOCK_REASONS:
        lock_reason = ""
    now = datetime.now(UTC)
    recent = session.exec(
        select(GuardUnlockRequest).where(
            GuardUnlockRequest.device_key == device.device_key,
            GuardUnlockRequest.created_at >= (now - timedelta(hours=1)).isoformat(),
        )
    ).all()
    if any(datetime.fromisoformat(r.created_at) > now - timedelta(seconds=UNLOCK_REQUEST_GAP_S) for r in recent):
        raise HTTPException(status_code=429, detail="You just asked. Wait a moment before asking again.")
    if len(recent) >= UNLOCK_REQUESTS_PER_HOUR:
        raise HTTPException(status_code=429, detail="Too many requests this hour. Message a parent instead.")
    for waiting in session.exec(
        select(GuardUnlockRequest).where(
            GuardUnlockRequest.device_key == device.device_key, GuardUnlockRequest.status == "pending"
        )
    ).all():
        waiting.status = "superseded"
        session.add(waiting)
    request = GuardUnlockRequest(
        username=caller.username,
        device_key=device.device_key,
        device_kind=device.kind or "",
        lock_reason=lock_reason,
        note=" ".join(str(body.get("note") or "").split())[:200],
        minutes_asked=minutes,
        created_at=now.isoformat(),
        expires_at=(now + UNLOCK_REQUEST_TTL).isoformat(),
    )
    session.add(request)
    session.commit()
    session.refresh(request)
    return {
        "request": _unlock_request_read(request), "notify": parents,
        "display_name": caller.display_name or caller.username,
    }


@app.get("/api/guard/unlock-requests")
def list_unlock_requests(
    status: str = "pending",
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """A parent's view: the unlock requests of the children they manage (and
    the caller's own). A device reads only its own request, by id."""
    if _device_for_agent_key(session, authorization) is not None:
        raise HTTPException(status_code=403, detail="A device reads only its own request")
    if status not in ("pending", "approved", "denied", "expired", "superseded"):
        raise HTTPException(status_code=422, detail="status must be pending, approved, denied, expired or superseded")
    now = datetime.now(UTC)
    for r in session.exec(select(GuardUnlockRequest).where(GuardUnlockRequest.status == "pending")).all():
        _expire_if_due(session, r, now)
    session.commit()
    rows = session.exec(select(GuardUnlockRequest).where(GuardUnlockRequest.status == status)).all()
    return {"requests": [_unlock_request_read(r) for r in _visible_requests(session, caller, rows)]}


@app.get("/api/guard/unlock-requests/{request_id}")
def read_unlock_request(
    request_id: int,
    device_key: str = "",
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """The asking device polls its own request. Only that device: a PC by its
    device key, a phone by the child's key and its own ``device_key``. Any
    other caller gets 404, as if there were no such request.

    An approval carries ``until`` (fixed when the parent answered) and the
    parents' offline-code verifiers, so the device can still be unlocked with
    a parent's offline code when it has no connection later.
    """
    request = session.get(GuardUnlockRequest, request_id)
    device = _device_for_agent_key(session, authorization)
    mine = request is not None and (
        request.device_key == device.device_key if device is not None
        else request.username == caller.username and device_key.strip() == request.device_key
    )
    if request is None or not mine:
        raise HTTPException(status_code=404, detail="No such request")
    now = datetime.now(UTC)
    _expire_if_due(session, request, now)
    answer: dict = {"request": _unlock_request_read(request)}
    if request.status == "approved":
        if request.delivered_at is None:
            request.delivered_at = now.isoformat()
            session.add(request)
        subject = _screen_subject(session, request.username)
        answer["offline_codes"] = _offline_verifiers(session, _parents_of(session, subject))
    session.commit()
    return answer


@app.post("/api/guard/unlock-requests/{request_id}")
def decide_unlock_request(
    request_id: int,
    body: dict,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """A parent answers from their own session: ``{"approve": bool, "minutes"?}``
    (the minutes asked when not given). Never a device key, never the child.
    An approval also lifts a parent's pause, as a parent's unlock always did;
    a pause given after it locks the device again. The answer is final."""
    if _device_for_agent_key(session, authorization) is not None:
        raise HTTPException(status_code=403, detail="A device cannot answer an unlock request. A parent answers from their Jarvis app.")
    request = session.get(GuardUnlockRequest, request_id)
    if request is None:
        raise HTTPException(status_code=404, detail="No such request")
    subject = _screen_subject(session, request.username)
    if caller.username == subject.username or not _may_manage_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can answer")
    now = datetime.now(UTC)
    _expire_if_due(session, request, now)
    if request.status != "pending":
        session.commit()
        detail = {
            "expired": "This request has expired. The device can ask again.",
            "superseded": "A newer request from this device replaced this one.",
        }.get(request.status, "Already answered")
        raise HTTPException(status_code=409, detail=detail)
    approve = (body or {}).get("approve")
    if not isinstance(approve, bool):
        raise HTTPException(status_code=422, detail="approve must be true or false")
    if approve:
        minutes = (body or {}).get("minutes")
        minutes = request.minutes_asked if minutes is None else _unlock_minutes(minutes, "minutes")
        request.minutes_granted = minutes
        request.until = (now + timedelta(minutes=minutes)).isoformat()
        rules = _screen_rules(session, subject.username)
        if rules.get("paused") or rules.get("paused_until"):
            for key in ("paused", "paused_until", "paused_at"):
                rules.pop(key, None)
            _save_screen_rules(session, subject.username, rules, caller.username)
    request.status = "approved" if approve else "denied"
    request.decided_by = caller.username
    request.decided_at = now.isoformat()
    session.add(request)
    if approve:
        _record_guardian_unlock(
            session, subject, caller.username, "unlock_request",
            minutes=request.minutes_granted, lock_reason=request.lock_reason,
            device_key=request.device_key, until=request.until,
            requested_minutes=request.minutes_asked, requested_at=request.created_at,
        )
    session.commit()
    return {
        "request": _unlock_request_read(request),
        "notify": _parents_of(session, subject),
        "display_name": subject.display_name or subject.username,
    }


OFFLINE_CODE_ITERATIONS = 120_000
_OFFLINE_CODE = re.compile(r"^\d{6,12}$")


def _is_a_parent(session: Session, caller: User) -> bool:
    return any(_may_manage_screen_time(caller, u) for u in session.exec(select(User)).all() if u.username != caller.username)


@app.get("/api/guard/offline-code")
def get_offline_code(session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Whether the caller has an offline unlock code set (never the code)."""
    row = session.get(GuardOfflineCode, caller.username)
    return {"set": row is not None, "updated_at": row.updated_at if row else None, "can_set": _is_a_parent(session, caller)}


@app.put("/api/guard/offline-code")
def put_offline_code(body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A parent sets their offline unlock code: 6 to 12 digits.

    A child's phone or PC learns the new code at its next status refresh
    (its own rules read carries the verifiers), and from any approval of an
    unlock request it sends.
    """
    if not _is_a_parent(session, caller):
        raise HTTPException(status_code=403, detail="Only a parent sets an offline unlock code")
    code = str((body or {}).get("code") or "")
    if not _OFFLINE_CODE.match(code):
        raise HTTPException(status_code=422, detail="The code must be 6 to 12 digits")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", code.encode(), salt, OFFLINE_CODE_ITERATIONS)
    row = session.get(GuardOfflineCode, caller.username) or GuardOfflineCode(
        username=caller.username, salt="", iterations=OFFLINE_CODE_ITERATIONS, hash=""
    )
    row.salt, row.iterations, row.hash = salt.hex(), OFFLINE_CODE_ITERATIONS, digest.hex()
    row.updated_at = datetime.now(UTC).isoformat()
    session.add(row)
    session.commit()
    return {"set": True, "updated_at": row.updated_at}


@app.delete("/api/guard/offline-code")
def delete_offline_code(session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    row = session.get(GuardOfflineCode, caller.username)
    if row is not None:
        session.delete(row)
        session.commit()
    return {"set": False}


@app.get("/api/internal/guard/parents/{username}")
def internal_guard_parents(username: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: who to tell when a child's phone protection changes."""
    subject = session.exec(select(User).where(User.username == username.strip().lower())).first()
    if subject is None:
        return {"parents": [], "display_name": username, "device": "device"}
    return {
        "parents": _parents_of(session, subject),
        "display_name": subject.display_name or subject.username,
        "device": _device_word(session, subject.username),
    }


#: Tamper reports kept on a child's record for the father's Devices section.
GUARD_TAMPER_LIMIT = 50


@app.post("/api/internal/guard/tamper/{username}")
def internal_guard_tamper(username: str, body: dict, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: keep a minor's tamper report (protection switched off or worked
    around) and say who to tell. The gateway checked the event name.

    A grown member's phone is their own to manage, so a report from it is
    dropped outright: nothing is stored and nobody is told, and the answer says
    so (``dropped``) instead of looking like a kept report."""
    subject = session.exec(select(User).where(User.username == username.strip().lower())).first()
    if subject is None:
        return {"username": username, "parents": [], "notify": [], "display_name": username, "dropped": "unknown"}
    if (subject.family_role or "other") not in roles.MINOR_FAMILY_ROLES:
        return {
            "username": subject.username,
            "parents": [],
            "notify": [],
            "display_name": subject.display_name or subject.username,
            "dropped": "not_minor",
        }
    event = str((body or {}).get("event") or "")[:40]
    extra = {"event": event}
    detail = str((body or {}).get("detail") or "")[:80]
    if detail:
        extra["detail"] = detail  # the app, the DNS host or how many starts
    device_key = str((body or {}).get("device_key") or "")[:128]
    session.add(DeviceEvent(
        device_key=device_key,
        username=subject.username,
        event="guard_tamper",
        extra=json.dumps(extra),
    ))
    parents = _parents_of(session, subject)
    if event == "offline_unlock":
        # A parent's offline code opened the device: authoritative even though
        # the phone only got back online now. The detail, when it names a
        # parent, says whose code it was.
        _record_guardian_unlock(
            session, subject, detail if detail in parents else "", "offline_code",
            minutes=10, device_key=device_key,
        )
    session.commit()
    return {
        "username": subject.username, "parents": parents, "notify": parents,
        "display_name": subject.display_name or subject.username,
        # The reporting device's kind when it is registered: "Sam's tablet ...".
        "device": _device_word(session, subject.username, str((body or {}).get("device_key") or "")),
    }


def _guard_event_at(value: object) -> str:
    """A valid ISO time from a device, or the server's now when it sent none."""
    text = str(value or "").strip()
    if not text:
        return datetime.now(UTC).isoformat()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="at must be an ISO time") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    # Store every report in one offset so the rows sort and the retention
    # cutoff compares correctly whichever device wrote them.
    return parsed.astimezone(UTC).isoformat()


#: One batch from a phone: a day's events at most, so a long offline queue
#: arrives in a few requests rather than one huge one.
GUARD_EVENTS_MAX = 200
#: An event's extra JSON is small scalars only.
GUARD_EVENT_EXTRA_MAX = 2000


@app.post("/api/guard/events")
def record_guard_events(
    body: dict,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """A child's device reports locks, app blocks and their endings.

    Offline-safe and idempotent: each event carries the device's own ``id``,
    so a queued batch can be retried and is stored once. Only the registered
    owner of ``device_key`` may report for it; anything else is refused.
    """
    body = body or {}
    device_key = str(body.get("device_key") or "").strip()
    if not device_key:
        raise HTTPException(status_code=422, detail="device_key is required")
    device = session.exec(select(Device).where(Device.device_key == device_key)).first()
    if device is None or device.revoked or device.owner_username != caller.username:
        raise HTTPException(status_code=403, detail="This device is not registered to you")
    events = body.get("events")
    if not isinstance(events, list) or not events:
        raise HTTPException(status_code=422, detail="events must be a non-empty list")
    if len(events) > GUARD_EVENTS_MAX:
        raise HTTPException(status_code=422, detail=f"at most {GUARD_EVENTS_MAX} events at a time")

    accepted = duplicates = rejected = 0
    now = datetime.now(UTC).isoformat()
    for item in events:
        if not isinstance(item, dict):
            rejected += 1
            continue
        event = str(item.get("event") or "").strip()
        client_id = str(item.get("id") or "").strip()[:128]
        extra = item.get("extra")
        if event not in GUARD_LOCK_EVENTS or not client_id or not isinstance(extra, dict):
            rejected += 1
            continue
        try:
            encoded = json.dumps(extra)
        except (TypeError, ValueError):
            rejected += 1
            continue
        if len(encoded) > GUARD_EVENT_EXTRA_MAX:
            rejected += 1
            continue
        # The closed value sets keep the history readable; an unknown value
        # becomes the documented fallback rather than an invented one.
        clean = {key: value for key, value in extra.items() if isinstance(value, (str, int, float, bool)) or value is None}
        if event == "lock_started":
            reason = str(clean.get("reason") or "")
            clean["reason"] = reason if reason in GUARD_LOCK_REASONS else ""
            source = str(clean.get("source") or "")
            clean["source"] = source if source in ("server", "clock", "offline") else "server"
        elif event == "lock_ended":
            reason = str(clean.get("reason") or "")
            clean["reason"] = reason if reason in GUARD_LOCK_REASONS else ""
            how = str(clean.get("how") or "")
            clean["how"] = how if how in GUARD_LOCK_ENDINGS else "unknown"
        elif event == "app_blocked":
            why = str(clean.get("why") or "")
            clean["why"] = why if why in GUARD_APP_WHYS else "blocked"
        try:
            at = _guard_event_at(item.get("at"))
        except HTTPException:
            rejected += 1
            continue
        existing = session.exec(
            select(DeviceEvent).where(
                DeviceEvent.device_key == device_key,
                DeviceEvent.client_id == client_id,
            )
        ).first()
        if existing is not None:
            duplicates += 1
            continue
        session.add(DeviceEvent(
            device_key=device_key,
            username=caller.username,
            event=event,
            extra=json.dumps(clean),
            at=at,
            client_id=client_id,
        ))
        accepted += 1
    # Keep the promise of a 180-day (configurable) history without a separate
    # cleanup job: prune on the same write path that grows it.
    _prune_guard_events(session)
    session.commit()
    return {
        "status": "SUCCESS", "accepted": accepted, "duplicates": duplicates,
        "rejected": rejected, "at": now,
    }


def _locks_at(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)


@app.get("/api/guardian/locks/{username}")
def guardian_locks(
    username: str,
    days: int = Query(default=7, ge=1, le=GUARD_EVENT_RETENTION_DAYS),
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """A child's lock and app-block history, and what parents did about it.

    Parents who manage the child see the full timeline and stats; nobody else
    does (a child has their own simple screen-time view instead). Sessions are
    paired by the device's ``lock_id``, so a phone restarting mid-lock still
    leaves one row, and a parent's server-side unlock is authoritative even
    when the device never reported the end.
    """
    subject = _screen_subject(session, username)
    if not _may_manage_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can see this")
    now = datetime.now(UTC)
    cutoff = (now - timedelta(days=days)).isoformat()
    rows = session.exec(
        select(DeviceEvent)
        .where(
            DeviceEvent.username == subject.username,
            DeviceEvent.event.in_(GUARD_HISTORY_EVENTS),
            DeviceEvent.at >= cutoff,
        )
        .order_by(DeviceEvent.at.asc())
    ).all()

    sessions: list[dict] = []
    by_lock: dict[str, dict] = {}
    unlocks: list[dict] = []
    app_blocks: list[dict] = []
    open_apps: dict[str, dict] = {}

    for row in rows:
        extra = _guard_extra(row)
        if row.event == "lock_started":
            lock_id = str(extra.get("lock_id") or f"{row.device_key}:{row.at}")
            entry = {
                "id": lock_id, "start": row.at, "end": None, "reason": str(extra.get("reason") or ""),
                "source": str(extra.get("source") or "server"), "duration_s": None,
                "duration_minutes": None, "how": None, "device_key": row.device_key,
                "unlocked_by": None, "unlocked_kind": None, "open": True,
            }
            sessions.append(entry)
            by_lock[lock_id] = entry
        elif row.event == "lock_ended":
            lock_id = str(extra.get("lock_id") or "")
            entry = by_lock.get(lock_id)
            if entry is None:
                # An end without its start (the start fell outside the window,
                # or the row was pruned): keep it as a short, honest row.
                entry = {
                    "id": lock_id or f"{row.device_key}:{row.at}", "start": None, "end": row.at,
                    "reason": str(extra.get("reason") or ""), "source": "server", "duration_s": None,
                    "duration_minutes": None, "how": None, "device_key": row.device_key,
                    "unlocked_by": None, "unlocked_kind": None, "open": False,
                }
                sessions.append(entry)
                by_lock[entry["id"]] = entry
            entry["end"] = row.at
            entry["open"] = False
            entry["how"] = str(extra.get("how") or "unknown")
            start = _locks_at(entry.get("start"))
            end = _locks_at(row.at)
            duration = extra.get("duration_s")
            if isinstance(duration, (int, float)) and not isinstance(duration, bool):
                entry["duration_s"] = max(0, int(duration))
            elif start and end:
                entry["duration_s"] = max(0, int((end - start).total_seconds()))
            if entry["duration_s"] is not None:
                entry["duration_minutes"] = round(entry["duration_s"] / 60)
        elif row.event == "guardian_unlock":
            unlocks.append({
                "at": row.at, "parent": str(extra.get("parent") or ""),
                "kind": str(extra.get("kind") or ""), "minutes": extra.get("minutes"),
                "lock_reason": str(extra.get("lock_reason") or ""),
                "app": str(extra.get("app") or ""), "device_key": row.device_key,
            })
        elif row.event == "app_blocked":
            block_id = str(extra.get("block_id") or f"{row.device_key}:{extra.get('package', '')}:{row.at}")
            entry = {
                "id": block_id, "package": str(extra.get("package") or ""),
                "why": str(extra.get("why") or "blocked"), "start": row.at, "end": None,
                "duration_minutes": None, "open": True,
            }
            app_blocks.append(entry)
            open_apps[block_id] = entry
        elif row.event == "app_unblocked":
            block_id = str(extra.get("block_id") or "")
            entry = open_apps.get(block_id)
            if entry is None:
                package = str(extra.get("package") or "")
                entry = next((b for b in reversed(app_blocks) if b["open"] and b["package"] == package), None)
            if entry is not None:
                entry["end"] = row.at
                entry["open"] = False
                start = _locks_at(entry.get("start"))
                end = _locks_at(row.at)
                if start and end:
                    entry["duration_minutes"] = round(max(0, (end - start).total_seconds()) / 60)

    # A parent's unlock belongs to the session it happened inside. Its kind
    # also says how that lock ended, so the server's record fills in for a
    # device that is offline or never got to report the end.
    unlock_endings = {
        "unlock_request": "parent_unlock", "time_request": "time_granted",
        "bonus": "time_granted", "pause_lifted": "pause_lifted",
        "offline_code": "offline_code", "bluetooth": "bluetooth",
    }
    for unlock in unlocks:
        kind_ending = unlock_endings.get(unlock["kind"])
        # Opening one app is not the same as lifting the device lock.
        if kind_ending is None:
            continue
        at = _locks_at(unlock["at"])
        if at is None:
            continue
        for entry in sessions:
            start = _locks_at(entry.get("start"))
            end = _locks_at(entry.get("end"))
            if start is None or at < start:
                continue
            if end is not None and at > end:
                continue
            entry["unlocked_by"] = unlock["parent"]
            entry["unlocked_kind"] = unlock["kind"]
            if not entry["end"]:
                entry["end"] = unlock["at"]
                entry["open"] = False
                entry["duration_s"] = max(0, int((at - start).total_seconds()))
                entry["duration_minutes"] = round(entry["duration_s"] / 60)
                entry["how"] = kind_ending
            elif not entry["how"] or entry["how"] == "unknown" or (
                entry["how"] == "time_granted" and kind_ending == "parent_unlock"
            ):
                # The device said it did not know, or could only tell that the
                # lock lifted; the parent's action is the authoritative answer.
                entry["how"] = kind_ending
            break

    day_map: dict[str, dict] = {}
    for offset in range(days - 1, -1, -1):
        day = (now.date() - timedelta(days=offset)).isoformat()
        day_map[day] = {
            "day": day, "locks": 0, "locked_minutes": 0, "parent_unlocks": 0,
            "by_reason": {}, "by_unlock_kind": {}, "app_blocks": 0,
        }
    for entry in sessions:
        stamp = _locks_at(entry.get("start") or entry.get("end"))
        if stamp is None or stamp.date().isoformat() not in day_map:
            continue
        day = day_map[stamp.date().isoformat()]
        day["locks"] += 1
        day["by_reason"][entry["reason"] or "unknown"] = day["by_reason"].get(entry["reason"] or "unknown", 0) + 1
        if entry["duration_minutes"] is not None:
            day["locked_minutes"] += entry["duration_minutes"]
    for unlock in unlocks:
        stamp = _locks_at(unlock["at"])
        if stamp is None or stamp.date().isoformat() not in day_map:
            continue
        day = day_map[stamp.date().isoformat()]
        day["parent_unlocks"] += 1
        key = unlock["kind"] or "unknown"
        day["by_unlock_kind"][key] = day["by_unlock_kind"].get(key, 0) + 1
    for block in app_blocks:
        stamp = _locks_at(block.get("start"))
        if stamp is not None and stamp.date().isoformat() in day_map:
            day_map[stamp.date().isoformat()]["app_blocks"] += 1

    by_reason: dict[str, int] = {}
    reason_minutes: dict[str, int] = {}
    by_unlock_kind: dict[str, int] = {}
    by_parent: dict[str, int] = {}
    for entry in sessions:
        key = entry["reason"] or "unknown"
        by_reason[key] = by_reason.get(key, 0) + 1
        reason_minutes[key] = reason_minutes.get(key, 0) + (entry["duration_minutes"] or 0)
    unlock_gaps: list[float] = []
    for unlock in unlocks:
        kind = unlock["kind"] or "unknown"
        by_unlock_kind[kind] = by_unlock_kind.get(kind, 0) + 1
        if unlock["parent"]:
            by_parent[unlock["parent"]] = by_parent.get(unlock["parent"], 0) + 1
        at = _locks_at(unlock["at"])
        if at is None:
            continue
        for entry in sessions:
            start = _locks_at(entry.get("start"))
            end = _locks_at(entry.get("end"))
            if start is None or at < start or (end is not None and at > end):
                continue
            unlock_gaps.append((at - start).total_seconds() / 60)
            break

    packages: dict[str, dict] = {}
    for block in app_blocks:
        package = block["package"] or "unknown"
        row = packages.setdefault(package, {"package": package, "blocks": 0, "why": block["why"]})
        row["blocks"] += 1
        row["why"] = block["why"]
    blocked_apps = sorted(packages.values(), key=lambda r: (-r["blocks"], r["package"]))
    locked_minutes = sum(entry["duration_minutes"] or 0 for entry in sessions)
    summary = {
        "locks": len(sessions),
        "locked_minutes": locked_minutes,
        "parent_unlocks": len(unlocks),
        "average_unlock_minutes": round(sum(unlock_gaps) / len(unlock_gaps)) if unlock_gaps else None,
        "by_reason": by_reason,
        "reason_minutes": reason_minutes,
        "by_unlock_kind": by_unlock_kind,
        "by_parent": by_parent,
        "top_reason": max(by_reason, key=by_reason.get) if by_reason else None,
        "blocked_apps": blocked_apps,
        "top_blocked_app": blocked_apps[0]["package"] if blocked_apps else None,
    }
    return {
        "username": subject.username,
        "days": days,
        "from": cutoff,
        "to": now.isoformat(),
        "sessions": sorted(
            sessions, key=lambda r: r.get("start") or r.get("end") or "", reverse=True
        )[:200],
        "app_blocks": sorted(app_blocks, key=lambda r: r["start"], reverse=True)[:200],
        "unlocks": sorted(unlocks, key=lambda r: r["at"], reverse=True)[:200],
        "daily": list(day_map.values()),
        "summary": summary,
    }


async def _usage_for_metrics(username: str, days: int) -> list[dict]:
    """The child's recent days of usage from the telemetry service.

    Metrics are best effort: if telemetry is down the rollup still keeps
    requests, locks and grants, with usage marked as not reported. Never let
    a metrics page fail because another service is having a bad minute.
    """
    try:
        headers = {"X-Internal-Secret": INTERNAL_SECRET} if INTERNAL_SECRET else {}
        async with get_client() as client, client.get(
            f"{TELEMETRY_SVC_URL}/api/telemetry/usage/{username}",
            params={"days": max(1, min(60, days))}, headers=headers, timeout=8,
        ) as resp:
            if resp.status != 200:
                return []
            body = await resp.json()
        return body.get("days") if isinstance(body, dict) and isinstance(body.get("days"), list) else []
    except Exception:
        log.warning("usage for screen-time metrics was unavailable", exc_info=True)
        return []


def _metrics_timezone():
    try:
        return household_tz.zoneinfo()
    except Exception:
        return UTC


async def _refresh_metrics(session: Session, subject: User, days: int) -> list:
    now = datetime.now(UTC)
    tz = _metrics_timezone()
    _expire_screen_time_requests(session, now)
    _expire_unlock_requests(session, subject.username, now)
    rules = screen_metrics.rules_for(session, subject.username)
    usage = await _usage_for_metrics(subject.username, days)
    return screen_metrics.refresh(
        session, subject.username, rules=rules, usage_days=usage, tz=tz, now=now, days=days,
    )


@app.get("/api/guardian/insights/{username}")
async def guardian_insights(
    username: str,
    days: int = Query(default=14, ge=7, le=60),
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """A child's screen-time metrics and the plain suggestions that follow.

    Parents who manage the child (and admins) see it. Every suggestion carries
    the numbers behind it and is only ever a suggestion: nothing here changes
    a limit. Aggregate figures only: no message, site or app content.
    """
    subject = _screen_subject(session, username)
    if not _may_manage_screen_time(caller, subject):
        raise HTTPException(status_code=403, detail="Only a parent can see this")
    rows = await _refresh_metrics(session, subject, days)
    data = screen_metrics.metrics_rows(rows)
    summary = screen_metrics.summarize(rows)
    rules = screen_metrics.rules_for(session, subject.username)
    insights = screen_metrics.build_insights(
        rows, rules=rules, name=subject.display_name or subject.username,
        device_word=screen_metrics.device_word(session, subject.username), days=days,
    )
    return {
        "username": subject.username,
        "days": days,
        "daily": data,
        "summary": summary,
        "insights": insights,
        "rules": {
            "daily_limit_min": rules.get("daily_limit_min"),
            "weekend_limit_min": rules.get("weekend_limit_min"),
            "bedtime_start": rules.get("bedtime_start"),
            "bedtime_end": rules.get("bedtime_end"),
        },
    }


@app.get("/api/admin/guardian/metrics")
async def admin_guardian_metrics(
    days: int = Query(default=30, ge=7, le=60),
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Every child's rolled-up screen time, for tuning limits and defaults.

    Admin only, aggregate numbers only. The family table reads one row per
    child: average use, limit, extra time, locks and unlocks, and whether
    usage is still arriving.
    """
    if not caller.is_admin:
        raise HTTPException(status_code=403, detail="Admin only")
    children = [
        u for u in session.exec(select(User)).all()
        if (u.family_role or "other") in ("child", "teen")
    ]
    out = []
    for child in sorted(children, key=lambda u: (u.display_name or u.username).lower()):
        rows = await _refresh_metrics(session, child, days)
        summary = screen_metrics.summarize(rows)
        latest = screen_metrics.metrics_rows(rows)[-1] if rows else None
        out.append({
            "username": child.username,
            "name": child.display_name or child.username,
            "avg_used_min": summary["avg_used_min"],
            "limit_min": latest["limit_min"] if latest else None,
            "avg_extra_min": summary["avg_extra_min"],
            "locks_per_day": round(summary["locks"] / max(1, summary["days"]), 1),
            "unlocks_per_week": round(
                sum(summary["unlocks_by_kind"].values()) / max(1, summary["days"]) * 7, 1
            ),
            "approval_rate": summary["approval_rate"],
            "data_issue": bool(summary["data_issues"]),
            "data_issue_days": summary["data_issues"][-5:],
        })
    return {"days": days, "children": out}


@app.get("/api/family/devices/{username}")
def family_member_devices(username: str, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A child's devices with their technical side, for the family member
    page's Devices section: model, OS, app version and build, last seen and
    address, battery, the guard state the phone reported, recent tamper
    reports, and which parents have an offline unlock code.

    Technical data is the father's and an admin's only (the mother sees every
    personal detail, not this): :func:`may_view_technical_data`.
    """
    child = _screen_subject(session, username)
    if caller.username == child.username or not may_view_technical_data(caller, child):
        raise HTTPException(status_code=403, detail="Only the father or an admin can see device details")
    devices = session.exec(select(Device).where(Device.owner_username == child.username, Device.revoked == False)).all()  # noqa: E712
    batteries = _latest_batteries(session, [d.device_key for d in devices])
    located = _last_location_times(session, child.username, list(devices))
    out = []
    for d in sorted(devices, key=lambda d: d.last_seen_at or "", reverse=True):
        read = _device_to_read(d)
        read.battery = batteries.get(d.device_key)
        out.append({**read.model_dump(), "os_build": d.os_build, "last_location_at": located.get(d.device_key)})
    tamper = session.exec(
        select(DeviceEvent)
        .where(DeviceEvent.username == child.username, DeviceEvent.event == "guard_tamper")
        .order_by(DeviceEvent.at.desc())
        .limit(GUARD_TAMPER_LIMIT)
    ).all()
    parents = _parents_of(session, child)
    coded = {r.username for r in session.exec(select(GuardOfflineCode).where(GuardOfflineCode.username.in_(parents))).all()} if parents else set()
    return {
        "username": child.username,
        "devices": out,
        "tamper": [{**_device_event_to_read(t).model_dump(), "device_key": t.device_key or None} for t in tamper],
        "offline_code": {p: p in coded for p in parents},
    }


@app.delete("/api/family/devices/{username}/tamper")
def clear_family_member_tamper(username: str, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """Clear a child's tamper reports off the Devices section once a parent has
    read them (they piled up and filled the screen). Only those who may see
    them, the father and an admin. The rows are kept, marked cleared with who
    and when, so a later question about what happened still has an answer."""
    child = _screen_subject(session, username)
    if caller.username == child.username or not may_view_technical_data(caller, child):
        raise HTTPException(status_code=403, detail="Only the father or an admin can clear tamper reports")
    rows = session.exec(
        select(DeviceEvent).where(DeviceEvent.username == child.username, DeviceEvent.event == "guard_tamper")
    ).all()
    stamp = datetime.now(UTC).isoformat()
    for row in rows:
        try:
            extra = json.loads(row.extra or "{}")
        except (TypeError, ValueError):
            extra = {}
        row.event = "guard_tamper_cleared"
        row.extra = json.dumps({**extra, "cleared_by": caller.username, "cleared_at": stamp})
        session.add(row)
    session.commit()
    return {"status": "SUCCESS", "cleared": len(rows)}


def _journal_out(row: GuardianNote) -> dict:
    return {"id": row.id, "author": row.author, "child": row.child, "text": row.text, "shared": row.shared, "created_at": row.created_at}


@app.get("/api/guardian/journal/{username}")
def list_guardian_journal(username: str, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    """A parent's talk journal about a child: their own notes, and the other
    parent's shared ones, newest first."""
    child = _screen_subject(session, username)
    if not _may_manage_screen_time(caller, child):
        raise HTTPException(status_code=403, detail="Only a parent can see this")
    rows = session.exec(select(GuardianNote).where(GuardianNote.child == child.username)).all()
    mine = [r for r in rows if r.author == caller.username or r.shared]
    return {"notes": [_journal_out(r) for r in sorted(mine, key=lambda r: r.created_at, reverse=True)]}


@app.post("/api/guardian/journal/{username}")
def add_guardian_journal(username: str, body: dict, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    child = _screen_subject(session, username)
    if not _may_manage_screen_time(caller, child):
        raise HTTPException(status_code=403, detail="Only a parent can write this")
    text = str((body or {}).get("text") or "").strip()
    if not text or len(text) > 4000:
        raise HTTPException(status_code=422, detail="Write 1 to 4000 characters")
    row = GuardianNote(author=caller.username, child=child.username, text=text, shared=bool((body or {}).get("shared")))
    session.add(row)
    session.commit()
    session.refresh(row)
    return _journal_out(row)


@app.delete("/api/guardian/journal/{username}/{note_id}")
def delete_guardian_journal(username: str, note_id: int, session: Session = Depends(get_session), caller: User = Depends(require_api_key)):
    row = session.get(GuardianNote, note_id)
    if row is None or row.child != username.strip().lower() or row.author != caller.username:
        raise HTTPException(status_code=404, detail="No such note")
    session.delete(row)
    session.commit()
    return {"deleted": note_id}


@app.get("/api/internal/guardian/children")
def internal_guardian_children(session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: every minor, their parents and their monitoring sensitivity
    (the weekly recap and content monitoring read this)."""
    out = []
    for child in session.exec(select(User)).all():
        if (child.family_role or "other") not in roles.MINOR_FAMILY_ROLES:
            continue
        parents = _parents_of(session, child)
        if not parents:
            continue
        rules = _screen_rules(session, child.username)
        out.append({
            "username": child.username,
            "display_name": child.display_name or child.username,
            "parents": parents,
            "monitoring": rules.get("monitoring") or concern_levels.DEFAULT_NOTIFY_LEVEL,
            "notify_levels": rules.get("notify_levels") or {},
            "photo_scan": rules.get("photo_scan", True),
            # Video call checks: whether they run and how many confirmed frames page a parent.
            "video_calls": {k: v for k, v in video_calls.resolve(rules).items() if k in ("scan", "corroborate_frames")},
            "geofence_alerts": rules.get("geofence_alerts") or {},
            "device_kinds": _device_kinds(session, child.username),
            # App vetting: the age rule's inputs (telemetry works the limit out).
            "birth_date": child.birth_date,
            "app_policy": app_vetting.clean_policy(rules.get("app_policy")),
        })
    return {"children": out}


@app.get("/api/internal/screen-time/{username}")
def internal_screen_time(username: str, day: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: rules and today's granted minutes, for the live status."""
    subject = session.exec(select(User).where(User.username == username.strip().lower())).first()
    if subject is None:
        return {"rules": {}, "bonus_min": 0, "managed": False}
    return {
        "rules": _screen_rules(session, subject.username),
        "bonus_min": _granted_minutes(session, subject.username, day),
        "managed": (subject.family_role or "other") in roles.MINOR_FAMILY_ROLES,
    }


@app.get("/api/internal/family-role/{username}")
def internal_family_role(username: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: one account's family role ("other" for an unknown account)."""
    subject = session.exec(select(User).where(User.username == username.strip().lower())).first()
    role = (subject.family_role if subject else None) or "other"
    return {"username": username.strip().lower(), "family_role": role if role in roles.FAMILY_ROLES else "other"}


@app.get("/api/internal/household")
def internal_household(session: Session = Depends(get_session), _: None = Depends(require_internal)):
    """Internal: the household roster -- who is in it, and how many.

    A service that sizes something by family (Garden plants a garden for the
    household) reads the number here instead of keeping its own copy, which
    went stale the moment a member was added or removed.

    The stack's own default admin account is not a person to feed, so it is
    left out by the same rule as everywhere else (``_is_system_default_user``:
    the flag, the legacy id 1 or the username "default"); everyone else counts.
    """
    usernames = [
        user.username
        for user in session.exec(select(User)).all()
        if not _is_system_default_user(user) and not _not_a_person(user)
    ]
    return {"status": "SUCCESS", "members": len(usernames), "usernames": usernames}


@app.get("/api/internal/household-users", dependencies=[Depends(require_internal)])
def internal_household_users(session: Session = Depends(get_session)):
    """Internal: the household's people with the names they go by.

    Used by a shared voice satellite to match a spoken first name ("Michelle")
    to a household user ("Michele") before opening a shared teaching session.
    Excludes the system-default / household account.
    """
    users = []
    for user in session.exec(select(User)).all():
        if _is_system_default_user(user) or _not_a_person(user):
            continue
        family_role = (user.family_role or "other").strip().lower()
        users.append({
            "username": user.username,
            "display_name": user.display_name or user.username,
            # The name the app knows this person by in the chat.
            "chat_account": user.nextcloud_user or None,
            "family_role": family_role if family_role in roles.FAMILY_ROLES else "other",
            "mother_username": user.mother_username or None,
        })
    return {"status": "SUCCESS", "users": users}


@app.get("/api/internal/may-view-raw")
def internal_may_view_raw(
    viewer: str,
    subject: str,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Internal: may ``viewer`` read ``subject``'s collected raw data?"""

    def find(username: str) -> User | None:
        return session.exec(select(User).where(User.username == username.strip().lower())).first()

    who, whose = find(viewer), find(subject)
    return {
        "allowed": may_view_raw_data(who, whose),
        "technical": may_view_technical_data(who, whose),
        "comms": may_view_comms(who, whose),
    }


#: GlobalSetting key holding an adult's pause of location sharing.
LOCATION_PAUSE_PREFIX = "location_pause:"
#: How long a pause may be asked for; "until I turn it back on" has no end.
LOCATION_PAUSE_MAX_MIN = 7 * 24 * 60


def _location_paused(session: Session, username: str, now: float | None = None) -> dict | None:
    """The person's current pause ({"until": epoch or None}), or None when
    sharing is on. A pause that ran out is simply over."""
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == f"{LOCATION_PAUSE_PREFIX}{username.lower()}")).first()
    if row is None:
        return None
    try:
        pause = json.loads(row.value or "{}")
    except (TypeError, ValueError):
        return None
    until = pause.get("until")
    if until is not None and float(until) <= (now or time.time()):
        return None
    return {"until": until}


@app.get("/api/users/me/location-pause")
def get_location_pause(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Whether the caller has paused location sharing, and until when."""
    return {
        "paused": _location_paused(session, user.username) is not None,
        "until": (_location_paused(session, user.username) or {}).get("until"),
        "allowed": (user.family_role or "other") not in roles.MINOR_FAMILY_ROLES,
    }


@app.put("/api/users/me/location-pause")
def set_location_pause(body: dict, session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Pause location sharing: ``{"minutes": n}`` for a while, or
    ``{"minutes": null}`` until turned back on. While paused nobody sees the
    position (admins included) and no arrival alerts go out about it.

    Children and teens cannot pause: a minor's location stays with the
    parents (household rule)."""
    if (user.family_role or "other") in roles.MINOR_FAMILY_ROLES:
        raise HTTPException(status_code=403, detail="Children and teens cannot pause location sharing")
    minutes = (body or {}).get("minutes")
    until = None
    if minutes is not None:
        try:
            minutes = int(minutes)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="minutes must be a number or null") from None
        if not 1 <= minutes <= LOCATION_PAUSE_MAX_MIN:
            raise HTTPException(status_code=422, detail=f"minutes must be between 1 and {LOCATION_PAUSE_MAX_MIN}")
        until = time.time() + minutes * 60
    key = f"{LOCATION_PAUSE_PREFIX}{user.username.lower()}"
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
    value = json.dumps({"until": until, "since": time.time()})
    if row:
        row.value = value
    else:
        row = GlobalSetting(key=key, value=value, description=f"Location sharing paused by {user.username}")
    session.add(row)
    session.commit()
    return {"paused": True, "until": until}


@app.delete("/api/users/me/location-pause")
def clear_location_pause(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    """Turn location sharing back on."""
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == f"{LOCATION_PAUSE_PREFIX}{user.username.lower()}")).first()
    if row:
        session.delete(row)
        session.commit()
    return {"paused": False, "until": None}


@app.get("/api/internal/activity-sharing")
def internal_activity_sharing(
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Internal: every stored activity-sharing preference (for the geo feed).

    A user with no row has never opted in and is simply absent. A person who
    paused location sharing is marked ``paused`` (geo hides them from
    everyone else, admins included, while it lasts).
    """
    rows = session.exec(select(UserActivitySharing)).all()
    now = time.time()
    return {
        "status": "SUCCESS",
        "users": [
            {"username": r.username, **_activity_sharing_data(r), "paused": _location_paused(session, r.username, now) is not None}
            for r in rows
        ],
    }


def _resolve_mission(mission_id_or_slug: str, session: Session) -> RavenMission:
    try:
        mid = int(mission_id_or_slug)
        mission = session.exec(select(RavenMission).where(RavenMission.id == mid)).first()
    except ValueError:
        mission = session.exec(select(RavenMission).where(RavenMission.slug == mission_id_or_slug)).first()

    if not mission:
        raise HTTPException(status_code=404, detail="Mission not found")
    return mission

@app.get("/api/raven/missions", response_model=list[RavenMissionListItem])
def get_missions(limit: int = 200, workspace_id: str | None = None, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    from typing import Any, cast

    from sqlalchemy.orm import defer
    stmt = select(RavenMission).order_by(text("created_at DESC"))
    if workspace_id:
        stmt = stmt.where(RavenMission.workspace_id == workspace_id)
    stmt = stmt.options(defer(cast(Any, RavenMission.output_log)), defer(cast(Any, RavenMission.result)), defer(cast(Any, RavenMission.artifacts)))
    if limit and limit > 0:
        stmt = stmt.limit(limit)
    return session.exec(stmt).all()

@app.get("/api/raven/missions/{mission_id_or_slug}", response_model=RavenMissionRead)
def get_mission(mission_id_or_slug: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    return _resolve_mission(mission_id_or_slug, session)

@app.post("/api/raven/missions", response_model=RavenMissionRead)
def create_mission(
    body: RavenMissionCreate,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    # Ensure slug uniqueness if provided
    if body.slug:
        existing = session.exec(select(RavenMission).where(RavenMission.slug == body.slug)).first()
        if existing:
            raise HTTPException(status_code=400, detail=f"Mission slug '{body.slug}' already exists")

    mission = RavenMission(**body.model_dump())
    # A mission is "queued" the moment it is created for execution.
    if not mission.queued_at:
        mission.queued_at = datetime.now(UTC).isoformat()
    session.add(mission)
    session.commit()
    session.refresh(mission)
    return mission

@app.patch("/api/raven/missions/{mission_id_or_slug}", response_model=RavenMissionRead)
def update_mission(
    mission_id_or_slug: str,
    body: RavenMissionUpdate,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    mission = _resolve_mission(mission_id_or_slug, session)

    update_data = body.model_dump(exclude_unset=True)
    # Prevent slug collision on update
    if "slug" in update_data and update_data["slug"] and update_data["slug"] != mission.slug:
        existing = session.exec(select(RavenMission).where(RavenMission.slug == update_data["slug"])).first()
        if existing:
            raise HTTPException(status_code=400, detail=f"Mission slug '{update_data['slug']}' already exists")

    for k, v in update_data.items():
        setattr(mission, k, v)

    session.add(mission)
    session.commit()
    session.refresh(mission)
    return mission


class RavenMissionTransition(BaseModel):
    from_status: str
    to_status: str


@app.post("/api/raven/missions/{mission_id}/transition")
def transition_mission(
    mission_id: int,
    body: RavenMissionTransition,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Move a mission from one status to another only if it is still in the
    first: one conditional UPDATE, so of two callers racing (two taps on
    Approve) exactly one wins and the other gets 409."""
    from sqlalchemy import update

    result = session.exec(
        update(RavenMission)
        .where(RavenMission.id == mission_id, RavenMission.status == body.from_status)
        .values(status=body.to_status)
    )
    session.commit()
    if result.rowcount == 1:
        return {"status": "SUCCESS", "mission_status": body.to_status}
    mission = session.get(RavenMission, mission_id)
    if not mission:
        raise HTTPException(status_code=404, detail="Mission not found")
    raise HTTPException(status_code=409, detail=f"Mission #{mission_id} is already {mission.status}")


@app.delete("/api/raven/missions/{mission_id_or_slug}")
def delete_mission(mission_id_or_slug: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):

    mission = _resolve_mission(mission_id_or_slug, session)
    if not mission:
        raise HTTPException(status_code=404, detail="Mission not found")
    session.delete(mission)
    session.commit()
    return {"status": "SUCCESS"}

@app.delete("/api/raven/missions/{mission_id}")
def delete_mission_by_id(mission_id: int, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    mission = session.exec(select(RavenMission).where(RavenMission.id == mission_id)).first()
    if not mission:
        raise HTTPException(status_code=404, detail="Mission not found")
    session.delete(mission)
    session.commit()
    return {"status": "SUCCESS"}


@app.post("/api/auth/import/nextcloud", response_model=ImportResponse)
async def import_nextcloud_users(x_internal_secret: str | None = Header(default=None)):
    """Import users from Nextcloud and Home Assistant, merging by username.
    Generates temp passwords and pre-fills all available user data."""
    if not _matches_internal_secret(x_internal_secret):
        raise HTTPException(status_code=403, detail="Forbidden")

    warnings: list[str] = []

    with Session(engine) as session:
        admin = session.exec(select(User).where(User.is_admin)).first()
        default_user = session.exec(select(User).where(User.username == "default")).first()

        # Resolve Nextcloud credentials
        if not admin or not admin.nextcloud_url:
            nc_url_setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "NEXTCLOUD_URL")).first()
            nc_user_setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "NEXTCLOUD_USER")).first()
            nc_pass_setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "NEXTCLOUD_PASS")).first()
            from services.config import NEXTCLOUD_PASS, NEXTCLOUD_URL, NEXTCLOUD_USER
            nc_url = nc_url_setting.value if nc_url_setting else NEXTCLOUD_URL
            nc_admin_user = nc_user_setting.value if nc_user_setting else NEXTCLOUD_USER
            nc_admin_pass = nc_pass_setting.value if nc_pass_setting else NEXTCLOUD_PASS
        else:
            nc_url = admin.nextcloud_url
            nc_admin_user = admin.nextcloud_user
            nc_admin_pass = decrypt(admin.nextcloud_pass_enc) if admin.nextcloud_pass_enc else None

        # Resolve Home Assistant credentials
        ha_url = None
        if admin:
            ha_url = admin.ha_url
        if not ha_url and default_user:
            ha_url = default_user.ha_url
        ha_token_enc = None
        if admin:
            ha_token_enc = admin.ha_token_enc
        if not ha_token_enc and default_user:
            ha_token_enc = default_user.ha_token_enc
        ha_token = decrypt(ha_token_enc) if ha_token_enc else None
        if not _ha_enabled(session):
            ha_url = ha_token = None  # The Home Assistant integration is off: never asked.

        if not nc_url or not nc_admin_user or not nc_admin_pass:
            raise HTTPException(status_code=400, detail="Nextcloud configuration missing")

        # Collect data from both sources
        ha_users: dict[str, dict] = {}
        nc_users: dict[str, dict] = {}

        # Fetch HA person entities
        if ha_url and ha_token:
            try:
                async with get_client_insecure() as client:
                    resp = await client.get(
                        f"{ha_url.rstrip('/')}/api/states",
                        headers={"Authorization": f"Bearer {ha_token}"},
                        timeout=aiohttp.ClientTimeout(total=10.0),
                    )
                    if resp.status == 200:
                        for state in await resp.json():
                            if state['entity_id'].startswith('person.'):
                                username = state['entity_id'].split('.')[1]
                                attrs = state.get('attributes', {})
                                ha_users[username] = {
                                    "display_name": attrs.get('friendly_name', username),
                                    "entity_id": state['entity_id'],
                                    "user_id": attrs.get('user_id'),
                                    "device_trackers": attrs.get('device_trackers', []),
                                }
            except Exception as e:
                log.error(f"[import] HA Error: {e!s}")

        # Fetch Nextcloud users with detailed info
        try:
            async with get_client_insecure() as client:
                resp = await client.get(
                    f"{nc_url.rstrip('/')}/ocs/v1.php/cloud/users",
                    auth=aiohttp.BasicAuth(nc_admin_user, nc_admin_pass),
                    headers={"OCS-APIRequest": "true", "Accept": "application/json"},
                    params={"format": "json"}
                )
                if resp.status != 200:
                    raise HTTPException(status_code=resp.status, detail=f"Nextcloud API error: {await resp.text()}")

                nc_resp = await resp.json()
                # Handle Nextcloud API error responses (e.g., 403 for non-admin users)
                meta = nc_resp.get("ocs", {}).get("meta", {})
                if meta.get("status") == "failure":
                    msg = meta.get("message", "Unknown error")
                    warn_text = f"Nextcloud: {msg}"
                    log.warning(f"[import] {warn_text}")
                    warnings.append(warn_text)
                    usernames = []
                else:
                    usernames = nc_resp.get("ocs", {}).get("data", {}).get("users", [])

                for nc_username in usernames:
                    nc_data = {"nc_username": nc_username}
                    try:
                        detail_resp = await client.get(
                            f"{nc_url.rstrip('/')}/ocs/v1.php/cloud/users/{nc_username}",
                            auth=aiohttp.BasicAuth(nc_admin_user, nc_admin_pass),
                            headers={"OCS-APIRequest": "true", "Accept": "application/json"},
                            params={"format": "json"}
                        )
                        if detail_resp.status == 200:
                            udata = (await detail_resp.json()).get("ocs", {}).get("data", {})
                            nc_data["display_name"] = udata.get("display-name") or udata.get("displayname")
                            nc_data["email"] = udata.get("email")
                            nc_data["phone"] = udata.get("phone")
                            nc_data["address"] = udata.get("address")
                            nc_data["website"] = udata.get("website")
                            nc_data["twitter"] = udata.get("twitter")
                            nc_data["groups"] = udata.get("groups", [])
                            nc_data["language"] = udata.get("language")
                            nc_data["locale"] = udata.get("locale")
                            nc_data["quota"] = udata.get("quota")
                            nc_data["enabled"] = udata.get("enabled")
                    except Exception:
                        pass
                    nc_users[nc_username.lower()] = nc_data
        except Exception as e:
            log.error(f"[import] Nextcloud Error: {e!s}")
            raise HTTPException(status_code=500, detail=str(e)) from None

        # Merge and import users
        all_usernames = set(ha_users.keys()) | set(nc_users.keys())
        imported = []
        for username in sorted(all_usernames):
            existing = session.exec(select(User).where(User.username == username)).first()
            if existing:
                continue

            in_ha = username in ha_users
            in_nc = username in nc_users
            ha_data = ha_users.get(username, {})
            nc_data = nc_users.get(username, {})

            # Determine source label
            source = "Home Assistant + Nextcloud" if (in_ha and in_nc) else ("Home Assistant" if in_ha else "Nextcloud")

            # Prefer NC display_name (usually more accurate), fall back to HA
            display_name = nc_data.get("display_name") or ha_data.get("display_name") or username.capitalize()
            email = nc_data.get("email")

            # Generate a secure random password for the imported user
            temp_password = os.urandom(16).hex()

            new_user = User(
                username=username,
                display_name=display_name,
                is_admin=False,
                password_hash=hash_password(temp_password),
                nextcloud_url=nc_url if in_nc else None,
                nextcloud_user=nc_data.get("nc_username") if in_nc else None,
                ha_url=ha_url if in_ha else None,
            )
            session.add(new_user)
            imported.append({
                "username": username,
                "display_name": display_name,
                "email": email,
                "source": source,
                "temp_password": temp_password,
                "nextcloud_groups": nc_data.get("groups", []),
                "ha_entity_id": ha_data.get("entity_id"),
                "ha_device_trackers": ha_data.get("device_trackers", []),
            })

        session.commit()
        for row in imported:
            _audit(None, session, "user.import", row["username"], changes=[{"field": "account", "change": "set"}],
                   note=f"imported from {row['source']}")
        return {
            "status": "SUCCESS",
            "message": f"Imported {len(imported)} users",
            "imported_users": imported,
        }


# Device & Light Grouping (Section 3.14)

@app.get("/api/groups/media")
def list_media_groups(x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        groups = session.exec(select(GlobalSetting).where(text("globalsetting.key LIKE 'media_group:%'"))).all()
        result = []
        for g in groups:
            data = json.loads(g.value)
            data["key"] = g.key
            result.append(data)
        return result


@app.post("/api/groups/media")
def create_media_group(group_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    group_id = group_data.get("group_id") or group_data.get("name")
    if not group_id:
        raise HTTPException(status_code=400, detail="group_id or name is required")
    key = f"media_group:{group_id}"
    with Session(engine) as session:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if existing:
            raise HTTPException(status_code=409, detail=f"Media group '{group_id}' already exists")
        group = GlobalSetting(
            key=key,
            value=json.dumps({
                "group_id": group_id,
                "group_name": group_data.get("group_name") or group_data.get("name", group_id),
                "member_entity_ids": group_data.get("member_entity_ids", []),
                "scope": group_data.get("scope", "user"),
                "owner_user_id": group_data.get("owner_user_id", "system"),
            }),
            description=f"Media group: {group_data.get('group_name') or group_data.get('name', '')}",
        )
        session.add(group)
        session.commit()
        return {"status": "SUCCESS", "message": f"Media group '{group_id}' created"}


@app.delete("/api/groups/media/{group_id}")
def delete_media_group(group_id: str, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"media_group:{group_id}"
    with Session(engine) as session:
        group = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not group:
            raise HTTPException(status_code=404, detail=f"Media group '{group_id}' not found")
        session.delete(group)
        session.commit()
        return {"status": "SUCCESS", "message": f"Media group '{group_id}' deleted"}


@app.post("/api/groups/media/{group_id}/members")
def add_media_group_members(group_id: str, member_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"media_group:{group_id}"
    with Session(engine) as session:
        group = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not group:
            raise HTTPException(status_code=404, detail=f"Media group '{group_id}' not found")
        data = json.loads(group.value)
        existing = set(data.get("member_entity_ids", []))
        existing.update(member_data.get("entity_ids", []))
        data["member_entity_ids"] = list(existing)
        group.value = json.dumps(data)
        session.commit()
        return {"status": "SUCCESS", "message": f"Members added to '{group_id}'"}


@app.delete("/api/groups/media/{group_id}/members")
def remove_media_group_members(group_id: str, member_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"media_group:{group_id}"
    with Session(engine) as session:
        group = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not group:
            raise HTTPException(status_code=404, detail=f"Media group '{group_id}' not found")
        data = json.loads(group.value)
        existing = set(data.get("member_entity_ids", []))
        existing -= set(member_data.get("entity_ids", []))
        data["member_entity_ids"] = list(existing)
        group.value = json.dumps(data)
        session.commit()
        return {"status": "SUCCESS", "message": f"Members removed from '{group_id}'"}


@app.get("/api/groups/lights")
def list_light_clusters(x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        clusters = session.exec(select(GlobalSetting).where(text("globalsetting.key LIKE 'light_cluster:%'"))).all()
        result = []
        for c in clusters:
            data = json.loads(c.value)
            data["key"] = c.key
            result.append(data)
        return result


#: Light clusters became the home hub's light groups (services/homehub/light_cluster_move.py moves the
#: ones kept here, once); new ones are made there, so there are never two kinds of light group.
LIGHT_CLUSTERS_MOVED = "Light clusters are light groups now: make one on the Devices page (Light groups)."


@app.post("/api/groups/lights")
def create_light_cluster(cluster_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    raise HTTPException(status_code=410, detail=LIGHT_CLUSTERS_MOVED)


@app.delete("/api/groups/lights/{cluster_id}")
def delete_light_cluster(cluster_id: str, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"light_cluster:{cluster_id}"
    with Session(engine) as session:
        cluster = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not cluster:
            raise HTTPException(status_code=404, detail=f"Light cluster '{cluster_id}' not found")
        session.delete(cluster)
        session.commit()
        return {"status": "SUCCESS", "message": f"Light cluster '{cluster_id}' deleted"}


@app.post("/api/groups/lights/{cluster_id}/members")
def add_light_cluster_members(cluster_id: str, member_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    raise HTTPException(status_code=410, detail=LIGHT_CLUSTERS_MOVED)


@app.delete("/api/groups/lights/{cluster_id}/members")
def remove_light_cluster_members(cluster_id: str, member_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"light_cluster:{cluster_id}"
    with Session(engine) as session:
        cluster = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not cluster:
            raise HTTPException(status_code=404, detail=f"Light cluster '{cluster_id}' not found")
        data = json.loads(cluster.value)
        existing = set(data.get("member_entity_ids", []))
        existing -= set(member_data.get("entity_ids", []))
        data["member_entity_ids"] = list(existing)
        cluster.value = json.dumps(data)
        session.commit()
        return {"status": "SUCCESS", "message": f"Members removed from '{cluster_id}'"}


@app.get("/api/groups/patterns")
def list_light_patterns(x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        patterns = session.exec(select(GlobalSetting).where(text("globalsetting.key LIKE 'light_pattern:%'"))).all()
        result = []
        for p in patterns:
            data = json.loads(p.value)
            data["key"] = p.key
            result.append(data)
        return result


@app.post("/api/groups/patterns")
def create_light_pattern(pattern_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    pattern_id = pattern_data.get("pattern_id") or pattern_data.get("name")
    if not pattern_id:
        raise HTTPException(status_code=400, detail="pattern_id or name is required")
    key = f"light_pattern:{pattern_id}"
    with Session(engine) as session:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if existing:
            raise HTTPException(status_code=409, detail=f"Light pattern '{pattern_id}' already exists")
        pattern = GlobalSetting(
            key=key,
            value=json.dumps({
                "pattern_id": pattern_id,
                "pattern_name": pattern_data.get("pattern_name") or pattern_data.get("name", pattern_id),
                "cluster_id": pattern_data.get("cluster_id"),
                "steps": pattern_data.get("steps", []),
                "loop": pattern_data.get("loop", False),
                "transition_ms": pattern_data.get("transition_ms", 500),
            }),
            description=f"Light pattern: {pattern_data.get('pattern_name') or pattern_data.get('name', '')}",
        )
        session.add(pattern)
        session.commit()
        return {"status": "SUCCESS", "message": f"Light pattern '{pattern_id}' created"}


@app.patch("/api/groups/patterns/{pattern_id}")
def update_light_pattern(pattern_id: str, pattern_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"light_pattern:{pattern_id}"
    with Session(engine) as session:
        pattern = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not pattern:
            raise HTTPException(status_code=404, detail=f"Light pattern '{pattern_id}' not found")
        data = json.loads(pattern.value)
        data.update({k: v for k, v in pattern_data.items() if v is not None})
        pattern.value = json.dumps(data)
        session.commit()
        return {"status": "SUCCESS", "message": f"Light pattern '{pattern_id}' updated"}


@app.delete("/api/groups/patterns/{pattern_id}")
def delete_light_pattern(pattern_id: str, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"light_pattern:{pattern_id}"
    with Session(engine) as session:
        pattern = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not pattern:
            raise HTTPException(status_code=404, detail=f"Light pattern '{pattern_id}' not found")
        session.delete(pattern)
        session.commit()
        return {"status": "SUCCESS", "message": f"Light pattern '{pattern_id}' deleted"}


# Device Telemetry Monitoring (Section 3.15)

@app.get("/api/telemetry/enroll")
def list_telemetry_enrollments(x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        enrollments = session.exec(select(GlobalSetting).where(text("globalsetting.key LIKE 'telemetry_enroll:%'"))).all()
        result = []
        for e in enrollments:
            data = json.loads(e.value)
            data["key"] = e.key
            result.append(data)
        return {"enrollments": result}


@app.post("/api/telemetry/enroll")
def enroll_telemetry(enroll_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    entity_id = enroll_data.get("entity_id")
    if not entity_id:
        raise HTTPException(status_code=400, detail="entity_id is required")
    key = f"telemetry_enroll:{entity_id}"
    with Session(engine) as session:
        from datetime import datetime
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if existing:
            # Re-enrolling is how the UI edits an enrollment: merge the new
            # config over the stored one instead of failing with a 409.
            try:
                record = json.loads(existing.value) or {}
            except Exception:
                record = {}
            record.update(enroll_data)
            record["entity_id"] = entity_id
            record["updated_at"] = datetime.now(UTC).isoformat()
            existing.value = json.dumps(record)
            session.add(existing)
            session.commit()
            return {
                "status": "SUCCESS",
                "message": f"Updated '{entity_id}' telemetry enrollment",
                "updated": True,
            }
        # Persist the full config (entity_id, power_tracking, etc.) so the
        # Energy Insights widget can filter enrollments by capability.
        record = dict(enroll_data)
        record["entity_id"] = entity_id
        record["enrolled_by"] = "system"
        record["enrolled_at"] = datetime.now(UTC).isoformat()
        enrollment = GlobalSetting(
            key=key,
            value=json.dumps(record),
            description=f"Telemetry enrollment: {entity_id}",
        )
        session.add(enrollment)
        session.commit()
        return {"status": "SUCCESS", "message": f"Enrolled '{entity_id}' in telemetry monitoring"}


@app.put("/api/telemetry/enroll/{entity_id}")
def update_telemetry_enrollment(
    entity_id: str,
    enroll_data: dict,
    x_internal_secret: str = Header(...),
):
    """Update an existing enrollment in place (keeps owner + created metadata)."""
    _require_internal_secret(x_internal_secret)
    key = f"telemetry_enroll:{entity_id}"
    with Session(engine) as session:
        from datetime import datetime
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not existing:
            raise HTTPException(status_code=404, detail=f"'{entity_id}' not enrolled")
        try:
            record = json.loads(existing.value) or {}
        except Exception:
            record = {}
        created_at = record.get("enrolled_at")
        enrolled_by = record.get("enrolled_by")
        record.update({k: v for k, v in enroll_data.items() if k != "entity_id"})
        record["entity_id"] = entity_id
        if created_at:
            record["enrolled_at"] = created_at
        if enrolled_by:
            record["enrolled_by"] = enrolled_by
        record["updated_at"] = datetime.now(UTC).isoformat()
        existing.value = json.dumps(record)
        session.add(existing)
        session.commit()
        return {
            "status": "SUCCESS",
            "message": f"Updated '{entity_id}' telemetry enrollment",
            "enrollment": record,
        }


@app.delete("/api/telemetry/enroll/{entity_id}")
def unenroll_telemetry(entity_id: str, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"telemetry_enroll:{entity_id}"
    with Session(engine) as session:
        enrollment = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not enrollment:
            raise HTTPException(status_code=404, detail=f"'{entity_id}' not enrolled")
        session.delete(enrollment)
        session.commit()
        return {"status": "SUCCESS", "message": f"Unenrolled '{entity_id}' from telemetry monitoring"}


@app.post("/api/telemetry/snapshot")
def ingest_telemetry_snapshot(snapshot_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    entity_id = snapshot_data.get("entity_id")
    if not entity_id:
        raise HTTPException(status_code=400, detail="entity_id is required")
    import time
    key = f"telemetry_data:{entity_id}"
    with Session(engine) as session:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        data_points = []
        if existing:
            data_points = json.loads(existing.value)
        new_point = {
            "recorded_at": time.time(),
            "power_w": snapshot_data.get("power_w"),
            "is_available": snapshot_data.get("is_available", True),
            "state": snapshot_data.get("state"),
            "source": snapshot_data.get("source", "poll"),
        }
        # Outdoor conditions at the time of the reading (execution's weather
        # cache, docs/WEATHER.md), so any series can be read against the weather.
        for extra in ("outdoor_temp", "weather"):
            if snapshot_data.get(extra) is not None:
                new_point[extra] = snapshot_data[extra]
        data_points.append(new_point)
        data_points = data_points[-1000:]
        if existing:
            existing.value = json.dumps(data_points)
        else:
            snapshot = GlobalSetting(
                key=key,
                value=json.dumps(data_points),
                description=f"Telemetry data: {entity_id}",
            )
            session.add(snapshot)
        session.commit()
        return {"status": "SUCCESS", "message": f"Snapshot recorded for '{entity_id}'"}


@app.get("/api/telemetry/data/{entity_id}")
def get_telemetry_data(
    entity_id: str,
    hours: int | None = None,
    x_internal_secret: str = Header(...),
):
    _require_internal_secret(x_internal_secret)
    key = f"telemetry_data:{entity_id}"
    with Session(engine) as session:
        snapshot = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not snapshot:
            return {"entity_id": entity_id, "data_points": [], "data": []}
        data_points = json.loads(snapshot.value)
        if hours:
            cutoff = time.time() - hours * 3600
            data_points = [
                p for p in data_points if float(p.get("recorded_at") or 0) >= cutoff
            ]
        return {"entity_id": entity_id, "data_points": data_points, "data": data_points}


@app.get("/api/telemetry/summary/{entity_id}")
def get_telemetry_summary(entity_id: str, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    key = f"telemetry_data:{entity_id}"
    with Session(engine) as session:
        snapshot = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not snapshot:
            return {"entity_id": entity_id, "summary": None}
        data_points = json.loads(snapshot.value)
        if not data_points:
            return {"entity_id": entity_id, "summary": None}
        power_values = [p["power_w"] for p in data_points if p.get("power_w") is not None]
        available_count = sum(1 for p in data_points if p.get("is_available", True))
        total = len(data_points)
        unavailable_points = [p for p in data_points if not p.get("is_available", True)]
        last_outage = unavailable_points[-1] if unavailable_points else None

        peak_power_w = max(power_values) if power_values else None
        peak_point = None
        peak_duration = 0.0
        if peak_power_w is not None:
            peak_indices = [i for i, p in enumerate(data_points) if p.get("power_w") == peak_power_w]
            if peak_indices:
                peak_idx = peak_indices[-1]
                peak_point = data_points[peak_idx]
                if peak_power_w > 0.0:
                    # Scan backwards and forwards around this peak point to measure consecutive high power draw (>=95% of peak)
                    threshold = 0.95 * peak_power_w
                    start_idx = peak_idx
                    while start_idx > 0:
                        prev_p = data_points[start_idx - 1].get("power_w")
                        if prev_p is not None and prev_p >= threshold:
                            start_idx -= 1
                        else:
                            break
                    end_idx = peak_idx
                    while end_idx < len(data_points) - 1:
                        next_p = data_points[end_idx + 1].get("power_w")
                        if next_p is not None and next_p >= threshold:
                            end_idx += 1
                        else:
                            break
                    start_ts = data_points[start_idx].get("recorded_at")
                    end_ts = data_points[end_idx].get("recorded_at")
                    if start_ts and end_ts:
                        peak_duration = end_ts - start_ts

        summary = {
            "entity_id": entity_id,
            "current_power_w": power_values[-1] if power_values else None,
            "peak_power_w": peak_power_w,
            "peak_at": peak_point.get("recorded_at") if peak_point else None,
            "peak_duration_seconds": peak_duration if peak_point else 0,
            "avg_power_w": sum(power_values) / len(power_values) if power_values else None,
            "availability_pct": (available_count / total * 100) if total > 0 else 100.0,
            "total_activations": total,
            "last_outage_at": last_outage.get("recorded_at") if last_outage else None,
            "data_points": data_points[-100:],
        }
        return {"entity_id": entity_id, "summary": summary}


@app.post("/api/telemetry/analyze")
async def trigger_telemetry_analysis(analysis_data: dict, x_internal_secret: str = Header(...)):
    """Run a real LLM analysis over a enrolled entity's telemetry history.

    Aggregates the stored power/availability data points, sends a stats-only
    prompt through the LLM gateway (rag_user identity resolution, same path
    OpenWebUI clients use), and persists the resulting insight as
    telemetry_insight:{entity_id}. Returns analysis_available=false rather
    than fabricating text when the gateway is unreachable.
    """
    _require_internal_secret(x_internal_secret)
    entity_id = analysis_data.get("entity_id")
    if not entity_id:
        raise HTTPException(status_code=400, detail="entity_id is required")
    hours = int(analysis_data.get("hours", 168) or 168)
    if hours < 1 or hours > 2160:
        raise HTTPException(status_code=422, detail="hours must be between 1 and 2160")

    import statistics
    import time as _time

    key = f"telemetry_data:{entity_id}"
    with Session(engine) as session:
        snapshot = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not snapshot:
            raise HTTPException(status_code=404, detail=f"No telemetry data for '{entity_id}'")
        data_points = json.loads(snapshot.value)

    cutoff = _time.time() - hours * 3600
    window = [p for p in data_points if (p.get("recorded_at") or 0) >= cutoff]
    if not window:
        window = data_points[-100:]
    if not window:
        raise HTTPException(status_code=404, detail=f"No telemetry data for '{entity_id}'")

    power_values = [p["power_w"] for p in window if p.get("power_w") is not None]
    available_count = sum(1 for p in window if p.get("is_available", True))
    total = len(window)

    stats: dict = {
        "entity_id": entity_id,
        "window_hours": hours,
        "data_points": total,
        "availability_pct": round(available_count / total * 100, 1) if total else 0.0,
    }
    if power_values:
        stats.update({
            "current_power_w": power_values[-1],
            "avg_power_w": round(statistics.mean(power_values), 1),
            "peak_power_w": max(power_values),
            "min_power_w": min(power_values),
            "estimated_energy_kwh": round(
                sum(power_values) / 3600 * (60 if total > 1 else 0) / 1000, 2
            ) if total > 1 else None,
        })

    outdoor = [float(p["outdoor_temp"]) for p in window if isinstance(p.get("outdoor_temp"), (int, float))]
    if outdoor:
        stats.update({
            "avg_outdoor_temp": round(statistics.mean(outdoor), 1),
            "min_outdoor_temp": min(outdoor),
            "max_outdoor_temp": max(outdoor),
        })
        middle = statistics.median(outdoor)
        paired = [(p["power_w"], p["outdoor_temp"]) for p in window
                  if p.get("power_w") is not None and isinstance(p.get("outdoor_temp"), (int, float))]
        hot = [w for w, t in paired if t >= middle]
        cold = [w for w, t in paired if t < middle]
        if hot and cold:
            stats["avg_power_w_warmer_half"] = round(statistics.mean(hot), 1)
            stats["avg_power_w_colder_half"] = round(statistics.mean(cold), 1)

    prompt_lines = [
        f"Analyze the following power telemetry for Home Assistant entity '{entity_id}'",
        f"covering the last {hours} hours. Produce a concise insight (3-5 sentences):",
        "describe usage patterns, note anomalies or availability issues, and offer one",
        "practical energy-saving suggestion. Reference the actual numbers.",
        "Where outdoor temperatures are given, say whether the weather explains the usage.",
        "",
        json.dumps(stats, indent=2),
    ]
    prompt = "\n".join(prompt_lines)

    analysis_text: str | None = None
    used_model: str = "telemetry"
    try:
        from services.config import GATEWAY_INTERNAL_URL
        from services.config import INTERNAL_SECRET as _INTERNAL_SECRET
        gateway_url = GATEWAY_INTERNAL_URL or "http://gateway:11435"
        enrollment_key = f"telemetry_enroll:{entity_id}"
        rag_user = None
        with Session(engine) as session:
            enrollment = session.exec(
                select(GlobalSetting).where(GlobalSetting.key == enrollment_key)
            ).first()
            if enrollment:
                rag_user = (json.loads(enrollment.value) or {}).get("rag_user")
            if not rag_user:
                admin = session.exec(select(User).where(User.is_admin == True)).first()  # noqa: E712
                if admin is None:
                    admin = session.exec(select(User).where(User.username == "default")).first()
                rag_user = admin.username if admin else "default"

        import aiohttp
        body = {
            # Telemetry analysis runs on its own model so a scheduled/queued
            # report never competes with the voice assistant's model.
            "model": "telemetry",
            "messages": [{"role": "user", "content": prompt}],
            "rag_user": rag_user,
            "grounded": True,
            # A stored insight is a system AI assist: it can wait behind people
            # and benchmark work instead of failing while the slots are full.
            "background": True,
            "queue_timeout": 180.0,
            # Reasoning models blend their <think> trace into `content` unless
            # the caller opts out, which put the model's thinking straight into
            # the stored insight text. We want the conclusion only.
            "think": False,
            "enable_thinking": False,
        }
        timeout = aiohttp.ClientTimeout(total=300.0)
        async with aiohttp.ClientSession() as client, client.post(
            f"{gateway_url.rstrip('/')}/v1/chat/completions",
            json=body,
            headers={"X-Internal-Secret": _INTERNAL_SECRET},
            timeout=timeout,
        ) as resp:
            if resp.status == 200:
                data = await resp.json()
                if isinstance(data, dict) and data.get("model"):
                    used_model = str(data["model"])
                choices = data.get("choices") or []
                if choices:
                    analysis_text = (choices[0].get("message") or {}).get("content")
                else:
                    content = data.get("response") or data.get("answer") or data.get("message")
                    if isinstance(content, dict):
                        content = content.get("content")
                    if isinstance(content, str):
                        analysis_text = content
            else:
                log.warning(f"[telemetry] LLM gateway status {resp.status} for {entity_id}")
    except Exception as e:
        log.warning(f"[telemetry] LLM analysis failed for {entity_id}: {e}")

    insight_key = f"telemetry_insight:{entity_id}"
    with Session(engine) as session:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == insight_key)).first()
        prior = {}
        if existing and existing.value:
            try:
                parsed_prior = json.loads(existing.value)
                if isinstance(parsed_prior, dict):
                    prior = parsed_prior
            except ValueError:
                prior = {}
        # Never wipe a previously good stored insight with None when the local AI
        # was temporarily offline or busy; keep the latest stats alongside it.
        kept_analysis = analysis_text if analysis_text is not None else prior.get("analysis")
        insight = {
            "entity_id": entity_id,
            "generated_at": _time.time(),
            "window_hours": hours,
            "stats": stats,
            "analysis": kept_analysis,
            "analysis_available": kept_analysis is not None,
            "model": used_model if analysis_text is not None else (prior.get("model") or used_model),
        }
        if existing:
            existing.value = json.dumps(insight)
        else:
            record = GlobalSetting(
                key=insight_key,
                value=json.dumps(insight),
                description=f"Telemetry LLM insight: {entity_id}",
            )
            session.add(record)
        session.commit()

    return {"status": "SUCCESS", "entity_id": entity_id, "hours": hours, **insight}


@app.get("/api/telemetry/insights")
def get_telemetry_insights(x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        insights = session.exec(select(GlobalSetting).where(text("globalsetting.key LIKE 'telemetry_insight:%'"))).all()
        result = []
        for i in insights:
            data = json.loads(i.value)
            data["key"] = i.key
            result.append(data)
        return {"insights": result}


@app.get("/api/telemetry/insights/{entity_id}")
def get_telemetry_insight_for_entity(entity_id: str, x_internal_secret: str = Header(...)):
    """Latest stored analysis for one entity (the UI asks for this per entity)."""
    _require_internal_secret(x_internal_secret)
    key = f"telemetry_insight:{entity_id}"
    with Session(engine) as session:
        insight = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not insight:
            return {"entity_id": entity_id, "insight": None, "insights": []}
        data = json.loads(insight.value)
        data["key"] = insight.key
        return {
            "entity_id": entity_id,
            "insight": data,
            "insights": [
                {
                    "type": (data.get("analysis_available") and "analysis") or "none",
                    "message": data.get("analysis") or "",
                    "severity": "info",
                    "timestamp": data.get("generated_at"),
                }
            ],
        }


# Household Intercom System (Section 3.16)

@app.get("/api/intercom/sessions")
def list_intercom_sessions(x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        sessions = session.exec(select(GlobalSetting).where(text("globalsetting.key LIKE 'intercom_session:%'"))).all()
        result = []
        for s in sessions:
            data = json.loads(s.value)
            data["key"] = s.key
            result.append(data)
        return result


@app.post("/api/intercom/sessions")
def start_intercom_session(session_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    import uuid
    from datetime import datetime
    session_id = str(uuid.uuid4())[:8]
    key = f"intercom_session:{session_id}"
    with Session(engine) as session:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if existing:
            raise HTTPException(status_code=409, detail=f"Session '{session_id}' already exists")
        intercom_session = GlobalSetting(
            key=key,
            value=json.dumps({
                "target_entity_ids": session_data.get("target_entity_ids", []),
                "session_type": session_data.get("session_type", "twoway"),
                "status": "active",
                "started_at": datetime.now(UTC).isoformat(),
                "ended_at": None,
                "room_name": session_data.get("target_room"),
            }),
            description=f"Intercom session: {session_id}",
        )
        session.add(intercom_session)
        session.commit()
        return {
            "session_id": session_id,
            "status": "active",
            "started_at": intercom_session.value,
            "message": f"Intercom session '{session_id}' started",
        }


@app.delete("/api/intercom/sessions/{session_id}")
def end_intercom_session(session_id: str, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    from datetime import datetime
    key = f"intercom_session:{session_id}"
    with Session(engine) as session:
        intercom_session = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not intercom_session:
            raise HTTPException(status_code=404, detail=f"Intercom session '{session_id}' not found")
        data = json.loads(intercom_session.value)
        data["status"] = "ended"
        data["ended_at"] = datetime.now(tz=UTC).isoformat()
        intercom_session.value = json.dumps(data)
        session.commit()
        return {"status": "SUCCESS", "message": f"Intercom session '{session_id}' ended"}


@app.post("/api/intercom/broadcast")
def intercom_broadcast(broadcast_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    message = broadcast_data.get("message")
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    target_entity_ids = broadcast_data.get("target_entity_ids", [])
    target_rooms = broadcast_data.get("target_rooms", [])
    return {
        "status": "SUCCESS",
        "message": f"Broadcast queued for {len(target_entity_ids) + len(target_rooms)} targets",
        "targets_count": len(target_entity_ids) + len(target_rooms),
        "message_preview": message[:100],
    }


@app.post("/api/intercom/announce")
def intercom_announcement(announce_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    message = announce_data.get("message")
    if not message:
        raise HTTPException(status_code=400, detail="message is required")
    target_devices = announce_data.get("target_devices", [])
    return {
        "status": "SUCCESS",
        "message": f"Announcement queued for {len(target_devices)} devices",
        "targets_count": len(target_devices),
        "message_preview": message[:100],
    }


@app.get("/api/intercom/config")
def get_intercom_config(x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        config = session.exec(select(GlobalSetting).where(GlobalSetting.key == "intercom_config")).first()
        if config:
            return json.loads(config.value)
        return {
            "default_tts_engine": "kokoro",
            "default_voice": "af_heart",
            "default_volume": 0.8,
            "enable_espresense_routing": True,
        }


@app.get("/api/intercom/room-speakers")
def get_room_speakers(x_internal_secret: str = Header(...)):
    """Room name -> media_player entity_ids map. No hardcoded defaults."""
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "room_speakers")).first()
        if setting and setting.value:
            try:
                return {"room_speakers": json.loads(setting.value)}
            except json.JSONDecodeError:
                return {"room_speakers": {}}
        return {"room_speakers": {}}


@app.put("/api/intercom/room-speakers")
def put_room_speakers(body: dict, x_internal_secret: str = Header(...)):
    """
    Replace room->speakers mapping.
    Body: {"room_speakers": {"kitchen": ["media_player.x"], ...}}
    Values may be a string or list of entity IDs; empty map clears.
    """
    _require_internal_secret(x_internal_secret)
    raw = body.get("room_speakers", body)
    if not isinstance(raw, dict):
        raise HTTPException(status_code=400, detail="room_speakers must be an object")
    normalized: dict[str, list[str]] = {}
    for room, val in raw.items():
        if not isinstance(room, str) or not room.strip():
            raise HTTPException(status_code=400, detail="room keys must be non-empty strings")
        if val is None:
            continue
        if isinstance(val, str):
            ids = [val] if val else []
        elif isinstance(val, list):
            ids = [str(x) for x in val if x]
        else:
            raise HTTPException(status_code=400, detail=f"room '{room}' must be string or list of entity IDs")
        normalized[room.strip()] = ids
    with Session(engine) as session:
        setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "room_speakers")).first()
        value = json.dumps(normalized)
        if setting:
            setting.value = value
        else:
            session.add(GlobalSetting(
                key="room_speakers",
                value=value,
                description="Room name to media_player entity IDs for intercom/TTS routing",
            ))
        session.commit()
    return {"status": "SUCCESS", "room_speakers": normalized}


@app.patch("/api/intercom/config")
def update_intercom_config(config_data: dict, x_internal_secret: str = Header(...)):
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == "intercom_config")).first()
        current = {}
        if existing:
            current = json.loads(existing.value)
        current.update({k: v for k, v in config_data.items() if v is not None})
        if existing:
            existing.value = json.dumps(current)
        else:
            new_config = GlobalSetting(
                key="intercom_config",
                value=json.dumps(current),
                description="Intercom system configuration",
            )
            session.add(new_config)
        session.commit()
        return {"status": "SUCCESS", "message": "Intercom configuration updated", **current}


# Presence & Location

#: What a phone's activity recognition may report with a fix.
PHONE_ACTIVITIES = ("driving", "cycling", "walking", "still", "unknown")


class LocationUpdate(BaseModel):
    """GPS location update from mobile app."""
    latitude: float
    longitude: float
    accuracy: float | None = None
    speed: float | None = None
    bearing: float | None = None
    battery: int | float | None = None
    #: Newer app builds say whether the phone is charging (low battery notice).
    charging: bool | None = None
    #: The companion app's charging state (charging, discharging, full,
    #: not_charging) and charger (ac, usb, wireless, dock, none). Newer app builds only.
    battery_state: str | None = None
    charger_type: str | None = None
    #: The phone's next alarm clock in epoch milliseconds, 0 when none is set,
    #: and the app that set it. Newer app builds only (absent = not known).
    next_alarm_ms: int | None = None
    next_alarm_package: str | None = None
    timestamp: float | None = None
    daily_steps: int | None = None
    #: What the phone says the person is doing (its activity recognition):
    #: driving, cycling, walking, still or unknown. Newer app builds only.
    activity: str | None = None
    #: Which device sent it: a random id made once per install, and the
    #: device's model for people to read. Someone signed in on a phone and a
    #: tablet uploads from both; only one may say where they are
    #: (location_devices). Newer app builds only.
    device_id: str | None = None
    device_name: str | None = None
    #: Hardware addresses of the linked vehicle Bluetooth devices the phone was
    #: connected to at the fix (geo's vehicle_bluetooth matches them to a
    #: vehicle). Only linked ones, never a name. Newer app builds only.
    bt_devices: list[str] | None = None


async def _forward_location_to_ha(user_id: str, location: LocationUpdate):
    """Forward location to Home Assistant via device_tracker.see REST API."""
    try:
        ha_url = None
        ha_token = None
        dev_ids: list[str] = []

        with Session(engine) as session:
            # 1. Look up user
            user = session.exec(select(User).where((User.id == user_id) | (User.username == user_id))).first()
            if user:
                ha_url = user.ha_url
                if user.ha_token_enc:
                    ha_token = decrypt(user.ha_token_enc)
                if user.username:
                    dev_ids.append(f"jarvis_{user.username.lower().replace('-', '_')}")
                    dev_ids.append(user.username.lower().replace('-', '_'))
                ha_ent = getattr(user, 'ha_entity_id', None)
                if ha_ent:
                    dev_ids.append(ha_ent.split(".")[-1])
                if hasattr(user, 'ha_device_trackers') and user.ha_device_trackers:
                    trackers = user.ha_device_trackers
                    if isinstance(trackers, str):
                        try:
                            trackers = json.loads(trackers)
                        except Exception:
                            trackers = [trackers]
                    if isinstance(trackers, list):
                        for t in trackers:
                            if isinstance(t, str):
                                dev_ids.append(t.split(".")[-1])

            # 2. Fallback to admin/default or global settings, only while the Home Assistant
            #    integration is on. Off, no stored HA login is used, the person's own included;
            #    the hub's own is (below). The stored logins themselves are left as they are.
            ha_on = _ha_enabled(session)
            if not ha_on:
                ha_url = ha_token = None
            if ha_on and (not ha_url or not ha_token):
                admin = session.exec(select(User).where(User.is_admin == True)).first()  # noqa: E712
                default_user = session.exec(select(User).where(User.username == "default")).first()
                if admin and admin.ha_url and admin.ha_token_enc:
                    ha_url = ha_url or admin.ha_url
                    ha_token = ha_token or decrypt(admin.ha_token_enc)
                elif default_user and default_user.ha_url and default_user.ha_token_enc:
                    ha_url = ha_url or default_user.ha_url
                    ha_token = ha_token or decrypt(default_user.ha_token_enc)

            if ha_on and (not ha_url or not ha_token):
                url_setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "ha_url")).first()
                tok_setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "ha_token")).first()
                if url_setting and url_setting.value:
                    ha_url = ha_url or url_setting.value
                if tok_setting and tok_setting.value:
                    ha_token = ha_token or (decrypt(tok_setting.value) if tok_setting.value.startswith("gAAAAA") else tok_setting.value)

            if ha_on:
                # The startup values (services.config), never the environment per call.
                from services import config as _config

                ha_url = ha_url or _config.HA_URL
                ha_token = ha_token or _config.HA_TOKEN

        if not ha_url or not ha_token:
            # No stored HA login anywhere: the hub's own (services.common.hub_login), which
            # only ever goes to the configured hub, never to a stored URL.
            from services.common.hub_login import hub_login

            login = hub_login({})
            if login is not None:
                ha_url, ha_token = login
        if not ha_url or not ha_token:
            # Neither integration is set up: there is nothing to forward to, which is not a fault.
            log.debug("[location] No home hub is set up; location not forwarded")
            return
        ha_url = ha_redirect.redirect(ha_url)

        if not dev_ids:
            clean_name = re.sub(r'[^a-zA-Z0-9_]', '_', user_id.lower())
            dev_ids.append(f"jarvis_{clean_name}")

        # Unique dev_ids
        seen = set()
        unique_dev_ids = [d for d in dev_ids if not (d in seen or seen.add(d))]

        async with get_client_insecure() as client:
            for dev_id in unique_dev_ids:
                payload = {
                    "dev_id": dev_id,
                    "gps": [location.latitude, location.longitude],
                    "gps_accuracy": int(location.accuracy or 0),
                    "source_type": "gps",
                }
                if location.battery is not None:
                    payload["battery"] = int(location.battery)
                # device_tracker.see has no speed or course fields: sent at the
                # top level they made HA answer 400 to every update, so the app's
                # location never reached Home Assistant. Extra values go under
                # attributes, which the service accepts.
                extra = {}
                if location.speed is not None:
                    extra["speed"] = location.speed
                if location.bearing is not None:
                    extra["course"] = location.bearing
                if extra:
                    payload["attributes"] = extra

                try:
                    async with client.post(
                        f"{ha_url.rstrip('/')}/api/services/device_tracker/see",
                        headers={"Authorization": f"Bearer {ha_token}", "Content-Type": "application/json"},
                        json=payload,
                        timeout=aiohttp.ClientTimeout(total=5.0),
                    ) as resp:
                        if resp.status < 300:
                            log.info(f"[location] Forwarded location to Home Assistant for dev_id={dev_id}")
                        else:
                            resp_text = await resp.text()
                            log.warning(f"[location] HA device_tracker.see status {resp.status} for dev_id={dev_id}: {resp_text}")
                except Exception as post_err:
                    log.warning(f"[location] Failed to post device_tracker.see to HA for dev_id={dev_id}: {post_err}")
    except Exception as e:
        log.warning(f"[location] Error forwarding location to Home Assistant: {e}")


async def _forward_location_to_geo(user_id: str, location: LocationUpdate):
    """Forward location update to Geo service to record telemetry breadcrumbs."""
    try:
        from services.common.http import get_client_insecure
        from services.config import GEO_SVC_URL, INTERNAL_SECRET
        if not GEO_SVC_URL:
            return
        geo_url = GEO_SVC_URL.rstrip("/")
        clean_user = user_id.split(".")[-1].lower()
        payload = {
            "latitude": location.latitude,
            "longitude": location.longitude,
            "gps_accuracy": int(location.accuracy) if location.accuracy is not None else None,
            "speed": location.speed,
            "bearing": location.bearing,
            "battery": int(location.battery) if location.battery is not None else None,
            "timestamp": location.timestamp,
        }
        if location.daily_steps is not None:
            payload["daily_steps"] = location.daily_steps
        if location.activity:
            payload["activity"] = location.activity
        # The phone's charging state and next alarm: homehub's battery_state,
        # charger_type, is_charging and next_alarm sensors read them from geo.
        for field in ("charging", "battery_state", "charger_type", "next_alarm_ms", "next_alarm_package"):
            value = getattr(location, field)
            if value is not None:
                payload[field] = value
        if location.device_id:
            from services.identity.location_devices import device_key
            payload["device"] = device_key(location.device_id)[:12]
        if location.bt_devices:
            payload["bt"] = [str(a)[:32] for a in location.bt_devices[:8]]
        async with get_client_insecure() as client, client.post(
            f"{geo_url}/people/{clean_user}/record",
            headers={"X-Internal-Secret": INTERNAL_SECRET, "Content-Type": "application/json"},
            json=payload,
            timeout=aiohttp.ClientTimeout(total=3.0),
        ) as resp:
            if resp.status < 300:
                log.info(f"[location] Recorded breadcrumb in Geo service for {clean_user}")
            else:
                log.warning(f"[location] Geo record status {resp.status} for {clean_user}")
    except Exception as e:
        log.warning(f"[location] Failed to record breadcrumb in Geo service: {e}")


def _resolve_location_user_key(session: Session, user_id: str) -> str:
    """Normalize location storage key: accept numeric DB ids or usernames."""
    raw = (user_id or "").strip()
    if not raw:
        return raw
    if raw.isdigit():
        user = session.exec(select(User).where(User.id == int(raw))).first()
        if user and user.username:
            return user.username.lower()
    return raw.lower()


def _uploading_device(mobiles: list[Device], device_name: str | None) -> Device | None:
    """Which of a person's phones and tablets sent a location upload, by the
    model its ``device_name`` names ("Samsung SM-G990U"). Builds before uploads
    named their device send no name: with one phone or tablet it can only be
    that one. None when no device, or more than one, fits."""
    name = (device_name or "").lower()
    matches = [d for d in mobiles if d.model and d.model.lower() in name] if name else mobiles
    return matches[0] if len(matches) == 1 else None


def _last_location_times(session: Session, person: str, devices: list[Device]) -> dict[str, str]:
    """Each device's latest location upload (ISO, UTC), from the per-device
    fixes identity keeps for choosing the lead device."""
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == f"user_location_devices:{person}")).first()
    try:
        fixes = json.loads(row.value) if row else {}
    except (TypeError, ValueError):
        fixes = {}
    mobiles = [d for d in devices if not d.revoked and d.kind in ("phone", "tablet")]
    latest: dict[str, float] = {}
    for fix in (fixes.values() if isinstance(fixes, dict) else []):
        if not isinstance(fix, dict) or not fix.get("t"):
            continue
        device = _uploading_device(mobiles, fix.get("name"))
        if device is not None:
            latest[device.device_key] = max(latest.get(device.device_key, 0.0), float(fix["t"]))
    return {key: datetime.fromtimestamp(t, UTC).isoformat() for key, t in latest.items()}


def _note_background_checkin(session: Session, person: str, device_name: str | None) -> None:
    """A location upload is the device checking in, so its "last seen" moves.

    "Last seen" used to move only when the Jarvis app itself was opened
    (device registration), while location, battery and activity come from
    Jarvis's background service. A child's phone sending its location every
    few minutes showed "last seen 3 days ago". The upload names its model
    (``device_name``, "Samsung SM-G990U"); the owner's phone or tablet whose
    model it names is the one that checked in; an old build that sends no name
    counts only when the person has a single phone or tablet. No match, or two,
    changes nothing rather than guessing.
    """
    mobiles = [
        d for d in session.exec(select(Device).where(Device.owner_username == person)).all()
        if not d.revoked and d.kind in ("phone", "tablet")
    ]
    device = _uploading_device(mobiles, device_name)
    if device is None:
        return
    device_archive.seen(session, device, datetime.now().isoformat())  # the same clock as registration
    session.add(device)


@app.post("/api/users/{user_id}/location")
async def update_user_location(
    user_id: str,
    location: LocationUpdate,
    background: BackgroundTasks,
    x_internal_secret: str | None = Header(None),
):
    """Store user GPS location from mobile app, forward to Home Assistant, and record in Geo service.

    Header is optional in the signature so a missing secret returns 403 (not FastAPI's 422),
    matching the rest of the identity internal endpoints. A low battery
    announcement runs after the response, so a slow telemetry never holds up
    or fails the upload.
    """
    _require_internal_secret(x_internal_secret)
    import time

    from services.identity import location_devices
    device = location_devices.device_key(location.device_id)
    location_data = {
        "latitude": location.latitude,
        "longitude": location.longitude,
        "accuracy": location.accuracy,
        "speed": location.speed,
        "bearing": location.bearing,
        "battery": location.battery,
        "timestamp": location.timestamp or time.time(),
        "updated_at": time.time(),
        # Shown on the family cards: "Driving" when the phone knows, rather
        # than a speed a network fix cannot give.
        "activity": location.activity if location.activity in PHONE_ACTIVITIES else None,
        "device": (location.device_name or "")[:80] or None,
        # A bolt by the battery on the family cards: charging, or full on the
        # charger (the companion app's is_charging). None from an older app.
        "charging": (location.battery_state in ("charging", "full")) if location.battery_state
        in ("charging", "discharging", "full", "not_charging") else location.charging,
    }
    low_battery = None
    with Session(engine) as session:
        person = _resolve_location_user_key(session, user_id)
        # One person, several devices: only the lead device says where they
        # are. A tablet left at home must not keep "bringing them home".
        dev_key = f"user_location_devices:{person}"
        dev_row = session.exec(select(GlobalSetting).where(GlobalSetting.key == dev_key)).first()
        try:
            devices = json.loads(dev_row.value) if dev_row else {}
        except (TypeError, ValueError):
            devices = {}
        counts = location_devices.accept(
            devices, device, location.device_name, location.latitude, location.longitude,
            location.accuracy, location.timestamp or time.time(), time.time())
        _note_background_checkin(session, person, location.device_name)
        if dev_row:
            dev_row.value = json.dumps(devices)
        else:
            session.add(GlobalSetting(key=dev_key, value=json.dumps(devices),
                                      description=f"Devices sending locations for {person}"))
        if not counts:
            session.commit()
            log.info(f"[location] Fix from {person}'s other device ({device[:8]}) noted, not counted")
            return {"status": "SUCCESS", "message": "Noted from a device that is not the lead", "counted": False}
        key = f"user_location:{person}"
        existing = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        try:
            previous = json.loads(existing.value) if existing else None
        except (TypeError, ValueError):
            previous = None
        # A fix older than the one held (the phone sending what it kept while
        # it had no signal) is history, not where they are now: geo files it
        # as a breadcrumb, and the current position, the battery alert and
        # Home Assistant stay with the newer fix.
        held = float((previous or {}).get("timestamp") or 0)
        if location.timestamp and held and location.timestamp < held:
            session.commit()
            background.add_task(_forward_location_to_geo, user_id, location)
            return {"status": "SUCCESS", "message": "Older fix added to the history"}
        announce, location_data[battery_alerts.SENT_FIELD] = battery_alerts.step(
            previous, location.battery, location.charging)
        if announce:
            owner = session.exec(select(User).where(User.username == person)).first()
            # Only people who may see this person on the map hear that their
            # phone is dying (the same rule as the location feed).
            grants = {
                row.username.lower(): _activity_sharing_data(row)
                for row in session.exec(select(UserActivitySharing)).all()
            }
            # Children and teens are not told about someone else's battery.
            family = [
                u.username for u in session.exec(select(User)).all()
                if not u.is_system_default and not _not_a_person(u) and u.family_role not in roles.MINOR_FAMILY_ROLES
                and _location_visible_to(session, u, person.lower(), grants)
            ]
            low_battery = (person, (owner.display_name if owner else "") or person.title(), family,
                           _device_word(session, person))
        if existing:
            existing.value = json.dumps(location_data)
        else:
            new_location = GlobalSetting(
                key=key,
                value=json.dumps(location_data),
                description=f"GPS location for user {user_id}",
            )
            session.add(new_location)
        session.commit()
    # No coordinates in the log: it is kept and read far more widely than the map.
    log.info(f"[location] Updated location for {user_id} (±{int(location.accuracy or 0)} m)")
    if low_battery:
        name, display, family, device = low_battery
        background.add_task(battery_alerts.announce, name, display, location.battery, family, device=device)

    # Location forwarding to HA and Geo can be slow or subject to external timeouts;
    # run them in background tasks so location uploads never hold up the mobile client
    # or cause gateway middleware timeouts.
    background.add_task(_forward_location_to_ha, user_id, location)
    background.add_task(_forward_location_to_geo, user_id, location)

    return {"status": "SUCCESS", "message": "Location updated"}


@app.get("/api/users/{user_id}/location")
def get_user_location(
    user_id: str,
    x_internal_secret: str | None = Header(None),
):
    """Get stored GPS location for a user (username or numeric id)."""
    _require_internal_secret(x_internal_secret)
    with Session(engine) as session:
        key = f"user_location:{_resolve_location_user_key(session, user_id)}"
        location = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
        if not location and user_id != user_id.lower():
            location = session.exec(
                select(GlobalSetting).where(GlobalSetting.key == f"user_location:{user_id.lower()}")
            ).first()
        if location:
            return json.loads(location.value)
    raise HTTPException(status_code=404, detail="Location not found")


def _location_visible_to(session: Session, viewer: User | None, target: str, grants: dict[str, dict]) -> bool:
    """Whether ``viewer`` may see ``target``'s last position on the family map.

    Their own; anyone who shares with them (the activity-sharing grant geo's
    feed already honours: the whole circle, or a list naming them); and what
    the raw-data rule opens (parents see their children, the father and the
    mother see each other). A location row that belongs to no account
    (``default``, a legacy fallback key) proves no one's consent and is left
    out.
    """
    if viewer is None:
        return False
    if target == viewer.username:
        return True
    subject = session.exec(select(User).where(User.username == target)).first()
    if subject is None:
        return False
    grant = grants.get(target)
    if grant and grant["enabled"] and (
        grant["audience"] == "circle" or viewer.username in {u.lower() for u in grant["user_ids"]}
    ):
        return True
    return may_view_raw_data(viewer, subject)


@app.get("/api/users/location/all")
def get_all_user_locations(
    x_internal_secret: str = Header(...),
    viewer: str | None = Query(None),
    is_admin: bool = Query(False),
):
    """Last GPS position per user.

    Services (no ``viewer``) get everyone. The app passes the signed-in user,
    and only the people they may see come back: this feed used to hand every
    member's position to everyone, bypassing the sharing consent that geo's
    people feed applies.
    """
    _require_internal_secret(x_internal_secret)
    locations = {}
    with Session(engine) as session:
        settings = session.exec(select(GlobalSetting).where(text("globalsetting.key LIKE 'user_location:%'"))).all()
        viewer_user = None
        grants: dict[str, dict] = {}
        if viewer and not is_admin:
            viewer_user = session.exec(select(User).where(User.username == viewer.strip().lower())).first()
            grants = {
                row.username.lower(): _activity_sharing_data(row)
                for row in session.exec(select(UserActivitySharing)).all()
            }
        for setting in settings:
            user_id = setting.key.replace("user_location:", "")
            if viewer and not is_admin and not _location_visible_to(session, viewer_user, user_id.lower(), grants):
                continue
            # Paused: the family sees that, not where (admins too; a service
            # with no viewer still gets the position, e.g. for SOS).
            pause = _location_paused(session, user_id) if viewer and viewer.strip().lower() != user_id.lower() else None
            if pause is not None:
                locations[user_id] = {"paused": True, "paused_until": pause.get("until")}
                continue
            locations[user_id] = json.loads(setting.value)
    return locations


# ---------------------------------------------------------------------------
# User Panel: device registry
#
# Phones self-register when they log in; assistants and lights have no account
# of their own, so an admin registers them. Either way the row is owned by a
# user, which is what separates this from execution.device_registry (a list of
# discovered network entities with no owner).
# ---------------------------------------------------------------------------


_TABLET_MODEL_RE = re.compile(
    r"(?:^sm-[txp]\d|galaxy\s*tab|pixel\s*tablet|\bipad\b|^tb-[a-z0-9]|\btablet\b|^kfdowi|^kfmawi|^kftrwi|^kfonwi)",
    re.IGNORECASE,
)


def infer_mobile_kind(form_factor: str | None, model: str | None) -> str:
    """Resolve a mobile device's kind ('phone' or 'tablet') from an explicit
    form_factor or, when absent, known tablet model strings (such as Samsung
    Galaxy Tab SM-T*/SM-X*/SM-P* models)."""
    ff = (form_factor or "").strip().lower()
    if ff in MOBILE_DEVICE_KINDS:
        return ff
    m = (model or "").strip()
    if m and _TABLET_MODEL_RE.search(m):
        return "tablet"
    return "phone"


#: Set once the voices nobody chose have been cleared (see below).
_VOICE_MIGRATION_KEY = "migration_unchosen_voices_v1"


def _migrate_unchosen_voices(session: Session) -> None:
    """Every account was stored with "af_heart" as its voice before anyone could
    choose one (there was no picker), which is not a choice: clear it once so
    those people hear Jarvis's own voice. Runs one time only, so a person who
    later picks af_heart keeps it."""
    if session.exec(select(GlobalSetting).where(GlobalSetting.key == _VOICE_MIGRATION_KEY)).first():
        return
    for user in session.exec(select(User).where(User.preferred_tts_voice == "af_heart")).all():
        user.preferred_tts_voice = None
        session.add(user)
    session.add(GlobalSetting(key=_VOICE_MIGRATION_KEY, value="done",
                              description="Voices stored before people could choose one were cleared"))
    session.commit()


_APPROVED_APPS_MIGRATION_KEY = "approved_apps_are_allowed"


def _migrate_approved_apps(session: Session) -> None:
    """Apps parents approved before an approval counted as "always allow" kept
    coming up as apps to look at: carry those answers over once. A parent's own
    choice for the app, and an app blocked since, stay as they are."""
    if session.exec(select(GlobalSetting).where(GlobalSetting.key == _APPROVED_APPS_MIGRATION_KEY)).first():
        return
    answers: dict[str, dict[str, str]] = {}
    rows = session.exec(select(GuardRequest).where(GuardRequest.kind == "app")).all()
    for row in sorted(rows, key=lambda r: (r.created_at, r.id or 0)):
        answers.setdefault(row.username, {})[row.target] = row.status
    for username, apps in answers.items():
        rules = _screen_rules(session, username)
        policy = app_vetting.clean_policy(rules.get("app_policy"))
        blocked = set(rules.get("blocked_apps") or [])
        for package, status in apps.items():
            if status == "approved" and package not in blocked:
                policy["apps"].setdefault(package, "allow")
        rules["app_policy"] = policy
        row = session.get(ScreenRules, username)
        _save_screen_rules(session, username, rules, row.updated_by if row else "")
    session.add(GlobalSetting(key=_APPROVED_APPS_MIGRATION_KEY, value="done",
                              description="Apps parents had approved were marked as allowed"))
    session.commit()


def _migrate_device_kinds(session: Session) -> None:
    """Reclassify self-registered mobile rows whose model is a known tablet
    (e.g. SM-P620 registered before form_factor detection existed)."""
    dirty = False
    for dev in session.exec(select(Device).where(Device.registered_by == "self", Device.kind == "phone")).all():
        if infer_mobile_kind(None, dev.model) == "tablet":
            dev.kind = "tablet"
            session.add(dev)
            dirty = True
    if dirty:
        session.commit()


def _device_to_read(d: Device) -> DeviceRead:
    try:
        caps = json.loads(d.capabilities or "{}")
    except (TypeError, ValueError):
        caps = {}
    try:
        entity_ids = json.loads(d.entity_ids or "[]")
    except (TypeError, ValueError):
        entity_ids = []
    return DeviceRead(
        id=d.id,
        device_key=d.device_key,
        kind=d.kind,
        label=d.label or "",
        owner_username=d.owner_username,
        registered_by=d.registered_by,
        revoked=d.revoked,
        entity_id=d.entity_id,
        model=d.model,
        manufacturer=d.manufacturer,
        os_version=d.os_version,
        os_build=d.os_build,
        app_version=d.app_version,
        app_build=d.app_build,
        esphome_version=d.esphome_version,
        hardware=d.hardware,
        hardware_id=d.hardware_id,
        guard_version=d.guard_version,
        desktop_client_version=d.desktop_client_version,
        windows_profile_user=d.windows_profile_user,
        windows_profile_sid=d.windows_profile_sid,
        hub_device_id=d.hub_device_id,
        entity_ids=[e for e in entity_ids if isinstance(e, str)] if isinstance(entity_ids, list) else [],
        room=d.room,
        hub_area=d.hub_area,
        capabilities=caps if isinstance(caps, dict) else {},
        last_ip_address=d.last_ip_address,
        last_seen_at=d.last_seen_at,
        first_seen_at=d.first_seen_at,
        archived_at=d.archived_at,
        build_channel=(d.build_channel or "stable"),
    )


#: Battery reports kept per device. A watch reports every few minutes, so
#: without a limit the table grows by a few hundred rows a day per device.
BATTERY_RETENTION_DAYS = 30


def _battery_reading(event: DeviceEvent) -> BatteryReading | None:
    try:
        extra = json.loads(event.extra or "{}")
    except (TypeError, ValueError):
        return None
    if not isinstance(extra, dict):
        return None

    def num(key):
        value = extra.get(key)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    usb = extra.get("usb")
    return BatteryReading(at=event.at, pct=num("pct"), usb=usb if isinstance(usb, bool) else None,
                          cell_v=num("cell_v"))


def _latest_batteries(session: Session, device_keys: list[str]) -> dict[str, BatteryReading]:
    """Each device's newest battery report (looking back a week)."""
    if not device_keys:
        return {}
    since = (datetime.now() - timedelta(days=7)).isoformat()
    rows = session.exec(
        select(DeviceEvent)
        .where(DeviceEvent.event == "battery", DeviceEvent.device_key.in_(device_keys), DeviceEvent.at >= since)
        .order_by(DeviceEvent.at.desc())
    ).all()
    latest: dict[str, BatteryReading] = {}
    for row in rows:
        if row.device_key not in latest:
            reading = _battery_reading(row)
            if reading:
                latest[row.device_key] = reading
    return latest


def _client_ip(request: Request) -> str | None:
    """The caller's address, from the request rather than the body.

    A client-supplied IP would let a caller write an arbitrary address into
    someone else's device row, which then shows up in the panel as fact. A
    forwarded address is therefore only believed from our own gateway, which
    presents the internal secret; anyone else's ``X-Forwarded-For`` is ignored
    and their real socket address is used.
    """
    if _matches_internal_secret(request.headers.get("x-internal-secret")):
        real = request.headers.get("x-real-ip")
        if real and real.strip():
            return real.strip()
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            # The gateway passes a single address it resolved from Caddy; take
            # the first hop in case a chain reaches us.
            hops = [part.strip() for part in forwarded.split(",") if part.strip()]
            if hops:
                return hops[0]
    return request.client.host if request.client else None


#: Home Assistant states are shared by every registration arriving with the same
#: LAN address, so one fetch serves them all for a short while.
_HA_STATES_CACHE: dict[str, tuple[float, list]] = {}
_HA_STATES_TTL_SECONDS = 30
_HA_STATES_TIMEOUT_SECONDS = 2.0


def _ha_access(session: Session) -> tuple[str, str] | None:
    """A hub URL and token to read states with, or None when HA is not set up."""
    if not _ha_enabled(session):
        return None
    ha_url = ha_token = None
    admin = session.exec(select(User).where(User.is_admin == True)).first()  # noqa: E712
    default_user = session.exec(select(User).where(User.username == "default")).first()
    for user in (admin, default_user):
        if user and user.ha_url and user.ha_token_enc:
            ha_url = ha_url or user.ha_url
            ha_token = ha_token or decrypt(user.ha_token_enc)
    if not ha_url or not ha_token:
        url_setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "ha_url")).first()
        token_setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "ha_token")).first()
        if url_setting and url_setting.value:
            ha_url = ha_url or url_setting.value
        if token_setting and token_setting.value:
            value = token_setting.value
            ha_token = ha_token or (decrypt(value) if value.startswith("gAAAAA") else value)
    if not ha_url or not ha_token:
        from services import config as _config

        ha_url = ha_url or _config.HA_URL
        ha_token = ha_token or _config.HA_TOKEN
    if not ha_url or not ha_token:
        from services.common.hub_login import hub_login

        login = hub_login({})
        if login is not None:
            ha_url, ha_token = login
    if not ha_url or not ha_token:
        return None
    return ha_redirect.redirect(ha_url), ha_token


async def _ha_states(session: Session) -> list | None:
    """Home Assistant's states, cached briefly; None if HA is off or unreachable."""
    access = _ha_access(session)
    if access is None:
        return None
    ha_url, ha_token = access
    cached = _HA_STATES_CACHE.get(ha_url)
    if cached and time.monotonic() - cached[0] < _HA_STATES_TTL_SECONDS:
        return cached[1]
    try:
        async with get_client_insecure() as client:
            resp = await client.get(
                f"{ha_url.rstrip('/')}/api/states",
                headers={"Authorization": f"Bearer {ha_token}"},
                timeout=aiohttp.ClientTimeout(total=_HA_STATES_TIMEOUT_SECONDS),
            )
            if resp.status != 200:
                log.debug("[devices] HA states lookup answered %s", resp.status)
                return cached[1] if cached else None
            states = await resp.json()
    except Exception as exc:
        log.debug("[devices] HA states lookup failed: %s", exc)
        return cached[1] if cached else None
    if not isinstance(states, list):
        return cached[1] if cached else None
    _HA_STATES_CACHE[ha_url] = (time.monotonic(), states)
    return states


async def _hardware_id_for_ip(session: Session, ip: str | None) -> str | None:
    """Best-effort MAC for a private LAN address, from HA device_tracker entities.

    Android randomises its Wi-Fi MAC per network unless the owner disables that,
    so this is a hint that may help an admin spot a duplicate device, never an
    identity we rely on. Skipped silently when HA is off, unreachable, or the
    address is not a private LAN address.
    """
    if not ip or not device_identity.is_private_lan_ip(ip):
        return None
    states = await _ha_states(session)
    mac = device_identity.mac_for_ip(states, ip)
    if mac:
        log.debug("[devices] resolved %s to %s from HA device trackers", ip, mac)
    return mac


@app.post("/api/user-panel/devices/register", response_model=DeviceRead)
async def register_device(
    body: DeviceSelfRegister,
    request: Request,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Register or refresh the caller's own phone or tablet, on login.

    Idempotent on ``device_key``: logging in repeatedly updates the existing
    row instead of creating a new device each time, which is why the key is
    unique in the schema rather than cleaned up here.

    The client may declare only its mobile form factor (``phone`` or ``tablet``),
    which the schema restricts; it can never name a non-mobile kind, so an app
    cannot move itself out of the advanced panel. An older client that sends no
    form factor is treated as a phone. A row already registered by an admin, or
    one whose kind is not mobile (an assistant, a light, a watch), is left
    alone: whoever holds its key must not silently reclassify it. A row that is
    self-registered mobile may be corrected between phone and tablet, so a
    device that first reported as a phone and now knows it is a tablet is
    believed.
    """
    key = body.device_key.strip()
    now = datetime.now().isoformat()
    if body.kind == "windows-pc" and body.form_factor:
        raise HTTPException(status_code=422, detail="Send either kind or form_factor, not both")
    #: Suite/profile metadata is a managed PC's report (docs/WINDOWS_CLIENT_PLAN.md
    #: R7/R17). A phone or tablet has no Windows profile and no suite builds, so
    #: sending any of them is a client bug, not a field to store.
    suite_fields = {
        "guard_version": body.guard_version,
        "desktop_client_version": body.desktop_client_version,
        "windows_profile_user": body.windows_profile_user,
        "windows_profile_sid": body.windows_profile_sid,
    }
    if body.kind != "windows-pc" and any(suite_fields.values()):
        raise HTTPException(status_code=422, detail="Only a managed PC (kind=windows-pc) reports suite versions or a Windows profile")
    if body.windows_profile_sid and not body.windows_profile_sid.startswith("S-1-"):
        raise HTTPException(status_code=422, detail="windows_profile_sid must be a Windows SID (S-1-...)")
    device = session.exec(select(Device).where(Device.device_key == key)).first()
    if device is None:
        device = Device(
            device_key=key,
            kind="windows-pc" if body.kind == "windows-pc" else infer_mobile_kind(body.form_factor, body.model),
            registered_by="self",
            first_seen_at=now,
        )
        session.add(device)
    elif device.registered_by == "admin" or device.kind not in SELF_REGISTER_KINDS:
        # A device already registered as an assistant/light/watch must not be
        # silently reclassified by whoever holds its key; a self-registered PC
        # or phone is self-registered either way.
        raise HTTPException(status_code=409, detail="This device key is already registered as another kind")
    elif body.kind == "windows-pc" and device.kind != "windows-pc":
        raise HTTPException(status_code=409, detail="This device key is already registered as another kind")
    elif body.kind == "windows-pc":
        # Same install re-enrolling: nothing to correct beyond the row itself.
        pass
    elif device.kind == "windows-pc":
        # A phone-shaped form_factor asking after a PC-registered key: refuse,
        # so the app cannot yank a family computer out of the PC section.
        raise HTTPException(status_code=409, detail="This device key is already registered as a windows-pc")
    elif body.form_factor and body.form_factor != device.kind:
        # The same install, corrected: it first reported as a phone and now
        # reports as a tablet (or the other way round).
        device.kind = body.form_factor
    elif not body.form_factor and device.kind == "phone" and infer_mobile_kind(None, body.model or device.model) == "tablet":
        device.kind = "tablet"

    # A child's phone or tablet stays the child's when a parent signs in on
    # it (to set it up, or to unlock it): taking it over would move its
    # usage, guard and tamper reports to the parent and stand the guard down.
    # Handing a device on for good is the admin's reassignment.
    current = (
        session.exec(select(User).where(User.username == device.owner_username)).first()
        if device.owner_username and device.owner_username != caller.username
        else None
    )
    if not (current is not None and (current.family_role or "other") in roles.MINOR_FAMILY_ROLES and may_view_raw_data(caller, current)):
        device.owner_username = caller.username
    device.model = body.model or device.model
    device.manufacturer = body.manufacturer or device.manufacturer
    device.os_version = body.os_version or device.os_version
    device.os_build = body.os_build or device.os_build
    device.app_version = body.app_version or device.app_version
    device.app_build = body.app_build or device.app_build
    if body.kind == "windows-pc":
        # One managed PC record per suite (R17): the versions and the bound
        # Windows profile come from the installer/agent, and a profile SID
        # binds at most one active PC - a second PC claiming the same SID is
        # a copied image or a renamed key, not something to trust silently.
        device.guard_version = body.guard_version or device.guard_version
        device.desktop_client_version = body.desktop_client_version or device.desktop_client_version
        device.windows_profile_user = body.windows_profile_user or device.windows_profile_user
        device.windows_profile_sid = body.windows_profile_sid or device.windows_profile_sid
        if device.windows_profile_sid:
            claimed_rows = session.exec(
                select(Device).where(
                    Device.kind == "windows-pc",
                    Device.windows_profile_sid == device.windows_profile_sid,
                    Device.device_key != key,
                    Device.revoked == False,  # noqa: E712 - a revoked PC's binding is free again
                )
            ).all()
            claimed = next((row for row in claimed_rows if not row.archived_at), None)
            if claimed is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"This Windows profile is already enrolled on another managed PC ({claimed.device_key})",
                )
    ip = _client_ip(request)
    device.last_ip_address = ip
    if not device.hardware_id:
        # Best effort, and only from a private LAN address: see _hardware_id_for_ip.
        device.hardware_id = await _hardware_id_for_ip(session, ip)
    device_archive.seen(session, device, now)  # a check-in; an archived device is back
    session.add(device)
    session.commit()
    session.refresh(device)
    return _device_to_read(device)


@app.post("/api/user-panel/devices/{device_key}/agent-key")
def mint_device_agent_key(
    device_key: str,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """Mint (or rotate) the device-scoped key the Windows agent stores on the PC.

    Admin only (the installer calls this once during elevated setup). The raw
    key is returned once and never stored -- only its hash is kept on the
    device row. Rotating invalidates the previous key immediately.

    Only a person's own credential may mint. A PC's agent key authenticates as
    the PC's owner (``require_api_key``), and a PC assigned to a parent would
    otherwise pass ``_is_device_admin`` and mint keys for every other device.
    """
    if _device_for_agent_key(session, authorization) is not None:
        raise HTTPException(
            status_code=403,
            detail="A device agent key cannot mint device keys; sign in as a device manager to do this.",
        )
    if not _is_device_admin(caller, session):
        raise HTTPException(status_code=403, detail="Admin only")
    device = session.exec(select(Device).where(Device.device_key == device_key)).first()
    if device is None:
        raise HTTPException(status_code=404, detail="No such device")
    raw = "wg_" + secrets.token_hex(24)
    device.agent_key_hash = digest_secret(raw)
    device.agent_key_created_at = datetime.now(UTC).isoformat()
    session.add(device)
    session.commit()
    return {"agent_key": raw, "device_key": device.device_key, "owner_username": device.owner_username, "kind": device.kind}


def _is_device_admin(user: User | None, session: Session | None = None) -> bool:
    """Whether user may administer devices (Father, system default, is_admin, or devices.assign)."""
    if not user:
        return False
    if (
        bool(getattr(user, "is_admin", False))
        or getattr(user, "username", "") == "default"
        or bool(getattr(user, "is_system_default", False))
        or getattr(user, "family_role", "") == "father"
    ):
        return True
    return bool(session is not None and roles.has_permission(session, user, "devices.assign"))


def _require_identity_admin(caller: User, authorization: str | None, session: Session) -> None:
    """Admin only, and never a device's own agent key (which acts as its owner)."""
    if _device_for_agent_key(session, authorization) is not None:
        raise HTTPException(status_code=403, detail="A device agent key cannot manage devices")
    if not _is_device_admin(caller, session):
        raise HTTPException(status_code=403, detail="Admin only")


@app.get("/api/admin/devices/duplicates", response_model=DeviceDuplicates)
def admin_device_duplicates(
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """Suggested pairs that may be the same physical device. Never merges anything."""
    _require_identity_admin(caller, authorization, session)
    return DeviceDuplicates(pairs=[
        DeviceDuplicatePair(
            keep=_device_to_read(pair["keep"]),
            merge=_device_to_read(pair["merge"]),
            reason=pair["reason"],
            confidence=pair["confidence"],
            history_events=pair["history_events"],
            moves=pair["moves"],
        )
        for pair in device_identity.duplicate_pairs(session)
    ])


@app.post("/api/admin/devices/merge", response_model=DeviceRead)
def admin_device_merge(
    body: DeviceMergeRequest,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """Fold one device record into another, keeping the chosen row's identity."""
    _require_identity_admin(caller, authorization, session)
    try:
        device = device_identity.merge_devices(
            session, body.keep_key.strip(), body.merge_key.strip(), actor=caller.username,
        )
    except device_identity.DeviceIdentityError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    return _device_to_read(device)


@app.delete("/api/admin/devices/{device_key}")
def admin_device_delete(
    device_key: str,
    confirm: bool = False,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """Hard-delete a device (archived or not) after an explicit confirmation."""
    _require_identity_admin(caller, authorization, session)
    if not confirm:
        raise HTTPException(status_code=400, detail="Pass confirm=true to delete this device")
    try:
        return device_identity.delete_device(session, device_key, actor=caller.username, why="admin")
    except device_identity.DeviceIdentityError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


@app.get("/api/user-panel/device-manager")
def device_manager(
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """Whether the caller may manage the family's devices (``_is_device_admin``).

    The gateway asks before it hands out the family PC installer, so the
    download follows the same rule as registering and assigning a device. A
    PC's own device key is never a device manager, whoever owns the PC.
    """
    if _device_for_agent_key(session, authorization) is not None:
        return {"can_manage": False}
    return {"can_manage": _is_device_admin(caller, session)}


@app.get("/api/user-panel/devices/archive")
def device_archive_list(
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Archived devices (device_archive.py) with the settings: device admins only."""
    if not _is_device_admin(caller, session):
        raise HTTPException(status_code=403, detail="Only a device admin can see archived devices")
    return device_archive.listing(session)


@app.get("/api/user-panel/devices/archive/preview")
def device_archive_preview(
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Dry run: what the next daily pass would archive and delete. Changes nothing."""
    if not _is_device_admin(caller, session):
        raise HTTPException(status_code=403, detail="Only a device admin can see archived devices")
    return device_archive.preview(session)


@app.put("/api/user-panel/devices/archive/settings")
def device_archive_settings(
    body: dict,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    if not _is_device_admin(caller, session):
        raise HTTPException(status_code=403, detail="Only a device admin can change this")
    try:
        return {"settings": device_archive.update_settings(session, body, actor=caller.username)}
    except device_archive.ArchiveError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


@app.post("/api/user-panel/devices/archive/{device_key}/restore")
def device_archive_restore(
    device_key: str,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    if not _is_device_admin(caller, session):
        raise HTTPException(status_code=403, detail="Only a device admin can restore a device")
    try:
        device = device_archive.restore(session, device_key, actor=caller.username)
    except device_archive.ArchiveError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
    return {"status": "restored", "id": device.device_key}


@app.delete("/api/user-panel/devices/archive/{device_key}")
def device_archive_delete(
    device_key: str,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Delete one archived device now (refused for a device that is not archived)."""
    if not _is_device_admin(caller, session):
        raise HTTPException(status_code=403, detail="Only a device admin can delete a device")
    try:
        return device_archive.delete_device(session, device_key, actor=caller.username, why="admin")
    except device_archive.ArchiveError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


@app.get("/api/user-panel/devices", response_model=list[DeviceRead])
def list_user_panel_devices(
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    include_archived: bool = False,
):
    """Devices visible to the caller: their own, plus every device if admin.

    A non-admin sees only what they own, so the endpoint is safe to call from
    the app itself and not just from an admin screen. Archived devices
    (device_archive.py) are left out unless ``include_archived``.
    """
    # HomeHub's satellites, speakers and TVs have their own admin list (hub_devices.py).
    stmt = select(Device).where(~Device.device_key.like("hub:%"))
    if not include_archived:
        stmt = stmt.where(Device.archived_at.is_(None))  # type: ignore[union-attr]
    if not _is_device_admin(caller, session):
        stmt = stmt.where(Device.owner_username == caller.username)
    devices = session.exec(stmt).all()
    batteries = _latest_batteries(session, [d.device_key for d in devices])
    out = []
    for d in devices:
        read = _device_to_read(d)
        read.battery = batteries.get(d.device_key)
        out.append(read)
    return out


@app.get("/api/user-panel/devices/{device_key}/battery", response_model=list[BatteryReading])
def device_battery_history(
    device_key: str,
    hours: int = Query(24, ge=1, le=BATTERY_RETENTION_DAYS * 24),
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """A device's battery reports over the last ``hours``, oldest first.
    Its owner's, or any device for an admin."""
    device = session.exec(select(Device).where(Device.device_key == device_key)).first()
    if device is None:
        raise HTTPException(status_code=404, detail="No such device")
    if device.owner_username != caller.username and not caller.is_admin:
        raise HTTPException(status_code=403, detail="Not your device")
    since = (datetime.now() - timedelta(hours=hours)).isoformat()
    rows = session.exec(
        select(DeviceEvent)
        .where(DeviceEvent.device_key == device_key, DeviceEvent.event == "battery", DeviceEvent.at >= since)
        .order_by(DeviceEvent.at)
    ).all()
    return [r for r in (_battery_reading(row) for row in rows) if r]


def _device_event_to_read(event: DeviceEvent) -> DeviceEventRead:
    try:
        extra = json.loads(event.extra or "{}")
    except (TypeError, ValueError):
        # A row whose extras will not parse is still an event that happened, so
        # the timeline keeps it and drops only the part it cannot read.
        extra = {}
    return DeviceEventRead(
        event=event.event,
        at=event.at,
        extra=extra if isinstance(extra, dict) else {},
    )


@app.get("/api/user-panel/devices/{device_key}/activity", response_model=DeviceActivity)
def device_activity(
    device_key: str,
    hours: int = Query(24, ge=1, le=BATTERY_RETENTION_DAYS * 24),
    limit: int = Query(50, ge=1, le=200),
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """What one device has reported lately: its record, event counts and its
    most recent events, newest first.

    This is what a device row opens into. Every event comes from the no-opt-in
    allowlist (see NO_OPT_IN_EVENTS), so the payload is activity and small
    scalars -- a battery percentage, a step count, an app version -- and never
    a transcript or a coordinate. Its owner's, or any device for an admin.
    """
    device = session.exec(select(Device).where(Device.device_key == device_key)).first()
    if device is None:
        raise HTTPException(status_code=404, detail="No such device")
    if device.owner_username != caller.username and not caller.is_admin:
        raise HTTPException(status_code=403, detail="Not your device")
    since = (datetime.now() - timedelta(hours=hours)).isoformat()
    rows = session.exec(
        select(DeviceEvent)
        .where(
            DeviceEvent.device_key == device_key,
            DeviceEvent.at >= since,
            # Lock-history rows have their own endpoint; this timeline is the
            # no-opt-in usage allowlist and nothing else.
            DeviceEvent.event.in_(tuple(sorted(NO_OPT_IN_EVENTS))),
        )
        .order_by(DeviceEvent.at.desc())
    ).all()
    counts: dict[str, int] = {}
    for row in rows:
        counts[row.event] = counts.get(row.event, 0) + 1
    read = _device_to_read(device)
    read.battery = _latest_batteries(session, [device_key]).get(device_key)
    return DeviceActivity(
        device=read,
        counts=counts,
        events=[_device_event_to_read(row) for row in rows[:limit]],
        first_seen_at=device.first_seen_at,
        last_seen_at=device.last_seen_at,
    )


@app.post("/api/user-panel/devices", response_model=DeviceRead)
def create_device(
    body: DeviceAdminCreate,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_api_key),
):
    """Register an assistant or light. Admin only.

    These have no account to log in with, so an admin declares them and assigns
    the owner. A phone or tablet must not be created here: it registers itself.
    """
    if not _is_device_admin(admin, session):
        raise HTTPException(status_code=403, detail="Admin only")
    kind = (body.kind or "").strip().lower()
    if kind not in DEVICE_KINDS:
        raise HTTPException(status_code=422, detail=f"kind must be one of {', '.join(DEVICE_KINDS)}")
    if kind in MOBILE_DEVICE_KINDS:
        raise HTTPException(
            status_code=422,
            detail="Phones and tablets register themselves; use /api/user-panel/devices/register",
        )
    if body.owner_username:
        owner = session.exec(select(User).where(User.username == body.owner_username.lower())).first()
        if owner is None:
            raise HTTPException(status_code=404, detail=f"No such user: {body.owner_username}")
    key = body.device_key.strip()
    if session.exec(select(Device).where(Device.device_key == key)).first():
        raise HTTPException(status_code=409, detail="device_key already registered")
    now = datetime.now().isoformat()
    device = Device(
        device_key=key,
        kind=kind,
        label=body.label or "",
        owner_username=body.owner_username.lower() if body.owner_username else None,
        registered_by="admin",
        entity_id=body.entity_id,
        esphome_version=body.esphome_version,
        hardware=body.hardware,
        capabilities=json.dumps(body.capabilities or {}),
        last_ip_address=_client_ip(request),
        last_seen_at=now,
        first_seen_at=now,
    )
    session.add(device)
    session.commit()
    session.refresh(device)
    return _device_to_read(device)


@app.post("/api/internal/devices/claim", response_model=DeviceRead)
def claim_device(
    body: DeviceClaim,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Link a companion device (watch, assistant, light) to the user who added it.

    Internal only: the execution service calls this after it has paired with
    the device (``verified``: the user typed the code the device showed) or
    adopted one that has no screen. A device already linked to someone else
    moves only on a verified pairing, which needs the device in hand; an
    unverified adoption of someone else's device is refused, so holding a
    device's address is not enough to take it.
    """
    kind = (body.kind or "").strip().lower()
    if kind not in DEVICE_KINDS or kind in MOBILE_DEVICE_KINDS:
        raise HTTPException(status_code=422, detail=f"kind must be one of {', '.join(k for k in DEVICE_KINDS if k not in MOBILE_DEVICE_KINDS)}")
    owner_name = body.owner_username.strip().lower()
    owner = session.exec(select(User).where(User.username == owner_name)).first()
    if owner is None:
        raise HTTPException(status_code=404, detail=f"No such user: {owner_name}")
    key = body.device_key.strip()
    now = datetime.now().isoformat()
    device = session.exec(select(Device).where(Device.device_key == key)).first()
    if device is not None:
        if device.kind in MOBILE_DEVICE_KINDS:
            raise HTTPException(status_code=409, detail=f"This device key belongs to a {device.kind}")
        if device.owner_username and device.owner_username != owner_name and not body.verified:
            raise HTTPException(
                status_code=409,
                detail=f"Already linked to {device.owner_username}. Pair it with the code it shows, or ask an admin.",
            )
    else:
        device = Device(device_key=key, kind=kind, first_seen_at=now)
    device.kind = kind
    device.label = body.label or device.label or ""
    device.owner_username = owner_name
    device.registered_by = "paired" if body.verified else "adopted"
    device.revoked = False
    device.esphome_version = body.esphome_version or device.esphome_version
    device.app_version = body.app_version or device.app_version
    device.hardware = body.hardware or device.hardware
    if body.capabilities:
        device.capabilities = json.dumps(body.capabilities)
    device.last_ip_address = body.ip_address or device.last_ip_address
    device_archive.seen(session, device, now)  # a check-in; an archived device is back
    session.add(device)
    session.commit()
    session.refresh(device)
    return _device_to_read(device)


@app.patch("/api/user-panel/devices/{device_key}", response_model=DeviceRead)
def update_device(
    device_key: str,
    body: DeviceAssign,
    request: Request,
    session: Session = Depends(get_session),
    admin: User = Depends(require_api_key),
):
    """Assign or reassign a device to a user, or unassign it with an empty
    owner_username. Admin only.

    Assignment stays admin-side on purpose: a device being able to claim an
    owner would let anyone reassign the family's assistant by holding its key.
    """
    if not _is_device_admin(admin, session):
        raise HTTPException(status_code=403, detail="Admin only")
    device = session.exec(select(Device).where(Device.device_key == device_key)).first()
    if device is None:
        raise HTTPException(status_code=404, detail="No such device")
    if body.owner_username == "":
        device.owner_username = None
    elif body.owner_username:
        owner = session.exec(select(User).where(User.username == body.owner_username.lower())).first()
        if owner is None:
            raise HTTPException(status_code=404, detail=f"No such user: {body.owner_username}")
        device.owner_username = body.owner_username.lower()
    if body.kind is not None:
        new_kind = body.kind.strip().lower()
        if new_kind not in DEVICE_KINDS:
            raise HTTPException(status_code=422, detail=f"kind must be one of {', '.join(DEVICE_KINDS)}")
        device.kind = new_kind
    if body.label is not None:
        device.label = body.label.strip()
    if body.build_channel is not None:
        channel = str(body.build_channel).strip().lower()
        if not channel:
            channel = "stable"
        allowed = {"stable", "beta", "canary", "full", "beloved", "family", "kiosk"}
        if channel not in allowed:
            raise HTTPException(
                status_code=422,
                detail=f"build_channel must be one of {', '.join(sorted(allowed))}",
            )
        device.build_channel = channel
    session.add(device)
    session.commit()
    session.refresh(device)

    # Synchronize owner to esphome_devices setting if this device exists in it
    try:
        setting = session.exec(select(GlobalSetting).where(GlobalSetting.key == "esphome_devices")).first()
        if setting and setting.value:
            dev_list = json.loads(setting.value)
            if isinstance(dev_list, list):
                changed = False
                for item in dev_list:
                    if isinstance(item, dict):
                        dname = str(item.get("name", "")).strip().lower()
                        dkey = device_key.strip().lower()
                        dlabel = (device.label or "").strip().lower()
                        if (
                            dname == dkey
                            or f"esphome:{dname}" == dkey
                            or dname == dkey.removeprefix("esphome:")
                            or (dlabel and dname == dlabel)
                        ):
                            item["owner"] = device.owner_username or ""
                            changed = True
                if changed:
                    setting.value = json.dumps(dev_list)
                    session.add(setting)
                    session.commit()
    except Exception as e:
        log.warning(f"Failed to sync owner to esphome_devices setting: {e}")

    return _device_to_read(device)


@app.post("/api/user-panel/devices/telemetry")
async def ingest_telemetry(
    body: TelemetryIngest,
    request: Request,
    background: BackgroundTasks,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
):
    """Record usage events for one of the caller's own devices.

    ``event`` is checked against NO_OPT_IN_EVENTS, an allowlist, so content
    (a transcript, a coordinate, a vital) cannot be smuggled in under a name
    that happens to sound innocuous -- the check fails closed and reports which
    names were rejected.

    ``extra`` is stored as given; it is the client's responsibility to send
    scalars. The size is capped so a client cannot turn this into a blob store.
    """
    device = session.exec(select(Device).where(Device.device_key == body.device_key.strip())).first()
    if device is None:
        raise HTTPException(status_code=404, detail="Register this device before sending telemetry")
    if device.owner_username and device.owner_username != caller.username and not caller.is_admin:
        raise HTTPException(status_code=403, detail="Not your device")

    rejected: list[str] = []
    now = datetime.now().isoformat()
    written = 0
    battery_readings: list[tuple[float | None, bool | None]] = []
    for raw in body.events[:200]:
        event = str(raw.get("event", "")).strip()
        if event not in NO_OPT_IN_EVENTS:
            rejected.append(event or "<missing>")
            continue
        extra = raw.get("extra")
        if not isinstance(extra, dict):
            extra = {"value": extra} if extra is not None else {}
        encoded = json.dumps(extra)
        if len(encoded) > 2000:
            rejected.append(f"{event} (extra too large)")
            continue
        session.add(
            DeviceEvent(
                device_key=device.device_key,
                username=caller.username,
                event=event,
                extra=encoded,
                at=str(raw.get("at") or now),
            )
        )
        written += 1
        if event == "battery":
            pct = extra.get("pct")
            usb = extra.get("usb")
            battery_readings.append((
                float(pct) if isinstance(pct, (int, float)) and not isinstance(pct, bool) else None,
                usb if isinstance(usb, bool) else None,
            ))

    device_archive.seen(session, device, now)  # a check-in; an archived device is back
    ip = _client_ip(request)
    device.last_ip_address = ip
    if not device.hardware_id:
        device.hardware_id = await _hardware_id_for_ip(session, ip)
    if body.app_version:
        device.app_version = body.app_version.strip()
    session.add(device)

    watch_alert = None
    if device.kind == "watch" and battery_readings:
        state_key = f"{battery_alerts.WATCH_STATE_PREFIX}{device.device_key}"
        row = session.exec(select(GlobalSetting).where(GlobalSetting.key == state_key)).first()
        try:
            state = json.loads(row.value) if row else None
        except (TypeError, ValueError):
            state = None
        if not isinstance(state, dict):
            state = {}
        announced_at = None
        for pct, usb in battery_readings:
            announce, sent = battery_alerts.step(state, pct, usb)
            state = {**state, "battery": pct, battery_alerts.SENT_FIELD: sent}
            if announce and announced_at is None:
                announced_at = pct
        encoded_state = json.dumps(state)
        if row:
            row.value = encoded_state
        else:
            session.add(GlobalSetting(
                key=state_key,
                value=encoded_state,
                description=f"Low battery alert state for {device.device_key}",
            ))
        if announced_at is not None:
            owner_username = device.owner_username or caller.username
            owner = session.exec(select(User).where(User.username == owner_username)).first()
            family = [u.username for u in session.exec(select(User)).all()
                      if not u.is_system_default and not _not_a_person(u)
                      and u.family_role not in roles.MINOR_FAMILY_ROLES]
            label = device.label or f"{(owner.display_name if owner else owner_username.title())}'s watch"
            watch_alert = (device.device_key, label, announced_at, family, owner_username)

    if any(str(raw.get("event", "")).strip() == "battery" for raw in body.events[:200]):
        cutoff = (datetime.now() - timedelta(days=BATTERY_RETENTION_DAYS)).isoformat()
        for old in session.exec(
            select(DeviceEvent).where(DeviceEvent.device_key == device.device_key,
                                      DeviceEvent.event == "battery", DeviceEvent.at < cutoff)
        ).all():
            session.delete(old)
    session.commit()
    if watch_alert:
        background.add_task(battery_alerts.announce_watch, *watch_alert)
    if rejected:
        log.warning(
            "[devices] rejected %d telemetry event(s) not in NO_OPT_IN_EVENTS: %s",
            len(rejected),
            ", ".join(sorted(set(rejected))[:10]),
        )
    return {"written": written, "rejected": sorted(set(rejected))}


@app.post("/api/user-panel/devices/{device_key}/capabilities", response_model=DeviceRead)
def report_capabilities(
    device_key: str,
    body: dict,
    session: Session = Depends(get_session),
    caller: User = Depends(require_api_key),
    authorization: str = Header(None),
):
    """Record what a device can currently do, versioned over time.

    A capability gap only means something relative to what the device could do
    at the time, so the inventory is appended rather than overwritten. A
    Windows agent holding this device's scoped key may report for it, and
    nothing else.
    """
    device = session.exec(select(Device).where(Device.device_key == device_key)).first()
    if device is None:
        raise HTTPException(status_code=404, detail="No such device")
    device_caller = _device_for_agent_key(session, authorization)
    if device_caller is not None:
        # The PC's own key may only speak for its own machine.
        if device_caller.device_key != device.device_key:
            raise HTTPException(status_code=403, detail="Not your device")
    elif device.owner_username and device.owner_username != caller.username and not caller.is_admin:
        raise HTTPException(status_code=403, detail="Not your device")
    caps = body.get("capabilities")
    if not isinstance(caps, dict):
        raise HTTPException(status_code=422, detail="capabilities must be an object")
    encoded = json.dumps(caps)
    if len(encoded) > 8000:
        raise HTTPException(status_code=422, detail="capabilities too large")
    now = datetime.now().isoformat()
    session.add(
        CapabilityInventory(
            device_key=device.device_key,
            capabilities=encoded,
            esphome_version=body.get("esphome_version") or device.esphome_version,
            observed_at=now,
        )
    )
    device.capabilities = encoded
    device.esphome_version = body.get("esphome_version") or device.esphome_version
    session.add(device)
    session.commit()
    session.refresh(device)
    return _device_to_read(device)


# The account export and restore (docs/ACCOUNT_EXPORT.md): internal routes the gateway calls.
from services.identity import account_export as _account_export  # noqa: E402

app.include_router(_account_export.build_router(get_session, require_internal, _audit))


# The household's MailCow connection and the mailboxes linked through it.
from services.identity import mail_setup as _mail_setup  # noqa: E402

app.include_router(_mail_setup.build_router(get_session, require_api_key, require_internal, _audit))


# The household's Audiobookshelf connection, saved once by an administrator.
from services.identity import abs_setup as _abs_setup  # noqa: E402

app.include_router(_abs_setup.build_router(get_session, require_api_key, require_internal, _audit))

# The household's Chamilo LMS connection, saved once by an administrator.
from services.identity import chamilo_setup as _chamilo_setup  # noqa: E402

app.include_router(_chamilo_setup.build_router(get_session, require_api_key, require_internal, _audit))

# --- Mail accounts (generic IMAP/SMTP, per-user) ---------------------------------

def _mail_account_read(row: UserMailAccount) -> MailAccountRead:
    return MailAccountRead(
        id=row.id,
        username=row.username,
        label=row.label or "",
        provider=row.provider or "generic_imap",
        from_address=row.from_address or "",
        imap_host=row.imap_host or "",
        imap_port=row.imap_port or 993,
        imap_tls=bool(row.imap_tls),
        imap_user=row.imap_user or "",
        smtp_host=row.smtp_host or "",
        smtp_port=row.smtp_port or 587,
        smtp_tls=bool(row.smtp_tls),
        smtp_user=row.smtp_user or "",
        dav_url=row.dav_url or "",
        has_imap_pass=bool(row.imap_pass_enc),
        has_smtp_pass=bool(row.smtp_pass_enc),
        created_at=row.created_at or "",
    )


@app.get("/api/mail/accounts")
def list_my_mail_accounts(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    rows = session.exec(
        select(UserMailAccount).where(UserMailAccount.username == user.username).order_by(UserMailAccount.id)
    ).all()
    return [_mail_account_read(r) for r in rows]


@app.post("/api/mail/accounts")
def create_my_mail_account(
    body: MailAccountCreate,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    _require_active_account(user)
    row = UserMailAccount(
        username=user.username,
        label=(body.label or "").strip(),
        provider="generic_imap",
        from_address=(body.from_address or "").strip(),
        imap_host=(body.imap_host or "").strip(),
        imap_port=int(body.imap_port or 993),
        imap_tls=bool(body.imap_tls),
        imap_user=(body.imap_user or "").strip(),
        imap_pass_enc=encrypt(body.imap_pass) if body.imap_pass else None,
        smtp_host=(body.smtp_host or "").strip(),
        smtp_port=int(body.smtp_port or 587),
        smtp_tls=bool(body.smtp_tls),
        smtp_user=(body.smtp_user or "").strip(),
        smtp_pass_enc=encrypt(body.smtp_pass) if body.smtp_pass else None,
        dav_url=(body.dav_url or "").strip(),
    )
    if not row.imap_host or not row.imap_user or not row.imap_pass_enc:
        raise HTTPException(status_code=422, detail="imap_host, imap_user, and imap_pass are required")
    session.add(row)
    session.commit()
    session.refresh(row)
    _audit(
        request,
        session,
        "mail_account.create",
        user.username,
        actor=user,
        before={},
        after={"id": row.id, "label": row.label, "imap_host": row.imap_host},
    )
    return _mail_account_read(row)


@app.patch("/api/mail/accounts/{account_id}")
def update_my_mail_account(
    account_id: int,
    body: MailAccountUpdate,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    _require_active_account(user)
    row = session.get(UserMailAccount, account_id)
    if not row or row.username != user.username:
        raise HTTPException(status_code=404, detail="Mail account not found")
    data = body.model_dump(exclude_unset=True)
    before = {"id": row.id, "label": row.label}
    for field in ("label", "from_address", "imap_host", "imap_user", "smtp_host", "smtp_user", "dav_url"):
        if field in data and data[field] is not None:
            setattr(row, field, str(data[field]).strip())
    for field in ("imap_port", "smtp_port"):
        if field in data and data[field] is not None:
            setattr(row, field, int(data[field]))
    for field in ("imap_tls", "smtp_tls"):
        if field in data and data[field] is not None:
            setattr(row, field, bool(data[field]))
    if data.get("imap_pass"):
        row.imap_pass_enc = encrypt(str(data["imap_pass"]))
    if data.get("smtp_pass"):
        row.smtp_pass_enc = encrypt(str(data["smtp_pass"]))
    if not row.imap_host or not row.imap_user or not row.imap_pass_enc:
        raise HTTPException(status_code=422, detail="imap_host, imap_user, and imap_pass are required")
    session.add(row)
    session.commit()
    session.refresh(row)
    _audit(
        request,
        session,
        "mail_account.update",
        user.username,
        actor=user,
        before=before,
        after={"id": row.id, "label": row.label},
    )
    return _mail_account_read(row)


@app.delete("/api/mail/accounts/{account_id}")
def delete_my_mail_account(
    account_id: int,
    request: Request,
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    row = session.get(UserMailAccount, account_id)
    if not row or row.username != user.username:
        raise HTTPException(status_code=404, detail="Mail account not found")
    session.delete(row)
    session.commit()
    _audit(
        request,
        session,
        "mail_account.delete",
        user.username,
        actor=user,
        before={"id": account_id, "label": row.label},
        after={},
    )
    return {"status": "ok"}


@app.get("/internal/mail/accounts/{username}")
def internal_mail_accounts(username: str, session: Session = Depends(get_session), _: None = Depends(require_internal)):
    user = session.exec(select(User).where(User.username == username.lower().strip())).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    rows = session.exec(
        select(UserMailAccount).where(UserMailAccount.username == user.username).order_by(UserMailAccount.id)
    ).all()
    accounts = []
    if (user.mail_user or "").strip() and user.mail_pass_enc:
        accounts.append(
            {
                "id": "primary",
                "label": "MailCow",
                "provider": "mailcow",
                "from_address": (user.mailcow_address or user.mail_user or "").strip(),
                "imap_user": (user.mail_user or "").strip(),
            }
        )
    for r in rows:
        accounts.append(
            {
                "id": str(r.id),
                "label": r.label or r.imap_user or "IMAP account",
                "provider": r.provider or "generic_imap",
                "from_address": (r.from_address or r.imap_user or "").strip(),
                "imap_user": r.imap_user or "",
                "imap_host": r.imap_host or "",
                "imap_port": int(r.imap_port or 993),
                "imap_tls": bool(r.imap_tls),
                "smtp_host": r.smtp_host or "",
                "smtp_port": int(r.smtp_port or 587),
                "smtp_tls": bool(r.smtp_tls),
                "smtp_user": r.smtp_user or "",
                "dav_url": r.dav_url or "",
            }
        )
    return {"accounts": accounts}


@app.get("/internal/mail/accounts/{username}/{account_id}")
def internal_mail_account_resolve(
    username: str,
    account_id: str,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    user = session.exec(select(User).where(User.username == username.lower().strip())).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if account_id == "primary":
        if not (user.mail_user or "").strip() or not user.mail_pass_enc:
            raise HTTPException(status_code=404, detail="Mail account not found")
        return {
            "id": "primary",
            "provider": "mailcow",
            "username": user.username,
            "from_address": (user.mailcow_address or user.mail_user or "").strip(),
            "imap_host": "",
            "imap_port": 0,
            "imap_tls": True,
            "imap_user": (user.mail_user or "").strip(),
            "imap_pass": decrypt(user.mail_pass_enc) if user.mail_pass_enc else "",
            "smtp_host": "",
            "smtp_port": 0,
            "smtp_tls": False,
            "smtp_user": (user.mail_user or "").strip(),
            "smtp_pass": decrypt(user.mail_pass_enc) if user.mail_pass_enc else "",
            "use_global_settings": True,
        }
    try:
        aid = int(account_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Mail account not found") from None
    row = session.get(UserMailAccount, aid)
    if not row or row.username != user.username:
        raise HTTPException(status_code=404, detail="Mail account not found")
    return {
        "id": str(row.id),
        "provider": row.provider or "generic_imap",
        "username": user.username,
        "from_address": (row.from_address or row.imap_user or "").strip(),
        "imap_host": row.imap_host or "",
        "imap_port": int(row.imap_port or 993),
        "imap_tls": bool(row.imap_tls),
        "imap_user": row.imap_user or "",
        "imap_pass": decrypt(row.imap_pass_enc) if row.imap_pass_enc else "",
        "smtp_host": row.smtp_host or "",
        "smtp_port": int(row.smtp_port or 587),
        "smtp_tls": bool(row.smtp_tls),
        "smtp_user": row.smtp_user or "",
        "smtp_pass": decrypt(row.smtp_pass_enc) if row.smtp_pass_enc else "",
        "dav_url": row.dav_url or "",
        "use_global_settings": False,
    }

# --- Writing voice (per-person style profile) ---------------------------------

WRITING_VOICE_MAX = 800


def _writing_voice_refused(user: User) -> None:
    """Shared household or default logins have no personal writing voice."""
    if household_account.is_household(user) or _is_system_default_user(user):
        raise HTTPException(status_code=403, detail="This feature is not available for this account")


def _writing_voice_row(session: Session, username: str) -> UserWritingVoice | None:
    return session.exec(select(UserWritingVoice).where(UserWritingVoice.username == username)).first()


@app.get("/api/writing-voice")
def get_writing_voice(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    _require_active_account(user)
    _writing_voice_refused(user)
    row = _writing_voice_row(session, user.username)
    if row is None:
        return {"enabled": False, "description": ""}
    return {"enabled": bool(row.enabled), "description": row.description or ""}


@app.put("/api/writing-voice")
def put_writing_voice(
    body: dict[str, Any],
    session: Session = Depends(get_session),
    user: User = Depends(require_api_key),
):
    _require_active_account(user)
    _writing_voice_refused(user)
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="Invalid payload")
    enabled = body.get("enabled")
    description = body.get("description")
    if not isinstance(enabled, bool):
        raise HTTPException(status_code=422, detail="enabled must be true or false")
    if not isinstance(description, str):
        raise HTTPException(status_code=422, detail="description must be text")
    description = description.strip()
    if len(description) > WRITING_VOICE_MAX:
        raise HTTPException(status_code=422, detail=f"The description is too long (max {WRITING_VOICE_MAX} characters)")
    row = _writing_voice_row(session, user.username)
    if row is None:
        row = UserWritingVoice(username=user.username, enabled=enabled, description=description)
        session.add(row)
    else:
        row.enabled = enabled
        row.description = description
        session.add(row)
    session.commit()
    return {"enabled": bool(row.enabled), "description": row.description or ""}


@app.delete("/api/writing-voice")
def delete_writing_voice(session: Session = Depends(get_session), user: User = Depends(require_api_key)):
    _require_active_account(user)
    _writing_voice_refused(user)
    row = _writing_voice_row(session, user.username)
    if row is not None:
        session.delete(row)
        session.commit()
    return {"ok": True}


@app.get("/api/internal/writing-voice")
def internal_get_writing_voice(
    username: str,
    session: Session = Depends(get_session),
    _: None = Depends(require_internal),
):
    """Internal: the caller's writing voice for local writing help (no secrets, no other user)."""
    name = (username or "").strip().lower()
    if not name:
        raise HTTPException(status_code=400, detail="username is required")
    user = session.exec(select(User).where(User.username == name)).first()
    if not user:
        return {"enabled": False, "description": ""}
    # The household/default account has no personal voice.
    if household_account.is_household(user) or _is_system_default_user(user):
        return {"enabled": False, "description": ""}
    row = _writing_voice_row(session, name)
    if row is None or not row.enabled:
        return {"enabled": False, "description": ""}
    desc = (row.description or "").strip()
    if not desc:
        return {"enabled": False, "description": ""}
    return {"enabled": True, "description": desc[:WRITING_VOICE_MAX]}
