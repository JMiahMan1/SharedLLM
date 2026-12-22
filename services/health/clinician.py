"""The clinician export/print summary (docs/HEALTH_HUB.md, P1).

One read-only call that turns a member's health page into a summary a doctor
or clinic can be handed, rendered as a print-friendly page in the UI (the
browser's "print / save as PDF" does the PDF). Two rules govern it:

* **Consent-gated.** Nothing is built until the member turned the export on
  in their own settings (``ClinicianConsent``). The route answers 403 until
  then, so an export exists only for someone who asked for one.
* **Privacy-respecting by omission.** The summary carries numbers and trends,
  never a person's words: free-text notes (sleep, check-in, cycle) are left
  out everywhere. Cycle data is behind a second, separate consent switch and
  is only ever included for an adult; a profile in kid mode never gets
  calorie or weight framing, matching the hub's own rule for minors.
  Fasting (a private, adults-only practice) and family sharing grants are
  never exported, and the ``excluded`` list in the answer says so plainly.

Missing data stays missing: an average nobody has data for is ``None``, never
a guessed zero, like everywhere else in this service.
"""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any

from sqlmodel import Session, select

from services.health import cycle, scoring
from services.health.models import (
    Checkin,
    ClinicianConsent,
    CycleLog,
    CyclePeriod,
    CycleSettings,
    FoodEntry,
    HealthProfile,
    MetricSample,
    SleepSession,
    utcnow,
)

#: The metrics the summary reports, in display order.
MEASUREMENT_METRICS = ("weight", "body_fat", "resting_hr", "hrv", "spo2")

#: Nights of sleep the summary carries as per-night detail.
SLEEP_NIGHTS = 14

#: The age at which a person decides about their own cycle data.
ADULT_AGE = 18


def _age_years(profile: HealthProfile | None) -> int | None:
    if profile is None or not profile.birth_year:
        return None
    return date.today().year - profile.birth_year


def can_include_cycle(profile: HealthProfile | None) -> bool:
    """Cycle data may be exported only for an adult the cycle panel applies to.

    Kid mode is forced on for every minor, so ``kid_mode`` covers them; the
    birth-year check is the belt over that brace. Male, unspecified and
    missing-birth-year profiles have no cycle data to offer, matching
    ``main._cycle_applicable``.
    """
    if profile is None or profile.kid_mode:
        return False
    age = _age_years(profile)
    if age is not None and age < ADULT_AGE:
        return False
    if profile.sex != "female" or profile.birth_year is None:
        return False
    return (date.today().year - profile.birth_year) >= 11


def consent_out(row: ClinicianConsent | None, profile: HealthProfile | None) -> dict:
    """The consent state the settings screen shows, with what is possible."""
    return {
        "consented": bool(row and row.consented),
        "consented_at": row.consented_at if row and row.consented else None,
        "include_cycle": bool(row and row.consented and row.include_cycle),
        "cycle_allowed": can_include_cycle(profile),
    }


def _household_tz():
    """The zone the household lives in - the service's own local zone."""
    return datetime.now().astimezone().tzinfo


def _local_day(recorded_at: str) -> str:
    """The household-local ``YYYY-MM-DD`` an instant belongs to.

    A stored instant may carry a UTC offset (the app posts
    ``new Date().toISOString()``), so ``recorded_at[:10]`` can put an evening
    reading on the *next* day. Every day bucket here goes through the same
    conversion ``main._local_day`` uses for the screens.
    """
    try:
        parsed = datetime.fromisoformat(recorded_at.replace("Z", "+00:00"))
    except ValueError:
        return recorded_at[:10]
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_household_tz())
    return parsed.astimezone(_household_tz()).strftime("%Y-%m-%d")


def _metric_rows(session: Session, user: str, metric: str, first_day: str, last_day: str) -> list[MetricSample]:
    """Samples whose household-local day falls in ``[first_day, last_day]``."""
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


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2:
        return round(ordered[mid], 1)
    return round((ordered[mid - 1] + ordered[mid]) / 2.0, 1)


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 1) if values else None


def _weekly_trend(rows: list[MetricSample]) -> list[dict[str, Any]]:
    """One median per calendar week (Monday start), for a compact trend line.

    The first and last week may be partial; the median still only describes
    the readings actually in it.
    """
    by_week: dict[date, list[float]] = {}
    for row in rows:
        day = date.fromisoformat(_local_day(row.recorded_at))
        monday = day - timedelta(days=day.weekday())
        by_week.setdefault(monday, []).append(row.value)
    return [
        {"week_start": week.isoformat(), "median": _median(values)}
        for week, values in sorted(by_week.items())
    ]


def _measurements(
    session: Session,
    user: str,
    profile: HealthProfile | None,
    since: str,
    today: str,
) -> tuple[dict[str, Any], list[str]]:
    """Latest reading, window bounds and a weekly trend per metric.

    Weight and body fat are left out for a profile in kid mode, matching the
    hub's rule that a child's screens carry no weight framing; the excluded
    list names them.
    """
    kid = bool(profile and profile.kid_mode)
    hidden = {"weight", "body_fat"} if kid else set()
    out: dict[str, Any] = {}
    excluded: list[str] = []
    for metric in MEASUREMENT_METRICS:
        if metric in hidden:
            excluded.append(metric)
            continue
        rows = _metric_rows(session, user, metric, since, today)
        latest = rows[-1] if rows else None
        out[metric] = {
            "latest": {
                "value": latest.value,
                "unit": latest.unit,
                "recorded_at": latest.recorded_at,
                "source": latest.source,
            }
            if latest is not None
            else None,
            "count": len(rows),
            "min": round(min(row.value for row in rows), 1) if rows else None,
            "max": round(max(row.value for row in rows), 1) if rows else None,
            "unit": scoring.METRIC_UNITS[metric],
            "trend": _weekly_trend(rows),
        }
    excluded.sort()
    return out, excluded


def _sleep(
    session: Session,
    user: str,
    sleep_need: int | None,
    today: str,
) -> dict[str, Any]:
    """The last nights as rows plus averages; notes and stage data stay out."""
    rows = session.exec(
        select(SleepSession)
        .where(SleepSession.user_id == user, SleepSession.night <= today)
        .order_by(SleepSession.night.desc())
        .limit(SLEEP_NIGHTS)
    ).all()
    minutes = [float(row.duration_minutes) for row in rows]
    efficiency = [float(row.efficiency) for row in rows if row.efficiency is not None]
    return {
        "nights": [
            {
                "night": row.night,
                "bedtime": row.bedtime,
                "wake_time": row.wake_time,
                "duration_minutes": row.duration_minutes,
                "efficiency": row.efficiency,
                "quality": row.quality,
                "source": row.source,
            }
            for row in reversed(rows)
        ],
        "average_minutes": _mean(minutes),
        "average_efficiency": _mean(efficiency),
        "need_minutes": sleep_need,
    }


def _checkins(session: Session, user: str, since: str, today: str) -> dict[str, Any]:
    """The morning check-in as averages only: a check-in's note never leaves."""
    rows = session.exec(
        select(Checkin)
        .where(Checkin.user_id == user, Checkin.day >= since, Checkin.day <= today)
        .order_by(Checkin.day.asc())
    ).all()

    def average(field: str) -> float | None:
        values = [float(getattr(row, field)) for row in rows if getattr(row, field) is not None]
        return _mean(values) if values else None

    return {
        "days_logged": len(rows),
        "average_energy": average("energy"),
        "average_mood": average("mood"),
        "average_soreness": average("soreness"),
        "average_stress": average("stress"),
    }


def _nutrition(
    session: Session,
    user: str,
    profile: HealthProfile | None,
    since: str,
    today: str,
    water_goal: int | None,
) -> tuple[dict[str, Any], list[str]]:
    """Per-metric averages over the days with food logged in the window.

    Calories are the one number a kid-mode export never carries (the hub's
    rule: no calorie framing for children); the excluded list names it.
    Water is its own metric and averages over its logged days.
    """
    kid = bool(profile and profile.kid_mode)
    rows = session.exec(
        select(FoodEntry)
        .where(FoodEntry.user_id == user, FoodEntry.day >= since, FoodEntry.day <= today)
        .order_by(FoodEntry.day.asc())
    ).all()
    by_day: dict[str, dict[str, float]] = {}
    for row in rows:
        factor = max(0.0, row.servings)
        bucket = by_day.setdefault(
            row.day,
            {"calories": 0.0, "protein_g": 0.0, "carbs_g": 0.0, "fat_g": 0.0, "fiber_g": 0.0},
        )
        bucket["calories"] += row.calories * factor
        bucket["protein_g"] += row.protein_g * factor
        bucket["carbs_g"] += row.carbs_g * factor
        bucket["fat_g"] += row.fat_g * factor
        bucket["fiber_g"] += (row.fiber_g or 0.0) * factor

    water_rows = _metric_rows(session, user, "water", since, today)
    water_by_day: dict[str, float] = {}
    for row in water_rows:
        day = _local_day(row.recorded_at)
        water_by_day[day] = water_by_day.get(day, 0.0) + row.value

    def daily_average(field: str) -> float | None:
        values = [day[field] for day in by_day.values()]
        return _mean(values) if values else None

    excluded: list[str] = []
    average_calories = daily_average("calories")
    if kid:
        if average_calories is not None:
            excluded.append("calories")
        average_calories = None

    return {
        "days_logged": len(by_day),
        "average_calories": average_calories,
        "average_protein_g": daily_average("protein_g"),
        "average_carbs_g": daily_average("carbs_g"),
        "average_fat_g": daily_average("fat_g"),
        "average_fiber_g": daily_average("fiber_g"),
        "average_water_ml": _mean(list(water_by_day.values())),
        "water_goal_ml": water_goal,
    }, excluded


def _symptoms(row: CycleLog) -> list[str]:
    try:
        parsed = json.loads(row.symptoms_json or "[]")
    except (TypeError, ValueError):
        return []
    return parsed if isinstance(parsed, list) else []


def _cycle_section(
    session: Session,
    user: str,
    since: str,
    today: str,
) -> dict[str, Any] | None:
    """The cycle data an explicit consent opens: dates, flow, symptoms, BBT.

    The owner's notes are left out, like every other free text. The phase
    estimate is included because it is derived from the logged dates, not
    written by the person.
    """
    settings = session.get(CycleSettings, user)
    if settings is None or not settings.enabled:
        return None
    periods = session.exec(
        select(CyclePeriod)
        .where(
            CyclePeriod.user_id == user,
            CyclePeriod.start_day >= since,
            CyclePeriod.start_day <= today,
        )
        .order_by(CyclePeriod.start_day.asc())
    ).all()
    logs = session.exec(
        select(CycleLog)
        .where(CycleLog.user_id == user, CycleLog.day >= since, CycleLog.day <= today)
        .order_by(CycleLog.day.asc())
    ).all()
    summary = None
    if periods:
        parsed = [
            cycle.Period(
                date.fromisoformat(row.start_day),
                date.fromisoformat(row.end_day) if row.end_day else None,
            )
            for row in periods
        ]
        summary = cycle.summarize(
            parsed,
            date.fromisoformat(today),
            average_cycle_length=settings.average_cycle_length,
            average_period_length=settings.average_period_length,
        )
    return {
        "enabled": True,
        "average_cycle_length": settings.average_cycle_length,
        "average_period_length": settings.average_period_length,
        "periods": [
            {"start_day": row.start_day, "end_day": row.end_day, "flow": row.flow} for row in periods
        ],
        "logs": [
            {
                "day": row.day,
                "symptoms": _symptoms(row),
                "mood": row.mood,
                "energy": row.energy,
                "bbt_c": row.bbt_c,
                "ovulation_test": row.ovulation_test,
            }
            for row in logs
        ],
        "summary": summary,
    }


def build_export(
    session: Session,
    user: str,
    profile: HealthProfile | None,
    consent: ClinicianConsent | None,
    days: int,
) -> dict[str, Any]:
    """The summary behind ``GET /clinician-export``. Consent is already checked."""
    today = date.today().isoformat()
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    sleep_need = profile.sleep_need_minutes if profile and profile.sleep_need_minutes else None
    water_goal = profile.water_goal_ml if profile and profile.water_goal_ml else None

    measurements, excluded = _measurements(session, user, profile, since, today)
    nutrition, nutrition_excluded = _nutrition(session, user, profile, since, today, water_goal)
    excluded.extend(nutrition_excluded)

    cycle_section: dict[str, Any] | None = None
    if consent is not None and consent.consented and consent.include_cycle and can_include_cycle(profile):
        cycle_section = _cycle_section(session, user, since, today)
        if cycle_section is None:
            excluded.append("cycle (tracking is off, so there is none to show)")
    else:
        excluded.append("cycle")

    excluded.extend(["free-text notes", "fasting", "family sharing grants"])
    excluded.sort()

    return {
        "generated_at": utcnow(),
        "user_id": user,
        "window_days": days,
        "first_day": since,
        "last_day": today,
        "profile": {
            "display_name": (profile.display_name if profile else "") or "",
            "birth_year": profile.birth_year if profile else None,
            "age_years": _age_years(profile),
            "sex": profile.sex if profile else None,
            "height_cm": profile.height_cm if profile else None,
            "activity_level": profile.activity_level if profile else None,
            "goal": profile.goal if profile else None,
            "units": profile.units if profile else None,
            "kid_mode": bool(profile and profile.kid_mode),
        },
        "measurements": measurements,
        "sleep": _sleep(session, user, sleep_need, today),
        "checkins": _checkins(session, user, since, today),
        "nutrition": nutrition,
        "cycle": cycle_section,
        "excluded": excluded,
    }
