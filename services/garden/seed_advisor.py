"""Zone-aware seed planting advisor for Jarvis Garden (Phase 9).

Provides USDA-zone/frost-aware "Start Now / Sow Next" suggestions from owned
seed packets and recommends new cultivars to try based on zone suitability,
flavor preferences, meal-plan frequency, and nutrition goals.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

from sqlmodel import Session, select

from services.garden import clock
from services.garden.models import (
    GardenProfile,
    HarvestLog,
    Location,
    Plant,
    SeedPacket,
    SeedStart,
)
from services.garden.planner import (
    _parse_mmdd,
    add_days,
    add_weeks,
    planting_milestones,
    zone_number,
)
from services.garden.plant_seed import PlantSeed
from services.garden.seed_retailer import compute_viability_estimate

log = logging.getLogger("garden.seed_advisor")

# Valid sowing methods
SOWING_METHODS = ("indoor_tray", "winter_sow", "direct_sow")

# Stage progression order
STAGE_ORDER = (
    "sown",
    "germinating",
    "sprouted",
    "true_leaves",
    "potted_up",
    "hardening_off",
    "transplanted",
    "failed",
)

# Zone fit categories
ZONE_FIT_LABELS = {
    "ideal": "Ideal for your zone",
    "needs_indoor_start": "Needs indoor start in your zone",
    "short_season_risk": "Short season risk -- start early",
    "heat_risk": "Heat risk -- provide shade/cooling",
    "zone_stretch": "Zone stretch -- may need extra care",
}


def _today_iso() -> str:
    # The household's day, not the server's UTC day (see services.garden.clock).
    return clock.today_iso()


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except (ValueError, TypeError):
        return None


def _days_between(start: str | None, end: str | None) -> int | None:
    """Days between two ISO date strings."""
    s = _parse_iso_date(start)
    e = _parse_iso_date(end)
    if s and e:
        return (e - s).days
    return None


def _profile_zone_and_frost(session: Session) -> tuple[str | None, str | None, str | None]:
    """Get household's hardiness zone and frost dates."""
    profile = session.get(GardenProfile, "household")
    if not profile:
        return None, None, None
    return profile.hardiness_zone, profile.last_spring_frost_mmdd, profile.first_fall_frost_mmdd


def _zone_fit_for_species(
    species: dict,
    household_zone: str | None,
    spring_frost: str | None,
    fall_frost: str | None,
) -> dict[str, Any]:
    """Evaluate how well a species fits the household's zone and season."""
    if not household_zone:
        return {"fit": "unknown", "reasons": ["Household zone not configured"]}

    zone_num = zone_number(household_zone)
    if zone_num == 0:
        return {"fit": "unknown", "reasons": ["Invalid zone"]}

    sp_min = species.get("usda_zone_min")
    sp_max = species.get("usda_zone_max")
    dtm = species.get("days_to_maturity")
    frost_tol = species.get("frost_tolerance")

    reasons: list[str] = []
    fit = "ideal"

    # Check zone range
    if sp_min is not None and sp_max is not None:
        if zone_num < sp_min:
            fit = "zone_stretch"
            reasons.append(f"Zone {household_zone} is colder than preferred minimum (zone {sp_min})")
        elif zone_num > sp_max:
            fit = "heat_risk"
            reasons.append(f"Zone {household_zone} is hotter than preferred maximum (zone {sp_max})")
    else:
        reasons.append("Species has no USDA zone data in catalog")

    # Check season length vs days to maturity
    if dtm and spring_frost and fall_frost:
        spring = _parse_iso_date(f"2024-{spring_frost}")
        fall = _parse_iso_date(f"2024-{fall_frost}")
        if fall and spring and fall < spring:
            # Southern-hemisphere profiles store season-relative frost dates
            # (spring frost ends in the second half of the calendar year), so
            # fall can fall numerically before spring; measure the season
            # across the year boundary instead of reporting a negative season.
            fall = _parse_iso_date(f"2025-{fall_frost}")
        if spring and fall:
            season_days = (fall - spring).days
            if dtm > season_days:
                if fit == "ideal":
                    fit = "short_season_risk"
                reasons.append(f"Days to maturity ({dtm}) exceeds frost-free season ({season_days} days)")

    # Frost tolerance check
    if frost_tol == "tender" and zone_num <= 5:
        if fit == "ideal":
            fit = "needs_indoor_start"
        reasons.append("Tender crop -- needs indoor start or season extension in this zone")

    return {
        "fit": fit,
        "fit_label": ZONE_FIT_LABELS.get(fit, fit),
        "reasons": reasons,
        "zone_min": sp_min,
        "zone_max": sp_max,
        "days_to_maturity": dtm,
        "frost_tolerance": frost_tol,
    }


# Module constants for default sowing window lengths (days)
DEFAULT_INDOOR_TRAY_WINDOW_DAYS = 21
DEFAULT_DIRECT_SOW_WINDOW_DAYS = 21
WINTER_SOW_START_WEEKS_BEFORE = 8
WINTER_SOW_END_WEEKS_BEFORE = 4


def _in_season(season_start: date, season_end: date, day: date) -> date | None:
    """Place ``day`` (a year-agnostic MM-DD date) on the season's time line.

    The season runs from the spring frost to the following fall frost, which
    can cross the calendar year (southern hemisphere). Returns the day moved
    into the season, or None when it lies outside the frost-free season.
    """
    # Try years around the season: the day may fall in the start year, the
    # end year (southern hemisphere / cross-new-year seasons), or one year
    # earlier (a window that began before the spring frost).
    for year in (season_start.year, season_end.year, season_start.year - 1, season_start.year + 1):
        try:
            candidate = day.replace(year=year)
        except ValueError:  # Feb 29 meeting a non-leap year
            candidate = day.replace(year=year, day=28)
        if season_start <= candidate <= season_end:
            return candidate
    return None


def _compute_sowing_window(
    species: dict,
    spring_frost_mmdd: str | None,
    fall_frost_mmdd: str | None,
    method: str,
) -> tuple[str | None, str | None]:
    """Compute the ideal sowing window for a species/method combo.

    Returns (start_mmdd, end_mmdd). The window may wrap the year boundary
    (e.g. 12-15 to 01-15 for zones 9-11); callers must use _is_in_sowing_window
    which handles wrap correctly.

    Logic:
    - indoor_tray: uses species' seed_start_weeks_before_last_frost as the window
      start; window extends DEFAULT_INDOOR_TRAY_WINDOW_DAYS days forward.
    - direct_sow: uses species' direct_sow_weeks_before_last_frost as the window
      start; window extends DEFAULT_DIRECT_SOW_WINDOW_DAYS days forward.
    - winter_sow: fixed 8 to 4 weeks before last spring frost.
    - End is capped at fall_frost minus days_to_maturity when both are known.
    """
    if not spring_frost_mmdd:
        return None, None

    milestones = planting_milestones(species, spring_frost_mmdd, fall_frost_mmdd)

    # Find the relevant milestone date for this method
    window_start_mmdd: str | None = None
    for m in milestones:
        stage = m.get("stage", "").lower()
        if method == "indoor_tray" and "start seeds" in stage.lower():
            window_start_mmdd = m.get("mmdd")
            break
        if method == "direct_sow" and "direct sow" in stage.lower():
            window_start_mmdd = m.get("mmdd")
            break
        if method == "winter_sow" and "direct sow" in stage.lower():
            # For winter_sow we don't use the milestone; we compute 8-4 weeks before frost
            break

    if method == "winter_sow":
        # Winter sow: 8 to 4 weeks before last spring frost
        window_start_mmdd = add_weeks(spring_frost_mmdd, -WINTER_SOW_START_WEEKS_BEFORE)
        window_end_mmdd = add_weeks(spring_frost_mmdd, -WINTER_SOW_END_WEEKS_BEFORE)
        return window_start_mmdd, window_end_mmdd

    if not window_start_mmdd:
        return None, None

    # For indoor_tray and direct_sow: window is start date + default window days
    window_end_mmdd = add_days(window_start_mmdd, DEFAULT_INDOOR_TRAY_WINDOW_DAYS if method == "indoor_tray" else DEFAULT_DIRECT_SOW_WINDOW_DAYS)

    # Cap the end at fall_frost minus days_to_maturity when both are known.
    # The cap is compared on the season's own time line (spring frost -> the
    # following fall frost), not the calendar year: a crop whose cap lands
    # before the window start simply cannot ripen, so there is no window.
    # This is also right for southern-hemisphere seasons and windows across
    # the new year.
    # Indoor starts keep their window (brief point 8): the indoor sowing window
    # is based on when to start seeds before spring frost, not on fall frost.
    if fall_frost_mmdd and method != "indoor_tray":
        try:
            dtm = int(species.get("days_to_maturity")) if species.get("days_to_maturity") is not None else None
        except (ValueError, TypeError):
            dtm = None
        if dtm is not None and dtm > 0:
            season_year = 2024
            season = _parse_mmdd(spring_frost_mmdd)
            fall = _parse_mmdd(fall_frost_mmdd)
            if season and fall and fall <= season:
                fall = fall.replace(year=season_year + 1)  # southern hemisphere: fall frost is in the next calendar year
            cap = add_days(fall_frost_mmdd, -dtm)
            cap_date = _parse_mmdd(cap)
            start_ref = _parse_mmdd(window_start_mmdd)
            end_ref = _parse_mmdd(window_end_mmdd)
            if season and fall and cap_date and start_ref and end_ref:
                # Place the cap on the season time line (spring frost -> fall frost).
                cap_in_season = _in_season(season, fall, cap_date)
                start_in_season = _in_season(season, fall, start_ref)
                end_in_season = _in_season(season, fall, end_ref)
                # The window start may be before the spring frost (normal for
                # direct-sow starts relative to last frost). Place it on the
                # closest year around the season for comparison.
                if start_in_season is None:
                    for year in (season.year, fall.year, season.year - 1):
                        try:
                            cand = start_ref.replace(year=year)
                        except ValueError:
                            cand = start_ref.replace(year=year, day=28)
                        if (fall - cand).days >= 0 and (fall - cand).days <= 270:
                            start_in_season = cand
                            break
                if end_in_season is None and start_in_season is not None:
                    for year in (season.year, fall.year, season.year - 1):
                        try:
                            cand = end_ref.replace(year=year)
                        except ValueError:
                            cand = end_ref.replace(year=year, day=28)
                        if cand >= start_in_season and (fall - cand).days >= -30:
                            end_in_season = cand
                            break
                if start_in_season is not None:
                    if cap_in_season is None or cap_in_season <= start_in_season:
                        # The crop cannot ripen before the first fall frost: no
                        # window at all (the old code wrongly bumped the cap into
                        # next year and offered the crop anyway).
                        return None, None
                    if end_in_season is not None and cap_in_season < end_in_season:
                        window_end_mmdd = cap_in_season.strftime("%m-%d")

    return window_start_mmdd, window_end_mmdd


def _is_in_sowing_window(
    sow_start_mmdd: str | None,
    sow_end_mmdd: str | None,
    today: date,
) -> bool:
    """Check if today falls within the sowing window.

    A window whose end falls before its start wraps the year boundary (zone
    9-11 profiles, e.g. 12-15 -> 01-15); today is then in the window when it
    is on either side of the new year.
    """
    if not sow_start_mmdd:
        return False
    start = _parse_iso_date(f"{today.year}-{sow_start_mmdd}")
    end = _parse_iso_date(f"{today.year}-{sow_end_mmdd}") if sow_end_mmdd else start
    if not start:
        return False
    if not end:
        end = start
    if end < start:
        # Window wraps the year boundary (e.g. 12-21 -> 01-11).
        # Compare month-day strings so the wrap-around is handled correctly:
        # today is in the window if its MM-DD is >= start MM-DD OR <= end MM-DD.
        today_md = f"{today.month:02d}-{today.day:02d}"
        return today_md >= sow_start_mmdd or today_md <= sow_end_mmdd
    return start <= today <= end


def get_owned_seed_packets(session: Session) -> Sequence[SeedPacket]:
    """Get all non-wishlisted seed packets the household owns."""
    return session.exec(
        select(SeedPacket).where(SeedPacket.wishlisted == False)  # noqa: E712
    ).all()


def get_active_seed_starts(session: Session) -> Sequence[SeedStart]:
    """Get all seed starts that haven't been transplanted or failed."""
    return session.exec(
        select(SeedStart).where(SeedStart.stage.notin_(("transplanted", "failed")))  # type: ignore[attr-defined]
    ).all()


def get_sow_now_suggestions(
    session: Session,
    seed: PlantSeed,
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Get 'Start Now' suggestions from owned seed packets.

    Returns packets that are in their optimal sowing window right now,
    based on the household's zone and frost dates.
    """
    household_zone, spring_frost, fall_frost = _profile_zone_and_frost(session)
    if not household_zone or not spring_frost:
        return []

    today = clock.today()
    packets = get_owned_seed_packets(session)
    active_starts = get_active_seed_starts(session)

    # Track which packets already have active starts
    started_packet_ids = {s.seed_packet_id for s in active_starts if s.seed_packet_id}

    suggestions: list[dict] = []

    for packet in packets:
        if packet.id in started_packet_ids:
            continue  # already started this packet

        species = seed.get(packet.species_ref) if seed.present else None
        if not species:
            continue

        # Determine best sowing method for this species/zone
        zone_fit = _zone_fit_for_species(species, household_zone, spring_frost, fall_frost)

        # Recommend method based on zone fit
        if zone_fit["fit"] in ("needs_indoor_start", "zone_stretch", "short_season_risk"):
            recommended_method = "indoor_tray"
        elif species.get("category") in ("vegetable", "fruit") and species.get("frost_tolerance") in ("hardy", "half_hardy"):
            recommended_method = "direct_sow"
        else:
            recommended_method = "indoor_tray"

        sow_start, sow_end = _compute_sowing_window(species, spring_frost, fall_frost, recommended_method)
        in_window = _is_in_sowing_window(sow_start, sow_end, today)

        if in_window:
            viability_pct, viability_status = compute_viability_estimate(
                species_ref=packet.species_ref,
                lot_year=packet.lot_year,
                viability_test_pct=packet.viability_test_pct,
                viability_tested_at=packet.viability_tested_at,
            )
            suggestions.append({
                "seed_packet_id": packet.id,
                "cultivar_name": packet.cultivar_name,
                "species_ref": packet.species_ref,
                "common_name": species.get("common_name"),
                "category": species.get("category"),
                "recommended_method": recommended_method,
                "sow_window_start_mmdd": sow_start,
                "sow_window_end_mmdd": sow_end,
                "zone_fit": zone_fit["fit"],
                "zone_fit_label": zone_fit["fit_label"],
                "zone_fit_reasons": zone_fit["reasons"],
                "days_to_maturity": species.get("days_to_maturity"),
                "packet_seeds_remaining": packet.seeds_remaining,
                "viability_estimate_pct": viability_pct,
                "viability_status": viability_status,
                "urgency": "now",
            })

    # Sort by urgency and zone fit
    fit_priority = {"ideal": 0, "needs_indoor_start": 1, "short_season_risk": 2, "heat_risk": 3, "zone_stretch": 4}
    suggestions.sort(key=lambda s: (fit_priority.get(s["zone_fit"], 99), s["cultivar_name"]))

    return suggestions[:limit]


def get_sow_next_suggestions(
    session: Session,
    seed: PlantSeed,
    *,
    weeks_ahead: int = 4,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Get 'Sow Next' suggestions -- packets coming into their window soon."""
    household_zone, spring_frost, fall_frost = _profile_zone_and_frost(session)
    if not household_zone or not spring_frost:
        return []

    today = clock.today()

    packets = get_owned_seed_packets(session)
    active_starts = get_active_seed_starts(session)
    started_packet_ids = {s.seed_packet_id for s in active_starts if s.seed_packet_id}

    suggestions: list[dict] = []

    for packet in packets:
        if packet.id in started_packet_ids:
            continue

        species = seed.get(packet.species_ref) if seed.present else None
        if not species:
            continue

        zone_fit = _zone_fit_for_species(species, household_zone, spring_frost, fall_frost)

        if zone_fit["fit"] in ("needs_indoor_start", "zone_stretch", "short_season_risk"):
            recommended_method = "indoor_tray"
        elif species.get("category") in ("vegetable", "fruit") and species.get("frost_tolerance") in ("hardy", "half_hardy"):
            recommended_method = "direct_sow"
        else:
            recommended_method = "indoor_tray"

        sow_start, sow_end = _compute_sowing_window(species, spring_frost, fall_frost, recommended_method)
        if not sow_start:
            continue

        start_date = _parse_iso_date(f"{today.year}-{sow_start}")
        if not start_date:
            continue

        days_until = (start_date - today).days
        if days_until < 0:
            # This year's window start has passed; the window belongs to next
            # year's season (windows wrap the year boundary in zones 9-11).
            try:
                start_date = start_date.replace(year=today.year + 1)
            except ValueError:  # Feb 29 meeting a non-leap year
                start_date = start_date.replace(year=today.year + 1, day=28)
            days_until = (start_date - today).days
        if 0 < days_until <= weeks_ahead * 7:
            viability_pct, viability_status = compute_viability_estimate(
                species_ref=packet.species_ref,
                lot_year=packet.lot_year,
                viability_test_pct=packet.viability_test_pct,
                viability_tested_at=packet.viability_tested_at,
            )
            suggestions.append({
                "seed_packet_id": packet.id,
                "cultivar_name": packet.cultivar_name,
                "species_ref": packet.species_ref,
                "common_name": species.get("common_name"),
                "category": species.get("category"),
                "recommended_method": recommended_method,
                "sow_window_start_mmdd": sow_start,
                "sow_window_end_mmdd": sow_end,
                "days_until_window": days_until,
                "zone_fit": zone_fit["fit"],
                "zone_fit_label": zone_fit["fit_label"],
                "zone_fit_reasons": zone_fit["reasons"],
                "days_to_maturity": species.get("days_to_maturity"),
                "packet_seeds_remaining": packet.seeds_remaining,
                "viability_estimate_pct": viability_pct,
                "viability_status": viability_status,
                "urgency": "soon",
            })

    suggestions.sort(key=lambda s: (s["days_until_window"], s["cultivar_name"]))
    return suggestions[:limit]


def get_new_cultivar_recommendations(
    session: Session,
    seed: PlantSeed,
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Recommend new cultivars to try based on zone suitability and preferences.

    Considers:
    - Zone suitability (ideal fits first)
    - Categories the household grows (from existing plants/seed packets)
    - Flavor profiles from highly-rated harvests
    - Meal plan frequency (crops used often in meal plans)
    """
    household_zone, spring_frost, fall_frost = _profile_zone_and_frost(session)
    if not household_zone:
        return []

    # Get categories household currently grows
    grown_categories: set[str] = set()
    plants = session.exec(select(Plant).where(Plant.status == "active")).all()
    for p in plants:
        grown_categories.add(p.category)

    packets = get_owned_seed_packets(session)
    for packet in packets:
        if seed.present:
            species = seed.get(packet.species_ref)
            if species and species.get("category"):
                grown_categories.add(species["category"])

    # Get flavor preferences from harvest taste ratings
    harvests = session.exec(
        select(HarvestLog)
        .where(HarvestLog.taste_rating.is_not(None))  # type: ignore[attr-defined]
        .order_by(HarvestLog.harvested_at.desc())
        .limit(50)
    ).all()

    flavor_prefs: dict[str, int] = {}
    for h in harvests:
        if h.taste_rating and h.taste_rating >= 4:
            plant = session.get(Plant, h.plant_id)
            if plant:
                species = seed.get(plant.species_ref) if seed.present else None
                if species:
                    flavor_json = species.get("flavor_profile_json")
                    if flavor_json:
                        try:
                            flavors = json.loads(flavor_json)
                            if isinstance(flavors, list):
                                for f in flavors:
                                    flavor_prefs[f] = flavor_prefs.get(f, 0) + h.taste_rating
                        except (json.JSONDecodeError, TypeError):
                            pass

    # Score all species in the seed catalog
    scored: list[dict] = []
    if seed.present:
        for cat in ("vegetable", "fruit", "herb", "flower"):
            species_list = seed.list_by_category(cat, limit=200, usda_zone=zone_number(household_zone))
            for sp in species_list:
                sp_key = sp.get("key")
                if not sp_key:
                    continue

                # Skip if already owned
                if any(p.species_ref == sp_key for p in packets):
                    continue

                zone_fit = _zone_fit_for_species(sp, household_zone, spring_frost, fall_frost)
                if zone_fit["fit"] in ("zone_stretch",):
                    continue  # skip poor fits for recommendations

                score = 0
                reasons: list[str] = []

                # Zone fit bonus
                if zone_fit["fit"] == "ideal":
                    score += 10
                    reasons.append("Ideal for your zone")
                elif zone_fit["fit"] == "needs_indoor_start":
                    score += 5
                    reasons.append("Can grow with indoor start")

                # Category match
                if sp.get("category") in grown_categories:
                    score += 5
                    reasons.append(f"You grow {sp.get('category')}s")

                # Flavor match
                flavor_json = sp.get("flavor_profile_json")
                if flavor_json:
                    try:
                        flavors = json.loads(flavor_json)
                        if isinstance(flavors, list):
                            for f in flavors:
                                if f in flavor_prefs:
                                    score += flavor_prefs[f]
                                    reasons.append(f"Matches your {f} preference")
                    except (json.JSONDecodeError, TypeError):
                        pass

                if score > 0:
                    scored.append({
                        "species_ref": sp_key,
                        "common_name": sp.get("common_name"),
                        "scientific_name": sp.get("scientific_name"),
                        "category": sp.get("category"),
                        "zone_fit": zone_fit["fit"],
                        "zone_fit_label": zone_fit["fit_label"],
                        "reasons": reasons[:3],
                        "score": score,
                        "days_to_maturity": sp.get("days_to_maturity"),
                        "usda_zone_min": sp.get("usda_zone_min"),
                        "usda_zone_max": sp.get("usda_zone_max"),
                        "flavor_profile": json.loads(flavor_json) if flavor_json else None,
                        "culinary_uses": json.loads(sp.get("culinary_uses_json")) if sp.get("culinary_uses_json") else None,
                    })

    scored.sort(key=lambda s: (-s["score"], s["common_name"] or ""))
    return scored[:limit]


def get_advisor_summary(session: Session, seed: PlantSeed) -> dict[str, Any]:
    """Get a complete advisor summary for the dashboard."""
    household_zone, spring_frost, fall_frost = _profile_zone_and_frost(session)

    sow_now = get_sow_now_suggestions(session, seed, limit=5)
    sow_next = get_sow_next_suggestions(session, seed, limit=5)
    new_cultivars = get_new_cultivar_recommendations(session, seed, limit=5)

    active_starts = get_active_seed_starts(session)
    active_by_stage: dict[str, int] = {}
    for s in active_starts:
        active_by_stage[s.stage] = active_by_stage.get(s.stage, 0) + 1

    return {
        "household_zone": household_zone,
        "last_spring_frost_mmdd": spring_frost,
        "first_fall_frost_mmdd": fall_frost,
        "sow_now": sow_now,
        "sow_next": sow_next,
        "new_cultivar_recommendations": new_cultivars,
        "active_starts_by_stage": active_by_stage,
        "total_active_starts": len(active_starts),
        "zone_configured": household_zone is not None,
        "frost_dates_configured": spring_frost is not None and fall_frost is not None,
    }


def create_seed_start(
    session: Session,
    seed_packet_id: str | None,
    location_id: str | None,
    sowed_date: str,
    method: str,
    seeds_sown: int,
    medium: str | None = None,
    heat_mat: bool = False,
    grow_light: bool = False,
    humidity_dome: bool = False,
    expected_germ_start: str | None = None,
    expected_germ_end: str | None = None,
    notes: str | None = None,
) -> SeedStart:
    """Create a new seed start batch.

    If linked to a seed packet, decrement seeds_remaining by seeds_sown
    (never below 0) in the same transaction.
    """
    row = SeedStart(
        seed_packet_id=seed_packet_id,
        location_id=location_id,
        sowed_date=sowed_date,
        method=method,
        seeds_sown=seeds_sown,
        medium=medium,
        heat_mat=heat_mat,
        grow_light=grow_light,
        humidity_dome=humidity_dome,
        expected_germ_start=expected_germ_start,
        expected_germ_end=expected_germ_end,
        notes=notes,
        stage="sown",
    )
    session.add(row)

    # Decrement seeds_remaining on the packet (if any) in the same commit
    if seed_packet_id:
        packet = session.get(SeedPacket, seed_packet_id)
        if packet:
            # Record what was really taken: the packet is clamped at 0, so the
            # remaining count alone cannot say how much to give back later.
            actual = min(seeds_sown, max(0, packet.seeds_remaining))
            row.seeds_from_packet = actual
            packet.seeds_remaining = max(0, packet.seeds_remaining - actual)
            packet.updated_at = datetime.now(UTC).isoformat()
            session.add(packet)
            session.add(row)

    session.commit()
    session.refresh(row)
    return row


def advance_seed_start_stage(session: Session, start_id: str, new_stage: str) -> SeedStart | None:
    """Advance a seed start to a new stage with automatic date stamping."""
    if new_stage not in STAGE_ORDER:
        raise ValueError(f"Invalid stage: {new_stage}")

    row = session.get(SeedStart, start_id)
    if not row:
        return None

    today = _today_iso()
    current_idx = STAGE_ORDER.index(row.stage) if row.stage in STAGE_ORDER else 0
    new_idx = STAGE_ORDER.index(new_stage)

    # Only allow forward progression (or same stage)
    if new_idx < current_idx:
        raise ValueError(f"Cannot move backwards from {row.stage} to {new_stage}")

    row.stage = new_stage

    # Auto-stamp dates based on stage. Each column is owned by its own stage, so
    # they are stamped independently: a jump straight to potted_up still records
    # the pot-up date. first_sprout_date is only stamped when the batch really
    # reaches 'sprouted' -- inventing it for a jump past that stage would make
    # the germination days wrong.
    if new_stage == "sprouted" and not row.first_sprout_date:
        row.first_sprout_date = today
    if new_stage == "potted_up" and not row.potted_up_date:
        row.potted_up_date = today
    if new_stage == "hardening_off" and not row.harden_off_start:
        row.harden_off_start = today
    if new_stage == "transplanted" and not row.transplanted_date:
        row.transplanted_date = today

    row.updated_at = datetime.now(UTC).isoformat()
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def promote_seed_start_to_plant(
    session: Session,
    start_id: str,
    plant_data: dict,
) -> tuple[Plant, SeedStart]:
    """Promote a transplanted seed start to a Plant row.

    The seed start is marked as 'transplanted' and linked to the new plant.
    If already promoted, returns the existing plant (idempotent) or raises
    an error if called with conflicting data.
    """
    start = session.get(SeedStart, start_id)
    if not start:
        raise ValueError("Seed start not found")

    # Check if already promoted
    if start.plant_id:
        # Already promoted - return the existing plant (idempotent)
        plant = session.get(Plant, start.plant_id)
        if plant:
            return plant, start
        # Orphaned plant_id - fall through to re-promote

    if start.stage == "failed":
        raise ValueError("This batch was marked failed and cannot be promoted to a plant.")

    if start.stage != "transplanted":
        # Auto-advance to transplanted if not already. advance_seed_start_stage
        # commits, but the whole promote must be one transaction: roll this
        # stage change into the same commit as the plant below.
        start.stage = "transplanted"
        if not start.transplanted_date:
            start.transplanted_date = _today_iso()
        start.updated_at = datetime.now(UTC).isoformat()
        session.add(start)

    # Create the plant and link the batch in ONE commit: a crash between two
    # commits used to leave a plant nobody pointed at, and a retry made a
    # second plant.
    plant = Plant(**plant_data)
    session.add(plant)

    start.plant_id = plant.id
    start.stage = "transplanted"
    if not start.transplanted_date:
        start.transplanted_date = _today_iso()
    start.updated_at = datetime.now(UTC).isoformat()
    session.add(start)
    session.commit()
    session.refresh(start)
    session.refresh(plant)

    return plant, start


def compute_germination_stats(session: Session, start_id: str) -> dict[str, Any]:
    """Compute actual vs expected germination stats for a seed start."""
    start = session.get(SeedStart, start_id)
    if not start:
        return {}

    stats: dict[str, Any] = {}

    # Actual germination rate
    if start.seeds_sown > 0:
        stats["germination_rate_pct"] = round(start.sprouted_count / start.seeds_sown * 100, 1)
    else:
        stats["germination_rate_pct"] = None

    # Actual days to germination
    if start.first_sprout_date and start.sowed_date:
        stats["actual_germ_days"] = _days_between(start.sowed_date, start.first_sprout_date)
    else:
        stats["actual_germ_days"] = None

    # Expected germination days from packet/species
    if start.expected_germ_start and start.sowed_date:
        stats["expected_germ_days_min"] = _days_between(start.sowed_date, start.expected_germ_start)
    else:
        stats["expected_germ_days_min"] = None

    if start.expected_germ_end and start.sowed_date:
        stats["expected_germ_days_max"] = _days_between(start.sowed_date, start.expected_germ_end)
    else:
        stats["expected_germ_days_max"] = None

    # Expected range from seed packet if not set on start
    if stats["expected_germ_days_min"] is None and start.seed_packet_id:
        packet = session.get(SeedPacket, start.seed_packet_id)
        if packet and packet.germ_days_min:
            stats["expected_germ_days_min"] = packet.germ_days_min
        if packet and packet.germ_days_max:
            stats["expected_germ_days_max"] = packet.germ_days_max

    return stats


def _seed_species(session: Session, species_ref: str | None) -> dict | None:
    """The catalog row for a species_ref, or None when there is none."""
    if not species_ref:
        return None
    try:
        from services.garden.main import _seed

        return _seed().get(species_ref) if _seed().present else None
    except Exception:  # no catalog in this environment; names stay None
        return None


def seed_start_to_out(start: SeedStart, session: Session | None = None) -> dict[str, Any]:
    """Convert a SeedStart row to the output format with computed fields."""
    data = {
        "id": start.id,
        "seed_packet_id": start.seed_packet_id,
        "plant_id": start.plant_id,
        "location_id": start.location_id,
        "sowed_date": start.sowed_date,
        "method": start.method,
        "seeds_sown": start.seeds_sown,
        "seeds_from_packet": start.seeds_from_packet,
        "medium": start.medium,
        "heat_mat": start.heat_mat,
        "grow_light": start.grow_light,
        "humidity_dome": start.humidity_dome,
        "expected_germ_start": start.expected_germ_start,
        "expected_germ_end": start.expected_germ_end,
        "first_sprout_date": start.first_sprout_date,
        "sprouted_count": start.sprouted_count,
        "potted_up_date": start.potted_up_date,
        "harden_off_start": start.harden_off_start,
        "transplanted_date": start.transplanted_date,
        "stage": start.stage,
        "notes": start.notes,
        "created_at": start.created_at,
        "updated_at": start.updated_at,
    }

    # Add computed germination stats
    stats = compute_germination_stats(session, start.id) if session else {}
    data["germination_rate_pct"] = stats.get("germination_rate_pct")
    data["actual_germ_days"] = stats.get("actual_germ_days")
    data["expected_germ_days_min"] = stats.get("expected_germ_days_min")
    data["expected_germ_days_max"] = stats.get("expected_germ_days_max")

    # Names for the screen, so cards say the cultivar and plant instead of an id
    # (brief point 10). "Home-saved" stays a screen concern for batches with no packet.
    if session:
        location_name = None
        if start.location_id:
            loc = session.get(Location, start.location_id)
            location_name = loc.name if loc else None
        cultivar = None
        plant_name = None
        packet_species_ref = None
        packet_category = None
        packet = session.get(SeedPacket, start.seed_packet_id) if start.seed_packet_id else None
        if packet:
            cultivar = packet.cultivar_name
            packet_species_ref = packet.species_ref
        species = _seed_species(session, packet_species_ref or None)
        if species:
            packet_category = species.get("category")
            plant_name = species.get("common_name") or species.get("name")
        if cultivar and plant_name and cultivar != plant_name:
            data["batch_title"] = f"{cultivar} {plant_name}"
        elif cultivar or plant_name:
            data["batch_title"] = cultivar or plant_name
        else:
            data["batch_title"] = None
        data["cultivar_name"] = cultivar
        data["plant_name"] = plant_name
        data["packet_category"] = packet_category
        data["packet_species_ref"] = packet_species_ref
        data["location_name"] = location_name

    return data
