"""Jarvis Health service.

The store and the arithmetic behind the Health hub: profiles, open metric
ingestion, sleep, morning check-ins and nutrition. Activity (steps, workouts,
distance) stays in **geo**, where it already lives and is already fused across
devices; this service never copies those numbers. The summary deliberately
returns ``activity: null`` and the UI composes the two sources, so there is one
answer per question.

Design commitments:

* Readings keep their ``source``. A watch, Health Connect, a scale and a hand
  entry are distinguishable forever.
* Ingestion is idempotent when a source supplies an ``external_id``.
* Missing data is reported as missing, never as a zero or a guessed score.
* Nutrition targets come from the profile's own maths (Mifflin-St Jeor);
  minors never get a deficit range.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from collections.abc import Iterator
from contextlib import asynccontextmanager
from datetime import UTC, date, datetime, timedelta
from typing import Any

import aiohttp
from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictBool, field_validator
from sqlmodel import Session, SQLModel, create_engine, select

from services.common.secrets import secret_matches
from services.common.sqlite import add_missing_columns, apply_sqlite_pragmas
from services.config import INTERNAL_SECRET
from services.health import (
    challenges,
    cheers,
    clinician,
    coaching,
    cycle,
    fasting,
    fasting_notices,
    fasting_traditions,
    food_seed,
    goals,
    meal_loop,
    preferences,
    recipe_estimate,
    scoring,
    streaks,
    weekly,
)
from services.health.models import (
    ChallengeMember,
    Checkin,
    Cheer,
    ClinicianConsent,
    CoachingRule,
    CycleLog,
    CyclePeriod,
    CycleSettings,
    FamilyChallenge,
    FastingSession,
    FoodEntry,
    HealthGoal,
    HealthPreferences,
    HealthProfile,
    HealthShare,
    MetricSample,
    OffProduct,
    RecipeMade,
    RecipeRating,
    SleepSession,
    utcnow,
)
from services.shared.info_endpoint import info_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s")
log = logging.getLogger("health")

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("health")

_START_TIME = time.time()
DEFAULT_DATABASE_URL = "sqlite:////data/health.db"
METRICS = tuple(scoring.METRIC_UNITS)
MEALS = ("breakfast", "lunch", "dinner", "snack")
CYCLE_FLOWS = ("spotting", "light", "medium", "heavy")
CYCLE_SYMPTOMS = (
    "cramps",
    "headache",
    "bloating",
    "acne",
    "breast_tenderness",
    "fatigue",
    "cravings",
    "backache",
    "nausea",
    "insomnia",
    "mood_swing",
)
OVULATION_TESTS = ("negative", "positive", "inconclusive")
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,79}$")
SOURCES_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
OFF_BASE = "https://world.openfoodfacts.org"
OFF_HEADERS = {"User-Agent": "Jarvis-OS/1.0 (family health hub; self-hosted)"}
DEFAULT_SLEEP_NEED = 480
DEFAULT_WATER_GOAL = 2000


# --- database --------------------------------------------------------------


def _database_url() -> str:
    return os.getenv("HEALTH_DATABASE_URL") or DEFAULT_DATABASE_URL


def _engine():
    url = _database_url()
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}}
    engine = create_engine(url, pool_pre_ping=True, **kwargs)
    # WAL keeps a reader from blocking a writer: on the default rollback
    # journal a long read and a phone's write turned into "database is
    # locked" 500s. A no-op for a non-SQLite database.
    apply_sqlite_pragmas(engine)
    return engine


FDC_SEED_FILENAME = "fdc-seed.db"
_SEED_CACHE: dict[str, food_seed.FoodSeed] = {}


def _seed_path() -> str:
    """Where the USDA seed lives: FDC_SEED_PATH, else beside the database."""
    explicit = os.getenv("FDC_SEED_PATH")
    if explicit:
        return explicit
    url = _database_url()
    if url.startswith("sqlite:///"):
        folder = os.path.dirname(url[len("sqlite:///") :]) or "."
        return os.path.join(folder, FDC_SEED_FILENAME)
    return f"/data/{FDC_SEED_FILENAME}"


def _seed() -> food_seed.FoodSeed:
    path = _seed_path()
    seed = _SEED_CACHE.get(path)
    if seed is None:
        seed = food_seed.FoodSeed(path)
        _SEED_CACHE[path] = seed
    return seed


@asynccontextmanager
async def lifespan(app: FastAPI):
    engine = _db()
    SQLModel.metadata.create_all(engine)
    # create_all adds tables, never columns: without this a field added to a
    # model would crash-loop the service with "no such column" until somebody
    # wrote the ALTER by hand.
    added = add_missing_columns(engine, SQLModel.metadata)
    if added:
        log.info("[Health] added missing column(s): %s", ", ".join(added))
    # Sex is male or female; a profile stored under the removed "other" option
    # is reset to "not set" so its owner picks one instead of keeping a value
    # the UI can no longer show.
    with Session(engine) as session:
        legacy = session.exec(select(HealthProfile).where(HealthProfile.sex == "other")).all()
        for profile in legacy:
            profile.sex = None
        if legacy:
            session.commit()
            log.info("[Health] reset %d profile(s) from sex=other to not set", len(legacy))
    log.info("[Health] ready db=%s", _database_url())
    # The hours of prayer and the end of a running fast (fasting_notices).
    reminders = asyncio.create_task(fasting_notices.reminder_loop(_db, _household_tz))
    # The coach's in-process safety net (hydration/sleep/movement nudges) and
    # the keep-alive that keeps its timer on the automation bus (coaching).
    coach_tick = asyncio.create_task(coaching.reminder_loop(_db, _household_tz))
    coach_bus = asyncio.create_task(coaching.bus_loop(coaching.redis_factory))
    try:
        yield
    finally:
        reminders.cancel()
        coach_tick.cancel()
        coach_bus.cancel()


from services.common.logging_utils import redact_access_log  # noqa: E402

redact_access_log()
app = FastAPI(title="Jarvis Health Service", lifespan=lifespan)
app.state.engine = None


def _db():
    if app.state.engine is None:
        app.state.engine = _engine()
    return app.state.engine


def get_session() -> Iterator[Session]:
    with Session(_db()) as session:
        yield session


# --- service-to-service guard ---------------------------------------------


def _verify_internal_secret(header_secret: str | None) -> bool:
    # Constant-time, and closed when the secret is unset. This used to return
    # True for every caller when INTERNAL_SECRET was empty, which made the
    # service open to anything that could reach its port.
    # Header only: the secret used to be accepted as a ?x_internal_secret= query
    # parameter too, which puts the household's master secret in access logs.
    return secret_matches(header_secret, INTERNAL_SECRET)


@app.middleware("http")
async def require_internal_secret_middleware(request: Request, call_next):
    """Only the gateway may call this service.

    The service also listens on its own container port, so a per-route check
    would be one forgotten decorator away from exposing a family's health data.
    Only ``/health`` is exempt (container healthcheck, carries no data).
    """
    if request.url.path.rstrip("/") in ("/health", ""):
        return await call_next(request)
    secret = request.headers.get("X-Internal-Secret")
    if not _verify_internal_secret(secret):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})
    user = (request.headers.get("X-User-Id") or "").strip().lower()
    if user and _family_minor(request):
        await run_in_threadpool(_enforce_kid_mode, user)
    return await call_next(request)


def _family_minor(request: Request) -> bool:
    """The gateway says the caller's family role is a minor's (child or teen).

    Only an explicit ``true`` counts here: this switches kid mode on, so an
    unreachable Identity (``unknown``) leaves the stored choice alone.
    """
    return (request.headers.get("X-User-Is-Minor") or "").strip().lower() == "true"


def _enforce_kid_mode(user: str) -> None:
    """Every minor's profile is in kid mode, whatever was saved (decided
    2026-10-24). Stored, so every read that checks ``kid_mode`` agrees."""
    with Session(_db()) as session:
        profile = session.get(HealthProfile, user)
        if profile is not None and not profile.kid_mode:
            profile.kid_mode = True
            profile.updated_at = utcnow()
            session.commit()


app.include_router(info_router)


def _user(request: Request) -> str:
    """The acting username, forwarded by the gateway after authentication.

    No fallback identity: an unauthenticated request has no health data, and
    defaulting to the admin would be exactly the privacy bug this avoids.
    """
    user = (request.headers.get("X-User-Id") or "").strip().lower()
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def _admin(request: Request) -> bool:
    return (request.headers.get("X-User-Is-Admin") or "").lower() in ("1", "true", "yes")


# --- validation helpers ----------------------------------------------------


def _day(value: str | None, *, field: str = "day") -> str:
    if not value:
        raise HTTPException(status_code=422, detail=f"{field} is required (YYYY-MM-DD)")
    if not DAY_RE.match(value):
        raise HTTPException(status_code=422, detail=f"{field} must be YYYY-MM-DD")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{field} is not a real date") from exc
    # A day more than one ahead is a typo, not a plan: it would sit in the
    # weekly digest and in the streaks as a day that never happened. One day of
    # slack matches `_instant`, so logging "tonight" still works.
    if parsed > date.today() + timedelta(days=1):
        raise HTTPException(status_code=422, detail=f"{field} cannot be in the future")
    return value


def _instant(value: str | None, *, field: str = "recorded_at") -> str:
    """Normalise an ISO-8601 instant. A date-only value anchors at local noon.

    A bare date carries no timezone, so noon is the one anchor that cannot slip
    into the previous or next day; it is only accepted for readings (weight,
    body fat) where the exact hour is irrelevant.
    """
    if not value:
        return datetime.now(UTC).isoformat()
    text = value.strip()
    if DAY_RE.match(text):
        return f"{text}T12:00:00"
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=f"{field} must be ISO-8601") from exc
    if parsed.tzinfo is None:
        # A bare instant came from a person or a device on this network, not
        # from UTC. Anchor it to the household's timezone so a 22:30 bedtime
        # does not render as 15:30 in the UI.
        parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
    now = datetime.now(UTC)
    if parsed > now + timedelta(days=1):
        raise HTTPException(status_code=422, detail=f"{field} is in the future")
    if parsed.year < 1900:
        raise HTTPException(status_code=422, detail=f"{field} is implausibly old")
    return parsed.isoformat()


def _household_tz():
    """The zone the household lives in - the service's own local zone.

    The container runs with the household ``TZ``, so ``astimezone()`` is the
    same zone ``_instant`` anchors a bare instant to.
    """
    return datetime.now().astimezone().tzinfo


def _local_day(recorded_at: str) -> str:
    """The household-local ``YYYY-MM-DD`` an instant belongs to.

    A reading is stored as an ISO-8601 string that may carry a UTC offset (the
    app posts ``new Date().toISOString()``), so ``recorded_at[:10]`` and string
    comparisons against a local day put an evening reading on the *next* day: a
    6pm Phoenix glass of water is stored ``2026-10-22T01:00:00+00:00``. Every
    day bucket goes through here instead.
    """
    try:
        parsed = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    except ValueError:
        return recorded_at[:10]
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_household_tz())
    return parsed.astimezone(_household_tz()).strftime("%Y-%m-%d")


def _metric_rows_between(
    session: Session, user: str, metric: str, first_day: str, last_day: str
) -> list[MetricSample]:
    """Metric samples whose household-local day falls in ``[first_day, last_day]``.

    The SQL window is widened by a day on each side (a stored instant can carry
    a UTC offset) and the exact local day is then decided by ``_local_day``.
    """
    lo = (date.fromisoformat(first_day) - timedelta(days=1)).isoformat()
    hi = (date.fromisoformat(last_day) + timedelta(days=2)).isoformat()
    rows = session.exec(
        select(MetricSample)
        .where(
            MetricSample.user_id == user,
            MetricSample.metric == metric,
            MetricSample.recorded_at >= lo,
            MetricSample.recorded_at < hi,
        )
        .order_by(MetricSample.recorded_at.asc())
    ).all()
    return [row for row in rows if first_day <= _local_day(row.recorded_at) <= last_day]


def _metric(metric: str) -> str:
    if metric not in scoring.METRIC_UNITS:
        raise HTTPException(
            status_code=422,
            detail=f"unknown metric {metric!r}; valid metrics: {', '.join(METRICS)}",
        )
    return metric


def _source(value: str | None) -> str:
    source = (value or "manual").strip().lower()
    if not SOURCES_RE.match(source):
        raise HTTPException(
            status_code=422,
            detail="source must be a short lowercase slug (a-z, 0-9, _ or -)",
        )
    return source


def _finite(value: float | None, name: str, low: float = 0.0) -> float:
    if value is None:
        raise HTTPException(status_code=422, detail=f"{name} is required")
    number = float(value)
    if number != number or number in (float("inf"), float("-inf")):
        raise HTTPException(status_code=422, detail=f"{name} must be a finite number")
    if number < low:
        raise HTTPException(status_code=422, detail=f"{name} must be at least {low:g}")
    return number


def _num(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number and number not in (float("inf"), float("-inf")) else None


def _sample_out(sample: MetricSample) -> dict:
    return {
        "id": sample.id,
        "user_id": sample.user_id,
        "metric": sample.metric,
        "value": sample.value,
        "unit": sample.unit,
        "recorded_at": sample.recorded_at,
        "source": sample.source,
        "external_id": sample.external_id,
        "metadata": json.loads(sample.metadata_json or "{}"),
    }


def _sleep_out(session: SleepSession) -> dict:
    return {
        "id": session.id,
        "user_id": session.user_id,
        "night": session.night,
        "bedtime": session.bedtime,
        "wake_time": session.wake_time,
        "duration_minutes": session.duration_minutes,
        "efficiency": session.efficiency,
        "quality": session.quality,
        "stages": json.loads(session.stages_json or "{}"),
        "source": session.source,
        "external_id": session.external_id,
        "note": session.note,
    }


def _checkin_out(checkin: Checkin) -> dict:
    return {
        "id": checkin.id,
        "user_id": checkin.user_id,
        "day": checkin.day,
        "energy": checkin.energy,
        "mood": checkin.mood,
        "soreness": checkin.soreness,
        "stress": checkin.stress,
        "note": checkin.note,
        "updated_at": checkin.updated_at,
    }


def _food_out(entry: FoodEntry) -> dict:
    return {
        "id": entry.id,
        "user_id": entry.user_id,
        "day": entry.day,
        "meal": entry.meal,
        "name": entry.name,
        "brand": entry.brand,
        "calories": entry.calories,
        "protein_g": entry.protein_g,
        "carbs_g": entry.carbs_g,
        "fat_g": entry.fat_g,
        "fiber_g": entry.fiber_g,
        "sugar_g": entry.sugar_g,
        "sodium_mg": entry.sodium_mg,
        "servings": entry.servings,
        "serving_grams": entry.serving_grams,
        "barcode": entry.barcode,
        "recipe_path": entry.recipe_path,
        "source": entry.source,
        "external_id": entry.external_id,
        "category": entry.category,
        "created_at": entry.created_at,
        "density": scoring.food_density(
            entry.calories / entry.serving_grams * 100.0
            if entry.serving_grams and entry.serving_grams > 0
            else None
        ),
    }


# --- request models --------------------------------------------------------


class ProfileUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=120)
    birth_year: int | None = None
    height_cm: float | None = None
    sex: str | None = None
    activity_level: str | None = None
    goal: str | None = None
    units: str | None = None
    kid_mode: bool | None = None
    sleep_need_minutes: int | None = None
    water_goal_ml: int | None = None
    weekly_active_minutes: int | None = None
    # Partial: only the switches being changed (``preferences.SWITCHES``).
    metrics: dict[str, StrictBool] | None = None
    # The dashboard card order, sizes and hidden flags (``preferences.DASHBOARD_CARDS``).
    dashboard: list[dict[str, Any]] | None = None

    @field_validator("birth_year")
    @classmethod
    def _birth_year(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if not (1900 <= value <= date.today().year):
            raise ValueError("birth_year must be between 1900 and this year")
        return value

    @field_validator("height_cm")
    @classmethod
    def _height(cls, value: float | None) -> float | None:
        if value is None:
            return None
        if not (50 <= value <= 250):
            raise ValueError("height_cm must be between 50 and 250")
        return value

    @field_validator("sex")
    @classmethod
    def _sex(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in ("female", "male", "unspecified"):
            raise ValueError("sex must be female, male or unspecified")
        return value

    @field_validator("activity_level")
    @classmethod
    def _activity(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in scoring.ACTIVITY_FACTORS:
            raise ValueError(f"activity_level must be one of {', '.join(scoring.ACTIVITY_FACTORS)}")
        return value

    @field_validator("goal")
    @classmethod
    def _goal(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in ("lose", "maintain", "gain", "balance"):
            raise ValueError("goal must be lose, maintain, gain or balance")
        return value

    @field_validator("units")
    @classmethod
    def _units(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in ("imperial", "metric"):
            raise ValueError("units must be imperial or metric")
        return value

    @field_validator("sleep_need_minutes")
    @classmethod
    def _sleep_need(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if not (240 <= value <= 840):
            raise ValueError("sleep_need_minutes must be between 240 and 840")
        return value

    @field_validator("water_goal_ml")
    @classmethod
    def _water_goal(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if not (250 <= value <= 10000):
            raise ValueError("water_goal_ml must be between 250 and 10000")
        return value

    @field_validator("weekly_active_minutes")
    @classmethod
    def _weekly_active(cls, value: int | None) -> int | None:
        if value is None:
            return None
        if not (0 <= value <= 2000):
            raise ValueError("weekly_active_minutes must be between 0 and 2000")
        return value


class MetricIn(BaseModel):
    metric: str
    value: float
    unit: str
    recorded_at: str | None = None
    source: str = "manual"
    external_id: str | None = Field(default=None, max_length=128)
    metadata: dict = Field(default_factory=dict)


class MetricsBatch(BaseModel):
    samples: list[MetricIn] = Field(min_length=1, max_length=500)


class SleepIn(BaseModel):
    night: str
    bedtime: str | None = None
    wake_time: str | None = None
    duration_minutes: int | None = None
    efficiency: float | None = None
    quality: int | None = None
    stages: dict = Field(default_factory=dict)
    source: str = "manual"
    external_id: str | None = Field(default=None, max_length=128)
    note: str = Field(default="", max_length=2000)


class CheckinIn(BaseModel):
    energy: int | None = Field(default=None, ge=1, le=5)
    mood: int | None = Field(default=None, ge=1, le=5)
    soreness: int | None = Field(default=None, ge=1, le=5)
    stress: int | None = Field(default=None, ge=1, le=5)
    note: str = Field(default="", max_length=2000)


class FoodIn(BaseModel):
    day: str
    meal: str = "snack"
    name: str = Field(min_length=1, max_length=200)
    brand: str = Field(default="", max_length=120)
    calories: float = 0
    protein_g: float = 0
    carbs_g: float = 0
    fat_g: float = 0
    fiber_g: float | None = None
    sugar_g: float | None = None
    sodium_mg: float | None = None
    servings: float = 1
    serving_grams: float | None = None
    barcode: str | None = Field(default=None, max_length=40)
    recipe_path: str | None = Field(default=None, max_length=500)
    source: str = "manual"
    external_id: str | None = Field(default=None, max_length=128)
    # The USDA seed key a search hit carries (``foundation:1111``). Used only to
    # resolve the food's category server-side; it is never stored.
    seed_key: str | None = Field(default=None, max_length=128)

    @field_validator("meal")
    @classmethod
    def _meal(cls, value: str) -> str:
        if value not in MEALS:
            raise ValueError(f"meal must be one of {', '.join(MEALS)}")
        return value

    @field_validator("servings")
    @classmethod
    def _servings(cls, value: float) -> float:
        if not (0 < value <= 100):
            raise ValueError("servings must be greater than 0 and at most 100")
        return value


class RecipeEstimateIn(BaseModel):
    """The ingredient lines a recipe estimate is built from."""

    ingredients: list[str] = Field(default_factory=list, max_length=recipe_estimate.MAX_INGREDIENTS)


class ShareIn(BaseModel):
    viewer: str = Field(min_length=1, max_length=80)
    scope: str
    enabled: bool = True

    @field_validator("scope")
    @classmethod
    def _scope(cls, value: str) -> str:
        if value not in ("sleep", "nutrition", "cycle", "digital", "fasting"):
            raise ValueError("scope must be sleep, nutrition, cycle or digital")
        return value


class ClinicianConsentIn(BaseModel):
    """The export switches the member moves themselves.

    ``consented`` is the gate for the whole summary; ``include_cycle`` is a
    second switch the service only honours for an adult (see
    ``clinician.can_include_cycle``), so a child's cycle data can never end up
    on a printed page even by a wrong tap.
    """

    consented: bool
    include_cycle: bool = False


class CycleSettingsUpdate(BaseModel):
    enabled: bool | None = None
    average_cycle_length: int | None = Field(default=None, ge=15, le=90)
    average_period_length: int | None = Field(default=None, ge=1, le=20)
    guardian_username: str | None = Field(default=None, max_length=80)
    show_fertile_window: bool | None = None


class CyclePeriodIn(BaseModel):
    start_day: str
    end_day: str | None = None
    flow: str = "medium"
    note: str = Field(default="", max_length=2000)
    source: str = "manual"
    external_id: str | None = Field(default=None, max_length=128)

    @field_validator("flow")
    @classmethod
    def _flow(cls, value: str) -> str:
        if value not in CYCLE_FLOWS:
            raise ValueError(f"flow must be one of {', '.join(CYCLE_FLOWS)}")
        return value


class CycleLogIn(BaseModel):
    symptoms: list[str] = Field(default_factory=list, max_length=40)
    mood: int | None = Field(default=None, ge=1, le=5)
    energy: int | None = Field(default=None, ge=1, le=5)
    bbt_c: float | None = Field(default=None, ge=34, le=42)
    ovulation_test: str | None = None
    note: str = Field(default="", max_length=2000)

    @field_validator("symptoms")
    @classmethod
    def _symptoms(cls, values: list[str]) -> list[str]:
        unknown = sorted(set(values) - set(CYCLE_SYMPTOMS))
        if unknown:
            raise ValueError(
                f"unknown symptoms: {', '.join(unknown)}; valid symptoms: {', '.join(CYCLE_SYMPTOMS)}"
            )
        return list(dict.fromkeys(values))

    @field_validator("ovulation_test")
    @classmethod
    def _ovulation_test(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if value not in OVULATION_TESTS:
            raise ValueError(f"ovulation_test must be one of {', '.join(OVULATION_TESTS)}")
        return value


# --- profile ---------------------------------------------------------------


def _is_minor(profile: HealthProfile | None) -> bool:
    """Kid mode, or a known birth year under 18."""
    if profile is None:
        return False
    age = _age_years(profile)
    return bool(profile.kid_mode) or (age is not None and age < 18)


def _stored_metrics(session: Session, user: str) -> dict:
    row = session.get(HealthPreferences, user)
    if row is None:
        return {}
    try:
        stored = json.loads(row.metrics_json or "{}")
    except (TypeError, ValueError):
        return {}
    return stored if isinstance(stored, dict) else {}


def _stored_dashboard(session: Session, user: str) -> list:
    row = session.get(HealthPreferences, user)
    if row is None:
        return []
    try:
        stored = json.loads(row.dashboard_json or "[]")
    except (TypeError, ValueError):
        return []
    return stored if isinstance(stored, list) else []


def _metrics_on(session: Session, user: str, profile: HealthProfile | None) -> dict[str, bool]:
    return preferences.resolve(_stored_metrics(session, user), minor=_is_minor(profile))


def _profile_out(session: Session, profile: HealthProfile | None, user: str, *, family_minor: bool = False) -> dict:
    minor = family_minor or _is_minor(profile)
    # A minor cannot switch kid mode off: by family role, or by a birth year under 18.
    age = _age_years(profile)
    kid_mode_locked = family_minor or (age is not None and age < 18)
    switches = {
        "metrics": preferences.resolve(_stored_metrics(session, user), minor=minor),
        "metric_catalog": preferences.catalog(minor=minor),
        "dashboard": preferences.resolve_dashboard(_stored_dashboard(session, user)),
        "dashboard_catalog": preferences.dashboard_catalog(),
    }
    if profile is None:
        return {
            "user_id": user,
            "exists": False,
            "display_name": "",
            "birth_year": None,
            "height_cm": None,
            "sex": None,
            "activity_level": "moderate",
            "goal": "maintain",
            "units": "imperial",
            "kid_mode": family_minor,
            "kid_mode_locked": kid_mode_locked,
            "sleep_need_minutes": None,
            "water_goal_ml": None,
            "weekly_active_minutes": None,
            **switches,
        }
    data = profile.model_dump()
    data["exists"] = True
    data["kid_mode_locked"] = kid_mode_locked
    return {**data, **switches}


@app.get("/profile")
def get_profile(request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    return _profile_out(session, session.get(HealthProfile, user), user, family_minor=_family_minor(request))


@app.put("/profile")
def put_profile(body: ProfileUpdate, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    profile = session.get(HealthProfile, user)
    if profile is None:
        profile = HealthProfile(user_id=user)
        session.add(profile)
    changes = body.model_dump(exclude_unset=True)
    metric_changes = changes.pop("metrics", None)
    dashboard_changes = changes.pop("dashboard", None)
    clean_dashboard = None
    if dashboard_changes is not None:
        try:
            clean_dashboard = preferences.validate_dashboard(dashboard_changes)
        except ValueError as exc:
            session.rollback()
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    for key, value in changes.items():
        setattr(profile, key, value)
    age = _age_years(profile)
    if _family_minor(request) or (age is not None and age < 18):
        profile.kid_mode = True
    profile.updated_at = utcnow()
    if metric_changes or clean_dashboard is not None:
        row = session.get(HealthPreferences, user)
        if row is None:
            row = HealthPreferences(user_id=user)
            session.add(row)
        if metric_changes:
            try:
                clean = preferences.validate(metric_changes, minor=_is_minor(profile))
            except ValueError as exc:
                session.rollback()
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            row.metrics_json = json.dumps({**_stored_metrics(session, user), **clean})
        if clean_dashboard is not None:
            row.dashboard_json = json.dumps(clean_dashboard)
        row.updated_at = utcnow()
    session.commit()
    session.refresh(profile)
    return _profile_out(session, profile, user, family_minor=_family_minor(request))


# --- coaching rules (hydration / sleep / movement nudges) -------------------


def _coaching_catalog() -> list[dict]:
    """The nudge kinds a person can switch on, with their words."""
    return [
        {"kind": kind, "title": words["title"], "body": words["body"]}
        for kind, words in coaching.KINDS.items()
    ]


@app.get("/coaching/rules")
def get_coaching_rules(request: Request, session: Session = Depends(get_session)):
    """The person's own coaching rules and the catalog of kinds."""
    user = _user(request)
    rows = session.exec(
        select(CoachingRule).where(CoachingRule.user_id == user).order_by(CoachingRule.kind.asc())
    ).all()
    return {"rules": [coaching._rule_row(row) for row in rows], "catalog": _coaching_catalog()}


@app.put("/coaching/rules")
async def put_coaching_rules(request: Request, session: Session = Depends(get_session)):
    """Replace the person's rule set: upsert each rule, drop the kinds gone.

    One rule per kind; validation says why a rule is refused in plain words.
    """
    user = _user(request)
    try:
        body = await request.json()
        clean = coaching.validate_rules((body or {}).get("rules"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    existing = {
        row.kind: row
        for row in session.exec(select(CoachingRule).where(CoachingRule.user_id == user)).all()
    }
    for rule in clean:
        row = existing.get(rule["kind"])
        if row is None:
            row = CoachingRule(user_id=user, kind=rule["kind"])
            session.add(row)
        for field, value in rule.items():
            if field != "kind":
                setattr(row, field, value)
        row.updated_at = utcnow()
        existing.pop(rule["kind"], None)
    for gone in existing.values():
        session.delete(gone)
    session.commit()
    return get_coaching_rules(request, session)


@app.post("/coaching/tick")
async def coaching_tick():
    """One pass of the coach; the automation bus's recurring timer calls this.

    No user context: the tick reads every person's rules from the store and
    sends each nudge to the person themselves. Report goes into the bus run
    history for the tick timer.
    """
    return await coaching.tick_once(_db, _household_tz)


# --- cycle tracking --------------------------------------------------------


def _age_years(profile: HealthProfile | None) -> int | None:
    if profile is None or not profile.birth_year:
        return None
    return date.today().year - profile.birth_year


def _cycle_age_band(profile: HealthProfile | None) -> str | None:
    age = _age_years(profile)
    if age is None:
        return None
    if age < 11:
        return "under_11"
    if age <= 15:
        return "teen_11_15"
    if age <= 17:
        return "teen_11_17"
    return "adult"


def _cycle_applicable(profile: HealthProfile | None) -> bool:
    """Cycle controls are shown only for a female profile age 11 or older.

    Male, unspecified, under-11, and missing-birth-year profiles all get
    ``applicable: false``. Existing data is never deleted just because the
    profile changed; it is simply not surfaced.
    """
    if profile is None or profile.sex != "female":
        return False
    if profile.birth_year is None:
        return False
    return (date.today().year - profile.birth_year) >= 11


def _cycle_hidden_reason(profile: HealthProfile | None) -> str:
    """Why the cycle panel is absent, in language the person can act on."""
    if profile is not None and profile.sex == "male":
        return "Cycle tracking is not shown for a male profile."
    if profile is None or profile.sex != "female":
        return "Choose Female in your profile to use cycle tracking."
    if profile.birth_year is None:
        return "Add your birth year in your profile to use cycle tracking."
    return "Cycle tracking is available for ages 11 and older."


def _cycle_is_minor(profile: HealthProfile | None) -> bool:
    """Minor check for cycle sharing.

    A known birth year decides it. When the birth year is missing, ``kid_mode``
    is the signal: the family app marks children and teens there, so a person
    who is not in kid mode is treated as an adult and may choose who sees the
    phase summary (a wife sharing with her husband, for example). If neither
    signal exists, the person stays guardian-only.
    """
    age = _age_years(profile)
    if age is not None:
        return age < 18
    return bool(profile.kid_mode) if profile is not None else True


def _cycle_settings(session: Session, user: str) -> CycleSettings | None:
    return session.get(CycleSettings, user)


def _cycle_period_out(row: CyclePeriod) -> dict:
    return {
        "id": row.id,
        "start_day": row.start_day,
        "end_day": row.end_day,
        "flow": row.flow,
        "note": row.note,
        "source": row.source,
        "external_id": row.external_id,
        "created_at": row.created_at,
    }


def _cycle_log_out(row: CycleLog) -> dict:
    try:
        symptoms = json.loads(row.symptoms_json or "[]")
    except (TypeError, ValueError):
        symptoms = []
    return {
        "id": row.id,
        "day": row.day,
        "symptoms": symptoms if isinstance(symptoms, list) else [],
        "mood": row.mood,
        "energy": row.energy,
        "bbt_c": row.bbt_c,
        "ovulation_test": row.ovulation_test,
        "note": row.note,
        "updated_at": row.updated_at,
    }


def _cycle_periods(session: Session, user: str) -> list[CyclePeriod]:
    return list(
        session.exec(
            select(CyclePeriod)
            .where(CyclePeriod.user_id == user)
            .order_by(CyclePeriod.start_day.desc())
        ).all()
    )


def _cycle_summary(
    session: Session,
    user: str,
    day: str,
    settings: CycleSettings | None = None,
) -> dict | None:
    """Owner-only phase estimate. ``None`` when tracking is off or not applicable."""
    profile = session.get(HealthProfile, user)
    if not _cycle_applicable(profile):
        return None
    settings = settings if settings is not None else _cycle_settings(session, user)
    if settings is None or not settings.enabled:
        return None
    rows = _cycle_periods(session, user)
    periods = [
        cycle.Period(date.fromisoformat(row.start_day), date.fromisoformat(row.end_day) if row.end_day else None)
        for row in rows
    ]
    return cycle.summarize(
        periods,
        date.fromisoformat(day),
        average_cycle_length=settings.average_cycle_length,
        average_period_length=settings.average_period_length,
    )


def _drop_cycle_shares(session: Session, user: str, *, keep: str | None = None) -> None:
    rows = session.exec(
        select(HealthShare).where(HealthShare.owner == user, HealthShare.scope == "cycle")
    ).all()
    for row in rows:
        if keep is None or row.viewer != keep:
            session.delete(row)


@app.get("/cycle")
def get_cycle(
    request: Request,
    day: str | None = None,
    session: Session = Depends(get_session),
):
    """The cycle panel in one call: settings, current estimate, recent logs.

    A non-female profile gets ``applicable: false`` and no cycle data at all.
    The route still exists so the UI can make a clean decision without a 404.
    """
    user = _user(request)
    day = _day(day or date.today().isoformat())
    profile = session.get(HealthProfile, user)
    if not _cycle_applicable(profile):
        return {
            "applicable": False,
            "enabled": False,
            "is_minor": False,
            "age_band": _cycle_age_band(profile),
            "average_cycle_length": None,
            "average_period_length": None,
            "guardian_username": None,
            "summary": None,
            "periods": [],
            "logs": [],
            "reason": _cycle_hidden_reason(profile),
        }
    settings = _cycle_settings(session, user)
    enabled = bool(settings and settings.enabled)
    periods = _cycle_periods(session, user) if enabled else []
    logs = (
        session.exec(
            select(CycleLog)
            .where(CycleLog.user_id == user)
            .order_by(CycleLog.day.desc())
            .limit(120)
        ).all()
        if enabled
        else []
    )
    summary = _cycle_summary(session, user, day, settings)
    age_band = _cycle_age_band(profile)
    is_minor = _cycle_is_minor(profile)
    show_fertile_window = bool(settings and settings.show_fertile_window and not is_minor)
    if summary and not show_fertile_window:
        summary = dict(summary)
        summary["estimated_ovulation_day"] = None
        if summary.get("phase") == "ovulation":
            summary["phase"] = "follicular"
            summary["phase_label"] = cycle.PHASE_LABELS["follicular"]
            summary["detail"] = str(summary.get("detail", "")).replace("Estimated ovulation", "Follicular")
    phase = (summary or {}).get("phase") or "unknown"
    return {
        "applicable": True,
        "enabled": enabled,
        "is_minor": is_minor,
        "age_band": age_band,
        "age_known": _age_years(profile) is not None,
        "average_cycle_length": settings.average_cycle_length if settings else None,
        "average_period_length": settings.average_period_length if settings else None,
        "guardian_username": settings.guardian_username if settings else None,
        "show_fertile_window": show_fertile_window,
        "summary": summary,
        "guidance": cycle.phase_guidance(phase, age_band=age_band),
        "periods": [_cycle_period_out(row) for row in periods],
        "logs": [_cycle_log_out(row) for row in logs],
    }


@app.put("/cycle/settings")
def put_cycle_settings(
    body: CycleSettingsUpdate,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _user(request)
    profile = session.get(HealthProfile, user)
    changes = body.model_dump(exclude_unset=True)
    enabling = changes.get("enabled") is True

    if enabling and not _cycle_applicable(profile):
        raise HTTPException(
            status_code=422,
            detail=_cycle_hidden_reason(profile),
        )

    if "guardian_username" in changes:
        guardian = (changes["guardian_username"] or "").strip().lower() or None
        if guardian:
            if not USERNAME_RE.match(guardian):
                raise HTTPException(status_code=422, detail="guardian_username is not a valid username")
            if guardian == user:
                raise HTTPException(status_code=422, detail="You cannot be your own guardian")
        changes["guardian_username"] = guardian

    if changes.get("show_fertile_window") is True and _cycle_is_minor(profile):
        raise HTTPException(
            status_code=422,
            detail="Fertile window features are not available for minors.",
        )

    settings = _cycle_settings(session, user)
    if settings is None:
        settings = CycleSettings(user_id=user)
        session.add(settings)
    for key, value in changes.items():
        setattr(settings, key, value)
    settings.updated_at = utcnow()

    if changes.get("enabled") is False:
        _drop_cycle_shares(session, user)
    if "guardian_username" in changes:
        _drop_cycle_shares(session, user, keep=settings.guardian_username)

    session.commit()
    session.refresh(settings)
    return get_cycle(request, session=session)


@app.post("/cycle/periods")
def add_cycle_period(
    body: CyclePeriodIn,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _user(request)
    profile = session.get(HealthProfile, user)
    # Recording is unconditional: a period is stored even when the person has
    # not switched the panel on, so a child's data is never lost to an opt-in
    # that was never tapped. ``CycleSettings.enabled`` only governs display and
    # sharing, not whether the row is kept.
    if not _cycle_applicable(profile):
        raise HTTPException(status_code=422, detail=_cycle_hidden_reason(profile))

    start = _day(body.start_day, field="start_day")
    today = date.today().isoformat()
    if start > today:
        raise HTTPException(status_code=422, detail="start_day cannot be in the future")
    end = _day(body.end_day, field="end_day") if body.end_day else None
    if end:
        if end < start:
            raise HTTPException(status_code=422, detail="end_day must be on or after start_day")
        if end > today:
            raise HTTPException(status_code=422, detail="end_day cannot be in the future")
        if (date.fromisoformat(end) - date.fromisoformat(start)).days > 60:
            raise HTTPException(status_code=422, detail="A logged period cannot be longer than 60 days")
    source = _source(body.source)

    row = session.exec(
        select(CyclePeriod).where(CyclePeriod.user_id == user, CyclePeriod.start_day == start)
    ).first()
    if row is None:
        row = CyclePeriod(user_id=user, start_day=start)
        session.add(row)
    row.end_day = end
    row.flow = body.flow
    row.note = body.note
    row.source = source
    row.external_id = body.external_id
    session.commit()
    session.refresh(row)
    return {"period": _cycle_period_out(row), "summary": _cycle_summary(session, user, today)}


@app.get("/cycle/periods")
def list_cycle_periods(
    request: Request,
    days: int = Query(default=365, ge=1, le=3650),
    session: Session = Depends(get_session),
):
    user = _user(request)
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = session.exec(
        select(CyclePeriod)
        .where(CyclePeriod.user_id == user, CyclePeriod.start_day >= since)
        .order_by(CyclePeriod.start_day.desc())
    ).all()
    return {"periods": [_cycle_period_out(row) for row in rows]}


@app.delete("/cycle/periods/{period_id}")
def delete_cycle_period(
    period_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _user(request)
    row = session.get(CyclePeriod, period_id)
    if row is None or row.user_id != user:
        raise HTTPException(status_code=404, detail="Period not found")
    session.delete(row)
    session.commit()
    return {"deleted": period_id}


@app.get("/cycle/logs")
def list_cycle_logs(
    request: Request,
    days: int = Query(default=90, ge=1, le=3650),
    session: Session = Depends(get_session),
):
    user = _user(request)
    since = (date.today() - timedelta(days=days)).isoformat()
    rows = session.exec(
        select(CycleLog)
        .where(CycleLog.user_id == user, CycleLog.day >= since)
        .order_by(CycleLog.day.desc())
    ).all()
    return {"logs": [_cycle_log_out(row) for row in rows]}


@app.get("/cycle/logs/{day}")
def get_cycle_log(
    day: str,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _user(request)
    day = _day(day)
    row = session.exec(
        select(CycleLog).where(CycleLog.user_id == user, CycleLog.day == day)
    ).first()
    return {"day": day, "log": _cycle_log_out(row) if row else None}


@app.put("/cycle/logs/{day}")
def put_cycle_log(
    day: str,
    body: CycleLogIn,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _user(request)
    day = _day(day)
    if day > date.today().isoformat():
        raise HTTPException(status_code=422, detail="You cannot log symptoms for a future day")
    profile = session.get(HealthProfile, user)
    # Recording is unconditional: a symptom log is stored even when the panel
    # is off, matching period rows. ``CycleSettings.enabled`` only governs
    # display and sharing, never whether the row is kept.
    if not _cycle_applicable(profile):
        raise HTTPException(status_code=422, detail=_cycle_hidden_reason(profile))

    row = session.exec(
        select(CycleLog).where(CycleLog.user_id == user, CycleLog.day == day)
    ).first()
    if row is None:
        row = CycleLog(user_id=user, day=day)
        session.add(row)
    row.symptoms_json = json.dumps(body.symptoms)
    row.mood = body.mood
    row.energy = body.energy
    row.bbt_c = body.bbt_c
    row.ovulation_test = body.ovulation_test
    row.note = body.note
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    return {"log": _cycle_log_out(row)}


@app.delete("/cycle/logs/{day}")
def delete_cycle_log(
    day: str,
    request: Request,
    session: Session = Depends(get_session),
):
    user = _user(request)
    day = _day(day)
    row = session.exec(
        select(CycleLog).where(CycleLog.user_id == user, CycleLog.day == day)
    ).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Log not found")
    session.delete(row)
    session.commit()
    return {"deleted": day}


@app.get("/metrics/catalog")
def metric_catalog():
    return {
        "metrics": [
            {
                "key": metric,
                "unit": unit,
                "min": scoring.METRIC_BOUNDS.get(metric, (None, None))[0],
                "max": scoring.METRIC_BOUNDS.get(metric, (None, None))[1],
                "units": sorted(scoring.UNIT_ALIASES.get(metric, {})),
            }
            for metric, unit in scoring.METRIC_UNITS.items()
        ]
    }


@app.post("/metrics")
def add_metrics(body: MetricsBatch, request: Request, session: Session = Depends(get_session)):
    """Accept a batch of readings from any source.

    This is the open door for future devices: Health Connect, a watch export,
    a scale or a script all post the same shape. Repeated ``external_id``s are
    counted as duplicates instead of inflating history.
    """
    user = _user(request)
    accepted: list[dict] = []
    duplicates = 0

    for sample in body.samples:
        metric = _metric(sample.metric)
        try:
            value, unit = scoring.convert_unit(metric, _finite(sample.value, "value", -1e9), sample.unit)
            scoring.validate_metric_value(metric, value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        source = _source(sample.source)
        recorded_at = _instant(sample.recorded_at)
        if sample.external_id:
            existing = session.exec(
                select(MetricSample).where(
                    MetricSample.user_id == user,
                    MetricSample.source == source,
                    MetricSample.external_id == sample.external_id,
                )
            ).first()
            if existing is not None:
                duplicates += 1
                continue
        row = MetricSample(
            user_id=user,
            metric=metric,
            value=value,
            unit=unit,
            recorded_at=recorded_at,
            source=source,
            external_id=sample.external_id,
            metadata_json=json.dumps(sample.metadata or {}),
        )
        session.add(row)
        accepted.append(row)

    session.commit()
    for row in accepted:
        session.refresh(row)
    return {
        "accepted": len(accepted),
        "duplicates": duplicates,
        "samples": [_sample_out(row) for row in accepted],
    }


# A year of a metric with several readings a day is thousands of rows, and a
# food log asked for without a day or a window has no filter at all: both reads
# are capped so one query cannot return a person's whole history.
MAX_METRIC_SAMPLES = 1000
MAX_FOOD_ENTRIES = 1000


@app.get("/metrics/{metric}")
def get_metrics(
    metric: str,
    request: Request,
    days: int = Query(30, ge=1, le=365),
    limit: int = Query(MAX_METRIC_SAMPLES, ge=1, le=5000),
    session: Session = Depends(get_session),
):
    user = _user(request)
    metric = _metric(metric)
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    rows = _metric_rows_between(session, user, metric, since, date.today().isoformat())
    # Newest first, and capped: the page draws a trend rather than a table.
    samples = [_sample_out(row) for row in reversed(rows)][:limit]
    return {
        "user_id": user,
        "metric": metric,
        "unit": scoring.METRIC_UNITS[metric],
        "days": days,
        "limit": limit,
        "truncated": len(rows) > limit,
        "samples": samples,
        "latest": samples[0] if samples else None,
    }


@app.delete("/metrics/{sample_id}")
def delete_metric(sample_id: int, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    row = session.get(MetricSample, sample_id)
    if row is None or row.user_id != user:
        raise HTTPException(status_code=404, detail="Reading not found")
    session.delete(row)
    session.commit()
    return {"deleted": sample_id}


def _latest_metric(session: Session, user: str, metric: str, on_or_before: str | None = None) -> MetricSample | None:
    query = select(MetricSample).where(MetricSample.user_id == user, MetricSample.metric == metric)
    if on_or_before:
        # Widen by two days and then compare local days: a reading taken late on
        # the local day can be stored with a +HH:MM offset that pushes its string
        # past the next midnight, so a string bound alone would drop it.
        horizon = (date.fromisoformat(on_or_before) + timedelta(days=2)).isoformat()
        query = query.where(MetricSample.recorded_at < horizon)
        for row in session.exec(query.order_by(MetricSample.recorded_at.desc()).limit(200)).all():
            if _local_day(row.recorded_at) <= on_or_before:
                return row
        return None
    return session.exec(query.order_by(MetricSample.recorded_at.desc()).limit(1)).first()


def _metric_series(session: Session, user: str, metric: str, since: str) -> list[MetricSample]:
    return _metric_rows_between(session, user, metric, since, date.today().isoformat())


# --- sleep -----------------------------------------------------------------


def _clock(value: str, night: str) -> datetime:
    """A bedtime/wake time, with a bare ``HH:MM`` anchored to the night.

    A bare evening time belongs to the previous calendar day (a 22:30 bedtime
    for a night ending on the 21st is the 20th at 22:30); a bare morning time
    belongs to the wake date.
    """
    text = value.strip()
    if re.match(r"^\d{1,2}:\d{2}(:\d{2})?$", text):
        parsed = datetime.fromisoformat(f"{night}T{text}").replace(
            tzinfo=datetime.now().astimezone().tzinfo
        )
        if parsed.hour >= 12:
            parsed -= timedelta(days=1)
        return parsed
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _sleep_times(body: SleepIn, night: str) -> tuple[str | None, str | None, int]:
    """Bedtime, wake time and duration for a night, validated; the duration
    comes from the times when it is not given."""
    duration = body.duration_minutes
    bedtime: str | None = None
    wake_time: str | None = None
    if body.bedtime:
        bedtime = _clock(body.bedtime, night).isoformat()
    if body.wake_time:
        wake_time = _clock(body.wake_time, night).isoformat()
    if duration is None and bedtime and wake_time:
        bed = datetime.fromisoformat(bedtime)
        wake = datetime.fromisoformat(wake_time)
        if wake <= bed:
            wake += timedelta(days=1)
        duration = round((wake - bed).total_seconds() / 60.0)
    if duration is None:
        raise HTTPException(status_code=422, detail="Provide duration_minutes, or both bedtime and wake_time")
    if not (0 < duration <= 1440):
        raise HTTPException(status_code=422, detail="duration_minutes must be between 1 and 1440")
    if body.efficiency is not None and not (0 <= body.efficiency <= 100):
        raise HTTPException(status_code=422, detail="efficiency must be between 0 and 100")
    if body.quality is not None and not (1 <= body.quality <= 5):
        raise HTTPException(status_code=422, detail="quality must be between 1 and 5")
    return bedtime, wake_time, duration


@app.post("/sleep")
def add_sleep(body: SleepIn, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    night = _day(body.night, field="night")
    bedtime, wake_time, duration = _sleep_times(body, night)
    source = _source(body.source)

    if body.external_id:
        existing = session.exec(
            select(SleepSession).where(
                SleepSession.user_id == user,
                SleepSession.source == source,
                SleepSession.external_id == body.external_id,
            )
        ).first()
        if existing is not None:
            return {**_sleep_out(existing), "duplicate": True}
    else:
        existing = None
        if source == "manual":
            # One hand-logged night, one row. A second log for the same night
            # used to add another row, so the night appeared twice in the list
            # and the score depended on which of the two was read.
            existing = session.exec(
                select(SleepSession).where(
                    SleepSession.user_id == user,
                    SleepSession.night == night,
                    SleepSession.source == source,
                )
            ).first()

    row = existing or SleepSession(user_id=user)
    row.night = night
    row.bedtime = _instant(bedtime, field="bedtime") if bedtime else None
    row.wake_time = _instant(wake_time, field="wake_time") if wake_time else None
    row.duration_minutes = duration
    row.efficiency = body.efficiency
    row.quality = body.quality
    row.stages_json = json.dumps(body.stages or {})
    row.source = source
    row.external_id = body.external_id
    row.note = body.note
    session.add(row)
    session.commit()
    session.refresh(row)
    return {**_sleep_out(row), "duplicate": False}


@app.put("/sleep/{sleep_id}")
def update_sleep(sleep_id: int, body: SleepIn, request: Request, session: Session = Depends(get_session)):
    """Correct a saved night in place (an estimate a person fixed becomes theirs)."""
    user = _user(request)
    row = session.get(SleepSession, sleep_id)
    if row is None or row.user_id != user:
        raise HTTPException(status_code=404, detail="Sleep session not found")
    night = _day(body.night, field="night")
    bedtime, wake_time, duration = _sleep_times(body, night)
    row.night = night
    row.bedtime = _instant(bedtime, field="bedtime") if bedtime else None
    row.wake_time = _instant(wake_time, field="wake_time") if wake_time else None
    row.duration_minutes = duration
    row.efficiency = body.efficiency
    row.quality = body.quality
    row.source = _source(body.source)
    row.note = body.note
    session.add(row)
    session.commit()
    session.refresh(row)
    return _sleep_out(row)


@app.get("/sleep")
def get_sleep(
    request: Request,
    days: int = Query(14, ge=1, le=365),
    session: Session = Depends(get_session),
):
    user = _user(request)
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    rows = session.exec(
        select(SleepSession)
        .where(SleepSession.user_id == user, SleepSession.night >= since)
        .order_by(SleepSession.night.desc())
    ).all()
    return {"user_id": user, "sessions": [_sleep_out(row) for row in rows]}


@app.delete("/sleep/{sleep_id}")
def delete_sleep(sleep_id: int, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    row = session.get(SleepSession, sleep_id)
    if row is None or row.user_id != user:
        raise HTTPException(status_code=404, detail="Sleep session not found")
    session.delete(row)
    session.commit()
    return {"deleted": sleep_id}


# Saved from the device-use estimate: below a hand log, which is below a
# wearable or other imported reading.
USAGE_ESTIMATE_SOURCE = "usage_estimate"


def _sleep_rank(row: SleepSession) -> int:
    if row.source == USAGE_ESTIMATE_SOURCE:
        return 0
    return 1 if row.source == "manual" else 2


def _best_night(rows: list[SleepSession]) -> SleepSession | None:
    """From one night's rows (newest first): a device session wins over a hand
    log, a hand log over a device-use estimate, and the newest wins a tie."""
    best: SleepSession | None = None
    for row in rows:
        if best is None or _sleep_rank(row) > _sleep_rank(best):
            best = row
    return best


def _sleep_for_night(session: Session, user: str, day: str) -> SleepSession | None:
    """The night that ended on ``day`` (see ``_best_night``)."""
    rows = session.exec(
        select(SleepSession)
        .where(SleepSession.user_id == user, SleepSession.night == day)
        .order_by(SleepSession.created_at.desc())
    ).all()
    return _best_night(list(rows))


# --- check-ins -------------------------------------------------------------


@app.get("/checkins")
def list_checkins(
    request: Request,
    days: int = Query(14, ge=1, le=365),
    session: Session = Depends(get_session),
):
    user = _user(request)
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    rows = session.exec(
        select(Checkin)
        .where(Checkin.user_id == user, Checkin.day >= since)
        .order_by(Checkin.day.desc())
    ).all()
    return {"user_id": user, "checkins": [_checkin_out(row) for row in rows]}


@app.get("/checkins/{day}")
def get_checkin(day: str, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    day = _day(day)
    row = session.exec(
        select(Checkin).where(Checkin.user_id == user, Checkin.day == day)
    ).first()
    return {"checkin": _checkin_out(row) if row else None}


@app.put("/checkins/{day}")
def put_checkin(day: str, body: CheckinIn, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    day = _day(day)
    if all(value is None for value in (body.energy, body.mood, body.soreness, body.stress)) and not body.note:
        raise HTTPException(status_code=422, detail="Give at least one check-in answer")
    row = session.exec(
        select(Checkin).where(Checkin.user_id == user, Checkin.day == day)
    ).first()
    if row is None:
        row = Checkin(user_id=user, day=day)
        session.add(row)
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    return _checkin_out(row)


# --- nutrition -------------------------------------------------------------


@app.post("/food")
def add_food(body: FoodIn, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    day = _day(body.day)
    if body.calories < 0 or body.protein_g < 0 or body.carbs_g < 0 or body.fat_g < 0:
        raise HTTPException(status_code=422, detail="Nutrition values cannot be negative")
    source = _source(body.source)
    # The veg challenge counts seed foods by their USDA category. Resolve it
    # from the seed record the client picked -- never from a category string
    # the client sends, which any caller could claim for any food.
    # A food logged by voice has its own source but the same seed key.
    category = _seed().category(body.seed_key) if body.seed_key else None
    if body.external_id:
        existing = session.exec(
            select(FoodEntry).where(
                FoodEntry.user_id == user,
                FoodEntry.source == source,
                FoodEntry.external_id == body.external_id,
            )
        ).first()
        if existing is not None:
            return {**_food_out(existing), "duplicate": True}
    row = FoodEntry(
        user_id=user,
        day=day,
        meal=body.meal,
        name=body.name.strip(),
        brand=body.brand.strip(),
        calories=max(0.0, body.calories),
        protein_g=max(0.0, body.protein_g),
        carbs_g=max(0.0, body.carbs_g),
        fat_g=max(0.0, body.fat_g),
        fiber_g=body.fiber_g,
        sugar_g=body.sugar_g,
        sodium_mg=body.sodium_mg,
        servings=body.servings,
        serving_grams=body.serving_grams,
        barcode=body.barcode,
        recipe_path=body.recipe_path,
        source=source,
        external_id=body.external_id,
        category=category,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return {**_food_out(row), "duplicate": False}


@app.get("/food")
def list_food(
    request: Request,
    day: str | None = None,
    days: int = Query(0, ge=0, le=365),
    limit: int = Query(MAX_FOOD_ENTRIES, ge=1, le=5000),
    session: Session = Depends(get_session),
):
    """Logged food, newest first.

    Without ``day`` or ``days`` this used to return every entry the person had
    ever logged; the read is capped now, and says so rather than dropping rows
    without a word.
    """
    user = _user(request)
    query = select(FoodEntry).where(FoodEntry.user_id == user)
    if day:
        query = query.where(FoodEntry.day == _day(day))
    elif days:
        since = (date.today() - timedelta(days=days - 1)).isoformat()
        query = query.where(FoodEntry.day >= since)
    rows = session.exec(query.order_by(FoodEntry.created_at.desc())).all()
    return {
        "user_id": user,
        "entries": [_food_out(row) for row in rows[:limit]],
        "truncated": len(rows) > limit,
    }


@app.delete("/food/{entry_id}")
def delete_food(entry_id: int, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    row = session.get(FoodEntry, entry_id)
    if row is None or row.user_id != user:
        raise HTTPException(status_code=404, detail="Food entry not found")
    session.delete(row)
    session.commit()
    return {"deleted": entry_id}


def _nutrition_day(session: Session, user: str, day: str, profile: HealthProfile | None) -> dict:
    rows = session.exec(
        select(FoodEntry)
        .where(FoodEntry.user_id == user, FoodEntry.day == day)
        .order_by(FoodEntry.created_at.asc())
    ).all()
    totals = {"calories": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0, "fiber_g": 0.0}
    meals: dict[str, dict] = {meal: {"entries": [], "calories": 0.0} for meal in MEALS}
    for row in rows:
        factor = max(0.0, row.servings)
        totals["calories"] += row.calories * factor
        totals["protein_g"] += row.protein_g * factor
        totals["carbs_g"] += row.carbs_g * factor
        totals["fat_g"] += row.fat_g * factor
        totals["fiber_g"] += (row.fiber_g or 0.0) * factor
        meals.setdefault(row.meal, {"entries": [], "calories": 0.0})
        meals[row.meal]["entries"].append(_food_out(row))
        meals[row.meal]["calories"] += row.calories * factor

    weight = _latest_metric(session, user, "weight", day)
    target = scoring.calorie_target(
        birth_year=profile.birth_year if profile else None,
        height_cm=profile.height_cm if profile else None,
        weight_kg=weight.value if weight else None,
        sex=profile.sex if profile else None,
        activity_level=profile.activity_level if profile else "moderate",
        goal=profile.goal if profile else "maintain",
        kid_mode=profile.kid_mode if profile else False,
    )
    # Macro targets use the midpoint of the range when one exists.
    macro_calories = round((target.min + target.max) / 2) if target.min and target.max else None
    macros = scoring.macro_targets(macro_calories) if macro_calories else None

    return {
        "day": day,
        "entries_count": len(rows),
        "logged": len(rows) > 0,
        "totals": {key: round(value, 1) for key, value in totals.items()},
        "meals": meals,
        "target": {
            "kind": target.kind,
            "min": target.min,
            "max": target.max,
            "bmr": target.bmr,
            "tdee": target.tdee,
            "goal": target.goal,
            "note": target.note,
            "missing": target.missing,
            "deficit_allowed": target.deficit_allowed,
            "protein_g": macros.protein_g if macros else None,
            "carbs_g": macros.carbs_g if macros else None,
            "fat_g": macros.fat_g if macros else None,
        },
    }


@app.get("/nutrition/day")
def nutrition_day(
    request: Request,
    day: str | None = None,
    session: Session = Depends(get_session),
):
    user = _user(request)
    day = _day(day or date.today().isoformat())
    return {"user_id": user, **_nutrition_day(session, user, day, session.get(HealthProfile, user))}


class MealLoopCandidate(BaseModel):
    recipe: str
    calories: float | None = None
    protein_g: float | None = None
    carbs_g: float | None = None
    fat_g: float | None = None
    servings: float | None = None
    rating: float | None = None
    made: int | None = None
    recipe_path: str | None = None

    @field_validator("recipe")
    @classmethod
    def _recipe(cls, value: str) -> str:
        name = (value or "").strip()
        if not name:
            raise ValueError("recipe is required")
        return name


class MealLoopRequest(BaseModel):
    day: str | None = None
    meal: str = "dinner"
    candidates: list[MealLoopCandidate] = Field(default_factory=list)
    limit: int | None = Field(default=None, ge=1, le=meal_loop.MAX_CANDIDATES)

    @field_validator("meal")
    @classmethod
    def _meal(cls, value: str) -> str:
        meal = (value or "").strip().lower()
        if meal not in MEALS:
            raise ValueError(f"meal must be one of: {', '.join(MEALS)}")
        return meal


def _cook_nights_status(session: Session, user: str, day: str) -> dict:
    """This week's cook_nights challenge progress for one member (the loop's challenge leg)."""
    start = challenges.week_start(date.fromisoformat(day))
    row = session.exec(
        select(FamilyChallenge).where(
            FamilyChallenge.kind == "cook_nights",
            FamilyChallenge.week_start == start.isoformat(),
        )
    ).first()
    if row is None:
        return {
            "kind": "cook_nights",
            "active": False,
            "week_start": start.isoformat(),
            "week_end": (start + timedelta(days=6)).isoformat(),
        }
    member = session.exec(
        select(ChallengeMember).where(ChallengeMember.challenge_id == row.id, ChallengeMember.user_id == user)
    ).first()
    if member is None:
        return {
            "kind": "cook_nights",
            "active": True,
            "joined": False,
            "challenge_id": row.id,
            "week_start": row.week_start,
            "week_end": (start + timedelta(days=6)).isoformat(),
            "target_days": row.target_days,
        }
    days, member_goals = _challenge_member_days(session, user, start)
    result = challenges.progress(
        "cook_nights",
        days,
        water_goal_ml=member_goals["water_goal_ml"],
        sleep_need_minutes=member_goals["sleep_need_minutes"],
    )
    return {
        "kind": "cook_nights",
        "active": True,
        "joined": True,
        "challenge_id": row.id,
        "week_start": row.week_start,
        "week_end": (start + timedelta(days=6)).isoformat(),
        "target_days": row.target_days,
        **result,
        "reached": result["count"] >= row.target_days,
    }


@app.post("/nutrition/meal-loop")
def nutrition_meal_loop(body: MealLoopRequest, request: Request, session: Session = Depends(get_session)):
    """Connect recipes -> nutrition targets -> cook_nights challenge.

    Ranks recipe candidates against the member's nutrition target for the given
    meal (recipes -> targets) and reports this week's cook_nights challenge
    progress (targets/plan -> challenge). A dinner logged from a recipe
    (a food entry with recipe_path and meal=dinner) counts toward cook_nights.
    """
    user = _user(request)
    day = _day(body.day or date.today().isoformat())
    profile = session.get(HealthProfile, user)
    nutrition = _nutrition_day(session, user, day, profile)
    target = nutrition.get("target")
    candidates = [candidate.model_dump() for candidate in body.candidates]
    ranked = meal_loop.rank(candidates, target, meal=body.meal, limit=body.limit)
    cook_nights = _cook_nights_status(session, user, day)
    return {
        "user_id": user,
        "day": day,
        "meal": body.meal,
        "target": target,
        "candidates_considered": min(len(candidates), meal_loop.MAX_CANDIDATES),
        "ranked": ranked,
        "cook_nights": cook_nights,
        "loop": {
            "recipes_to_targets": "Recipes are ranked by how one serving fits this meal's share of the member's nutrition target.",
            "targets_to_challenge": "Cooking a dinner from a recipe (logged with recipe_path) counts toward the cook_nights challenge.",
        },
    }

@app.get("/nutrition/history")
def nutrition_history(
    request: Request,
    days: int = Query(30, ge=1, le=730),
    end: str | None = None,
    session: Session = Depends(get_session),
):
    """Daily calorie and macro totals for the last ``days``, oldest first.

    The detail page's month and year charts need more than the seven days the
    weekly digest returns, and asking a client to loop one request per day is
    both slower and impossible to keep consistent. Days with nothing logged are
    left out rather than sent as zeros: the chart draws its own gaps, and a zero
    would claim the person ate nothing.
    """
    user = _user(request)
    end_day = date.fromisoformat(_day(end or date.today().isoformat()))
    start_day = end_day - timedelta(days=days - 1)
    rows = session.exec(
        select(FoodEntry)
        .where(
            FoodEntry.user_id == user,
            FoodEntry.day >= start_day.isoformat(),
            FoodEntry.day <= end_day.isoformat(),
        )
        .order_by(FoodEntry.day.asc())
    ).all()
    by_day: dict[str, dict[str, float | int]] = {}
    for row in rows:
        factor = max(0.0, row.servings)
        bucket = by_day.setdefault(
            row.day,
            {
                "calories": 0.0,
                "protein_g": 0.0,
                "carbs_g": 0.0,
                "fat_g": 0.0,
                "fiber_g": 0.0,
                "entries": 0,
            },
        )
        bucket["calories"] = float(bucket["calories"]) + row.calories * factor
        bucket["protein_g"] = float(bucket["protein_g"]) + row.protein_g * factor
        bucket["carbs_g"] = float(bucket["carbs_g"]) + row.carbs_g * factor
        bucket["fat_g"] = float(bucket["fat_g"]) + row.fat_g * factor
        bucket["fiber_g"] = float(bucket["fiber_g"]) + (row.fiber_g or 0.0) * factor
        bucket["entries"] = int(bucket["entries"]) + 1
    return {
        "user_id": user,
        "start": start_day.isoformat(),
        "end": end_day.isoformat(),
        "days": [
            {
                "day": day,
                **{
                    key: round(float(value), 1) if key != "entries" else int(value)
                    for key, value in bucket.items()
                },
            }
            for day, bucket in sorted(by_day.items())
        ],
    }


def _off_product(product: dict) -> dict | None:
    """One OpenFoodFacts product -> the result shape the UI logs from.

    The v2 endpoint is deliberate: it normalizes nutrient keys per 100 g
    (``*_100g``), while the v3 payload reports ``source_per`` (not always
    100 g) and no longer carries ``serving_quantity``, which would silently
    degrade serving weights.
    """
    nutriments = product.get("nutriments") or {}
    calories = _num(nutriments.get("energy-kcal_100g"))
    if calories is None:
        energy_kj = _num(nutriments.get("energy_100g"))
        calories = energy_kj / 4.184 if energy_kj is not None else None
    name = (product.get("product_name") or "").strip()
    if not name:
        return None
    serving_grams = _num(product.get("serving_quantity"))
    sodium = _num(nutriments.get("sodium_100g"))
    return {
        "code": product.get("code") or product.get("_id"),
        "name": name,
        "brand": (product.get("brands") or "").strip(),
        "image": product.get("image_front_small_url") or product.get("image_url"),
        "serving_size": product.get("serving_size"),
        "serving_grams": serving_grams,
        "source": "openfoodfacts",
        "per_100g": {
            "calories": calories,
            "protein_g": _num(nutriments.get("proteins_100g")),
            "carbs_g": _num(nutriments.get("carbohydrates_100g")),
            "fat_g": _num(nutriments.get("fat_100g")),
            "fiber_g": _num(nutriments.get("fiber_100g")),
            "sugar_g": _num(nutriments.get("sugars_100g")),
            "sodium_mg": sodium * 1000.0 if sodium is not None else None,
        },
    }


async def _off_get(path: str, params: dict | None = None) -> dict:
    try:
        async with (
            aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10.0)) as client,
            client.get(f"{OFF_BASE}{path}", params=params, headers=OFF_HEADERS) as resp,
        ):
            if resp.status != 200:
                raise HTTPException(status_code=502, detail=f"OpenFoodFacts returned {resp.status}")
            return await resp.json(content_type=None)
    except aiohttp.ClientError as exc:
        log.warning("[Health] OpenFoodFacts lookup failed: %s", exc)
        raise HTTPException(status_code=503, detail="OpenFoodFacts is unreachable; try again or add the food by hand.") from exc


async def _off_search(query: str, limit: int) -> list[dict]:
    """OpenFoodFacts branded search. OFF allows roughly ten searches a minute
    per IP, so this runs for a submitted search only, never for type-ahead."""
    data = await _off_get(
        "/api/v2/search",
        {
            "search_terms": query,
            "fields": "code,product_name,brands,serving_size,serving_quantity,image_front_small_url,nutriments",
            "page_size": str(limit),
        },
    )
    return [item for item in (_off_product(p) for p in data.get("products", [])) if item]


@app.get("/food/search")
async def search_food(q: str = Query(min_length=1, max_length=120), limit: int = Query(10, ge=1, le=25)):
    """Search foods for logging: the USDA seed first, then OpenFoodFacts.

    The seed answers generic whole foods and ships household portions; OFF adds
    branded products. A missing seed or an unreachable OFF degrades to the
    other source instead of failing the search.
    """
    seed = _seed()
    seed_hits = seed.search(q, limit)
    remaining = limit - len(seed_hits)
    off_hits: list[dict] = []
    offline: list[str] = []
    if remaining > 0:
        try:
            off_hits = await _off_search(q, remaining)
        except HTTPException:
            if not seed_hits:
                raise
            offline.append("openfoodfacts")
            log.info("OpenFoodFacts search unavailable; answered %d USDA seed hits for %r", len(seed_hits), q)
    sources = (["usda_fdc"] if seed_hits else []) + (["openfoodfacts"] if off_hits else [])
    return {
        "query": q,
        "sources": sources,
        "offline_sources": offline,
        "seed": {"present": seed.present, "results": len(seed_hits)},
        "results": seed_hits + off_hits,
    }


@app.post("/food/estimate")
def estimate_recipe_food(body: RecipeEstimateIn):
    """An **estimate** of a recipe's nutrition from the USDA seed, per ingredient.

    Used when a recipe states no nutrition of its own: each ingredient line is
    matched against the seed and weighed with a household portion. An ingredient
    the seed cannot match is reported as ``unknown`` (never a guessed number),
    and the total covers only the matched lines. The source is named so the
    caller can label it as an estimate rather than the recipe's own numbers.
    """
    return recipe_estimate.estimate_ingredients(body.ingredients, _seed())


@app.get("/food/barcode/{code}")
async def barcode_food(code: str, session: Session = Depends(get_session)):
    if not re.match(r"^[0-9A-Za-z-]{4,32}$", code):
        raise HTTPException(status_code=422, detail="Not a valid barcode")
    cached = session.get(OffProduct, code)
    if cached is not None:
        return json.loads(cached.payload_json)
    data = await _off_get(
        f"/api/v2/product/{code}.json",
        {"fields": "code,product_name,brands,serving_size,serving_quantity,image_front_small_url,nutriments"},
    )
    if data.get("status") != 1 or not data.get("product"):
        raise HTTPException(status_code=404, detail="That barcode is not in OpenFoodFacts")
    product = _off_product(data["product"])
    if product is None:
        raise HTTPException(status_code=404, detail="That barcode has no usable nutrition data")
    # Cache permanently: OFF rate-limits product reads and the family scans the
    # same packages repeatedly; a packaged food's label does not change.
    session.merge(OffProduct(code=code, payload_json=json.dumps(product), fetched_at=utcnow()))
    session.commit()
    return product


# --- family sharing --------------------------------------------------------


@app.get("/shares")
def list_shares(request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    rows = session.exec(select(HealthShare).where(HealthShare.owner == user)).all()
    return {
        "owner": user,
        "shares": [{"viewer": row.viewer, "scope": row.scope} for row in rows],
    }


@app.put("/shares")
def put_share(body: ShareIn, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    viewer = body.viewer.strip().lower()
    if viewer == user:
        raise HTTPException(status_code=422, detail="You already see your own data")
    if not USERNAME_RE.match(viewer):
        raise HTTPException(status_code=422, detail="viewer is not a valid username")

    if body.scope == "cycle" and body.enabled:
        profile = session.get(HealthProfile, user)
        if not _cycle_applicable(profile):
            raise HTTPException(status_code=422, detail=_cycle_hidden_reason(profile))
        settings = _cycle_settings(session, user)
        if settings is None or not settings.enabled:
            raise HTTPException(status_code=422, detail="Enable cycle tracking before sharing it.")
        if _cycle_is_minor(profile):
            guardian = (settings.guardian_username or "").strip().lower()
            if not guardian:
                raise HTTPException(
                    status_code=422,
                    detail="Set a mother or trusted adult before sharing cycle data.",
                )
            if viewer != guardian:
                raise HTTPException(
                    status_code=403,
                    detail="A minor can only share cycle data with their designated mother or trusted adult.",
                )

    if body.scope == "fasting" and body.enabled and _is_minor(session.get(HealthProfile, user)):
        raise HTTPException(status_code=422, detail="Fasting is for adults only, so there is none to share.")

    if body.scope == "digital" and body.enabled and _is_minor(session.get(HealthProfile, user)):
        # A minor's digital wellbeing is the parents'; it is not theirs to open.
        raise HTTPException(
            status_code=422,
            detail="Screen time sharing is for adults; a child's belongs to their parents.",
        )

    row = session.exec(
        select(HealthShare).where(
            HealthShare.owner == user,
            HealthShare.viewer == viewer,
            HealthShare.scope == body.scope,
        )
    ).first()
    if body.enabled and row is None:
        session.add(HealthShare(owner=user, viewer=viewer, scope=body.scope))
    elif not body.enabled and row is not None:
        session.delete(row)
    session.commit()
    return {"owner": user, "viewer": viewer, "scope": body.scope, "enabled": body.enabled}


# --- clinician export (consent-gated, read-only) ----------------------------


def _clinician_consent(session: Session, user: str) -> ClinicianConsent | None:
    return session.get(ClinicianConsent, user)


@app.get("/clinician-export/consent")
def get_clinician_consent(request: Request, session: Session = Depends(get_session)):
    """The export's consent state as the member's settings screen shows it."""
    user = _user(request)
    profile = session.get(HealthProfile, user)
    return clinician.consent_out(_clinician_consent(session, user), profile)


@app.put("/clinician-export/consent")
def put_clinician_consent(
    body: ClinicianConsentIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Turn the export on or off, and cycle data on or off inside it.

    Turning it off keeps no memory of a former grant: the row is deleted, so
    the next "on" starts a fresh ``consented_at`` and there is no stale flag
    that says yes while the person believes it says no.

    ``include_cycle`` may only be ``True`` for an adult with cycle tracking
    available; otherwise the request is refused with 422 but the consent row
    is still stored with ``include_cycle=False`` so the export remains
    available (without cycle data).
    """
    user = _user(request)
    profile = session.get(HealthProfile, user)
    consented = bool(body.consented)
    include_cycle = bool(body.include_cycle)

    # Honour the adult-only rule for cycle data.
    if consented and include_cycle and not clinician.can_include_cycle(profile):
        # Still store the row so the export remains available (without cycle).
        row = _clinician_consent(session, user)
        if row is None:
            row = ClinicianConsent(user_id=user)
            session.add(row)
        row.consented = True
        row.include_cycle = False
        row.consented_at = utcnow()
        row.updated_at = utcnow()
        session.commit()
        raise HTTPException(
            status_code=422,
            detail="Cycle data can be included only by an adult with cycle tracking available.",
        )

    row = _clinician_consent(session, user)
    if consented:
        if row is None:
            row = ClinicianConsent(user_id=user)
            session.add(row)
        row.consented = True
        row.include_cycle = include_cycle
        if not clinician.can_include_cycle(profile):
            row.include_cycle = False
        row.consented_at = utcnow()
        row.updated_at = utcnow()
    elif row is not None:
        session.delete(row)
    session.commit()
    return clinician.consent_out(
        _clinician_consent(session, user),
        profile,
    )


@app.get("/clinician-export")
def clinician_export(
    request: Request,
    days: int = Query(default=90, ge=7, le=365),
    session: Session = Depends(get_session),
):
    """A read-only summary of this member's health page for a clinician.

    403 until the member consented in their own settings - an export must
    exist only for someone who asked for one, however the route is reached.
    """
    user = _user(request)
    consent = _clinician_consent(session, user)
    if consent is None or not consent.consented:
        raise HTTPException(
            status_code=403,
            detail="The clinician export is off. Turn it on in Health > Health > Clinician summary first.",
        )
    profile = session.get(HealthProfile, user)
    return clinician.build_export(session, user, profile, consent, days)


def _fasting_share(session: Session, owner: str) -> dict:
    """The owner's running fast (start, target, time left) and their last finished one."""
    now = datetime.now(UTC)
    active = _active_fast(session, owner)
    last = session.exec(
        select(FastingSession)
        .where(FastingSession.user_id == owner, FastingSession.ended_at.is_not(None))  # type: ignore[union-attr]
        .order_by(FastingSession.ended_at.desc())  # type: ignore[union-attr]
    ).first()
    return {
        "active": _fast_out(active, now) if active else None,
        "last": _fast_out(last, now) if last else None,
    }


@app.get("/family")
def family_summary(
    request: Request,
    day: str | None = None,
    session: Session = Depends(get_session),
):
    """Only what each person explicitly shared, one scope at a time.

    This never returns a profile or a full day by accident: each owner's grants
    are read first, then only those scopes are projected into the answer.
    """
    viewer = _user(request)
    day = _day(day or date.today().isoformat())
    # A viewer in kid mode never sees calorie numbers, not even a parent's.
    viewer_profile = session.get(HealthProfile, viewer)
    viewer_kid_mode = bool(viewer_profile.kid_mode) if viewer_profile else False
    grants = session.exec(select(HealthShare).where(HealthShare.viewer == viewer)).all()
    by_owner: dict[str, set[str]] = {}
    for grant in grants:
        by_owner.setdefault(grant.owner, set()).add(grant.scope)

    people = []
    for owner, scopes in sorted(by_owner.items()):
        entry: dict[str, Any] = {"user_id": owner, "scopes": sorted(scopes)}
        if "sleep" in scopes:
            night = _sleep_for_night(session, owner, day)
            profile = session.get(HealthProfile, owner)
            need = (profile.sleep_need_minutes if profile else None) or DEFAULT_SLEEP_NEED
            score = scoring.sleep_score(
                night.duration_minutes if night else None,
                need,
                night.efficiency if night else None,
                night.quality if night else None,
            )
            entry["sleep"] = {
                "duration_minutes": night.duration_minutes if night else None,
                "score": score.score if score else None,
                "label": score.label if score else None,
                "logged": night is not None,
            }
        if "nutrition" in scopes:
            nutrition = _nutrition_day(session, owner, day, session.get(HealthProfile, owner))
            entry["nutrition"] = {
                "logged": nutrition["logged"],
                "calories": None if viewer_kid_mode else nutrition["totals"]["calories"],
            }
        if "cycle" in scopes:
            owner_profile = session.get(HealthProfile, owner)
            owner_settings = _cycle_settings(session, owner)
            shared = _cycle_summary(session, owner, day, owner_settings)
            owner_minor = _cycle_is_minor(owner_profile)
            show_fertile_window = bool(owner_settings and owner_settings.show_fertile_window and not owner_minor)
            if shared and not show_fertile_window and shared.get("phase") == "ovulation":
                shared = dict(shared)
                shared["phase"] = "follicular"
                shared["phase_label"] = cycle.PHASE_LABELS["follicular"]
            # Support ideas travel with the share the owner chose to make.
            support = cycle.partner_support(shared["phase"]) if shared else None
            entry["cycle"] = {
                "applicable": _cycle_applicable(owner_profile),
                "enabled": shared is not None,
                "phase": shared["phase"] if shared else None,
                "phase_label": shared["phase_label"] if shared else None,
                "next_period_start": shared["next_period_start"] if shared else None,
                "days_until_next_period": shared["days_until_next_period"] if shared else None,
                "confidence": shared["confidence"] if shared else None,
                "support": support,
                # Phase and next period only. Deliberately no flow, symptoms,
                # BBT, notes or period history -- and no cycle day or the
                # owner's own estimate text either: today minus the cycle day
                # is the last period's start date, and the text speaks to the
                # owner ("your period is late") rather than to a viewer.
            }
        if "fasting" in scopes:
            entry["fasting"] = _fasting_share(session, owner)
        if "digital" in scopes:
            # The health store holds no phone data. The grant is the whole of
            # what is stored here; the gateway fills the number in from
            # telemetry for the owners who chose to share it, and a viewer
            # never reads the raw feed behind it.
            entry["digital"] = {"shared": True}
        people.append(entry)
    return {"viewer": viewer, "day": day, "people": people}


# --- summary ---------------------------------------------------------------


@app.get("/summary")
def summary(
    request: Request,
    day: str | None = None,
    session: Session = Depends(get_session),
):
    """One call for the Today screen.

    Composes sleep, readiness, check-in, nutrition, water and recent metrics.
    Activity is **not** here: geo owns steps and workouts, and the UI already
    has that number under a shared query key. Duplicating it here would create
    two answers to one question.
    """
    user = _user(request)
    day = _day(day or date.today().isoformat())
    profile = session.get(HealthProfile, user)
    profile_out = _profile_out(session, profile, user, family_minor=_family_minor(request))

    defaults: list[str] = []
    sleep_need = profile.sleep_need_minutes if profile else None
    if sleep_need is None:
        sleep_need = DEFAULT_SLEEP_NEED
        defaults.append("sleep_need_minutes")
    water_goal = profile.water_goal_ml if profile else None
    if water_goal is None:
        water_goal = DEFAULT_WATER_GOAL
        defaults.append("water_goal_ml")

    night = _sleep_for_night(session, user, day)
    sleep_hist = session.exec(
        select(SleepSession)
        .where(SleepSession.user_id == user, SleepSession.night <= day)
        .order_by(SleepSession.night.desc())
        .limit(14)
    ).all()
    sleep = scoring.sleep_score(
        night.duration_minutes if night else None,
        sleep_need,
        night.efficiency if night else None,
        night.quality if night else None,
    )

    checkin = session.exec(
        select(Checkin).where(Checkin.user_id == user, Checkin.day == day)
    ).first()

    since_30 = (date.fromisoformat(day) - timedelta(days=30)).isoformat()
    rhr_series = _metric_series(session, user, "resting_hr", since_30)
    baseline_rhr = scoring.median([row.value for row in rhr_series])
    latest_rhr = _latest_metric(session, user, "resting_hr", day)
    latest = {
        metric: _sample_out(sample)
        for metric in ("weight", "body_fat", "resting_hr", "hrv", "spo2")
        if (sample := _latest_metric(session, user, metric, day)) is not None
    }

    ready = scoring.readiness(
        sleep,
        resting_hr=latest_rhr.value if latest_rhr else None,
        baseline_resting_hr=baseline_rhr,
        energy=checkin.energy if checkin else None,
        mood=checkin.mood if checkin else None,
        soreness=checkin.soreness if checkin else None,
        checkin_stress=checkin.stress if checkin else None,
    )

    water_rows = _metric_rows_between(session, user, "water", day, day)
    water = scoring.water_progress(
        sum(row.value for row in water_rows) if water_rows else None,
        water_goal,
    )

    nutrition = _nutrition_day(session, user, day, profile)

    alerts: list[str] = []
    if nutrition["target"]["kind"] == "unavailable":
        alerts.append(
            "Add " + ", ".join(nutrition["target"]["missing"] or ["profile details"]) + " to see a calorie range."
        )
    if night is None:
        alerts.append("No sleep logged for last night.")
    if checkin is None:
        alerts.append("Morning check-in not done.")

    return {
        "user_id": user,
        "day": day,
        "profile": profile_out,
        "defaults_used": defaults,
        "sleep": {
            "last_night": _sleep_out(night) if night else None,
            "score": {
                "score": sleep.score,
                "label": sleep.label,
                "detail": sleep.detail,
                "confidence": sleep.confidence,
                "missing": sleep.missing,
                "components": sleep.components,
            }
            if sleep
            else None,
            "need_minutes": sleep_need,
            "history": [_sleep_out(row) for row in sleep_hist],
        },
        "readiness": {
            "score": ready.score,
            "label": ready.label,
            "detail": ready.detail,
            "confidence": ready.confidence,
            "missing": ready.missing,
            "components": ready.components,
        }
        if ready
        else None,
        "checkin": _checkin_out(checkin) if checkin else None,
        "nutrition": nutrition,
        "water": {**water, "goal_ml": water_goal},
        "metrics": {key: value for key, value in latest.items()},
        "resting_hr_baseline": round(baseline_rhr, 1) if baseline_rhr is not None else None,
        "activity": None,
        # Owner-only and absent unless the person turned tracking on; never
        # part of the family projection, which only sees the explicit grant.
        "cycle": _cycle_summary(session, user, day),
        "alerts": alerts,
    }


def _week_days(session: Session, user: str, first: date, count: int, sleep_need: int) -> list[dict]:
    """One record per day from ``first``: only what was logged, ``None`` otherwise."""
    start, stop = first.isoformat(), (first + timedelta(days=count)).isoformat()
    sleeps = session.exec(
        select(SleepSession)
        .where(SleepSession.user_id == user, SleepSession.night >= start, SleepSession.night < stop)
        .order_by(SleepSession.created_at.desc())
    ).all()
    checkins = {
        row.day: row
        for row in session.exec(
            select(Checkin).where(Checkin.user_id == user, Checkin.day >= start, Checkin.day < stop)
        ).all()
    }
    calories: dict[str, float] = {}
    for row in session.exec(
        select(FoodEntry).where(FoodEntry.user_id == user, FoodEntry.day >= start, FoodEntry.day < stop)
    ).all():
        calories[row.day] = calories.get(row.day, 0.0) + row.calories * max(0.0, row.servings)
    water: dict[str, float] = {}
    last_water_day = (date.fromisoformat(stop) - timedelta(days=1)).isoformat()
    for row in _metric_rows_between(session, user, "water", start, last_water_day):
        local = _local_day(row.recorded_at)
        water[local] = water.get(local, 0.0) + row.value

    days = []
    for offset in range(count):
        day = (first + timedelta(days=offset)).isoformat()
        night = _best_night([row for row in sleeps if row.night == day])
        score = (
            scoring.sleep_score(night.duration_minutes, sleep_need, night.efficiency, night.quality) if night else None
        )
        checkin = checkins.get(day)
        days.append({
            "day": day,
            "sleep_minutes": night.duration_minutes if night else None,
            "sleep_score": score.score if score else None,
            "calories": round(calories[day], 1) if day in calories else None,
            "water_ml": round(water[day], 1) if day in water else None,
            "energy": checkin.energy if checkin else None,
            "mood": checkin.mood if checkin else None,
        })
    return days


@app.get("/weekly")
def weekly_digest(
    request: Request,
    end: str | None = None,
    session: Session = Depends(get_session),
):
    """The seven days ending on ``end`` (today by default) against the seven before."""
    user = _user(request)
    last = date.fromisoformat(_day(end or date.today().isoformat(), field="end"))
    profile = session.get(HealthProfile, user)
    sleep_need = (profile.sleep_need_minutes if profile else None) or DEFAULT_SLEEP_NEED
    days = _week_days(session, user, last - timedelta(days=13), 14, sleep_need)
    return {
        "user_id": user,
        **weekly.digest(days[7:], days[:7], kid_mode=bool(profile.kid_mode) if profile else False),
    }


# --- weekly family challenges ----------------------------------------------


class ChallengeIn(BaseModel):
    kind: str
    # Any day in the challenge's week; the client knows the local date.
    day: str
    target_days: int = Field(ge=1, le=7)

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if value not in challenges.KINDS:
            raise ValueError(f"kind must be one of {', '.join(challenges.KINDS)}")
        return value


def _may_create_challenge(request: Request, session: Session, user: str) -> bool:
    """Only an adult starts a family challenge; anyone may join one.

    The gateway says whether the caller's family role is a minor's
    (``X-User-Is-Minor``); anything but an explicit ``false`` -- including
    Identity being unreachable -- is treated as a minor. A profile in kid mode
    or with a birth year under 18 is a minor here too. Admins may always.
    """
    if _admin(request):
        return True
    if (request.headers.get("X-User-Is-Minor") or "").strip().lower() != "false":
        return False
    profile = session.get(HealthProfile, user)
    if profile is None:
        return True
    age = _age_years(profile)
    return not profile.kid_mode and (age is None or age >= 18)


def _challenge_member_days(session: Session, user: str, start: date) -> tuple[list[dict], dict]:
    """The week's logged records for one member, plus the goals they are measured against."""
    profile = session.get(HealthProfile, user)
    sleep_need = profile.sleep_need_minutes if profile else None
    water_goal = profile.water_goal_ml if profile else None
    goals = {
        "sleep_need_minutes": sleep_need or DEFAULT_SLEEP_NEED,
        "water_goal_ml": water_goal or DEFAULT_WATER_GOAL,
        # Said out loud, like the summary's ``defaults_used``.
        "guideline_goals": [
            name
            for name, value in (("sleep_need_minutes", sleep_need), ("water_goal_ml", water_goal))
            if value is None
        ],
    }
    days = _week_days(session, user, start, 7, goals["sleep_need_minutes"])
    stop = (start + timedelta(days=7)).isoformat()
    recipe_dinners = {
        row.day
        for row in session.exec(
            select(FoodEntry).where(
                FoodEntry.user_id == user,
                FoodEntry.meal == "dinner",
                FoodEntry.recipe_path.is_not(None),  # type: ignore[union-attr]
                FoodEntry.day >= start.isoformat(),
                FoodEntry.day < stop,
            )
        ).all()
        if row.recipe_path
    }
    # Veg servings: sum servings for foods whose USDA category names
    # vegetables. The comparison is normalized (case, whitespace, sub-category)
    # so a seed-format difference cannot silently drop a veg day.
    veg_servings: dict[str, float] = {}
    for row in session.exec(
        select(FoodEntry).where(
            FoodEntry.user_id == user,
            FoodEntry.category.is_not(None),  # type: ignore[union-attr]
            FoodEntry.day >= start.isoformat(),
            FoodEntry.day < stop,
        )
    ).all():
        if challenges.is_veg_category(row.category):
            veg_servings[row.day] = veg_servings.get(row.day, 0.0) + max(0.0, row.servings)
    for record in days:
        record["recipe_dinner"] = record["day"] in recipe_dinners
        record["veg_servings"] = veg_servings.get(record["day"])
    return days, goals


def _challenge_out(session: Session, row: FamilyChallenge, viewer: str) -> dict:
    start = date.fromisoformat(row.week_start)
    members = session.exec(
        select(ChallengeMember).where(ChallengeMember.challenge_id == row.id).order_by(ChallengeMember.joined_at.asc())
    ).all()
    scored = []
    for member in members:
        if row.kind in challenges.GEO_KINDS:
            # Steps live in geo: the gateway reads them and scores this member.
            # Until it does, nothing is known -- said, never shown as zero days.
            scored.append({"user_id": member.user_id, "count": 0, "days": [], "guideline_goal": False, "unavailable": True})
            continue
        days, goals = _challenge_member_days(session, member.user_id, start)
        result = challenges.progress(
            row.kind,
            days,
            water_goal_ml=goals["water_goal_ml"],
            sleep_need_minutes=goals["sleep_need_minutes"],
        )
        relevant = {"water_days": "water_goal_ml", "sleep_nights": "sleep_need_minutes"}.get(row.kind)
        scored.append({
            "user_id": member.user_id,
            **result,
            "guideline_goal": relevant in goals["guideline_goals"] if relevant else False,
        })
    meta = challenges.KINDS[row.kind]
    return {
        "id": row.id,
        "kind": row.kind,
        "title": meta["title"],
        "unit": meta["unit"],
        "detail": meta["detail"],
        "week_start": row.week_start,
        "week_end": (start + timedelta(days=6)).isoformat(),
        "target_days": row.target_days,
        "created_by": row.created_by,
        "joined": any(member.user_id == viewer for member in members),
        "leaderboard": challenges.leaderboard(scored, row.target_days),
    }


def _challenge_or_404(session: Session, challenge_id: int) -> FamilyChallenge:
    row = session.get(FamilyChallenge, challenge_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Challenge not found")
    return row


@app.get("/challenges")
def list_challenges(
    request: Request,
    day: str | None = None,
    session: Session = Depends(get_session),
):
    """The family's challenges for the week ``day`` falls in, with live progress.

    Only members' progress is computed, from what they logged; a person who
    has not joined is never read.
    """
    user = _user(request)
    start = challenges.week_start(date.fromisoformat(_day(day or date.today().isoformat())))
    rows = session.exec(
        select(FamilyChallenge)
        .where(FamilyChallenge.week_start == start.isoformat())
        .order_by(FamilyChallenge.created_at.asc())
    ).all()
    taken = {row.kind for row in rows}
    return {
        "week_start": start.isoformat(),
        "week_end": (start + timedelta(days=6)).isoformat(),
        "can_create": _may_create_challenge(request, session, user),
        "kinds": [{"kind": kind, **meta, "taken": kind in taken} for kind, meta in challenges.KINDS.items()],
        "challenges": [_challenge_out(session, row, user) for row in rows],
    }


@app.post("/challenges")
def create_challenge(body: ChallengeIn, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    if not _may_create_challenge(request, session, user):
        raise HTTPException(status_code=403, detail="A parent or another adult starts family challenges.")
    start = challenges.week_start(date.fromisoformat(_day(body.day)))
    existing = session.exec(
        select(FamilyChallenge).where(
            FamilyChallenge.kind == body.kind, FamilyChallenge.week_start == start.isoformat()
        )
    ).first()
    if existing is not None:
        raise HTTPException(status_code=409, detail="That challenge is already running this week.")
    row = FamilyChallenge(kind=body.kind, week_start=start.isoformat(), target_days=body.target_days, created_by=user)
    session.add(row)
    session.commit()
    session.refresh(row)
    # Starting a challenge is joining it.
    session.add(ChallengeMember(challenge_id=row.id, user_id=user))
    session.commit()
    return _challenge_out(session, row, user)


@app.post("/challenges/{challenge_id}/join")
def join_challenge(challenge_id: int, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    row = _challenge_or_404(session, challenge_id)
    member = session.exec(
        select(ChallengeMember).where(ChallengeMember.challenge_id == challenge_id, ChallengeMember.user_id == user)
    ).first()
    if member is None:
        session.add(ChallengeMember(challenge_id=challenge_id, user_id=user))
        session.commit()
    return _challenge_out(session, row, user)


@app.delete("/challenges/{challenge_id}/join")
def leave_challenge(challenge_id: int, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    row = _challenge_or_404(session, challenge_id)
    member = session.exec(
        select(ChallengeMember).where(ChallengeMember.challenge_id == challenge_id, ChallengeMember.user_id == user)
    ).first()
    if member is not None:
        session.delete(member)
        session.commit()
    return _challenge_out(session, row, user)


@app.delete("/challenges/{challenge_id}")
def delete_challenge(challenge_id: int, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    row = _challenge_or_404(session, challenge_id)
    if row.created_by != user and not _admin(request):
        raise HTTPException(status_code=403, detail="Only whoever started the challenge can end it.")
    for member in session.exec(select(ChallengeMember).where(ChallengeMember.challenge_id == challenge_id)).all():
        session.delete(member)
    session.delete(row)
    session.commit()
    return {"deleted": challenge_id}


# --- weekly goals (the coach) ---------------------------------------------


class GoalIn(BaseModel):
    kind: str
    day: str
    target_days: int = Field(ge=1, le=7)

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        # Personal goals are scored here, so only the kinds this store measures.
        if value not in challenges.STORE_KINDS:
            raise ValueError(f"kind must be one of {', '.join(challenges.STORE_KINDS)}")
        return value


def _week_counts(session: Session, user: str, start: date) -> tuple[dict[str, dict], dict]:
    """Per kind, the days that counted in the week from ``start``, plus the goals used."""
    days, measured = _challenge_member_days(session, user, start)
    counts = {
        kind: challenges.progress(
            kind, days, water_goal_ml=measured["water_goal_ml"], sleep_need_minutes=measured["sleep_need_minutes"]
        )
        for kind in challenges.STORE_KINDS
    }
    return counts, measured


@app.get("/goals")
def list_goals(request: Request, day: str | None = None, session: Session = Depends(get_session)):
    """This week's own goals with live progress, and one gentle suggestion."""
    user = _user(request)
    start = challenges.week_start(date.fromisoformat(_day(day or date.today().isoformat())))
    rows = session.exec(
        select(HealthGoal).where(HealthGoal.user_id == user, HealthGoal.week_start == start.isoformat()).order_by(HealthGoal.created_at.asc())
    ).all()
    counts, measured = _week_counts(session, user, start)
    last_counts, _ = _week_counts(session, user, start - timedelta(days=7))
    taken = {row.kind for row in rows}
    out = []
    for row in rows:
        meta = challenges.KINDS[row.kind]
        relevant = {"water_days": "water_goal_ml", "sleep_nights": "sleep_need_minutes"}.get(row.kind)
        out.append({
            "id": row.id,
            "kind": row.kind,
            "title": meta["title"],
            "unit": meta["unit"],
            "detail": meta["detail"],
            "target_days": row.target_days,
            **counts[row.kind],
            "reached": counts[row.kind]["count"] >= row.target_days,
            "guideline_goal": relevant in measured["guideline_goals"] if relevant else False,
        })
    room = len(rows) < goals.MAX_GOALS_PER_WEEK
    return {
        "week_start": start.isoformat(),
        "week_end": (start + timedelta(days=6)).isoformat(),
        "goals": out,
        "max_goals": goals.MAX_GOALS_PER_WEEK,
        "kinds": [{"kind": kind, **meta, "taken": kind in taken} for kind, meta in challenges.STORE_KINDS.items()],
        "suggestion": goals.suggestion({kind: value["count"] for kind, value in last_counts.items()}, taken) if room else None,
    }


@app.post("/goals")
def create_goal(body: GoalIn, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    start = challenges.week_start(date.fromisoformat(_day(body.day)))
    rows = session.exec(select(HealthGoal).where(HealthGoal.user_id == user, HealthGoal.week_start == start.isoformat())).all()
    if any(row.kind == body.kind for row in rows):
        raise HTTPException(status_code=409, detail="You already have that goal this week.")
    if len(rows) >= goals.MAX_GOALS_PER_WEEK:
        raise HTTPException(status_code=409, detail="Two goals a week is plenty. Finish or remove one first.")
    session.add(HealthGoal(user_id=user, week_start=start.isoformat(), kind=body.kind, target_days=body.target_days))
    session.commit()
    return list_goals(request, day=start.isoformat(), session=session)


@app.delete("/goals/{goal_id}")
def delete_goal(goal_id: int, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    row = session.get(HealthGoal, goal_id)
    if row is None or row.user_id != user:
        raise HTTPException(status_code=404, detail="Goal not found")
    session.delete(row)
    session.commit()
    return {"deleted": goal_id}


# --- cheers ----------------------------------------------------------------


class CheerIn(BaseModel):
    to_user: str = Field(min_length=1, max_length=80)
    kind: str
    day: str

    @field_validator("kind")
    @classmethod
    def _kind(cls, value: str) -> str:
        if value not in cheers.KINDS:
            raise ValueError(f"kind must be one of {', '.join(cheers.KINDS)}")
        return value


def _cheerable(session: Session, user: str, day: date) -> list[str]:
    """Whom ``user`` may cheer: people sharing a scope with them, and this
    week's challenge co-members."""
    people = {row.owner for row in session.exec(select(HealthShare).where(HealthShare.viewer == user)).all()}
    start = challenges.week_start(day).isoformat()
    mine = {
        member.challenge_id
        for member in session.exec(select(ChallengeMember).where(ChallengeMember.user_id == user)).all()
    }
    if mine:
        week_ids = {
            row.id
            for row in session.exec(select(FamilyChallenge).where(FamilyChallenge.week_start == start)).all()
            if row.id in mine
        }
        for member in session.exec(select(ChallengeMember)).all():
            if member.challenge_id in week_ids:
                people.add(member.user_id)
    people.discard(user)
    return sorted(people)


def _cheer_out(row: Cheer) -> dict:
    emoji, label = cheers.KINDS.get(row.kind, ("", row.kind))
    return {
        "id": row.id,
        "from_user": row.from_user,
        "to_user": row.to_user,
        "day": row.day,
        "kind": row.kind,
        "emoji": emoji,
        "label": label,
        "created_at": row.created_at,
    }


@app.get("/cheers")
def list_cheers(request: Request, day: str | None = None, session: Session = Depends(get_session)):
    """Cheers the caller received and sent for ``day``, and whom they may cheer."""
    user = _user(request)
    day = _day(day or date.today().isoformat())
    received = session.exec(select(Cheer).where(Cheer.to_user == user, Cheer.day == day).order_by(Cheer.created_at.asc())).all()
    sent = session.exec(select(Cheer).where(Cheer.from_user == user, Cheer.day == day).order_by(Cheer.created_at.asc())).all()
    return {
        "day": day,
        "kinds": cheers.catalog(),
        "can_cheer": _cheerable(session, user, date.fromisoformat(day)),
        "received": [_cheer_out(row) for row in received],
        "sent": [_cheer_out(row) for row in sent],
    }


@app.post("/cheers")
def send_cheer(body: CheerIn, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    day = _day(body.day)
    to_user = body.to_user.strip().lower()
    if to_user == user:
        raise HTTPException(status_code=422, detail="Cheer someone else's day")
    if to_user not in _cheerable(session, user, date.fromisoformat(day)):
        raise HTTPException(
            status_code=403,
            detail="You can cheer someone who shares health with you or is in a challenge with you this week.",
        )
    existing = session.exec(
        select(Cheer).where(Cheer.from_user == user, Cheer.to_user == to_user, Cheer.day == day, Cheer.kind == body.kind)
    ).first()
    if existing is not None:
        return {**_cheer_out(existing), "duplicate": True}
    row = Cheer(from_user=user, to_user=to_user, day=day, kind=body.kind)
    session.add(row)
    session.commit()
    session.refresh(row)
    return {**_cheer_out(row), "duplicate": False}


# --- streaks ---------------------------------------------------------------


def _habit_days(session: Session, user: str, today: date, history: int) -> dict[str, set[str]]:
    """For each habit in ``streaks.HABITS``, the days it was logged."""
    profile = session.get(HealthProfile, user)
    sleep_need = (profile.sleep_need_minutes if profile else None) or DEFAULT_SLEEP_NEED
    water_goal = profile.water_goal_ml if profile else None
    first = today - timedelta(days=history - 1)
    records = _week_days(session, user, first, history, sleep_need)
    checkins = {
        row.day
        for row in session.exec(
            select(Checkin).where(Checkin.user_id == user, Checkin.day >= first.isoformat(), Checkin.day <= today.isoformat())
        ).all()
    }
    food = {record["day"] for record in records if record["calories"] is not None}
    water = {record["day"] for record in records if record["water_ml"] is not None}
    sleep = {record["day"] for record in records if record["sleep_minutes"] is not None}
    return {
        "logging": food | water | sleep | checkins,
        "checkin": checkins,
        # Measured against the person's own goal only: no goal, no water streak.
        "water_goal": {
            record["day"] for record in records if water_goal and record["water_ml"] is not None and record["water_ml"] >= water_goal
        },
        "sleep_logged": sleep,
    }


@app.get("/streaks")
def get_streaks(request: Request, day: str | None = None, session: Session = Depends(get_session)):
    """Forgiving streaks for the habits the store can see (``streaks.py``)."""
    user = _user(request)
    today = date.fromisoformat(_day(day or date.today().isoformat()))
    history = 90
    days = _habit_days(session, user, today, history + 7)
    profile = session.get(HealthProfile, user)
    habits = []
    for key, (title, detail) in streaks.HABITS.items():
        entry = {"key": key, "title": title, "detail": detail, **streaks.streak(days[key], today, history_days=history)}
        if key == "water_goal" and not (profile and profile.water_goal_ml):
            entry["needs"] = "Set a water goal in Health -> Health to start this streak."
        habits.append(entry)
    return {"day": today.isoformat(), "rule": streaks.RULE, "habits": habits}


# --- fasting window --------------------------------------------------------


class FastStartIn(BaseModel):
    # When the fast began; defaults to now (a person often starts after dinner).
    started_at: str | None = None
    target_hours: int | None = Field(default=None, ge=fasting.MIN_TARGET_HOURS, le=fasting.MAX_TARGET_HOURS)
    #: One of fasting_traditions.KINDS (the station fast, Lent, ...).
    kind: str | None = Field(default=None, max_length=32)
    #: End at this time of day (HH:MM, household time), e.g. 15:00 for the ninth hour.
    until: str | None = Field(default=None, pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    #: A season of this many days (Lent, the Daniel fast).
    days: int | None = Field(default=None, ge=1, le=fasting.MAX_DAYS)
    intention: str | None = Field(default=None, max_length=280)
    notify_shared: bool = True
    prayer_reminders: bool = True


class FastStopIn(BaseModel):
    ended_at: str | None = None


class FastAdjustIn(BaseModel):
    #: When the running fast really began.
    started_at: str


def _fast_out(row: FastingSession, now: datetime) -> dict:
    started = datetime.fromisoformat(row.started_at)
    until = datetime.fromisoformat(row.ended_at) if row.ended_at else now
    ends_at = datetime.fromisoformat(row.ends_at) if row.ends_at else None
    return {
        "id": row.id,
        "started_at": row.started_at,
        "ended_at": row.ended_at,
        "target_hours": row.target_hours,
        "kind": row.kind,
        "kind_name": fasting_traditions.name_of(row.kind) if row.kind else None,
        "ends_at": row.ends_at,
        "days": row.days,
        "intention": row.intention,
        "notify_shared": row.notify_shared,
        "prayer_reminders": row.prayer_reminders,
        **fasting.progress(started, until, row.target_hours, ends_at, row.days),
    }


def _refuse_minor_fasting(session: Session, user: str) -> None:
    """Fasting is adults only: a profile in kid mode or under 18 gets 403."""
    if _is_minor(session.get(HealthProfile, user)):
        raise HTTPException(status_code=403, detail="Fasting is for adults only.")


def _active_fast(session: Session, user: str) -> FastingSession | None:
    return session.exec(
        select(FastingSession).where(FastingSession.user_id == user, FastingSession.ended_at.is_(None))  # type: ignore[union-attr]
    ).first()


@app.get("/fasting")
def get_fasting(request: Request, session: Session = Depends(get_session)):
    """The running fast (if any) and the last week of finished ones."""
    user = _user(request)
    if _is_minor(session.get(HealthProfile, user)):
        return {"allowed": False, "active": None, "recent": [], "presets": list(fasting.PRESET_HOURS)}
    now = datetime.now(UTC)
    since = (now - timedelta(days=7)).isoformat()
    recent = session.exec(
        select(FastingSession)
        .where(
            FastingSession.user_id == user,
            FastingSession.ended_at.is_not(None),  # type: ignore[union-attr]
            FastingSession.started_at >= since,
        )
        .order_by(FastingSession.started_at.desc())
    ).all()
    active = _active_fast(session, user)
    return {
        "allowed": True,
        "active": _fast_out(active, now) if active else None,
        "recent": [_fast_out(row, now) for row in recent],
        "presets": list(fasting.PRESET_HOURS),
    }


@app.post("/fasting/start")
def start_fast(body: FastStartIn, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)):
    user = _user(request)
    _refuse_minor_fasting(session, user)
    if _active_fast(session, user) is not None:
        raise HTTPException(status_code=409, detail="A fast is already running. Stop it first.")
    now = datetime.now(UTC)
    started = _instant(body.started_at, field="started_at") if body.started_at else now.isoformat()
    started_at = datetime.fromisoformat(started)
    if started_at > now:
        raise HTTPException(status_code=422, detail="started_at cannot be in the future")
    if now - started_at > timedelta(hours=fasting.MAX_FAST_HOURS):
        raise HTTPException(status_code=422, detail=f"A fast cannot have started more than {fasting.MAX_FAST_HOURS} hours ago")
    if body.kind and body.kind not in fasting_traditions.KIND_KEYS:
        raise HTTPException(status_code=422, detail="Unknown kind of fast")
    ends = fasting_traditions.planned_end(
        body.kind, started_at, target_hours=body.target_hours, days=body.days, until=body.until, tz=_household_tz(),
    )
    pattern = (fasting_traditions.kind(body.kind) or {}).get("pattern") or {}
    days = body.days or (pattern.get("days") if not (body.target_hours or body.until) else None)
    row = FastingSession(
        user_id=user, started_at=started, target_hours=body.target_hours, kind=body.kind,
        ends_at=ends.isoformat() if ends else None, days=days,
        intention=(body.intention or "").strip() or None,
        notify_shared=body.notify_shared, prayer_reminders=body.prayer_reminders,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    if row.notify_shared:
        background.add_task(fasting_notices.shared_started, _fast_out(row, now), user, _fasting_viewers(session, user))
    return _fast_out(row, now)


@app.patch("/fasting/active")
def adjust_fast(body: FastAdjustIn, request: Request, session: Session = Depends(get_session)):
    """Correct when the running fast began; a planned end moves with it."""
    user = _user(request)
    _refuse_minor_fasting(session, user)
    row = _active_fast(session, user)
    if row is None:
        raise HTTPException(status_code=404, detail="No fast is running")
    now = datetime.now(UTC)
    started_at = datetime.fromisoformat(_instant(body.started_at, field="started_at"))
    if started_at > now:
        raise HTTPException(status_code=422, detail="started_at cannot be in the future")
    if now - started_at > timedelta(hours=fasting.MAX_FAST_HOURS):
        raise HTTPException(status_code=422, detail=f"A fast cannot have started more than {fasting.MAX_FAST_HOURS} hours ago")
    shift = started_at - datetime.fromisoformat(row.started_at)
    row.started_at = started_at.isoformat()
    if row.ends_at:
        row.ends_at = (datetime.fromisoformat(row.ends_at) + shift).isoformat()
    session.add(row)
    session.commit()
    session.refresh(row)
    return _fast_out(row, now)


@app.post("/fasting/stop")
def stop_fast(body: FastStopIn, request: Request, background: BackgroundTasks, session: Session = Depends(get_session)):
    user = _user(request)
    _refuse_minor_fasting(session, user)
    row = _active_fast(session, user)
    if row is None:
        raise HTTPException(status_code=404, detail="No fast is running")
    now = datetime.now(UTC)
    ended = _instant(body.ended_at, field="ended_at") if body.ended_at else now.isoformat()
    ended_at = datetime.fromisoformat(ended)
    if ended_at > now:
        raise HTTPException(status_code=422, detail="ended_at cannot be in the future")
    if ended_at <= datetime.fromisoformat(row.started_at):
        raise HTTPException(status_code=422, detail="ended_at must be after the fast started")
    row.ended_at = ended
    session.add(row)
    session.commit()
    session.refresh(row)
    if row.notify_shared:
        background.add_task(fasting_notices.shared_ended, _fast_out(row, now), user, _fasting_viewers(session, user))
    return _fast_out(row, now)


def _fasting_viewers(session: Session, owner: str) -> list[str]:
    """Who the person shares their fasting with."""
    return list(session.exec(
        select(HealthShare.viewer).where(HealthShare.owner == owner, HealthShare.scope == "fasting")
    ).all())


@app.get("/fasting/traditions")
def fasting_catalog():
    """The kinds of fast the early church kept, and the Scripture and guidance for a fast."""
    return {**fasting_traditions.catalog(), "today": fasting_traditions.verse_of_day(datetime.now(_household_tz()).date())}


@app.delete("/fasting/{fast_id}")
def delete_fast(fast_id: int, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    row = session.get(FastingSession, fast_id)
    if row is None or row.user_id != user:
        raise HTTPException(status_code=404, detail="Fast not found")
    session.delete(row)
    session.commit()
    return {"deleted": fast_id}


# --- family cookbook: stars and times made ---------------------------------
# A recipe is named by its note path in the family cookbook ("Recipes/Chili.md").
# Stars are each person's own; the shelf shows the family average and how many
# times anyone made it.

RECIPE_PATH_RE = re.compile(r"^Recipes/[^/\\]{1,200}\.md$")


def _recipe_key(value: str) -> str:
    key = (value or "").strip().lstrip("/")
    if not RECIPE_PATH_RE.match(key) or ".." in key:
        raise HTTPException(status_code=422, detail="recipe must be a cookbook note path")
    return key


class RecipeRatingIn(BaseModel):
    recipe: str
    stars: int = Field(ge=0, le=5)  # 0 clears the person's rating


class RecipeMadeIn(BaseModel):
    recipe: str
    day: str | None = None


class RecipeRenameIn(BaseModel):
    old: str
    new: str


@app.put("/recipes/rating")
def rate_recipe(body: RecipeRatingIn, request: Request, session: Session = Depends(get_session)):
    user = _user(request)
    recipe = _recipe_key(body.recipe)
    row = session.exec(select(RecipeRating).where(RecipeRating.user_id == user, RecipeRating.recipe == recipe)).first()
    if body.stars == 0:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(RecipeRating(user_id=user, recipe=recipe, stars=body.stars))
    else:
        row.stars = body.stars
        row.updated_at = utcnow()
        session.add(row)
    session.commit()
    return _recipe_stat(session, recipe, user)


@app.post("/recipes/made")
def made_recipe(body: RecipeMadeIn, request: Request, session: Session = Depends(get_session)):
    """Count one making of a recipe (once per person and day, so a repeat tap is harmless)."""
    user = _user(request)
    recipe = _recipe_key(body.recipe)
    day = _day(body.day or date.today().isoformat())
    exists = session.exec(
        select(RecipeMade).where(RecipeMade.user_id == user, RecipeMade.recipe == recipe, RecipeMade.day == day)
    ).first()
    if exists is None:
        session.add(RecipeMade(user_id=user, recipe=recipe, day=day))
        session.commit()
    return _recipe_stat(session, recipe, user)


@app.delete("/recipes/made")
def unmade_recipe(recipe: str, day: str, request: Request, session: Session = Depends(get_session)):
    """Take back one "made it" (a mistaken tap), the caller's own only."""
    user = _user(request)
    key = _recipe_key(recipe)
    row = session.exec(
        select(RecipeMade).where(RecipeMade.user_id == user, RecipeMade.recipe == key, RecipeMade.day == _day(day))
    ).first()
    if row is not None:
        session.delete(row)
        session.commit()
    return _recipe_stat(session, key, user)


@app.post("/recipes/rename")
def rename_recipe_stats(body: RecipeRenameIn, request: Request, session: Session = Depends(get_session)):
    """A cookbook rename carries its stars and makings to the new path (the gateway calls it)."""
    _user(request)
    old, new = _recipe_key(body.old), _recipe_key(body.new)
    for row in session.exec(select(RecipeRating).where(RecipeRating.recipe == old)).all():
        clash = session.exec(
            select(RecipeRating).where(RecipeRating.recipe == new, RecipeRating.user_id == row.user_id)
        ).first()
        if clash is None:
            row.recipe = new
            session.add(row)
        else:
            session.delete(row)
    for row in session.exec(select(RecipeMade).where(RecipeMade.recipe == old)).all():
        clash = session.exec(
            select(RecipeMade).where(RecipeMade.recipe == new, RecipeMade.user_id == row.user_id, RecipeMade.day == row.day)
        ).first()
        if clash is None:
            row.recipe = new
            session.add(row)
        else:
            session.delete(row)
    session.commit()
    return {"old": old, "new": new}


def _recipe_stat(session: Session, recipe: str, user: str) -> dict:
    stats = _recipe_stats(session, user, only=recipe)
    return {"recipe": recipe, **stats.get(recipe, _empty_stat())}


def _empty_stat() -> dict:
    return {"rating": None, "ratings": 0, "mine": None, "made": 0, "made_by_me": 0, "last_made": None}


def _recipe_stats(session: Session, user: str, only: str | None = None) -> dict[str, dict]:
    ratings = select(RecipeRating)
    makings = select(RecipeMade)
    if only:
        ratings = ratings.where(RecipeRating.recipe == only)
        makings = makings.where(RecipeMade.recipe == only)
    out: dict[str, dict] = {}
    for row in session.exec(ratings).all():
        stat = out.setdefault(row.recipe, _empty_stat() | {"_sum": 0})
        stat["_sum"] += row.stars
        stat["ratings"] += 1
        if row.user_id == user:
            stat["mine"] = row.stars
    for row in session.exec(makings).all():
        stat = out.setdefault(row.recipe, _empty_stat() | {"_sum": 0})
        stat["made"] += 1
        if row.user_id == user:
            stat["made_by_me"] += 1
        if stat["last_made"] is None or row.day > stat["last_made"]:
            stat["last_made"] = row.day
    for stat in out.values():
        total = stat.pop("_sum", 0)
        stat["rating"] = round(total / stat["ratings"], 1) if stat["ratings"] else None
    return out


@app.get("/recipes/stats")
def recipe_stats(request: Request, session: Session = Depends(get_session)):
    """Every cookbook recipe's family rating and times made, with the caller's own stars."""
    return {"recipes": _recipe_stats(session, _user(request))}


# --- export ----------------------------------------------------------------


@app.get("/export")
def export_data(request: Request, session: Session = Depends(get_session)):
    """Everything this service holds for the caller, for a backup or a move."""
    user = _user(request)
    return {
        "exported_at": utcnow(),
        "user_id": user,
        "profile": _profile_out(session, session.get(HealthProfile, user), user, family_minor=_family_minor(request)),
        "metrics": [
            _sample_out(row)
            for row in session.exec(
                select(MetricSample).where(MetricSample.user_id == user).order_by(MetricSample.recorded_at.asc())
            ).all()
        ],
        "sleep": [
            _sleep_out(row)
            for row in session.exec(
                select(SleepSession).where(SleepSession.user_id == user).order_by(SleepSession.night.asc())
            ).all()
        ],
        "checkins": [
            _checkin_out(row)
            for row in session.exec(
                select(Checkin).where(Checkin.user_id == user).order_by(Checkin.day.asc())
            ).all()
        ],
        "food": [
            _food_out(row)
            for row in session.exec(
                select(FoodEntry).where(FoodEntry.user_id == user).order_by(FoodEntry.day.asc())
            ).all()
        ],
        "cycle": {
            "settings": (
                {
                    "enabled": settings.enabled,
                    "average_cycle_length": settings.average_cycle_length,
                    "average_period_length": settings.average_period_length,
                    "guardian_username": settings.guardian_username,
                }
                if (settings := _cycle_settings(session, user)) is not None
                else None
            ),
            "periods": [_cycle_period_out(row) for row in _cycle_periods(session, user)],
            "logs": [
                _cycle_log_out(row)
                for row in session.exec(
                    select(CycleLog).where(CycleLog.user_id == user).order_by(CycleLog.day.asc())
                ).all()
            ],
        },
        "shares": [
            {"viewer": row.viewer, "scope": row.scope}
            for row in session.exec(select(HealthShare).where(HealthShare.owner == user)).all()
        ],
        "fasting": [
            {"started_at": row.started_at, "ended_at": row.ended_at, "target_hours": row.target_hours}
            for row in session.exec(
                select(FastingSession).where(FastingSession.user_id == user).order_by(FastingSession.started_at.asc())
            ).all()
        ],
        "goals": [
            {"week_start": row.week_start, "kind": row.kind, "target_days": row.target_days}
            for row in session.exec(select(HealthGoal).where(HealthGoal.user_id == user)).all()
        ],
        "cheers_received": [
            {"from_user": row.from_user, "day": row.day, "kind": row.kind}
            for row in session.exec(select(Cheer).where(Cheer.to_user == user)).all()
        ],
        # Both directions: the export is what a person takes with them, and the
        # cheers they gave are as much their history as the ones they got.
        "cheers_sent": [
            {"to_user": row.to_user, "day": row.day, "kind": row.kind}
            for row in session.exec(select(Cheer).where(Cheer.from_user == user)).all()
        ],
        "challenges_joined": [
            {"challenge_id": row.challenge_id, "joined_at": row.joined_at}
            for row in session.exec(select(ChallengeMember).where(ChallengeMember.user_id == user)).all()
        ],
        "notes": {
            "activity": "Steps and workouts live in geo; request /api/geo/steps and /api/geo/workouts.",
            "scores": "Sleep and readiness scores are derived; the raw readings are included above.",
            "cycle": "Cycle data is included because this is the owner's own export.",
        },
    }


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "health",
        "uptime_seconds": round(time.time() - _START_TIME, 1),
        "database": "sqlite" if _database_url().startswith("sqlite") else "other",
    }


# --- Deleting a person, and finding rows they left behind --------------------
# Mounted under /internal, protected by the middleware at the top of this file.

class OrphanRequest(BaseModel):
    usernames: list[str] = []
    clean: bool = False


_HEALTH_OWNED = (
    HealthProfile, HealthPreferences, FastingSession, HealthGoal, MetricSample,
    SleepSession, Checkin, FoodEntry, CycleSettings, CyclePeriod, CycleLog,
    RecipeRating, RecipeMade,
)
_HEALTH_REFERENCES = (
    (HealthShare, HealthShare.owner),
    (HealthShare, HealthShare.viewer),
    (Cheer, Cheer.from_user),
    (Cheer, Cheer.to_user),
    (ChallengeMember, ChallengeMember.user_id),
    (CycleSettings, CycleSettings.guardian_username),
    (FamilyChallenge, FamilyChallenge.created_by),
)


def purge_health_user(session: Session, username: str) -> dict[str, int]:
    """Remove one person's health rows; clear references held by shared rows."""
    from sqlalchemy import delete, or_

    name = (username or "").strip().lower()
    counts: dict[str, int] = {}
    if not name:
        return counts

    def remove(model, *conditions) -> None:
        result = session.execute(delete(model).where(or_(*conditions)))
        if result.rowcount:
            counts[model.__tablename__] = counts.get(model.__tablename__, 0) + int(result.rowcount)

    for model in _HEALTH_OWNED:
        remove(model, model.user_id == name)
    for model, column in _HEALTH_REFERENCES:
        # A reference on a shared row is cleared, not the row itself.
        if model in (HealthShare, Cheer, ChallengeMember):
            remove(model, column == name)
            continue
        if model is CycleSettings:
            guarded = session.exec(select(model).where(column == name)).all()
            if guarded:
                for row in guarded:
                    row.guardian_username = None
                counts["cyclesettings.guardian_cleared"] = len(guarded)
        else:
            created = session.exec(select(model).where(column == name)).all()
            if created:
                for row in created:
                    row.created_by = ""
                counts["familychallenge.creator_cleared"] = len(created)
    session.commit()
    return counts


def _health_orphans(session: Session, known: set[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for model in _HEALTH_OWNED:
        values = [v[0] if hasattr(v, '_mapping') else v for v in session.exec(select(model.user_id).distinct()).all() if (v[0] if hasattr(v, '_mapping') else v) and (v[0] if hasattr(v, '_mapping') else v) not in known]
        if values:
            found[f"{model.__tablename__}.user_id"] = sorted(set(values))
    for model, column in _HEALTH_REFERENCES:
        values = [v[0] if hasattr(v, '_mapping') else v for v in session.exec(select(column).distinct()).all() if (v[0] if hasattr(v, '_mapping') else v) and (v[0] if hasattr(v, '_mapping') else v) not in known]
        if values:
            found[f"{model.__tablename__}.{column.name}"] = sorted(set(values))
    return found


@app.post("/internal/users/{username}/purge")
def internal_purge_user(username: str, session: Session = Depends(get_session)):
    return {"service": "health", "username": username, "removed": purge_health_user(session, username)}


@app.post("/internal/orphans")
def internal_orphans(body: OrphanRequest, session: Session = Depends(get_session)):
    known = {name.strip().lower() for name in body.usernames if name and name.strip()}
    orphans = _health_orphans(session, known)
    cleaned = 0
    if body.clean:
        for names in orphans.values():
            for name in names:
                if name.lower() not in known:
                    purge_health_user(session, name)
                    cleaned += 1
    return {"service": "health", "orphans": orphans, "cleaned": cleaned}


# The account export and restore (docs/ACCOUNT_EXPORT.md), behind the middleware above.
from services.common.account_data import account_router as _account_router  # noqa: E402
from services.health import account_export as _account_export  # noqa: E402

app.include_router(_account_router("health", _account_export.specs, get_session))
