"""
Gateway configuration.

NO .env imports for service URLs or credentials.
All runtime settings come from Identity service at runtime.
.env is seed-only (used only by Identity's /api/admin/seed endpoint).

Only INTERNAL_SECRET is read from the environment (set by docker-compose).
Service URLs default to Docker DNS names but are overridable via Identity settings.
"""
import logging
import os

# Import runtime-resolved values from services.config (updated by resolve_runtime_config)
from services.config import (
    BIBLE_SVC_URL,
    CONTROL_PLANE_URL,
    EXECUTION_SVC_URL,
    GARDEN_SVC_URL,
    GEO_SVC_URL,
    HEALTH_SVC_URL,
    IDENTITY_SVC_URL,
    LLM_URL,
    LOGGING_SVC_URL,
    RAG_SVC_URL,
    REDIS_URL,
    SEARXNG_URL,
    STORAGE_SVC_URL,
    WORKSPACE_RUNTIME_SVC_URL,
)

LLAMA_SERVER_PROXY_URL = os.getenv("LLAMA_SERVER_PROXY_URL")

# Telemetry scheduling service (report jobs, queue, alpaca admission).
TELEMETRY_SVC = os.getenv("TELEMETRY_SVC_URL", "http://telemetry:11438").rstrip("/")

# alpaca Stable Diffusion image backend (exposed to external clients as a tool).

# alpaca Arcade game shelf (JSON cards + playable HTML games, port 5001).
# No default: unset, arcade routes answer with an error naming this variable.
ALPACA_ARCADE_URL = (os.getenv("ALPACA_ARCADE_URL") or "").rstrip("/")
# URL the browser uses to open a game. This is deliberately the public host,
# not the LAN address: phones and the native app cannot reach the desktop's
# local name, and an http iframe inside the https app is mixed content.
# No default: unset, the games shelf reports an error naming this variable.
ALPACA_ARCADE_PUBLIC_URL = (os.getenv("ALPACA_ARCADE_PUBLIC_URL") or "").rstrip("/")
# Shared secret the arcade requires for admin actions (publishing Family Games).
# No default: an unset token makes publish/unpublish fail with a message naming
# this variable instead of silently doing nothing.
ARCADE_ADMIN_TOKEN = os.getenv("ARCADE_ADMIN_TOKEN", "")
# The bar a published Family Game must clear before family members see it:
# at least this many family votes with at least this average. Admins always
# see every game, with the reason one is not on the shelf.

# alpaca audio server (TTS + music generation). No default on purpose: an unset
# value fails with a clear message instead of probing a guessed host.
ALPACA_AUDIO_URL = (os.getenv("ALPACA_AUDIO_URL") or "").rstrip("/")

# alpaca dashboard (port 5000). This is the *front door* for most of the audio
# work: it owns /api/audio/* and /api/podcast/*, and it is what knows about the
# podcast mixer and the OpenVoice voice profiles, so prefer it over talking to
# the audio server directly. Speaker identification is not alpaca's: it runs
# on the family's own enrolled signatures (execution's voiceprint + identity).
# No default: unset, the desktop health check leaves the dashboard out.
ALPACA_WEB_URL = (os.getenv("ALPACA_WEB_URL") or "").rstrip("/")

for _name, _value in (
    ("ALPACA_ARCADE_URL", ALPACA_ARCADE_URL),
    ("ALPACA_ARCADE_PUBLIC_URL", ALPACA_ARCADE_PUBLIC_URL),
    ("ALPACA_WEB_URL", ALPACA_WEB_URL),
):
    if not _value:
        logging.getLogger("gateway.config").warning(
            "%s is not set: the features that use it are off until it is set in .env", _name
        )

# Use runtime-resolved values (or fallback to env vars)
IDENTITY_SVC = IDENTITY_SVC_URL
EXECUTION_SVC = EXECUTION_SVC_URL
GEO_SVC = GEO_SVC_URL
BIBLE_SVC = BIBLE_SVC_URL
HEALTH_SVC = HEALTH_SVC_URL
GARDEN_SVC = GARDEN_SVC_URL
RAG_SVC = RAG_SVC_URL
STORAGE_SVC = STORAGE_SVC_URL
LOGGING_SVC = LOGGING_SVC_URL
WORKSPACE_RUNTIME_SVC = WORKSPACE_RUNTIME_SVC_URL
CONTROL_PLANE_URL = CONTROL_PLANE_URL
LLM_URL = LLM_URL
OLLAMA_TIMEOUT = 300.0
REDIS_URL = REDIS_URL
SEARXNG_URL = SEARXNG_URL
LLAMA_SERVER_PROXY_URL = LLAMA_SERVER_PROXY_URL


def _safe_int(key: str, default: int) -> int:
    val = os.getenv(key)
    if val is None or val.strip() == "":
        return default
    try:
        return int(float(val))
    except ValueError:
        return default


def _safe_float(key: str, default: float) -> float:
    val = os.getenv(key)
    if val is None or val.strip() == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def _bounded(key: str, default: float, lo: float, hi: float, cast=float):
    """A numeric setting read once at startup; a malformed or out-of-range value stops the
    service with the variable named, instead of silently running on the default."""
    raw = os.getenv(key)
    if raw is None or raw.strip() == "":
        return cast(default)
    try:
        value = cast(float(raw))
    except ValueError:
        raise RuntimeError(f"{key}={raw!r} is not a number") from None
    if not lo <= value <= hi:
        raise RuntimeError(f"{key}={value} is outside {lo}..{hi}")
    return value


# --- Retrieval budget (context_router.py) ---
# What a question carries before the model asks for anything. Everything else is
# fetched on demand through the tools the knowledge map names.
#: Characters of pre-fetched hits a typed question may carry, all collections together.
RAG_PREFETCH_MAX_CHARS = _bounded("RAG_PREFETCH_MAX_CHARS", 1500, 0, 20000, int)
#: The same for a spoken question: every token read is time the person stands waiting.
RAG_PREFETCH_VOICE_MAX_CHARS = _bounded("RAG_PREFETCH_VOICE_MAX_CHARS", 800, 0, 20000, int)
#: Characters of a book chapter the gateway reads for a question that names one
#: ("chapter 4 of <Title> by <Author>"), fetched before the model runs.
CHAPTER_PREFETCH_MAX_CHARS = _bounded("CHAPTER_PREFETCH_MAX_CHARS", 24000, 1000, 100000, int)
#: Hits pre-fetched per collection.
RAG_PREFETCH_K = _bounded("RAG_PREFETCH_K", 3, 1, 3, int)
#: Cosine floor for a pre-fetched hit. Measured with nomic-embed-text-v1.5 on household
#: questions: the right device/file/capability scored 0.54-0.82, the best unrelated row
#: 0.41-0.50.
RAG_PREFETCH_MIN_SIMILARITY = _bounded("RAG_PREFETCH_MIN_SIMILARITY", 0.53, -1.0, 1.0)
#: Cosine floor for a search the model asked for (ContextSearchRequest): looser, since
#: the model chose the collection and the words.
RAG_SEARCH_MIN_SIMILARITY = _bounded("RAG_SEARCH_MIN_SIMILARITY", 0.45, -1.0, 1.0)
#: Most characters one retrieved hit may contribute (to a prefetch or a search result).
RAG_HIT_MAX_CHARS = _bounded("RAG_HIT_MAX_CHARS", 600, 100, 4000, int)


# --- Inter-service auth (set by docker-compose) ---
INTERNAL_SECRET = os.getenv("INTERNAL_SECRET", "")

# --- Constants (not user-configurable) ---
SYSTEM_IDENTITY = "raven_system"

# --- Raven agent limits (overridable via Identity settings) ---
# Hard wall-clock cap for a single Raven mission. Kept deliberately low (30 min)
# so a model that loops without making distinct progress (e.g. re-running the
# same failing step with slightly varied command text to dodge the literal-string
# loop detector) is force-terminated well before it can saturate RAG/Execution
# for an hour. Overridable via RAVEN_MAX_TOTAL_SECONDS env if a legitimately long
# mission needs more time. Mirrors services/config.py's 1800s default.
RAVEN_MAX_TOTAL_SECONDS = _safe_int("RAVEN_MAX_TOTAL_SECONDS", 1800)
# If a mission is preempted continuously for longer than this cap, the agent
# pauses it cleanly instead of failing it. The preemption itself never consumes
# an inference retry.
RAVEN_PREEMPTION_WAIT_CAP_SECONDS = _safe_int("RAVEN_PREEMPTION_WAIT_CAP_SECONDS", 1800)
RAVEN_ITERATION_TIMEOUT = _safe_int("RAVEN_ITERATION_TIMEOUT", 600)
RAVEN_HEARTBEAT_INTERVAL = _safe_int("RAVEN_HEARTBEAT_INTERVAL", 30)
RAVEN_HUNG_THRESHOLD = _safe_int("RAVEN_HUNG_THRESHOLD", 600)
RAVEN_CHECK_INTERVAL = _safe_int("RAVEN_CHECK_INTERVAL", 300)
RAVEN_ERROR_THRESHOLD = _safe_int("RAVEN_ERROR_THRESHOLD", 5)

# --- ABS / media timeouts ---
# Audiobookshelf is a separate host reached over the network, so the first call
# pays DNS + TLS + its own request time: measured cold at 5.26s, which the old
# 5s budget cut off and reported as "ABS unavailable" even though ABS answers in
# ~0.2s once warm. 12s leaves room for a cold call and still lands below the
# browser's 15s axios timeout, so the server answers first with a real notice.
ABS_TIMEOUT = _safe_int("ABS_TIMEOUT", 12)
# The liveness probe should fail fast: when the ABS host is down it accepts the
# connection and never answers, so a 12s wait only makes the Media page spin.
ABS_PROBE_TIMEOUT = _safe_int("ABS_PROBE_TIMEOUT", 4)

# --- Phase 2: env-configurable poll intervals (capped backoff / fallback) ---
# /api/ps has no push/event API, so the Ollama slot wait still polls, but with
# an exponential backoff capped at OLLAMA_SLOT_POLL_MAX instead of a fixed 1s.
OLLAMA_SLOT_POLL_INTERVAL = _safe_float("OLLAMA_SLOT_POLL_INTERVAL", 1.0)
OLLAMA_SLOT_POLL_MAX = _safe_float("OLLAMA_SLOT_POLL_MAX", 5.0)
# The SSE job-status stream waits on a Redis pub/sub channel for status changes
# and only falls back to a direct GET every JOB_STATUS_POLL_INTERVAL seconds.
JOB_STATUS_POLL_INTERVAL = _safe_float("JOB_STATUS_POLL_INTERVAL", 5.0)

# --- Phase 3: shared in-memory cache TTLs (env-configurable) ---
# Global settings and resolved identity are fetched on every chat; cache them
# for SETTINGS_CACHE_TTL / IDENTITY_CACHE_TTL seconds. The TTL bounds the
# exposure window of cached identity (which includes tokens) and guarantees
# eventual consistency even if an invalidation call is missed.
SETTINGS_CACHE_TTL = _safe_float("SETTINGS_CACHE_TTL", 30.0)
IDENTITY_CACHE_TTL = _safe_float("IDENTITY_CACHE_TTL", 30.0)

# --- Phase 3: Redis-backed entity/device cache TTLs (env-configurable) ---
# Live device states for Jarvis's answers. Deliberately short: a miss is read
# through from HA, while a long TTL would let Jarvis report a light as off a few
# minutes after it was switched on. The 5-minute cleanup pass only pre-warms it.
HA_STATE_CACHE_TTL = _safe_int("HA_STATE_CACHE_TTL", 60)
MEDIA_DEVICE_CACHE_TTL = _safe_int("MEDIA_DEVICE_CACHE_TTL", 604800)  # 7 days

# --- Misc ---
FAST_PATH_THRESHOLD = _safe_float("FAST_PATH_THRESHOLD", 0.85)
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL")
PHRASEBOOK_PATH = os.getenv("PHRASEBOOK_PATH")
TIMEZONE = os.getenv("TIMEZONE")  # Resolved at runtime from Identity settings


def thinking_harnesses() -> frozenset[str]:
    """Harness names allowed to keep the model's reasoning on (env, per call).

    Names match ``reasoning_effort.for_harness``: ``raven``, ``mission``,
    ``selffix``, ``workspace``, ``satellite``, ``voice``, ``lookup``. Empty by
    default: every request still asks the model to skip reasoning, exactly as
    before this setting existed. Read per call so a deployment can change it
    without restarting the gateway.
    """
    return frozenset(
        name.strip().lower()
        for name in os.getenv("THINKING_HARNESSES", "").split(",")
        if name.strip()
    )


THINKING_HARNESSES = thinking_harnesses()

# --- CONFIG dict for backward compat (resolved at runtime from Identity) ---
CONFIG = {
    "assistant_model": os.getenv("ASSISTANT_MODEL"),
    "librarian_model": os.getenv("LIBRARIAN_MODEL"),
    "coding_model": os.getenv("CODING_MODEL"),
    "thinking_harnesses": THINKING_HARNESSES,
}
