"""Unit tests for services/garden/preservation_tools.py.

Brief rule 1-7: every cell of every published table, each band boundary, every
refusal, brine and ratio numbers, checklist semantics, rule of thumb.
"""
from __future__ import annotations

import math
from datetime import date, datetime

import pytest

from services.garden.preservation_tools import (
    altitude_adjusted_processing,
    rule_of_thumb_processing,
    batch_acidification,
    tincture_ratio,
    oxymel_ratio,
    glycerite_ratio,
    infused_oil_ratio,
    salve_ratio,
    maceration_countdown,
    brine_calculator,
    dehydration_guide,
    root_cellar_guide,
    build_canning_checklist,
    supplies_export,
    RULE_OF_THUMB_LABEL,
)

FULL_SOURCE = "USDA Complete Guide to Home Canning (2015) / NCHFP (https://nchfp.uga.edu/how/can)"

# Expected published values from the brief's tables.
BW_EXPECTED = {
    "tomato_crushed": {
        "pint": {"0-1000": 35, "1001-3000": 40, "3001-6000": 45, "6001+": 50},
        "quart": {"0-1000": 45, "1001-3000": 50, "3001-6000": 55, "6001+": 60},
        "headspace": 0.5,
    },
    "tomato_whole_halved_packed_in_water": {
        "pint": {"0-1000": 40, "1001-3000": 45, "3001-6000": 50, "6001+": 55},
        "quart": {"0-1000": 45, "1001-3000": 50, "3001-6000": 55, "6001+": 60},
        "headspace": 0.5,
    },
    "tomato_sauce": {
        "pint": {"0-1000": 35, "1001-3000": 40, "3001-6000": 45, "6001+": 50},
        "quart": {"0-1000": 40, "1001-3000": 45, "3001-6000": 50, "6001+": 55},
        "headspace": 0.25,
    },
    "apple_sauce": {
        "pint": {"0-1000": 15, "1001-3000": 20, "3001-6000": 20, "6001+": 25},
        "quart": {"0-1000": 20, "1001-3000": 25, "3001-6000": 30, "6001+": 35},
        "headspace": 0.5,
    },
    "peaches_halved_sliced": {
        "pint": {"0-1000": 20, "1001-3000": 25, "3001-6000": 30, "6001+": 35},
        "quart": {"0-1000": 25, "1001-3000": 30, "3001-6000": 35, "6001+": 40},
        "headspace": 0.5,
    },
    "peaches_raw_halved_sliced": {
        "pint": {"0-1000": 25, "1001-3000": 30, "3001-6000": 35, "6001+": 40},
        "quart": {"0-1000": 30, "1001-3000": 35, "3001-6000": 40, "6001+": 45},
        "headspace": 0.5,
    },
    "sliced_apples_hot": {
        "pint": {"0-1000": 20, "1001-3000": 25, "3001-6000": 30, "6001+": 35},
        "quart": {"0-1000": 20, "1001-3000": 25, "3001-6000": 30, "6001+": 35},
        "headspace": 0.5,
    },
    "pears_halved": {
        "pint": {"0-1000": 20, "1001-3000": 25, "3001-6000": 30, "6001+": 35},
        "quart": {"0-1000": 25, "1001-3000": 30, "3001-6000": 35, "6001+": 40},
        "headspace": 0.5,
    },
    "whole_berries_hot": {
        "pint": {"0-1000": 15, "1001-3000": 20, "3001-6000": 20, "6001+": 25},
        "quart": {"0-1000": 15, "1001-3000": 20, "3001-6000": 20, "6001+": 25},
        "headspace": 0.5,
    },
    "whole_berries_raw": {
        "pint": {"0-1000": 15, "1001-3000": 20, "3001-6000": 20, "6001+": 25},
        "quart": {"0-1000": 20, "1001-3000": 25, "3001-6000": 30, "6001+": 35},
        "headspace": 0.5,
    },
}

BW_BAND_ALTITUDE = {"0-1000": 500, "1001-3000": 2000, "3001-6000": 5000, "6001+": 7000}

PRESSURE_EXPECTED = {
    "green_beans": {"pint": 20, "quart": 25},
    "carrots": {"pint": 25, "quart": 30},
    "corn_whole_kernel": {"pint": 55, "quart": 85},
    "potatoes": {"pint": 35, "quart": 40},
    "meat_poultry_strips_cubes": {"pint": 75, "quart": 90},
    "broth_stock": {"pint": 20, "quart": 25},
    "chicken_turkey_stock": {"pint": 20, "quart": 25},
}


class TestWaterBathTableCells:
    """Every cell of the published water-bath table, pint and quart."""

    @pytest.mark.parametrize("food,jar_size,band", [
        (food, jar, band)
        for food in BW_EXPECTED
        for jar in ("pint", "quart")
        for band in ("0-1000", "1001-3000", "3001-6000", "6001+")
    ])
    def test_cell(self, food, jar_size, band):
        result = altitude_adjusted_processing(food, "water_bath_canning", jar_size, BW_BAND_ALTITUDE[band])
        assert result.adjusted_processing_min == BW_EXPECTED[food][jar_size][band]
        assert result.altitude_band == band
        assert result.source == FULL_SOURCE
        assert result.headspace_inches == BW_EXPECTED[food]["headspace"]

    def test_peaches_hot_pint_corrected_75_60(self):
        # Brief: peaches hot pints 20/25/30/35 (not the old 25/30/35/40)
        for band, expected in [("0-1000", 20), ("1001-3000", 25), ("3001-6000", 30), ("6001+", 35)]:
            assert altitude_adjusted_processing("peaches_halved_sliced", "water_bath_canning", "pint", BW_BAND_ALTITUDE[band]).adjusted_processing_min == expected

    def test_pears_hot_pint_corrected(self):
        # Brief: pears hot pints 20/25/30/35
        for band, expected in [("0-1000", 20), ("1001-3000", 25), ("3001-6000", 30), ("6001+", 35)]:
            assert altitude_adjusted_processing("pears_halved", "water_bath_canning", "pint", BW_BAND_ALTITUDE[band]).adjusted_processing_min == expected


class TestPressureTableCells:
    """Every cell of the published pressure-canning table."""

    @pytest.mark.parametrize("food,jar_size", [
        (food, jar) for food in PRESSURE_EXPECTED for jar in ("pint", "quart")
    ])
    def test_cell(self, food, jar_size):
        result = altitude_adjusted_processing(food, "pressure_canning", jar_size, 0)
        assert result.adjusted_processing_min == PRESSURE_EXPECTED[food][jar_size]
        assert result.gauge_type == "dial"
        assert result.pressure_psi == 11
        assert result.headspace_inches == 1.0

    def test_pressure_psi_bands_dial(self):
        for altitude, expected_psi in [(0, 11), (2000, 11), (2001, 12), (4000, 12), (4001, 13), (6000, 13), (6001, 14), (8000, 14)]:
            result = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", altitude)
            assert result.pressure_psi == expected_psi

    def test_pressure_psi_bands_weighted(self):
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 1000, gauge_type="weighted").pressure_psi == 10
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 1001, gauge_type="weighted").pressure_psi == 15
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 15000, gauge_type="weighted").pressure_psi == 15

    def test_pressure_psi_time_flat_vs_altitude(self):
        for alt in (0, 5000, 8000):
            assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", alt).adjusted_processing_min == 20


class TestPhysicalBandBoundaries:
    def test_bw_boundary_1000_1001(self):
        assert altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 1000).adjusted_processing_min == 35
        assert altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 1001).adjusted_processing_min == 40

    def test_bw_boundary_3000_3001(self):
        assert altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 3000).adjusted_processing_min == 40
        assert altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 3001).adjusted_processing_min == 45

    def test_bw_boundary_6000_6001(self):
        assert altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 6000).adjusted_processing_min == 45
        assert altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 6001).adjusted_processing_min == 50

    def test_pressure_dial_boundary_2000_2001(self):
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 2000).pressure_psi == 11
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 2001).pressure_psi == 12

    def test_pressure_dial_boundary_8000_8001(self):
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 8000).pressure_psi == 14
        with pytest.raises(ValueError, match="altitude band"):
            altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 8001)

    def test_weighted_boundary_1000_1001(self):
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 1000, gauge_type="weighted").pressure_psi == 10
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 1001, gauge_type="weighted").pressure_psi == 15


class TestRefusals:
    def test_low_acid_food_rejected_for_water_bath(self):
        with pytest.raises(ValueError, match="low-acid.*botulism risk"):
            altitude_adjusted_processing("green_beans", "water_bath_canning", "pint", 0)
        with pytest.raises(ValueError, match="low-acid.*botulism risk"):
            altitude_adjusted_processing("potatoes", "water_bath_canning", "pint", 0)

    def test_low_acid_allowed_for_pressure(self):
        assert altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 0).adjusted_processing_min == 20

    def test_unknown_food_refused(self):
        with pytest.raises(ValueError, match="No USDA.*tabulated processing time"):
            altitude_adjusted_processing("unknown_food", "water_bath_canning", "pint", 0)

    def test_unknown_jar_size_refused(self):
        with pytest.raises(ValueError, match="Invalid jar size"):
            altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "gallon", 0)

    def test_negative_altitude_refused(self):
        with pytest.raises(ValueError, match="Altitude"):
            altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", -100)

    def test_pressure_refused_above_8000_dial(self):
        with pytest.raises(ValueError, match="altitude band"):
            altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 8001)

    def test_pressure_tomato_refused_not_in_pressure_table(self):
        # Tomatoes are not in the pressure table: refuse (say so).
        with pytest.raises(ValueError, match="No USDA.*tabulated processing time"):
            altitude_adjusted_processing("tomato_crushed", "pressure_canning", "pint", 0)

    def test_half_pint_refused(self):
        with pytest.raises(ValueError, match="Invalid jar size"):
            altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "half_pint", 0)

    def test_washer_food_listed_in_brief(self):
        for food in ("tomato_juice", "apple_juice", "berry_jam", "fruit_puree",
                     "pickles_cucumber_dill", "pickles_cucumber_bread_butter",
                     "pickled_peppers", "salsa"):
            with pytest.raises(ValueError, match="No USDA.*tabulated"):
                altitude_adjusted_processing(food, "water_bath_canning", "pint", 0)


class TestRuleOfThumb:
    def test_jam_10_min_2500_ft(self):
        # 1 min per 1000 ft above 1000, rounded up to next whole 1000 ft
        result = rule_of_thumb_processing("jam", 10, 2500)
        assert result.adjusted_processing_min == 12  # 10 + ceil(1500/1000) = 12
        assert result.rule_of_thumb is True
        assert result.rule_of_thumb_note == RULE_OF_THUMB_LABEL
        assert result.base_processing_min == 10

    def test_jam_10_min_1000_ft(self):
        result = rule_of_thumb_processing("jam", 10, 1000)
        assert result.adjusted_processing_min == 10

    def test_jam_10_min_1001_ft(self):
        result = rule_of_thumb_processing("jam", 10, 1001)
        assert result.adjusted_processing_min == 11

    def test_jam_10_min_8001_ft(self):
        with pytest.raises(ValueError, match="Rule of thumb only applies up to 8000 ft"):
            rule_of_thumb_processing("jam", 10, 8001)

    def test_jam_10_min_8000_ft(self):
        result = rule_of_thumb_processing("jam", 10, 8000)
        assert result.adjusted_processing_min == 10 + math.ceil(7000 / 1000)

    def test_label_is_not_published(self):
        result = rule_of_thumb_processing("vinegar pickles", 15, 0)
        assert result.rule_of_thumb_note == "Rule of thumb, not a published time"
        assert "not a published" in result.source.lower()

    def test_sea_level_time_above_20_refused(self):
        with pytest.raises(ValueError, match="<= 20 min"):
            rule_of_thumb_processing("jam", 21, 0)

    def test_in_table_food_refused(self):
        with pytest.raises(ValueError, match="not a recognized high-acid recipe kind"):
            rule_of_thumb_processing("tomato_crushed", 10, 0)

    def test_tomato_refused(self):
        with pytest.raises(ValueError, match="tomato"):
            rule_of_thumb_processing("tomatoes", 10, 0)

    def test_low_acid_refused(self):
        with pytest.raises(ValueError):
            rule_of_thumb_processing("green beans", 10, 0)

    def test_zero_and_negative_time_refused(self):
        with pytest.raises(ValueError):
            rule_of_thumb_processing("jam", 0, 0)
        with pytest.raises(ValueError):
            rule_of_thumb_processing("jam", -5, 0)

    def test_negative_altitude_refused(self):
        with pytest.raises(ValueError):
            rule_of_thumb_processing("jam", 10, -100)

    def test_empty_kind_refused(self):
        with pytest.raises(ValueError, match="kind"):
            rule_of_thumb_processing("", 10, 0)


class TestBatchAcidification:
    def test_tomato_crushed_pint_batch(self):
        result = batch_acidification("tomato_crushed", "pint", 12)
        assert result.acidification_needed is True
        assert result.jar_size == "pint"
        assert "12 x 1 tbsp lemon juice" in result.acid_amount

    def test_tomato_crushed_quart_batch(self):
        result = batch_acidification("tomato_crushed", "quart", 7)
        assert "7 x 2 tbsp lemon juice" in result.acid_amount

    def test_tomato_sauce_pint_batch(self):
        result = batch_acidification("tomato_sauce", "pint", 24)
        assert "24 x 1 tbsp lemon juice" in result.acid_amount

    def test_figs_pint_batch(self):
        result = batch_acidification("figs", "pint", 10)
        assert result.acidification_needed is True
        assert "10 x 1 tbsp lemon juice" in result.acid_amount

    def test_half_pint_refused(self):
        with pytest.raises(ValueError, match="Invalid jar size"):
            batch_acidification("tomato_crushed", "half_pint", 1)

    def test_unknown_food_refused(self):
        with pytest.raises(ValueError, match="No USDA.*tabulated acidification"):
            batch_acidification("unknown_food", "pint", 5)

    def test_invalid_batch_size_refused(self):
        with pytest.raises(ValueError, match="Batch jars"):
            batch_acidification("tomato_crushed", "pint", 0)


class TestTinctureRatio:
    def test_dried_herb_ratio(self):
        result = tincture_ratio("echinacea", "dried", 2.0)
        assert result.alcohol_volume_fl_oz == 10.0
        assert result.ratio_label == "1:5 (dried)"

    def test_fresh_herb_ratio(self):
        result = tincture_ratio("echinacea", "fresh", 2.0)
        assert result.alcohol_volume_fl_oz == 4.0
        assert result.ratio_label == "1:2 (fresh)"

    def test_zero_weight_refused(self):
        with pytest.raises(ValueError, match="greater than zero"):
            tincture_ratio("herb", "dried", 0.0)

    def test_negative_weight_refused(self):
        with pytest.raises(ValueError, match="greater than zero"):
            tincture_ratio("herb", "dried", -1.0)

    def test_nan_weight_refused(self):
        with pytest.raises(ValueError, match="finite"):
            tincture_ratio("herb", "dried", float("nan"))

    def test_huge_weight_refused(self):
        with pytest.raises(ValueError, match="too large"):
            tincture_ratio("herb", "dried", 1000.0)

    def test_invalid_form_refused(self):
        with pytest.raises(ValueError, match="dried.*fresh"):
            tincture_ratio("herb", "powdered", 2.0)


class TestOxymelRatio:
    def test_basic_ratio(self):
        result = oxymel_ratio("elderflower", 8.0)
        assert result.honey_fl_oz == 8.0
        assert result.vinegar_fl_oz == 8.0

    def test_half_ratio(self):
        result = oxymel_ratio("elderflower", 4.0)
        assert result.honey_fl_oz == 4.0
        assert result.vinegar_fl_oz == 4.0

    def test_zero_volume_refused(self):
        with pytest.raises(ValueError, match="greater than zero"):
            oxymel_ratio("herb", 0.0)

    def test_negative_volume_refused(self):
        with pytest.raises(ValueError, match="greater than zero"):
            oxymel_ratio("herb", -1.0)

    def test_nan_volume_refused(self):
        with pytest.raises(ValueError, match="finite"):
            oxymel_ratio("herb", float("nan"))


class TestGlyceriteRatio:
    def test_dried_herb_ratio(self):
        # Dried: 1 oz herb to 5 fl oz liquid (75% glycerin, 25% water)
        result = glycerite_ratio("chamomile", "dried", 2.0)
        assert result.herb_form == "dried"
        assert result.herb_weight_oz == 2.0
        assert result.glycerin_fl_oz == 7.5  # 2 * 5 * 0.75
        assert result.water_fl_oz == 2.5   # 2 * 5 * 0.25
        assert result.glycerin_pct == 75.0

    def test_fresh_herb_ratio(self):
        # Fresh: 1 oz herb to 2 fl oz liquid (100% glycerin)
        result = glycerite_ratio("chamomile", "fresh", 2.0)
        assert result.herb_form == "fresh"
        assert result.herb_weight_oz == 2.0
        assert result.glycerin_fl_oz == 4.0  # 2 * 2 * 1.0
        assert result.water_fl_oz == 0.0
        assert result.glycerin_pct == 100.0

    def test_zero_weight_refused(self):
        with pytest.raises(ValueError, match="greater than zero"):
            glycerite_ratio("herb", "dried", 0.0)

    def test_negative_weight_refused(self):
        with pytest.raises(ValueError, match="greater than zero"):
            glycerite_ratio("herb", "dried", -1.0)

    def test_invalid_form_refused(self):
        with pytest.raises(ValueError, match="must be 'dried' or 'fresh'"):
            glycerite_ratio("herb", "invalid", 2.0)

    def test_min_glycerin_pct_enforced(self):
        # This tests that we never return a mix under 60% glycerin
        # Both dried (75%) and fresh (100%) are above 60%
        result_dried = glycerite_ratio("herb", "dried", 1.0)
        result_fresh = glycerite_ratio("herb", "fresh", 1.0)
        assert result_dried.glycerin_pct >= 60.0
        assert result_fresh.glycerin_pct >= 60.0


class TestInfusedOilRatio:
    def test_dried_herb_ratio(self):
        # Dried: 1 oz herb to 5 fl oz oil (for skin use such as salves)
        result = infused_oil_ratio("rosemary", "dried", 2.0)
        assert result.herb_form == "dried"
        assert result.herb_weight_oz == 2.0
        assert result.oil_fl_oz == 10.0  # 2 * 5
        assert result.note == "For skin use such as salves"

    def test_fresh_herb_ratio(self):
        # Fresh: 1 oz herb to 1 fl oz oil (kept for API compatibility)
        result = infused_oil_ratio("rosemary", "fresh", 2.0)
        assert result.herb_form == "fresh"
        assert result.herb_weight_oz == 2.0
        assert result.oil_fl_oz == 2.0  # 2 * 1
        assert result.note == "For skin use such as salves"

    def test_zero_weight_refused(self):
        with pytest.raises(ValueError, match="greater than zero"):
            infused_oil_ratio("herb", "dried", 0.0)

    def test_invalid_form_refused(self):
        with pytest.raises(ValueError, match="must be 'dried' or 'fresh'"):
            infused_oil_ratio("herb", "invalid", 2.0)


class TestSalveRatio:
    def test_basic_ratio(self):
        result = salve_ratio(8.0)
        assert result.oil_fl_oz == 8.0
        assert result.beeswax_oz == 2.0
        assert result.essential_oils_fl_oz == 0.4

    def test_zero_oil_refused(self):
        with pytest.raises(ValueError):
            salve_ratio(0.0)

    def test_huge_oil_refused(self):
        with pytest.raises(ValueError, match="too large"):
            salve_ratio(10000.0)


class TestMacerationCountdown:
    def test_default_start_date(self):
        result = maceration_countdown(days=14)
        assert result["days"] == 14
        assert result["start_date"] is not None
        assert result["end_date"] is not None

    def test_custom_start_date(self):
        start = date(2026, 1, 1)
        result = maceration_countdown(start_date=start, days=21)
        assert result["days"] == 21
        assert result["start_date"] == "2026-01-01"
        assert result["end_date"] == "2026-01-22"

    def test_strain_date_equals_end_date(self):
        result = maceration_countdown(date(2026, 1, 1), 14)
        assert result["strain_date"] == result["end_date"]

    def test_daily_shake_reminders(self):
        # Daily shake: every day from day 1 through the strain date.
        result = maceration_countdown(date(2026, 1, 1), 14)
        assert len(result["shake_reminders"]) == 14
        assert result["shake_reminders"][0] == "2026-01-02"
        assert result["shake_reminders"][-1] == result["strain_date"]

    def test_invalid_days_refused(self):
        with pytest.raises(ValueError):
            maceration_countdown(days=0)
        with pytest.raises(ValueError):
            maceration_countdown(days=365)


class TestBrineCalculator:
    def test_sauerkraut_cabbage_weight(self):
        """Sauerkraut: 2.25-2.5% of CABBAGE weight (NCHFP: 3 tbsp canning salt per 5 lb).
        Using midpoint 2.375%: 5 lb = 2268g cabbage -> 2268 * 2.375% = 53.86g salt"""
        result = brine_calculator("cabbage", 1000.0, "sauerkraut", vegetable_weight_g=2268.0)
        assert result.brine_strength == "sauerkraut"
        assert result.method == "cabbage_weight"
        assert result.vegetable_weight_g == 2268.0
        # Midpoint of 2.25% and 2.5% = 2.375%
        expected_salt = 2268.0 * 2.375 / 100.0
        assert result.salt_g == pytest.approx(expected_salt, rel=0.01)
        assert "cabbage weight" in result.source.lower() or "NCHFP" in result.source

    def test_brined_vegetables_water_weight(self):
        """Brined vegetables: 5% of WATER weight"""
        result = brine_calculator("cucumber", 1000.0, "brined_vegetables")
        assert result.brine_strength == "brined_vegetables"
        assert result.method == "water_weight"
        assert result.vegetable_weight_g is None
        assert result.salt_g == 50.0  # 1000 * 5%
        assert "water weight" in result.source.lower()

    def test_unknown_strength_refused(self):
        with pytest.raises(ValueError, match="Unknown brine strength"):
            brine_calculator("cucumber", 1000.0, "phenomenal")

    def test_zero_water_refused(self):
        with pytest.raises(ValueError, match="positive"):
            brine_calculator("cucumber", 0.0, "brined_vegetables")

    def test_sauerkraut_requires_cabbage_weight(self):
        with pytest.raises(ValueError, match="Cabbage weight"):
            brine_calculator("cabbage", 1000.0, "sauerkraut", vegetable_weight_g=0.0)

    def test_water_cups_calculation(self):
        result = brine_calculator("cucumber", 1000.0, "brined_vegetables")
        assert result.water_cups == pytest.approx(1000.0 / 236.588, rel=0.01)

    def test_salt_calculation_brined_vegetables(self):
        result = brine_calculator("cucumber", 2000.0, "brined_vegetables")
        assert result.salt_g == 100.0  # 2000 * 5%


class TestDehydrationGuide:
    def test_known_food_type(self):
        result = dehydration_guide("herbs")
        assert result.temp_min_f == 95
        assert result.temp_max_f == 115
        assert result.time_hours == 4.0

    def test_unknown_food_type_refused(self):
        with pytest.raises(ValueError, match="Unknown food type"):
            dehydration_guide("unknown")


class TestRootCellarGuide:
    def test_known_crop(self):
        result = root_cellar_guide("potatoes")
        assert result.crop == "potatoes"
        assert result.temp_min_f == 31
        assert result.temp_max_f == 40
        assert result.humidity_min_pct == 85
        assert result.humidity_max_pct == 95
        assert result.storage_days == 180

    def test_unknown_crop_refused(self):
        with pytest.raises(ValueError, match="Unknown crop"):
            root_cellar_guide("unknown")


class TestCanningChecklist:
    def test_basic_checklist(self):
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 0)
        assert result.method == "water_bath_canning"
        assert result.food == "tomato_crushed"
        assert result.jar_size == "pint"
        assert result.altitude_ft == 0
        assert result.altitude_band == "0-1000"
        assert result.processing_min == 35
        assert len(result.steps) == 9

    def test_checklist_step7_shows_processing_min(self):
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 2000)
        step7 = result.steps[6]
        assert step7.timer_minutes == 40
        assert "40 minutes" in step7.instruction
        assert "1001-3000" in step7.instruction

    def test_seal_check_reminder_on_step8(self):
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 0)
        step8 = result.steps[7]
        assert step8.reminder_24h is True

    def test_seal_check_date_24h_after_finished(self):
        finished = datetime(2026, 12, 22, 12, 0, 0)
        result = build_canning_checklist(
            "water_bath_canning", "tomato_crushed", "pint", 0,
            processing_finished_at=finished.isoformat(),
        )
        assert result.seal_check_date == (finished + __import__("datetime").timedelta(hours=24)).isoformat()

    def test_seal_check_date_null_without_finished_at(self):
        # Reminder is set when processing finishes — never from today's date.
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 0)
        assert result.seal_check_date is None

    def test_checklist_headspace_instruction(self):
        result = build_canning_checklist("water_bath_canning", "tomato_sauce", "pint", 0)
        step4 = result.steps[3]
        assert "0.25" in step4.instruction

        result2 = build_canning_checklist("pressure_canning", "green_beans", "pint", 0)
        step4_2 = result2.steps[3]
        assert "1.0" in step4_2.instruction

    def test_no_sterilization_step_for_processing_10_min_or_more(self):
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 0)
        step1 = result.steps[0]
        assert "No jar sterilization" in step1.instruction
        assert step1.timer_minutes is None

    def test_checklist_uses_looked_up_time_not_caller(self):
        # Even though the caller passed no time, the checklist must use the table value
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 5000)
        assert result.processing_min == 45

    def test_pressure_checklist_shows_psi(self):
        result = build_canning_checklist("pressure_canning", "green_beans", "pint", 2001)
        assert result.pressure_psi == 12
        assert result.gauge_type == "dial"


class TestSuppliesExport:
    def test_returns_dict_with_categories_and_supplies(self):
        result = supplies_export()
        assert isinstance(result, dict)
        assert "categories" in result
        assert "supplies" in result
        assert len(result["categories"]) > 0
        assert len(result["supplies"]) > 0

    def test_categories_structure(self):
        result = supplies_export()
        categories = result["categories"]
        cat_names = [c["category"] for c in categories]
        assert "Jars & lids" in cat_names
        assert "Acid & safety" in cat_names
        assert "Freezer" in cat_names
        assert "Dehydrating" in cat_names
        assert "Fermenting" in cat_names
        assert "Tools" in cat_names
        for cat in categories:
            assert "category" in cat
            assert "category_key" in cat
            assert "match_keywords" in cat

    def test_supplies_structure(self):
        result = supplies_export()
        supplies = result["supplies"]
        assert len(supplies) > 0
        for supply in supplies:
            assert "supply" in supply
            assert "category" in supply
            assert "id" in supply
            assert isinstance(supply["supply"], str) and supply["supply"]

    def test_no_duplicate_supplies(self):
        result = supplies_export()
        supplies = result["supplies"]
        supply_names = [s["supply"] for s in supplies]
        assert len(supply_names) == len(set(supply_names)), "Duplicate supplies found"

    def test_supplies_have_categories(self):
        result = supplies_export()
        supplies = result["supplies"]
        categories = result["categories"]
        cat_names = {c["category"] for c in categories}
        for supply in supplies:
            assert supply["category"] in cat_names or supply["category"] == "Other", f"Supply '{supply['supply']}' has unknown category '{supply['category']}'"
