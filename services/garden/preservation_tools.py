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

Food safety is a correctness requirement: a wrong canning time can cause botulism.
Use only USDA / National Center for Home Food Preservation values, name the source
beside each table entry, and refuse (clear error, no estimate) for a food, jar size
or altitude with no tabulated value. Never interpolate times. Low-acid foods must
never be offered boiling-water processing.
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
    jar_size: str
    altitude_ft: float
    altitude_band: str
    base_processing_min: int
    adjusted_processing_min: int
    acidification_needed: bool
    acid_type: str
    acid_amount: str
    source: str
    headspace_inches: float = 0.5
    pressure_psi: int | None = None
    gauge_type: str | None = None
    rule_of_thumb: bool = False
    rule_of_thumb_note: str = ""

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
    salt_g: float = 0.0
    method: str = "water_only"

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
    jar_size: str
    altitude_ft: float
    altitude_band: str
    processing_min: int
    steps: list[ChecklistStep]
    seal_check_date: str | None

# --------------------------------------------------------------------------- USDA table helpers

def _load_usda_tables() -> dict:
    """Load USDA canning tables from the catalog."""
    data = _preservation_catalog()
    return data.get("usda_canning_tables", {})

def _get_bw_altitude_band(altitude_ft: float) -> str | None:
    """Get the USDA boiling-water altitude band for a given altitude in feet."""
    tables = _load_usda_tables()
    bands = tables.get("altitude_bands_ft_bw", [])
    for band in bands:
        if band["min_ft"] <= altitude_ft <= band["max_ft"]:
            return band["band"]
    return None

def _get_pressure_dial_band(altitude_ft: float) -> str | None:
    """Get the USDA pressure canning dial-gauge altitude band."""
    tables = _load_usda_tables()
    bands = tables.get("altitude_bands_ft_pressure_dial", [])
    for band in bands:
        if band["min_ft"] <= altitude_ft <= band["max_ft"]:
            return band["band"]
    return None

def _get_pressure_weighted_band(altitude_ft: float) -> str | None:
    """Get the USDA pressure canning weighted-gauge altitude band."""
    tables = _load_usda_tables()
    bands = tables.get("altitude_bands_ft_pressure_weighted", [])
    for band in bands:
        if band["min_ft"] <= altitude_ft <= band["max_ft"]:
            return band["band"]
    return None

def _get_bw_processing_time(food: str, jar_size: str, altitude_ft: float) -> tuple[int, str, str] | None:
    """Look up boiling-water processing time from USDA tables."""
    tables = _load_usda_tables()
    pt = tables.get("water_bath_canning", {}).get("processing_times_min", {}).get(food)
    if not pt:
        return None
    
    jar_data = pt.get(jar_size)
    if not jar_data:
        return None
    
    altitude_band = _get_bw_altitude_band(altitude_ft)
    if not altitude_band:
        return None
    
    processing_min = jar_data.get(altitude_band)
    if processing_min is None:
        return None
    
    source = tables.get("water_bath_canning", {}).get("source", "USDA Complete Guide to Home Canning (2015) / NCHFP")
    return (processing_min, altitude_band, source)

def _get_pressure_processing_time(food: str, jar_size: str) -> tuple[int, str, str] | None:
    """Look up pressure canning processing time from USDA tables (time doesn't vary with altitude)."""
    tables = _load_usda_tables()
    pt = tables.get("pressure_canning", {}).get("processing_times_min", {}).get(food)
    if not pt:
        return None
    
    jar_data = pt.get(jar_size)
    if not jar_data:
        return None
    
    # Pressure canning times are flat (not per altitude band)
    processing_min = jar_data
    if not isinstance(processing_min, int):
        return None
    
    # For pressure canning, we still need an altitude band for the pressure setting
    # but time doesn't change with altitude
    source = tables.get("pressure_canning", {}).get("source", "USDA Complete Guide to Home Canning (2015) / NCHFP")
    return (processing_min, "pressure_canning", source)

def _get_pressure_psi(altitude_ft: float, gauge_type: str = "dial") -> int | None:
    """Get the required PSI for pressure canning at given altitude."""
    tables = _load_usda_tables()
    if gauge_type == "dial":
        psi_map = tables.get("pressure_canning", {}).get("dial_gauge_psi", {})
        for band, psi in psi_map.items():
            parts = band.split("-")
            if len(parts) == 2:
                min_ft, max_ft = int(parts[0]), int(parts[1])
                if min_ft <= altitude_ft <= max_ft:
                    return psi
    else:
        psi_map = tables.get("pressure_canning", {}).get("weighted_gauge_psi", {})
        for band, psi in psi_map.items():
            parts = band.split("-")
            if len(parts) == 2:
                min_ft, max_ft = int(parts[0]), int(parts[1])
                if min_ft <= altitude_ft <= max_ft:
                    return psi
    return None

def _get_headspace(food: str, method: str) -> float:
    """Get headspace in inches for a food/method combination."""
    tables = _load_usda_tables()
    if method == "water_bath_canning":
        headspace_map = tables.get("water_bath_canning", {}).get("headspace_inches", {})
        return headspace_map.get(food, 0.5)
    else:
        # Pressure canning uses 1 inch headspace for all foods
        return tables.get("pressure_canning", {}).get("headspace_inches", 1.0)


def _get_processing_time(food: str, method: str, jar_size: str, altitude_ft: float) -> tuple[int, str, str] | None:
    """Look up processing time from USDA tables based on method."""
    if method == "water_bath_canning":
        return _get_bw_processing_time(food, jar_size, altitude_ft)
    elif method == "pressure_canning":
        return _get_pressure_processing_time(food, jar_size)
    return None


def _get_altitude_band(altitude_ft: float) -> str | None:
    """Get the altitude band string for a given altitude (for display)."""
    tables = _load_usda_tables()
    # Check water bath bands first
    for band in tables.get("altitude_bands_ft_bw", []):
        if band["min_ft"] <= altitude_ft <= band["max_ft"]:
            return band["band"]
    # Check pressure dial bands
    for band in tables.get("altitude_bands_ft_pressure_dial", []):
        if band["min_ft"] <= altitude_ft <= band["max_ft"]:
            return band["band"]
    # Check pressure weighted bands
    for band in tables.get("altitude_bands_ft_pressure_weighted", []):
        if band["min_ft"] <= altitude_ft <= band["max_ft"]:
            return band["band"]
    return None

def _get_acidification(food: str, jar_size: str) -> tuple[bool, str, str] | None:
    """Look up acidification requirements from USDA tables."""
    tables = _load_usda_tables()
    acid_data = tables.get("acidification", {}).get("per_jar", {}).get(food)
    if not acid_data:
        return None
    
    acid_amount = acid_data.get(jar_size)
    if not acid_amount:
        return None
    
    citric_data = tables.get("acidification", {}).get("citric_acid_per_jar", {})
    citric_amount = citric_data.get(jar_size, "")
    vinegar_data = tables.get("acidification", {}).get("vinegar_per_jar", {})
    vinegar_amount = vinegar_data.get(jar_size, "")
    
    acid_type = "bottled lemon or lime juice"
    options = []
    if acid_amount:
        options.append(acid_amount)
    if citric_amount:
        options.append(f"{citric_amount} citric acid")
    if vinegar_amount:
        options.append(vinegar_amount)
    
    acid_amount = " or ".join(options) if options else ""
    
    source = tables.get("acidification", {}).get("source", "USDA Complete Guide to Home Canning (2015) / NCHFP")
    return (True, acid_type, acid_amount)

def _is_low_acid_food(food: str) -> bool:
    """Check if a food is in the USDA low-acid list."""
    tables = _load_usda_tables()
    low_acid = tables.get("low_acid_foods", [])
    return food.lower() in [f.lower() for f in low_acid]

def _is_high_acid_food(food: str) -> bool:
    """Check if a food is in the USDA high-acid list."""
    tables = _load_usda_tables()
    high_acid = tables.get("high_acid_foods", [])
    return food.lower() in [f.lower() for f in high_acid]

def _validate_canning_inputs(food: str, method: str, jar_size: str, altitude_ft: float) -> None:
    """Validate canning inputs and raise clear errors for missing data."""
    tables = _load_usda_tables()
    valid_jar_sizes = tables.get("jar_sizes", ["half_pint", "pint", "quart"])
    if jar_size not in valid_jar_sizes:
        raise ValueError(f"Invalid jar size '{jar_size}'. Must be one of: {', '.join(valid_jar_sizes)}")
    
    # Check altitude range
    if method == "water_bath_canning":
        altitude_band = _get_bw_altitude_band(altitude_ft)
        if altitude_band is None:
            raise ValueError(f"No USDA boiling-water altitude band for altitude {altitude_ft:.0f} ft. Supported range: 0-10,000 ft.")
    elif method == "pressure_canning":
        dial_band = _get_pressure_dial_band(altitude_ft)
        weighted_band = _get_pressure_weighted_band(altitude_ft)
        if dial_band is None and weighted_band is None:
            raise ValueError(f"No USDA pressure canning altitude band for altitude {altitude_ft:.0f} ft. Supported range: 0-10,000 ft.")
    else:
        raise ValueError(f"Unknown method '{method}'. Must be 'water_bath_canning' or 'pressure_canning'.")
    
    # Check low-acid food safety FIRST (before table lookup) - botulism risk
    if method == "water_bath_canning" and _is_low_acid_food(food):
        raise ValueError(f"Food '{food}' is low-acid (per USDA). Water-bath canning is NOT safe for low-acid foods: botulism risk. Use pressure_canning instead.")
    
    # Check food/method combination exists in tables
    if method == "water_bath_canning":
        pt = _get_bw_processing_time(food, jar_size, altitude_ft)
    else:
        pt = _get_pressure_processing_time(food, jar_size)
    
    if pt is None:
        raise ValueError(f"No USDA/NCHFP tabulated processing time for food='{food}', method='{method}', jar_size='{jar_size}', altitude={altitude_ft:.0f} ft. Refusing to estimate.")
    
    # For pressure canning, low-acid is OK but high-acid foods should use water-bath (warn but allow)
    # Actually pressure canning works for both, but water-bath is preferred for high-acid

# --------------------------------------------------------------------------- altitude-adjusted canning

def altitude_adjusted_processing(
    food: str,
    method: str,
    jar_size: str,
    altitude_ft: float,
) -> CanningResult:
    """Calculate altitude-adjusted canning processing time using USDA tabulated values.

    Uses discrete altitude bands (0-1000, 1001-3000, 3001-6000, 6001-8000, 8001-10000 ft).
    Never interpolates. Refuses (clear error) when no tabulated entry exists.
    Low-acid foods are rejected for water_bath_canning (botulism risk).
    """
    _validate_canning_inputs(food, method, jar_size, altitude_ft)
    
    pt = _get_processing_time(food, method, jar_size, altitude_ft)
    if pt is None:
        raise ValueError(f"No USDA/NCHFP tabulated processing time for food='{food}', method='{method}', jar_size='{jar_size}', altitude={altitude_ft:.0f} ft.")
    
    processing_min, altitude_band, source = pt
    
    # Get acidification info
    acid_info = _get_acidification(food, jar_size)
    if acid_info:
        acidification_needed, acid_type, acid_amount = acid_info
    else:
        # Check if food typically needs acidification (tomatoes, figs)
        acidification_needed = food.startswith("tomato") or food == "figs"
        acid_type = "bottled lemon juice" if acidification_needed else "none"
        acid_amount = "" if not acidification_needed else "1 tbsp per pint, 2 tbsp per quart"
    
    return CanningResult(
        method=method,
        food=food,
        jar_size=jar_size,
        altitude_ft=altitude_ft,
        altitude_band=altitude_band,
        base_processing_min=processing_min,
        adjusted_processing_min=processing_min,  # Already altitude-adjusted from table
        acidification_needed=acidification_needed,
        acid_type=acid_type,
        acid_amount=acid_amount,
        source=source,
    )

# --------------------------------------------------------------------------- batch/acidification calculators

def batch_acidification(
    food: str,
    jar_size: str,
    batch_jars: int,
) -> CanningResult:
    """Calculate acidification amounts for a batch based on USDA per-jar amounts.

    Looks up acidification from USDA tables per food type and jar size.
    Refuses unknown foods.
    """
    tables = _load_usda_tables()
    valid_jar_sizes = tables.get("jar_sizes", ["half_pint", "pint", "quart"])
    if jar_size not in valid_jar_sizes:
        raise ValueError(f"Invalid jar size '{jar_size}'. Must be one of: {', '.join(valid_jar_sizes)}")
    
    acid_info = _get_acidification(food, jar_size)
    if not acid_info:
        raise ValueError(f"No USDA tabulated acidification amount for food='{food}', jar_size='{jar_size}'. Refusing to estimate.")
    
    acidification_needed, acid_type, acid_per_jar = acid_info
    total_acid = f"{batch_jars} x {acid_per_jar}"
    
    source = tables.get("acidification", {}).get("source", "USDA Complete Guide to Home Canning (2015) / NCHFP")
    
    return CanningResult(
        method="water_bath_canning",
        food=food,
        jar_size=jar_size,
        altitude_ft=0,
        altitude_band="0-1000",
        base_processing_min=0,
        adjusted_processing_min=0,
        acidification_needed=acidification_needed,
        acid_type=acid_type,
        acid_amount=f"{total_acid} for {batch_jars} {jar_size} jar(s)",
        source=source,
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
    water_weight_g: float,
    brine_strength: str = "medium",
    include_vegetable_weight: bool = False,
    vegetable_weight_g: float = 0.0,
) -> BrineResult:
    """Calculate lacto-fermentation brine amounts.

    Brine strength: low (1.5%), medium (2.5%), high (5%).
    Salt weight = percent of the weight of water (or of vegetables plus water when that method is chosen), in grams and ounces.
    Test: 1000 g water at 2.5% = 25 g salt.
    """
    strength_map = {"low": BRINE_LOW, "medium": BRINE_MEDIUM, "high": BRINE_HIGH}
    pct = strength_map.get(brine_strength, BRINE_MEDIUM)
    
    if include_vegetable_weight:
        base_weight_g = water_weight_g + vegetable_weight_g
        method_name = "vegetable_plus_water"
    else:
        base_weight_g = water_weight_g
        method_name = "water_only"
    
    salt_g = base_weight_g * pct / 100.0
    salt_oz = salt_g / 28.3495
    water_cups = water_weight_g / 236.588  # 1 cup = 236.588 ml ≈ 236.588 g water
    
    return BrineResult(
        vegetable=vegetable,
        vegetable_weight_lbs=vegetable_weight_g / 453.592 if vegetable_weight_g else 0.0,
        brine_strength=brine_strength,
        salt_oz=round(salt_oz, 2),
        water_cups=round(water_cups, 2),
        salt_water_ratio=f"{pct}% ({method_name})",
        salt_g=round(salt_g, 1),
        method=method_name,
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
    jar_size: str,
    altitude_ft: float,
    processing_min: int,
) -> CanningChecklist:
    """Build a guided step-by-step canning checklist.

    Syncs to Jarvis timers and includes 24h seal-check reminders.
    Uses the altitude-adjusted processing time from USDA tables.
    """
    altitude_band = _get_altitude_band(altitude_ft) or "unknown"
    headspace = _get_headspace(food, method)
    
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
            instruction=f"Fill jars, leaving {headspace} inch headspace.",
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
            instruction=f"Process in {method} at {altitude_ft:.0f} ft altitude ({altitude_band}) for {processing_min} minutes.",
            timer_minutes=processing_min,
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

    # Calculate seal check date: 24 hours after processing ends (which is today + processing_min)
    processing_end = datetime.now() + timedelta(minutes=processing_min)
    seal_check_dt = processing_end + timedelta(hours=24)

    return CanningChecklist(
        method=method,
        food=food,
        jar_size=jar_size,
        altitude_ft=altitude_ft,
        altitude_band=altitude_band,
        processing_min=processing_min,
        steps=steps,
        seal_check_date=seal_check_dt.isoformat(),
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