"""Herbal remedy guide, harvest-window logic and herbal batch tracking.

Everything here is **data-driven**: the remedy catalog, safety copy, seed
suggestions and preparation instructions live in ``herbal_remedies.json`` next
to this module. This module joins them to what the household is actually
growing or storing.

Herbal batches
--------------
Household herbal preparations are tracked in the ``herbal_batches`` table
(SQLModel table ``HerbalBatch``). A batch records what was made, how much, and
where it is stored. ``method`` values map to the preparation methods in the
catalog JSON (``tea``, ``tincture``, ``syrup``, ``infused_oil``, ``salve``,
``oxymel``, ``glycerite``).

Harvest windows
---------------
Each herb entry in the catalog carries a ``harvest_window`` with
``peak_start_mmdd`` and ``peak_end_mmdd``. The ``harvest_window_status``
function tells the UI whether an herb is currently in its peak window,
approaching, past peak, or perennially available.

Remedy suggestions
------------------
``suggest_remedies`` matches the household's growing herbs (by ``species_ref``
and ``nickname``) and stored herbal batches to the remedy catalog, returning
preparations that are feasible with what the household already has.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date
from functools import lru_cache
from pathlib import Path

from sqlmodel import Session, select

from services.garden import clock
from services.garden.models import (
    HerbalBatch,
    HerbalBatchIn,  # noqa: F401 - re-exported for public API
    HerbalBatchOut,
    HerbalBatchPatch,  # noqa: F401 - re-exported for public API
    HerbalBatchUseIn,  # noqa: F401 - re-exported for public API
    Plant,
    utcnow,
)

log = logging.getLogger("garden.herbal_guide")

CATALOG_PATH = Path(__file__).with_name("herbal_remedies.json")

#: Harvest window status values.
WINDOW_NOW = "now"
WINDOW_APPROACHING = "approaching"
WINDOW_PASSED = "passed"
WINDOW_FUTURE = "future"
WINDOW_NEVER = "never"

#: How many days before the peak start the window is considered "approaching".
APPROACHING_DAYS = 14

#: Months the herb is considered "never" (perennial, no meaningful window).
#: Not used directly - perennials just have a window that effectively spans
#: the growing season.


def _today_mmdd() -> tuple[int, int]:
    """Today's month and day as (mm, dd) in the household timezone."""
    today = clock.today()
    return (today.month, today.day)


def _mmdd_to_dayofyear(mm: int, dd: int) -> int:
    """Convert a month/day pair to day-of-year (1-366) using the household's current year."""
    today = clock.today()
    return date(today.year, mm, dd).timetuple().tm_yday


def _parse_mmdd(value: str | None) -> tuple[int, int] | None:
    """Parse ``'MM-DD'`` to (month, day), or None if absent/invalid.

    Validates that the date is a real calendar date (e.g., rejects Feb 30).
    """
    if not value:
        return None
    try:
        parts = str(value).split("-")
        if len(parts) != 2:
            return None
        mm, dd = int(parts[0]), int(parts[1])
        if not (1 <= mm <= 12 and 1 <= dd <= 31):
            return None
        # Validate it's a real calendar date using a non-leap year (2001).
        # This catches Feb 30, Apr 31, etc.
        date(2001, mm, dd)
        return (mm, dd)
    except (ValueError, TypeError):
        return None


def _day_distance(start_mmdd: tuple[int, int], ref_year: int | None = None) -> int:
    """Days from today to the given month/day in the reference year (household timezone).

    Negative means the date has already passed in the reference year.
    If ref_year is None, uses the current household year.
    """
    today = clock.today()
    year = ref_year or today.year
    try:
        target = date(year, start_mmdd[0], start_mmdd[1])
    except ValueError:
        # Invalid date (shouldn't happen if _parse_mmdd was used) - treat as passed.
        return -1
    delta = (target - today).days
    return delta


def _day_distance_cross_year(start_mmdd: tuple[int, int], end_mmdd: tuple[int, int]) -> tuple[int, int]:
    """Calculate days to peak start and days from peak end, handling cross-year windows.

    Returns (days_to_peak_start, days_since_peak_end) where:
    - days_to_peak_start: positive if in future, 0 if today is start, negative if start passed this cycle
    - days_since_peak_end: positive if end passed, 0 if today is end, negative if before end
    """
    today = clock.today()
    today_doy = today.timetuple().tm_yday
    start_doy = date(today.year, start_mmdd[0], start_mmdd[1]).timetuple().tm_yday
    end_doy = date(today.year, end_mmdd[0], end_mmdd[1]).timetuple().tm_yday

    # Check if window crosses year boundary (e.g., Dec 15 - Mar 15)
    crosses_year = start_doy > end_doy

    if crosses_year:
        # Window spans year end (e.g., Dec 15 to Mar 15)
        # Active: Dec 15 - Dec 31 AND Jan 1 - Mar 15
        if today_doy >= start_doy:
            # We're in the Dec part of the window (Dec 15 - Dec 31)
            days_to_start = 0
            # Days until end (Mar 15 next year): negative means before end
            days_since_end = today_doy - 365 - end_doy
        elif today_doy <= end_doy:
            # We're in the Jan-Mar part of the window (Jan 1 - Mar 15)
            days_to_start = 0
            # Days until end (Mar 15 this year): negative means before end
            days_since_end = today_doy - end_doy
        else:
            # We're between windows (Mar 16 - Dec 14)
            days_to_start = start_doy - today_doy  # positive, days until Dec 15
            days_since_end = today_doy - end_doy  # positive, days since Mar 15
    else:
        # Normal same-year window (e.g., Jun 15 - Aug 15)
        if today_doy < start_doy:
            # Before window
            days_to_start = start_doy - today_doy  # positive, days until start
            days_since_end = today_doy - end_doy  # negative large, days until end (via next year)
        elif today_doy > end_doy:
            # After window
            days_to_start = start_doy - today_doy + 365  # positive, days until next year's start
            days_since_end = today_doy - end_doy  # positive, days since end
        else:
            # In window
            days_to_start = 0
            days_since_end = 0

    return (days_to_start, days_since_end)


@lru_cache(maxsize=1)
def catalog() -> dict:
    """The herbal remedy catalog."""
    with CATALOG_PATH.open(encoding="utf-8") as fh:
        return json.load(fh)


def herb_info(key: str) -> dict | None:
    """One herb's entry from the catalog, or None if unknown."""
    return (catalog().get("herbs") or {}).get(key)


def seed_suggestions() -> list[dict]:
    """Herb seed suggestions from the catalog."""
    return catalog().get("seed_suggestions") or []


def preparation_methods() -> dict:
    """Preparation method descriptions from the catalog."""
    return catalog().get("preparation_methods") or {}


def harvest_window_status(herb_key: str) -> dict:
    """Status of the harvest window for a herb.

    Returns:
        {
            "herb_key": str,
            "common_name": str,
            "status": "now" | "approaching" | "passed" | "future" | "never",
            "part": str,
            "peak_start": str,
            "peak_end": str,
            "description": str,
            "days_to_peak": int,
        }
    """
    herb = herb_info(herb_key)
    if not herb:
        return {
            "herb_key": herb_key,
            "common_name": herb_key,
            "status": "never",
            "part": None,
            "peak_start": None,
            "peak_end": None,
            "description": None,
            "days_to_peak": None,
        }

    window = herb.get("harvest_window") or {}
    part = window.get("part") or herb.get("plant_part")
    start_raw = window.get("peak_start_mmdd") or ""
    end_raw = window.get("peak_end_mmdd") or ""
    description = window.get("description") or ""
    start = _parse_mmdd(start_raw)
    end = _parse_mmdd(end_raw)

    if start and end:
        days_to_start, days_since_end = _day_distance_cross_year(start, end)

        # Determine if this is a cross-year window
        start_doy = date(clock.today().year, start[0], start[1]).timetuple().tm_yday
        end_doy = date(clock.today().year, end[0], end[1]).timetuple().tm_yday
        crosses_year = start_doy > end_doy

        if days_to_start == 0 and days_since_end <= 0:
            # Currently in the window
            status = WINDOW_NOW
            days_to_peak = 0
        elif days_to_start > 0 and days_to_start <= APPROACHING_DAYS and days_since_end < 0:
            # Within the approaching threshold (before window starts)
            status = WINDOW_APPROACHING
            days_to_peak = days_to_start
        elif days_to_start > 0 and days_since_end < 0:
            # Future window but beyond approaching threshold (before window starts)
            status = WINDOW_FUTURE
            days_to_peak = days_to_start
        elif days_since_end > 0 and (not crosses_year or days_to_start > 300):
            # Window has passed (same-year window after end, or cross-year but far into next cycle)
            # For same-year: days_to_start > 300 means next year's window is far away
            # For cross-year between windows: days_to_start < 300, so this branch not taken
            status = WINDOW_PASSED
            days_to_peak = days_since_end
        else:
            # Cross-year window between windows (Mar 16 - Dec 14 for Dec 15 - Mar 15 window)
            # Both days_to_start > 0 and days_since_end > 0, but days_to_start < 300
            status = WINDOW_FUTURE
            days_to_peak = days_to_start
    else:
        status = WINDOW_NEVER
        days_to_peak = None

    return {
        "herb_key": herb_key,
        "common_name": herb.get("common_name") or herb_key,
        "status": status,
        "part": part,
        "peak_start": start_raw,
        "peak_end": end_raw,
        "description": description,
        "days_to_peak": days_to_peak,
    }


def herb_tokens(species_ref: str | None, nickname: str | None) -> set[str]:
    """Words from a plant's species_ref and nickname for matching against the catalog."""
    parts: list[str] = []
    if species_ref:
        parts.append(str(species_ref).replace("_", " "))
    if nickname:
        parts.append(str(nickname))
    if not parts:
        return set()
    import re
    _TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")
    _TOKEN_STOP = frozenset({
        "the", "and", "with", "for", "fresh", "dry", "dried", "common", "bush",
        "pole", "garden", "herb", "herbs", "plant", "plants",
    })
    tokens: set[str] = set()
    for text in parts:
        for part in _TOKEN_SPLIT.split(text.lower()):
            if len(part) >= 3 and part not in _TOKEN_STOP:
                tokens.add(part)
    return tokens


def _word_matches(wanted: str, tokens: set[str]) -> bool:
    """Does a wanted word appear in the tokens, ignoring a trailing plural?"""
    wanted_clean = wanted.lower().strip()
    if not wanted_clean:
        return False
    for token in tokens:
        if token == wanted_clean:
            return True
        if len(token) >= 4 and (token == wanted_clean + "s" or token == wanted_clean + "es"):
            return True
    return False


def suggest_remedies(
    session: Session,
    *,
    max_results: int = 10,
    include_stored: bool = True,
) -> list[dict]:
    """Suggest remedies the household can make with what they have.

    Matches household plants (herbs) and stored herbal batches against the
    remedy catalog. Returns a list of suggested preparations, each with the
    herb name, the preparation method, steps, and safety notes.
    Respects max_results precisely - returns at most max_results suggestions.
    """

    # Collect tokens from growing herbs.
    growing_tokens: set[str] = set()
    growing_herb_keys: set[str] = set()
    plants = session.exec(
        select(Plant).where(
            Plant.category == "herb",
            Plant.status.in_(("active", "harvesting")),
        )
    ).all()
    for plant in plants:
        tokens = herb_tokens(plant.species_ref, plant.nickname)
        growing_tokens |= tokens
        # Also match by species_ref directly.
        species = _resolve_species(session, plant.species_ref)
        if species:
            key = species.get("key") or ""
            if key:
                growing_herb_keys.add(key)

    # Collect tokens from stored herbal batches.
    stored_herb_keys: set[str] = set()
    if include_stored:
        batches = session.exec(
            select(HerbalBatch).where(HerbalBatch.qty_remaining > 0)
        ).all()
        for batch in batches:
            tokens = herb_tokens(batch.herb_key, batch.label)
            growing_tokens |= tokens
            if batch.herb_key:
                stored_herb_keys.add(batch.herb_key)

    all_herb_keys = growing_herb_keys | stored_herb_keys
    matched_herbs: list[dict] = []

    for herb_key, herb_data in (catalog().get("herbs") or {}).items():
        # Direct key match.
        if herb_key in all_herb_keys:
            matched_herbs.append(herb_data)
            continue
        # Token match.
        herb_tokens_set: set[str] = set()
        for token in _TOKEN_SPLIT.split((herb_data.get("common_name") or "").lower()):
            if len(token) >= 3:
                herb_tokens_set.add(token)
        for word in herb_tokens_set:
            if _word_matches(word, growing_tokens) or _word_matches(word, stored_herb_keys):
                matched_herbs.append(herb_data)
                break
        else:
            # Also try matching the herb key against plant tokens.
            for token in herb_tokens_set:
                if token in growing_tokens or token in stored_herb_keys:
                    matched_herbs.append(herb_data)
                    break

    suggestions: list[dict] = []
    for herb_data in matched_herbs:
        herb_key = herb_data.get("key") or ""
        common_name = herb_data.get("common_name") or herb_key
        window = harvest_window_status(herb_key)
        for prep in herb_data.get("preparations") or []:
            if len(suggestions) >= max_results:
                break
            suggestions.append({
                "herb_key": herb_key,
                "common_name": common_name,
                "preparation": prep.get("method") or "",
                "label": prep.get("label") or "",
                "steps": prep.get("steps") or [],
                "traditional_uses": prep.get("traditional_uses") or "",
                "safety": prep.get("safety") or {},
                "shelf_life_days": prep.get("shelf_life_days"),
                "storage": prep.get("storage") or "",
                "harvest_window": window,
                "source": "growing" if herb_key in growing_herb_keys else ("stored" if herb_key in stored_herb_keys else "matched"),
            })
        if len(suggestions) >= max_results:
            break

    return suggestions


def harvest_windows_for_herbs(herb_keys: list[str] | None = None) -> list[dict]:
    """Harvest-window status for one or more herbs.

    If ``herb_keys`` is None, returns windows for all catalogued herbs.
    """
    if herb_keys is None:
        herb_keys = list((catalog().get("herbs") or {}).keys())
    return [harvest_window_status(k) for k in herb_keys]


# --------------------------------------------------------------------------- helpers

_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")


def _resolve_species(session: Session, species_ref: str | None) -> dict | None:
    """Resolve a species_ref to a species dict via the seed DB."""
    if not species_ref:
        return None
    # Reuse the garden seed lookup.
    from services.garden.species_lookup import resolve_species as _resolve_species_seed
    return _resolve_species_seed(session, species_ref)


def use_batch(session: Session, batch_id: str, qty: float) -> HerbalBatchOut | None:
    """Use some of a batch, decrementing qty_remaining."""
    batch = session.get(HerbalBatch, batch_id)
    if batch is None:
        return None
    if qty <= 0:
        return HerbalBatchOut.model_validate(batch)
    if qty > batch.qty_remaining:
        qty = batch.qty_remaining
    batch.qty_remaining -= qty
    batch.updated_at = utcnow()
    session.add(batch)
    session.commit()
    session.refresh(batch)
    return HerbalBatchOut.model_validate(batch)
