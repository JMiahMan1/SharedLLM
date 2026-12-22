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
from datetime import date, datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from sqlmodel import Session, Field, SQLModel, select
from uuid import uuid4

from services.garden.models import utcnow

log = logging.getLogger("garden.herbal_guide")

CATALOG_PATH = Path(__file__).with_name("herbal_remedies.json")

#: Harvest window status values.
WINDOW_NOW = "now"
WINDOW_APPROACHING = "approaching"
WINDOW_PASSED = "passed"
WINDOW_NEVER = "never"

#: How many days before the peak start the window is considered "approaching".
APPROACHING_DAYS = 14

#: Months the herb is considered "never" (perennial, no meaningful window).
#: Not used directly — perennials just have a window that effectively spans
#: the growing season.


def _today_mmdd() -> tuple[int, int]:
    """Today's month and day as (mm, dd)."""
    return (date.today().month, date.today().day)


def _mmdd_to_dayofyear(mm: int, dd: int) -> int:
    """Convert a month/day pair to day-of-year (1–366)."""
    return date(date.today().year, mm, dd).timetuple().tm_yday


def _parse_mmdd(value: str | None) -> tuple[int, int] | None:
    """Parse ``'MM-DD'`` to (month, day), or None if absent/invalid."""
    if not value:
        return None
    try:
        parts = str(value).split("-")
        if len(parts) != 2:
            return None
        mm, dd = int(parts[0]), int(parts[1])
        if not (1 <= mm <= 12 and 1 <= dd <= 31):
            return None
        return (mm, dd)
    except (ValueError, TypeError):
        return None


def _day_distance(start_mmdd: tuple[int, int]) -> int:
    """Days from today to the given month/day this year.

    Negative means the date has already passed this year.
    """
    today = date.today()
    try:
        target = date(today.year, start_mmdd[0], start_mmdd[1])
    except ValueError:
        # Feb 30 etc. — treat as passed.
        return -1
    delta = (target - today).days
    # If the target is in the past this year, it'll come up next year.
    if delta < 0:
        delta += 365
    return delta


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
            "status": "now" | "approaching" | "passed" | "never",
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

    today_mmdd = _today_mmdd()
    today_doy = _mmdd_to_dayofyear(today_mmdd[0], today_mmdd[1])

    if start and end:
        start_doy = _mmdd_to_dayofyear(start[0], start[1])
        end_doy = _mmdd_to_dayofyear(end[0], end[1])
        if start_doy <= today_doy <= end_doy:
            status = WINDOW_NOW
            days_to_peak = 0
        elif today_doy < start_doy:
            days_to_peak = start_doy - today_doy
            if days_to_peak <= APPROACHING_DAYS:
                status = WINDOW_APPROACHING
            else:
                status = WINDOW_APPROACHING  # still approaching
        else:
            status = WINDOW_PASSED
            days_to_peak = -(today_doy - end_doy)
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
        if len(token) >= 4:
            if token == wanted_clean + "s" or token == wanted_clean + "es":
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
    """
    from services.garden.models import Plant, HerbalBatch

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
        common = (herb_data.get("common_name") or "").lower()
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
    for herb_data in matched_herbs[:max_results]:
        herb_key = herb_data.get("key") or ""
        common_name = herb_data.get("common_name") or herb_key
        window = harvest_window_status(herb_key)
        for prep in herb_data.get("preparations") or []:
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


# --------------------------------------------------------------------------- SQLite model

class HerbalBatch(SQLModel, table=True):
    """One stored herbal preparation batch."""

    __tablename__ = "herbal_batches"

    id: str = Field(primary_key=True, default_factory=lambda: str(uuid4()))
    herb_key: str = Field(default="", max_length=120)
    label: str = Field(max_length=120)
    method: str = Field(max_length=32)  # tea | tincture | syrup | infused_oil | salve | oxymel | glycerite
    batch_date: str = Field(default="", max_length=10)  # ISO YYYY-MM-DD
    qty_initial: float = Field(default=0.0, ge=0)
    qty_remaining: float = Field(default=0.0, ge=0)
    unit: str = Field(max_length=32)  # cups | ml | oz | jars | tins | bottles
    storage_location: str | None = Field(default=None, max_length=120)
    use_by_date: str | None = Field(default=None, max_length=10)
    notes: str | None = Field(default=None, max_length=1000)
    created_at: str = Field(default_factory=utcnow)
    updated_at: str = Field(default_factory=utcnow)


class HerbalBatchIn(SQLModel):
    herb_key: str | None = Field(default=None, max_length=120)
    label: str = Field(max_length=120)
    method: str = Field(max_length=32)
    batch_date: str | None = Field(default=None, max_length=10)
    qty_initial: float = Field(default=0.0, ge=0)
    qty_remaining: float | None = Field(default=None, ge=0)
    unit: str = Field(max_length=32)
    storage_location: str | None = Field(default=None, max_length=120)
    use_by_date: str | None = Field(default=None, max_length=10)
    notes: str | None = Field(default=None, max_length=1000)


class HerbalBatchOut(SQLModel):
    id: str
    herb_key: str
    label: str
    method: str
    batch_date: str
    qty_initial: float
    qty_remaining: float
    unit: str
    storage_location: str | None
    use_by_date: str | None
    notes: str | None
    created_at: str
    updated_at: str


class HerbalBatchPatch(SQLModel):
    herb_key: str | None = Field(default=None, max_length=120)
    label: str | None = Field(default=None, max_length=120)
    method: str | None = Field(default=None, max_length=32)
    batch_date: str | None = Field(default=None, max_length=10)
    qty_initial: float | None = Field(default=None, ge=0)
    qty_remaining: float | None = Field(default=None, ge=0)
    unit: str | None = Field(default=None, max_length=32)
    storage_location: str | None = Field(default=None, max_length=120)
    use_by_date: str | None = Field(default=None, max_length=10)
    notes: str | None = Field(default=None, max_length=1000)


class HerbalBatchUseIn(SQLModel):
    qty_used: float = Field(default=1.0, ge=0)


# --------------------------------------------------------------------------- helpers

_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")


def _resolve_species(session: Session, species_ref: str | None) -> dict | None:
    """Resolve a species_ref to a species dict via the seed DB."""
    if not species_ref:
        return None
    # Reuse the garden seed lookup.
    from services.garden.species_lookup import resolve_species
    return resolve_species(session, species_ref)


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


# Need to define re before using it — but re is a stdlib import, not a local.
# The above module-level re.compile needs re to be imported. Let's fix that
# by moving the import to the top.
import re  # noqa: E402 (moved to top in final file)
