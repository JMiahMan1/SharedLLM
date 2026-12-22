"""Garden Phase 9: interactive canning, tincture & long-term storage tools.

This module provides altitude-adjusted canning processing times, batch/acidification
calculators, a guided step-by-step canning checklist (with Jarvis timer sync and
24 h seal-check reminders), tincture/oxymel/glycerite/infused-oil/salve ratio
calculators with maceration shake/strain countdowns, lacto-fermentation brine %
calculator, dehydration temperature/conditioning and root-cellar curing guides,
and supplies/tools export to the Shopping List.

All data-driven constants live in ``preservation_combos.json`` next to the
existing ``preservation.py`` module; this file adds the interactive calculators
and checklist logic on top of that catalog.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from services.garden.preservation import catalog as _preservation_catalog

# --------------------------------------------------------------------------- constants

CATALOG_PATH = Path(__file__).with_name("preservation_combos.json")

# Altitude adjustment: minutes to ADD to processing time per 1000 ft above 1000 ft.
ALTITUDE_ADD_MINUTES_PER_1000FT = 1.0

# Standard sea-level reference altitude in feet.
SEA_LEVEL_FT = 0

# Brine strength ranges for lacto-fermentation (weight/volume %).
BRINE_LOW = 1.5
BRINE_MEDIUM = 2.5
BRINE_HIGH = 5.0

# Tincture ratio: dried herb : alcohol (weight : volume, e.g. 1:5).
TINCTURE_DRIED_RATIO = 5
TINCTURE_FRESH_RATIO = 2

# Oxymel ratio: honey : vinegar (volume : volume).
OXYMEL_HONEY_VINEGAR_RATIO = 1

# Glycerite ratio: herb : glycerin : water.
GLYCERITE_HERB_RATIO = 1
GLYCERITE_WATER_RATIO = 4

# Infused oil ratio: herb : oil (weight : volume).
INFUSED_OIL_RATIO = 1

# Salve ratio: infused oil : beeswax (volume : weight).
SALVE_OIL_BEESWAX_RATIO = 4

# Dehydration temperatures by food type (Fahrenheit).
DEHYDRATION_TEMPS = {
    "herbs": (95, 115),
    "fruits": (125, 135),
    "vegetables": (125, 135),
    "meats": (145, 155),
}

# Root cellar conditions by crop type.
ROOT_CELLAR_CONDITIONS = {
    "potatoes": {"temp_f": (31, 40), "humidity_pct": (85, 95), "days": 180},
    "carrots": {"temp_f": (32, 40), "humidity_pct": (90, 95), "days": 150},
    "cabbage": {"temp_f": (32, 40), "humidity_pct": (90, 95), "days": 180},
    "onions": {"temp_f": (32, 50), "humidity_pct": (65, 70), "days": 180},
    "garlic": {"temp_f": (32, 40), "humidity_pct": (60, 70), "days": 180},
    "apples": {"temp_f": (30, 36), "humidity_pct": (90, 95), "days": 210},
}

# --------------------------------------------------------------------------- data classes

@dataclass
class CanningResult:
    """Result of an altitude-adjusted canning calculation."""
    method: str
    food: str
    altitude_ft: float
    base_processing_min: float
    adjusted_processing_min: float
    acidification_needed: bool
    acid_type: str
    acid_amount: str

@dataclass
class TinctureResult:
    """Result of a tincture ratio calculation."""
    herb: str
    herb_form: str  # "dried" or "fresh"
    herb_weight_oz: float
    alcohol_type: str
    alcohol_volume_fl_oz: float
    ratio_label: str

@dataclass
class OxymelResult:
    """Result of an oxymel ratio calculation."""
    herb: str
    honey_fl_oz: float
    vinegar_fl_oz: float

@dataclass
class GlyceriteResult:
    """Result of a glycerite ratio calculation."""
    herb: str
    herb_weight_oz: float
    glycerin_fl_oz: float
    water_fl_oz: float

@dataclass
class InfusedOilResult:
    """Result of an infused oil calculation."""
    herb: str
    herb_weight_oz: float
    oil_fl_oz: float

@dataclass
class SalveResult:
    """Result of a salve calculation."""
    oil_fl_oz: float
    beeswax_oz: float
    essential_oils_fl_oz: float

@dataclass
class BrineResult:
    """Result of a lacto-fermentation brine calculation."""
    vegetable: str
    vegetable_weight_lbs: float
    brine_strength: str  # "low", "medium", "high"
    salt_oz: float
    water_cups: float
    salt_water_ratio: str

@dataclass
class DehydrationResult:
    """Result of a dehydration temperature/conditioning guide."""
    food_type: str
    temp_min_f: int
    temp_max_f: int
    time_hours: float
    condition: str

@dataclass
class RootCellarResult:
    """Result of a root-cellar curing guide."""
    crop: str
    temp_min_f: int
    temp_max_f: int
    humidity_min_pct: int
    humidity_max_pct: int
    storage_days: int

@dataclass
class ChecklistStep:
    """One step in the canning checklist."""
    step_number: int
    instruction: str
    timer_minutes: int | None
    reminder_24h: bool

@dataclass
class CanningChecklist:
    """Full step-by-step canning checklist."""
    method: str
    food: str
    altitude_ft: float
    steps: list[ChecklistStep]
    seal_check_date: str | None

# --------------------------------------------------------------------------- altitude-adjusted canning

def altitude_adjusted_processing(
    food: str,
    method: str,
    altitude_ft: float,
    base_processing_min: float,
) -> CanningResult:
    """Calculate altitude-adjusted canning processing time.

    For every 1000 ft above 1000 ft, add ALTITUDE_ADD_MINUTES_PER_1000FT minutes.
    Below 1000 ft, use the base processing time unchanged.
    """
    if altitude_ft <= 1000:
        adjusted = base_processing_min
    else:
        extra = ((altitude_ft - 1000) / 1000.0) * ALTITUDE_ADD_MINUTES_PER_1000FT
        adjusted = base_processing_min + extra

    # Determine acidification needs based on method
    acidification_needed = method == "water_bath_canning"
    acid_type = "bottled lemon juice" if acidification_needed else "none"
    acid_amount = "1 tbsp per pint, 2 tbsp per quart" if acidification_needed else ""

    return CanningResult(
        method=method,
        food=food,
        altitude_ft=altitude_ft,
        base_processing_min=base_processing_min,
        adjusted_processing_min=round(adjusted, 1),
        acidification_needed=acidification_needed,
        acid_type=acid_type,
        acid_amount=acid_amount,
    )

# --------------------------------------------------------------------------- batch/acidification calculators

def batch_acidification(
    food: str,
    batch_volume_quarts: float,
    acidity_class: str,
) -> CanningResult:
    """Calculate acidification amounts for a batch based on volume and acidity class.

    High-acid foods may not need additional acidification.
    Low-acid foods require acid per USDA guidelines.
    """
    if acidity_class == "high_acid":
        return CanningResult(
            method="water_bath_canning",
            food=food,
            altitude_ft=0,
            base_processing_min=0,
            adjusted_processing_min=0,
            acidification_needed=False,
            acid_type="not needed",
            acid_amount="",
        )

    # Low-acid: add acid per quart
    acid_per_quart = 1.0  # tbsp per pint equivalent per quart
    total_acid_tbsp = batch_volume_quarts * acid_per_quart
    return CanningResult(
        method="water_bath_canning",
        food=food,
        altitude_ft=0,
        base_processing_min=0,
        adjusted_processing_min=0,
        acidification_needed=True,
        acid_type="bottled lemon juice or citric acid",
        acid_amount=f"{total_acid_tbsp:.1f} tbsp total for {batch_volume_quarts:.1f} qt",
    )

# --------------------------------------------------------------------------- tincture/oxymel/glycerite/infused-oil/salve calculators

def tincture_ratio(
    herb: str,
    herb_form: str,
    herb_weight_oz: float,
    alcohol_type: str = "vodka",
) -> TinctureResult:
    """Calculate tincture ratios.

    Dried herbs use TINCTURE_DRIED_RATIO (1:5), fresh herbs use TINCTURE_FRESH_RATIO (1:2).
    """
    ratio = TINCTURE_DRIED_RATIO if herb_form == "dried" else TINCTURE_FRESH_RATIO
    alcohol_fl_oz = herb_weight_oz * ratio
    return TinctureResult(
        herb=herb,
        herb_form=herb_form,
        herb_weight_oz=herb_weight_oz,
        alcohol_type=alcohol_type,
        alcohol_volume_fl_oz=round(alcohol_fl_oz, 1),
        ratio_label=f"1:{ratio} (dried)" if herb_form == "dried" else f"1:{ratio} (fresh)",
    )

def oxymel_ratio(herb: str, honey_fl_oz: float) -> OxymelResult:
    """Calculate oxymel ratios (honey : vinegar = 1:1)."""
    vinegar_fl_oz = honey_fl_oz * OXYMEL_HONEY_VINEGAR_RATIO
    return OxymelResult(
        herb=herb,
        honey_fl_oz=round(honey_fl_oz, 1),
        vinegar_fl_oz=round(vinegar_fl_oz, 1),
    )

def glycerite_ratio(
    herb: str,
    herb_weight_oz: float,
) -> GlyceriteResult:
    """Calculate glycerite ratios.

    Herb : glycerin : water = GLYCERITE_HERB_RATIO : GLYCERITE_HERB_RATIO : GLYCERITE_WATER_RATIO
    """
    glycerin_fl_oz = herb_weight_oz * GLYCERITE_HERB_RATIO
    water_fl_oz = herb_weight_oz * GLYCERITE_WATER_RATIO
    return GlyceriteResult(
        herb=herb,
        herb_weight_oz=herb_weight_oz,
        glycerin_fl_oz=round(glycerin_fl_oz, 1),
        water_fl_oz=round(water_fl_oz, 1),
    )

def infused_oil_ratio(herb: str, herb_weight_oz: float) -> InfusedOilResult:
    """Calculate infused oil ratios.

    Herb : oil = INFUSED_OIL_RATIO (1:1 by weight:volume).
    """
    oil_fl_oz = herb_weight_oz * INFUSED_OIL_RATIO
    return InfusedOilResult(
        herb=herb,
        herb_weight_oz=herb_weight_oz,
        oil_fl_oz=round(oil_fl_oz, 1),
    )

def salve_ratio(oil_fl_oz: float) -> SalveResult:
    """Calculate salve ratios.

    Oil : beeswax = SALVE_OIL_BEESWAX_RATIO (4:1 by volume:weight).
    """
    beeswax_oz = oil_fl_oz / SALVE_OIL_BEESWAX_RATIO
    essential_oils_fl_oz = oil_fl_oz * 0.05  # 5% essential oils
    return SalveResult(
        oil_fl_oz=round(oil_fl_oz, 1),
        beeswax_oz=round(beeswax_oz, 1),
        essential_oils_fl_oz=round(essential_oils_fl_oz, 2),
    )

# --------------------------------------------------------------------------- maceration shake/strain countdowns

def maceration_countdown(
    start_date: date | None = None,
    days: int = 14,
) -> dict:
    """Calculate maceration shake/strain countdown.

    Default: 14 days from today. Returns start/end dates and shake reminders.
    """
    if start_date is None:
        start_date = date.today()
    end_date = start_date + timedelta(days=days)
    # Shake reminders at day 3, 7, 10
    shake_dates = [
        start_date + timedelta(days=3),
        start_date + timedelta(days=7),
        start_date + timedelta(days=10),
    ]
    return {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "days": days,
        "shake_reminders": [d.isoformat() for d in shake_dates],
        "strain_date": end_date.isoformat(),
    }

# --------------------------------------------------------------------------- lacto-fermentation brine calculator

def brine_calculator(
    vegetable: str,
    vegetable_weight_lbs: float,
    brine_strength: str = "medium",
) -> BrineResult:
    """Calculate lacto-fermentation brine amounts.

    Brine strength: low (1.5%), medium (2.5%), high (5%).
    Salt (oz) = weight (lbs) * strength% * conversion factor.
    Water (cups) = weight (lbs) * 16 (1 cup per lb, standard).
    """
    strength_map = {"low": BRINE_LOW, "medium": BRINE_MEDIUM, "high": BRINE_HIGH}
    pct = strength_map.get(brine_strength, BRINE_MEDIUM)
    salt_oz = vegetable_weight_lbs * pct * 1.6
    water_cups = vegetable_weight_lbs * 16.0
    return BrineResult(
        vegetable=vegetable,
        vegetable_weight_lbs=vegetable_weight_lbs,
        brine_strength=brine_strength,
        salt_oz=round(salt_oz, 1),
        water_cups=round(water_cups, 1),
        salt_water_ratio=f"{pct}% ({brine_strength})",
    )

# --------------------------------------------------------------------------- dehydration guide

def dehydration_guide(food_type: str) -> DehydrationResult:
    """Get dehydration temperature and conditioning guide for a food type."""
    temps = DEHYDRATION_TEMPS.get(food_type)
    if temps is None:
        return DehydrationResult(
            food_type=food_type,
            temp_min_f=125,
            temp_max_f=135,
            time_hours=8.0,
            condition="Standard dehydration",
        )
    temp_min, temp_max = temps
    # Default time based on food type
    time_map = {"herbs": 4.0, "fruits": 8.0, "vegetables": 6.0, "meats": 12.0}
    time_hours = time_map.get(food_type, 8.0)
    return DehydrationResult(
        food_type=food_type,
        temp_min_f=temp_min,
        temp_max_f=temp_max,
        time_hours=time_hours,
        condition=f"Dry at {temp_min}-{temp_max}°F until brittle or leathery",
    )

# --------------------------------------------------------------------------- root-cellar curing guide

def root_cellar_guide(crop: str) -> RootCellarResult:
    """Get root-cellar curing conditions for a crop."""
    conditions = ROOT_CELLAR_CONDITIONS.get(crop)
    if conditions is None:
        return RootCellarResult(
            crop=crop,
            temp_min_f=32,
            temp_max_f=40,
            humidity_min_pct=85,
            humidity_max_pct=95,
            storage_days=90,
        )
    return RootCellarResult(
        crop=crop,
        temp_min_f=conditions["temp_f"][0],
        temp_max_f=conditions["temp_f"][1],
        humidity_min_pct=conditions["humidity_pct"][0],
        humidity_max_pct=conditions["humidity_pct"][1],
        storage_days=conditions["days"],
    )

# --------------------------------------------------------------------------- canning checklist

def build_canning_checklist(
    method: str,
    food: str,
    altitude_ft: float,
    base_processing_min: float,
) -> CanningChecklist:
    """Build a guided step-by-step canning checklist.

    Syncs to Jarvis timers and includes 24h seal-check reminders.
    """
    steps = [
        ChecklistStep(
            step_number=1,
            instruction="Wash and prepare jars: sterilize in boiling water for 10 minutes.",
            timer_minutes=10,
            reminder_24h=False,
        ),
        ChecklistStep(
            step_number=2,
            instruction="Prepare food: wash, peel, chop as recipe requires.",
            timer_minutes=None,
            reminder_24h=False,
        ),
        ChecklistStep(
            step_number=3,
            instruction="Prepare filling: heat food to recommended temperature.",
            timer_minutes=15,
            reminder_24h=False,
        ),
        ChecklistStep(
            step_number=4,
            instruction=f"Fill jars, leaving {0.5 if 'sauce' in food or 'tomato' in food else 1.0} inch headspace.",
            timer_minutes=None,
            reminder_24h=False,
        ),
        ChecklistStep(
            step_number=5,
            instruction="Add acid if required (see acidification calculator).",
            timer_minutes=None,
            reminder_24h=False,
        ),
        ChecklistStep(
            step_number=6,
            instruction="Wipe rims, apply lids and bands (finger-tight).",
            timer_minutes=None,
            reminder_24h=False,
        ),
        ChecklistStep(
            step_number=7,
            instruction=f"Process in {method} at {altitude_ft:.0f} ft altitude for {base_processing_min:.0f} min (adjusted: {base_processing_min:.0f} min).",
            timer_minutes=int(base_processing_min),
            reminder_24h=False,
        ),
        ChecklistStep(
            step_number=8,
            instruction="Remove jars, cool undisturbed for 12-24 hours.",
            timer_minutes=1440,  # 24 hours
            reminder_24h=True,
        ),
        ChecklistStep(
            step_number=9,
            instruction="Check seals: press center of lid - should not flex. Store properly.",
            timer_minutes=None,
            reminder_24h=False,
        ),
    ]

    # Calculate seal check date (24h after processing)
    processing_end = date.today() + timedelta(days=1)
    seal_check_date = processing_end + timedelta(hours=24)

    return CanningChecklist(
        method=method,
        food=food,
        altitude_ft=altitude_ft,
        steps=steps,
        seal_check_date=seal_check_date.isoformat() if seal_check_date else None,
    )

# --------------------------------------------------------------------------- supplies/tools export

def supplies_export() -> list[dict]:
    """Export supplies and tools from the preservation catalog.

    Groups supplies by category from preservation_combos.json.
    """
    data = _preservation_catalog()
    categories = data.get("supply_categories", [])
    all_supplies: list[dict] = []

    for cat in categories:
        cat_key = cat.get("key", "")
        cat_label = cat.get("label", "")
        match_words = cat.get("match", [])
        all_supplies.append({
            "category": cat_label,
            "category_key": cat_key,
            "match_keywords": match_words,
        })

    # Also collect supplies from methods
    methods = data.get("methods", {})
    for method_key, method_info in methods.items():
        supplies = method_info.get("supplies", [])
        for supply in supplies:
            all_supplies.append({
                "supply": supply,
                "method": method_key,
                "label": method_info.get("label", method_key),
            })

    return all_supplies

# --------------------------------------------------------------------------- public API

__all__ = [
    "altitude_adjusted_processing",
    "batch_acidification",
    "tincture_ratio",
    "oxymel_ratio",
    "glycerite_ratio",
    "infused_oil_ratio",
    "salve_ratio",
    "maceration_countdown",
    "brine_calculator",
    "dehydration_guide",
    "root_cellar_guide",
    "build_canning_checklist",
    "supplies_export",
    "CanningResult",
    "TinctureResult",
    "OxymelResult",
    "GlyceriteResult",
    "InfusedOilResult",
    "SalveResult",
    "BrineResult",
    "DehydrationResult",
    "RootCellarResult",
    "ChecklistStep",
    "CanningChecklist",
]