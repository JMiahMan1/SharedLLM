"""Garden Phase 9: interactive canning, tincture & long-term storage tools.

This module provides altitude-adjusted canning processing times, batch/acidification
calculators, a guided step-by-step canning checklist (with Jarvis timer sync and
24 h seal-check reminders), tincture/oxymel/glycerite/infused-oil/salve ratio
calculators with maceration shake/strain countdowns, lacto-fermentation brine %
calculator, dehydration temperature/conditioning guide, and supplies/tools export
to the Shopping List.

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

import math
import re
from dataclasses import dataclass
from pathlib import Path

from services.garden.preservation import catalog as _preservation_catalog

# --------------------------------------------------------------------------- constants

CATALOG_PATH = Path(__file__).with_name("preservation_combos.json")

# Brine strength ranges for lacto-fermentation (weight/volume %).
# Removed 1.5% 'low' choice per review: published recipes give specific values.
# Sauerkraut: 2.25-2.5% of CABBAGE weight (NCHFP: 3 tbsp canning salt per 5 lb cabbage) https://nchfp.uga.edu/how/ferment/recipes/sauerkraut/
# Dill pickles: per 4 lb pickling cucumbers, 1/2 cup salt, 1/4 cup vinegar (5%), 8 cups water (NCHFP) https://nchfp.uga.edu/how/ferment/recipes/dill-pickles/
BRINE_SAUERKRAUT_MIN = 2.25
BRINE_SAUERKRAUT_MAX = 2.5
# Dill pickle recipe volumes (NCHFP: per 4 lb pickling cucumbers) https://nchfp.uga.edu/how/ferment/recipes/dill-pickles/
DILL_PICKLE_CUCUMBER_LB = 4.0
DILL_PICKLE_SALT_CUPS = 0.5  # 1/2 cup
DILL_PICKLE_VINEGAR_CUPS = 0.25  # 1/4 cup vinegar (5%)
DILL_PICKLE_WATER_CUPS = 8.0
# Salt weight: 1 cup canning salt ≈ 273g (standard conversion)
SALT_CUP_TO_GRAMS = 273.0

# Tincture ratio: dried herb : alcohol (weight : volume, e.g. 1:5).
TINCTURE_DRIED_RATIO = 5
TINCTURE_FRESH_RATIO = 2

# Oxymel ratio: honey : vinegar (volume : volume).
OXYMEL_HONEY_VINEGAR_RATIO = 1

# Glycerite ratios:
# Dried herb: 1 part herb (oz) to 5 parts liquid (fl oz), liquid = 75% glycerin, 25% water
# Fresh herb: 1 part herb (oz) to 2 parts liquid (fl oz), 100% glycerin
# Never return a mix under 60% glycerin.
GLYCERITE_DRIED_LIQUID_RATIO = 5  # 1:5 herb:liquid
GLYCERITE_DRIED_GLYCERIN_PCT = 0.75
GLYCERITE_DRIED_WATER_PCT = 0.25
GLYCERITE_FRESH_LIQUID_RATIO = 2  # 1:2 herb:liquid
GLYCERITE_FRESH_GLYCERIN_PCT = 1.0
GLYCERITE_FRESH_WATER_PCT = 0.0
GLYCERITE_MIN_GLYCERIN_PCT = 0.60

# Infused oil ratio:
# Dried herb: 1 oz herb to 5 fl oz oil (for skin use such as salves).
# Not for eating or canning.
INFUSED_OIL_DRIED_RATIO = 5

# Salve ratio: infused oil : beeswax (volume : weight).
SALVE_OIL_BEESWAX_RATIO = 4

# Dehydration temperatures by food type (Fahrenheit) with sources from real NCHFP pages.
# Herbs: https://nchfp.uga.edu/how/dry/recipes/herbs/ : 95-115°F, up to 125°F in humid areas, 1 to 4 hours
# Jerky (meat): https://nchfp.uga.edu/how/dry/recipes/jerky/ : dryer at 140°F; heat strips in marinade before drying, or in 275°F oven for 10 min after drying to 160°F internal; 10-24 hours if not heated in marinade, less if heated; first check after 3 hours; done when test piece cracks but does not break when bent; keeps 2 weeks at room temp in sealed container
# Poultry: heated to 165°F internal first (USDA FSIS https://www.fsis.usda.gov/food-safety/safe-food-handling-and-preparation/meat-fish/jerky), then dry at 140°F
# Fruits and vegetables: https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/ - follow the page for temperature and time (no single published range)
DEHYDRATION_TEMPS = {
    "herbs": (95, 115),
    "fruits": (0, 0),  # No single published range; follow the NCHFP page for specific food
    "vegetables": (0, 0),  # No single published range; follow the NCHFP page for specific food
    "meat": (140, 140),  # Jerky: dryer at 140°F per NCHFP jerky recipe
    "poultry": (140, 140),  # Jerky: dryer at 140°F per NCHFP jerky recipe; must pre-heat to 165°F internal
}

# Dehydration times by food type (hours). None means "follow the NCHFP page for specific food".
# Herbs: 1-4 hours per NCHFP herbs recipe https://nchfp.uga.edu/how/dry/recipes/herbs/
# Meat (jerky): 10-24 hours if not heated in marinade, less if heated; first check after 3 hours https://nchfp.uga.edu/how/dry/recipes/jerky/
# Poultry (jerky): similar to meat but must pre-heat to 165°F internal first https://nchfp.uga.edu/how/dry/recipes/jerky/
# Fruits and vegetables: varies by specific food; follow the NCHFP page https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/
DEHYDRATION_TIMES = {"herbs": (1.0, 4.0), "fruits": None, "vegetables": None, "meat": (10.0, 24.0), "poultry": (10.0, 24.0)}

# Dehydration source references for each food type (real NCHFP pages only).
DEHYDRATION_SOURCES = {
    "herbs": "NCHFP 'Drying Herbs' (https://nchfp.uga.edu/how/dry/recipes/herbs/)",
    "fruits": "NCHFP 'Drying Fruits and Vegetables' (https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/) - follow the page for specific food; no single temperature/time published",
    "vegetables": "NCHFP 'Drying Fruits and Vegetables' (https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/) - follow the page for specific food; no single temperature/time published",
    "meat": "NCHFP 'Making Jerky' (https://nchfp.uga.edu/how/dry/recipes/jerky/); USDA FSIS 'Jerky and Food Safety' (https://www.fsis.usda.gov/food-safety/safe-food-handling-and-preparation/meat-fish/jerky)",
    "poultry": "NCHFP 'Making Jerky' (https://nchfp.uga.edu/how/dry/recipes/jerky/); USDA FSIS 'Jerky and Food Safety' (https://www.fsis.usda.gov/food-safety/safe-food-handling-and-preparation/meat-fish/jerky) - poultry must reach 165°F internal before dehydrating",
}

# Rule of thumb (brief rule 2): high-acid-kind BW recipe NOT in the table.
RULE_OF_THUMB_LABEL = "Rule of thumb, not a published time"
RULE_OF_THUMB_MAX_SEA_LEVEL_MIN = 20
RULE_OF_THUMB_MAX_ALT_FT = 8000  # 1 min per 1000 ft above 1000, capped by table band ceiling

# Explicit safe high-acid allowlist for rule-of-thumb calculations.
# Only these recipe kinds are permitted for the rule-of-thumb path.
# Any food not in this list (including unknown, low-acid, or tomato variants) is refused.
RULE_OF_THUMB_HIGH_ACID_ALLOWLIST = frozenset({
    "jam",
    "jelly",
    "fruit_preserve",
    "fruit_preserves",
    "marmalade",
    "vinegar_pickles",
    "pickles",
    "pickled_vegetables",
    "relish",
    "chutney",
    "fruit_butter",
    "conserve",
})

# Input guards: huge inputs are refused with a clear error.
MAX_WEIGHT_OZ = 100.0
MAX_LIQUID_FL_OZ = 1000.0
MAX_WATER_WEIGHT_G = 50000.0
MAX_VEGETABLE_WEIGHT_G = 50000.0

# --------------------------------------------------------------------------- data classes

@dataclass
class CanningResult:
    """Result of an altitude-adjusted canning calculation."""
    method: str
    food: str
    jar_size: str | None
    altitude_ft: float
    altitude_band: str
    base_processing_min: int
    adjusted_processing_min: int
    acidification_needed: bool
    acid_type: str
    acid_amount: str
    source: str
    headspace_inches: float | None = None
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
    herb_form: str  # "dried" or "fresh"
    herb_weight_oz: float
    glycerin_fl_oz: float
    water_fl_oz: float
    glycerin_pct: float  # percentage of glycerin in the liquid

@dataclass
class InfusedOilResult:
    """Result of an infused oil calculation."""
    herb: str
    herb_form: str  # "dried" or "fresh"
    herb_weight_oz: float
    oil_fl_oz: float
    note: str  # e.g., "For skin use such as salves"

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
    vegetable_weight_g: float | None  # None when using water-weight method
    water_weight_g: float
    brine_strength: str  # "sauerkraut" or "dill_pickles"
    salt_g: float
    salt_oz: float
    water_cups: float
    method: str  # "cabbage_weight" or "dill_pickle_recipe"
    source: str
    # Kitchen measures (shown first, grams/oz second)
    salt_cups: float | None = None
    salt_tbsp: float | None = None
    vinegar_cups: float | None = None

@dataclass
class DehydrationResult:
    """Result of a dehydration temperature/conditioning guide."""
    food_type: str
    temp_min_f: int | None
    temp_max_f: int | None
    time_min_hours: float | None
    time_max_hours: float | None
    condition: str
    preheat_step: str | None
    source: str

@dataclass
class ChecklistStep:
    """One step in the canning checklist."""
    step_number: int
    instruction: str
    timer_minutes: int | None = None
    reminder_24h: bool = False
    timer_title: str = ""  # what the running timer is called
    timer_button: str = ""  # the moment to press start, in words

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
    headspace_inches: float = 0.5
    pressure_psi: int | None = None
    gauge_type: str | None = None
    note: str = ""
    acid_amount: str = ""
    source: str = ""

# --------------------------------------------------------------------------- USDA table helpers

def _load_usda_tables() -> dict:
    """Load USDA canning tables from the catalog."""
    data = _preservation_catalog()
    return data.get("usda_canning_tables", {})


def _band_matches(band: dict, altitude_ft: float) -> bool:
    max_ft = band.get("max_ft")
    return band["min_ft"] <= altitude_ft and (max_ft is None or altitude_ft <= max_ft)


def _get_bw_altitude_band(altitude_ft: float) -> str | None:
    """Get the USDA boiling-water altitude band for a given altitude in feet."""
    tables = _load_usda_tables()
    for band in tables.get("altitude_bands_ft_bw", []):
        if _band_matches(band, altitude_ft):
            return band["band"]
    return None


def _get_pressure_dial_band(altitude_ft: float) -> str | None:
    """Get the USDA pressure canning dial-gauge altitude band."""
    tables = _load_usda_tables()
    for band in tables.get("altitude_bands_ft_pressure_dial", []):
        if _band_matches(band, altitude_ft):
            return band["band"]
    return None


def _get_pressure_weighted_band(altitude_ft: float) -> str | None:
    """Get the USDA pressure canning weighted-gauge altitude band."""
    tables = _load_usda_tables()
    for band in tables.get("altitude_bands_ft_pressure_weighted", []):
        if _band_matches(band, altitude_ft):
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
    if not isinstance(jar_data, int):
        return None

    source = tables.get("pressure_canning", {}).get("source", "USDA Complete Guide to Home Canning (2015) / NCHFP")
    return (jar_data, "pressure_canning", source)


def _get_pressure_psi(altitude_ft: float, gauge_type: str = "dial") -> int | None:
    """Get the required PSI for pressure canning at given altitude."""
    tables = _load_usda_tables()
    if gauge_type == "dial":
        bands = tables.get("altitude_bands_ft_pressure_dial", [])
        psi_map = tables.get("pressure_canning", {}).get("dial_gauge_psi", {})
    else:
        bands = tables.get("altitude_bands_ft_pressure_weighted", [])
        psi_map = tables.get("pressure_canning", {}).get("weighted_gauge_psi", {})
    for band in bands:
        if _band_matches(band, altitude_ft):
            return psi_map.get(band["band"])
    return None


class PreservationError(ValueError):
    """Error raised by preservation tools that should return 422 to the client.

    Every refusal in this module is one, so the person reads the reason.
    """


def _get_headspace(food: str, method: str) -> float | None:
    """Get headspace in inches for a food/method combination (exact lookup, no default).
       Uses tabulated headspace from the catalog. Falls back to the ``default`` entry
    when the food is not explicitly listed for the given method. Raises
    PreservationError when no headspace entry exists at all.
    Never invents a headspace value: with no value, say to follow the recipe.
    """
    tables = _load_usda_tables()
    if method == "water_bath_canning":
        headspace_map = tables.get("water_bath_canning", {}).get("headspace_inches", {})
        if food not in headspace_map:
            raise PreservationError(f"No tabulated headspace for food '{food}'. Refusing to guess.")
        return headspace_map[food]
    else:
        # Pressure canning: look up headspace per food type
        headspace_map = tables.get("pressure_canning", {}).get("headspace_inches", {})
        if not isinstance(headspace_map, dict):
            # Old format: single float for all foods
            return float(headspace_map)
        if food in headspace_map:
            return headspace_map[food]
        # Fall back to the default headspace for pressure canning
        default = headspace_map.get("default")
        if default is not None:
            return default
        # No tabulated headspace at all: never invent one. Say to follow the recipe.
        raise PreservationError(f"No tabulated headspace for food '{food}' in pressure canning. "
                                f"Follow the recipe for headspace values.")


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
    for band in tables.get("altitude_bands_ft_bw", []):
        if _band_matches(band, altitude_ft):
            return band["band"]
    for band in tables.get("altitude_bands_ft_pressure_dial", []):
        if _band_matches(band, altitude_ft):
            return band["band"]
    for band in tables.get("altitude_bands_ft_pressure_weighted", []):
        if _band_matches(band, altitude_ft):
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


def _in_any_table(food: str) -> bool:
    """True if the food has a tabulated entry in any canning table."""
    tables = _load_usda_tables()
    bw = tables.get("water_bath_canning", {}).get("processing_times_min", {})
    pressure = tables.get("pressure_canning", {}).get("processing_times_min", {})
    return food.lower() in [f.lower() for f in bw] or food.lower() in [f.lower() for f in pressure]


def _validate_canning_inputs(food: str, method: str, jar_size: str, altitude_ft: float, gauge_type: str = "dial") -> None:
    """Validate canning inputs and raise clear errors for missing data."""
    tables = _load_usda_tables()
    valid_jar_sizes = tables.get("jar_sizes", ["pint", "quart"])
    if jar_size not in valid_jar_sizes:
        raise PreservationError(f"Invalid jar size '{jar_size}'. Must be one of: {', '.join(valid_jar_sizes)}")

    if not math.isfinite(altitude_ft) or altitude_ft < 0:
        raise PreservationError(f"Altitude {altitude_ft!s} ft is not a valid non-negative altitude.")

    if method == "water_bath_canning":
        altitude_band = _get_bw_altitude_band(altitude_ft)
        if altitude_band is None:
            raise PreservationError(f"No USDA boiling-water altitude band for altitude {altitude_ft:.0f} ft. Supported range: 0+ ft.")
    elif method == "pressure_canning":
        if gauge_type == "dial":
            altitude_band = _get_pressure_dial_band(altitude_ft)
        elif gauge_type == "weighted":
            altitude_band = _get_pressure_weighted_band(altitude_ft)
        else:
            raise PreservationError(f"Unknown pressure gauge type '{gauge_type}'. Must be 'dial' or 'weighted'.")
        if altitude_band is None:
            raise PreservationError(f"No USDA pressure canning {gauge_type}-gauge altitude band for altitude {altitude_ft:.0f} ft. Supported range: 0-8000 ft (dial) or 0+ ft (weighted).")
    else:
        raise PreservationError(f"Unknown method '{method}'. Must be 'water_bath_canning' or 'pressure_canning'.")

    # Check low-acid food safety FIRST (before table lookup) - botulism risk
    if method == "water_bath_canning" and _is_low_acid_food(food):
        raise PreservationError(f"Food '{food}' is low-acid (per USDA). Water-bath canning is NOT safe for low-acid foods: botulism risk. Use pressure_canning instead.")

    # Check food/method combination exists in tables
    pt = _get_bw_processing_time(food, jar_size, altitude_ft) if method == "water_bath_canning" else _get_pressure_processing_time(food, jar_size)

    if pt is None:
        raise PreservationError(f"No USDA/NCHFP tabulated processing time for food='{food}', method='{method}', jar_size='{jar_size}', altitude={altitude_ft:.0f} ft. Refusing to estimate.")

# --------------------------------------------------------------------------- altitude-adjusted canning

def altitude_adjusted_processing(
    food: str,
    method: str,
    jar_size: str,
    altitude_ft: float,
    gauge_type: str = "dial",
) -> CanningResult:
    """Calculate altitude-adjusted canning processing time using USDA tabulated values.

    Uses discrete altitude bands (0-1000, 1001-3000, 3001-6000, 6001+ ft water-bath;
    0-2000, 2001-4000, 4001-6000, 6001-8000 ft dial-gauge; 0-1000, 1001+ ft weighted-gauge).
    Never interpolates. Refuses (clear error) when no tabulated entry exists.
    Low-acid foods are rejected for water_bath_canning (botulism risk).
    """
    _validate_canning_inputs(food, method, jar_size, altitude_ft, gauge_type=gauge_type)

    pt = _get_processing_time(food, method, jar_size, altitude_ft)
    if pt is None:
        raise PreservationError(f"No USDA/NCHFP tabulated processing time for food='{food}', method='{method}', jar_size='{jar_size}', altitude={altitude_ft:.0f} ft.")

    processing_min, altitude_band, source = pt

    gauge_type_out: str | None = None
    pressure_psi: int | None = None
    inch_headspace = 0.5

    if method == "pressure_canning":
        if gauge_type not in ("dial", "weighted"):
            raise PreservationError(f"Unknown pressure gauge type '{gauge_type}'. Must be 'dial' or 'weighted'.")
        band_fn = _get_pressure_dial_band if gauge_type == "dial" else _get_pressure_weighted_band
        pressure_band = band_fn(altitude_ft)
        if pressure_band is None:
            raise PreservationError(f"No USDA pressure-gauge altitude band for {altitude_ft:.0f} ft.")
        altitude_band = pressure_band
        pressure_psi = _get_pressure_psi(altitude_ft, gauge_type)
        if pressure_psi is None:
            raise PreservationError(f"No USDA tabulated {gauge_type}-gauge PSI for altitude {altitude_ft:.0f} ft. Refusing to guess.")
        gauge_type_out = gauge_type
        inch_headspace = _get_headspace(food, method)
    else:
        inch_headspace = _get_headspace(food, method)

    acid_info = _get_acidification(food, jar_size)
    if acid_info:
        acidification_needed, acid_type, acid_amount = acid_info
    else:
        acidification_needed = False
        acid_type = "none"
        acid_amount = ""

    return CanningResult(
        method=method,
        food=food,
        jar_size=jar_size,
        altitude_ft=altitude_ft,
        altitude_band=altitude_band or "",
        base_processing_min=processing_min,
        adjusted_processing_min=processing_min,  # Already altitude-adjusted from table
        acidification_needed=acidification_needed,
        acid_type=acid_type,
        acid_amount=acid_amount,
        source=source,
        headspace_inches=inch_headspace,
        pressure_psi=pressure_psi,
        gauge_type=gauge_type_out,
    )


def rule_of_thumb_processing(
    kind: str,
    sea_level_time_min: float,
    altitude_ft: float,
) -> CanningResult:
    """Rule-of-thumb altitude adjustment for a high-acid-kind BW recipe NOT in the table.

    Brief rule 2: high-acid-kind BW recipe (jam, jelly, fruit preserve, vinegar pickles)
    NOT in the published tables. Person enters the recipe's own sea-level time (<=20 min);
    the tool adds 1 min per 1000 ft above 1000, rounded UP to the next whole 1000 ft.
    Refuses, with a clear error, for: >20 min, in-table food, tomatoes, any low-acid food,
    unknown foods not in the explicit high-acid allowlist, and altitudes above 8000 ft.
    The result is labeled 'Rule of thumb, not a published time'.
    Jar size and headspace are not specified by the rule of thumb; follow your recipe.
    """
    _load_usda_tables()
    kind_norm = re.sub(r"[^a-z0-9_]+", "_", (kind or "").strip().lower()).strip("_")
    if not kind_norm:
        raise PreservationError("Recipe kind is required (e.g. 'jam', 'jelly', 'fruit preserve', 'vinegar pickles').")

    # Check against explicit high-acid allowlist (not just "not low-acid")
    if kind_norm not in RULE_OF_THUMB_HIGH_ACID_ALLOWLIST:
        raise PreservationError(
            f"'{kind}' is not a recognized high-acid recipe kind for the rule of thumb. "
            f"Allowed kinds: {', '.join(sorted(RULE_OF_THUMB_HIGH_ACID_ALLOWLIST))}. "
            f"Use altitude_adjusted_processing for tabulated foods."
        )

    if kind_norm.startswith("tomato"):
        raise PreservationError(f"'{kind}' is a tomato: tomatoes are in the published tables. Use altitude_adjusted_processing instead.")

    if _in_any_table(kind_norm):
        raise PreservationError(f"'{kind}' is in the published tables. Use altitude_adjusted_processing instead.")

    if not math.isfinite(sea_level_time_min) or sea_level_time_min <= 0:
        raise PreservationError(f"Sea-level time {sea_level_time_min!s} min is not a finite positive number.")
    if sea_level_time_min > RULE_OF_THUMB_MAX_SEA_LEVEL_MIN:
        raise PreservationError(f"Rule of thumb only applies to sea-level times <= {RULE_OF_THUMB_MAX_SEA_LEVEL_MIN} min; got {sea_level_time_min} min. Use a tested recipe instead.")

    if not math.isfinite(altitude_ft) or altitude_ft < 0:
        raise PreservationError(f"Altitude {altitude_ft!s} ft is not a valid non-negative altitude.")
    if altitude_ft > RULE_OF_THUMB_MAX_ALT_FT:
        raise PreservationError(f"Rule of thumb only applies up to {RULE_OF_THUMB_MAX_ALT_FT} ft altitude; got {altitude_ft:.0f} ft. Use a tested recipe instead.")

    # 1 min per 1000 ft above 1000, rounded UP to the next whole 1000 ft.
    # ALWAYS round UP: 12.5 minutes becomes 13, not 12.
    blocks_above_1000 = 0
    if altitude_ft > 1000:
        blocks_above_1000 = math.ceil((altitude_ft - 1000) / 1000.0)
    base_min = math.ceil(sea_level_time_min)
    adjusted = base_min + blocks_above_1000

    source = "Rule of thumb (not a published USDA/NCHFP time). Label: 'Rule of thumb, not a published time'."
    band = _get_bw_altitude_band(altitude_ft) or "unknown"

    return CanningResult(
        method="water_bath_canning",
        food=kind_norm,
        jar_size=None,
        altitude_ft=altitude_ft,
        altitude_band=band,
        base_processing_min=base_min,
        adjusted_processing_min=adjusted,
        acidification_needed=False,
        acid_type="none",
        acid_amount="",
        source=source,
        headspace_inches=None,
        gauge_type=None,
        pressure_psi=None,
        rule_of_thumb=True,
        rule_of_thumb_note=RULE_OF_THUMB_LABEL,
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
    Each acid option is multiplied by the batch size independently.
    """
    tables = _load_usda_tables()
    valid_jar_sizes = tables.get("jar_sizes", ["pint", "quart"])
    if jar_size not in valid_jar_sizes:
        raise PreservationError(f"Invalid jar size '{jar_size}'. Must be one of: {', '.join(valid_jar_sizes)}")

    if not isinstance(batch_jars, int) or isinstance(batch_jars, bool) or batch_jars < 1 or batch_jars > 10000:
        raise PreservationError(f"Batch jars must be an integer between 1 and 10,000; got {batch_jars!s}.")

    acid_info = _get_acidification(food, jar_size)
    if not acid_info:
        raise PreservationError(f"No USDA tabulated acidification amount for food='{food}', jar_size='{jar_size}'. Refusing to estimate.")

    acidification_needed, acid_type, acid_per_jar = acid_info

    # Split the per-jar acid options and multiply each by batch_jars independently
    acid_options = [opt.strip() for opt in acid_per_jar.split(" or ")]
    multiplied_options = [f"{batch_jars} x {opt}" for opt in acid_options]
    total_acid = " OR ".join(multiplied_options)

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
        headspace_inches=0.5,
    )

# --------------------------------------------------------------------------- tincture/oxymel/glycerite/infused-oil/salve calculators

def _guard_weight_oz(herb: str, weight: float, label: str) -> float:
    if not math.isfinite(weight):
        raise PreservationError(f"{label} must be a finite number, not {weight!s}.")
    if weight <= 0:
        raise PreservationError(f"{label} must be greater than zero; got {weight!s}.")
    if weight > MAX_WEIGHT_OZ:
        raise PreservationError(f"{label} is too large ({weight!s} oz). Maximum is {MAX_WEIGHT_OZ} oz.")
    return weight


def _guard_volume_fl_oz(volume: float, label: str) -> float:
    if not math.isfinite(volume):
        raise PreservationError(f"{label} must be a finite number, not {volume!s}.")
    if volume <= 0:
        raise PreservationError(f"{label} must be greater than zero; got {volume!s}.")
    if volume > MAX_LIQUID_FL_OZ:
        raise PreservationError(f"{label} is too large ({volume!s} fl oz). Maximum is {MAX_LIQUID_FL_OZ} fl oz.")
    return volume


def tincture_ratio(
    herb: str,
    herb_form: str,
    herb_weight_oz: float,
    alcohol_type: str = "vodka",
) -> TinctureResult:
    """Calculate tincture ratios.

    Dried herbs use TINCTURE_DRIED_RATIO (1:5), fresh herbs use TINCTURE_FRESH_RATIO (1:2).
    Weight : volume ratio, stated plainly.
    """
    if not (herb or "").strip():
        raise PreservationError("Herb name is required.")
    if herb_form not in ("dried", "fresh"):
        raise PreservationError(f"Herb form must be 'dried' or 'fresh'; got '{herb_form}'.")
    weight = _guard_weight_oz(herb, herb_weight_oz, "Herb weight")

    ratio = TINCTURE_DRIED_RATIO if herb_form == "dried" else TINCTURE_FRESH_RATIO
    alcohol_fl_oz = weight * ratio
    return TinctureResult(
        herb=herb.strip(),
        herb_form=herb_form,
        herb_weight_oz=weight,
        alcohol_type=(alcohol_type or "vodka").strip(),
        alcohol_volume_fl_oz=round(alcohol_fl_oz, 1),
        ratio_label=f"1:{ratio} ({herb_form})",
    )


def oxymel_ratio(herb: str, honey_fl_oz: float) -> OxymelResult:
    """Calculate oxymel ratios (honey : vinegar = 1:1 by volume)."""
    if not (herb or "").strip():
        raise PreservationError("Herb name is required.")
    honey = _guard_volume_fl_oz(honey_fl_oz, "Honey volume")
    vinegar_fl_oz = honey * OXYMEL_HONEY_VINEGAR_RATIO
    return OxymelResult(
        herb=herb.strip(),
        honey_fl_oz=round(honey, 1),
        vinegar_fl_oz=round(vinegar_fl_oz, 1),
    )


def glycerite_ratio(
    herb: str,
    herb_form: str,
    herb_weight_oz: float,
) -> GlyceriteResult:
    """Calculate glycerite ratios.

    Dried herb: 1 part herb (oz) to 5 parts liquid (fl oz), liquid = 75% glycerin, 25% water.
    Fresh herb: 1 part herb (oz) to 2 parts liquid (fl oz), 100% glycerin.
    Never return a mix under 60% glycerin.
    """
    if not (herb or "").strip():
        raise PreservationError("Herb name is required.")
    if herb_form not in ("dried", "fresh"):
        raise PreservationError(f"Herb form must be 'dried' or 'fresh'; got '{herb_form}'.")
    weight = _guard_weight_oz(herb, herb_weight_oz, "Herb weight")

    if herb_form == "dried":
        liquid_fl_oz = weight * GLYCERITE_DRIED_LIQUID_RATIO
        glycerin_fl_oz = liquid_fl_oz * GLYCERITE_DRIED_GLYCERIN_PCT
        water_fl_oz = liquid_fl_oz * GLYCERITE_DRIED_WATER_PCT
        glycerin_pct = GLYCERITE_DRIED_GLYCERIN_PCT * 100
    else:  # fresh
        liquid_fl_oz = weight * GLYCERITE_FRESH_LIQUID_RATIO
        glycerin_fl_oz = liquid_fl_oz * GLYCERITE_FRESH_GLYCERIN_PCT
        water_fl_oz = liquid_fl_oz * GLYCERITE_FRESH_WATER_PCT
        glycerin_pct = GLYCERITE_FRESH_GLYCERIN_PCT * 100

    # Safety check: never return a mix under 60% glycerin
    if glycerin_pct < GLYCERITE_MIN_GLYCERIN_PCT * 100:
        raise PreservationError(f"Calculated glycerin percentage ({glycerin_pct:.0f}%) is below the 60% minimum for preservation safety.")

    return GlyceriteResult(
        herb=herb.strip(),
        herb_form=herb_form,
        herb_weight_oz=weight,
        glycerin_fl_oz=round(glycerin_fl_oz, 1),
        water_fl_oz=round(water_fl_oz, 1),
        glycerin_pct=round(glycerin_pct, 1),
    )


def infused_oil_ratio(herb: str, herb_form: str, herb_weight_oz: float) -> InfusedOilResult:
    """Calculate infused oil ratios.

    Dried herb only: 1 oz herb to 5 fl oz oil (for skin use such as salves).
    Not for eating or canning.
    """
    if not (herb or "").strip():
        raise PreservationError("Herb name is required.")
    if herb_form != "dried":
        raise PreservationError(f"Infused oil only supports dried herb form; got '{herb_form}'. Fresh herb is not supported for infused oils (botulism risk).")
    weight = _guard_weight_oz(herb, herb_weight_oz, "Herb weight")

    oil_fl_oz = weight * INFUSED_OIL_DRIED_RATIO

    return InfusedOilResult(
        herb=herb.strip(),
        herb_form="dried",
        herb_weight_oz=weight,
        oil_fl_oz=round(oil_fl_oz, 1),
        note="For skin use such as salves. Not for eating or canning.",
    )


def salve_ratio(oil_fl_oz: float) -> SalveResult:
    """Calculate salve ratios.

    Oil : beeswax = 4:1 by volume : weight (infused oil : beeswax, plus 5% essential oils).
    """
    oil = _guard_volume_fl_oz(oil_fl_oz, "Infused oil volume")
    beeswax_oz = oil / SALVE_OIL_BEESWAX_RATIO
    essential_oils_fl_oz = oil * 0.05  # 5% essential oils
    return SalveResult(
        oil_fl_oz=round(oil, 1),
        beeswax_oz=round(beeswax_oz, 1),
        essential_oils_fl_oz=round(essential_oils_fl_oz, 2),
    )

# --------------------------------------------------------------------------- lacto-fermentation brine calculator

def brine_calculator(
    vegetable: str,
    water_weight_g: float = 0.0,
    brine_strength: str = "sauerkraut",
    vegetable_weight_g: float = 0.0,
) -> BrineResult:
    """Calculate lacto-fermentation brine amounts using published NCHFP recipes.

    - Sauerkraut: 2.25-2.5% of CABBAGE weight (NCHFP: 3 tbsp canning salt per 5 lb cabbage).
      Uses the cabbage weight, not water weight. Midpoint 2.375% used.
      Water weight is optional; if provided, used only for volume reporting.
    - Dill pickles: per 4 lb pickling cucumbers, 1/2 cup salt, 1/4 cup vinegar (5%), 8 cups water (NCHFP).
      Scales by cucumber weight. Water weight is not required; volumes given as recipe states.
    Salt type: canning or pickling salt.
    """
    if brine_strength not in ("sauerkraut", "dill_pickles"):
        raise PreservationError(f"Unknown brine strength '{brine_strength}'. Must be 'sauerkraut' or 'dill_pickles'.")

    if not (vegetable or "").strip():
        raise PreservationError("Vegetable name is required.")

    if brine_strength == "sauerkraut":
        if vegetable_weight_g <= 0:
            raise PreservationError("Cabbage weight (vegetable_weight_g) is required for sauerkraut method.")
        if not math.isfinite(vegetable_weight_g) or vegetable_weight_g > MAX_VEGETABLE_WEIGHT_G:
            raise PreservationError(f"Cabbage weight must be a finite positive number up to {MAX_VEGETABLE_WEIGHT_G} g.")
        # NCHFP https://nchfp.uga.edu/how/ferment/recipes/sauerkraut/ 2.25-2.5% of cabbage weight (midpoint 2.375%) for salt weight
        # AND 3 tablespoons canning salt per 5 lb cabbage for kitchen measure
        method_name = "cabbage_weight"
        source = "NCHFP: 3 tablespoons canning salt per 5 lb cabbage (2.25-2.5% of cabbage weight)"
        # Water weight is optional for sauerkraut; if provided, use for volume reporting
        if water_weight_g > 0:
            if not math.isfinite(water_weight_g):
                raise PreservationError("Water weight must be a finite number of grams for volume reporting.")
            water_cups = water_weight_g / 236.588
        else:
            water_cups = 0.0
        # Salt weight from percentage (midpoint 2.375%)
        pct = (BRINE_SAUERKRAUT_MIN + BRINE_SAUERKRAUT_MAX) / 2.0
        salt_g = vegetable_weight_g * pct / 100.0
        salt_oz = salt_g / 28.3495
        # Salt in tablespoons from NCHFP recipe https://nchfp.uga.edu/how/ferment/recipes/sauerkraut/ 3 tbsp per 5 lb (2268g) cabbage
        SALT_TBSP_PER_5LB_CABBAGE = 3.0
        CABBAGE_5LB_G = 2268.0
        salt_tbsp = (vegetable_weight_g / CABBAGE_5LB_G) * SALT_TBSP_PER_5LB_CABBAGE
        vegetable_weight_out = round(vegetable_weight_g, 1)
        # Return salt_cups and salt_tbsp for kitchen measures; vinegar is None for sauerkraut
        salt_cups = salt_g / SALT_CUP_TO_GRAMS
        vinegar_cups = None
    else:  # dill_pickles
        if vegetable_weight_g <= 0:
            raise PreservationError("Cucumber weight (vegetable_weight_g) is required for dill pickles method.")
        if not math.isfinite(vegetable_weight_g) or vegetable_weight_g > MAX_VEGETABLE_WEIGHT_G:
            raise PreservationError(f"Cucumber weight must be a finite positive number up to {MAX_VEGETABLE_WEIGHT_G} g.")
        # Scale from NCHFP recipe: per 4 lb (1814.37g) cucumbers -> 1/2 cup salt, 1/4 cup vinegar (5%), 8 cups water https://nchfp.uga.edu/how/ferment/recipes/dill-pickles/
        scale = vegetable_weight_g / (DILL_PICKLE_CUCUMBER_LB * 453.592)  # 4 lb in grams
        salt_g = DILL_PICKLE_SALT_CUPS * SALT_CUP_TO_GRAMS * scale
        salt_oz = salt_g / 28.3495
        water_cups = DILL_PICKLE_WATER_CUPS * scale
        vinegar_cups = DILL_PICKLE_VINEGAR_CUPS * scale
        method_name = "dill_pickle_recipe"
        source = "NCHFP: Dill pickles - per 4 lb pickling cucumbers, 1/2 cup salt, 1/4 cup vinegar (5%), 8 cups water"
        vegetable_weight_out = round(vegetable_weight_g, 1)
        # Dill pickles: salt in cups; vinegar in cups
        salt_cups = DILL_PICKLE_SALT_CUPS * scale
        salt_tbsp = None

    return BrineResult(
        vegetable=vegetable.strip(),
        vegetable_weight_g=vegetable_weight_out,
        water_weight_g=round(water_weight_g, 1) if brine_strength == "sauerkraut" and water_weight_g > 0 else round(water_cups * 236.588, 1),
        brine_strength=brine_strength,
        salt_g=round(salt_g, 1),
        salt_oz=round(salt_oz, 2),
        water_cups=round(water_cups, 2),
        method=method_name,
        source=source,
        salt_cups=round(salt_cups, 3) if salt_cups is not None else None,
        salt_tbsp=round(salt_tbsp, 2) if salt_tbsp is not None else None,
        vinegar_cups=round(vinegar_cups, 3) if vinegar_cups is not None else None,
    )

# --------------------------------------------------------------------------- dehydration guide

def dehydration_guide(food_type: str) -> DehydrationResult:
    """Get dehydration temperature and conditioning guide for a food type.

    Refuses unknown food types (no guessing).
    Meat and poultry require a pre-heat step per USDA FSIS and NCHFP jerky guidelines.
    Times are ranges from NCHFP recipes; for fruits/vegetables, follow the NCHFP page for specific foods.
    """
    if food_type not in DEHYDRATION_TEMPS:
        raise PreservationError(f"Unknown food type '{food_type}'. Must be one of: {', '.join(sorted(DEHYDRATION_TEMPS))}.")
    temp_min, temp_max = DEHYDRATION_TEMPS[food_type]
    time_range = DEHYDRATION_TIMES[food_type]
    source = DEHYDRATION_SOURCES.get(food_type, "NCHFP")

    # Pre-heat step for meat and poultry (jerky)
    preheat_step = None
    if food_type == "meat":
        preheat_step = "CRITICAL SAFETY STEP: Heat meat strips in marinade before drying, OR heat in 275°F oven for 10 minutes after drying (strips up to 1/4 inch) to 160°F internal (USDA FSIS 'Jerky and Food Safety'; NCHFP 'Making Jerky'). Then dry at 140°F."
    elif food_type == "poultry":
        preheat_step = "CRITICAL SAFETY STEP: Heat poultry to 165°F internal temperature BEFORE dehydrating (USDA FSIS 'Jerky and Food Safety'). Then dry at 140°F."

    # Condition/dryness test per NCHFP page for each food type
    if food_type == "herbs":
        condition = "Dry at 95-115°F (up to 125°F in humid areas) for 1-4 hours until herbs crumble easily and stems snap."
    elif food_type == "meat":
        condition = "Dry at 140°F for 10-24 hours (less if heated in marinade). First check after 3 hours. Done when a test piece cracks but does not break when bent. Keeps 2 weeks at room temperature in sealed container."
    elif food_type == "poultry":
        condition = "Dry at 140°F for 10-24 hours (less if heated in marinade). First check after 3 hours. Done when a test piece cracks but does not break when bent. Poultry must reach 165°F internal before drying."
    elif food_type in ("fruits", "vegetables"):
        condition = f"Follow the NCHFP page for {food_type} - temperature and time vary by specific food. No single value is published."
    else:
        condition = f"Dry at {temp_min}-{temp_max}°F"

    # Return time range (min, max) instead of midpoint
    time_min_hours: float | None = None
    time_max_hours: float | None = None
    if isinstance(time_range, tuple):
        time_min_hours = time_range[0]
        time_max_hours = time_range[1]

    # For fruits/vegetables with (0, 0) temp range, return None for temps to signal "follow the page"
    if food_type in ("fruits", "vegetables"):
        temp_min, temp_max = None, None

    return DehydrationResult(
        food_type=food_type,
        temp_min_f=temp_min,
        temp_max_f=temp_max,
        time_min_hours=time_min_hours,
        time_max_hours=time_max_hours,
        condition=condition,
        preheat_step=preheat_step,
        source=source,
    )

# --------------------------------------------------------------------------- shelf-life dates

def shelf_life(method: str, packed_date: str | None = None, food: str = "") -> dict:
    """Return shelf-life guidance for a preservation method, with an optional use-by date.

    Uses the catalog's per-method `use_by_months` and storage notes (USDA/NCHFP/Ball
    general guidance). Refuses unknown methods. `packed_date` is ISO YYYY-MM-DD; when
    given and the method has a positive quality window, a recommended use-by date is
    computed (calendar-month arithmetic, clamped to the last day of the target month).
    If the method has no catalog quality window, `use_by_date` is null and
    `use_by_date_note` explains why.
    """
    data = _preservation_catalog()
    methods = data.get("methods", {})
    aliases = data.get("method_aliases", {})
    key = (method or "").strip().lower()
    key = aliases.get(key, key)
    if key not in methods:
        known = ", ".join(sorted(methods.keys()))
        raise PreservationError(f"Unknown preservation method '{method}'. Must be one of: {known}.")
    info = methods[key]
    months = info.get("use_by_months")
    storage = info.get("storage", "")
    label = info.get("label", key)
    use_by_date = None
    use_by_date_note = None
    if packed_date:
        packed_date = packed_date.strip()
        m = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", packed_date)
        if not m:
            raise PreservationError(f"packed_date must be ISO YYYY-MM-DD; got '{packed_date}'.")
        year, month, day = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if month < 1 or month > 12 or day < 1 or day > 31:
            raise PreservationError(f"packed_date is not a valid calendar date: '{packed_date}'.")
        if isinstance(months, (int, float)) and months > 0:
            # calendar-month add, clamped to last day of target month
            import calendar as _cal
            total_months = (year * 12 + (month - 1)) + int(months)
            target_year = total_months // 12
            target_month = total_months % 12 + 1
            last_day = _cal.monthrange(target_year, target_month)[1]
            target_day = min(day, last_day)
            use_by_date = f"{target_year:04d}-{target_month:02d}-{target_day:02d}"
        else:
            use_by_date_note = "No catalog quality window (use_by_months) for this method, so a use-by date cannot be computed."
    source = data.get("source", "USDA Complete Guide to Home Canning (2015) / NCHFP / Ball Blue Book")
    result = {
        "method": key,
        "method_label": label,
        "food": (food or "").strip(),
        "packed_date": packed_date or None,
        "use_by_months": months,
        "use_by_date": use_by_date,
        "storage": storage,
        "source": source,
        "note": "Quality guideline (best quality window), not a safety guarantee. Discard any jar with a bad seal, bulging lid, spurting, mold, or off smell; when in doubt, throw it out.",
    }
    if use_by_date_note:
        result["use_by_date_note"] = use_by_date_note
    return result


# --------------------------------------------------------------------------- jars needed for harvest weight

def jars_needed(food: str, jar_size: str, harvest_weight_lb: float) -> dict:
    """Estimate jars needed for a harvest weight using USDA/NCHFP yield estimates.

    Data-driven from catalog `yield_lb_per_jar`. Refuses unknown foods or jar sizes
    and non-positive/invalid weights. Never guesses.
    """
    data = _preservation_catalog()
    tables = data.get("usda_canning_tables", {})
    valid_jar_sizes = tables.get("jar_sizes", ["pint", "quart"])
    if jar_size not in valid_jar_sizes:
        raise PreservationError(f"Invalid jar size '{jar_size}'. Must be one of: {', '.join(valid_jar_sizes)}.")
    if not math.isfinite(harvest_weight_lb) or harvest_weight_lb <= 0:
        raise PreservationError(f"Harvest weight must be a positive number of pounds; got {harvest_weight_lb!s}.")
    if harvest_weight_lb > 5000:
        raise PreservationError(f"Harvest weight is too large ({harvest_weight_lb!s} lb). Maximum is 5000 lb.")

    yields = data.get("yield_lb_per_jar", {})
    foods = yields.get("foods", {})
    food_key = (food or "").strip().lower()
    if food_key not in foods:
        known = ", ".join(sorted(foods.keys()))
        raise PreservationError(
            f"No USDA/NCHFP yield estimate for food='{food}'. "
            f"Known foods: {known}. Refusing to estimate."
        )
    entry = foods[food_key]
    lb_per_jar = entry.get(jar_size)
    if not isinstance(lb_per_jar, (int, float)) or lb_per_jar <= 0:
        raise PreservationError(f"No {jar_size} yield estimate for food='{food}'. Refusing to estimate.")

    jars = math.ceil(harvest_weight_lb / float(lb_per_jar) - 1e-9)
    if jars < 1:
        jars = 1
    return {
        "food": food_key,
        "food_label": entry.get("label", food_key),
        "jar_size": jar_size,
        "harvest_weight_lb": round(float(harvest_weight_lb), 3),
        "lb_per_jar": float(lb_per_jar),
        "jars_needed": jars,
        "source": entry.get("source", yields.get("source", "USDA Complete Guide to Home Canning (2015) / NCHFP")),
        "note": yields.get("note", "Estimate; actual yield varies."),
    }


# --------------------------------------------------------------------------- blanching timer / guide

def blanching_guide(vegetable: str) -> dict:
    """Return blanching time and prep for freezing a vegetable (NCHFP).

    Data-driven from catalog `blanching_times`. Refuses unknown vegetables.
    """
    data = _preservation_catalog()
    table = data.get("blanching_times", {})
    vegs = table.get("vegetables", {})
    key = (vegetable or "").strip().lower()
    if key not in vegs:
        known = ", ".join(sorted(vegs.keys()))
        raise PreservationError(
            f"No NCHFP blanching time for vegetable='{vegetable}'. "
            f"Known vegetables: {known}. Refusing to estimate."
        )
    entry = vegs[key]
    minutes = entry.get("minutes")
    if minutes is None or not isinstance(minutes, (int, float)) or minutes < 0:
        raise PreservationError(f"No valid blanching time for vegetable='{vegetable}'.")
    return {
        "vegetable": key,
        "label": entry.get("label", key),
        "minutes": float(minutes),
        "method": entry.get("method", "boiling_water"),
        "prep": entry.get("prep", ""),
        "cooling": "Cool immediately in ice water for the same time as blanching, then drain well." if float(minutes) > 0 else "No ice-water blanching step needed.",
        "source": entry.get("source", table.get("source", "NCHFP / USDA")),
        "note": table.get("note", ""),
    }


# --------------------------------------------------------------------------- canning checklist

def _inches(value: float) -> str:
    """Headspace the way recipes print it: 1 1/4, not 1.25."""
    whole, part = divmod(value, 1)
    fraction = {0.25: "1/4", 0.5: "1/2", 0.75: "3/4"}.get(part, "")
    return " ".join(x for x in (str(int(whole)) if whole else "", fraction) if x) or str(value)


def build_canning_checklist(
    method: str,
    food: str,
    jar_size: str,
    altitude_ft: float,
    gauge_type: str = "dial",
) -> CanningChecklist:
    """The steps for canning one food, with the published time for this altitude.

    The time is looked up here, never taken from the caller.
    """
    _validate_canning_inputs(food, method, jar_size, altitude_ft, gauge_type=gauge_type)

    pt = _get_processing_time(food, method, jar_size, altitude_ft)
    if pt is None:
        raise PreservationError(f"No USDA/NCHFP tabulated processing time for food='{food}', method='{method}', jar_size='{jar_size}', altitude={altitude_ft:.0f} ft.")

    processing_min, altitude_band, source = pt
    headspace = _get_headspace(food, method)

    pressure_psi: int | None = None
    if method == "pressure_canning":
        pressure_psi = _get_pressure_psi(altitude_ft, gauge_type)

    acid_info = _get_acidification(food, jar_size)
    acid_amount = acid_info[2] if acid_info else ""
    acid_needed = acid_info is not None

    note = f"Uses USDA/NCHFP tabulated values ({source})."
    steps: list[ChecklistStep] = []

    def add(instruction: str, **timer) -> None:
        steps.append(ChecklistStep(step_number=len(steps) + 1, instruction=instruction, **timer))

    # https://nchfp.uga.edu/how/can/general-information/using-boiling-water-canners/ (NCHFP)
    # https://nchfp.uga.edu/how/can/general-information/using-pressure-canners/ (NCHFP)
    if processing_min < 10:
        minutes = 10 + (math.ceil((altitude_ft - 1000) / 1000.0) if altitude_ft > 1000 else 0)
        add(f"Sterilize the empty jars: boil them for {minutes} minutes.", timer_minutes=minutes,
            timer_title="Sterilize the jars", timer_button="The jars are boiling")
    else:
        add("Wash the jars and lids in hot soapy water and keep the jars hot.")
    if method == "pressure_canning":
        add("Check that the vent pipe is clear. Put the rack and 2 to 3 inches of hot water in the canner.")
    else:
        add("Put the rack in the canner and heat enough water to cover the filled jars by 1 to 2 inches.")
    add("Prepare the food as your tested recipe says.")
    if acid_needed:
        add(f"Put the acid in each empty {jar_size} jar first: {acid_amount}.")
    add(f"Fill the jars, leaving {_inches(headspace)} inch headspace. Remove air bubbles and fill up again if needed.")
    add("Wipe the rims, put on the lids and turn the bands finger-tight.")
    if method == "pressure_canning":
        add("Set the jars on the rack and lock the lid. Leave the weight off or the petcock open.")
        add("On high heat, wait for a steady stream of steam, then let it flow for 10 minutes. This drives out the "
            "air; with air inside, the jars do not get hot enough.",
            timer_minutes=10, timer_title="Vent the canner", timer_button="Steam is flowing steadily")
        ready = (f"the dial shows {pressure_psi} psi" if gauge_type == "dial"
                 else f"the {pressure_psi} pound weight jiggles or rocks")
        add(f"Put the weight on or close the petcock. When {ready}, process for {processing_min} minutes. If the "
            f"pressure ever falls below {pressure_psi} psi, bring it back and start the full time again.",
            timer_minutes=processing_min, timer_title="Process the jars",
            timer_button=f"Pressure is at {pressure_psi} psi")
        add("Turn off the heat and let the pressure drop to zero by itself. Never cool the canner with water or open "
            "the vent early.")
        add("Take off the weight or open the petcock, wait 10 minutes, then open the lid away from your face.",
            timer_minutes=10, timer_title="Open the canner", timer_button="Pressure is at zero, weight is off")
    else:
        add(f"Lower the jars into the canner. The water must stand at least {2 if processing_min > 30 else 1} "
            f"inch{'es' if processing_min > 30 else ''} above the jars.")
        add(f"Cover, and when the water boils hard, process for {processing_min} minutes. If it stops boiling, bring "
            "it back to a boil and start the full time again.",
            timer_minutes=processing_min, timer_title="Process the jars", timer_button="The water is boiling hard")
        add("Turn off the heat, take off the lid and wait 5 minutes.", timer_minutes=5,
            timer_title="Take out the jars", timer_button="The heat is off")
    add("Lift the jars straight up and let them cool for 12 to 24 hours without touching the bands.", reminder_24h=True)
    add("Press the middle of each lid: it must not spring back. Put a jar that did not seal in the fridge and eat it "
        "soon, freeze it, or process it again within 24 hours with a new lid.")

    return CanningChecklist(
        method=method,
        food=food,
        jar_size=jar_size,
        altitude_ft=altitude_ft,
        altitude_band=altitude_band,
        processing_min=processing_min,
        steps=steps,
        headspace_inches=headspace,
        pressure_psi=pressure_psi,
        gauge_type=gauge_type if method == "pressure_canning" else None,
        note=note,
        acid_amount=acid_amount,
        source=source,
    )

# --------------------------------------------------------------------------- supplies/tools export

def supplies_export() -> list[dict]:
    """Export supplies and tools from the preservation catalog.

    Returns deduplicated concrete supplies with category metadata.
    Categories are separate from supplies to avoid duplicate keys/ids in the UI.
    """
    data = _preservation_catalog()
    categories = data.get("supply_categories", [])
    methods = data.get("methods", {})

    # Collect all unique supplies from methods
    supply_set: set[str] = set()
    for _method_key, method_info in methods.items():
        supplies = method_info.get("supplies", [])
        for supply in supplies:
            supply_set.add(supply.strip())

    # Also collect from combos
    combos = data.get("combos", [])
    for combo in combos:
        supplies = combo.get("supplies", [])
        for supply in supplies:
            supply_set.add(supply.strip())

    # Build category metadata
    category_list = []
    for cat in categories:
        cat_key = cat.get("key", "")
        cat_label = cat.get("label", "")
        match_words = cat.get("match", [])
        category_list.append({
            "category": cat_label,
            "category_key": cat_key,
            "match_keywords": match_words,
        })

    # Build deduplicated supply entries with category assignment
    supply_list = []
    for supply in sorted(supply_set):
        # Determine category by matching keywords
        assigned_category = "Other"
        for cat in categories:
            match_words = cat.get("match", [])
            for kw in match_words:
                if kw.lower() in supply.lower():
                    assigned_category = cat.get("label", "Other")
                    break
            if assigned_category != "Other":
                break

        supply_list.append({
            "supply": supply,
            "category": assigned_category,
            "id": supply.lower().replace(" ", "-").replace("/", "-").replace(".", ""),
        })

    return {
        "categories": category_list,
        "supplies": supply_list,
    }

# --------------------------------------------------------------------------- public API

__all__ = [
    "BrineResult",
    "CanningChecklist",
    "CanningResult",
    "ChecklistStep",
    "DehydrationResult",
    "GlyceriteResult",
    "InfusedOilResult",
    "OxymelResult",
    "SalveResult",
    "TinctureResult",
    "altitude_adjusted_processing",
    "batch_acidification",
    "brine_calculator",
    "build_canning_checklist",
    "dehydration_guide",
    "glycerite_ratio",
    "infused_oil_ratio",
    "oxymel_ratio",
    "rule_of_thumb_processing",
    "salve_ratio",
    "supplies_export",
    "tincture_ratio",
]
