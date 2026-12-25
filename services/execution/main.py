# services/execution/main.py
import asyncio
import base64
import functools
import hashlib
import json
import logging
import os
import re
import secrets
import threading
import time
import traceback
import warnings
from contextlib import asynccontextmanager, suppress
from datetime import date as date_cls
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import aiohttp
from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from urllib3.exceptions import InsecureRequestWarning

from services.common import task_permissions
from services.common.http import get_client
from services.common.logging_utils import warn_periodically
from services.common.secrets import secret_matches
from services.config import (
    IDENTITY_SVC_URL,
    INTERNAL_SECRET,
    TEMP_MEDIA_DIR,
)

# Now import everything from sibling modules
from services.execution import (
    alarm_delivery,
    alarm_loops,
    announce_clips,
    device_registry,
    ha_client,
    ha_health,
    hardware_router,
    photo_albums,
    photo_marks,
    photo_uploads,
    photos,
    routines,
)
from services.execution.announce_handlers import (
    detect_tv_type as _detect_tv_type,
)
from services.execution.announce_handlers import (
    real_playing,
    reopen_app,
    room_alternative,
    screen_in_use,
    show_screen_notice,
)
from services.execution.artifacts import artifact_name, create_artifact
from services.execution.handlers import (
    activity_feed,
    alarm_content,
    audiobookshelf,
    bible,
    browser,
    calendar,
    calibre,
    chores,
    climate,
    composite,
    diagnostics,
    drop_in,
    esphome,
    game_nights,
    groups,
    household_meetings,
    learning,
    light,
    meal_plan,
    media,
    night_light,
    note,
    recipe_import,
    redis_inspect,
    security,
    storage,
    talk,
    timer,
    vacuum,
    video,
    workspace,
)
from services.execution.handlers import deployment as deployment_handler
from services.execution.handlers import docker_logs as docker_logs_handler
from services.execution.handlers import gh as gh_handler
from services.execution.handlers import git as git_handler
from services.execution.handlers import ha_config as ha_config_handler
from services.execution.handlers import llm_status as llm_status_handler
from services.execution.handlers import todo_list as todo_list_handler
from services.execution.handlers import volumes as volume_handler
from services.execution.handlers.telemetry import power_watts
from services.execution.media_links import media_file_url
from services.execution.media_playback_service import LOCAL_PLAYER_ALIASES, MediaPlaybackService
from services.execution.schemas import (
    ActivityRequest,
    AnnouncementRequest,
    AudiobookRegenerateRequest,
    AudiobookshelfRequest,
    BibleRequest,
    BrowserAutomationRequest,
    CalendarRequest,
    CalibreRequest,
    ChoreRequest,
    CodeSearchRequest,
    DeploymentRequest,
    DiagnosticRequest,
    DiscoverySyncRequest,
    DockerComposeRequest,
    DockerLogsRequest,
    DocumentBroadcastRequest,
    EntitySearchRequest,
    EsphomePairRequest,
    EsphomeRequest,
    ExecutionLogRequest,
    ExecutionResult,
    GameNightRequest,
    GhRequest,
    GitOperationRequest,
    HAConfigRequest,
    HAServiceRequest,
    HomeEventsQueryRequest,
    HouseholdMeetingRequest,
    IdentityManageRequest,
    IdentityRequest,
    ImageEditInlineRequest,
    ImageEditRequest,
    LightControlRequest,
    LightsControlRequest,
    ListVoicesRequest,
    LLMInfoRequest,
    LlmRuntimeStatusQuery,
    LogbookRequest,
    MealPlanRequest,
    MediaPlayRequest,
    MediaStateSyncRequest,
    MediaStatusRequest,
    MediaTransportRequest,
    MultiFileEditRequest,
    NetworkDeviceScanRequest,
    NightLightRequest,
    NightModeRequest,
    NoteRequest,
    OcrRequest,
    PhotoFileRequest,
    PhotoMarkRequest,
    PhotoShareRequest,
    PhotoAlbumCreateRequest,
    PhotoAlbumAddRequest,
    PhotoAlbumRemoveRequest,
    PhotoAlbumRenameRequest,
    PhotoAlbumDeleteRequest,
    PhotoAlbumsListRequest,
    PhotosKnownRequest,
    PhotosRequest,
    PhotoStoriesRequest,
    PhotoUnhideRequest,
    PhotoUploadRequest,
    PodcastRenderRequest,
    RecipeRequest,
    RedisInspectRequest,
    ResolveStreamRequest,
    SpeakerIdentifyRequest,
    StorageFileReadRequest,
    StorageFileWriteRequest,
    StorageTextToAudioRequest,
    SystemLearningRequest,
    TalkFileRequest,
    TalkRequest,
    TimerRequest,
    TodoListRequest,
    TTSRequest,
    TVCastRequest,
    UserContext,
    VacuumRequest,
    VideoPlayRequest,
    VolumeInventoryRequest,
    WebReadRequest,
    WebScraperRequest,
    WebSearchRequest,
    WorkspaceBrowseRequest,
    WorkspaceFilePatchRequest,
    WorkspaceFileReadRequest,
    WorkspaceFileWriteRequest,
    WorkspaceLintRequest,
    WorkspaceListRequest,
    WorkspaceSearchRequest,
    WorkspaceShellRequest,
)
from services.execution.schemas_groups import (
    LightClusterRequest,
    LightPatternRequest,
    MediaGroupRequest,
)
from services.execution.tts import text_to_speech as _text_to_speech
from services.shared.info_endpoint import info_router
from services.shared.rag_client import push_telemetry_alert

# Suppress InsecureRequestWarning for internal self-signed certs (homelab)
warnings.filterwarnings("ignore", category=InsecureRequestWarning)

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] [%(name)s] %(message)s')
log = logging.getLogger("execution")

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("execution")
_BACKGROUND_TASKS: set[asyncio.Task] = set()

# Expose for test mocking
text_to_speech = _text_to_speech
detect_tv_type = _detect_tv_type

async def resolve_internal_user(user_id: int | None = None, rag_user: str | None = None) -> dict[str, Any] | None:
    """Query Identity Service for full user credentials using internal secret.

    If called with a single positional arg, auto-detect: int -> user_id param, str -> rag_user param.
    """
    payload: dict[str, Any] = {}
    if user_id is not None:
        payload["user_id"] = user_id
    if rag_user is not None:
        payload["rag_user"] = rag_user
    try:
        async with get_client() as client:
            resp = await client.post(
                f"{IDENTITY_SVC_URL}/api/resolve",
                json=payload,
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=5.0),
            )
            if resp.status == 200:
                return await resp.json()
    except Exception as e:
        sample_user = user_id if user_id is not None else rag_user
        log.error(f"Failed to resolve internal user {sample_user}: {e}")
    return None


#: Who speaks when no voice was recognised. Identity keeps no account for it.
HOUSEHOLD_USER = "household"


async def resolve_household() -> dict[str, Any] | None:
    """The limited default user: the household's shared services, without admin rights or personal accounts."""
    try:
        async with get_client() as client:
            resp = await client.post(
                f"{IDENTITY_SVC_URL}/api/resolve", json={"household": True},
                headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=5.0),
            )
            if resp.status == 200:
                return await resp.json()
    except Exception as e:
        log.error("Failed to resolve the household: %s", e)
    return None


async def resolve_first_user() -> dict[str, Any] | None:
    """Resolve the first (ID=1) user in the system (the system default).

    Only for system-level callers that have no user of their own (background
    workers, discovery sweeps). Never use it to fill in a missing credential for
    a *named* user; that would silently borrow another person's services.
    """
    return await resolve_internal_user(user_id=1)


class ServiceNotConfiguredError(RuntimeError):
    """A caller has no usable credentials for the service it asked for.

    Raised instead of falling back to the system default user: whether a user may
    borrow the shared credentials is decided per service in Identity
    (`UserCredentialShare`, see docs/PER_USER_CREDENTIALS.md), so by the time a
    request reaches the execution service a missing credential means "absent".
    """

async def require_internal(request: Request, x_internal_secret: str = Header(None)):
    if request.url.path == "/health" or request.url.path.startswith("/media/"):
        return

    expected_secret = os.getenv("INTERNAL_SECRET", INTERNAL_SECRET)
    if not x_internal_secret or not (
        secret_matches(x_internal_secret, expected_secret)
        or (INTERNAL_SECRET and secret_matches(x_internal_secret, INTERNAL_SECRET))
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")


async def require_task(request: Request):
    """Whether the roles of the person in ``user_context`` allow this (services/common/task_permissions.py)."""
    path = request.url.path
    if request.method == "GET" or not path.startswith("/execute/"):
        return
    if "json" not in request.headers.get("content-type", ""):
        return
    try:
        body = await request.json()
    except ValueError:
        return  # the route answers a body it cannot read
    ctx = body.get("user_context") if isinstance(body, dict) else None
    if not isinstance(ctx, dict) or not ctx.get("user"):
        return
    task = task_permissions.task_of(path, body)
    refusal = task_permissions.refusal(ctx["user"], ctx.get("is_admin") is True, ctx.get("permissions"), task)
    if refusal:
        log.info("[tasks] %s (%s) refused for user=%s", path, task, ctx["user"])
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=refusal)


async def _check_internal_secret(x_internal_secret: str | None):
    """Simple secret check for endpoints without Request dependency."""
    expected_secret = os.getenv("INTERNAL_SECRET", INTERNAL_SECRET)
    if not x_internal_secret or not (
        secret_matches(x_internal_secret, expected_secret)
        or (INTERNAL_SECRET and secret_matches(x_internal_secret, INTERNAL_SECRET))
    ):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Forbidden")


# App

async def _process_announce_outbox_once() -> dict[str, Any]:
    """Retry due announcement outbox entries using the stored original payload."""
    from redis.asyncio import Redis

    from services.common import notify
    from services.common import quiet_hours as qh
    from services.common.http import get_client
    from services.config import REDIS_URL as _OUTBOX_REDIS_URL
    from services.execution import announce_outbox as outbox
    from services.execution import announce_targets as at

    r = Redis.from_url(_OUTBOX_REDIS_URL, decode_responses=True)
    try:
        try:
            async with get_client() as client:
                settings = await qh.fetch_settings(client)
        except Exception as e:
            log.info(f"[announce_outbox] quiet-hours settings unavailable: {e}")
            settings = qh.cached_settings() or {}

        async def retry_one(_aid: str, target: dict[str, Any], entry: dict[str, Any]) -> bool:
            emergency_bypass = bool((entry or {}).get("emergency_bypass"))
            payload = (entry or {}).get("payload") or {}
            ctx_data = payload.get("user_context") or {}
            person = str(payload.get("user") or ctx_data.get("user") or "").strip() or None
            room = str(target.get("room") or payload.get("room") or "").strip() or None
            # Honor quiet hours on retry: never speak aloud during quiet hours.
            if qh.is_quiet_hours(settings=settings, person=person, room=room,
                                 emergency_bypass=emergency_bypass):
                raise outbox.RetryDeferred("quiet hours")
            if not str(payload.get("message") or "").strip():
                # Legacy/invalid entry: nothing to replay.
                return False
            try:
                ctx = UserContext(**ctx_data) if isinstance(ctx_data, dict) and ctx_data else UserContext(user=person or "")
            except Exception:
                ctx = UserContext(user=person or "")
            req = AnnouncementRequest(
                user_context=ctx,
                entity_id=str(target.get("entity_id") or ""),
                message=str(payload.get("message") or ""),
                voice=payload.get("voice"),
                tts_engine=payload.get("tts_engine"),
                volume=payload.get("volume"),
                emergency_bypass=emergency_bypass,
            )
            try:
                res = await _announce_one(req)
            except Exception as e:
                log.info(f"[announce_outbox] retry announce failed: {e}")
                return False
            return getattr(res, "status", None) == "SUCCESS"

        async def deliver_digest(_aid: str, missed_targets: list[dict[str, Any]], emergency_bypass: bool) -> None:
            # Respect quiet hours for the digest too (unless emergency).
            if not emergency_bypass and qh.is_quiet_hours(settings=settings):
                raise outbox.RetryDeferred("quiet hours: digest deferred")
            names = [t.get("label") for t in missed_targets if t.get("label")]
            body = ("Announcement could not play on " + at._join(names) + "."
                    if names else "Announcement could not play on any of the requested speakers.")
            await notify.send(notify.notice(
                "@admins", "home", "Announcement not delivered", body,
                link=notify.link("family", tab="announce"),
                audience="parents",
            ))

        return await outbox.process_outbox(r, retry_one=retry_one, deliver_digest=deliver_digest)
    finally:
        await r.aclose()


async def announce_outbox_loop(interval_seconds: int = 60) -> None:
    """Periodically retry missed announcement targets (bounded, best effort)."""
    log.info("[announce_outbox] loop starting (interval=%ss)", interval_seconds)
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            await _process_announce_outbox_once()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.warning("[announce_outbox] loop error: %s", e)

async def telemetry_ingestion_loop(interval_seconds: int = 60):
    """Background task: periodically read each enrolled power/energy entity's
    current HA state and ingest it as a telemetry snapshot, so the Energy
    Insights dashboard reflects *live* usage instead of stale manual data.

    Resilient by design: any single failure (HA down, bad entity, identity
    error) is caught per-entity and the loop keeps running.
    """
    from services import config as _config

    if not _config.any_home_hub():
        # Neither home integration is set up; the lifespan said so once. Nothing to poll.
        return
    log.info("[telemetry] ingestion loop starting (interval=%ss)", interval_seconds)
    # Throttle telemetry->RAG alert pushes (once per entity per 10 minutes).
    _alert_last: dict[str, float] = {}
    while True:
        try:
            await asyncio.sleep(interval_seconds)
            # The system account (user 1) may still hold an HA login; without
            # one the hub's own login reads the enrolled sensors (household data).
            creds = await resolve_internal_user(user_id=1)
            ha_url, ha_token = hardware_router.hub_pair(creds or {})
            if not ha_url or not ha_token:
                warn_periodically(log, "execution.telemetry_no_hub",
                                  "[telemetry] %s", hardware_router.NO_HUB_MESSAGE)
                continue

            # Fetch enrollments (those flagged for power tracking)
            try:
                async with get_client() as session, session.get(
                    f"{IDENTITY_SVC_URL}/api/telemetry/enroll",
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=10),
                ) as resp:
                    if resp.status != 200:
                        continue
                    enroll_data = await resp.json()
            except Exception as ex:
                log.warning(f"[telemetry] could not fetch enrollments: {ex}")
                continue

            enrollments = enroll_data.get("enrollments", [])
            power_enrollments = [e for e in enrollments if e.get("power_tracking")]
            # Outdoor conditions ride along on every snapshot (docs/WEATHER.md);
            # the weather loop keeps the cache warm, so this is a Redis read.
            outdoor: dict[str, Any] = {}
            if power_enrollments:
                try:
                    from services.execution.weather import STALE_KEEP_S, home_forecast

                    fc = await home_forecast(max_age_s=STALE_KEEP_S)
                    cur = (fc or {}).get("current") or {}
                    if cur.get("temp") is not None:
                        outdoor = {"outdoor_temp": cur["temp"], "weather": cur.get("icon")}
                except Exception as ex:
                    log.debug(f"[telemetry] no outdoor reading: {ex}")

            for e in power_enrollments:
                entity_id = e.get("entity_id")
                power_attr = e.get("power_attribute")
                if not entity_id:
                    continue
                try:
                    state = await ha_client.get_state(ha_url, ha_token, entity_id, account="system account")
                    if not state:
                        continue
                    raw = state.get("state")
                    is_available = raw not in (None, "unavailable", "unknown", "none", "")
                    power_w = power_watts(state, power_attr)
                    snapshot = {
                        "entity_id": entity_id,
                        "power_w": power_w,
                        "is_available": is_available,
                        "state": raw,
                        "source": "ha-poll",
                        **outdoor,
                    }
                    # Best-effort: when a tracked device goes unavailable, push a
                    # semantic telemetry alert into RAG for recall (Section 6).
                    now_ts = time.time()
                    if not is_available and (now_ts - _alert_last.get(entity_id, 0.0)) > 600:
                        _alert_last[entity_id] = now_ts
                        task = asyncio.ensure_future(
                            push_telemetry_alert(
                                entity_id,
                                "availability_loss",
                                "medium",
                                f"Telemetry Alert: {entity_id} became unavailable at "
                                f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}.",
                                user_id="default",
                            )
                        )
                        _BACKGROUND_TASKS.add(task)
                        task.add_done_callback(_BACKGROUND_TASKS.discard)
                    async with get_client() as session, session.post(
                        f"{IDENTITY_SVC_URL}/api/telemetry/snapshot",
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                        json=snapshot,
                        timeout=aiohttp.ClientTimeout(total=10),
                    ) as resp:
                        if resp.status != 200:
                            log.warning(f"[telemetry] snapshot ingest failed for {entity_id}: {resp.status}")
                except Exception as ex:
                    log.warning(f"[telemetry] failed to ingest {entity_id}: {ex}")
        except asyncio.CancelledError:
            log.info("[telemetry] ingestion loop cancelled")
            break
        except Exception as ex:
            log.error(f"[telemetry] ingestion loop error: {ex}")


def _kokoro_model_files() -> list[tuple[str, str]]:
    """The three files the Kokoro engine needs, and where each one comes from.

    One list for both the startup fetch and the download route. They drifted
    once already, and the file that fell out of both was the phoneme vocabulary
    pykokoro 0.10 made mandatory, so a download that reported success left an
    engine that could not load.
    """
    from services.execution.tts import KOKORO_CONFIG_FILENAME

    release = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
    return [
        ("kokoro-v1.0.onnx", f"{release}/kokoro-v1.0.onnx"),
        ("voices-v1.0.bin", f"{release}/voices-v1.0.bin"),
        (
            KOKORO_CONFIG_FILENAME,
            "https://github.com/buchwandler/kokoro-onnx-models/releases/download/"
            "model-files-v1.0-timestamped-r4/vocab-v1.0.json",
        ),
    ]


def _download_kokoro_files() -> tuple[list[str], list[str]]:
    """Fetch any missing Kokoro file into MODELS_DIR.

    Returns ``(results, failures)``. A failed curl leaves a truncated file
    behind, so the partial is removed rather than left to be mistaken for a
    finished download on the next run.
    """
    import subprocess

    from services.config import MODELS_DIR

    os.makedirs(MODELS_DIR, exist_ok=True)
    results: list[str] = []
    failures: list[str] = []
    for filename, url in _kokoro_model_files():
        path = os.path.join(MODELS_DIR, filename)
        if os.path.exists(path):
            results.append(f"{filename} already exists.")
            continue
        try:
            subprocess.run(
                ["curl", "-L", "--fail", "-o", path, url],
                check=True,
                capture_output=True,
                timeout=900,
            )
            results.append(f"Successfully downloaded {filename}")
        except Exception as e:
            if os.path.exists(path):
                with suppress(OSError):
                    os.remove(path)
            detail = f"Failed to download {filename}: {e}"
            results.append(detail)
            failures.append(detail)
    return results, failures


async def _stop_background(tasks) -> None:
    """Cancel background loops and wait for each, without letting their
    CancelledError (a BaseException) abort the rest of shutdown."""
    for task in tasks:
        task.cancel()
    for task in tasks:
        with suppress(Exception, asyncio.CancelledError):
            await task


def _sync_execution_runtime_config() -> None:
    """Propagate Identity-resolved settings from ``services.config`` to execution modules."""
    from services import config as cfg
    from services.execution import esphome_client, piper_tts, wyoming_stt
    from services.execution.handlers import note as note_handler
    from services.execution.handlers import podcast as podcast_handler

    esphome_client.JARVIS_HOST = cfg.JARVIS_HOST
    podcast_handler.ALPACA_WEB_URL = str(cfg.ALPACA_WEB_URL or "").rstrip("/")
    if cfg.LOCAL_NOTES_ROOT:
        note_handler.LOCAL_NOTES_ROOT = cfg.LOCAL_NOTES_ROOT
    wyoming_stt.refresh_from_runtime_config()
    piper_tts.refresh_from_runtime_config()


async def _resolve_default_github_token() -> str:
    """Resolve the household default user's GitHub token from Identity, else env."""
    from services import config as cfg

    if cfg.IDENTITY_SVC_URL and cfg.INTERNAL_SECRET:
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as client,
                client.post(
                    f"{cfg.IDENTITY_SVC_URL.rstrip('/')}/api/resolve",
                    json={"user_id": 1},
                    headers={"X-Internal-Secret": cfg.INTERNAL_SECRET},
                ) as resp,
            ):
                if resp.status == 200:
                    data = await resp.json(content_type=None)
                    tok = (data.get("github_token") or "").strip() if isinstance(data, dict) else ""
                    if tok:
                        return tok
        except Exception as e:
            log.warning("Failed to resolve default GitHub token from Identity: %s", e)
    return (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()


@asynccontextmanager
async def lifespan(app: FastAPI):
    import subprocess  # always available for startup shell setup (gh auth, git config)

    # Resolve runtime config from Identity service. Bounded: identity can be away
    # (an update swapping it), and while lifespan startup runs this service does
    # not answer /health at all. If it is not back yet, keep serving on the .env
    # seed values, report degraded, and keep retrying until it is.
    from services.config import keep_resolving_runtime_config, resolve_runtime_config
    config_task = None
    if await resolve_runtime_config(max_retries=2, retry_delay=2.0, timeout=5.0):
        _sync_execution_runtime_config()
    else:
        async def _keep_and_sync():
            await keep_resolving_runtime_config()
            _sync_execution_runtime_config()

        config_task = asyncio.create_task(_keep_and_sync())

    # Household time zone: logged once with its source; unset is reported and
    # each feature that needs it fails with the same message.
    from services.common import household_tz
    await household_tz.startup("execution")

    log.info("Execution Bridge starting up.")
    # Auto-download Kokoro models if missing
    from services.config import MODELS_DIR
    os.makedirs(MODELS_DIR, exist_ok=True)
    if not all(
        os.path.exists(os.path.join(MODELS_DIR, name))
        for name, _ in _kokoro_model_files()
    ):
        log.info("Downloading default Kokoro TTS models...")
        results, failures = _download_kokoro_files()
        for line in results:
            log.info(f"[tts] {line}")
        if failures:
            log.error(f"Failed to auto-download Kokoro models: {'; '.join(failures)}")
        else:
            log.info("Kokoro models downloaded successfully.")

    # Start FastAPI media server on port 8888 for external access
    # Uses FileResponse (same as main branch) for proper HTTP Range support
    def run_media_server():
        import threading

        import uvicorn

        media_app = create_media_server_app()

        def _run():
            uvicorn.run(media_app, host="0.0.0.0", port=8888, log_level="warning")

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        log.info("Media server (FastAPI) running on port 8888")
        return thread

    media_server: threading.Thread = run_media_server()

    # Optional home integrations (services.config.integrations): one line naming what is off;
    # the loops that need a home hub return at once without one, and nothing retries.
    from services import config as _config

    _off = [name for name, on in _config.integrations().items() if not on]
    if not _config.any_home_hub():
        log.info("No home hub is set up (HomeHub and Home Assistant are off): energy telemetry "
                 "and home notices are not running.")
    elif _off:
        log.info("Integrations off, never contacted: %s", ", ".join(_off))

    # Background telemetry ingestion (live Energy Insights usage)
    telemetry_task = asyncio.create_task(telemetry_ingestion_loop())

    # Periodically delete generated videos / stale TTS files (BUG-32)
    prune_task = asyncio.create_task(temp_media_prune_loop())

    # Paired watches' glance line: who is driving home, and how long they are out
    from services.execution.watch_glance import glance_loop
    glance_task = asyncio.create_task(glance_loop())

    # Leave-by reminders for calendar events with a location (drive time by road)
    from services.execution.leave_by import leave_by_loop
    leave_by_task = asyncio.create_task(leave_by_loop())
    # Phone reminders before calendar events, and Home Assistant home notices
    from services.execution.calendar_reminders import calendar_reminder_loop
    from services.execution.handlers.game_nights import game_night_loop
    from services.execution.home_alerts import home_alert_loop
    reminder_tasks = [asyncio.create_task(calendar_reminder_loop()), asyncio.create_task(home_alert_loop())]
    reminder_tasks.append(asyncio.create_task(game_night_loop()))
    # Open-Meteo forecast: weather reminders and the weather-vs-energy rollup
    from services.execution.weather import weather_loop
    reminder_tasks.append(asyncio.create_task(weather_loop()))
    reminder_tasks.append(asyncio.create_task(announce_outbox_loop()))
    if "PYTEST_CURRENT_TEST" not in os.environ:
        reminder_tasks.append(asyncio.create_task(routines.routine_fire_loop()))
    # Home Assistant's speech-to-text, passed through, recognising who speaks
    from services.execution.wyoming_stt import serve as serve_voice_stt
    voice_stt_task = asyncio.create_task(serve_voice_stt())
    # The household's names for Whisper's prompt, rebuilt from the integrations (stt_vocabulary.py)
    from services.execution.stt_vocabulary import refresh_loop as stt_vocabulary_loop
    stt_vocabulary_task = asyncio.create_task(stt_vocabulary_loop())

    # Start ESPresense BLE presence pipeline (E7: was never invoked)
    from services.config import REDIS_URL as _PRESENCE_REDIS_URL
    from services.execution.presence import init_presence_tracker
    _mqtt_host = os.getenv("MQTT_HOST")
    _mqtt_port = os.getenv("MQTT_PORT")
    if not _mqtt_host or not _mqtt_port:
        log.warning("MQTT_HOST/MQTT_PORT not set; presence tracker not started.")
    else:
        try:
            await init_presence_tracker(
                mqtt_host=_mqtt_host,
                mqtt_port=int(_mqtt_port),
                redis_url=_PRESENCE_REDIS_URL,
            )
            log.info("Presence tracker started (ESPresense MQTT -> Redis).")
        except Exception as _pe:
            log.warning(f"Presence tracker failed to start (non-fatal): {_pe}")

    # Configure GitHub CLI (gh) auth + git credential helper at startup so the
    # agent's workspace shells can push / manage repos without per-request token
    # plumbing. `gh` reads GH_TOKEN/GITHUB_TOKEN from the environment for API auth,
    # but an explicit `gh auth login --with-token` also wires up the git credential
    # helper used by raw `git push` over HTTPS, and makes `gh auth status` report a
    # logged-in state. This is the durable "proper" auth setup (survives restarts).
    try:
        _gh_tok = await _resolve_default_github_token()
        if _gh_tok:
            _gh_env = {**os.environ, "GH_PROMPT_DISABLED": "1"}
            # Raw `git push` (HTTPS) should use gh's credential helper.
            subprocess.run(
                ["git", "config", "--global", "credential.https://github.com.helper",
                 "!", "gh", "auth", "git-credential"],
                env=_gh_env, capture_output=True, text=True, timeout=30,
            )
            # Log gh in (idempotent; no-op if already authenticated).
            _login = subprocess.run(
                ["gh", "auth", "login", "--with-token"],
                input=_gh_tok, env=_gh_env, capture_output=True, text=True, timeout=30,
            )
            if _login.returncode == 0:
                log.info("GitHub CLI (gh) authenticated via GITHUB_TOKEN at startup.")
            elif "GITHUB_TOKEN environment variable is being used" in (_login.stderr or ""):
                log.info("GitHub CLI (gh) using GITHUB_TOKEN from environment for API auth and git credential helper.")
            else:
                log.warning(f"gh auth login returned {_login.returncode}: {_login.stderr[:200]}")
            # Sensible git identity so commits don't fail on missing user.name/email.
            for _k, _v in (("user.email", "raven@sharedllm.local"), ("user.name", "Raven")):
                _cur = subprocess.run(
                    ["git", "config", "--global", _k], env=_gh_env, capture_output=True, text=True, timeout=30,
                )
                if _cur.returncode != 0 or not _cur.stdout.strip():
                    subprocess.run(
                        ["git", "config", "--global", _k, _v], env=_gh_env, capture_output=True, text=True, timeout=30,
                    )
        else:
            log.info("No GITHUB_TOKEN/GH_TOKEN in environment; skipping gh auth setup.")
    except Exception as _e:
        log.warning(f"GitHub CLI startup auth setup failed (non-fatal): {_e}")

    yield
    # A cancelled task re-raises CancelledError (a BaseException, not an
    # Exception) when awaited; suppress(Exception) let it escape, so shutdown
    # failed ("Application shutdown failed. Exiting.") before stopping the rest,
    # and docker had to kill the container after its 10 s grace.
    background = [telemetry_task, prune_task, glance_task, leave_by_task, *reminder_tasks, voice_stt_task,
                  stt_vocabulary_task]
    if config_task is not None:
        background.append(config_task)
    await _stop_background(background)
    with suppress(Exception):
        from services.execution.presence import get_presence_tracker
        await get_presence_tracker().stop()
    media_server.join(timeout=5)
    with suppress(Exception):
        from services.execution.http_client import close_all_sessions
        await close_all_sessions()
    with suppress(Exception):
        from services.common.http import close_client
        await close_client()
    log.info("Execution Bridge shutting down.")



from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(
    title="SharedLLM Execution Bridge",
    version="1.1.0",
    lifespan=lifespan,
    dependencies=[Depends(require_internal), Depends(require_task)],
)

app.include_router(info_router)

from services.execution.weather import router as weather_router  # noqa: E402

app.include_router(weather_router)

from services.execution.voice_exposure import EntityNotExposed  # noqa: E402


@app.exception_handler(EntityNotExposed)
async def not_exposed_handler(request, exc):
    """Voice or chat asked for an entity the hub does not expose to them: a refusal Jarvis can say."""
    return JSONResponse(status_code=403, content={"status": "FAILURE", "message": str(exc),
                                                  "detail": str(exc), "service": "voice_exposure"})


@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    err_msg = f"Execution Error: {type(exc).__name__}: {exc!s}"
    log.error(f"{err_msg}\n{traceback.format_exc()}")
    return JSONResponse(
        status_code=500,
        # No traceback in the response. It goes to the log above; a caller is
        # another service or the app, and neither can act on our frame list -
        # all it does is hand out our file paths and internals.
        content={"status": "FAILURE", "message": err_msg, "service": "execution"}
    )


# Transient cache for locally-generated media (TTS announcements)
TEMP_AUDIO_CACHE: dict[str, bytes] = {}
# Persistent disk cache for TTS files (survives container restarts)
TEMP_AUDIO_DIR = os.path.join(TEMP_MEDIA_DIR, "tts")
os.makedirs(TEMP_AUDIO_DIR, exist_ok=True)
os.makedirs(TEMP_MEDIA_DIR, exist_ok=True)

# TTS clips are served straight from this map, so an unbounded dict slowly ate
# the container's memory. Keep the most recent clips only (BUG-32).
TEMP_AUDIO_CACHE_MAX_ENTRIES = 32
TEMP_AUDIO_CACHE_MAX_BYTES = 128 * 1024 * 1024
_TEMP_AUDIO_CACHE_BYTES = 0


def cache_temp_audio(media_id: str, audio_bytes: bytes) -> None:
    """Insert TTS audio into the in-memory cache, evicting the oldest clips."""
    global _TEMP_AUDIO_CACHE_BYTES
    previous = TEMP_AUDIO_CACHE.pop(media_id, None)
    if previous is not None:
        _TEMP_AUDIO_CACHE_BYTES -= len(previous)
    TEMP_AUDIO_CACHE[media_id] = audio_bytes
    _TEMP_AUDIO_CACHE_BYTES += len(audio_bytes)
    # Its real length, so an announcement waits for exactly this clip before restoring the speaker.
    announce_clips.remember(media_id, audio_bytes)
    while len(TEMP_AUDIO_CACHE) > 1 and (
        len(TEMP_AUDIO_CACHE) > TEMP_AUDIO_CACHE_MAX_ENTRIES
        or _TEMP_AUDIO_CACHE_BYTES > TEMP_AUDIO_CACHE_MAX_BYTES
    ):
        oldest_id = next(iter(TEMP_AUDIO_CACHE))
        evicted = TEMP_AUDIO_CACHE.pop(oldest_id)
        _TEMP_AUDIO_CACHE_BYTES -= len(evicted)


def get_temp_audio(media_id: str) -> bytes | None:
    """Return cached TTS audio, refreshing its place in the eviction order."""
    data = TEMP_AUDIO_CACHE.get(media_id)
    if data is not None:
        TEMP_AUDIO_CACHE.pop(media_id, None)
        TEMP_AUDIO_CACHE[media_id] = data
    return data


TEMP_MEDIA_MAX_AGE_SECONDS = 24 * 3600
TEMP_MEDIA_PRUNE_INTERVAL_SECONDS = 3600


def prune_temp_media(
    max_age_seconds: float = TEMP_MEDIA_MAX_AGE_SECONDS,
    now: float | None = None,
) -> list[str]:
    """Delete generated media older than ``max_age_seconds``.

    Downloaded videos and their stale partials pile up in TEMP_MEDIA_DIR; left
    alone they fill the disk (BUG-32). Only media suffixes are considered, so
    the yt-dlp cookie jar that lives in the same directory survives.
    """
    cutoff = (time.time() if now is None else now) - max_age_seconds
    removed: list[str] = []
    for directory in (TEMP_MEDIA_DIR, TEMP_AUDIO_DIR):
        try:
            names = os.listdir(directory)
        except OSError:
            continue
        for name in names:
            if not name.endswith((".mp4", ".mp4.part", ".wav")):
                continue
            path = os.path.join(directory, name)
            try:
                if os.path.getmtime(path) < cutoff:
                    os.remove(path)
                    removed.append(path)
            except OSError as exc:
                log.warning(f"[prune] Could not remove {path}: {exc}")
    return removed


async def temp_media_prune_loop() -> None:
    while True:
        try:
            removed = await asyncio.to_thread(prune_temp_media)
            if removed:
                log.info(f"[prune] Removed {len(removed)} stale temp media file(s)")
        except Exception as exc:
            log.warning(f"[prune] Temp media cleanup failed: {exc}")
        await asyncio.sleep(TEMP_MEDIA_PRUNE_INTERVAL_SECONDS)


async def serve_media_file(media_id: str, request: Request):
    """One media file for a device, behind the signed media token (``?user=&mt=``).

    Devices probe with HEAD and fetch with ``Range``: TTS clips answer a real
    ``206`` (``clip_response``) and files on disk go through Starlette's
    ``FileResponse``, which does the same. In-progress ``.part`` files ARE
    served (progressive playback) but only behind the same token.
    """
    from fastapi.responses import FileResponse

    from services.common.audio_clip import clip_response
    from services.shared.media_token import verify as verify_media_token

    # Auth first: signed media token is the only credential devices can present.
    mt = request.query_params.get("mt")
    user = request.query_params.get("user", "")
    if not mt or not verify_media_token(mt, user):
        raise HTTPException(status_code=403, detail="Signed media token required")

    if "/" in media_id or "\\" in media_id or ".." in media_id:
        raise HTTPException(status_code=404, detail="Media not found")

    head = request.method == "HEAD"
    wanted = request.headers.get("range")

    # TTS audio from memory cache, else from disk (.wav)
    cached_audio = get_temp_audio(media_id)
    if cached_audio is None:
        wav_path = os.path.join(TEMP_AUDIO_DIR, f"{media_id}.wav")
        if os.path.exists(wav_path):
            cached_audio = await asyncio.to_thread(_read_bytes, wav_path)
    if cached_audio is not None:
        return clip_response(cached_audio, "audio/wav", wanted, head=head)

    # Video files from disk (.mp4), then the .mp4.part of a download still in
    # progress (progressive playback must not wait for the full download).
    for suffix in (".mp4", ".mp4.part"):
        path = os.path.join(TEMP_MEDIA_DIR, f"{media_id}{suffix}")
        if os.path.exists(path):
            return FileResponse(path=path, media_type="video/mp4", headers={"Cache-Control": "no-cache"})

    raise HTTPException(status_code=404, detail="Media not found")


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def create_media_server_app():
    """Build the FastAPI app for the media file server (port 8888).

    Every request must carry a short-lived signed media token (Section 7.4):
    ``?user=<user>&mt=<token>``. In-progress ``.part`` files ARE served
    (progressive playback) but only behind the same token auth.
    """
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import FileResponse

    media_app = FastAPI(title="Media Server")

    @media_app.get("/media/{media_id}")
    @media_app.head("/media/{media_id}")
    async def serve_media(media_id: str, request: Request):  # pyright: ignore[reportUnusedFunction]
        return await serve_media_file(media_id, request)

    @media_app.get("/stage/{sid}/{name}")
    async def serve_stage_stream(sid: str, name: str):  # pyright: ignore[reportUnusedFunction]
        """Live TV-stage HLS (``stage_stream``). The random stream id is the credential."""
        from services.execution import stage_stream

        found = stage_stream.resolve_file(sid, name)
        if found is None:
            raise HTTPException(status_code=404, detail="Stream not found")
        path, media_type = found
        return FileResponse(path=str(path), media_type=media_type, headers={"Cache-Control": "no-cache"})

    return media_app


def get_public_host():
    """Resolve the public host for media URLs (for external device access)."""
    from services.config import EXECUTION_EXTERNAL_HOST
    env_host = EXECUTION_EXTERNAL_HOST
    if env_host:
        return env_host
    try:
        with open("docker-compose.yml") as f:
            for line in f:
                if "ai-server:" in line:
                    return line.split(":")[1].strip().strip('"').strip("'")
    except Exception:
        pass
    raise RuntimeError("EXECUTION_EXTERNAL_HOST is not set and no compose IP was discovered.")

#: Players that never publish the announcement's URL as their media_content_id: a TV (or the
#: player beside it) and an ESPHome satellite only say they are playing.
_STATE_ONLY_VERIFY = frozenset({"roku", "samsung", "webos", "android_tv", "bravia", "generic_tv",
                                "esphome", "music_assistant"})


async def verify_playback(ha_url: str, ha_token: str, entity_id: str, expected_media_url: str, timeout: int = 10, device_type: str = "unknown") -> dict[str, Any]:
    """Verify that a media player actually started playing the expected content.

    Proof is the player saying so, never a state it was already in:

    * any player whose ``media_content_id`` is the announcement's URL has it (playing, or idle
      again once a short clip has ended);
    * a Cast device or speaker must be ``playing`` with the URL;
    * a TV, a Music Assistant player and an ESPHome satellite must go to ``playing``. They do not
      publish the URL (the hub's ESPHome driver never does), and ``on`` or ``idle`` is what a TV
      reports whether or not anything played, so those no longer count.

    Returns dict with: verified (bool), state, media_content_id, app_name, detail
    """
    import time
    start = time.time()
    state_only = device_type in _STATE_ONLY_VERIFY
    state_resp: dict | None = None

    while time.time() - start < timeout:
        state_resp = await ha_client.get_state(ha_url, ha_token, entity_id)
        if not state_resp:
            await asyncio.sleep(0.5)
            continue

        current_state = state_resp.get("state", "unknown")
        attrs = state_resp.get("attributes", {})
        current_media = attrs.get("media_content_id", "")
        app_name = attrs.get("app_name", attrs.get("app_id", ""))
        has_url = bool(expected_media_url) and expected_media_url in str(current_media or "")

        if (current_state == "playing" and (has_url or state_only)) or (
                has_url and current_state in ("idle", "paused", "on")):
            log.info(f"[verify_playback] CONFIRMED on {entity_id}: state='{current_state}' media={str(current_media)[:60]}")
            return {
                "verified": True,
                "state": current_state,
                "media_content_id": current_media,
                "app_name": app_name,
                "detail": f"Playback confirmed (state='{current_state}'{', announcement URL' if has_url else ''})"
            }

        await asyncio.sleep(0.5)

    # Timeout without seeing acceptable state
    last_state = state_resp.get("state", "unknown") if state_resp else "unknown"
    last_media = state_resp.get("attributes", {}).get("media_content_id", "") if state_resp else ""
    return {
        "verified": False,
        "state": last_state,
        "media_content_id": last_media,
        "app_name": "",
        "detail": f"Playback not confirmed within {timeout}s. Last state: {last_state}"
    }

@app.get("/media/{media_id}")
@app.head("/media/{media_id}")
async def get_temp_media(media_id: str, request: Request):
    """The same files as the media server on 8888, behind the same signed media token.

    This copy on the main app used to answer anyone who guessed an id.
    """
    return await serve_media_file(media_id, request)

def _ok(message: str, service: str, detail: dict | None = None) -> ExecutionResult:
    return ExecutionResult(status="SUCCESS", message=message, service=service, detail=detail)

def _fail(message: str, service: str, detail: dict | None = None) -> ExecutionResult:
    return ExecutionResult(status="FAILURE", message=message, service=service, detail=detail)

CONTROLLABLE_DOMAINS = frozenset({
    "light", "switch", "cover", "lock", "fan", "media_player", "climate",
    "button", "input_button", "scene", "vacuum", "humidifier", "water_heater",
    "remote", "siren",
})

# Entity permissions are centralised in `entity_access` so the HTTP endpoints,
# the composite handlers and the entity listing all enforce one identical rule.
# The lookup is uncached when Identity is healthy; only Identity failures fall
# back to a last known good payload (see that module's docstring).
from services.execution.entity_access import (  # noqa: E402
    EntityPermissions,
    can_view,
    load_entity_permissions,
    verify_entity_access,
)


def _with_hub_login(req):
    """The request with the hub login its media command or read is sent with.

    The caller's own login when they have one, else the hub with the internal
    secret (``hardware_router.hub_login``). Never another person's token (BUG-02).
    Only people imported from Home Assistant have a stored token, so every other
    family member got a 400 here for every media call, the Android media widget
    included (2026-11-17). The fallback widens nothing: commands still pass
    ``verify_entity_access`` and listings are filtered by ``can_view``.
    """
    ctx = req.user_context
    login = hardware_router.hub_login(ctx)
    if login is None:
        raise HTTPException(status_code=503, detail=hardware_router.NO_HUB_MESSAGE)
    url, token = login
    if ctx.ha_url == url and ctx.ha_token == token:
        return req
    return req.model_copy(update={"user_context": ctx.model_copy(update={"ha_url": url, "ha_token": token})})


def _has_own_hub_login(ctx: UserContext) -> bool:
    """A login of the caller's own (``hub_login.has_own_login``): never while HA is off."""
    return hardware_router.has_own_login(ctx)


async def _pick_permitted_player(req: MediaPlayRequest) -> MediaPlayRequest | ExecutionResult:
    """Choose the player for a play request that names none, among those the caller may use.

    For a caller on the hub's login, which can reach every player: the choice is
    limited to what they may view, and the chosen player is checked like a named one.
    """
    from services.execution.handlers import media as media_handler

    ctx = req.user_context
    perms = await load_entity_permissions(ctx.user, ctx.is_admin)
    media_type = media_handler.detect_media_type(req.query or req.media_content_id or "", req.media_type)
    try:
        entity_id = await media_handler.resolve_entity(
            req, ctx.ha_url or "", ctx.ha_token or "", media_type, may_use=lambda eid: can_view(perms, eid),
        )
    except ValueError as e:
        return _fail(str(e), "media_play")
    if not await verify_entity_access(ctx, entity_id):
        raise HTTPException(status_code=403, detail="Access denied to this device")
    return req.model_copy(update={"entity_id": entity_id})


# Domain Endpoints
@app.post("/execute/light", response_model=ExecutionResult)
async def execute_light(req: LightControlRequest):
    if not await verify_entity_access(req.user_context, req.entity_id):
        raise HTTPException(status_code=403, detail="Access denied to this device")
    return await light.handle_light(req)

@app.post("/execute/lights", response_model=ExecutionResult)
async def execute_lights(req: LightsControlRequest):
    """Several lights at once ("turn off the kitchen lights"): each checked like ``/execute/light``.

    A light the caller may not control is left alone and named in the answer, not a 403 for all.
    """
    async def may_control(entity_id: str) -> bool | str:
        # A light voice may not control is one refusal in the answer, never a 403 for the whole set.
        try:
            return await verify_entity_access(req.user_context, entity_id)
        except EntityNotExposed as exc:
            return "unchecked" if exc.unchecked else "voice_off"

    return await light.handle_lights(req, may_control)


async def _load_identity_hub_devices() -> list[dict[str, Any]]:
    try:
        async with get_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC_URL}/api/internal/hub-devices",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=5.0),
            )
            if resp.status != 200:
                return []
            body = await resp.json(content_type=None)
            devices = body.get("devices") if isinstance(body, dict) else None
            return devices if isinstance(devices, list) else []
    except Exception as e:
        log.warning(f"[night_light] Could not load identity hub devices: {e}")
        return []


@app.post("/execute/night_light", response_model=ExecutionResult)
async def execute_night_light(req: NightLightRequest):
    async def may_control(entity_id: str) -> bool | str:
        try:
            return await verify_entity_access(req.user_context, entity_id)
        except EntityNotExposed as exc:
            return "unchecked" if exc.unchecked else "voice_off"

    identity_devices = await _load_identity_hub_devices()

    cap_index = None
    try:
        from services.execution.capability_index import routing_index

        ha_url, ha_token = hardware_router.hub_pair(req.user_context)
        if ha_url and ha_token and not ha_health.is_down(ha_url):
            cap_index = await routing_index(ha_url, ha_token, "night_light target")
    except Exception as e:
        log.warning(f"[night_light] Could not load capability index: {e}")
        cap_index = None

    return await night_light.handle_night_light(
        req,
        may_control=may_control,
        identity_devices=identity_devices,
        capability_index=cap_index,
    )


@app.post("/execute/esphome", response_model=ExecutionResult)
async def execute_esphome(req: EsphomeRequest):
    """Control ESPHome devices directly via their native API (no HA hop)."""
    return await esphome.handle_esphome(req)


@app.post("/execute/esphome/pair", response_model=ExecutionResult)
async def execute_esphome_pair(req: EsphomePairRequest):
    """Add a companion device as the calling user (code pairing or adoption)."""
    return await esphome.handle_esphome_pair(req)

@app.post("/execute/media/play", response_model=ExecutionResult)
async def execute_media_play(req: MediaPlayRequest):
    is_local = (req.entity_id or "").lower() in LOCAL_PLAYER_ALIASES
    # "Hit play on the office TV": a play whose query is empty or only names the device is a resume there,
    # not a library search for a song named after the device.
    resume_on = None if is_local else await media.play_means_resume(_with_hub_login(req))
    if resume_on is not None:
        log.info(f"[media/play] query {req.query!r} names the device: resume on {req.entity_id or resume_on!r}")
        return await execute_media_transport(MediaTransportRequest(
            user_context=req.user_context, entity_id=req.entity_id, device_name=resume_on or None, command="resume"))
    if not is_local:
        # The login first: a voice request's exposure check reads the hub with it.
        own_login = _has_own_hub_login(req.user_context)
        req = _with_hub_login(req)
        if req.entity_id:
            if not await verify_entity_access(req.user_context, req.entity_id):
                raise HTTPException(status_code=403, detail="Access denied to this device")
        elif not own_login:
            picked = await _pick_permitted_player(req)
            if isinstance(picked, ExecutionResult):
                return picked
            req = picked
    return await MediaPlaybackService.play(req)


@app.post("/execute/media/find", response_model=ExecutionResult)
async def execute_media_find(req: MediaPlayRequest):
    """What "Play <query>" would play from the libraries, without playing it (media_finder.find_only).

    The gateway asks before treating a misheard request ("Late <title>") as a play.
    """
    from services.execution import media_finder

    return await media_finder.find_only(_with_hub_login(req))


@app.post("/execute/media/resolve_stream", response_model=ExecutionResult)
async def execute_media_resolve_stream(req: ResolveStreamRequest):
    from services.execution.handlers import video as video_handler

    query = req.query
    log.info(f"[media/resolve_stream] Resolving audio stream URL for query='{query}'")

    from services.execution import video_safety

    # Step 1: Find a YouTube page URL for the query (safe search), screened before it plays anywhere
    level = await video_safety.safe_search_level(req.user_context)
    video_url = await video_handler.search_youtube(query, level)
    if not video_url:
        return ExecutionResult(status="FAILURE", message="Could not find stream on YouTube", service="resolve_stream")
    verdict = await video_safety.screen_url(video_url, req.user_context)
    if not verdict.ok:
        log.info(f"[media/resolve_stream] refused a result ({verdict.why}) at safe_search={level}")
        return ExecutionResult(status="FAILURE", message=video_safety.refusal_message(verdict.why),
                               service="resolve_stream", detail={"reason": verdict.why})

    # Step 2: Extract a direct, in-memory audio stream URL; no download needed
    stream_url, title = await video_handler.extract_audio_stream_url(video_url)
    if not stream_url:
        log.warning(f"[media/resolve_stream] Audio URL extraction failed for '{video_url}', falling back to progressive download")
        # Fallback: progressive video download (slower but reliable)
        from services.config import EXECUTION_EXTERNAL_HOST
        media_id, dl_title = await video_handler.download_video_progressive(video_url)
        if not media_id or not EXECUTION_EXTERNAL_HOST:
            return ExecutionResult(status="FAILURE", message="Could not resolve audio stream", service="resolve_stream")
        stream_url = media_file_url(media_id, req.user_context.user, EXECUTION_EXTERNAL_HOST)
        title = dl_title or query

    log.info(f"[media/resolve_stream] Resolved: title='{title}' stream_url='{stream_url[:80]}...'")
    return ExecutionResult(
        status="SUCCESS",
        message=f"Resolved stream: {title}",
        service="resolve_stream",
        detail={"stream_url": stream_url, "title": title}
    )


@app.post("/execute/media/transport", response_model=ExecutionResult)
async def execute_media_transport(req: MediaTransportRequest):
    is_local = (req.entity_id or "").lower() in LOCAL_PLAYER_ALIASES
    if not is_local and (req.entity_id or getattr(req, "device_name", None)):
        # The hub login first: resolving a device name reads the hub's players with it. Without it,
        # "volume down on the Office TV" read an empty player list and answered "I couldn't find a
        # speaker in Office TV" (2026-11-24) while the same command by entity id worked.
        req = _with_hub_login(req)
        if not req.entity_id:
            req.entity_id = await media.resolve_room_player(req.user_context, req.device_name, None)
        # A player found by name is checked like one named by id.
        if req.entity_id and not await verify_entity_access(req.user_context, req.entity_id):
            raise HTTPException(status_code=403, detail="Access denied to this device")
    return await MediaPlaybackService.transport(req)

@app.post("/execute/tv_cast", response_model=ExecutionResult)
async def execute_tv_cast(req: TVCastRequest):
    # The caller's own hub login, else the hub's (it used to die on an assertion
    # without one), and the TV is checked like every other media command.
    req = _with_hub_login(req)
    if not await verify_entity_access(req.user_context, req.media_player_entity_id):
        raise HTTPException(status_code=403, detail="Access denied to this device")
    return await media.handle_tv_cast(req)

@app.post("/execute/climate", response_model=ExecutionResult)
async def execute_climate(req: climate.ClimateRequest):
    # Checked here as well as inside handle_climate: the route wants a real 403,
    # while the handler check is what protects the composite night-mode path.
    if not await verify_entity_access(req.user_context, req.entity_id):
        raise HTTPException(status_code=403, detail="Access denied to this device")
    return await climate.handle_climate(req)

@app.post("/execute/security", response_model=ExecutionResult)
async def execute_security(req: security.SecurityRequest):
    return await security.handle_security(req)

@app.post("/execute/vacuum", response_model=ExecutionResult)
async def execute_vacuum(req: VacuumRequest):
    """Room-targeted vacuum commands (clean_room, start, pause, stop, dock, locate, status)."""
    return await vacuum.handle_vacuum(req)

@app.post("/execute/calendar", response_model=ExecutionResult)
async def execute_calendar(req: CalendarRequest):
    return await calendar.handle_calendar(req)


@app.post("/execute/game_nights", response_model=ExecutionResult)
async def execute_game_nights(req: GameNightRequest):
    """Family game nights: create, list, RSVP or cancel."""
    return await game_nights.handle_game_nights(req)


@app.post("/execute/household_meetings", response_model=ExecutionResult)
async def execute_household_meetings(req: HouseholdMeetingRequest):
    """Household meetings: schedule, list, RSVP or cancel; agenda rides the notes
    service and a Talk card when a conversation token is given."""
    return await household_meetings.handle_household_meetings(req)

@app.post("/execute/note", response_model=ExecutionResult)
async def execute_note(req: NoteRequest):
    return await note.handle_note(req)

@app.post("/execute/recipes", response_model=ExecutionResult)
async def execute_recipes(req: RecipeRequest):
    return await recipe_import.handle_recipe(req)

@app.post("/execute/meal_plan", response_model=ExecutionResult)
async def execute_meal_plan(req: MealPlanRequest):
    return await meal_plan.handle_meal_plan(req)

@app.post("/execute/chores", response_model=ExecutionResult)
async def execute_chores(req: ChoreRequest):
    return await chores.handle_chores(req)

@app.post("/execute/activity", response_model=ExecutionResult)
async def execute_activity(req: ActivityRequest):
    return await activity_feed.handle_activity(req)

@app.post("/execute/timer", response_model=ExecutionResult)
async def execute_timer(req: TimerRequest):
    return await timer.handle_timer(req)

# --- Positive routines: morning/evening routine cards (timers + announcements + checklist) ---

@app.get("/execute/routines")
async def list_routine_cards(user: str | None = None):
    """One member's routine cards (plus household cards), each with today's checklist."""
    r = await timer.get_redis()
    cards = await routines.list_routines(r, member=user)
    return {"status": "SUCCESS", "routines": cards}


@app.post("/execute/routines")
async def save_routine_card(payload: dict):
    """Create or update one routine card; an ``id`` in the body updates that card."""
    r = await timer.get_redis()
    card, err = await routines.save_routine(r, payload or {})
    if err:
        raise HTTPException(status_code=400, detail=err)
    return {"status": "SUCCESS", "routine": card}


@app.delete("/execute/routines/{routine_id}")
async def delete_routine_card(routine_id: str, user: str | None = None):
    """Remove one routine card (and today's checklist for it)."""
    r = await timer.get_redis()
    card = await routines.find_routine(r, user, routine_id)
    if card is None:
        raise HTTPException(status_code=404, detail=f"No routine card {routine_id}.")
    await routines.delete_routine(r, str(card.get("member") or ""), routine_id)
    return {"status": "SUCCESS", "deleted": routine_id}


@app.post("/execute/routines/{routine_id}/check")
async def check_routine_step(routine_id: str, payload: dict):
    """Check or uncheck one step of today's checklist: ``{"step_id", "checked"}``."""
    user = str((payload or {}).get("user") or "") or None
    step_id = str((payload or {}).get("step_id") or "")
    checked = bool((payload or {}).get("checked", True))
    if not step_id:
        raise HTTPException(status_code=400, detail="step_id is required.")
    r = await timer.get_redis()
    card = await routines.find_routine(r, user, routine_id)
    if card is None:
        raise HTTPException(status_code=404, detail=f"No routine card {routine_id}.")
    updated = await routines.toggle_step(r, card, step_id, checked)
    return {"status": "SUCCESS", "routine": updated}


@app.post("/execute/routines/{routine_id}/fire")
async def fire_routine_card(routine_id: str, user: str | None = None):
    """Fire one routine now (a "start now" button or a voice request), once per day."""
    r = await timer.get_redis()
    card = await routines.find_routine_any_member(r, routine_id, member=user)
    if card is None:
        raise HTTPException(status_code=404, detail=f"No routine card {routine_id}.")
    result = await routines.fire_routine(r, card)
    return {"status": "SUCCESS" if result.get("fired") else "FAILURE", **result}

@app.post("/execute/drop_in", response_model=ExecutionResult)
async def execute_drop_in(req: dict, x_internal_secret: str = Header(None)):
    """Start, end, or report native Echo-to-Echo Drop In calls."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.schemas import UserContext
    from services.execution.schemas_drop_in import DropInRequest

    context = req.get("user_context")
    if not isinstance(context, dict) or not context:
        return ExecutionResult.fail("Drop In needs the caller's user context.", service="drop_in")
    user_context = UserContext(**context)
    parsed = DropInRequest(**req)
    return await drop_in.handle_drop_in(parsed, user_context)

@app.post("/execute/todo", response_model=ExecutionResult)
async def execute_todo(req: TodoListRequest):
    return await todo_list_handler.handle_todo_list(req)

@app.post("/execute/talk", response_model=ExecutionResult)
async def execute_talk(req: TalkRequest):
    return await talk.handle_talk(req)


@app.post("/execute/talk/file")
async def execute_talk_file(req: TalkFileRequest):
    """Raw bytes of a chat attachment (or its thumbnail) for the chat panel."""
    status, content_type, body = await talk.fetch_talk_file(req)
    return Response(content=body, status_code=status, media_type=content_type)


@app.post("/execute/photos/list")
async def execute_photos_list(req: PhotosRequest):
    """The household's and the caller's own Nextcloud pictures, newest first."""
    return await photos.list_photos(req.user_context, source=req.source, month=req.month, offset=req.offset, limit=req.limit)


@app.post("/execute/photos/stories")
async def execute_photo_stories(req: PhotoStoriesRequest):
    """On this day, a holiday through the years, a month, a year: today's stories."""
    return await photos.list_stories(req.user_context)


@app.post("/execute/photos/mark")
async def execute_photo_mark(req: PhotoMarkRequest):
    """Hearts and words on a picture, and what should not come up as a memory."""
    if req.action == "write" and not req.text.strip():
        raise HTTPException(status_code=400, detail="Please write something first")
    answer = await photos.mark(req.user_context, source=req.source, file_id=req.file_id, action=req.action, on=req.on,
                               text=req.text.strip(), number=req.number, everyone=req.everyone)
    if answer is None:
        raise HTTPException(status_code=404, detail="No such photo")
    return answer


@app.post("/execute/photos/unhide")
async def execute_photo_unhide(req: PhotoUnhideRequest):
    person = req.user_context
    parent = person.is_admin or person.family_role in ("father", "mother")
    await asyncio.to_thread(photo_marks.hide, req.kind, req.what, person.user.strip().lower(), False, everyone=parent)
    return {"status": "ok"}


def _refused(exc: photo_uploads.Refused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.message)


@app.post("/execute/photos/known")
async def execute_photos_known(req: PhotosKnownRequest):
    try:
        return {"known": await photo_uploads.known(req.user_context, [p.model_dump() for p in req.pictures])}
    except photo_uploads.Refused as exc:
        raise _refused(exc) from exc


@app.post("/execute/photos/upload")
async def execute_photo_upload_own(user_context: str = Form(...), name: str = Form(..., max_length=255), taken: int = Form(..., ge=0),
                                   sha256: str = Form("", pattern=r"^([0-9a-f]{64})?$"), file: UploadFile = File(...)):
    """A picture or video from a phone or browser, into the caller's own Nextcloud."""
    try:
        who = UserContext.model_validate_json(user_context)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Unreadable user") from exc
    # require_task reads JSON bodies only; this one is a form.
    if refusal := task_permissions.refusal(who.user, who.is_admin, json.loads(user_context).get("permissions"), task_permissions.task_of("photos/upload")):
        raise HTTPException(status_code=403, detail=refusal)
    try:
        new = await photo_uploads.keep(who, name=name, taken=taken, sha256=sha256, kind=(file.content_type or "").lower(), body=file.file)
    except photo_uploads.Refused as exc:
        raise _refused(exc) from exc
    return {"new": new}


@app.post("/execute/photos/share")
async def execute_photo_share(req: PhotoShareRequest):
    """One of the caller's own pictures, copied to the family's account."""
    try:
        # Capture name/taken before share so we can locate the family copy.
        mine = await photos.find(req.user_context, "mine", req.file_id)
        new = await photo_uploads.share(req.user_context, req.file_id)
        family_id = None
        if mine:
            family_account = photos.sources(req.user_context).get(photos.SHARED)
            if family_account:
                for _ in range(2):
                    index = await photos._index_for(family_account, photos.FIRST_WAIT_S)
                    for item in index.items:
                        if item.get("name") == mine.get("name") and int(item.get("taken") or 0) == int(mine.get("taken") or 0):
                            family_id = item.get("id")
                            break
                    if family_id is not None:
                        break
                    await asyncio.sleep(1)
        return {"new": new, "family_id": family_id}
    except photo_uploads.Refused as exc:
        raise _refused(exc) from exc


def _album_caller(req_user_context) -> tuple[str, bool]:
    person = req_user_context.user.strip().lower()
    is_parent = bool(getattr(req_user_context, "is_admin", False)) or getattr(req_user_context, "family_role", None) in ("father", "mother")
    return person, is_parent


@app.post("/execute/photos/albums/list")
async def execute_photos_albums_list(req: PhotoAlbumsListRequest):
    """List all family albums (every caller sees the full list)."""
    _album_caller(req.user_context)
    albums = await asyncio.to_thread(photo_albums.list_albums, "family", None)
    return {"albums": albums}


@app.post("/execute/photos/albums/create")
async def execute_photos_albums_create(req: PhotoAlbumCreateRequest):
    """Create a family album."""
    person, _ = _album_caller(req.user_context)
    album_id = await asyncio.to_thread(photo_albums.create_album, req.title, "family", person)
    if album_id is None:
        raise HTTPException(status_code=400, detail="Title too long (max 80 characters)")
    return {"id": album_id, "title": req.title}


class _AlbumPhotoAction(BaseModel):
    model_config = {"extra": "ignore"}
    user_context: UserContext
    album_id: int = 0
    photo_id: int = 0
    source: str = "family"


class _AlbumRenameAction(BaseModel):
    model_config = {"extra": "ignore"}
    user_context: UserContext
    album_id: int = 0
    title: str = ""


class _AlbumDeleteAction(BaseModel):
    model_config = {"extra": "ignore"}
    user_context: UserContext
    album_id: int = 0


class _AlbumPhotosRequest(BaseModel):
    model_config = {"extra": "ignore"}
    user_context: UserContext
    album_id: int = 0


@app.post("/execute/photos/albums/photos")
async def execute_photos_albums_photos(req: _AlbumPhotosRequest):
    """Photos in an album; missing Nextcloud photos are skipped silently."""
    _album_caller(req.user_context)
    rows = await asyncio.to_thread(photo_albums.get_album_photos, req.album_id)
    out = []
    for row in rows:
        photo_id = row.get("id")
        if not isinstance(photo_id, int):
            continue
        # Resolve via the photo index / find; skip anything that no longer exists.
        found = await photos.find(req.user_context, "family", photo_id)
        if found is None:
            continue
        out.append({
            "id": photo_id,
            "source": "family",
            "name": found.get("name"),
            "taken": found.get("taken"),
            "width": found.get("width"),
            "height": found.get("height"),
            "order_idx": row.get("order_idx", 0),
            "added_by": row.get("added_by", ""),
        })
    return {"photos": out}


@app.post("/execute/photos/albums/add_photo")
async def execute_photos_albums_add(req: _AlbumPhotoAction):
    """Add a photo to an album. Only family photos; mine -> 409."""
    person, _ = _album_caller(req.user_context)
    # Validate photo exists in the caller's visible list for the named source.
    found = await photos.find(req.user_context, req.source, req.photo_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Photo not found")
    # A personal-only photo must be shared to family first.
    if req.source != "family":
        raise HTTPException(status_code=409, detail="Share it with the family first")
    result = await asyncio.to_thread(photo_albums.add_photo_to_album, req.album_id, req.photo_id, req.source, person)
    status = result.get("status")
    if status == "404":
        raise HTTPException(status_code=404, detail=result.get("error", "Not found"))
    if status == "409":
        raise HTTPException(status_code=409, detail=result.get("error", "Share it with the family first"))
    if status == "403":
        raise HTTPException(status_code=403, detail=result.get("error", "Permission denied"))
    return {"added": True}


@app.post("/execute/photos/albums/remove_photo")
async def execute_photos_albums_remove(req: _AlbumPhotoAction):
    """Remove a photo from an album (adder or parent)."""
    person, is_parent = _album_caller(req.user_context)
    result = await asyncio.to_thread(photo_albums.remove_photo_from_album, req.album_id, req.photo_id, "family", person, is_parent)
    status = result.get("status")
    if status == "404":
        raise HTTPException(status_code=404, detail=result.get("error", "Not found"))
    if status == "409":
        raise HTTPException(status_code=409, detail=result.get("error", "Share it with the family first"))
    if status == "403":
        raise HTTPException(status_code=403, detail=result.get("error", "Permission denied"))
    return {"removed": True}


@app.post("/execute/photos/albums/rename")
async def execute_photos_albums_rename(req: _AlbumRenameAction):
    """Rename an album (maker or parent)."""
    person, is_parent = _album_caller(req.user_context)
    result = await asyncio.to_thread(photo_albums.rename_album, req.album_id, req.title, "family", person, is_parent)
    status = result.get("status")
    if status == "404":
        raise HTTPException(status_code=404, detail=result.get("error", "Not found"))
    if status == "409":
        raise HTTPException(status_code=409, detail=result.get("error", "Title too long"))
    if status == "403":
        raise HTTPException(status_code=403, detail=result.get("error", "Permission denied"))
    return {"id": req.album_id, "title": req.title}


@app.post("/execute/photos/albums/delete")
async def execute_photos_albums_delete(req: _AlbumDeleteAction):
    """Delete an album (maker or parent). Never touches photos."""
    person, is_parent = _album_caller(req.user_context)
    result = await asyncio.to_thread(photo_albums.delete_album, req.album_id, "family", person, is_parent)
    status = result.get("status")
    if status == "404":
        raise HTTPException(status_code=404, detail=result.get("error", "Not found"))
    if status == "403":
        raise HTTPException(status_code=403, detail=result.get("error", "Permission denied"))
    return {"deleted": True}


@app.post("/execute/photos/file")
async def execute_photos_file(req: PhotoFileRequest):
    """A thumbnail or the original of one of those pictures."""
    status, content_type, body = await photos.photo_bytes(
        req.user_context, source=req.source, file_id=req.file_id, size=req.size, original=req.original)
    return Response(content=body, status_code=status, media_type=content_type)


@app.post("/execute/identity", response_model=ExecutionResult)
async def execute_identity(req: IdentityRequest):
    """
    Proxy user management actions to the Identity service.
    """
    action = req.action
    log.info(f"[identity] Proxying action={action} for user={req.user_context.user}")

    try:
        async with get_client() as client:
            headers = {"X-Internal-Secret": INTERNAL_SECRET}
            if action == "import_nextcloud":
                resp = await client.post(f"{IDENTITY_SVC_URL}/api/auth/import/nextcloud", headers=headers, timeout=aiohttp.ClientTimeout(total=30.0))
            elif action == "discover":
                resp = await client.get(f"{IDENTITY_SVC_URL}/api/auth/discover", headers=headers, timeout=aiohttp.ClientTimeout(total=30.0))
            elif action == "list":
                resp = await client.get(f"{IDENTITY_SVC_URL}/api/users", headers=headers, timeout=aiohttp.ClientTimeout(total=30.0))
            elif action == "create":
                payload = {
                    "username": req.username,
                    "display_name": req.display_name or req.username,
                    "is_admin": req.is_admin
                }
                resp = await client.post(f"{IDENTITY_SVC_URL}/api/users", json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=30.0))
            elif action == "delete":
                resp = await client.delete(f"{IDENTITY_SVC_URL}/api/users/{req.username}", headers=headers, timeout=aiohttp.ClientTimeout(total=30.0))
            else:
                return _fail(f"Action {action} not supported", "identity")

            if resp.status in (200, 201, 204):
                data = await resp.json() if resp.status != 204 else {}
                msg = f"Identity action '{action}' successful."
                if isinstance(data, list):
                    msg += f" Found {len(data)} results."
                elif isinstance(data, dict) and "message" in data:
                    msg = data["message"]
                return _ok(msg, "identity", {"data": data})
            else:
                return _fail(f"Identity service returned {resp.status}: {resp.text}", "identity")
    except Exception as e:
        log.error(f"Identity proxy error: {e}")
        return _fail(f"Identity proxy failed: {e}", "identity")

@app.post("/execute/web_search", response_model=ExecutionResult)
async def execute_web_search(req: WebSearchRequest):
    return await browser.handle_web_search(req)

@app.post("/execute/web_read", response_model=ExecutionResult)
async def execute_web_read(req: WebReadRequest):
    return await browser.handle_web_read(req)

@app.post("/execute/web_scraper", response_model=ExecutionResult)
async def execute_web_scraper(req: WebScraperRequest):
    from services.execution.handlers import webscraper
    return await webscraper.handle_web_scraper(req)

@app.post("/execute/browser", response_model=ExecutionResult)
async def execute_browser_automation(req: BrowserAutomationRequest):
    from services.execution.handlers import browser_automation
    return await browser_automation.handle_browser_automation(req)

@app.post("/execute/ocr", response_model=ExecutionResult)
async def execute_ocr(req: OcrRequest):
    from services.execution.handlers import ocr
    return await ocr.handle_ocr(req)

@app.post("/execute/image_edit", response_model=ExecutionResult)
async def execute_image_edit(req: ImageEditRequest):
    from services.execution.handlers import image_edit
    return await image_edit.handle_image_edit(req)

@app.post("/execute/image_edit_inline", response_model=ExecutionResult)
async def execute_image_edit_inline(req: ImageEditInlineRequest):
    """Edit a picture carried in the request; the result comes back as base64."""
    from services.execution.handlers import image_edit
    return await image_edit.handle_image_edit_inline(req)

@app.post("/execute/podcast_render", response_model=ExecutionResult)
async def execute_podcast_render(req: PodcastRenderRequest):
    """Speak a speaker-tagged script and save the mixed episode into the workspace."""
    from services.execution.handlers import podcast
    return await podcast.handle_podcast_render(req)

@app.post("/execute/speaker_identify", response_model=ExecutionResult)
async def execute_speaker_identify(req: SpeakerIdentifyRequest):
    """Say which enrolled speaker a workspace audio clip belongs to."""
    from services.execution.handlers import podcast
    return await podcast.handle_speaker_identify(req)

@app.post("/voice/signature")
async def voice_signature(file: UploadFile = File(...), x_internal_secret: str = Header(None)):
    """The voice signature of a recording, for identity's enrollment and matching.

    Computed in this process (see ``voiceprint``); the audio is not stored.
    """
    await _check_internal_secret(x_internal_secret)
    from services.execution import voiceprint

    audio = await file.read(voiceprint.MAX_AUDIO_BYTES + 1)
    try:
        # Enrollment and the household's voice check: refuse noisy or clipped takes (voiceprint.check_quality).
        return await asyncio.to_thread(functools.partial(voiceprint.embed, audio, enrollment=True))
    except voiceprint.VoiceprintError as e:
        raise HTTPException(status_code=422, detail=str(e)) from None


@app.post("/execute/list_voices", response_model=ExecutionResult)
async def execute_list_voices(req: ListVoicesRequest):
    """List enrolled speaker profiles and the curated podcast host pairs."""
    from services.execution.handlers import podcast
    return await podcast.handle_list_voices(req)

@app.post("/execute/code_search", response_model=ExecutionResult)
async def execute_code_search(req: CodeSearchRequest):
    from services.execution.handlers import code_search
    return await code_search.handle_code_search(req)


@app.get("/execute/ai_capabilities")
@app.post("/execute/ai_capabilities")
async def execute_ai_capabilities():
    """What the AI tools can actually do right now.

    The Workspace and Raven both need to distinguish "this is installed" from
    "this works", because a capability can be fully wired and still unavailable
    (an image backend that lists three models and rejects every call). Probes
    are reachability-only and never run a generation.
    """
    from services.execution import ai_caps

    try:
        return {"capabilities": await ai_caps.collect_capabilities()}
    except Exception as e:  # never let a probe take the page down
        log.warning(f"AI capability probe failed: {e}")
        return {
            "capabilities": [
                {
                    "key": "probe",
                    "label": "AI capability check",
                    "available": False,
                    "detail": f"Could not determine capabilities: {type(e).__name__}.",
                }
            ]
        }

@app.get("/execute/voice/vocabulary")
async def voice_vocabulary():
    """The household's names for speech to text (stt_vocabulary.py): rooms, names in order, players."""
    from services.execution import stt_vocabulary

    return stt_vocabulary.served()


@app.get("/execute/timers")
async def list_timers(user_id: str | None = None):
    return await timer.get_active_timers(user_id=user_id)


async def _stage_ha_creds(user_id: str | None) -> tuple[str, str]:
    """Hub login for the TV stage: the caller's, else the household default, else the hub's own.

    Same resolution as ``/execute/timers/devices``: the screens are the
    household's, and a guest on a phone has no HA account of their own. The
    raw ``HA_URL`` env is never used: it is the retired HA host, and only
    ``services.config.HA_URL`` is redirected to the hub (it failed to connect
    to the old host at every start, 2026-11-17).
    """
    creds: dict[str, Any] | None = None
    if user_id:
        with suppress(Exception):
            creds = await resolve_internal_user(rag_user=str(user_id))
    from services import config as _config

    # The household default only ever adds a Home Assistant login, so it is not asked while
    # that integration is off: the hub's own login is used instead (hub_pair).
    if _config.home_assistant_enabled() and not hardware_router.has_own_login(creds):
        with suppress(Exception):
            creds = await resolve_internal_user(user_id=1) or creds
    return hardware_router.hub_pair(creds or {})


@app.get("/execute/stage/screens")
async def list_stage_screens(user_id: str | None = None, refresh: bool = False):
    """Every household screen that can show a live web page (party game TV stage)."""
    from services.execution.handlers import tv_stage

    ha_url, ha_token = await _stage_ha_creds(user_id)
    screens = await tv_stage.list_screens(ha_url, ha_token, refresh=refresh)
    return {
        "status": "SUCCESS",
        "screens": [tv_stage.public_screen(s) for s in screens],
        "home_assistant": bool(ha_url and ha_token),
    }


@app.post("/execute/stage/show")
async def show_stage(payload: dict[str, Any]):
    """Put a live web page on a screen: ``{"screen_id", "url", "method"?, "user_id"?}``."""
    from services.execution.handlers import tv_stage

    screen_id = str(payload.get("screen_id") or payload.get("entity_id") or "").strip()
    url = str(payload.get("url") or "").strip()
    if not screen_id:
        raise HTTPException(status_code=400, detail="screen_id is required")
    try:
        tv_stage.validate_page_url(url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    ha_url, ha_token = await _stage_ha_creds(payload.get("user_id"))
    return await tv_stage.show(screen_id, url, ha_url, ha_token, method=str(payload.get("method") or ""))


@app.post("/execute/stage/stop")
async def stop_stage(payload: dict[str, Any]):
    """Take the stage off a screen and stop any live stream rendered for it."""
    from services.execution.handlers import tv_stage

    screen_id = str(payload.get("screen_id") or payload.get("entity_id") or "").strip()
    ha_url, ha_token = await _stage_ha_creds(payload.get("user_id"))
    return await tv_stage.stop(screen_id, ha_url, ha_token, url=str(payload.get("url") or ""))


@app.get("/execute/timers/devices")
async def list_timer_devices(user_id: str | None = None):
    """Return available target devices (Mobile App, ESPHome nodes, Multi-Platform TVs, HA speakers) plus sound/emoji presets."""
    from services.execution import esphome_client
    from services.execution.announce_handlers import classify_communication_devices

    devices: list[dict[str, Any]] = [
        {
            "id": "phone",
            "name": "Mobile App / Phone (ntfy)",
            "kind": "phone",
            "platform": "apk",
            "source": "apk",
            "has_speaker": True,
            "has_screen": True,
            "has_microphone": True,
            "intercom_mode": "twoway",
            "communication_methods": ["ntfy_push", "apk_stream_alarm"],
        }
    ]

    creds: dict[str, Any] | None = None
    if user_id:
        with suppress(Exception):
            creds = await resolve_internal_user(rag_user=str(user_id))
    if not creds:
        with suppress(Exception):
            creds = await resolve_internal_user(user_id=1)
    is_admin = bool((creds or {}).get("is_admin"))
    family_role = str((creds or {}).get("family_role") or "").strip().lower()
    is_parent = is_admin or family_role in timer.PARENT_FAMILY_ROLES

    # Parents/guardians/admins may set an alarm on another member's device (a parent's
    # alarm on a child's phone): they also see each member's phone as a target and the
    # ESPHome devices owned by the household's children. Everyone else sees their own.
    member_directory: list[dict[str, Any]] = []
    minor_owners: set[str] = set()
    if is_parent and user_id:
        from services.common import notify

        with suppress(Exception):
            member_directory = await notify.family_directory()
        minor_owners = {
            str(p.get("username") or "").strip().lower() for p in member_directory if p.get("is_minor")
        }

    # 1. Direct ESPHome devices
    try:
        esp_devices = await esphome_client.get_devices()
    except Exception:
        esp_devices = {}

    for dev_key, cfg in sorted(esp_devices.items()):
        if not isinstance(cfg, dict):
            continue
        owner = str(cfg.get("owner") or "").strip().lower()
        if (
            owner and user_id and owner != str(user_id).strip().lower() and not is_admin
            and not (is_parent and owner in minor_owners)
        ):
            continue
        kind = str(cfg.get("kind") or "esphome")
        has_speaker = bool(
            cfg.get(
                "has_speaker",
                kind not in ("watch", "display", "frame", "sensor", "screen"),
            )
        )
        has_mic = bool(cfg.get("has_microphone", "s3" in dev_key.lower() or "voice" in dev_key.lower() or "speaker" in dev_key.lower()))
        entry: dict[str, Any] = {
            "id": f"esphome:{dev_key}",
            "device_name": dev_key,
            "name": cfg.get("friendly_name") or dev_key.replace("_", " ").title(),
            "kind": kind,
            "platform": "esphome",
            "os_version": "ESPHome",
            "source": "esphome",
            "has_speaker": has_speaker,
            "has_screen": True,
            "has_microphone": has_mic,
            "intercom_mode": "twoway" if has_mic else "oneway",
            "esphome_script": cfg.get("alarm_script") or "",
            "communication_methods": ["esphome_api", "esphome_script"],
        }
        if owner and user_id and owner != str(user_id).strip().lower():
            # A child's device a parent may ring with an alarm set for that child.
            entry["member"] = owner
            entry["member_name"] = next(
                (str(p.get("display_name") or owner) for p in member_directory
                 if str(p.get("username") or "").strip().lower() == owner),
                owner,
            )
        devices.append(entry)

    # 1b. Every other member's phone (ntfy push to their own account), for the
    # parents/guardians/admins who may set an alarm on it. The generic "phone"
    # target above stays "my phone".
    self_name = str(user_id or "").strip().lower()
    for person in member_directory:
        username = str(person.get("username") or "").strip()
        if not username or username.lower() == self_name:
            continue
        display = str(person.get("display_name") or username)
        devices.append(
            {
                "id": f"phone:{username}",
                "name": f"{display}'s Phone (Mobile App)",
                "kind": "phone",
                "platform": "apk",
                "source": "apk",
                "member": username,
                "member_name": display,
                "member_role": person.get("family_role"),
                "is_minor": bool(person.get("is_minor")),
                "has_speaker": True,
                "has_screen": True,
                "has_microphone": False,
                "communication_methods": ["ntfy_push"],
            }
        )

    # 2. Home Assistant TVs & Speakers classified via Unified Communication Layer
    ha_url, ha_token = hardware_router.hub_pair(creds or {})
    if ha_url and ha_token:
        try:
            states = await ha_client.get_states(ha_url, ha_token, strict=True)
            classified = await classify_communication_devices(ha_url, ha_token, all_states=states or [])
            for item in classified:
                devices.append({
                    **item,
                    "source": "ha",
                })
        except Exception as exc:
            # Home Assistant being down should be visible, but this runs on
            # every poll: warn once, then stay quiet for a while.
            warn_periodically(
                log,
                "execution.ha_media_players",
                "[timers/devices] Failed to load HA media_players: %s",
                exc,
            )

    return {
        "status": "SUCCESS",
        "devices": devices,
        "sounds": timer.ALARM_SOUNDS,
        "emojis": timer.emoji_options(),
    }


@app.post("/execute/trigger", response_model=ExecutionResult)
async def execute_trigger(payload: dict[str, Any]):
    """Internal endpoint for Automation scheduler."""
    from services.execution import esphome_client
    from services.execution.announce_handlers import dispatch_announce

    timer_data = payload.get("timer", {})
    user_id = payload.get("user_id") or timer_data.get("user_id") or timer_data.get("created_by")

    log.info(f"ALARM TRIGGERED: {timer_data.get('title')} for user {user_id}")

    if not user_id and timer_data.get("scope") != "household":
        return _ok(f"Triggered {timer_data.get('title')} (no user context)", "automation_trigger")

    # Resolve full credentials for the user (to get HA token)
    creds: dict[str, Any] | None = None
    if isinstance(user_id, int):
        creds = await resolve_internal_user(user_id=user_id)
    elif user_id and str(user_id) != timer.HOUSEHOLD_BUCKET:
        creds = await resolve_internal_user(rag_user=str(user_id))
    if not creds and timer_data.get("scope") == "household":
        creds = await resolve_internal_user(user_id=1)

    if not creds:
        # Set by a voice Jarvis did not recognise ("household" is no account), or Identity does not answer.
        # The limited default user steps in: the household's shared services, no admin rights and nobody's
        # personal accounts. Without even that the hub's own login still rings the device: a timer that
        # was set always goes off.
        log.warning("[timer] no account for %r: %r rings as the household", user_id, timer_data.get("title"))
        creds = await resolve_household() or {}

    effective_user = creds.get("user") or str(user_id or HOUSEHOLD_USER)

    # Remember this ring first, so a Stop pressed at once finds who may end it and where it rings.
    occurrence = str(timer_data.get("expires_at") or "")
    if occurrence:
        await timer.store_ring_record(timer_data, occurrence)
    # Always notify on the person's phone (or all family members for household scope).
    # The household has no phone of its own; a notice that fails must not keep the timer from ringing.
    if effective_user != HOUSEHOLD_USER or timer_data.get("scope") == "household":
        try:
            await timer.notify_timer_done(effective_user, timer_data)
        except Exception as notice_err:
            log.error("[timer] no phone notice for %r: %s", timer_data.get("title"), notice_err)
    # Quiet hours: suppress audible timer/alarm delivery (emergency_bypass preserved).
    from services.common import quiet_hours as _qh
    try:
        from services.common.http import get_client as _qh_client_mod
        async with _qh_client_mod() as _qh_client:
            _qh_settings = await _qh.fetch_settings(_qh_client)
    except Exception:
        _qh_settings = _qh.cached_settings() or {}
    # Someone standing at a device who sets a timer on it wants to hear it, whatever the hour.
    from services.execution import satellite_timers
    kind_set = str(timer_data.get("type") or "").strip().lower()
    is_alarm = kind_set == "alarm" or (
        kind_set == "timer" and satellite_timers.valid_satellite(timer_data.get("satellite")) is not None)
    if _qh.is_quiet_hours(settings=_qh_settings, person=effective_user,
                          emergency_bypass=bool(timer_data.get("emergency_bypass")) or is_alarm):
        log.info("[timer] Quiet hours: suppressing audible delivery for %s", timer_data.get("title"))
        return _ok(f"Triggered {timer_data.get('title')} (held during quiet hours)", "automation_trigger")
    # A timer set by voice rings on the satellite that heard it (satellite_timers.py).
    # The person's own hub login, else the hub's: the ringing devices are the household's.
    hub_url, hub_token = hardware_router.hub_pair(creds)
    sat_res = await satellite_timers.send(timer_data, "finished", hub_url, hub_token)
    satellite = satellite_timers.valid_satellite(timer_data.get("satellite"))
    if satellite and not (isinstance(sat_res, dict) and sat_res.get("ok")):
        # The satellite could not be rung (timer_event failed or timed out): still make the
        # Echo Show audibly go off with a spoken announcement on that satellite.
        kind = str(timer_data.get("type") or "timer")
        title = str(timer_data.get("title") or kind.title())
        spoken = f"Alarm: {title}" if kind == "alarm" else f"Timer finished: {title}"
        try:
            await ha_client.call_service(
                hub_url, hub_token or "", "assist_satellite", "announce",
                entity_id=satellite, service_data={"message": spoken},
            )
        except Exception as announce_err:
            log.warning("Timer alert fallback announce on %s failed: %s", satellite, announce_err)
    await timer.remember_fired_satellite(timer_data)  # a Stop or Snooze from a phone still reaches it

    # A rich alarm (alarm_content) plays its sequence on a continuous loop until
    # snoozed or stopped (services/execution/alarm_loops.py). The phone notice and
    # the satellite event above already ring it; the loop takes over the hardware
    # side through its own claim, so a retry or restart cannot ring twice.
    if timer_data.get("alarm_content"):
        try:
            from services.config import EXECUTION_EXTERNAL_HOST
            from services.execution.schemas import UserContext

            loop_r = await timer.get_redis()
            occurrence = str(timer_data.get("expires_at") or timer_data.get("due") or "")
            started_loop = await alarm_loops.claim_loop(
                loop_r, str(timer_data.get("id") or ""), occurrence, user_id=effective_user,
            )
            if started_loop:
                # The person's context at ring time: today's calendar and wall-clock
                # times are read in their zone (stored when the alarm was added).
                alarm_ctx = UserContext(
                    user=effective_user,
                    timezone=timer_data.get("zone") or None,
                    ha_url=hub_url,
                    ha_token=hub_token,
                )
                default_music = (await timer.alarm_settings_for(effective_user)).get("music") or None
                delivery = alarm_delivery.build_delivery(
                    timer_data=timer_data,
                    creds=creds,
                    user=effective_user,
                    satellite=satellite,
                    text_to_speech=text_to_speech,
                    esphome_client=esphome_client,
                    ha_client=ha_client,
                    media_file_url=media_file_url,
                    cache_temp_audio=cache_temp_audio,
                    external_host=EXECUTION_EXTERNAL_HOST,
                )
                alarm_loops.start_loop_task(
                    timer_data=timer_data,
                    occurrence=occurrence,
                    resolvers=alarm_content.real_resolvers(
                        user=effective_user,
                        user_context=alarm_ctx,
                        mass_url=creds.get("mass_url"),
                        mass_token=creds.get("mass_token"),
                        default_music=default_music,
                    ),
                    deliver=delivery,
                    default_sound=timer_data.get("sound"),
                    stop_music=delivery.stop_music,
                )
                where = f" on {satellite}" if satellite else ""
                return _ok(
                    f"Triggered {timer_data.get('title')}{where}: the alarm experience is looping until "
                    f"stopped or snoozed",
                    "automation_trigger",
                )
            log.info("Alarm %r already ringing or stopped; not starting a second loop", timer_data.get("title"))
            return _ok(f"Triggered {timer_data.get('title')} (already ringing)", "automation_trigger")
        except Exception as loop_err:
            # The classic ring still happened (notice + satellite): never lose the alarm
            # because the rich loop could not start.
            log.error("Alarm content loop failed to start for %r: %s: %s",
                      timer_data.get("title"), type(loop_err).__name__, loop_err)

    # Execute the actual alert across all assigned hardware devices (ESPHome + TVs + Home Assistant Speakers)
    try:
        all_targets = timer.normalize_target_devices(
            timer_data.get("target_device"), timer_data.get("target_devices")
        )
        hw_targets = [
            d for d in all_targets
            if d.lower() not in ("phone", "mobile", "apk", "ntfy")
            # A member's phone target ("phone:<member>") rings by ntfy push notice, not hardware.
            and not d.lower().startswith("phone:")
        ]

        if not hw_targets:
            where = f" on {satellite} and phone" if satellite else " on phone"
            return _ok(f"Triggered {timer_data.get('title')}{where}", "automation_trigger")

        kind = str(timer_data.get("type") or "timer")
        title = str(timer_data.get("title") or kind.title())
        if kind == "alarm":
            message = f"Alarm: {title}"
        elif kind == "reminder":
            message = f"Reminder: {title}"
        else:
            message = f"Timer {title} is done"

        sound = timer_data.get("sound")
        emoji = timer.extract_emoji(title, timer_data.get("emoji"))
        alarm_wav = timer.synthesize_alarm_wav(sound, emoji)

        tts_enabled = timer_data.get("tts_enabled")
        if tts_enabled is None:
            tts_enabled = True

        tts_bytes = b""
        if tts_enabled:
            try:
                tts_bytes = await text_to_speech(message) or b""
            except Exception as tts_err:
                log.warning(f"Kokoro TTS failed during timer alert, using synthesized tone: {tts_err}")
                tts_bytes = b""

        if sound == "tts_only" and tts_bytes:
            audio_bytes = tts_bytes
        elif tts_bytes:
            audio_bytes = timer.combine_wav_bytes(alarm_wav, tts_bytes)
        else:
            audio_bytes = alarm_wav

        audio_key = f"tts-timer-{uuid4().hex[:8]}"
        cache_temp_audio(audio_key, audio_bytes)

        from services.config import EXECUTION_EXTERNAL_HOST
        media_url = media_file_url(audio_key, effective_user, EXECUTION_EXTERNAL_HOST)
        rtttl = timer.get_rtttl_for_timer(sound, emoji)

        try:
            configured_esphome = await esphome_client.get_devices()
        except Exception:
            configured_esphome = {}

        ha_url, ha_token = hub_url, hub_token
        esphome_triggered: list[str] = []
        media_triggered: list[str] = []
        dispatched: list[str] = []
        not_rung: list[str] = []

        # Which hub entities a target rings (a speaker/TV, or every one in a named area) is the
        # capability index's answer. A plain HA (404) is the logged fallback; any other index
        # failure is reported for the HA targets instead of guessing (ESPHome targets still ring).
        ring_idx = None
        ring_idx_error: str | None = None
        if ha_url and ha_token and not ha_health.is_down(ha_url):
            from services.execution.capability_index import CapabilityIndexError, routing_index

            try:
                ring_idx = await routing_index(ha_url, ha_token, "timer ringing")
            except CapabilityIndexError as idx_err:
                ring_idx_error = str(idx_err)
                log.error(f"Timer alert: {idx_err}")

        for target in hw_targets:
            t_clean = target.strip()
            # "room_of:<person>": the room the hub hears them in when the timer rings (they move).
            t_clean, room_why = await timer.room_of_ring_target(t_clean, ha_url or "", ha_token or "")
            if room_why:
                log.warning(f"Timer alert target {target!r}: {room_why}")
                not_rung.append(f"{target.strip()} ({room_why})")
                continue
            t_lower = t_clean.lower()

            # 1. Explicit ESPHome target (esphome:<name> or configured ESPHome device key)
            esp_name: str | None = None
            if t_lower.startswith("esphome:"):
                esp_name = t_lower.split(":", 1)[1].strip()
            elif t_lower in configured_esphome and not t_lower.startswith("media_player."):
                esp_name = t_lower

            if esp_name:
                try:
                    await esphome_client.trigger_device_alert(
                        esp_name,
                        title=title,
                        message=message,
                        media_url=media_url,
                        rtttl=rtttl,
                        script_name=timer_data.get("esphome_script"),
                        flash_screen=bool(timer_data.get("flash_screen", True)),
                        emoji=emoji,
                        until_button=True,
                    )
                    esphome_triggered.append(esp_name)
                    dispatched.append(f"esphome:{esp_name}")
                    continue
                except Exception as esp_err:
                    log.warning(f"Direct ESPHome alert failed for {esp_name}: {esp_err}")

            # 2. Home Assistant TV or media_player (with optional companion ESPHome screen script/flash)
            mapped_esp = await esphome_client.find_device_for_ha_entity(t_clean, configured_esphome)
            if mapped_esp and (timer_data.get("esphome_script") or timer_data.get("flash_screen")):
                with suppress(Exception):
                    await esphome_client.trigger_device_alert(
                        mapped_esp,
                        title=title,
                        message=message,
                        media_url=None,
                        rtttl=rtttl,
                        script_name=timer_data.get("esphome_script"),
                        flash_screen=bool(timer_data.get("flash_screen", True)),
                        emoji=emoji,
                        until_button=True,
                    )
                    if mapped_esp not in esphome_triggered:
                        esphome_triggered.append(mapped_esp)

            delivered = False
            ring_ids: list[str] = []
            if ha_url and ha_token and not ha_health.is_down(ha_url):
                ring_ids, why_none = timer.ring_entities(ring_idx, t_clean, ring_idx_error)
                if why_none:
                    log.warning(f"Timer alert target {t_clean!r}: {why_none}")
                    not_rung.append(f"{t_clean} ({why_none})")
            for full_entity_id in ring_ids:
                try:
                    state_obj = await ha_client.get_state(ha_url, ha_token, full_entity_id)
                    state_str = (state_obj or {}).get("state", "unknown")
                    attrs = (state_obj or {}).get("attributes") or {}
                    banner_msg = f"{emoji + ' ' if emoji else ''}{message}"

                    # Dispatch via Unified TV & Device Communication Layer (Roku Media Assistant 782875,
                    # LG WebOS Toast + Audio, Android TV Cast/MA sibling, Samsung MA/DLNA/Cast, etc.)
                    result = await dispatch_announce(
                        ha_url,
                        ha_token,
                        full_entity_id,
                        media_url,
                        0.7,
                        state_str,
                        attrs,
                        message=banner_msg,
                    )
                    if not (isinstance(result, dict) and result.get("ok")):
                        own_domain = full_entity_id.split(".", 1)[0]
                        if state_str == "off":
                            await ha_client.call_service(ha_url, ha_token, own_domain, "turn_on", full_entity_id)
                            await asyncio.sleep(2)
                        # An announcement, so a player that can speaks over what it plays and goes back to it.
                        result = await ha_client.call_service(
                            ha_url,
                            ha_token,
                            own_domain,
                            "play_media",
                            full_entity_id,
                            {"media_content_id": media_url, "media_content_type": "audio/wav", "announce": True},
                        )
                    log.info(f"HA/TV alert result on {full_entity_id}: {result}")
                    # HA failures come back as {"ok": False}, they do not raise. This
                    # used to `continue` regardless, so with HA down the direct
                    # ESPHome fallback below was unreachable and the alarm rang
                    # nowhere. Only a delivered alert ends this target's attempts.
                    if isinstance(result, dict) and result.get("ok"):
                        media_triggered.append(full_entity_id)
                        dispatched.append(full_entity_id)
                        delivered = True
                        continue
                    log.warning(f"HA alert not delivered on {full_entity_id}: {result}; trying direct routes")
                except Exception as ha_err:
                    log.warning(f"HA alert failed on {full_entity_id}: {ha_err}")
            if delivered:
                continue

            # 3. Fallback to direct ESPHome if HA credentials are missing or HA call failed
            if mapped_esp and mapped_esp not in esphome_triggered:
                with suppress(Exception):
                    await esphome_client.trigger_device_alert(
                        mapped_esp,
                        title=title,
                        message=message,
                        media_url=media_url,
                        rtttl=rtttl,
                        script_name=timer_data.get("esphome_script"),
                        flash_screen=True,
                        emoji=emoji,
                        until_button=True,
                    )
                    esphome_triggered.append(mapped_esp)
                    dispatched.append(f"esphome:{mapped_esp}")
                    continue

            # 4. HA down and no ESPHome board: reach the speaker itself (Music
            # Assistant, then Cast), so the alarm still rings somewhere audible.
            if not ha_url or ha_health.is_down(ha_url):
                from types import SimpleNamespace

                from services.execution.direct_announce import announce_direct

                full_entity_id = ha_client.sanitize_entity_id("media_player", t_clean)
                direct = await announce_direct(
                    full_entity_id, media_url, 0.7,
                    SimpleNamespace(mass_url=creds.get("mass_url"), mass_token=creds.get("mass_token")),
                )
                if direct.get("ok"):
                    dispatched.append(f"{direct['route']}:{full_entity_id}")
                else:
                    log.warning(f"Timer alert could not reach {full_entity_id} directly: {direct.get('error')}")

        if esphome_triggered or media_triggered:
            with suppress(Exception):
                r = await timer.get_redis()
                await timer.record_ringing_timer(
                    r, timer_data, esphome_triggered, media_entities=media_triggered
                )

        target_summary = ", ".join(dispatched or hw_targets)
        if not_rung:
            return _ok(f"Triggered {timer_data.get('title')} on {target_summary}; not rung: {'; '.join(not_rung)}",
                       "automation_trigger")
        return _ok(f"Triggered {timer_data.get('title')} on {target_summary}", "automation_trigger")
    except Exception as e:
        log.error(f"Trigger execution error: {e}")
        return _ok(f"Triggered {timer_data.get('title')} but alert failed: {e}", "automation_trigger")


@app.post("/execute/timer/sync", response_model=ExecutionResult)
async def execute_timer_sync(payload: dict[str, Any], x_internal_secret: str = Header(None)):
    """Internal endpoint for Automation scheduler to sync a recurring timer's new occurrence."""
    await _check_internal_secret(x_internal_secret)

    timer_data = payload.get("timer", {})
    occurrence = payload.get("occurrence")
    if not timer_data.get("id") or not occurrence:
        return _ok("Missing timer id or occurrence", "timer_sync")

    # Only sync personal/household timers, alarms, reminders - not internal/system jobs
    timer_type = str(timer_data.get("type") or "timer").lower()
    if timer_type not in ("timer", "alarm", "reminder"):
        return _ok(f"Timer type {timer_type} not synced", "timer_sync")

    user_id = timer_data.get("user_id") or timer_data.get("created_by")
    scope = timer_data.get("scope", "user")
    if scope == "household" and not user_id:
        # Household timer needs a valid owner reference
        return _ok("Household timer missing owner", "timer_sync")

    # Send timer_sync signal so devices update their local schedule
    try:
        r = await timer.get_redis()
        await timer._sync_timer(r, timer_data, status="active")
        log.info(f"Timer sync sent for {timer_data.get('id')} occurrence {occurrence}")
        return _ok(f"Timer {timer_data.get('id')} synced for occurrence {occurrence}", "timer_sync")
    except Exception as e:
        log.warning(f"Timer sync failed for {timer_data.get('id')}: {e}")
        # Never break or delay firing on sync failure
        return _ok(f"Timer sync failed but firing continues: {e}", "timer_sync")


# Ouroboros Autonomous Loop Endpoints
@app.post("/execute/docker_logs")
async def execute_docker_logs(req: DockerLogsRequest):
    """
    Fetch and optionally filter Docker container logs.
    Part of the Ouroboros telemetry/OBSERVE phase.
    Container name must start with 'sharedllm_'.
    """
    return await docker_logs_handler.handle_docker_logs(req)


@app.get("/execute/docker_containers")
async def list_docker_containers():
    """
    List all sharedllm_* containers and their statuses.
    Used by the autonomous loop to understand the deployment landscape.
    """
    return await docker_logs_handler.handle_list_containers(type('Req', (), {})())


@app.post("/execute/git")
async def execute_git(req: GitOperationRequest):
    res = await git_handler.handle_git(req)
    if res.status == "FAILURE":
        raise HTTPException(status_code=400, detail=res.message)
    return res


@app.post("/execute/gh", response_model=ExecutionResult)
async def execute_gh(req: GhRequest):
    """Run a `gh` (GitHub CLI) command inside a workspace. Raven/tool surface."""
    res = await gh_handler.handle_gh(req)
    if res["status"] == "FAILURE":
        raise HTTPException(status_code=400, detail=res["message"])
    return res


@app.post("/execute/deploy")
async def execute_deploy(req: DeploymentRequest):
    """
    Control SharedLLM Docker containers: restart, status, logs, list.
    Communicates via /var/run/docker.sock.
    Part of the Ouroboros ACT/OBSERVE phase.
    """
    return await deployment_handler.handle_deployment(req)


@app.post("/execute/docker")
async def execute_docker(req: DockerComposeRequest):
    """
    Multi-service Docker control (restart, up, down, logs).
    """
    # Reuse deployment_handler but loop over services
    results = []
    services = req.services or req.containers or []
    if not services:
        return _fail("No services or containers specified", "docker")

    if req.action == "up":
        import subprocess
        log.info(f"[docker] Running docker-compose up -d --build for services: {services}")
        try:
            # We run this from the workspace root where docker-compose.yml is
            cmd = ["docker-compose", "up", "-d", "--build", *list(services)]
            from services.config import COMPOSE_PROJECT_DIR
            compose_dir = COMPOSE_PROJECT_DIR or os.path.expanduser("~/workspace")
            res = await asyncio.to_thread(subprocess.run, cmd, capture_output=True, text=True, cwd=compose_dir)
            if res.returncode == 0:
                return _ok(f"Docker Compose up -d --build successful for {len(services)} services.", "docker", {"output": res.stdout})
            else:
                return _fail(f"Docker Compose up failed (code {res.returncode})", "docker", {"error": res.stderr, "output": res.stdout})
        except Exception as e:
            return _fail(f"Subprocess error during docker-compose up: {e}", "docker")

    for svc in services:
        # Ensure prefix
        container_name = svc if svc.startswith("sharedllm_") else f"sharedllm_{svc}"
        mock_req = DeploymentRequest(
            user_context=req.user_context,
            action=req.action if req.action in ("restart", "logs") else "restart",
            container_name=container_name,
            tail=100
        )
        res = await deployment_handler.handle_deployment(mock_req)
        results.append(res)

    return _ok(f"Docker action '{req.action}' applied to {len(services)} services.", "docker", {"results": results})


@app.post("/execute/volumes")
async def execute_volumes(req: VolumeInventoryRequest):
    """
    Inspect tracked Docker volumes, sizes, and backup/prune examples.
    Admin only.
    """
    return await volume_handler.handle_volumes(req)


def _normalize_llm_body(body: dict) -> dict:
    """Handle common LLM hallucinations: nested body/payload wrappers, action keys."""
    # Unwrap nested body/payload
    if "body" in body and isinstance(body["body"], dict):
        inner = body.pop("body")
        body.update(inner)
    if "payload" in body and isinstance(body["payload"], dict):
        inner = body.pop("payload")
        body.update(inner)
    # Remove non-schema keys
    body.pop("action", None)
    body.pop("operation", None)
    return body


@app.post("/execute/workspace_search", response_model=ExecutionResult)
async def execute_workspace_search(request: Request):
    """Accept workspace_search with hallucinated field names and normalize them."""
    body = await request.json()
    body = _normalize_llm_body(body)

    # Handle nested query object (LLM sometimes nests search params inside query)
    if "query" in body and isinstance(body["query"], dict):
        q_obj = body.pop("query")
        if "search_term" in q_obj:
            body["query"] = q_obj["search_term"]
        elif "search_query" in q_obj:
            body["query"] = q_obj["search_query"]
        elif "pattern" in q_obj:
            body["query"] = q_obj["pattern"]
        elif "text" in q_obj:
            body["query"] = q_obj["text"]
        else:
            body["query"] = str(q_obj)
        if "file_type" in q_obj and "include" not in body:
            ft = q_obj["file_type"]
            body["include"] = f"*.{ft}" if not ft.startswith("*") else ft
        if "file_pattern" in q_obj and "include" not in body:
            body["include"] = q_obj["file_pattern"]
        if "path" in q_obj and "path" not in body:
            body["path"] = q_obj["path"]
        if "directory" in q_obj and "path" not in body:
            body["path"] = q_obj["directory"]

    # Normalize common hallucinated field names
    if "search_term" in body and "query" not in body:
        body["query"] = body.pop("search_term")
    if "search_query" in body and "query" not in body:
        body["query"] = body.pop("search_query")
    if "pattern" in body and "query" not in body:
        body["query"] = body.pop("pattern")
    if "file_type" in body and "include" not in body:
        ft = body.pop("file_type")
        body["include"] = f"*.{ft}" if not ft.startswith("*") else ft
    if "file_pattern" in body and "include" not in body:
        body["include"] = body.pop("file_pattern")
    if "directory" in body and "path" not in body:
        body["path"] = body.pop("directory")
    if "search_path" in body and "path" not in body:
        body["path"] = body.pop("search_path")

    # Ensure user_context exists
    if "user_context" not in body:
        body["user_context"] = {"user": "", "is_admin": True}

    req = WorkspaceSearchRequest(**body)
    return await workspace.handle_workspace_search(req)

@app.post("/execute/workspace_shell", response_model=ExecutionResult)
async def execute_workspace_shell(req: WorkspaceShellRequest):
    return await workspace.handle_workspace_shell(req)

@app.post("/execute/workspace_file_read", response_model=ExecutionResult)
async def execute_workspace_file_read(request: Request):
    body = await request.json()
    body = _normalize_llm_body(body)
    if "file_path" in body and "path" not in body:
        body["path"] = body.pop("file_path")
    if "filename" in body and "path" not in body:
        body["path"] = body.pop("filename")
    if "user_context" not in body:
        body["user_context"] = {"user": "", "is_admin": True}
    req = WorkspaceFileReadRequest(**body)
    res = await workspace.handle_workspace_read(req)
    if res.status == "FAILURE":
        raise HTTPException(status_code=404, detail=res.message)
    return res

@app.post("/execute/workspace_file_write", response_model=ExecutionResult)
async def execute_workspace_file_write(request: Request):
    body = await request.json()
    body = _normalize_llm_body(body)
    if "file_path" in body and "path" not in body:
        body["path"] = body.pop("file_path")
    if "filename" in body and "path" not in body:
        body["path"] = body.pop("filename")
    if "user_context" not in body:
        body["user_context"] = {"user": "", "is_admin": True}
    req = WorkspaceFileWriteRequest(**body)
    res = await workspace.handle_workspace_write(req)
    if res.status == "FAILURE":
        raise HTTPException(status_code=400, detail=res.message)
    return res

@app.post("/execute/workspace_file_patch", response_model=ExecutionResult)
async def execute_workspace_file_patch(request: Request):
    body = await request.json()
    body = _normalize_llm_body(body)
    if "file_path" in body and "path" not in body:
        body["path"] = body.pop("file_path")
    if "filename" in body and "path" not in body:
        body["path"] = body.pop("filename")
    if "user_context" not in body:
        body["user_context"] = {"user": "", "is_admin": True}
    req = WorkspaceFilePatchRequest(**body)
    res = await workspace.handle_workspace_patch(req)
    if res.status == "FAILURE":
        raise HTTPException(status_code=400, detail=res.message)
    return res


@app.post("/execute/workspace_multi_edit", response_model=ExecutionResult)
async def execute_workspace_multi_edit(request: Request):
    """Apply chunk edits across several files atomically (all or none)."""
    body = await request.json()
    body = _normalize_llm_body(body)
    if "user_context" not in body:
        body["user_context"] = {"user": "", "is_admin": True}
    req = MultiFileEditRequest(**body)
    res = await workspace.handle_workspace_multi_edit(req)
    if res.status == "FAILURE":
        raise HTTPException(status_code=400, detail=res.message)
    return res


@app.post("/execute/workspace_browse", response_model=ExecutionResult)
async def execute_workspace_browse(request: Request):
    body = await request.json()
    body = _normalize_llm_body(body)
    if "user_context" not in body:
        body["user_context"] = {"user": "", "is_admin": False}
    req = WorkspaceBrowseRequest(**body)
    res = await workspace.handle_workspace_browse(req)
    if res.status == "FAILURE":
        if "denied" in (res.message or "").lower() or "protected secret" in (res.message or "").lower():
            raise HTTPException(status_code=403, detail=res.message)
        raise HTTPException(status_code=400, detail=res.message)
    return res


@app.post("/execute/workspace_lint", response_model=ExecutionResult)
async def execute_workspace_lint(request: Request):
    """Lint a file in the local Git workspace with hallucinated field normalization."""
    body = await request.json()
    body = _normalize_llm_body(body)

    # Normalize hallucinated field names
    if "file_path" in body and "path" not in body:
        body["path"] = body.pop("file_path")
    if "file_paths" in body and "path" not in body:
        fps = body.pop("file_paths")
        body["path"] = fps[0] if isinstance(fps, list) else fps
    if "file_pattern" in body and "path" not in body:
        body["path"] = body.pop("file_pattern")
    if "files" in body and "path" not in body:
        files = body.pop("files")
        body["path"] = files[0] if isinstance(files, list) else files
    if "filename" in body and "path" not in body:
        body["path"] = body.pop("filename")
    if "target" in body and "path" not in body:
        body["path"] = body.pop("target")

    if "user_context" not in body:
        body["user_context"] = {"user": "", "is_admin": True}

    req = WorkspaceLintRequest(**body)
    return await workspace.handle_workspace_lint(req)


@app.post("/execute/workspace_list", response_model=ExecutionResult)
async def execute_workspace_list(request: Request):
    """List files under a path in the workspace, honouring .gitignore."""
    body = await request.json()
    body = _normalize_llm_body(body)
    if "user_context" not in body:
        body["user_context"] = {"user": "", "is_admin": True}
    req = WorkspaceListRequest(**body)
    res = await workspace.handle_workspace_list(req)
    if res.status == "FAILURE":
        raise HTTPException(status_code=400, detail=res.message)
    return res


@app.post("/execute/discovery_sync", response_model=ExecutionResult)
async def execute_discovery_sync(req: DiscoverySyncRequest):
    """
    Trigger a Home Assistant discovery sync into the RAG database.
    Proxies to Gateway internal discovery API.
    """
    # Note: Gateway is usually at http://gateway:11435 in docker
    from services.config import GATEWAY_INTERNAL_URL
    GATEWAY_INTERNAL = GATEWAY_INTERNAL_URL or "http://localhost:11435"
    try:
        async with get_client() as client:
            resp = await client.post(
                f"{GATEWAY_INTERNAL}/api/discovery/sync",
                json={"api_key": "internal"}, # Simplified for internal bridge
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=60.0),
            )
            if resp.status == 200:
                data = await resp.json()
                return _ok(f"Discovery sync completed. Found {data.get('entities_count', 0)} entities.", "discovery")
            else:
                return _fail(f"Discovery sync failed with status {resp.status}", "discovery")
    except Exception as e:
        return _fail(f"Discovery sync bridge error: {e}", "discovery")


@app.post("/execute/identity/manage", response_model=ExecutionResult)
async def execute_identity_admin(req: IdentityManageRequest):
    """
    Extended identity management: user profile updates, device assignments,
    API key management, and credential rotation.
    Complements the primary /execute/identity handler which covers basic CRUD.
    """
    IDENTITY_SVC = IDENTITY_SVC_URL
    try:
        action = req.action
        username = req.username or req.user_context.user
        async with get_client() as client:
            headers = {"X-Internal-Secret": INTERNAL_SECRET}

            if action == "update_password":
                resp = await client.post(
                    f"{IDENTITY_SVC}/api/users/{username}/password",
                    json={"new_password": req.display_name or ""},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
            elif action == "update_user":
                payload = {}
                if req.display_name:
                    payload["display_name"] = req.display_name
                if req.is_admin is not None:
                    payload["is_admin"] = req.is_admin
                resp = await client.patch(
                    f"{IDENTITY_SVC}/api/users/{username}",
                    json=payload,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
            elif action == "assign_device":
                resp = await client.post(
                    f"{IDENTITY_SVC}/api/users/devices",
                    json={
                        "user_id": username,
                        "device_name": req.display_name or "",
                        "device_type": req.category or "media_player",
                    },
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
            elif action == "list_devices":
                resp = await client.get(
                    f"{IDENTITY_SVC}/api/users/devices",
                    params={"user_id": username},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
            elif action == "generate_key":
                resp = await client.post(
                    f"{IDENTITY_SVC}/api/users/me/keys",
                    json={"label": req.display_name or "CLI Client"},
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
            elif action == "revoke_key":
                resp = await client.delete(
                    f"{IDENTITY_SVC}/api/users/me/keys/{req.display_name or ''}",
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
            elif action == "list_keys":
                resp = await client.get(
                    f"{IDENTITY_SVC}/api/users/me/keys",
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
            elif action == "get_profile":
                resp = await client.get(
                    f"{IDENTITY_SVC}/api/users/me",
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=30.0),
                )
            else:
                return _fail(f"Identity admin action '{action}' not supported. Use primary /execute/identity for list/create/delete/discover.", "identity_admin")

            if resp.status in (200, 201, 204):
                data = await resp.json() if resp.status != 204 else {}
                msg = f"Identity admin action '{action}' succeeded."
                if isinstance(data, list):
                    msg += f" Found {len(data)} results."
                elif isinstance(data, dict) and "message" in data:
                    msg = data["message"]
                return _ok(msg, "identity_admin", {"data": data})
            else:
                return _fail(f"Identity service returned {resp.status}: {resp.text}", "identity_admin")
    except Exception as e:
        log.error(f"Identity admin error: {e}")
        return _fail(f"Identity admin bridge error: {e}", "identity_admin")


@app.post("/execute/storage_file_read", response_model=ExecutionResult)
async def execute_storage_file_read(req: StorageFileReadRequest):
    """
    Read a file from Nextcloud storage.
    Used for document discovery.
    """
    return await storage.handle_storage_read(req)


@app.post("/execute/storage_file_write", response_model=ExecutionResult)
async def execute_storage_file_write(req: StorageFileWriteRequest):
    """
    Write a file to Nextcloud storage.
    """
    return await storage.handle_storage_write(req)


@app.post("/execute/photo_upload", response_model=ExecutionResult)
async def execute_photo_upload(req: PhotoUploadRequest):
    """Store a photo in Nextcloud under a folder, with an optional thumbnail.

    The Garden hub's growth journal posts here: it keeps the metadata and the
    small copy it serves, while the Nextcloud account stays Execution's.
    """
    return await storage.handle_photo_upload(req)


@app.post("/execute/tts", response_model=ExecutionResult)
async def execute_tts(req: TTSRequest):
    """
    Converts text to speech using the local Kokoro engine or Edge-TTS.
    Returns the audio bytes as a base64 encoded string in the detail.
    """
    import base64
    try:
        audio_bytes = await text_to_speech(req.text, voice=req.voice, storybook=req.storybook)
        if not audio_bytes:
            return _fail("TTS generation returned empty bytes", "tts")

        artifact = await create_artifact(
            user_context=req.user_context,
            kind="tts_audio",
            name=artifact_name(req.relative_path, "speech.wav"),
            data=audio_bytes,
            mime_type="audio/wav",
            workspace_id=req.workspace_id,
            generator="kokoro_tts",
            metadata={
                "text": req.text[:2000],
                "voice": req.voice,
                "storybook": req.storybook,
                "workspace_path": req.relative_path,
            },
        )
        detail = {
            "audio_base64": base64.b64encode(audio_bytes).decode('utf-8'),
            "mime_type": "audio/wav",
            "length_bytes": len(audio_bytes)
        }
        if artifact:
            detail["artifact"] = artifact
        return _ok(
            f"TTS generated successfully ({len(audio_bytes)} bytes)",
            "tts",
            detail,
        )
    except Exception as e:
        log.error(f"TTS endpoint error: {e}")
        return _fail(f"TTS generation failed: {e!s}", "tts")


@app.post("/execute/storage_text_to_audio", response_model=ExecutionResult)
async def execute_storage_text_to_audio(req: StorageTextToAudioRequest):
    """
    Converts a text file in Nextcloud storage to an audio file.
    """
    return await storage.handle_storage_tts(req)


@app.post("/execute/learning", response_model=ExecutionResult)
async def execute_system_learning(req: SystemLearningRequest):
    """
    Persist architectural insights and bug resolutions to the RAG ledger.
    """
    return await learning.handle_system_learning(req)


@app.post("/execute/redis", response_model=ExecutionResult)
async def execute_redis_inspect(req: RedisInspectRequest):
    """
    Read-only Redis inspection (ping/get/keys/ttl) for Raven self-tests.
    """
    return await redis_inspect.handle_redis_inspect(req)


@app.post("/execute/index_capabilities", response_model=ExecutionResult)
async def execute_index_capabilities():
    """
    Triggers the JIT Capability Discovery indexing script.
    Allows the agent to refresh its own tool definitions in RAG.
    """
    import subprocess
    import sys

    from services.config import SCRIPTS_DIR
    script_path = os.path.join(os.getcwd(), "scripts", "index_capabilities.py")
    if not os.path.exists(script_path):
        # Fallback for Docker environment
        fallback = os.path.join(SCRIPTS_DIR, "index_capabilities.py")
        if os.path.exists(fallback):
            script_path = fallback

    try:
        log.info(f"Triggering capability indexing: {script_path}")
        # Run the script with current python interpreter and env
        # Ensure PYTHONPATH includes the workspace root for imports
        env = {**os.environ}
        env["PYTHONPATH"] = f"{os.getcwd()}:{os.path.expanduser('~/workspace')}:/app"

        result = await asyncio.to_thread(subprocess.run,
            [sys.executable, script_path],
            capture_output=True,
            text=True,
            env=env
        )

        if result.returncode == 0:
            return _ok(
                "Capabilities re-indexed successfully.",
                "capability_indexer",
                {"output": result.stdout, "log": result.stderr[-4000:]},
            )
        else:
            return _fail(f"Indexing failed (code {result.returncode})", "capability_indexer", {"error": result.stderr, "output": result.stdout})

    except Exception as e:
        log.error(f"Failed to run indexing script: {e}")
        return _fail(f"Subprocess error: {e!s}", "capability_indexer")


# Infrastructure Endpoints
def _tts_default_voice() -> str:
    """Jarvis's voice, as resolved at start (the identity setting, else .env, else Kokoro's af_heart)."""
    from services import config
    return config.DEFAULT_TTS_VOICE or "af_heart"


@app.post("/execute/tts/default")
async def set_tts_default_voice(body: dict):
    """Jarvis's voice changed in Settings (saved in identity): use it from now on, without a restart.

    Internal only, like every route here (``require_internal``).
    """
    from services import config
    voice = str(body.get("voice") or "").strip()
    if not voice:
        raise HTTPException(status_code=400, detail="voice is required")
    config.DEFAULT_TTS_VOICE = voice
    log.info("[tts] Jarvis's voice is now %s", voice)
    return {"status": "SUCCESS", "default": voice}


#: What a voice says when someone tries it in Settings > Voice.
VOICE_SAMPLE = "Hi, I'm Jarvis. This is how I'll sound when I talk to you."


@app.post("/execute/tts/sample")
async def tts_sample(body: dict):
    """A short sample in ``voice`` (or Jarvis's own), for trying a voice before
    choosing it. Unlike /execute/tts it keeps nothing: no artifact is saved."""
    import base64

    voice = str(body.get("voice") or "").strip() or None
    audio = await text_to_speech(VOICE_SAMPLE, voice=voice)
    if not audio:
        raise HTTPException(status_code=502, detail="That voice did not speak")
    return {"audio_base64": base64.b64encode(audio).decode(), "mime_type": "audio/wav"}


@app.post("/execute/tts/server")
async def set_speech_server(body: dict):
    """alpaca's audio server changed in Settings (speech_server_url, saved in identity):
    send speech there from now on, without a restart. Empty speaks here."""
    from services import config
    url = str(body.get("url") or "").strip().rstrip("/")
    if url and not re.fullmatch(r"https?://[^\s/]+(:\d+)?", url):
        raise HTTPException(status_code=400, detail="Give the address as http://<host>:<port>, e.g. http://192.0.2.10:8082")
    config.SPEECH_SERVER_URL = url
    log.info("[tts] speech is now spoken %s", f"by {url}" if url else "here")
    return {"status": "SUCCESS", "url": url}


@app.get("/execute/tts/voices")
async def list_tts_voices():
    """List available voices for the active TTS engine."""
    from services.execution.tts import featured_voices, list_voices
    voices = await list_voices()
    return {"status": "SUCCESS", "voices": voices, "featured": featured_voices(voices),
            "default": _tts_default_voice()}

@app.post("/execute/tts/download")
async def download_tts_voice(voice_type: str = "kokoro-v1.0"):
    """
    Downloads the Kokoro ONNX model, voice pack and phoneme vocabulary if missing.

    Writes into MODELS_DIR, which is where the engine reads from, and reports a
    failure as a failure: this answered SUCCESS after downloading two of the
    three files, which left an engine that could not load.
    """
    log.info(f"[tts] Downloading model files for {voice_type}")
    results, failures = _download_kokoro_files()
    if failures:
        return JSONResponse(
            status_code=502,
            content={
                "status": "FAILURE",
                "results": results,
                "message": "; ".join(failures),
            },
        )
    return {"status": "SUCCESS", "results": results}

def _ma_wrapped_roku(idx, entity_id: str, attrs: dict) -> str | None:
    """The Roku a Music Assistant player drives, from the capability index (None when it drives none).

    The Roku is the one its ``active_queue`` names, else one on the same device
    or in the same area. Nothing is matched by name.
    """
    if idx.integration(entity_id) != "music_assistant":
        return None
    queue = str((attrs or {}).get("active_queue") or "")
    if queue in idx and idx.tv_platform(queue) == "roku":
        return queue
    near = idx.nearby(entity_id, integration="roku")
    return near[0] if near else None


@app.post("/execute/announce", response_model=ExecutionResult)
async def execute_announce(req: AnnouncementRequest):
    """Announce on what the request means, never failing for want of a device name.

    One named device or room goes straight to ``_announce_one``. ``entity_ids``,
    ``rooms``, ``person`` and ``everywhere`` (or nothing named at all) fan out over
    the reachable speakers ``announce_targets`` chooses, and the reply says where
    it played and which were offline.
    """
    from services.execution import announce_targets as at

    # "everywhere" arrives as the flag, or as a device name ("all devices", "the whole house").
    single = (req.entity_id or req.device_name) and not (
        req.entity_ids or req.rooms or req.person or req.everywhere or at.is_everywhere(req.device_name))
    if single and req.device_name and not req.entity_id and not at.names_a_device_kind(req.device_name):
        # "announce to <a family member>" often arrives as a device name; identity says whether it is a person.
        person = await _announce_person_lookup(req.device_name)
        if person is not None:
            return await _announce_fan_out(req, person=person)
    if single:
        return await _announce_one(req)
    return await _announce_fan_out(req)


async def _announce_person_lookup(name: str | None) -> dict | None:
    """Identity's answer for a family member by a spoken name: their devices, or None."""
    if not name or not name.strip():
        return None
    try:
        async with get_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC_URL}/api/internal/person-devices", params={"person": name.strip()},
                headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=5.0))
            if resp.status != 200:
                return None
            body = await resp.json(content_type=None)
    except Exception as e:  # identity down: the name is treated as a device name, as before
        log.warning(f"[announce] Could not ask identity who {name!r} is: {e}")
        return None
    return body if isinstance(body, dict) and body.get("username") else None


async def _announce_push(ctx: UserContext, person: dict, message: str) -> bool:
    """The announcement on the person's phone too, from whoever asked."""
    from services.common import notify

    sender = (ctx.user or "").strip()
    title = f"Announcement from {sender.title()}" if sender and sender != "default" else "Announcement"
    return await notify.send(notify.notice(
        person["username"], "home", title, message, link=notify.link("family", tab="announce"),
        tag="announcement"))


async def _announce_fan_out(req: AnnouncementRequest, person: dict | None = None) -> ExecutionResult:
    """Announce on every target the request means, skipping the unavailable ones and saying so."""
    from services.execution import announce_targets as at
    from services.execution.capability_index import CapabilityIndexError, routing_index

    ctx = req.user_context
    whole_house = bool(req.everywhere or at.is_everywhere(req.device_name))
    if whole_house and not at.may_address_whole_house(ctx):
        # The whole house is a parent's call: everyone else still has the rooms
        # and devices they may use, and is told why the house was not used.
        log.info(f"[announce] whole-house request from non-parent user={ctx.user} role={ctx.family_role}")
        return _fail("Announcing everywhere in the house is for parents and admins. "
                     "Say a room or a device and I will announce there.", "announce")
    if person is None and req.person:
        person = await _announce_person_lookup(req.person)
        if person is None:
            return _fail(f"I don't know who {req.person!r} is in this household.", "announce")
    ha_url, ha_token = hardware_router.hub_pair(ctx)
    if not ha_url or not ha_token or ha_health.is_down(ha_url):
        if person is None:
            return _fail(hardware_router.NO_HUB_MESSAGE, "announce")
        pushed = await _announce_push(ctx, person, req.message)
        if pushed:
            return _ok(f"The home hub is not answering, so I sent it to {person['name']}'s phone.", "announce")
        return _fail(hardware_router.NO_HUB_MESSAGE, "announce")

    idx = None
    try:
        idx = await routing_index(ha_url, ha_token, "announcement targets")
    except CapabilityIndexError as e:
        log.warning(f"[announce] No capability index, choosing targets from states: {e}")
    states = await ha_client.get_states(ha_url, ha_token) or []
    by_state = {s.get("entity_id"): s for s in states if isinstance(s, dict) and s.get("entity_id")}

    targets: list[str] = []
    skipped: list[str] = []
    if req.entity_ids:
        for eid in req.entity_ids:
            if at.reachable(by_state.get(eid)):
                targets.append(eid)
            else:
                skipped.append(at.label(eid, by_state))
    elif req.rooms:
        for room in req.rooms:
            area = (idx.area_id_for(room) or idx.area_in_text(room)) if idx is not None else None
            pick = idx.pick_player(area, room, "announcement", states) if area else None
            if pick and at.reachable(by_state.get(pick)):
                targets.append(pick)
            else:
                skipped.append(at.label(pick, by_state) if pick else room)
    elif person is not None:
        targets, skipped = at.person_players(idx, person.get("devices") or [], by_state)
    else:
        own = None if (req.everywhere or at.is_everywhere(req.device_name)) else at.satellite_player(
            idx, ctx.voice_satellite, by_state)
        if own:
            targets = [own]
        else:
            targets, skipped = at.everywhere(idx, by_state)

    targets = list(dict.fromkeys(targets))
    log.info(f"[announce] fan-out user={ctx.user} person={(person or {}).get('username')} "
             f"targets={targets} skipped={skipped}")

    # Quiet hours: hold non-emergency spoken announcements until morning. The
    # phone push still goes through (it is silent until the person looks), and
    # emergency_bypass (safety alerts) always speaks.
    from services.common import quiet_hours as qh
    from services.common.http import get_client

    try:
        async with get_client() as client:
            settings = await qh.fetch_settings(client)
    except Exception as e:  # Identity down: degrade to the default window
        log.info(f"[announce] quiet-hours settings unavailable: {e}")
        settings = {}
    person_name = (person or {}).get("username") or ctx.user
    room = req.rooms[0] if req.rooms else None
    if qh.is_quiet_hours(settings=settings, person=person_name, room=room,
                         emergency_bypass=bool(req.emergency_bypass)):
        skipped = list(dict.fromkeys(
            [at.label(e, by_state) for e in targets] + skipped))
        targets_for_speech: list[str] = []
    else:
        targets_for_speech = targets

    pushed = None
    if person is not None and await _announce_push(ctx, person, req.message):
        pushed = person["name"]

    async def one(eid: str, first: bool) -> ExecutionResult:
        sub = req.model_copy(update={"entity_id": eid, "device_name": None, "entity_ids": None, "rooms": None,
                                     "group_id": None, "person": None, "everywhere": False,
                                     "save_path": req.save_path if first else None})
        try:
            return await _announce_one(sub)
        except HTTPException as e:
            return _fail(str(e.detail), "announce")
        except Exception as e:
            log.error(f"[announce] {eid} failed: {e}")
            return _fail(str(e), "announce")

    results = await asyncio.gather(*(one(eid, i == 0) for i, eid in enumerate(targets_for_speech)))
    done = [at.label(eid, by_state) for eid, r in zip(targets_for_speech, results, strict=True) if r.status == "SUCCESS"]
    failed = [(at.label(eid, by_state), (r.message or "failed").removeprefix("Announcement failed: "))
              for eid, r in zip(targets_for_speech, results, strict=True) if r.status != "SUCCESS"]
    message = at.summary(done, failed, skipped, pushed)
    detail = {"announced": done, "failed": [n for n, _ in failed], "skipped": skipped, "pushed_to": pushed,
              "targets": targets}

    # Durable, bounded retry outbox for missed targets (best effort: never fails
    # the announcement). Only targets that were actually attempted for speech but
    # failed/unavailable are recorded. Quiet-hours-suppressed targets are NOT
    # recorded as missed (they were held, not failed). The background outbox loop
    # retries due entries and delivers the digest; we never process the outbox here
    # with this request's payload.
    from services.execution import announce_outbox as outbox

    r = None
    try:
        from redis.asyncio import Redis

        from services.config import REDIS_URL as _OUTBOX_REDIS_URL
        r = Redis.from_url(_OUTBOX_REDIS_URL, decode_responses=True)

        announce_id = outbox.new_id()
        try:
            backoff_s = int(settings.get("announce_retry_backoff_s") or outbox.DEFAULT_BACKOFF_S)
        except (TypeError, ValueError):
            backoff_s = outbox.DEFAULT_BACKOFF_S

        missed = []
        for eid in targets_for_speech:
            label = at.label(eid, by_state)
            if label in done:
                continue  # idempotent: already delivered, never recorded as missed
            why = next((w for n, w in failed if n == label),
                       "offline" if label in skipped else "not delivered")
            target_room = at.room_for(idx, eid, by_state, rooms=req.rooms)
            missed.append({"entity_id": eid, "label": label, "why": why, "room": target_room})
        if missed:
            room_hint = str(req.rooms[0]).strip() if (req.rooms and len(req.rooms) == 1 and req.rooms[0]) else None
            payload = {
                "message": req.message,
                "voice": getattr(req, "voice", None),
                "tts_engine": req.tts_engine,
                "volume": req.volume,
                "emergency_bypass": bool(req.emergency_bypass),
                "user": ctx.user,
                "room": room_hint,
                "user_context": ctx.model_dump(mode="json") if hasattr(ctx, "model_dump") else {},
            }
            await outbox.record_missed(r, announce_id, missed, backoff_s,
                                       emergency_bypass=bool(req.emergency_bypass),
                                       payload=payload)
    except Exception as e:
        log.info(f"[announce] outbox unavailable: {e}")
    finally:
        if r is not None:
            await r.aclose()

    if done or pushed:
        return ExecutionResult(status="SUCCESS", message=message, service="announce", detail=detail)
    return ExecutionResult(status="FAILURE", message=message, service="announce", detail=detail)


async def _announce_one(req: AnnouncementRequest) -> ExecutionResult:
    """One announcement on one device (``entity_id``, else resolved from ``device_name``)."""
    ctx = req.user_context
    target_player = req.entity_id

    # The caller's own hub login, else the hub's (hardware_router.hub_login). On the
    # hub's login the chosen speaker is checked against what the caller may control.
    on_hub_login = not _has_own_hub_login(ctx)
    ha_url, ha_token = hardware_router.hub_pair(ctx)
    if not ha_url or not ha_token:
        if ctx.mass_url and ctx.mass_token and (req.entity_id or req.device_name):
            # No hub at all, but a speaker can still be reached directly.
            ha_url, ha_token = "", ""
        else:
            return _fail(hardware_router.NO_HUB_MESSAGE, "announce")

    # The hub's capability index decides which device a room means and which entities belong
    # together; a plain HA (no index) is the logged fallback, any other index failure is reported.
    from services.execution.capability_index import CapabilityIndexError, routing_index

    announce_idx = None
    if ha_url and ha_token and not ha_health.is_down(ha_url):
        try:
            announce_idx = await routing_index(ha_url, ha_token, "announcement target")
        except CapabilityIndexError as e:
            return _fail(f"Could not choose the announcement device: {e}", "announce")

    # Entity resolution: if entity_id is missing, resolve from device_name
    if not target_player and req.device_name and announce_idx is not None:
        area_id = announce_idx.area_in_text(req.device_name)
        if area_id is not None:
            target_player = announce_idx.pick_player(
                area_id, req.device_name, "announcement", await ha_client.get_states(ha_url, ha_token) or [])
            if not target_player:
                return _fail(f"Nothing in {announce_idx.area_name(area_id)} can play an announcement.", "announce")
            log.info(f"[announce] device_name='{req.device_name}' -> area {area_id} -> {target_player}")
    if not target_player and req.device_name:
        target_player = await ha_client.resolve_entity_by_name(ha_url, ha_token, req.device_name, "media_player")
        if target_player:
            log.info(f"[announce] Resolved device_name='{req.device_name}' -> entity_id='{target_player}'")
        elif not ha_url or ha_health.is_down(ha_url):
            # No HA to look the name up in; the direct routes match on this slug.
            target_player = ha_client.sanitize_entity_id("media_player", req.device_name)
        else:
            return _fail(f"Could not find media_player matching '{req.device_name}'. Available devices: check HA entity list.", "announce")

    if not target_player:
        return _fail("entity_id or device_name is required for announcements", "announce")

    if announce_idx is not None and target_player not in announce_idx:
        # A bare object id ("den_speaker"): the device that can play sound with that id.
        by_object_id = [e for e in announce_idx.media_targets() if e.split(".", 1)[-1] == target_player]
        if not by_object_id:
            return _fail(f"{target_player!r} is not a device on the hub that can play sound.", "announce")
        target_player = by_object_id[0]
    elif announce_idx is None and not target_player.startswith(("media_player.", "assist_satellite.")):
        target_player = f"media_player.{target_player}"

    if on_hub_login and ha_url and not await verify_entity_access(ctx, target_player):
        raise HTTPException(status_code=403, detail="Access denied to this device")

    log.info(f"[announce] START user={ctx.user} target={target_player} msg='{req.message}'")

    # 0. Capture initial state for restoration
    all_states = await ha_client.get_states(ha_url, ha_token) or []
    initial_state = None
    for s in all_states:
        if s.get("entity_id") == target_player:
            initial_state = s
            break

    if initial_state and initial_state.get("state") == "unavailable":
        # The hub cannot reach it. Another player on the same device or in the same room stands in;
        # with none, say it is offline instead of waiting out a wake-up that cannot happen.
        from services.execution import announce_targets as at

        by_state = {s.get("entity_id"): s for s in all_states if isinstance(s, dict)}
        stand_in = at.alternative_for(announce_idx, target_player, by_state)
        if stand_in is None:
            return _fail(f"{at.label(target_player, by_state)} is offline (the hub reports it unavailable), "
                         "so I could not announce there.", "announce")
        log.info(f"[announce] {target_player} is unavailable; announcing on {stand_in} instead")
        target_player, initial_state = stand_in, by_state.get(stand_in)

    # What is REALLY playing on the target device, from all of its entities (the capability index,
    # never names): a Music Assistant queue is not the playback when the Cast or Android TV entity
    # of the same device shows another app (YouTube, Netflix, ...).
    by_state = {s.get("entity_id"): s for s in all_states if isinstance(s, dict)}
    really, certain = screen_in_use(target_player, all_states, announce_idx)

    tv_shows_another_app = bool(really.get("is_screen") and really.get("is_streaming_app")
                                and not really.get("is_ma"))
    reopen_app_id = ""
    if tv_shows_another_app and certain and req.emergency_bypass:
        # Only an emergency may interrupt the video: not through Music Assistant, and the previous
        # app is reopened after the announcement.
        reopen_app_id = str(really.get("app_id") or "")
    elif tv_shows_another_app and not req.emergency_bypass:
        # A routine announcement does not go to the TV while it really shows another app: another
        # speaker or voice satellite of the same room (not the TV) speaks instead; with none, the
        # TV gets an on-screen notice where it can show one, and the phone notification goes as today.
        alternative = room_alternative(announce_idx, target_player, by_state) \
            if announce_idx is not None else None
        if alternative and on_hub_login and not await verify_entity_access(ctx, alternative):
            alternative = None  # the room's other speaker is not this caller's to use
        if alternative is not None and alternative != target_player:
            log.info(f"[announce] {target_player} is showing {really.get('app_id') or 'another app'}; "
                     f"announcing on {alternative} instead")
            target_player = alternative
            initial_state = by_state.get(alternative) or {"entity_id": alternative,
                                                          "state": "unknown", "attributes": {}}
        elif certain:
            notice_shown = await show_screen_notice(ha_url, ha_token, target_player, req.message,
                                                    announce_idx)
            name = str(((initial_state or {}).get("attributes") or {}).get("friendly_name") or target_player)
            return _ok(
                f"Announcement not spoken on {name}: it is showing "
                f"{really.get('app_id') or 'another app'}; "
                f"on-screen notice {'shown' if notice_shown else 'not available'}.",
                "announce",
            )

    # The attributes every step below reads (the TTS branch rebinding them used to leave the
    # restore path of a non-kokoro announcement with no ``attrs`` at all).
    attrs: dict[str, Any] = dict((initial_state or {}).get("attributes") or {})

    # Detect if this is an MA-wrapped Roku and store both entities (works even when state=='off' and app_id is None)
    ma_player_entity = None
    if initial_state:
        attrs = initial_state.get("attributes", {})
        log.info(f"[announce] Checking for MA-wrapped Roku: app_id={attrs.get('app_id')}, mass_player_type={attrs.get('mass_player_type')}, active_queue={attrs.get('active_queue')}")
        index_roku = _ma_wrapped_roku(announce_idx, target_player, attrs) if announce_idx is not None else None
        if index_roku:
            # The index says this is a Music Assistant player driving a Roku (by its queue, its device or its area).
            ma_player_entity = target_player
            chosen = next((s for s in all_states if s.get("entity_id") == index_roku), None)
            log.info(f"[announce] MA-wrapped Roku (capability index): MA={ma_player_entity}, Roku={index_roku}")
            target_player = index_roku
            initial_state = chosen or {"entity_id": index_roku, "state": "unknown", "attributes": {}}
        elif announce_idx is None and (
                attrs.get("app_id") == "music_assistant" or attrs.get("mass_player_type") == "player"):
            active_queue = (attrs.get("active_queue") or "").lower()
            if "roku" in active_queue:
                # This is an MA player wrapping a Roku - store MA entity for audio
                ma_player_entity = target_player
                ma_friendly = (attrs.get("friendly_name") or "").lower().strip()
                # Find the matching Roku media_player entity for ECP control (prefer friendly name match)
                matched_roku = None
                fallback_roku = None
                for s in all_states:
                    eid = s.get("entity_id", "")
                    if not eid.startswith("media_player.") or eid == ma_player_entity:
                        continue
                    s_attrs = s.get("attributes", {})
                    s_friendly = (s_attrs.get("friendly_name") or "").lower().strip()
                    if "roku" in eid.lower() or "roku" in s_friendly:
                        if fallback_roku is None:
                            fallback_roku = s
                        if ma_friendly and s_friendly and (ma_friendly in s_friendly or s_friendly in ma_friendly):
                            matched_roku = s
                            break
                chosen_roku = matched_roku or fallback_roku
                if chosen_roku is not None:
                    eid = chosen_roku.get("entity_id", "")
                    log.info(f"[announce] MA-wrapped Roku: MA={ma_player_entity}, Roku={eid}")
                    target_player = eid
                    initial_state = chosen_roku
                else:
                    log.warning(f"[announce] No Roku entity found in all_states ({len(all_states)} entities)")

    # Pass MA player entity in attributes for announce handler
    if ma_player_entity and initial_state:
        if "attributes" not in initial_state:
            initial_state["attributes"] = {}
        initial_state["attributes"]["_ma_player_entity"] = ma_player_entity
        log.info(f"[announce] Stored _ma_player_entity={ma_player_entity} in initial_state")

    # Get loaded components for device type detection
    config = await ha_client.get_config(ha_url, ha_token) or {}
    loaded_components = set(config.get("components", []))

    was_off = initial_state and initial_state.get("state") in ("off", "unavailable", "standby")
    log.info(f"[announce] Initial state: {initial_state.get('state') if initial_state else 'unknown'}, was_off={was_off}")

    # 1. Power on if needed (a voice satellite is always up; it has no media_player to switch on)
    if was_off and not target_player.startswith("assist_satellite."):
        log.info(f"[announce] Device was {initial_state.get('state') if initial_state else 'unknown'}, turning on...")
        attrs = initial_state.get("attributes", {}) if initial_state else {}
        initial_state_str = initial_state.get("state", "unknown") if initial_state else "unknown"
        device_type = detect_tv_type(target_player, initial_state_str, attrs, loaded_components,
                                     platform=announce_idx.tv_platform(target_player) if announce_idx else None)

        # Samsung TVs need longer wait time (15-30s to boot)
        if device_type == "samsung":
            await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", target_player, {})
            await asyncio.sleep(15.0)
        elif device_type == "webos":
            await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", target_player, {})
            await asyncio.sleep(10.0)
        else:
            await ha_client.call_service(ha_url, ha_token, "media_player", "turn_on", target_player, {})
            await asyncio.sleep(2.0)

    # 2. Set volume. A Music Assistant player is not touched here: it is handed the level as the
    # announcement's announce_volume and sets and restores it itself. A voice satellite has no
    # media_player volume of its own: its announce service plays at the node's own level.
    from services.execution.announce_handlers import _is_ma_player
    target_attrs = (initial_state or {}).get("attributes") or {}
    is_satellite = target_player.startswith("assist_satellite.")
    if not is_satellite and not _is_ma_player(target_attrs, target_player):
        await ha_client.call_service(ha_url, ha_token, "media_player", "volume_set", target_player, {"volume_level": req.volume})

    # 3. TTS & Dispatch
    result = {"ok": False, "error": "No engine selected"}
    media_url = None

    if req.tts_engine == "kokoro":
        try:
            log.info(f"[announce] Generating TTS audio (engine=kokoro, storybook={req.storybook})")
            audio_bytes = await text_to_speech(req.message, storybook=req.storybook)
            if not audio_bytes:
                return _fail("Kokoro returned empty audio", "announce")

            log.info(f"[announce] TTS generated: {len(audio_bytes)} bytes")
            media_id = f"tts-{uuid4().hex[:8]}"
            cache_temp_audio(media_id, audio_bytes)
            log.info(f"[announce] Audio cached: media_id={media_id}, cache_size={len(TEMP_AUDIO_CACHE)}")

            public_host = get_public_host()
            # Use dedicated media port 8888 (accessible externally)
            media_url = media_file_url(media_id, ctx.user, public_host)
            log.info(f"[announce] Media URL: {media_url}")

            # VERIFY: Ensure media endpoint is accessible before dispatching to HA
            log.info("[announce] Verifying media endpoint accessibility...")
            media_ready = False
            for attempt in range(5):
                try:
                    async with get_client() as client:
                        resp = await client.get(media_url, timeout=aiohttp.ClientTimeout(total=2.0))
                        body = await resp.read()
                        if resp.status == 200 and len(body) > 0:
                            media_ready = True
                            log.info(f"[announce] Media endpoint verified: {len(body)} bytes, content-type={resp.headers.get('content-type')}")
                            break
                        else:
                            log.warning(f"[announce] Media check attempt {attempt+1}/5: status={resp.status}, size={len(body)}")
                except Exception as e:
                    log.warning(f"[announce] Media check attempt {attempt+1}/5 failed: {e}")

                if attempt < 4:
                    await asyncio.sleep(0.5)

            if not media_ready:
                log.error(f"[announce] Media endpoint not accessible after 5 attempts. URL: {media_url}")
                return _fail("Media endpoint not accessible - file not served correctly", "announce")

            # Get entity attributes for TV type detection
            attrs = initial_state.get("attributes", {}) if initial_state else {}
            initial_state_str = initial_state.get("state", "unknown") if initial_state else ""

            # Dispatch to TV-specific handler
            log.info(f"[announce] Dispatching: target={target_player}, state={initial_state_str}, attrs_keys={list(attrs.keys())}, _ma_player={attrs.get('_ma_player_entity')}")
            from services.execution.announce_handlers import dispatch_announce
            result = await dispatch_announce(ha_url, ha_token, target_player, media_url, req.volume or 0.5,
                                             initial_state_str, attrs, loaded_components, message=req.message,
                                             avoid_music_assistant=bool(reopen_app_id))
            log.info(f"[announce] Dispatch result: {result}")

            if req.save_path:
                from services.execution.handlers import storage as storage_handler
                from services.execution.schemas import StorageFileWriteRequest
                await storage_handler.handle_storage_write(StorageFileWriteRequest(
                    user_context=ctx, path=req.save_path, content=audio_bytes.decode('utf-8', errors='replace')
                ))
        except Exception as e:
            log.error(f"[announce] Kokoro failed: {e}")
            result = {"ok": False, "error": str(e)}

    # Home Assistant down: the audio is already made, so take it to the speaker
    # directly (Music Assistant, then Cast) instead of through HA's integrations.
    direct = False
    ha_down = not ha_url or ha_health.is_down(ha_url) or ha_health.is_unreachable_result(result)
    if not result.get("ok") and media_url and ha_down:
        from services.execution.direct_announce import announce_direct

        log.warning(f"[announce] Home Assistant is unreachable; announcing on {target_player} directly")
        result = await announce_direct(target_player, media_url, req.volume, ctx)
        direct = bool(result.get("ok"))
        log.info(f"[announce] Direct result: {result}")

    # Fallback: Music Assistant (MASS) play_announcement
    if not result.get("ok") and media_url and not ha_down:
        log.info("[announce] Attempting Music Assistant (MASS) play_announcement...")
        # Resolve to MA player entity if target is a Roku
        fallback_target = target_player
        if attrs.get("_ma_player_entity"):
            fallback_target = attrs["_ma_player_entity"]
            log.info(f"[announce] Using MA player for fallback: {fallback_target}")
        from services.execution.announce_handlers import ma_play_announcement
        result = await ma_play_announcement(ha_url, ha_token, fallback_target, media_url, req.volume or 0)

    # Last resort: local Piper (try tts.piper, then tts.speak with tts.piper entity)
    if not result.get("ok") and not ha_down:
        log.info("[announce] Falling back to HA Piper...")
        # The spoken payload alone goes plain: the written notifications keep their text.
        from services.common.spoken_text import plain_speech

        spoken_message = plain_speech(req.message)
        result = await ha_client.call_service(ha_url, ha_token, "tts", "piper", target_player, {
            "message": spoken_message
        })
        if not result.get("ok"):
            result = await ha_client.call_service(
                ha_url, ha_token, "tts", "speak", "tts.piper",
                {"media_player_entity_id": target_player, "message": spoken_message},
            )

    # 4. Confirm the playback (evidence, never a second send). A route that confirmed delivery
    # itself (Roku's ECP launch, an LG toast) has nothing to poll for, and a direct play was
    # confirmed by the route that made it (HA cannot be asked anyway).
    #
    # This check only says whether the speaker was *seen* playing. A satellite does not publish
    # the clip's URL, and a short clip has often finished by the first poll, so "not confirmed"
    # says nothing about whether the announcement was heard. Treating it as a failure made the
    # model re-send an announcement that had already played (the family heard it twice), so the
    # delivery, not the poll, decides the answer.
    unconfirmed = ""
    if result.get("ok") and media_url and not direct and not result.get("method"):
        attrs = initial_state.get("attributes", {}) if initial_state else {}
        initial_state_str = initial_state.get("state", "unknown") if initial_state else "unknown"
        device_type = detect_tv_type(target_player, initial_state_str, attrs, loaded_components,
                                     platform=announce_idx.tv_platform(target_player) if announce_idx else None)
        # The handler may have played it on the TV's Cast, AirPlay or Music Assistant player: watch that one.
        verify_target = result.get("target") or target_player
        if verify_target != target_player:
            from services.execution.announce_handlers import _is_ma_player
            sib = await ha_client.get_state(ha_url, ha_token, verify_target) or {}
            sib_attrs = sib.get("attributes") or {}
            device_type = "music_assistant" if _is_ma_player(sib_attrs, verify_target) else detect_tv_type(
                verify_target, sib.get("state", "unknown"), sib_attrs, loaded_components)
        log.info(f"[announce] Verifying playback on {verify_target} ({device_type})...")

        # TVs need longer verification timeout
        verify_timeout = 30 if device_type in ("samsung", "webos", "roku") else 15

        verification = await verify_playback(ha_url, ha_token, verify_target, media_url, timeout=verify_timeout, device_type=device_type)
        if verification["verified"]:
            log.info(f"[announce] Playback VERIFIED: {verification['detail']}")
        else:
            # Not a failure: the clip was taken by the speaker. Say what was seen so a
            # genuinely silent device can still be told apart in the logs.
            log.warning(f"[announce] Playback NOT observed on {verify_target}: {verification['detail']}")
            unconfirmed = str(verification.get("detail") or "").strip()

    # 5. Quick confirmation via logbook (faster than polling state)
    if result.get("ok") and not direct:
        try:
            log_entries = await ha_client.get_logbook(ha_url, ha_token, target_player, days=1)
            if log_entries:
                latest = log_entries[-1]
                log.info(f"[announce] Logbook confirms: {latest.get('state', '?')} - {latest.get('message', '')[:80]}")
        except Exception as e:
            log.debug(f"[announce] Logbook check skipped: {e}")

    if direct:
        # Music Assistant restores what the speaker was playing itself, and HA
        # (which the restore below talks to) is not answering.
        via = "Music Assistant" if result.get("route") == "mass_direct" else "Cast"
        return _ok(
            f"Announcement played on {result.get('target') or target_player} directly through {via} "
            "(the home hub is down).",
            "announce",
        )

    # Wait for the announcement to finish before restoring: the clip's real length, read from its header
    if result.get("ok"):
        await asyncio.sleep(announce_clips.restore_delay(media_url))

    # 6. Restore initial state for ALL devices
    device_type = detect_tv_type(target_player, initial_state.get("state", "unknown") if initial_state else "unknown", initial_state.get("attributes", {}) if initial_state else {}, loaded_components,
                                 platform=announce_idx.tv_platform(target_player) if announce_idx else None)

    # For Roku: restore the MA player entity (where volume/source/playback state lives)
    restore_target = target_player
    if device_type == "roku" and attrs.get("_ma_player_entity"):
        restore_target = attrs["_ma_player_entity"]
        log.info(f"[announce] Using MA player for state restoration: {restore_target}")

    # Roku devices: never turn off after announcement (they handle their own power)
    # Other devices: only turn off if truly off/unavailable
    truly_off = initial_state and initial_state.get("state") in ("off", "unavailable")
    if truly_off and result.get("ok") and device_type != "roku":
        log.info("[announce] Restoring device to previous state (turning off)...")
        await ha_client.call_service(ha_url, ha_token, "media_player", "turn_off", restore_target, {})
        await asyncio.sleep(1)
    elif initial_state and result.get("ok"):
        # Restore volume, source, and resume playback if device was playing
        init_attrs = initial_state.get("attributes", {})
        initial_state_str = initial_state.get("state", "unknown")

        # Restore volume
        saved_volume = init_attrs.get("volume_level")
        if saved_volume is not None:
            current_state = await ha_client.get_state(ha_url, ha_token, restore_target)
            if current_state:
                current_volume = current_state.get("attributes", {}).get("volume_level")
                if current_volume is not None and abs(current_volume - saved_volume) > 0.01:
                    log.info(f"[announce] Restoring volume from {current_volume} to {saved_volume}")
                    await ha_client.call_service(ha_url, ha_token, "media_player", "volume_set", restore_target, {"volume_level": saved_volume})

        # Restore source/input
        saved_source = init_attrs.get("source")
        if saved_source:
            current_state = await ha_client.get_state(ha_url, ha_token, restore_target)
            if current_state:
                current_source = current_state.get("attributes", {}).get("source")
                if current_source != saved_source:
                    log.info(f"[announce] Restoring source from '{current_source}' to '{saved_source}'")
                    await ha_client.call_service(ha_url, ha_token, "media_player", "select_source", restore_target, {"source": saved_source})
                    await asyncio.sleep(2)

        # Resume playback if device was playing/paused -- but only what was really playing.
        # Music Assistant restores its own queue, and a stale queue (a song left long ago while
        # the Cast or Android TV entity of the TV shows YouTube, Netflix, ...) is never restarted.
        if initial_state_str in ("playing", "paused"):
            really_now = real_playing(restore_target, all_states, announce_idx)
            if really_now.get("is_ma"):
                log.info(f"[announce] Not resuming media on Music Assistant player {restore_target}: "
                         "it restores its own queue")
            elif not really_now.get("entity_id"):
                log.info(f"[announce] Not resuming media on {restore_target}: nothing was really playing")
            elif really_now.get("is_streaming_app"):
                log.info(f"[announce] Not resuming media on {restore_target}: "
                         f"{really_now.get('app_id')} was really playing, not the saved media")
            else:
                saved_media = init_attrs.get("media_content_id")
                saved_position = init_attrs.get("media_position")
                if saved_media:
                    log.info(f"[announce] Resuming previous media on {restore_target}")
                    await ha_client.call_service(ha_url, ha_token, "media_player", "play_media", restore_target,
                        {"media_content_id": saved_media, "media_content_type": init_attrs.get("media_content_type", "url")})
                    if saved_position and initial_state_str == "playing":
                        await asyncio.sleep(2)
                        await ha_client.call_service(ha_url, ha_token, "media_player", "media_seek", restore_target,
                            {"seek_position": saved_position})
                else:
                    # No media URL saved, just restore play/pause state
                    if initial_state_str == "playing":
                        await ha_client.call_service(ha_url, ha_token, "media_player", "media_play", restore_target)
                    elif initial_state_str == "paused":
                        await ha_client.call_service(ha_url, ha_token, "media_player", "media_pause", restore_target)

        # Restore mute state
        saved_muted = init_attrs.get("is_volume_muted")
        if saved_muted is not None:
            current_state = await ha_client.get_state(ha_url, ha_token, restore_target)
            if current_state:
                current_muted = current_state.get("attributes", {}).get("is_volume_muted", False)
                if current_muted != saved_muted:
                    log.info(f"[announce] Restoring mute state to {saved_muted}")
                    await ha_client.call_service(ha_url, ha_token, "media_player", "volume_mute", restore_target,
                        {"is_volume_muted": saved_muted})

    # An emergency that interrupted a video reopens the previous app once the announcement has played.
    if reopen_app_id and result.get("ok"):
        reopened = await reopen_app(ha_url, ha_token, target_player, reopen_app_id, announce_idx)
        if not reopened:
            log.warning(f"[announce] Could not reopen {reopen_app_id} on {target_player} "
                        "after the announcement")

    if result.get("ok"):
        if unconfirmed:
            # Delivered, but the speaker was not seen playing it. Never a failure (that made the
            # model announce again); the answer says the clip was sent and the confirmation was not seen.
            name = str(((initial_state or {}).get("attributes") or {}).get("friendly_name") or target_player)
            return _ok(f"Announcement sent to {name}, but the hub did not confirm it played "
                       f"({unconfirmed}).", "announce", dict(result.get("verification") or {},
                                                            unconfirmed=unconfirmed))
        return _ok(f"Announcement sent successfully to {target_player}.", "announce")
    return _fail(f"Announcement failed: {result.get('error')}", "announce", result)

#: At most this many entities go back to a model (the UI's lists use ``/execute/entity/search``).
MODEL_ENTITY_SEARCH_CAP = 25
#: The domains a search for a kind of device ("office speaker", "the den TV") means.
SOUND_DEVICE_DOMAINS = ("media_player", "assist_satellite")


@app.post("/execute/entity_search", response_model=ExecutionResult)
async def execute_entity_search_for_model(req: EntitySearchRequest):
    """The tool a model calls: what ``execute_entity_search`` finds, shaped so the answer is readable.

    Reachable entities first, one entity per physical device and domain (a stale
    "_2" copy or a second player of the same speaker is folded into the one that
    works), a device kind ("speaker", "TV") searched among players and satellites
    only, never their diagnostic sensors, and at most ``MODEL_ENTITY_SEARCH_CAP``
    results. A model shown 122 matches with the dead ones on top told the family
    no speaker was available.
    """
    return await _entity_search(req, for_model=True)


@app.post("/execute/entity/search", response_model=ExecutionResult)
async def execute_entity_search(req: EntitySearchRequest):
    """Search for HA entities by name, domain, area, or state."""
    return await _entity_search(req, for_model=False)


def _model_entity_results(results: list[dict], search_idx: Any) -> tuple[list[dict], int]:
    """Available before unavailable (order otherwise kept), duplicates of one device folded; how many were folded."""
    from services.execution import announce_targets as at

    ordered = sorted(results, key=lambda r: 1 if r.get("state") in at.UNREACHABLE_STATES else 0)
    seen: set[tuple[str, str]] = set()
    kept: list[dict] = []
    for r in ordered:
        eid = r["entity_id"]
        device = search_idx.device_of(eid) if search_idx is not None and eid in search_idx else None
        # The same name with a number on the end ("Den TV 2", media_player.den_tv_2) is the same device added again.
        name = re.sub(r"[\s_]*\d+$", "", norm_name(r.get("friendly_name") or eid.split(".", 1)[-1]))
        keys = {(r["domain"], f"name:{name}")} | ({(r["domain"], f"device:{device}")} if device else set())
        # Folded: an unavailable copy of something already listed, or a second player of one speaker.
        # Two working lights called "Lamp 1" and "Lamp 2" are both kept.
        if keys & seen and (r.get("state") in at.UNREACHABLE_STATES
                            or (r["domain"] == "media_player" and (r["domain"], f"device:{device}") in seen)):
            continue
        seen |= keys
        kept.append(r)
    return kept, len(results) - len(kept)


def norm_name(text: str) -> str:
    """A device name compared without case, punctuation or spacing differences."""
    from services.execution.capability_index import norm

    return norm(text)


async def _entity_search(req: EntitySearchRequest, *, for_model: bool) -> ExecutionResult:
    ctx = req.user_context
    # The caller's own hub login, else the hub's: results are filtered by can_view below.
    ha_url, ha_token = hardware_router.hub_pair(ctx)
    if not ha_url or not ha_token:
        return _fail(hardware_router.NO_HUB_MESSAGE, "entity_search")

    # Non-admins only ever see entities they may control. `None` means Identity
    # is unreachable and we have no cached answer: allow rather than hide the
    # whole house (see entity_access for the degraded-mode contract).
    permissions: EntityPermissions | None = None
    if not ctx.is_admin:
        permissions = await load_entity_permissions(ctx.user, ctx.is_admin)

    stale_at: float | None = None
    try:
        all_states = await ha_client.get_states(ha_url, ha_token, strict=True)
    except Exception as e:
        # An empty list here used to mean "found 0 matching entities", which
        # reads as a fact about the house rather than a failed read. With HA
        # unreachable, answer from the last states it reported, and say when.
        from services.execution import ha_snapshot

        snapshot = await ha_snapshot.recall(ha_url) if ha_health.is_down(ha_url) else None
        if snapshot is None:
            return _fail(f"Could not reach Home Assistant to search: {type(e).__name__}.", "entity_search")
        all_states, stale_at = snapshot

    # Areas are the hub's registry (name or alias), not text inside entity ids; a plain HA
    # (no capability index, logged) keeps the old attribute match. Any other index failure is reported.
    search_idx = None
    want_area_id: str | None = None
    if stale_at is None:
        from services.execution.capability_index import CapabilityIndexError, UnknownAreaError, routing_index

        try:
            search_idx = await routing_index(ha_url, ha_token, "entity search")
            if search_idx is not None and req.area:
                want_area_id = search_idx.require_area(req.area)
        except (CapabilityIndexError, UnknownAreaError) as e:
            return _fail(f"Could not search by area: {e}", "entity_search")
    results = []

    search_terms = req.query.lower().split()
    from services.execution.announce_targets import names_a_device_kind

    # "office speaker" means the speaker, not its IP-address sensor (a model's search only).
    kind_search = for_model and names_a_device_kind(req.query)

    for state in all_states:
        eid = state.get("entity_id", "")
        attrs = state.get("attributes", {})
        friendly = attrs.get("friendly_name", "").lower()
        device_class = attrs.get("device_class", "")
        area = attrs.get("area_id", "") or state.get("area_id", "")
        if search_idx is not None:
            area = search_idx.area_name(search_idx.area_of(eid)) or ""
        current_state = state.get("state", "")

        # Protected entities are hidden outright from anyone not on the permit
        # list, even if a stale DeviceAssignment row still names them.
        if not can_view(permissions, eid):
            continue
        # A duplicate device's hidden copy is never offered to the model; naming it still works.
        if search_idx is not None and search_idx.hidden(eid):
            continue
        if req.controllable_only:
            entity_domain = eid.split('.')[0] if '.' in eid else ''
            if entity_domain not in CONTROLLABLE_DOMAINS:
                continue

        # Apply filters
        if req.domain:
            allowed_domains = [d.strip() for d in req.domain.split(',') if d.strip()]
            entity_domain = eid.split('.')[0] if '.' in eid else ''
            if allowed_domains and entity_domain not in allowed_domains:
                continue
        elif kind_search and eid.split(".", 1)[0] not in SOUND_DEVICE_DOMAINS:
            continue
        if want_area_id is not None:
            if search_idx.area_of(eid) != want_area_id:
                continue
        elif req.area and req.area.lower() not in area.lower():
            continue
        if req.state and req.state.lower() != current_state.lower():
            continue

        # Search matching
        if search_terms:
            searchable = f"{eid} {friendly} {device_class} {area}".lower()
            if not any(term in searchable for term in search_terms):
                continue

        attr_keys = (
            "brightness", "color_temp", "color_mode", "min_mireds", "max_mireds",
            "hvac_modes", "hvac_action", "temperature", "current_temperature",
            "min_temp", "max_temp", "target_temp_step", "target_temp_low",
            "target_temp_high", "preset_mode", "preset_modes", "fan_mode",
            "fan_modes", "swing_mode", "swing_modes", "swing_horizontal_mode",
            "swing_horizontal_modes", "humidity", "current_humidity",
            "min_humidity", "max_humidity", "volume_level", "is_volume_muted",
            "media_title", "media_artist", "current_position", "percent_open",
        )
        attributes = {k: attrs[k] for k in attr_keys if attrs.get(k) is not None}

        results.append({
            "entity_id": eid,
            "friendly_name": attrs.get("friendly_name", ""),
            "state": current_state,
            "domain": eid.split(".")[0] if "." in eid else "",
            "device_class": device_class,
            # The unit a sensor reads in (°F, %, kWh), for widgets and cards.
            "unit_of_measurement": attrs.get("unit_of_measurement", ""),
            "area_id": (search_idx.area_of(eid) or "") if search_idx is not None else area,
            "area": area,
            "app_id": attrs.get("app_id", ""),
            "source": attrs.get("source", ""),
            "source_list": attrs.get("source_list", [])[:5],
            "supported_features": attrs.get("supported_features", 0),
            "platform": ((search_idx.tv_platform(eid) or "unknown") if search_idx is not None and eid in search_idx
                         else _detect_media_platform(eid, attrs)),
            "attributes": attributes,
            "last_changed": state.get("last_changed"),
            "last_updated": state.get("last_updated"),
        })

    # Sort by relevance: exact matches first, then partial
    if search_terms:
        def relevance_score(r):
            score = 0
            searchable = f"{r['entity_id']} {r['friendly_name']}".lower()
            for term in search_terms:
                if term in searchable:
                    score += 1
                if term == r['friendly_name']:
                    score += 10
            return score
        results.sort(key=relevance_score, reverse=True)
    else:
        # Browse mode (empty query): stable alphabetical order so domain
        # lists aren't cut arbitrarily by HA state order.
        results.sort(key=lambda r: (r.get("friendly_name") or r["entity_id"]).lower())

    folded = 0
    if for_model:
        results, folded = _model_entity_results(results, search_idx)
    limit = max(1, min(int(req.limit or 200), MODEL_ENTITY_SEARCH_CAP if for_model else 1000))
    detail: dict[str, Any] = {"entities": results[:limit], "total": len(results), "limit": limit}
    message = f"Found {len(results)} matching entities."
    if for_model:
        offline = sum(1 for r in results if r.get("state") == "unavailable")
        detail.update(duplicates_folded=folded, unavailable=offline)
        if len(results) > limit:
            message += f" Showing the first {limit}; add an area or domain to narrow it."
        if offline:
            message += (f" {offline} of them are unavailable (offline or stale copies); the rest are reachable, "
                        "and a TV that is off can still be turned on and announced on.")
    if stale_at is not None:
        from services.execution import ha_snapshot

        # Never let a last-known state pass as the current one.
        when = ha_snapshot.age_phrase(stale_at)
        detail.update(stale=True, as_of=stale_at, as_of_phrase=when)
        message = (
            f"The home hub is down. Found {len(results)} matching entities; these are their "
            f"last known states, from {when}."
        )
    return ExecutionResult(status="SUCCESS", message=message, service="entity_search", detail=detail)

@app.post("/execute/ha_service", response_model=ExecutionResult)
async def execute_ha_service(req: HAServiceRequest):
    ctx = req.user_context

    if req.entity_id and not await verify_entity_access(ctx, req.entity_id, service=req.service):
        return _fail(
            f"Access denied to '{req.entity_id}' for user '{ctx.user}'.",
            "ha_service",
        )

    # Pre-flight check: detect unavailable/unknown entities before calling HA
    login = hardware_router.hub_login(ctx)
    if req.entity_id and login:
        try:
            current = await ha_client.get_state(login[0], login[1], req.entity_id)
            if current:
                state = current.get("state", "").lower()
                friendly = current.get("attributes", {}).get("friendly_name", req.entity_id)
                if state == "unavailable":
                    return ExecutionResult(
                        status="FAILURE",
                        message=(
                            f"The device '{friendly}' ({req.entity_id}) is currently unavailable. "
                            "It may be powered off, disconnected from WiFi, or not responding. "
                            "Please check the physical device and its network connection."
                        ),
                        service="ha_service",
                    )
                if state == "unknown":
                    return ExecutionResult(
                        status="FAILURE",
                        message=(
                            f"The device '{friendly}' ({req.entity_id}) has an unknown state. "
                            "It may be initializing or misconfigured."
                        ),
                        service="ha_service",
                    )
        except Exception as e:
            log.warning(f"[ha_service] Pre-flight state check failed for {req.entity_id}: {e}")

    # A YouTube (or other video site) page sent to a player as-is would be opened by the TV's own
    # app, if it can open it at all. Jarvis streams video itself: yt-dlp fetches it and the player
    # gets execution's stream (handlers/media.py play_video), on every kind of TV.
    if req.domain == "media_player" and req.service == "play_media":
        content = str((req.service_data or {}).get("media_content_id") or "")
        from services.execution.handlers import video as video_handler

        if video_handler.extract_video_url(content):
            log.info(f"[ha_service] {req.entity_id}: a video page; streaming it through yt-dlp, not the TV's app")
            return await media.handle_media_play(MediaPlayRequest(
                user_context=_with_hub_login_ctx(ctx), entity_id=req.entity_id, query=content, media_type="video"))

    # Unified hardware routing: HA first, direct ESPHome fallback when HA is unreachable.
    return await hardware_router.execute_device_command(
        ctx, req.domain, req.service, req.entity_id, req.service_data, service_name="ha_service",
        origin=req.origin, source_device=req.source_device,
    )


def _with_hub_login_ctx(ctx):
    """``ctx`` with the hub login a media command is sent with (``_with_hub_login``)."""
    return _with_hub_login(MediaPlayRequest(user_context=ctx)).user_context

def _detect_media_platform(entity_id: str, attrs: dict) -> str:
    """Detect the TV/media platform type from entity attributes via unified detect_tv_type."""
    if entity_id.lower().startswith("media_player."):
        tv_type = detect_tv_type(entity_id, "unknown", attrs or {})
        if tv_type == "cast":
            return "chromecast"
        if tv_type not in ("unknown", "generic_tv", "speaker"):
            return tv_type

    eid_lower = entity_id.lower()
    app_id = (attrs.get("app_id") or "").lower()
    source_list = [s.lower() for s in (attrs.get("source_list") or [])]

    platform_map = {
        "roku": ["roku", "tcl", "sharp"],
        "webos": ["webos", "lg_", "lg.webos", "com.webos.", "com.lge."],
        "samsung": ["samsung", "samsungtv", "tizen", "org.tizen."],
        "android_tv": ["androidtv", "android_tv", "com.google.android", "com.google.tv"],
        "chromecast": ["chromecast", "_cast", "backdrop"],
        "bravia": ["bravia", "sony"],
        "esphome": ["esphome"],
        "dlna": ["dlna"],
    }
    for platform, indicators in platform_map.items():
        for ind in indicators:
            if ind in eid_lower or ind in app_id or any(ind in src for src in source_list):
                return platform
    return "unknown"

def _discovery_login(ha_url: str, ha_token: str) -> tuple[str, str]:
    """The login for a /discovery/* call: the one the gateway passed, else the hub's own.

    The gateway passes a person's own HA login when they have one and nothing
    otherwise; the hub's login is resolved here so the internal secret never
    travels in a query string. These routes answer only internal callers, and
    the gateway filters what a person sees by their entity permissions.
    """
    return hardware_router.hub_pair({"ha_url": ha_url, "ha_token": ha_token})


@app.get("/discovery/entities")
async def discovery_entities(request: Request, ha_url: str = "", ha_token: str = "", include_hidden: bool = False):
    """Every entity with its area and network info, for the lists Jarvis browses.

    Entities the hub hides (a duplicate device's copy, services/homehub/duplicates.py) are left out, unless
    ``include_hidden`` (the state cache and other lookups by entity id): then they carry ``_hidden: true``.
    ``source`` says which hub answered ("homehub" or "home_assistant"), so RAG indexes each hub's devices apart.
    """
    from services.common.hub_login import homehub_url
    from services.common.rag_collections import SOURCE_HOME_ASSISTANT, SOURCE_HOMEHUB

    ha_url, ha_token = _discovery_login(ha_url, ha_token)
    if not ha_url:
        raise HTTPException(status_code=503, detail=hardware_router.NO_HUB_MESSAGE)
    hub = homehub_url()
    source = SOURCE_HOMEHUB if hub and ha_url.rstrip("/") == hub else SOURCE_HOME_ASSISTANT
    states = await ha_client.get_states(ha_url, ha_token) or []
    areas = await ha_client.get_areas(ha_url, ha_token) or {}
    hidden = await ha_client.get_hidden_entities(ha_url, ha_token)
    if hidden and not include_hidden:
        states = [s for s in states if s.get("entity_id") not in hidden]
    registry = await device_registry.list_devices()
    # The hub's area registry adds each area's aliases, so a room said by its alias matches too.
    # A plain HA (no index) has none to add; a hub whose index fails is logged and listed without them.
    area_idx = None
    try:
        from services.execution import capability_index

        area_idx = await capability_index.routing_index(ha_url, ha_token, "area aliases for the device list")
    except capability_index.CapabilityIndexError as e:
        log.warning("[discovery] entities listed without area aliases: %s", e)
    for s in states:
        eid = s.get("entity_id")
        if eid in hidden:
            s.setdefault("attributes", {})["_hidden"] = True
        if eid in areas:
            if "attributes" not in s:
                s["attributes"] = {}
            s["attributes"]["area_id"] = areas[eid]
        area_entry = area_idx.areas.get(area_idx.area_of(eid) or "") if area_idx is not None and eid else None
        if area_entry and area_entry.get("aliases"):
            s.setdefault("attributes", {})["area_aliases"] = list(area_entry["aliases"])
        if eid in registry:
            dev = registry[eid]
            if "attributes" not in s:
                s["attributes"] = {}
            s["attributes"]["_device_ip"] = dev.get("ip")
            s["attributes"]["_device_mac"] = dev.get("mac")
            s["attributes"]["_device_hostname"] = dev.get("hostname")
            s["attributes"]["_device_discovery_method"] = dev.get("discovery_method")
            s["attributes"]["_device_last_verified"] = dev.get("last_verified")
            if dev.get("metadata"):
                s["attributes"]["_device_metadata"] = dev["metadata"]
    return {"entities": states, "source": source}

@app.get("/discovery/history")
async def discovery_history(entity_id: str, days: int = 1, ha_url: str = "", ha_token: str = ""):
    ha_url, ha_token = _discovery_login(ha_url, ha_token)
    if not ha_url:
        raise HTTPException(status_code=503, detail=hardware_router.NO_HUB_MESSAGE)
    return await ha_client.get_history(ha_url, ha_token, entity_id, days)

@app.get("/discovery/devices")
async def discovery_devices():
    """List all registered devices with network info."""
    return {"devices": await device_registry.list_devices()}

@app.get("/discovery/devices/{entity_id}")
async def discovery_device(entity_id: str):
    """Get registered device info for a specific entity."""
    device = await device_registry.get_device(entity_id)
    if device:
        return {"device": device}
    return {"device": None, "message": f"No device registered for {entity_id}"}

@app.post("/discovery/devices/{entity_id}/refresh")
async def discovery_device_refresh(entity_id: str, request: Request, ha_url: str = "", ha_token: str = ""):
    """Trigger re-discovery for a specific device."""
    import device_discovery
    body = await request.json() if request.headers.get("content-length") or request.headers.get("content-type") else {}
    device_type = body.get("device_type")
    subnet = body.get("subnet") or device_discovery.DEFAULT_SUBNET

    ha_url, ha_token = _discovery_login(ha_url, ha_token)
    if not ha_url:
        return {"status": "FAILURE", "message": hardware_router.NO_HUB_MESSAGE}

    await device_registry.invalidate_device(entity_id, reason="manual_refresh")
    result = await device_discovery.discover_device(
        entity_id, ha_url, ha_token, device_type, subnet, use_cache=False
    )
    if result:
        return {"status": "SUCCESS", "device": result}
    return {"status": "FAILURE", "message": f"Could not discover {entity_id}"}

@app.post("/discovery/scan")
async def discovery_bulk_scan(request: Request, ha_url: str = "", ha_token: str = ""):
    """Bulk network scan for all media devices."""
    import device_discovery
    body = await request.json() if request.headers.get("content-length") or request.headers.get("content-type") else {}
    subnet = body.get("subnet") or device_discovery.DEFAULT_SUBNET

    ha_url, ha_token = _discovery_login(ha_url, ha_token)
    if not ha_url:
        return {"status": "FAILURE", "message": hardware_router.NO_HUB_MESSAGE}

    discovered = await device_discovery.bulk_scan(ha_url, ha_token, subnet)
    return {"status": "SUCCESS", "discovered": discovered, "count": len(discovered)}

@app.delete("/discovery/devices/{entity_id}")
async def discovery_device_remove(entity_id: str):
    """Remove a device from the registry."""
    removed = await device_registry.remove_device(entity_id)
    if removed:
        return {"status": "SUCCESS", "message": f"Removed {entity_id}"}
    return {"status": "FAILURE", "message": f"Device {entity_id} not found"}

@app.get("/discovery/profile/{entity_id}")
async def discovery_device_profile(entity_id: str, subnet: str | None = None, ha_url: str = "", ha_token: str = ""):
    """Generate a complete device profile with network info, HA data, and control methods."""
    import device_discovery
    import device_profiler
    ha_url, ha_token = _discovery_login(ha_url, ha_token)
    if not ha_url:
        return {"status": "FAILURE", "message": hardware_router.NO_HUB_MESSAGE}
    subnet = subnet or device_discovery.DEFAULT_SUBNET
    profile = await device_profiler.profile_device(entity_id, ha_url, ha_token, subnet)
    return profile

@app.get("/discovery/profile")
async def discovery_profile_all(subnet: str | None = None, ha_url: str = "", ha_token: str = ""):
    """Profile all media_player entities."""
    import device_discovery
    import device_profiler
    ha_url, ha_token = _discovery_login(ha_url, ha_token)
    if not ha_url:
        return {"status": "FAILURE", "message": hardware_router.NO_HUB_MESSAGE}
    subnet = subnet or device_discovery.DEFAULT_SUBNET
    profiles = await device_profiler.profile_all_media_devices(ha_url, ha_token, subnet)
    return {"profiles": profiles, "count": len(profiles)}

@app.post("/discovery/network_scan", response_model=ExecutionResult)
async def discovery_network_scan(req: NetworkDeviceScanRequest):
    """
    Network scan for smart TVs and media devices.
    Auto-detects local subnet if not specified.
    """
    from services.execution.handlers.network_scan import scan_network
    ctx = req.user_context
    log.info(f"[network_scan] user={ctx.user} subnet={req.subnet} type={req.device_type}")

    devices = await scan_network(
        subnet=req.subnet,
        device_type=req.device_type,
        include_mac=req.include_mac if req.include_mac is not None else False,
    )

    if devices:
        return ExecutionResult(
            status="SUCCESS",
            message=f"Found {len(devices)} device(s) on network.",
            service="network_scan",
            detail={"devices": devices, "count": len(devices)},
        )
    return ExecutionResult(
        status="FAILURE",
        message="No devices found on network.",
        service="network_scan",
        detail={"devices": [], "count": 0},
    )


@app.get("/discovery/control_methods")
async def discovery_control_methods():
    """Document all supported device types and their control methods."""
    import device_profiler
    return {"control_methods": device_profiler.CONTROL_METHODS}

START_TIME = time.time()

@app.get("/health")
async def health():
    """Check execution service health and all critical dependencies."""
    checks = {}
    overall_status = "healthy"

    # Check Redis with retry
    redis_ok = await _check_dependency(
        "redis",
        lambda: _ping_redis(),
        max_retries=2,
        retry_delay=0.5
    )
    checks["redis"] = redis_ok["status"]
    if not redis_ok["healthy"]:
        overall_status = "degraded"

    # Identity: its own short connection, no retry, and reported rather than
    # counted (like Home Assistant). On 2026-11-22 identity was away for three
    # minutes during an update; this probe went through the shared pool with
    # retries, /health itself stopped answering in time, and execution was
    # treated as down although it was serving. Identity being away degrades
    # execution; it does not make it unreachable.
    from services import config as _runtime_config
    from services.config import IDENTITY_SVC_URL as _identity_url

    # STT is a local model kind: its owning service reports the configured
    # setting here; the admin model-settings check does not probe Whisper.
    checks["stt_model"] = "ok" if getattr(_runtime_config, "STT_MODEL", "") else "not set"
    if not getattr(_runtime_config, "STT_MODEL", ""):
        soft_degraded = True

    async def _identity_health_check():
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=1.5)) as client:
            r = await client.get(f"{_identity_url.rstrip('/')}/health")
            return {"healthy": r.status == 200, "status": "ok" if r.status == 200 else f"status {r.status}"}

    identity_ok = await _check_dependency("identity", _identity_health_check, max_retries=0, retry_delay=0)
    checks["identity"] = identity_ok["status"]
    soft_degraded = not identity_ok["healthy"]
    if not _runtime_config.RUNTIME_CONFIG_LOADED and not _runtime_config._is_testing():
        checks["runtime_config"] = "pending (retrying identity)"
        soft_degraded = True

    # Check RAG Service with a bounded SHORT timeout and NO retry. RAG is the service
    # the Raven worker hammers hardest, so under worker load its /health can lag.
    # If this sub-check inherited the default 3s timeout + retries, a slow RAG
    # would make *this* service's /health endpoint itself time out, which then
    # cascades into the gateway marking Execution UNREACHABLE (a false alarm that
    # flips the whole gateway to DEGRADED). A degraded RAG only downgrades
    # Execution to "degraded"; it must never block Execution's own health probe.
    from services.config import RAG_SVC_URL
    rag_url = RAG_SVC_URL.rstrip("/") if RAG_SVC_URL else ""

    async def _rag_health_check():
        # Its own session rather than the shared pooled client. That pool also
        # carries the worker's bulk traffic to RAG, so a probe that has to wait
        # for a slot reports "unreachable" for a service that answers in
        # milliseconds -- the failures in the log carried no message at all,
        # which is aiohttp's own timeout, not RAG's answer. A dedicated
        # connection measures RAG rather than the queue in front of it.
        async with aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=1.5)
        ) as client:
            r = await client.get(f"{rag_url.rstrip('/')}/health")
            return {
                "healthy": r.status == 200,
                "status": "ok" if r.status == 200 else f"status {r.status}",
            }

    rag_ok = await _check_dependency("rag", _rag_health_check, max_retries=0, retry_delay=0)
    checks["rag"] = rag_ok["status"]
    if not rag_ok["healthy"]:
        overall_status = "degraded"

    # Check Storage Service
    storage_url = os.getenv("STORAGE_SVC_URL", "http://localhost:8005")
    storage_ok = await _check_dependency(
        "storage",
        lambda: _check_service_health(storage_url, "storage"),
        max_retries=1,
        retry_delay=0.5
    )
    checks["storage"] = storage_ok["status"]
    if not storage_ok["healthy"]:
        overall_status = "degraded"

    # Home Assistant is reported, never counted: execution keeps serving (direct
    # ESPHome/Cast/MA control) while HA is down, and a 503 here would make the
    # gateway mark execution itself unreachable. Taken from ha_health, which
    # learns from real calls, so this costs no request to HA.
    ha_hosts = ha_health.status()
    checks["home_assistant"] = "down" if any(h["status"] == "down" for h in ha_hosts.values()) else "ok"
    if ha_hosts:
        checks["home_assistant_hosts"] = ha_hosts

    status_code = 200 if overall_status == "healthy" else 503
    if soft_degraded and overall_status == "healthy":
        overall_status = "degraded"  # still serving: 200, the reason is in checks
    return JSONResponse(
        status_code=status_code,
        content={
            "status": overall_status,
            "service": "execution",
            "checks": checks,
            "git_sha": os.getenv("GIT_SHA", "unknown"),
            "start_time": START_TIME
        }
    )


async def _check_dependency(name: str, check_fn, max_retries: int = 2, retry_delay: float = 0.5) -> dict:
    """Check a dependency with retry logic and proper error handling."""
    for attempt in range(max_retries + 1):
        try:
            result = await check_fn()
            if result["healthy"]:
                return {"status": "ok", "healthy": True}
            log.warning(f"[health] {name} unhealthy (attempt {attempt + 1}/{max_retries + 1}): {result['status']}")
        except Exception as e:
            log.error(f"[health] {name} check failed (attempt {attempt + 1}/{max_retries + 1}): {e}")

        if attempt < max_retries:
            await asyncio.sleep(retry_delay)

    return {"status": f"unreachable after {max_retries + 1} attempts", "healthy": False}


async def _ping_redis() -> dict:
    """Ping Redis and return health status."""
    try:
        from redis.asyncio import Redis
        redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
        redis_client = Redis.from_url(redis_url)
        await redis_client.ping()
        await redis_client.close()
        return {"healthy": True, "status": "ok"}
    except ImportError:
        return {"healthy": False, "status": "redis library not installed"}
    except Exception as e:
        error_msg = str(e)
        if "Timeout" in error_msg:
            return {"healthy": False, "status": f"timeout: {error_msg[:80]}"}
        elif "Connection refused" in error_msg:
            return {"healthy": False, "status": f"connection refused: {error_msg[:80]}"}
        else:
            return {"healthy": False, "status": f"error: {error_msg[:100]}"}


async def _check_service_health(service_url: str, service_name: str) -> dict:
    """Check if a service is healthy by hitting its /health endpoint."""
    try:
        async with get_client() as client:
            resp = await client.get(f"{service_url.rstrip('/')}/health", timeout=aiohttp.ClientTimeout(total=3.0))
            if resp.status == 200:
                return {"healthy": True, "status": "ok"}
            elif resp.status == 503:
                body = await resp.json()
                return {"healthy": False, "status": f"degraded: {body.get('status', 'unknown')}"}
            else:
                return {"healthy": False, "status": f"unexpected status: {resp.status}"}
    except aiohttp.ClientError as e:
        if "Timeout" in str(e):
            return {"healthy": False, "status": f"timeout: {str(e)[:80]}"}
        elif "Cannot assign" in str(e) or "Connection refused" in str(e):
            return {"healthy": False, "status": f"connection refused: {str(e)[:80]}"}
        else:
            return {"healthy": False, "status": f"error: {str(e)[:100]}"}
    except Exception as e:
        return {"healthy": False, "status": f"unexpected error: {str(e)[:100]}"}

@app.post("/execute/ha_logbook", response_model=ExecutionResult)
async def execute_ha_logbook(req: LogbookRequest):
    ctx = req.user_context
    full_entity_id = ha_client.sanitize_entity_id("sensor", req.entity_id)
    log.info(f"[ha_logbook] user={ctx.user} entity={full_entity_id}")

    if not can_view(await load_entity_permissions(ctx.user, ctx.is_admin), full_entity_id):
        raise HTTPException(status_code=403, detail="Access denied to this device")
    hub_url, hub_token = hardware_router.hub_pair(ctx)
    if not hub_url:
        return _fail(hardware_router.NO_HUB_MESSAGE, "ha_logbook")
    entries = await ha_client.get_logbook(hub_url, hub_token, full_entity_id, days=req.days)

    if entries:
        return ExecutionResult(
            status="SUCCESS",
            message=f"Retrieved {len(entries)} logbook entries for {full_entity_id}.",
            service="ha_logbook",
            detail={"entries": entries}
        )
    return ExecutionResult(
        status="FAILURE",
        message=f"No logbook entries found for {full_entity_id} in the last {req.days} day(s).",
        service="ha_logbook"
    )


@app.post("/execute/home_events", response_model=ExecutionResult)
async def execute_home_events(req: HomeEventsQueryRequest):
    ctx = req.user_context
    hub_url, hub_token = hardware_router.hub_pair(ctx)
    if not hub_url:
        return _fail(hardware_router.NO_HUB_MESSAGE, "home_events")
    # The viewer comes from server-side user context, never from model arguments.
    params = {}
    if req.entity_id:
        params["entity_id"] = ha_client.sanitize_entity_id("", req.entity_id) if "." not in req.entity_id else req.entity_id
    if req.device:
        params["device"] = req.device
    if req.area:
        params["area"] = req.area
    if req.query and not (req.entity_id or req.device or req.area):
        params["entity"] = req.query
        params["device"] = req.query
    if req.kind:
        params["kind"] = req.kind
    if req.who:
        params["user"] = req.who
    if req.start:
        params["start"] = req.start
    if req.end:
        params["end"] = req.end
    if not req.start and not req.end:
        from datetime import UTC, datetime, timedelta
        end = datetime.now(UTC)
        params["end"] = end.isoformat()
        params["start"] = (end - timedelta(days=max(1, min(req.days, 30)))).isoformat()
    params["limit"] = str(max(1, min(req.limit, 500)))
    data = await ha_client.hub_get_json(hub_url, hub_token, "/hub/device_events/query", params=params)
    if not isinstance(data, dict):
        return ExecutionResult(status="FAILURE", message="Could not read device history.", service="home_events")
    events = data.get("events") or []
    caveats = data.get("caveats") or []
    # permission filter: only entities the viewer can see
    perms = await load_entity_permissions(ctx.user, ctx.is_admin)
    filtered = []
    for ev in events:
        eids = ev.get("entity_ids") or ([ev.get("entity_id")] if ev.get("entity_id") else [])
        if eids and not all(can_view(perms, e) for e in eids if e):
            continue
        filtered.append(ev)
    return ExecutionResult(
        status="SUCCESS",
        message=f"Found {len(filtered)} device history events.",
        service="home_events",
        detail={"events": filtered, "caveats": caveats, "start": data.get("start"), "end": data.get("end"), "entity_ids": data.get("entity_ids", [])},
    )

@app.post("/execute/media/status", response_model=ExecutionResult)
async def execute_media_status(req: MediaStatusRequest):
    req = _with_hub_login(req)
    ctx = req.user_context
    log.info(f"[media/status] user={ctx.user} area={req.area} entity={req.entity_id}")
    # Visibility follows control, as in every other listing: a non-admin sees only the
    # players they may use, whichever login read the hub (None: Identity unreachable, unfiltered).
    perms = None if ctx.is_admin else await load_entity_permissions(ctx.user, ctx.is_admin)
    return await MediaPlaybackService.status(req, perms=perms)


@app.post("/execute/media/state/sync", response_model=ExecutionResult)
async def execute_media_state_sync(req: MediaStateSyncRequest):
    return await MediaPlaybackService.sync_local(req)


_MASS_HA_CREDS_TTL_SECONDS = 60.0
_MASS_HA_CREDS_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_MASS_HA_CREDS_LOCKS: dict[str, asyncio.Lock] = {}


def _clear_mass_ha_creds_cache() -> None:
    _MASS_HA_CREDS_CACHE.clear()


async def _load_mass_ha_creds(user_id: str) -> dict[str, Any]:
    """Resolve a user's Music Assistant / Home Assistant credentials.

    Either pair is enough: MA's REST API when `mass_url`/`mass_token` are set,
    HA's `music_assistant.*` services when `ha_url`/`ha_token` are. The MA config
    entry id (needed by the HA path) is discovered from HA when it is missing.

    The hub pair is the user's own login, else the hub's (``hardware_router.hub_login``):
    homehub answers ``music_assistant.*`` itself, and only people imported from
    Home Assistant have a stored token. The library is the household's.

    Raises ServiceNotConfiguredError when the user has neither pair; callers
    surface that instead of borrowing someone else's.
    """
    creds = await resolve_internal_user(rag_user=user_id)
    if not creds:
        raise ServiceNotConfiguredError(
            f"Identity returned no credentials for user '{user_id}'."
        )
    ha_url, ha_token = hardware_router.hub_pair(creds)
    creds = {**creds, "ha_url": ha_url, "ha_token": ha_token}
    mass_url = creds.get("mass_url") or ""
    mass_token = creds.get("mass_token") or ""
    if not (ha_url and ha_token) and not (mass_url and mass_token):
        raise ServiceNotConfiguredError(
            f"User '{user_id}' has no Music Assistant credentials and no home hub is "
            "set up. Add Music Assistant under Identity -> Services, or an admin can connect HomeHub or "
            "Home Assistant in Settings."
        )
    # If mass_config_entry_id is missing, discover it from HA
    if ha_url and ha_token and not creds.get("mass_config_entry_id"):
        from services.execution import ha_client as _hc
        entry_id = await _hc.find_mass_config_entry(ha_url, ha_token)
        if entry_id:
            creds["mass_config_entry_id"] = entry_id
            log.info(f"[mass_ha] Discovered MA config entry: {entry_id}")
    return creds


async def _resolve_mass_ha_creds(user_id: str) -> dict[str, Any]:
    """Resolve MA/HA credentials for a user, cached per user for a minute.

    The MA widget asks for playlists, recent items, browse pages and search in
    quick succession; without a cache each call repeated the Identity resolve
    and, when HA is the only configured pair, an HA config-entry discovery.
    The 60s TTL collapses that to one round of upstream lookups while credential
    changes still take effect within a minute.
    """
    if not user_id:
        raise ServiceNotConfiguredError(
            "No user was supplied, so no Music Assistant credentials can be resolved. "
            "Pass user_id (the authenticated username)."
        )
    now = time.monotonic()
    hit = _MASS_HA_CREDS_CACHE.get(user_id)
    if hit and hit[0] > now:
        return dict(hit[1])
    lock = _MASS_HA_CREDS_LOCKS.setdefault(user_id, asyncio.Lock())
    async with lock:
        now = time.monotonic()
        hit = _MASS_HA_CREDS_CACHE.get(user_id)
        if hit and hit[0] > now:
            return dict(hit[1])
        creds = await _load_mass_ha_creds(user_id)
        _MASS_HA_CREDS_CACHE[user_id] = (now + _MASS_HA_CREDS_TTL_SECONDS, dict(creds))
        return creds


async def _get_ma_playlists_via_ha(ha_url: str, ha_token: str, mass_entry_id: str = "", limit: int = 50,
                                   act_as: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Get MA playlists via HA's music_assistant.get_library service."""
    if not ha_url or not ha_token:
        return []

    service_data = {
        "media_type": "playlist",
        "limit": limit,
    }
    if mass_entry_id:
        service_data["config_entry_id"] = mass_entry_id
    if act_as:
        service_data.update(act_as)

    result = await ha_client.call_service(
        ha_url, ha_token, "music_assistant", "get_library", entity_id="",
        service_data=service_data,
        return_response=True,
    )

    if not result.get("ok") or not result.get("service_response"):
        log.warning(f"[ma/playlists] HA call failed or no response: {result}")
        return []

    raw = result["service_response"]
    resp = raw.get("service_response", raw)
    log.info(f"[ma/playlists] HA response keys: {list(resp.keys()) if isinstance(resp, dict) else type(resp).__name__}, raw keys: {list(raw.keys())}")
    items = resp.get("playlists", resp.get("items", []))
    log.info(f"[ma/playlists] Found {len(items)} items in key 'playlists' or 'items'")

    return [
        {
            "name": item.get("name", ""),
            "items": item.get("num_tracks", item.get("track_count", 0)),
            "uri": item.get("uri", ""),
            "type": item.get("type", "playlist"),
            "image": item.get("image", ""),
            "description": item.get("description", ""),
        }
        for item in items
    ]


async def _get_ma_recent_via_ha(ha_url: str, ha_token: str, mass_entry_id: str = "", limit: int = 25,
                                act_as: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Get MA recently played via HA's music_assistant.get_library service (tracks)."""
    if not ha_url or not ha_token:
        return []

    service_data = {
        "media_type": "track",
        "limit": limit,
        "order_by": "recently_played_rank",
    }
    if mass_entry_id:
        service_data["config_entry_id"] = mass_entry_id
    if act_as:
        service_data.update(act_as)

    result = await ha_client.call_service(
        ha_url, ha_token, "music_assistant", "get_library", entity_id="",
        service_data=service_data,
        return_response=True,
    )

    if not result.get("ok") or not result.get("service_response"):
        log.warning(f"[ma/recent] HA call failed or no response: {result}")
        return []

    raw = result["service_response"]
    resp = raw.get("service_response", raw)
    log.info(f"[ma/recent] HA response keys: {list(resp.keys()) if isinstance(resp, dict) else type(resp).__name__}, raw keys: {list(raw.keys())}")
    items = resp.get("tracks", resp.get("items", []))
    log.info(f"[ma/recent] Found {len(items)} items in key 'tracks' or 'items'")

    return [
        {
            "name": item.get("name", ""),
            "artist": item.get("artists", [{}])[0].get("name", "") if item.get("artists") else item.get("artist", ""),
            "uri": item.get("uri", ""),
            "last_played": item.get("last_played", item.get("added_at", item.get("timestamp", ""))),
            "type": "track",
            "image": item.get("image", ""),
        }
        for item in items
    ]


@app.get("/execute/media/music-assistant/playlists")
async def get_ma_playlists(user_id: str = ""):
    """Get Music Assistant playlists via direct API if configured, fallback to HA."""
    try:
        creds = await _resolve_mass_ha_creds(user_id)
        mass_url = creds.get("mass_url") or ""
        mass_token = creds.get("mass_token") or ""

        from services.common import ma_identity

        if mass_url and mass_token:
            from services.execution.handlers.mass_client import get_playlists as _direct_playlists
            try:
                playlists = await _direct_playlists(mass_url, mass_token)
            except Exception as e:
                if creds.get("mass_server") == "own":
                    return {"status": "FAILURE", "playlists": [],
                            "notice": ma_identity.unreachable_message(creds, str(e))}
                raise
            if playlists or creds.get("mass_server") == "own":
                return {"status": "SUCCESS", "playlists": playlists}

        ha_url = creds.get("ha_url") or ""
        ha_token = creds.get("ha_token") or ""
        mass_entry_id = creds.get("mass_config_entry_id", "") or ""
        if ha_url and ha_token:
            act_as = ma_identity.act_as(creds)
            if act_as:
                playlists = await _get_ma_playlists_via_ha(ha_url, ha_token, mass_entry_id, act_as=act_as)
            else:
                playlists = await _get_ma_playlists_via_ha(ha_url, ha_token, mass_entry_id)
            return {"status": "SUCCESS", "playlists": playlists}

        return {"status": "FAILURE", "playlists": [], "notice": f"No Music Assistant credentials for user '{user_id}'."}
    except ServiceNotConfiguredError as e:
        log.warning(f"[ma/playlists] {e}")
        return {"status": "FAILURE", "playlists": [], "notice": str(e)}
    except Exception as e:
        log.error(f"[ma/playlists] Error: {e}")
        return {"status": "FAILURE", "playlists": [], "message": str(e)}


@app.get("/execute/media/music-assistant/recent")
async def get_ma_recent(user_id: str = ""):
    """Get Music Assistant recently played via direct API if configured, fallback to HA."""
    try:
        creds = await _resolve_mass_ha_creds(user_id)
        mass_url = creds.get("mass_url") or ""
        mass_token = creds.get("mass_token") or ""

        from services.common import ma_identity

        if mass_url and mass_token:
            from services.execution.handlers.mass_client import get_recent as _direct_recent
            try:
                recent = await _direct_recent(mass_url, mass_token)
            except Exception as e:
                if creds.get("mass_server") == "own":
                    return {"status": "FAILURE", "recent": [],
                            "notice": ma_identity.unreachable_message(creds, str(e))}
                raise
            if recent or creds.get("mass_server") == "own":
                return {"status": "SUCCESS", "recent": recent}

        ha_url = creds.get("ha_url") or ""
        ha_token = creds.get("ha_token") or ""
        mass_entry_id = creds.get("mass_config_entry_id", "") or ""
        if ha_url and ha_token:
            act_as = ma_identity.act_as(creds)
            if act_as:
                recent = await _get_ma_recent_via_ha(ha_url, ha_token, mass_entry_id, act_as=act_as)
            else:
                recent = await _get_ma_recent_via_ha(ha_url, ha_token, mass_entry_id)
            return {"status": "SUCCESS", "recent": recent}

        return {"status": "FAILURE", "recent": [], "notice": f"No Music Assistant credentials for user '{user_id}'."}
    except ServiceNotConfiguredError as e:
        log.warning(f"[ma/recent] {e}")
        return {"status": "FAILURE", "recent": [], "notice": str(e)}
    except Exception as e:
        log.error(f"[ma/recent] Error: {e}")
        return {"status": "FAILURE", "recent": [], "message": str(e)}


@app.get("/execute/media/music-assistant/browse")
async def get_ma_library(user_id: str = "", media_type: str = "TRACKS", offset: int = 0, limit: int = 50, search: str = "", order_by: str = ""):
    """Browse MA library content via HA proxy (tracks, albums, artists, playlists, radio)."""
    try:
        creds = await _resolve_mass_ha_creds(user_id)
        ha_url = creds.get("ha_url") or ""
        ha_token = creds.get("ha_token") or ""
        mass_entry_id = creds.get("mass_config_entry_id", "") or ""

        if not ha_url or not ha_token:
            raise ServiceNotConfiguredError(
                f"Browsing the Music Assistant library needs Home Assistant credentials, and user "
                f"'{user_id}' has none (MA credentials alone only cover search and direct reads)."
            )
        from services.common import ma_identity

        if creds.get("mass_server") == "own":
            # The HA integration browses the household server and cannot act as
            # a person's own server; fail rather than show/play household data.
            # Browsing the MA library requires direct access to the user's own MA server
            # (via its REST API), because the HomeHub proxy only exposes the household server.
            raise ServiceNotConfiguredError(
                f"Browsing the Music Assistant library requires direct access to your own MA server. "
                f"Your own Music Assistant at {creds.get('mass_url') or 'its address'} is configured, "
                f"but library browsing through HomeHub's proxy is not supported for personal MA servers. "
                f"Use the Music Assistant app or web UI directly for browsing, or switch to the household "
                f"Music Assistant in Accounts & Integrations."
            )

        from services.execution.handlers.mass_ha_client import get_library as _ma_get_library
        act_as = ma_identity.act_as(creds)
        kwargs: dict[str, Any] = {}
        if act_as:
            kwargs["act_as"] = act_as
        items = await _ma_get_library(ha_url, ha_token, media_type, limit=limit, offset=offset, search=search, order_by=order_by, mass_entry_id=mass_entry_id, **kwargs)
        return {"status": "SUCCESS", "items": items, "media_type": media_type, "offset": offset, "limit": limit}
    except ServiceNotConfiguredError as e:
        log.warning(f"[ma/browse] {e}")
        return {"status": "FAILURE", "items": [], "notice": str(e)}
    except Exception as e:
        log.error(f"[ma/browse] Error: {e}")
        return {"status": "FAILURE", "items": [], "message": str(e)}


@app.get("/execute/media/music-assistant/search")
async def search_ma(user_id: str = "", query: str = "", media_type: str = "", limit: int = 20, artist: str = "", album: str = "", library_only: bool = True):
    """Search MA for media items: prefer the direct MA token API, fall back to HA proxy."""
    try:
        creds = await _resolve_mass_ha_creds(user_id)
        mass_url = creds.get("mass_url") or ""
        mass_token = creds.get("mass_token") or ""

        # Primary path: direct MA search via the MA token (no HA dependency).
        # This is authoritative: the MA token search uses config.providers=["library"]
        # and is the only reliable path (the HA music_assistant.search service and the
        # MA REST /api endpoint are unreliable in MA 2.9.x). Return its results directly,
        # including an empty list when there are no matches. Do NOT fall through to HA
        # on an empty result, which previously produced spurious FAILURE responses.
        from services.common import ma_identity

        if mass_url and mass_token:
            from services.execution.handlers.mass_client import search as _direct_search
            try:
                results = await _direct_search(
                    mass_url, mass_token, query,
                    limit=limit,
                    media_types=[media_type.lower()] if media_type else None,
                    artist=artist,
                    album=album,
                    library_only=library_only,
                )
                return {"status": "SUCCESS", "results": results, "query": query, "source": "music_assistant"}
            except Exception as e:
                if creds.get("mass_server") == "own":
                    # A person's own Music Assistant failed: report it, never
                    # silently fall back to the household server/account.
                    return {"status": "FAILURE", "results": [],
                            "notice": ma_identity.unreachable_message(creds, str(e))}
                log.warning(f"[ma/search] direct MA search failed, falling back to HA: {e}")

        # Fallback: HA music_assistant.search service (same person's MA
        # account when this is the household server)
        ha_url = creds.get("ha_url") or ""
        ha_token = creds.get("ha_token") or ""
        mass_entry_id = creds.get("mass_config_entry_id", "") or ""
        if ha_url and ha_token:
            from services.execution.handlers.mass_ha_client import search as _ma_search
            act_as = ma_identity.act_as(creds)
            extra: dict[str, Any] = {"act_as": act_as} if act_as else {}
            results = await _ma_search(ha_url, ha_token, query, mass_entry_id=mass_entry_id, media_types=[media_type] if media_type else None, limit=limit, artist=artist, album=album, library_only=library_only, **extra)
            return {"status": "SUCCESS", "results": results, "query": query, "source": "ha"}

        return {"status": "FAILURE", "results": [], "notice": f"No Music Assistant credentials for user '{user_id}'."}
    except ServiceNotConfiguredError as e:
        log.warning(f"[ma/search] {e}")
        return {"status": "FAILURE", "results": [], "notice": str(e)}
    except Exception as e:
        log.error(f"[ma/search] Error: {e}")
        return {"status": "FAILURE", "message": str(e), "results": []}


@app.get("/execute/audiobookshelf")
async def handle_audiobookshelf_get(
    action: str = "last_played",
    user_id: str = "",
    library_id: str = "",
    query: str = "",
    limit: int = 25,
    page: int = 0,
):
    """Handle Audiobookshelf GET requests (per-user credentials).

    ``page`` is part of the contract: the gateway turns the flat ``offset`` the
    Media page sends into an ABS page number, and dropping it here made every
    page ask for the first one, so a 199-book library showed the same 49 books
    forever and nothing past them could be opened.
    """
    try:
        from services.execution.handlers.audiobookshelf import handle_audiobookshelf
        from services.execution.schemas import AudiobookshelfRequest, UserContext

        # Resolve per-user credentials from Identity service
        user_ctx = UserContext(user=user_id)
        creds = await resolve_internal_user(rag_user=user_id)
        if creds:
                user_ctx = UserContext(
                    user=user_id,
                    ha_url=creds.get("ha_url"),
                    ha_token=creds.get("ha_token"),
                    audiobookshelf_url=creds.get("audiobookshelf_url"),
                    audiobookshelf_user=creds.get("audiobookshelf_user"),
                    audiobookshelf_pass=creds.get("audiobookshelf_pass"),
                    audiobookshelf_api_key=creds.get("audiobookshelf_api_key"),
                )

        req = AudiobookshelfRequest(
            action=action if action in ("search", "play", "resume", "progress", "libraries", "list", "get_book", "last_played", "podcasts", "users") else "list",
            user_context=user_ctx,
            library_id=library_id or None,
            query=query or None,
            limit=limit,
            page=page,
            book_id=None,
            entity_id=None,
        )
        return await handle_audiobookshelf(req)
    except Exception as e:
        log.error(f"[abs] Error: {e}")
        return {"status": "SUCCESS", "books": [], "libraries": []}

@app.post("/execute/logs", response_model=ExecutionResult)
async def execute_execution_logs(req: ExecutionLogRequest):
    ctx = req.user_context
    log.info(f"[execution/logs] user={ctx.user} service={req.service} keyword={req.keyword} lines={req.lines}")
    return await diagnostics.handle_execution_logs(req.model_dump())

@app.post("/execute/video/play", response_model=ExecutionResult)
async def execute_video_play(req: VideoPlayRequest):
    log.info(f"[video/play] user={req.user_context.user} entity={req.entity_id} query='{req.query}'")
    # The caller's own hub login, else the hub's: on the hub's the screen is checked
    # like any media command (it used to die on an assertion without a login).
    own_login = _has_own_hub_login(req.user_context)
    req = _with_hub_login(req)
    if not own_login and not await verify_entity_access(
            req.user_context, ha_client.sanitize_entity_id("media_player", req.entity_id)):
        raise HTTPException(status_code=403, detail="Access denied to this device")
    return await video.handle_video_play(req)

@app.post("/execute/diagnostics", response_model=ExecutionResult)
async def execute_diagnostics(req: DiagnosticRequest):
    log.info(f"[diagnostics] user={req.user_context.user} service={req.service} lines={req.lines}")
    return await diagnostics.handle_get_system_logs(req.model_dump())

@app.post("/execute/llm/info", response_model=ExecutionResult)
async def execute_llm_info(req: LLMInfoRequest):
    """Query Alpaca/Ollama for model and system information."""
    # Read Ollama URL from Identity settings at runtime
    from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET
    ollama_url = ""
    try:
        async with get_client() as client:
            resp = await client.get(f"{IDENTITY_SVC_URL}/api/settings", headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=5.0))
            if resp.status == 200:
                for s in await resp.json():
                    if s.get("key") == "llm_local_url" and s.get("value"):
                        ollama_url = s["value"]
                        break
    except Exception:
        pass
    if not ollama_url:
        return _fail("Ollama URL not configured in Identity settings", "llm_info")
    action = req.action.lower()

    endpoints = {
        "list": "/api/tags",
        "ps": "/api/ps",
        "version": "/api/version",
        "show": "/api/show",
    }

    if action not in endpoints:
        return _fail(f"Unknown action: {action}. Valid: {list(endpoints.keys())}", "llm_info")

    endpoint = endpoints[action]
    payload = {}
    if action == "show" and req.model:
        payload = {"name": req.model}
    elif action == "show" and not req.model:
        return _fail("model is required for 'show' action", "llm_info")

    try:
        base = ollama_url.rstrip("/")
        async with get_client() as client:
            if payload:
                resp = await client.post(f"{base}{endpoint}", json=payload, timeout=aiohttp.ClientTimeout(total=10.0))
            else:
                resp = await client.get(f"{base}{endpoint}", timeout=aiohttp.ClientTimeout(total=10.0))

            if resp.status == 200:
                data = await resp.json()
                if action == "list":
                    models = [m.get("name", "?") for m in data.get("models", [])]
                    return _ok(f"Available models: {', '.join(models)}", "llm_info", {"models": data.get("models", [])})
                elif action == "ps":
                    loaded = [m.get("name", "?") for m in data.get("models", [])]
                    status = f"Loaded models: {', '.join(loaded) if loaded else 'none'}"
                    return _ok(status, "llm_info", {"loaded": data.get("models", [])})
                elif action == "version":
                    return _ok(f"Version: {data.get('version', '?')}", "llm_info", data)
                elif action == "show":
                    details = {
                        "name": data.get("name", "?"),
                        "architecture": data.get("details", {}).get("architecture", "?"),
                        "parameters": data.get("details", {}).get("parameter_size", "?"),
                        "quantization": data.get("details", {}).get("quantization_level", "?"),
                        "context_length": data.get("context_length", "?"),
                    }
                    return _ok(f"Model: {details['name']} ({details['parameters']}, {details['quantization']})", "llm_info", details)
            else:
                body = (await resp.text())[:200]
                return _fail(f"Alpaca returned {resp.status}: {body}", "llm_info")
    except Exception as e:
        return _fail(f"Failed to query Alpaca: {e}", "llm_info")


@app.post("/execute/llm_runtime_status", response_model=ExecutionResult)
async def execute_llm_runtime_status(req: LlmRuntimeStatusQuery):
    """Return live Alpaca runtime status and persisted Identity model assignments."""
    log.info("[llm_runtime_status] include_available=%s", req.include_available)
    try:
        result = await llm_status_handler.handle_llm_runtime_status(req)
        return ExecutionResult(**result)
    except Exception as e:
        log.error(f"[llm_runtime_status] Error: {e}")
        return ExecutionResult(status="FAILURE", message=f"LLM runtime status failed: {e}", service="llm_status")

@app.post("/execute/audiobookshelf", response_model=ExecutionResult)
async def execute_audiobookshelf(req: AudiobookshelfRequest):
    ctx = req.user_context
    log.info(f"[abs] user={ctx.user} action={req.action} query={req.query}")
    # Any action that names a player must be authorised against it, exactly as
    # execute_media_play does. Without this, any resolved user could name an
    # arbitrary media_player.* and make the house play audio on it.
    is_local = (req.entity_id or "").lower() in LOCAL_PLAYER_ALIASES
    if not is_local:
        req = _with_hub_login(req)
        if req.entity_id and not await verify_entity_access(
            req.user_context, ha_client.sanitize_entity_id("media_player", req.entity_id)
        ):
            raise HTTPException(status_code=403, detail="Access denied to this device")
    return await audiobookshelf.handle_audiobookshelf(req)

@app.post("/execute/bible", response_model=ExecutionResult)
async def execute_bible(req: BibleRequest):
    """Read scripture, search verses or fetch study notes (no writes)."""
    log.info(
        f"[bible] user={req.user_context.user} action={req.action} "
        f"ref={req.ref or req.q or '-'} version={req.version or 'default'}"
    )
    return await bible.handle_bible(req)

@app.post("/execute/calibre", response_model=ExecutionResult)
async def execute_calibre(req: CalibreRequest):
    """Browse, search or read the family's Calibre library (no writes)."""
    log.info(f"[calibre] user={req.user_context.user} action={req.action} query={req.query}")
    return await calibre.handle_calibre(req)

@app.post("/execute/composite/broadcast", response_model=ExecutionResult)
async def execute_composite_broadcast(req: DocumentBroadcastRequest):
    """Read a document from storage and broadcast as TTS to a media player."""
    log.info(f"[composite] broadcast: {getattr(req, 'input_path', '')} -> {getattr(req, 'entity_id', '')}")
    return await composite.handle_document_broadcast(req)

@app.post("/execute/composite/night_mode", response_model=ExecutionResult)
async def execute_composite_night_mode(req: NightModeRequest):
    """Activate night mode: lights off, climate set, optional sleep sounds."""
    ctx = req.user_context
    log.info(f"[composite] night_mode for user={ctx.user}")
    return await composite.handle_night_mode(req)


@app.post("/execute/ha_config", response_model=ExecutionResult)
async def execute_ha_config(req: "HAConfigRequest"):
    """Inspect Home Assistant integration configurations via WebSocket API."""
    ctx = req.user_context
    action = req.action
    domain = getattr(req, "domain", None)
    log.info(f"[ha_config] user={ctx.user} action={action} domain={domain}")
    return await ha_config_handler.handle_ha_config(req.model_dump())


# Device & Light Grouping (Section 3.14)
@app.post("/execute/groups/media", response_model=ExecutionResult)
async def execute_media_group(req: MediaGroupRequest):
    """Manage media device groups."""
    ctx = req.user_context or UserContext(user="")
    log.info(f"[groups] media_group action={req.action} group_id={req.group_id}")
    return await groups.handle_media_group(req, ctx)


@app.post("/execute/groups/lights", response_model=ExecutionResult)
async def execute_light_cluster(req: LightClusterRequest):
    """Manage light clusters."""
    ctx = req.user_context or UserContext(user="")
    log.info(f"[groups] light_cluster action={req.action} cluster_id={req.cluster_id}")
    return await groups.handle_light_cluster(req, ctx)


@app.post("/execute/groups/patterns", response_model=ExecutionResult)
async def execute_light_pattern(req: LightPatternRequest):
    """Manage light patterns."""
    log.info(f"[groups] light_pattern action={req.action} pattern_id={req.pattern_id}")
    return await groups.handle_light_pattern(req, req.user_context or UserContext(user=""))


# Presence Detection (Section 3.8)
@app.get("/execute/presence/{user_id}")
async def get_user_presence(user_id: str, x_internal_secret: str = Header(None)):
    """Get current presence data for a user from Redis."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.presence import get_presence_tracker
    tracker = get_presence_tracker()
    presence = await tracker.get_user_presence(user_id)
    if presence:
        return {"status": "SUCCESS", "user_id": user_id, "presence": presence}
    return {"status": "SUCCESS", "user_id": user_id, "presence": None, "message": "No presence data"}


@app.get("/execute/presence/all")
async def get_all_presence(x_internal_secret: str = Header(None)):
    """Get presence data for all tracked users."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.presence import get_presence_tracker
    tracker = get_presence_tracker()
    all_presence = await tracker.get_all_presence()
    return {"status": "SUCCESS", "presence": all_presence}


@app.get("/execute/presence/rooms")
async def get_presence_rooms(x_internal_secret: str = Header(None)):
    """Get list of all known rooms from presence data."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.presence import get_presence_tracker
    tracker = get_presence_tracker()
    rooms = await tracker.get_rooms()
    return {"status": "SUCCESS", "rooms": rooms}


@app.post("/execute/intercom/announce")
async def execute_intercom_announce(req: dict, x_internal_secret: str = Header(None)):
    """Real one-way announcement: resolve room/device targets and fan out to HA."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.announce_routes import run_announcement
    from services.execution.schemas import UserContext
    from services.execution.schemas_intercom import IntercomAnnouncementRequest

    parsed = IntercomAnnouncementRequest(**req)
    ctx_raw = req.get("user_context") or {}
    user_context = UserContext(**ctx_raw) if ctx_raw else UserContext(user="", is_admin=True)
    result = await run_announcement(parsed, user_context, announce_fn=execute_announce)
    return result


@app.post("/execute/intercom/broadcast")
async def execute_intercom_broadcast(req: dict, x_internal_secret: str = Header(None)):
    """Real broadcast: resolve targets and fan out (same path as announce)."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.announce_routes import run_broadcast
    from services.execution.schemas import UserContext
    from services.execution.schemas_intercom import IntercomBroadcastRequest

    parsed = IntercomBroadcastRequest(**req)
    ctx_raw = req.get("user_context") or {}
    user_context = UserContext(**ctx_raw) if ctx_raw else UserContext(user="", is_admin=True)
    result = await run_broadcast(parsed, user_context, announce_fn=execute_announce)
    return result


@app.post("/execute/intercom/start")
async def execute_intercom_start(req: dict, x_internal_secret: str = Header(None)):
    """Start a 1-way or 2-way intercom session across room voice satellites, TVs, and speakers."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.handlers.intercom import handle_intercom_start
    from services.execution.schemas import UserContext
    from services.execution.schemas_intercom import IntercomSessionRequest

    ctx_raw = req.get("user_context") or {}
    user_context = UserContext(**ctx_raw) if ctx_raw else UserContext(user="", is_admin=True)
    if not req.get("caller_user_id"):
        req["caller_user_id"] = user_context.user or "admin"
    parsed = IntercomSessionRequest(**req)
    res = await handle_intercom_start(parsed, user_context)
    return res.detail if (res.status == "SUCCESS" and isinstance(res.detail, dict)) else res.model_dump()


@app.post("/execute/intercom/end")
async def execute_intercom_end(req: dict, x_internal_secret: str = Header(None)):
    """End an active intercom session and silence any active TV/speaker streams."""
    await _check_internal_secret(x_internal_secret)
    from types import SimpleNamespace

    from services.execution.handlers.intercom import handle_intercom_end
    from services.execution.schemas import UserContext

    ctx_raw = req.get("user_context") or {}
    user_context = UserContext(**ctx_raw) if ctx_raw else UserContext(user="", is_admin=True)
    res = await handle_intercom_end(SimpleNamespace(session_id=req.get("session_id")), user_context=user_context)
    return res.model_dump()


@app.get("/execute/intercom/devices")
async def execute_intercom_devices(user_id: str | None = None):
    """Return all communication-capable devices (TVs, ESPHome satellites, HA speakers, Phone) with 1-way/2-way intercom metadata."""
    return await list_timer_devices(user_id=user_id)


@app.post("/execute/location")
async def execute_location(req: dict, x_internal_secret: str = Header(None)):
    """Handle Location, Zone matching, and Life360 Telemetry queries."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.handlers.location import LocationRequest, handle_location
    parsed = LocationRequest(**req)
    return await handle_location(parsed)


# Speech-to-Text (Section 3.9)
# Whisper models are loaded once and kept: a phone's live words re-transcribe the
# take every 1.5 s, and loading from disk per request blocked the whole event loop.
_WHISPER_MODELS: dict[tuple[int, str], object] = {}
_WHISPER_LOCK = threading.Lock()

_AUDIO_SUFFIX = {
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/wave": ".wav",
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/mp4": ".m4a",
    "audio/m4a": ".m4a",
    "audio/mpeg": ".mp3",
    "audio/flac": ".flac",
}


def _whisper_suffix(filename: str | None, content_type: str | None) -> str:
    """The container whisper should decode, taken from what the caller sent."""
    if filename:
        _stem, dot, ext = filename.rpartition(".")
        if dot and 1 <= len(ext) <= 5 and ext.isalnum():
            return "." + ext.lower()
    kind = (content_type or "").split(";")[0].strip().lower()
    return _AUDIO_SUFFIX.get(kind, ".wav")


def _whisper_model(module: object, name: str) -> object:
    """Load a Whisper model once per (package, name); a reload per request is minutes of I/O."""
    key = (id(module), name)
    with _WHISPER_LOCK:
        cached = _WHISPER_MODELS.get(key)
        if cached is None:
            cached = module.load_model(name)  # pyright: ignore[reportAttributeAccessIssue]
            _WHISPER_MODELS[key] = cached
        return cached


def _stt_model(requested: str | None) -> str:
    """The caller's model, else the stt_model setting resolved into config.

    No service code names a Whisper model. An empty setting fails visibly rather
    than loading an assumed one.
    """
    from services import config as cfg

    model = str(requested or "").strip() or str(cfg.STT_MODEL or "").strip()
    if not model:
        raise RuntimeError("stt_model is not set. Set it in Identity settings or .env STT_MODEL.")
    return model[:32]


@app.post("/execute/stt/transcribe")
async def transcribe_audio(
    file: UploadFile = File(...),
    model: str = Form(""),
    language: str = Form("en"),
):
    """Transcribe audio file using Whisper STT."""
    import asyncio
    import os
    import tempfile
    try:
        import whisper  # pyright: ignore[reportMissingImports]
    except ImportError:
        return JSONResponse(
            status_code=501,
            content={"status": "FAILURE", "message": "Whisper not installed. Run: pip install openai-whisper"}
        )

    try:
        model = _stt_model(model)
    except RuntimeError as exc:
        return JSONResponse(status_code=503, content={"status": "FAILURE", "message": str(exc)})

    content = await file.read()
    suffix = _whisper_suffix(file.filename, file.content_type)
    try:
        model_obj = await asyncio.to_thread(_whisper_model, whisper, model)
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"status": "FAILURE", "message": f"Failed to load Whisper model: {e}"}
        )

    with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        # Whisper is CPU-bound: on the event loop it stalled every other request,
        # including the next partial of the same take.
        result = await asyncio.to_thread(model_obj.transcribe, tmp_path, language=language)
        transcript = result.get("text", "").strip()
        return {"status": "SUCCESS", "transcript": transcript, "language": language, "model": model}
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"status": "FAILURE", "message": f"Transcription failed: {e}"}
        )
    finally:
        with suppress(Exception):
            os.unlink(tmp_path)


@app.post("/execute/stt/transcribe_workspace", response_model=ExecutionResult)
async def transcribe_workspace_audio(request: Request):
    """Transcribe a workspace audio file to text using Whisper.

    This is the mission-facing variant of /execute/stt/transcribe: instead of a
    multipart file upload it accepts a workspace ``file_path`` + ``workspace_id``
    (JSON body, mirroring TTSRequest's text_file mode), resolves the file through
    the workspace runtime, and returns the transcript in ExecutionResult.detail.
    The engine's deterministic TTS normalization (scripture refs, years, eras,
    small numbers) is verified by transcribing generated chapters back to text.
    """
    from services.execution.handlers.workspace import _resolve_workspace_info, resolve_safe_path

    body = await request.json()
    body = _normalize_llm_body(body)
    file_path = body.get("file_path") or body.get("path") or body.get("filename") or body.get("audio_file")
    workspace_id = body.get("workspace_id")
    user_context = body.get("user_context") or {"user": "", "is_admin": True}
    try:
        model = _stt_model(body.get("model"))
    except RuntimeError as exc:
        return _fail(str(exc), "stt")
    language = body.get("language") or "en"

    if not file_path:
        return _fail("transcribe_workspace requires a 'file_path' (workspace-relative audio file)", "stt")

    try:
        resolved_root, _details = await _resolve_workspace_info(workspace_id, user_context)
        absolute_path = resolve_safe_path(file_path, resolved_root)
    except Exception as e:
        log.error(f"transcribe_workspace workspace resolution failed: {e}")
        return _fail(f"transcribe_workspace could not resolve workspace audio file: {e!s}", "stt")

    if not os.path.exists(absolute_path):
        return _fail(f"transcribe_workspace: audio file does not exist in workspace: {file_path}", "stt")

    try:
        import whisper  # pyright: ignore[reportMissingImports]
    except ImportError:
        return _fail("Whisper not installed. Run: pip install openai-whisper", "stt")

    try:
        whisper_model = whisper.load_model(model)
    except Exception as e:
        return _fail(f"Failed to load Whisper model '{model}': {e!s}", "stt")

    try:
        result = whisper_model.transcribe(
            absolute_path, language=language, fp16=False, verbose=False
        )
        transcript = (result.get("text") or "").strip()
        return _ok(
            f"Transcribed {os.path.basename(file_path)} ({len(transcript)} chars)",
            "stt",
            {
                "transcript": transcript,
                "language": language,
                "model": model,
                "source_file": file_path,
            },
        )
    except Exception as e:
        log.error(f"transcribe_workspace transcription failed: {e}")
        return _fail(f"Transcription failed: {e!s}", "stt")


async def _notify_audiobook_done(req: AudiobookRegenerateRequest, output_mp3: str, all_ok: bool) -> None:
    """A conversion takes minutes to hours: tell whoever asked when it is done."""
    from services.common import notify

    user = req.user_context.user if req.user_context else ""
    if not user or user == "default":
        return
    url = notify.link("workspaces", select=req.workspace_id or None)
    body = f"{output_mp3} is ready." if all_ok else f"{output_mp3} is ready, with some chapters missing."
    await notify.send(notify.notice(
        user, "jobs", "Your audiobook is ready", body, link=url, tag=f"audiobook:{req.workspace_id or ''}",
        actions=[notify.view_action(url)]))


@app.post("/execute/audiobook/regenerate", response_model=ExecutionResult)
async def execute_audiobook_regenerate(req: AudiobookRegenerateRequest):
    """
    Regenerates a whole audiobook inside a workspace.

    Given per-chapter narration text files (in concatenation order), each is
    re-synthesized to a per-day WAV with the current Kokoro TTS engine (which
    auto-inserts natural pauses after headings/titles, list items, and
    scripture references), then all WAVs are concatenated with ffmpeg into a
    single MP3. Returns per-file status plus the final MP3 path.
    """
    import subprocess as _sp

    from services.execution.document_text import extract_document_text, is_text_file
    from services.execution.handlers.workspace import _resolve_workspace_info, resolve_safe_path

    if not req.text_files:
        return _fail("audiobook/regenerate requires at least one 'text_files' entry", "audiobook")

    try:
        resolved_root, _details = await _resolve_workspace_info(
            req.workspace_id, req.user_context.model_dump() if req.user_context else None
        )
    except Exception as e:
        log.error(f"audiobook/regenerate workspace resolution failed: {e}")
        return _fail(f"audiobook/regenerate could not resolve workspace: {e!s}", "audiobook")

    synthesized = []
    results = []
    all_ok = True
    for text_file in req.text_files:
        try:
            absolute_path = resolve_safe_path(text_file, resolved_root)
            if not os.path.exists(absolute_path):
                results.append({"file": text_file, "status": "FAILURE", "message": "text file not found in workspace"})
                all_ok = False
                continue
            if is_text_file(text_file):
                with open(absolute_path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            else:
                # PDF / EPUB / DOCX / HTML source: extract the embedded text
                # layer before synthesizing (Raven workspaces store the source
                # material as documents, not pre-extracted .txt narration).
                try:
                    text = await extract_document_text(absolute_path)
                except Exception as extract_err:
                    results.append({"file": text_file, "status": "FAILURE", "message": f"document text extraction failed: {extract_err}"})
                    all_ok = False
                    continue
            if not text.strip():
                results.append({"file": text_file, "status": "FAILURE", "message": "text file is empty"})
                all_ok = False
                continue
            audio_bytes = await text_to_speech(text, voice=req.voice, storybook=req.storybook)
            if not audio_bytes:
                results.append({"file": text_file, "status": "FAILURE", "message": "TTS returned empty audio"})
                all_ok = False
                continue
            wav_name = os.path.splitext(text_file)[0] + ".wav"
            wav_abs = resolve_safe_path(wav_name, resolved_root)
            with open(wav_abs, "wb") as f:
                f.write(audio_bytes)
            synthesized.append(wav_abs)
            results.append({
                "file": text_file,
                "wav": wav_name,
                "status": "SUCCESS",
                "bytes": len(audio_bytes),
            })
            log.info(f"[audiobook/regenerate] {text_file} -> {wav_name} ({len(audio_bytes)} bytes)")
        except Exception as e:
            log.error(f"audiobook/regenerate synth failed for {text_file}: {e}")
            results.append({"file": text_file, "status": "FAILURE", "message": f"{e!s}"})
            all_ok = False

    if not synthesized:
        return _fail("audiobook/regenerate: no audio was synthesized", "audiobook", {"results": results})

    output_mp3 = req.output_mp3 or "audiobook.mp3"
    mp3_abs = resolve_safe_path(output_mp3, resolved_root)
    try:
        manifest = os.path.join(resolved_root, f".audiobook_manifest_{os.getpid()}.txt")
        with open(manifest, "w", encoding="utf-8") as f:
            for wav in synthesized:
                f.write(f"file '{wav}'\n")
        _mp = await asyncio.to_thread(
            _sp.run,
            ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", manifest,
             "-c:a", "libmp3lame", "-q:a", "2", "-ar", "44100", mp3_abs],
            capture_output=True,
            text=True,
        )
        if _mp.returncode != 0:
            return _fail(
                f"audiobook/regenerate: ffmpeg concat failed for {output_mp3}: {(_mp.stderr or '')[-500:]}",
                "audiobook",
                {"results": results},
            )
    except Exception as e:
        log.error(f"audiobook/regenerate ffmpeg failed: {e}")
        return _fail(f"audiobook/regenerate: ffmpeg failed: {e!s}", "audiobook", {"results": results})
    finally:
        try:
            if os.path.exists(manifest):
                os.remove(manifest)
        except Exception:
            pass

    mp3_len = os.path.getsize(mp3_abs) if os.path.exists(mp3_abs) else 0
    detail = {
        "mp3": output_mp3,
        "mp3_bytes": mp3_len,
        "wavs": [{"file": r.get("file"), "wav": r.get("wav"), "bytes": r.get("bytes"), "status": r.get("status")} for r in results],
    }
    status = "SUCCESS" if all_ok else "PARTIAL"
    await _notify_audiobook_done(req, output_mp3, all_ok)
    return ExecutionResult(
        status=status,
        message=(
            f"Audiobook regenerated: {len(synthesized)} WAVs -> {output_mp3} ({mp3_len} bytes)."
            if all_ok
            else f"Audiobook regenerated with {len([r for r in results if r.get('status') == 'FAILURE'])} failure(s): {output_mp3} ({mp3_len} bytes)"
        ),
        service="audiobook",
        detail=detail,
    )


# Voice Command Routing
@app.post("/execute/voice/command")
async def execute_voice_command(req: dict, x_internal_secret: str = Header(None)):
    """Route voice command transcript to appropriate handler."""
    await _check_internal_secret(x_internal_secret)
    from services.execution.handlers import light, media
    from services.execution.schemas import LightControlRequest, MediaPlayRequest, UserContext

    transcript = req.get("transcript", "").strip().lower()
    # The gateway resolves the caller and forwards the full credential set.
    # Fall back to the bare user id for direct internal callers and old tests.
    context = req.get("user_context")
    ctx = (
        UserContext(**context)
        if isinstance(context, dict) and context.get("user")
        else UserContext(user=req.get("user_id") or "")
    )
    user_id = ctx.user

    if not transcript:
        return {"status": "FAILURE", "message": "Empty transcript"}

    log.info(f"[voice] user={user_id} transcript='{transcript}'")

    # Every branch below acts on one named device: it must be the caller's to
    # control (this route used to check nothing), and it is reached with the
    # caller's own hub login, else the hub's (hardware_router.hub_login).
    named = str(req.get("entity_id") or "")
    if named and named.lower() not in LOCAL_PLAYER_ALIASES:
        if not await verify_entity_access(ctx, named):
            return {"status": "FAILURE", "message": f"Access denied to {named}"}
        hub_ctx = hardware_router.with_hub_login(ctx)
        if hub_ctx is None:
            return {"status": "FAILURE", "message": hardware_router.NO_HUB_MESSAGE}
        ctx = hub_ctx

    # Light commands
    light_keywords = ["light", "lights", "lamp", "brightness", "dim", "turn on", "turn off"]
    if any(kw in transcript for kw in light_keywords):
        entity_id = req.get("entity_id", "")
        if not entity_id:
            return {"status": "FAILURE", "message": "entity_id required for light commands"}
        action = "turn_on" if "turn on" in transcript or "on" in transcript or "dim" in transcript or "brightness" in transcript else "turn_off"
        brightness_pct = None
        if "dim" in transcript or "brightness" in transcript:
            brightness_pct = 50
        light_req = LightControlRequest(
            user_context=ctx,
            action=action,
            entity_id=entity_id,
            brightness_pct=brightness_pct,
        )
        return await light.handle_light(light_req)

    # Media commands
    media_keywords = ["play", "pause", "stop", "music", "video", "youtube"]
    if any(kw in transcript for kw in media_keywords):
        entity_id = req.get("entity_id", "")
        if not entity_id:
            return {"status": "FAILURE", "message": "entity_id required for media commands"}
        if "play" in transcript:
            media_req = MediaPlayRequest(
                user_context=ctx,
                entity_id=entity_id,
                media_type="music",
                device_name=entity_id,
                query=None,
                media_content_id=None,
                media_content_type=None,
                enqueue="replace",
                volume=None,
            )
            return await media.handle_media_play(media_req)
        elif "pause" in transcript:
            media_req = MediaPlayRequest(
                user_context=ctx,
                entity_id=entity_id,
                media_type="music",
                device_name=entity_id,
                query=None,
                media_content_id=None,
                media_content_type=None,
                enqueue="replace",
                volume=None,
            )
            return await media.handle_media_transport(media_req)

    return {"status": "FAILURE", "message": f"Unsupported voice command: {transcript}"}


# Skylight Integration Proxy
# Skylight has no official/public API. We talk to the same private app API
# (app.ourskylight.com) the community has reverse-engineered. Authentication is
# OAuth2 Authorization-Code + PKCE (the legacy /api/sessions email/password login
# is retired). All data endpoints are scoped to a "frame" (household), so we
# resolve the frame id once at login. Reference: joshuaswarren/pyskylight.

_SKYLIGHT_BASE = os.environ.get("SKYLIGHT_BASE_URL", "https://app.ourskylight.com")
_SKYLIGHT_CLIENT_ID = "skylight-mobile"
_SKYLIGHT_REDIRECT_URI = "skylight-family://welcome"
_SKYLIGHT_SCOPE = "everything"
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
_SKYLIGHT_SESSIONS: dict[str, dict] = {}


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _skylight_token_expired(sess: dict, leeway: int = 120) -> bool:
    exp = sess.get("expires_at")
    if not exp:
        return False
    return time.time() >= (exp - leeway)


def _skylight_expiry(sess: dict) -> float | None:
    created = sess.get("created_at")
    expires_in = sess.get("expires_in")
    if isinstance(created, (int, float)) and isinstance(expires_in, (int, float)):
        return float(created) + float(expires_in)
    return None


async def _skylight_oauth_login(client, base: str, email: str, password: str) -> dict | None:
    """Log in via OAuth2 PKCE and return a token dict, or None on failure."""
    verifier = _b64url(secrets.token_bytes(32))
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    state = _b64url(secrets.token_bytes(18))
    params = {
        "response_type": "code",
        "client_id": _SKYLIGHT_CLIENT_ID,
        "redirect_uri": _SKYLIGHT_REDIRECT_URI,
        "scope": _SKYLIGHT_SCOPE,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "prompt": "login",
    }
    headers = {"User-Agent": _BROWSER_UA}
    try:
        resp = await client.get(
            f"{base}/oauth/authorize", params=params, headers=headers, allow_redirects=False
        )
        loc = resp.headers.get("Location")
        hops = 0
        while resp.status in (301, 302, 303, 307, 308) and loc and hops < 10:
            next_url = loc if loc.startswith("http") else base + loc
            resp = await client.get(next_url, headers=headers, allow_redirects=False)
            loc = resp.headers.get("Location")
            hops += 1
        if resp.status != 200:
            log.error(f"[skylight] login form fetch failed: HTTP {resp.status}")
            return None
        html = await resp.text()
        m = re.search(r'name="authenticity_token"[^>]*value="([^"]+)"', html)
        if not m:
            log.error("[skylight] no CSRF token in login form")
            return None
        csrf = m.group(1)

        resp = await client.post(
            f"{base}/auth/session",
            data={"authenticity_token": csrf, "email": email, "password": password},
            headers=headers,
            allow_redirects=False,
        )
        # The session POST redirects (via /oauth/authorize) to the
        # skylight-family:// callback. Follow that chain to the code.
        loc = resp.headers.get("Location")
        hops = 0
        while loc and not loc.startswith("skylight-family:") and hops < 8:
            next_url = loc if loc.startswith("http") else base + loc
            resp = await client.get(next_url, headers=headers, allow_redirects=False)
            loc = resp.headers.get("Location")
            hops += 1
        if not loc or not loc.startswith("skylight-family:"):
            log.error("[skylight] invalid email or password")
            return None
        q = parse_qs(urlparse(loc).query)
        if q.get("state", [""])[0] != state:
            log.error("[skylight] OAuth state mismatch")
            return None
        code = q.get("code", [""])[0]
        if not code:
            log.error("[skylight] OAuth authorization code missing")
            return None

        resp = await client.post(
            f"{base}/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": _SKYLIGHT_CLIENT_ID,
                "code": code,
                "redirect_uri": _SKYLIGHT_REDIRECT_URI,
                "code_verifier": verifier,
            },
            headers=headers,
            allow_redirects=False,
        )
        if resp.status >= 400:
            log.error(f"[skylight] token exchange failed: HTTP {resp.status}")
            return None
        try:
            data = await resp.json()
        except Exception:
            log.error("[skylight] token response was not valid JSON")
            return None
        token = data.get("access_token")
        if not token:
            return None
        return {
            "access_token": str(token),
            "refresh_token": data.get("refresh_token"),
            "created_at": data.get("created_at"),
            "expires_in": data.get("expires_in"),
        }
    except Exception as e:
        log.error(f"[skylight] login error: {e}")
        return None


async def _skylight_refresh(client, base: str, sess: dict) -> dict | None:
    refresh_token = sess.get("refresh_token")
    if not refresh_token:
        return None
    try:
        resp = await client.post(
            f"{base}/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": _SKYLIGHT_CLIENT_ID,
                "refresh_token": refresh_token,
            },
            headers={"User-Agent": _BROWSER_UA},
            allow_redirects=False,
        )
        if resp.status >= 400:
            return None
        data = await resp.json()
        token = data.get("access_token")
        if not token:
            return None
        return {
            "access_token": str(token),
            "refresh_token": data.get("refresh_token") or refresh_token,
            "created_at": data.get("created_at"),
            "expires_in": data.get("expires_in"),
        }
    except Exception as e:
        log.error(f"[skylight] refresh error: {e}")
        return None


async def _skylight_resolve_frame(client, base: str, token: str) -> str | None:
    """Resolve the first frame (household) id for the account."""
    try:
        resp = await client.get(
            f"{base}/api/frames",
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            allow_redirects=False,
        )
        if resp.status != 200:
            log.error(f"[skylight] frame resolution failed: HTTP {resp.status}")
            return None
        data = await resp.json()
        frames = (data or {}).get("data") or []
        if frames:
            return str(frames[0].get("id"))
        log.error("[skylight] no frames returned for account")
        return None
    except Exception as e:
        log.error(f"[skylight] frame resolution error: {e}")
        return None


async def _get_skylight_session(username: str | None = None) -> dict | None:
    """Return a cached Skylight session {url, access_token, frame_id, email} or None."""
    creds = await resolve_first_user()
    if not creds or not isinstance(creds, dict):
        return None

    # The Skylight account is a shared system credential, so always log in with
    # the configured skylight_email. `username` is only used downstream to filter
    # chores by assignee, never as the Skylight login identity.
    email = creds.get("skylight_email")
    password = creds.get("skylight_pass")
    if not email or not password:
        return None

    if username:
        user_creds = await resolve_internal_user(rag_user=username)
        if user_creds and not user_creds.get("skylight_enabled", True):
            log.info(f"[skylight] Integration disabled for user {username}")
            return None

    base = (creds.get("skylight_url") or _SKYLIGHT_BASE).rstrip("/")
    sess = _SKYLIGHT_SESSIONS.get(email)

    if sess and sess.get("access_token"):
        if _skylight_token_expired(sess) and sess.get("refresh_token"):
            refreshed = await _skylight_refresh(get_client(), base, sess)
            if refreshed:
                refreshed["frame_id"] = sess.get("frame_id")
                refreshed["expires_at"] = _skylight_expiry(refreshed)
                _SKYLIGHT_SESSIONS[email] = refreshed
                sess = refreshed
            else:
                sess = None
        if sess and sess.get("access_token") and sess.get("frame_id"):
            return {
                "url": base,
                "access_token": sess["access_token"],
                "frame_id": sess["frame_id"],
                "email": email,
            }

    client = get_client()
    tokens = await _skylight_oauth_login(client, base, email, password)
    if not tokens:
        return None
    frame_id = await _skylight_resolve_frame(client, base, tokens["access_token"])
    if not frame_id:
        return None
    tokens["frame_id"] = frame_id
    tokens["expires_at"] = _skylight_expiry(tokens)
    _SKYLIGHT_SESSIONS[email] = tokens
    return {"url": base, "access_token": tokens["access_token"], "frame_id": frame_id, "email": email}


async def _skylight_configured(username: str | None = None) -> bool:
    """Cheap enablement probe: Skylight creds present (and not disabled
    for this user). Does NOT perform OAuth -- safe to call on every
    calendar read to decide whether the integration is enabled."""
    creds = await resolve_first_user()
    if not creds or not creds.get("skylight_email") or not creds.get("skylight_pass"):
        return False
    if username:
        user_creds = await resolve_internal_user(rag_user=username)
        if user_creds and not user_creds.get("skylight_enabled", True):
            return False
    return True


async def _skylight_request(
    session: dict, method: str, suffix: str, json_body: dict | None = None, params: dict | None = None
) -> dict | None:
    """Call a frame-scoped Skylight endpoint. Returns parsed JSON, or None on failure."""
    url = session["url"]
    path = f"/api/frames/{session['frame_id']}{suffix}"
    headers = {
        "Authorization": f"Bearer {session['access_token']}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    client = get_client()
    try:
        resp = await client.request(
            method, f"{url}{path}", json=json_body, params=params, headers=headers, allow_redirects=False
        )
        if resp.status == 401:
            email = session.get("email")
            if email:
                _SKYLIGHT_SESSIONS.pop(email, None)
            log.error(f"[skylight] 401 on {method} {path}; session cleared, retry login")
            return None
        if resp.status in (200, 201):
            # Some calls (DELETE /chores/{id}) answer 200 with an empty body,
            # which aiohttp reads as None; that is success, never "failed".
            try:
                data = await resp.json()
            except Exception:
                body = ""
                with suppress(Exception):
                    body = await resp.text()
                if not body.strip():
                    return {}
                email = session.get("email")
                if email:
                    _SKYLIGHT_SESSIONS.pop(email, None)
                log.warning(
                    f"[skylight] non-JSON response on {method} {path}; session cleared"
                )
                return None
            if data is None:
                return {}
            if not isinstance(data, dict):
                email = session.get("email")
                if email:
                    _SKYLIGHT_SESSIONS.pop(email, None)
                log.warning(
                    f"[skylight] unexpected JSON response on {method} {path}; session cleared"
                )
                return None
            return data
        if resp.status in (202, 204):
            return {}
        body = await resp.text()
        log.error(f"[skylight] API error {resp.status} on {method} {path}: {body[:200]}")
        return None
    except Exception as e:
        log.error(f"[skylight] API exception on {method} {path}: {e}")
        return None


def _skylight_included_map(result: dict) -> dict:
    """Index a JSON:API `included` array by (type, id) for relationship lookups."""
    included = result.get("included", []) if isinstance(result, dict) else []
    lookup: dict = {}
    for inc in included:
        if not isinstance(inc, dict):
            continue
        lookup[(inc.get("type"), str(inc.get("id")))] = inc
    return lookup


def _skylight_assignees(raw: dict, included_map: dict) -> list[str]:
    """Resolve the family member(s) a chore is assigned to.

    Skylight models assignment through a `category` relationship whose included
    record carries the member's name in `attributes.label` (e.g. "Sam")."""
    rel = raw.get("relationships", {}) or {}
    cat = (rel.get("category") or {}).get("data")
    if not cat or not cat.get("id"):
        return []
    inc = included_map.get(("category", str(cat["id"])))
    if not inc:
        return []
    label = (inc.get("attributes", {}) or {}).get("label")
    return [label] if label else []


def _skylight_assignee_color(raw: dict, included_map: dict) -> str | None:
    """Resolve the assignee category color (used to tint each member's column)."""
    rel = raw.get("relationships", {}) or {}
    cat = (rel.get("category") or {}).get("data")
    if not cat or not cat.get("id"):
        return None
    inc = included_map.get(("category", str(cat["id"])))
    if not inc:
        return None
    return (inc.get("attributes", {}) or {}).get("color") or None


def _skylight_chore_to_item(raw: dict, included_map: dict | None = None) -> dict:
    """Flatten a raw Skylight JSON:API chore object into the flat shape the UI
    widget expects. `assignees` is derived from the chore's `category`
    relationship (the family member it is assigned to); `completed` is derived
    from the status."""
    included_map = included_map or {}
    attrs = raw.get("attributes", {}) or {}
    status = str(attrs.get("status") or "").lower()
    recurrence = (attrs.get("recurrence_set") or [None])[0]
    return {
        "id": raw.get("id") or attrs.get("id"),
        "title": attrs.get("summary") or attrs.get("description") or "Chore",
        "completed": status == "complete" or bool(attrs.get("completed_on")),
        "reward": attrs.get("reward_points"),
        "assignees": _skylight_assignees(raw, included_map),
        "recurrence": recurrence,
        "stars": None,
        "start": attrs.get("start"),
        "start_time": attrs.get("start_time"),
        "emoji_icon": attrs.get("emoji_icon"),
    }


_CHORE_INSTANCE_ID_RE = re.compile(
    r"^(?P<series>[0-9A-Za-z]+)-(?P<date>\d{4}-\d{2}-\d{2})(?:-(?P<time>\d{4}))?$"
)


def _skylight_chore_ids(chore_id: str) -> tuple[str, str, str | None]:
    """Split a chore instance id into (series id, instance date, instance time).

    Skylight instance ids come in two shapes:

    * ``{series}-{YYYY}-{MM}-{DD}``            plain occurrence, no time
    * ``{series}-{YYYY}-{MM}-{DD}-{HHMM}``     time-of-day routine occurrence

    The completions endpoint takes the numeric series id in the path, the date
    in ``instance_date`` and -- only for routines that run at several times a
    day -- the time in a separate ``instance_time`` field ("HH:MM"). Passing
    the time inside the date (e.g. "2026-10-04-2000") is not a date the API
    accepts. Falls back to (chore_id, today, None) for plain series ids.
    """
    match = _CHORE_INSTANCE_ID_RE.match(chore_id)
    if not match:
        return chore_id, date_cls.today().isoformat(), None
    time_part = match.group("time")
    return (
        match.group("series"),
        match.group("date"),
        f"{time_part[:2]}:{time_part[2:]}" if time_part else None,
    )


async def _skylight_setting(key: str) -> str:
    """Read one Identity setting. Empty string when absent; callers decide
    whether that is fatal (for the stars path it is)."""
    try:
        from services.gateway.config import IDENTITY_SVC, INTERNAL_SECRET

        async with get_client().get(
            f"{IDENTITY_SVC}/api/settings",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=5.0),
        ) as resp:
            if resp.status != 200:
                log.warning("[skylight] settings read failed: %s", resp.status)
                return ""
            return {item["key"]: item.get("value") or "" for item in await resp.json()}.get(key, "")
    except Exception as exc:  # reported to the caller as a failure
        log.error("[skylight] settings read error: %s", exc)
        return ""


# --- Skylight meals (Meals tab: Recipe Box, sittings, grocery list) ---------
# The Meals tab is a small model of its own: a Recipe Box of recipes (a recipe's
# name is `summary`; `description` is one free-text field carrying both the
# ingredients and the method), "sittings" that place a recipe on a day, and a
# grocery list. Everything is frame-scoped, so every call goes through
# `_skylight_request`. A failed read returns None and is never flattened into an
# empty plan: "nothing planned" and "we could not look" must stay different.

_SKYLIGHT_HEADING_RE = re.compile(r"^#{1,6}\s*(.+?)\s*$")
_SKYLIGHT_BULLET_RE = re.compile(r"^\s*[-*]\s*(?:\[[ xX]\]\s*)?(.+?)\s*$")
_SKYLIGHT_STEP_RE = re.compile(r"^\s*\d+[.)]\s*(.+?)\s*$")


def _skylight_recipe_sections(body: str) -> tuple[list[str], list[str]]:
    """Split a recipe note into (ingredient lines, instruction lines).

    Imported notes carry `## Ingredients` and `## Steps`; anything else falls
    back to checkbox/bullet lines for ingredients and numbered lines for steps,
    which is the loose shape the Skylight app itself writes.
    """
    ingredients: list[str] = []
    instructions: list[str] = []
    section = ""
    for raw in (body or "").splitlines():
        heading = _SKYLIGHT_HEADING_RE.match(raw)
        if heading:
            name = heading.group(1).strip().lower()
            if "ingredient" in name:
                section = "ingredients"
            elif any(word in name for word in ("step", "instruction", "method", "direction")):
                section = "steps"
            else:
                section = "other"
            continue
        if section == "steps":
            step = _SKYLIGHT_STEP_RE.match(raw) or _SKYLIGHT_BULLET_RE.match(raw)
            if step:
                instructions.append(step.group(1).strip())
            continue
        # Ingredient bullets live under `## Ingredients` (or before any heading);
        # other sections (Notes, Nutrition, ...) are left out.
        if section in ("", "ingredients"):
            bullet = _SKYLIGHT_BULLET_RE.match(raw)
            if bullet:
                ingredients.append(bullet.group(1).strip())
                continue
            if not section:
                step = _SKYLIGHT_STEP_RE.match(raw)
                if step:
                    instructions.append(step.group(1).strip())
    return ingredients, instructions


def _skylight_recipe_description(body: str) -> str:
    """The Recipe Box `description`: an Ingredients block + an Instructions block.

    This is the loose free-text shape Skylight's own app writes (there is no
    structured ingredient field on the resource), so `add_to_grocery_list` can
    parse the ingredients back out server-side.
    """
    ingredients, instructions = _skylight_recipe_sections(body)
    parts: list[str] = []
    if ingredients:
        parts.append("Ingredients:\n" + "\n".join(f"- {item}" for item in ingredients))
    if instructions:
        parts.append(
            "Instructions:\n"
            + "\n".join(f"{index}. {step}" for index, step in enumerate(instructions, 1))
        )
    return "\n\n".join(parts)


def _skylight_category_to_item(raw: dict) -> dict:
    attrs = raw.get("attributes", {}) or {}
    return {
        "id": str(raw.get("id")),
        "label": attrs.get("label") or "",
        "color": attrs.get("color"),
        "icon": attrs.get("icon"),
        "position": attrs.get("position"),
        "enabled": attrs.get("enabled"),
    }


async def _skylight_meal_categories(session: dict) -> list[dict] | None:
    """The planner's slots (Breakfast/Lunch/Dinner/Snack), or None on failure."""
    result = await _skylight_request(session, "GET", "/meals/categories")
    if result is None:
        return None
    return [_skylight_category_to_item(raw) for raw in result.get("data", [])]


def _skylight_pick_category(categories: list[dict], wanted: str = "dinner") -> dict | None:
    """The category whose label names `wanted`, else the first one offered."""
    for category in categories:
        if wanted in (category.get("label") or "").lower():
            return category
    return categories[0] if categories else None


def _skylight_recipe_to_item(raw: dict) -> dict:
    attrs = raw.get("attributes", {}) or {}
    rel = raw.get("relationships", {}) or {}
    category = (rel.get("meal_category") or {}).get("data") or {}
    return {
        "id": str(raw.get("id")),
        "summary": attrs.get("summary") or "",
        "description": attrs.get("description") or "",
        "image_url": attrs.get("image_url"),
        "source": attrs.get("source"),
        "meal_category_id": str(category["id"]) if category.get("id") else None,
    }


async def _skylight_recipes(session: dict) -> list[dict] | None:
    """Every recipe in the frame's Recipe Box, or None on a failed read."""
    result = await _skylight_request(session, "GET", "/meals/recipes")
    if result is None:
        return None
    return [_skylight_recipe_to_item(raw) for raw in result.get("data", [])]


async def _skylight_upsert_recipe(
    session: dict, summary: str, description: str, meal_category_id: str
) -> dict | None:
    """Create the Recipe Box recipe, or update the one that carries the same name.

    Skylight has no title field and no unique key, so the name is the identity:
    a recipe already in the box is patched instead of added again. Returns the
    recipe, or None on failure -- including a failed lookup, because an update
    that silently created a duplicate would be worse than an error.
    """
    existing = await _skylight_recipes(session)
    if existing is None:
        return None
    wanted = summary.strip().lower()
    match = next((r for r in existing if r["summary"].strip().lower() == wanted), None)
    body = {
        "meal_category_id": str(meal_category_id),
        "summary": summary,
        "description": description,
    }
    method, suffix = ("PATCH", f"/meals/recipes/{match['id']}") if match else ("POST", "/meals/recipes")
    result = await _skylight_request(session, method, suffix, body)
    if result is None:
        return None
    created = result.get("data") if isinstance(result, dict) else None
    if isinstance(created, dict):
        return _skylight_recipe_to_item(created)
    return {
        "id": match["id"] if match else None,
        "summary": summary,
        "description": description,
        "meal_category_id": str(meal_category_id),
    }


def _skylight_sitting_to_item(raw: dict) -> dict:
    attrs = raw.get("attributes", {}) or {}
    rel = raw.get("relationships", {}) or {}
    category = (rel.get("meal_category") or {}).get("data") or {}
    recipe = (rel.get("meal_recipe") or {}).get("data") or {}
    instances = attrs.get("instances") or []
    return {
        "id": str(raw.get("id")),
        "summary": attrs.get("summary") or "",
        "description": attrs.get("description") or "",
        "note": attrs.get("note"),
        "rrule": attrs.get("rrule"),
        "recurring": bool(attrs.get("recurring")),
        "draft": bool(attrs.get("draft")),
        "instances": [str(instance) for instance in instances],
        # The day a sitting lands on is its first instance; there is no start
        # field. A recurring sitting's `instances` can lag the window, so a
        # missing date stays None ("unknown"), never today's date.
        "date": str(instances[0]) if instances else None,
        "meal_category_id": str(category["id"]) if category.get("id") else None,
        "meal_recipe_id": str(recipe["id"]) if recipe.get("id") else None,
    }


async def _skylight_week_sittings(
    session: dict, date_min: str, date_max: str
) -> list[dict] | None:
    """The frame's meal sittings in a date window, or None on a failed read."""
    result = await _skylight_request(
        session, "GET", "/meals/sittings", params={"date_min": date_min, "date_max": date_max}
    )
    if result is None:
        return None
    return [_skylight_sitting_to_item(raw) for raw in result.get("data", [])]


async def _skylight_plan_sitting(
    session: dict,
    date: str,
    meal_recipe_id: str | None,
    meal_category_id: str,
    summary: str = "",
) -> dict | None:
    """Plan a recipe (or a free-text meal) into a day's slot.

    `summary` MUST be blank when `meal_recipe_id` is set: Skylight takes the
    name from the recipe and answers 422 to a sitting that names both. The body
    otherwise carries the day in `date` and the slot in `meal_category_id`.
    """
    body: dict = {
        "meal_category_id": str(meal_category_id),
        "date": date,
        "summary": "" if meal_recipe_id else summary,
    }
    if meal_recipe_id:
        body["meal_recipe_id"] = str(meal_recipe_id)
    result = await _skylight_request(session, "POST", "/meals/sittings", body)
    if result is None:
        return None
    created = result.get("data") if isinstance(result, dict) else None
    if isinstance(created, dict):
        return _skylight_sitting_to_item(created)
    return {
        "id": None,
        "date": date,
        "summary": summary,
        "meal_recipe_id": str(meal_recipe_id) if meal_recipe_id else None,
    }


async def _skylight_add_recipe_to_grocery_list(session: dict, recipe_id: str) -> bool:
    """Queue a recipe's ingredients onto the frame's default grocery list.

    Skylight parses the recipe's free-text `description` server-side, so the
    items appear a few seconds after this returns; the destination is always the
    list whose `default_grocery_list` is set, not a choice.
    """
    result = await _skylight_request(
        session, "POST", f"/meals/recipes/{recipe_id}/add_to_grocery_list"
    )
    return result is not None


def _skylight_list_to_item(raw: dict) -> dict:
    attrs = raw.get("attributes", {}) or {}
    rel = raw.get("relationships", {}) or {}
    items_rel = (rel.get("list_items") or {}).get("data") or []
    return {
        "id": str(raw.get("id")),
        "label": attrs.get("label") or "",
        "kind": attrs.get("kind"),
        "default_grocery_list": bool(attrs.get("default_grocery_list")),
        "item_ids": [str(item["id"]) for item in items_rel if isinstance(item, dict) and item.get("id")],
    }


def _skylight_list_item_to_item(raw: dict) -> dict:
    attrs = raw.get("attributes", {}) or {}
    return {
        "id": str(raw.get("id")),
        "label": attrs.get("label") or "",
        "status": attrs.get("status"),
    }


async def _skylight_lists(session: dict) -> tuple[list[dict], list[dict]] | None:
    """The frame's lists and their side-loaded items, or None on a failed read."""
    result = await _skylight_request(session, "GET", "/lists")
    if result is None:
        return None
    lists = [_skylight_list_to_item(raw) for raw in result.get("data", [])]
    items = [
        _skylight_list_item_to_item(raw)
        for raw in result.get("included", [])
        if raw.get("type") == "list_item"
    ]
    return lists, items


def _skylight_grocery_list(lists: list[dict]) -> dict | None:
    """The frame's default grocery list, else its first list."""
    for candidate in lists:
        if candidate.get("default_grocery_list"):
            return candidate
    return lists[0] if lists else None


async def _skylight_sync_grocery_list(
    session: dict, items: list[str], replace: bool = False
) -> dict | None:
    """Mirror `items` onto the frame's default grocery list.

    Items already present (matched on the label, case-insensitively) are left
    alone, so ticks made on the display survive a re-push. With `replace` set,
    items no longer on the list are removed through `bulk_destroy`; the default
    is additive, so a mirror never wipes something the household added.
    Returns {list_id, added, removed}, or None on failure.
    """
    found = await _skylight_lists(session)
    if found is None:
        return None
    lists, all_items = found
    grocery = _skylight_grocery_list(lists)
    if not grocery:
        return None

    by_id = {item["id"]: item for item in all_items}
    existing = [by_id[item_id] for item_id in grocery.get("item_ids", []) if item_id in by_id]
    present = {item["label"].strip().lower() for item in existing}
    wanted = [str(label).strip() for label in items if str(label).strip()]

    added = 0
    for label in wanted:
        key = label.lower()
        if key in present:
            continue
        result = await _skylight_request(
            session, "POST", f"/lists/{grocery['id']}/list_items", {"label": label}
        )
        if result is None:
            return None
        present.add(key)
        added += 1

    removed = 0
    if replace:
        keep = {label.lower() for label in wanted}
        doomed = [item["id"] for item in existing if item["label"].strip().lower() not in keep]
        if doomed:
            result = await _skylight_request(
                session,
                "DELETE",
                f"/lists/{grocery['id']}/list_items/bulk_destroy",
                {"ids": doomed},
            )
            if result is None:
                return None
            removed = len(doomed)
    return {"list_id": grocery["id"], "added": added, "removed": removed}


@app.post("/api/integrations/skylight/stars", dependencies=[Depends(require_internal)])
async def push_skylight_stars(
    payload: dict,
    x_internal_secret: str = Header(None),
):
    """Write bonus stars through to Skylight.

    The private API path is configuration, not a guess: set
    `skylight_stars_path` (e.g. "/rewards") in Identity settings. Without it
    this returns a clear failure instead of posting to a URL we invented;
    a silently-wrong path would look like a grant that never lands.
    """
    path = await _skylight_setting("skylight_stars_path")
    if not path:
        return {
            "status": "FAILURE",
            "message": "skylight_stars_path is not configured. Set it in Settings to the frames path that awards stars",
        }
    if not path.startswith("/"):
        return {"status": "FAILURE", "message": f"skylight_stars_path must start with '/': {path!r}"}

    member = str(payload.get("member") or "").strip()
    stars = payload.get("stars")
    reason = str(payload.get("note") or payload.get("reason") or "").strip()[:200]
    if not member:
        return {"status": "FAILURE", "message": "member is required"}
    try:
        amount = int(stars)
    except (TypeError, ValueError):
        return {"status": "FAILURE", "message": "stars must be a whole number"}
    if amount == 0:
        return {"status": "FAILURE", "message": "stars must not be zero"}

    session = await _get_skylight_session(payload.get("user") or None)
    if not session:
        return {"status": "FAILURE", "message": "Skylight is not configured"}

    result = await _skylight_request(
        session,
        "POST",
        path,
        json_body={"member": member, "stars": amount, "reason": reason},
    )
    if result is None:
        return {"status": "FAILURE", "message": f"Skylight rejected the star grant on {path}"}
    return {"status": "SUCCESS", "message": f"Granted {amount} star(s) to {member}", "response": result}


@app.get("/api/integrations/skylight/chores", dependencies=[Depends(require_internal)])
async def get_skylight_chores(
    user: str | None = None,
    date: str | None = None,
    x_internal_secret: str = Header(None)
):
    """Get chores from Skylight, optionally filtered by user and/or date."""
    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}

    # The chores endpoint requires an `after`/`before` date window. The widget
    # passes the literal "today"; map that (and any non-date value) to today's
    # date window so we return just today's chores. A valid YYYY-MM-DD is
    # queried as that exact day; otherwise a bounded window keeps things sane.
    today = date_cls.today()
    window_start = window_end = today
    if date and date != "today":
        try:
            parsed = date_cls.fromisoformat(date)
            window_start = window_end = parsed
        except ValueError:
            window_start, window_end = today, today
    after = (window_start - timedelta(days=14)).isoformat()
    before = (window_end + timedelta(days=120)).isoformat()

    result = await _skylight_request(
        session, "GET", "/chores", params={"after": after, "before": before}
    )
    if result is None or not isinstance(result, dict) or "data" not in result:
        # A stale token can answer with an HTML login page or an empty body.
        # The request helper clears the cached session on that signal; retry
        # once with a freshly established session before reporting failure.
        session = await _get_skylight_session(user)
        if session:
            result = await _skylight_request(
                session, "GET", "/chores", params={"after": after, "before": before}
            )
    if result is None or not isinstance(result, dict) or "data" not in result:
        return {"status": "FAILURE", "message": "Failed to fetch chores"}

    raw_chores = result.get("data", [])

    # The private API returns the whole family frame and exposes no per-user
    # assignee data, so we surface every chore and let the widget render them.
    day = window_end.isoformat()
    included_map = _skylight_included_map(result)
    pairs = [
        (c, _skylight_chore_to_item(c, included_map))
        for c in raw_chores
        if str((c.get("attributes", {}) or {}).get("start") or "").startswith(day)
    ]

    # When a specific (non-admin) user is requested, keep only the chores
    # assigned to them. The gateway blanks `user` for admins so they see the
    # whole family frame. Matching is case-insensitive and lenient (a name
    # contained within the other) so a Jarvis OS username lines up with the
    # Skylight category label.
    if user:
        uname = str(user).strip().lower()
        if uname:
            pairs = [
                p
                for p in pairs
                if any(
                    uname == a.lower() or uname in a.lower() or a.lower() in uname
                    for a in (p[1].get("assignees") or [])
                )
            ]

    chores = [p[1] for p in pairs]

    # Surface each returned assignee's Skylight category color so the UI can
    # tint that member's column.
    assignee_meta: dict = {}
    for raw, item in pairs:
        color = _skylight_assignee_color(raw, included_map)
        for name in item.get("assignees") or []:
            if color:
                assignee_meta[name] = color

    return {"status": "SUCCESS", "chores": chores, "assignee_meta": assignee_meta}


async def _tell_garden_about_chore(chore_id: str, user: str | None, *, done: bool) -> None:
    """Report a chore tick (or un-tick) to Garden, whose plants may follow it.

    Every completion in the stack goes through ``complete_skylight_chore`` (the
    app via the gateway, Jarvis's chores handler), so this is the one place that
    keeps a plant's watering in step with the chore chart. A Garden that does
    not answer is logged, never raised: it must not fail the tick-off itself.
    """
    import aiohttp

    from services.config import GARDEN_SVC_URL, INTERNAL_SECRET

    hook = "skylight-chore-completed" if done else "skylight-chore-uncompleted"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as client, client.post(
            f"{GARDEN_SVC_URL.rstrip('/')}/hooks/{hook}",
            json={"chore_id": chore_id, "performed_by": user or ""},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
        ) as resp:
            if resp.status >= 400:
                log.warning("Garden %s for chore %s answered HTTP %s: %s",
                               hook, chore_id, resp.status, (await resp.text())[:200])
    except Exception as exc:
        log.warning("Garden %s for chore %s failed: %s: %s", hook, chore_id, type(exc).__name__, exc)


@app.post("/api/integrations/skylight/chores/{chore_id}/complete", dependencies=[Depends(require_internal)])
async def complete_skylight_chore(
    chore_id: str,
    user: str | None = None,
    x_internal_secret: str = Header(None),
    origin: str | None = None,
):
    """Mark a Skylight chore as complete."""
    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}

    # Chore ids from the API are instance ids of the form
    # {series}-{YYYY}-{MM}-{DD} or {series}-{YYYY}-{MM}-{DD}-{HHMM}. The
    # completions endpoint expects the numeric series id in the path plus the
    # instance date -- and, for time-of-day routines, the time in its own
    # instance_time field.
    series_id, instance_date, instance_time = _skylight_chore_ids(chore_id)
    body = {"id": series_id, "instance_date": instance_date, "status": "complete"}
    if instance_time is not None:
        body["instance_time"] = instance_time
    result = await _skylight_request(
        session, "PUT", f"/chores/{series_id}/completions", body,
    )
    if result is not None:
        if origin != "garden":  # Garden's own mirror: it already logged the watering
            await _tell_garden_about_chore(chore_id, user, done=True)
        return {"status": "SUCCESS", "message": "Chore completed"}
    return {"status": "FAILURE", "message": "Failed to complete chore"}


@app.post("/api/integrations/skylight/chores/{chore_id}/uncomplete", dependencies=[Depends(require_internal)])
async def uncomplete_skylight_chore(
    chore_id: str,
    user: str | None = None,
    x_internal_secret: str = Header(None)
):
    """Mark a Skylight chore as incomplete by resetting its status to pending.

    The completion state lives on the *instance*, under the same
    ``/chores/{series}/completions`` endpoint that marks it done -- so this is
    the exact inverse of `complete_skylight_chore`, with the instance date in the
    body. It used to ``PUT /chores/{series} {"status": "pending"}`` instead, which
    Skylight accepted and silently ignored: the series definition changed while
    the chore stayed checked off, so ticking it back on did nothing. Verified
    live against the family account: complete then uncomplete left
    ``completed: true``.
    """
    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}

    series_id, instance_date, instance_time = _skylight_chore_ids(chore_id)
    body = {"id": series_id, "instance_date": instance_date, "status": "pending"}
    if instance_time is not None:
        body["instance_time"] = instance_time
    result = await _skylight_request(
        session, "PUT", f"/chores/{series_id}/completions", body,
    )
    if result is not None:
        await _tell_garden_about_chore(chore_id, user, done=False)
        return {"status": "SUCCESS", "message": "Chore uncompleted"}
    return {"status": "FAILURE", "message": "Failed to uncomplete chore"}


# Managing chores (add / change / remove): services/execution/skylight_chores.py.
# Who may is the caller's decision (the gateway allows admins and mothers, the
# assistant's chores handler the same); these routes only talk to Skylight.


@app.get("/api/integrations/skylight/members", dependencies=[Depends(require_internal)])
async def get_skylight_members(user: str | None = None):
    """The family members on the Skylight chore chart (who a chore can be for)."""
    from services.execution import skylight_chores

    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}
    members = await skylight_chores.list_members(session, _skylight_request)
    if members is None:
        return {"status": "FAILURE", "message": "Failed to read the Skylight chore chart"}
    return {"status": "SUCCESS", "members": members}


@app.post("/api/integrations/skylight/chores", dependencies=[Depends(require_internal)])
async def create_skylight_chore(body: dict, user: str | None = None):
    """Add a chore: ``{title, assignees, date, time, repeat, until, stars, emoji, note}``.

    Returns the ids Skylight gave the new chores, so a caller can keep the
    linkage (Garden stores one on the plant to mirror care both ways).
    """
    from services.execution import skylight_chores

    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}
    try:
        made = await skylight_chores.create(session, _skylight_request, body or {})
    except skylight_chores.ChoreError as e:
        return {"status": "FAILURE", "message": str(e)}
    chore_ids: list[str] = []
    for item in made:
        chore_id = _created_chore_id(item)
        if chore_id and chore_id not in chore_ids:
            chore_ids.append(chore_id)
    return {
        "status": "SUCCESS",
        "message": "Chore added",
        "created": len(made),
        "chore_ids": chore_ids,
    }


def _created_chore_id(item: Any) -> str | None:
    """The id of one entry from ``skylight_chores.create``.

    ``create`` flattens what Skylight answered, but a response can arrive either
    as the object itself or wrapped in ``{"data": ...}`` (a list for a repeating
    chore); all shapes are accepted, and the id is normalised to a string so a
    caller can store and compare it.
    """
    node: Any = item
    if isinstance(node, dict) and "id" not in node:
        node = node.get("data")
    if isinstance(node, list):
        node = node[0] if node else None
    if isinstance(node, dict):
        chore_id = node.get("id")
        if chore_id not in (None, ""):
            return str(chore_id)
    return None


@app.patch("/api/integrations/skylight/chores/{chore_id}", dependencies=[Depends(require_internal)])
async def update_skylight_chore(chore_id: str, body: dict, user: str | None = None):
    """Change a chore; ``apply_to`` ``one`` (that day) or ``all`` for a repeating one."""
    from services.execution import skylight_chores

    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}
    try:
        await skylight_chores.update(session, _skylight_request, chore_id, body or {})
    except skylight_chores.ChoreError as e:
        return {"status": "FAILURE", "message": str(e)}
    return {"status": "SUCCESS", "message": "Chore updated"}


@app.delete("/api/integrations/skylight/chores/{chore_id}", dependencies=[Depends(require_internal)])
async def delete_skylight_chore(chore_id: str, apply_to: str | None = None, user: str | None = None):
    """Remove a chore: ``apply_to=one`` (that day of a repeating chore) or ``all``."""
    from services.execution import skylight_chores

    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}
    try:
        await skylight_chores.delete(session, _skylight_request, chore_id, apply_to)
    except skylight_chores.ChoreError as e:
        return {"status": "FAILURE", "message": str(e)}
    return {"status": "SUCCESS", "message": "Chore removed"}


@app.get("/api/integrations/skylight/rewards", dependencies=[Depends(require_internal)])
async def get_skylight_rewards(
    user: str | None = None,
    x_internal_secret: str = Header(None)
):
    """Get Skylight rewards."""
    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}

    result = await _skylight_request(session, "GET", "/rewards")
    if result is None:
        return {"status": "FAILURE", "message": "Failed to fetch rewards"}

    rewards = result.get("data", []) if isinstance(result, dict) else []
    return {"status": "SUCCESS", "rewards": rewards}


@app.post("/api/integrations/skylight/rewards/{reward_id}/redeem", dependencies=[Depends(require_internal)])
async def redeem_skylight_reward(
    reward_id: str,
    body: dict | None = None,
    user: str | None = None,
    x_internal_secret: str = Header(None)
):
    """Redeem a Skylight reward."""
    body = body or {}
    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}

    result = await _skylight_request(session, "POST", f"/rewards/{reward_id}/redeem", body or None)
    if result is not None:
        return {"status": "SUCCESS", "message": "Reward redeemed"}
    return {"status": "FAILURE", "message": "Failed to redeem reward"}


@app.get("/api/integrations/skylight/calendar/events", dependencies=[Depends(require_internal)])
async def get_skylight_calendar_events(
    user: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    timezone: str | None = None,
    x_internal_secret: str = Header(None)
):
    """Get Skylight calendar events for a date window."""
    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}

    if not start_date:
        start_date = (date_cls.today() - timedelta(days=14)).isoformat()
    if not end_date:
        end_date = (date_cls.today() + timedelta(days=120)).isoformat()

    params = {
        "date_min": start_date,
        "date_max": end_date,
        "timezone": timezone or "America/New_York",
    }
    result = await _skylight_request(session, "GET", "/calendar_events", params=params)
    if result is None:
        return {"status": "FAILURE", "message": "Failed to fetch calendar events"}

    events = result.get("data", []) if isinstance(result, dict) else []
    return {"status": "SUCCESS", "events": events}


@app.post("/api/integrations/skylight/calendar/events", dependencies=[Depends(require_internal)])
async def create_skylight_calendar_event(
    body: dict | None = None,
    user: str | None = None,
    x_internal_secret: str = Header(None)
):
    """Create a Skylight calendar event. Body: summary, start, end, description, location, ..."""
    body = body or {}
    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight not configured"}

    result = await _skylight_request(session, "POST", "/calendar_events", body or None)
    if result is not None:
        return {"status": "SUCCESS", "message": "Event created", "event": result}
    return {"status": "FAILURE", "message": "Failed to create event"}


@app.get("/api/integrations/skylight/meals", dependencies=[Depends(require_internal)])
async def get_skylight_meals(
    user: str | None = None,
    x_internal_secret: str = Header(None),
):
    """Whether Skylight is connected, plus the planner's meal categories.

    `configured` comes from the cheap credentials probe (no OAuth), so the
    Recipes page can show its "not connected" state without a sign-in attempt.
    When it is connected but the categories cannot be read, this says so
    (FAILURE) instead of pretending the frame has no meal slots.
    """
    if not await _skylight_configured(user):
        return {"status": "SUCCESS", "configured": False, "categories": []}
    session = await _get_skylight_session(user)
    if not session:
        return {
            "status": "FAILURE",
            "configured": True,
            "categories": [],
            "message": "Skylight sign-in failed",
        }
    categories = await _skylight_meal_categories(session)
    if categories is None:
        return {
            "status": "FAILURE",
            "configured": True,
            "categories": [],
            "message": "Could not read the Skylight meal categories",
        }
    return {"status": "SUCCESS", "configured": True, "categories": categories}


@app.get("/api/integrations/skylight/meals/week", dependencies=[Depends(require_internal)])
async def get_skylight_meal_week(
    user: str | None = None,
    date_min: str | None = None,
    date_max: str | None = None,
    x_internal_secret: str = Header(None),
):
    """The frame's meal sittings for a date window (default: today + 6 days)."""
    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight is not configured"}

    start = date_min or date_cls.today().isoformat()
    end = date_max or (date_cls.today() + timedelta(days=6)).isoformat()
    sittings = await _skylight_week_sittings(session, start, end)
    if sittings is None:
        return {"status": "FAILURE", "message": "Failed to read the Skylight meal plan"}
    return {"status": "SUCCESS", "sittings": sittings, "date_min": start, "date_max": end}


@app.post("/api/integrations/skylight/meals/recipe", dependencies=[Depends(require_internal)])
async def send_skylight_recipe(
    body: dict | None = None,
    user: str | None = None,
    x_internal_secret: str = Header(None),
):
    """Send one recipe to the Recipe Box (idempotent: re-sending updates it).

    Body: `title`, and either `body` (the recipe note, rendered into the
    Ingredients + Instructions description) or a ready `description`; optional
    `meal_category_id` (defaults to Dinner) and `add_to_grocery_list`.
    """
    body = body or {}
    title = str(body.get("title") or "").strip()
    if not title:
        return {"status": "FAILURE", "message": "Give the recipe a name"}

    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight is not configured"}

    categories = await _skylight_meal_categories(session)
    if categories is None:
        return {"status": "FAILURE", "message": "Could not read the Skylight meal categories"}
    wanted_id = str(body.get("meal_category_id") or "").strip()
    category = next((c for c in categories if c["id"] == wanted_id), None) if wanted_id else None
    if category is None:
        category = _skylight_pick_category(categories, "dinner")
    if category is None:
        return {"status": "FAILURE", "message": "Skylight has no meal categories to file this under"}

    description = str(body.get("description") or "") or _skylight_recipe_description(
        str(body.get("body") or "")
    )
    if not description:
        return {"status": "FAILURE", "message": "That recipe has no ingredients or steps to send"}

    recipe = await _skylight_upsert_recipe(session, title, description, category["id"])
    if recipe is None:
        return {"status": "FAILURE", "message": "Skylight rejected the recipe"}

    grocery = False
    if body.get("add_to_grocery_list") and recipe.get("id"):
        grocery = await _skylight_add_recipe_to_grocery_list(session, recipe["id"])
    return {
        "status": "SUCCESS",
        "message": f'Sent "{title}" to the Skylight Recipe Box',
        "recipe_id": recipe.get("id"),
        "category_id": category["id"],
        "grocery_list": grocery,
    }


@app.post("/api/integrations/skylight/meals/plan", dependencies=[Depends(require_internal)])
async def push_skylight_week(
    body: dict | None = None,
    user: str | None = None,
    x_internal_secret: str = Header(None),
):
    """Push the week's plan: each day becomes a dinner sitting.

    Body: `days` = [{date, title, body}], optional `meal_category_id` (default
    Dinner) and `add_to_grocery_list`. Each recipe is upserted into the Recipe
    Box first (so a sitting can point at it), then planned; per-day failures are
    collected rather than aborting the whole push.
    """
    body = body or {}
    days = body.get("days") or []
    if not isinstance(days, list) or not days:
        return {"status": "FAILURE", "message": "There are no planned dinners to push"}

    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight is not configured"}

    categories = await _skylight_meal_categories(session)
    if categories is None:
        return {"status": "FAILURE", "message": "Could not read the Skylight meal categories"}
    wanted_id = str(body.get("meal_category_id") or "").strip()
    category = next((c for c in categories if c["id"] == wanted_id), None) if wanted_id else None
    if category is None:
        category = _skylight_pick_category(categories, "dinner")
    if category is None:
        return {"status": "FAILURE", "message": "Skylight has no meal categories to file this under"}

    planned: list[dict] = []
    failed: list[dict] = []
    for day in days:
        if not isinstance(day, dict):
            failed.append({"date": None, "title": None, "reason": "malformed day"})
            continue
        date = str(day.get("date") or "").strip()
        title = str(day.get("title") or "").strip()
        if not date or not title:
            failed.append({"date": date or None, "title": title or None, "reason": "missing date or recipe"})
            continue
        description = _skylight_recipe_description(str(day.get("body") or ""))
        if not description:
            failed.append({"date": date, "title": title, "reason": "no ingredients or steps"})
            continue
        recipe = await _skylight_upsert_recipe(session, title, description, category["id"])
        if recipe is None:
            failed.append({"date": date, "title": title, "reason": "recipe could not be saved"})
            continue
        sitting = await _skylight_plan_sitting(session, date, recipe.get("id"), category["id"])
        if sitting is None:
            failed.append({"date": date, "title": title, "reason": "sitting could not be planned"})
            continue
        planned.append(
            {"date": date, "title": title, "recipe_id": recipe.get("id"), "sitting_id": sitting.get("id")}
        )
        if body.get("add_to_grocery_list") and recipe.get("id"):
            await _skylight_add_recipe_to_grocery_list(session, recipe["id"])

    if planned and not failed:
        status = "SUCCESS"
    elif planned:
        status = "PARTIAL"
    else:
        status = "FAILURE"
    return {"status": status, "planned": planned, "failed": failed, "category_id": category["id"]}


@app.post("/api/integrations/skylight/meals/grocery", dependencies=[Depends(require_internal)])
async def push_skylight_grocery(
    body: dict | None = None,
    user: str | None = None,
    x_internal_secret: str = Header(None),
):
    """Mirror a shopping list onto the frame's default grocery list.

    Body: `items` = ["2 lb chicken", ...], optional `replace` to also remove
    items no longer on the list (via bulk_destroy). Additive by default.
    """
    body = body or {}
    items = body.get("items")
    if not isinstance(items, list):
        return {"status": "FAILURE", "message": "items must be a list"}

    session = await _get_skylight_session(user)
    if not session:
        return {"status": "FAILURE", "message": "Skylight is not configured"}

    result = await _skylight_sync_grocery_list(
        session, [str(item) for item in items], replace=bool(body.get("replace"))
    )
    if result is None:
        return {"status": "FAILURE", "message": "Could not update the Skylight grocery list"}
    return {
        "status": "SUCCESS",
        "message": f"Added {result['added']} item(s) to the Skylight grocery list",
        **result,
    }


# --- Deleting a person, and finding timers/playback they left behind ---------
# The app-level require_internal dependency protects these like every other route.

class _OrphanRequest(BaseModel):
    usernames: list[str] = []
    clean: bool = False


async def _purge_execution_user(username: str) -> dict[str, int]:
    from redis.asyncio import Redis

    from services.config import REDIS_URL
    from services.execution import media_playback_registry

    name = (username or "").strip().lower()
    counts: dict[str, int] = {}
    if not name:
        return counts
    counts["media_playback_states"] = await media_playback_registry.forget_user(name)
    counts["photo_marks"] = await asyncio.to_thread(photo_marks.forget, name)
    counts["photo_albums"] = await asyncio.to_thread(photo_albums.forget, name)
    counts["photo_uploads"] = await asyncio.to_thread(photo_uploads.forget, name)

    r = Redis.from_url(REDIS_URL, decode_responses=True)
    try:
        removed = 0
        async for key in r.scan_iter(match=f"timer:{name}:*", count=500):
            removed += int(await r.delete(key) or 0)
        for key in (f"ha:presence:{name}", f"voice:learning:{name}"):
            removed += int(await r.delete(key) or 0)
        await r.hdel("ha:presence:all", name)
        counts["redis_keys"] = removed

        # ``admin:alerts:credentials`` is one JSON document keyed
        # ``{service}:{account}``; drop the deleted person's accounts.
        raw = await r.get("admin:alerts:credentials")
        if raw:
            try:
                doc = json.loads(raw)
                changed = False
                for section in ("flagged", "quiet"):
                    entries = doc.get(section) or {}
                    for key in [key for key in entries if key.rsplit(":", 1)[-1] == name]:
                        entries.pop(key, None)
                        changed = True
                if changed:
                    await r.set("admin:alerts:credentials", json.dumps(doc))
                    counts["credential_alerts"] = 1
            except Exception:
                pass
    finally:
        await r.aclose()
    return counts


@app.post("/internal/users/{username}/purge")
async def internal_purge_user(username: str):
    return {"service": "execution", "username": username, "removed": await _purge_execution_user(username)}


@app.post("/internal/orphans")
async def internal_orphans(body: _OrphanRequest):
    from redis.asyncio import Redis

    from services.config import REDIS_URL
    from services.execution import media_playback_registry

    known = {name.strip().lower() for name in body.usernames if name and name.strip()}
    found: dict[str, list[str]] = {}
    usernames = [name for name in await media_playback_registry.all_usernames() if name and name not in known]
    if usernames:
        found["media_playback_states.username"] = sorted(set(usernames))

    r = Redis.from_url(REDIS_URL, decode_responses=True)
    try:
        presence = await r.hkeys("ha:presence:all")
        stale = [name for name in presence if name and name not in known]
        if stale:
            found["ha:presence:all"] = sorted(set(stale))
        timer_users: set[str] = set()
        async for key in r.scan_iter(match="timer:*:*", count=1000):
            parts = key.split(":")
            if len(parts) >= 3 and parts[1] not in ("__household__",) and parts[1] not in known:
                timer_users.add(parts[1])
        if timer_users:
            found["timer.bucket"] = sorted(timer_users)
    finally:
        await r.aclose()

    cleaned = 0
    if body.clean:
        names = {name for values in found.values() for name in values}
        for name in names:
            if name.lower() not in known:
                await _purge_execution_user(name)
                cleaned += 1
    return {"service": "execution", "orphans": found, "cleaned": cleaned}
