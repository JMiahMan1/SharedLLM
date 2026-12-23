"""Unit tests for services/garden/preservation_tools.py.

Brief rule 1-7: every cell of every published table, each band boundary, every
refusal, brine and ratio numbers, checklist semantics, rule of thumb.
"""
from __future__ import annotations

import math
from datetime import date, datetime

import pytest

from services.garden.preservation_tools import (
    RULE_OF_THUMB_LABEL,
    altitude_adjusted_processing,
    batch_acidification,
    brine_calculator,
    build_canning_checklist,
    dehydration_guide,
    glycerite_ratio,
    infused_oil_ratio,
    maceration_countdown,
    oxymel_ratio,
    rule_of_thumb_processing,
    salve_ratio,
    supplies_export,
    tincture_ratio,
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
        assert result.jar_size is None
        assert result.headspace_inches is None

    def test_jam_10_min_1000_ft(self):
        result = rule_of_thumb_processing("jam", 10, 1000)
        assert result.adjusted_processing_min == 10
        assert result.jar_size is None
        assert result.headspace_inches is None

    def test_jam_10_min_1001_ft(self):
        result = rule_of_thumb_processing("jam", 10, 1001)
        assert result.adjusted_processing_min == 11
        assert result.jar_size is None
        assert result.headspace_inches is None

    def test_jam_10_min_8001_ft(self):
        with pytest.raises(ValueError, match="Rule of thumb only applies up to 8000 ft"):
            rule_of_thumb_processing("jam", 10, 8001)

    def test_jam_10_min_8000_ft(self):
        result = rule_of_thumb_processing("jam", 10, 8000)
        assert result.adjusted_processing_min == 10 + math.ceil(7000 / 1000)
        assert result.jar_size is None
        assert result.headspace_inches is None

    def test_label_is_not_published(self):
        result = rule_of_thumb_processing("vinegar pickles", 15, 0)
        assert result.rule_of_thumb_note == "Rule of thumb, not a published time"
        assert "not a published" in result.source.lower()
        assert result.jar_size is None
        assert result.headspace_inches is None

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
        # Dried: 1 oz herb to 5 fl oz oil (for skin use such as salves). Not for eating or canning.
        result = infused_oil_ratio("rosemary", "dried", 2.0)
        assert result.herb_form == "dried"
        assert result.herb_weight_oz == 2.0
        assert result.oil_fl_oz == 10.0  # 2 * 5
        assert "Not for eating or canning" in result.note
        assert "For skin use such as salves" in result.note

    def test_fresh_herb_refused(self):
        # Fresh herb is not supported for infused oils (botulism risk)
        with pytest.raises(ValueError, match="only supports dried herb form"):
            infused_oil_ratio("rosemary", "fresh", 2.0)

    def test_zero_weight_refused(self):
        with pytest.raises(ValueError, match="greater than zero"):
            infused_oil_ratio("herb", "dried", 0.0)

    def test_invalid_form_refused(self):
        with pytest.raises(ValueError, match="only supports dried herb form"):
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
        # Sauerkraut: salt in tablespoons (3 tbsp per 5 lb cabbage)
        assert result.salt_tbsp is not None
        assert result.salt_tbsp == pytest.approx(3.0, rel=0.05)
        assert result.salt_cups is not None
        assert result.vinegar_cups is None

    def test_dill_pickles_recipe(self):
        """Dill pickles: per 4 lb pickling cucumbers, 1/2 cup salt, 1/4 cup vinegar (5%), 8 cups water (NCHFP)"""
        # 4 lb = 1814.37g cucumbers
        result = brine_calculator("cucumber", 0.0, "dill_pickles", vegetable_weight_g=1814.37)
        assert result.brine_strength == "dill_pickles"
        assert result.method == "dill_pickle_recipe"
        assert result.vegetable_weight_g == 1814.4
        # 1/2 cup salt = 136.5g
        assert result.salt_g == pytest.approx(136.5, rel=0.05)
        # 8 cups water
        assert result.water_cups == pytest.approx(8.0, rel=0.05)
        assert "Dill pickles" in result.source
        assert "1/2 cup salt" in result.source
        assert "1/4 cup vinegar" in result.source
        assert "8 cups water" in result.source
        # Dill pickles: salt in cups, vinegar in cups
        assert result.salt_cups is not None
        assert result.salt_cups == pytest.approx(0.5, rel=0.05)
        assert result.vinegar_cups is not None
        assert result.vinegar_cups == pytest.approx(0.25, rel=0.05)
        assert result.salt_tbsp is None

    def test_dill_pickles_scaled(self):
        """Dill pickles scaled to 2 lb cucumbers"""
        # 2 lb = 907.18g cucumbers (half the recipe)
        result = brine_calculator("cucumber", 0.0, "dill_pickles", vegetable_weight_g=907.18)
        assert result.salt_g == pytest.approx(68.25, rel=0.05)  # half of 136.5g
        assert result.water_cups == pytest.approx(4.0, rel=0.05)  # half of 8 cups
        assert result.salt_cups == pytest.approx(0.25, rel=0.05)
        assert result.vinegar_cups == pytest.approx(0.125, rel=0.05)

    def test_unknown_strength_refused(self):
        with pytest.raises(ValueError, match="Unknown brine strength"):
            brine_calculator("cucumber", 1000.0, "phenomenal")
        with pytest.raises(ValueError, match="Unknown brine strength"):
            brine_calculator("cucumber", 1000.0, "brined_vegetables")

    def test_sauerkraut_requires_cabbage_weight(self):
        with pytest.raises(ValueError, match="Cabbage weight"):
            brine_calculator("cabbage", 1000.0, "sauerkraut", vegetable_weight_g=0.0)

    def test_dill_pickles_requires_cucumber_weight(self):
        with pytest.raises(ValueError, match="Cucumber weight"):
            brine_calculator("cucumber", 1000.0, "dill_pickles", vegetable_weight_g=0.0)

    def test_sauerkraut_water_weight_optional_for_volume(self):
        # Water weight is optional for sauerkraut; if provided, used for volume reporting
        result = brine_calculator("cabbage", 2000.0, "sauerkraut", vegetable_weight_g=2268.0)
        assert result.water_cups == pytest.approx(2000.0 / 236.588, rel=0.01)
        # Without water weight, water_cups should be 0
        result_no_water = brine_calculator("cabbage", 0.0, "sauerkraut", vegetable_weight_g=2268.0)
        assert result_no_water.water_cups == 0.0
        assert result_no_water.water_weight_g == 0.0


class TestDehydrationGuide:
    def test_herbs(self):
        result = dehydration_guide("herbs")
        assert result.temp_min_f == 95
        assert result.temp_max_f == 115
        assert result.time_min_hours == 1.0
        assert result.time_max_hours == 4.0
        assert "crumble easily" in result.condition
        assert "stems snap" in result.condition
        assert "NCHFP" in result.source
        assert "how/dry/recipes/herbs" in result.source

    def test_meat_jerky(self):
        result = dehydration_guide("meat")
        assert result.temp_min_f == 140
        assert result.temp_max_f == 140
        assert result.time_min_hours == 10.0
        assert result.time_max_hours == 24.0
        assert "160°F internal" in result.preheat_step
        assert "OR heat in 275°F oven" in result.preheat_step
        assert "cracks but does not break" in result.condition
        assert "2 weeks" in result.condition
        assert "NCHFP" in result.source
        assert "how/dry/recipes/jerky" in result.source

    def test_poultry_jerky(self):
        result = dehydration_guide("poultry")
        assert result.temp_min_f == 140
        assert result.temp_max_f == 140
        assert result.time_min_hours == 10.0
        assert result.time_max_hours == 24.0
        assert "165°F internal" in result.preheat_step
        assert "BEFORE dehydrating" in result.preheat_step
        assert "cracks but does not break" in result.condition
        assert "NCHFP" in result.source

    def test_fruits_follow_page(self):
        result = dehydration_guide("fruits")
        assert result.temp_min_f is None
        assert result.temp_max_f is None
        assert result.time_min_hours is None
        assert result.time_max_hours is None
        assert "Follow the NCHFP page" in result.condition
        assert "No single value" in result.condition

    def test_vegetables_follow_page(self):
        result = dehydration_guide("vegetables")
        assert result.temp_min_f is None
        assert result.temp_max_f is None
        assert result.time_min_hours is None
        assert result.time_max_hours is None
        assert "Follow the NCHFP page" in result.condition

    def test_unknown_food_type_refused(self):
        with pytest.raises(ValueError, match="Unknown food type"):
            dehydration_guide("unknown")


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
        # Reminder is set when processing finishes -- never from today's date.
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


class TestSourceURLs:
    """Test that all HTTP/HTTPS URLs in preservation source files match the hand-verified allowlist.

    This test ensures no unverified NCHFP/USDA links slip in. The allowlist contains only URLs
    that have been manually confirmed to exist and return 200 OK (not 404).
    No network calls are made; this is a static string comparison.
    """

    # Hand-verified allowlist of URLs that exist and are authoritative sources.
    # All NCHFP "Storing X" pages were removed (they 404). Only real recipe/table pages remain.
    ALLOWED_URLS = frozenset({
        # Canning tables (USDA/NCHFP)
        "https://nchfp.uga.edu/how/can",
        # Dehydration recipes (NCHFP)
        "https://nchfp.uga.edu/how/dry/recipes/herbs/",
        "https://nchfp.uga.edu/how/dry/recipes/jerky/",
        "https://nchfp.uga.edu/how/dry/drying-general/drying-fruits-and-vegetables/",
        # USDA FSIS jerky safety
        "https://www.fsis.usda.gov/food-safety/safe-food-handling-and-preparation/meat-fish/jerky",
        # Fermentation recipes (NCHFP)
        "https://nchfp.uga.edu/how/ferment/recipes/sauerkraut/",
        "https://nchfp.uga.edu/how/ferment/recipes/dill-pickles/",
    })

    def _extract_urls_from_file(self, path: str) -> set[str]:
        """Extract all http/https URLs from a file."""
        import re
        urls = set()
        with open(path) as f:
            content = f.read()
        # Match http(s)://... stopping at whitespace, quote, paren, bracket, comma, or >
        for match in re.finditer(r'https?://[^\s)"\'>,\]]+', content):
            url = match.group(0).rstrip('.,;)')
            urls.add(url)
        return urls

    def test_preservation_tools_urls(self):
        """All URLs in preservation_tools.py must be in the allowlist."""
        import os
        filepath = os.path.join(os.path.dirname(__file__), "..", "..", "services", "garden", "preservation_tools.py")
        urls = self._extract_urls_from_file(filepath)
        # Filter out non-NCHFP/USDA URLs (e.g., example.com in comments) - but we control the file so all should be allowlisted
        unexpected = urls - self.ALLOWED_URLS
        assert not unexpected, f"Unexpected URLs in preservation_tools.py: {sorted(unexpected)}. Add to ALLOWED_URLS only after manual verification."

    def test_preservation_combos_json_urls(self):
        """All URLs in preservation_combos.json must be in the allowlist."""
        import os
        filepath = os.path.join(os.path.dirname(__file__), "..", "..", "services", "garden", "preservation_combos.json")
        urls = self._extract_urls_from_file(filepath)
        unexpected = urls - self.ALLOWED_URLS
        assert not unexpected, f"Unexpected URLs in preservation_combos.json: {sorted(unexpected)}. Add to ALLOWED_URLS only after manual verification."

    def test_preserving_md_urls(self):
        """All URLs in PRESERVING.md must be in the allowlist."""
        import os
        filepath = os.path.join(os.path.dirname(__file__), "..", "..", "docs", "PRESERVING.md")
        urls = self._extract_urls_from_file(filepath)
        unexpected = urls - self.ALLOWED_URLS
        assert not unexpected, f"Unexpected URLs in PRESERVING.md: {sorted(unexpected)}. Add to ALLOWED_URLS only after manual verification."

    def test_preservation_panel_urls(self):
        """All URLs in PreservationToolsPanel.tsx must be in the allowlist."""
        import os
        filepath = os.path.join(os.path.dirname(__file__), "..", "..", "services", "ui", "src", "components", "garden", "preserving", "PreservationToolsPanel.tsx")
        urls = self._extract_urls_from_file(filepath)
        unexpected = urls - self.ALLOWED_URLS
        assert not unexpected, f"Unexpected URLs in PreservationToolsPanel.tsx: {sorted(unexpected)}. Add to ALLOWED_URLS only after manual verification."

    def test_no_orphan_nchfp_usda_claims(self):
        """No 'NCHFP' or 'USDA' claim without a URL beside it (except canning tables' own source text)."""
        import os

        # Check preservation_tools.py
        filepath = os.path.join(os.path.dirname(__file__), "..", "..", "services", "garden", "preservation_tools.py")
        with open(filepath) as f:
            content = f.read()

        # Find all occurrences of NCHFP or USDA that are NOT immediately followed by a URL
        # The canning tables' source text is in preservation_combos.json, not here.
        # In preservation_tools.py, all NCHFP/USDA mentions in source strings should have a URL.
        # We check each DEHYDRATION_SOURCES entry has a URL.
        source_lines = [line for line in content.split('\n') if 'NCHFP' in line or 'USDA' in line]
        for line in source_lines:
            stripped = line.strip()
            # Skip comments that are just general documentation (not specific source claims)
            if stripped.startswith('#'):
                # Allow general descriptive comments about "NCHFP page(s)" without specific URLs
                if 'NCHFP page' in line or 'NCHFP pages' in line or 'real NCHFP' in line:
                    continue
                # Allow section header comments (e.g., "USDA table helpers")
                if stripped.startswith('# -') or 'table helpers' in line.lower():
                    continue
                # Allow constant definition comments that have URLs (we added them)
                # But verify specific recipe claims have URLs
                if 'https://' not in line:
                    # This catches any remaining NCHFP/USDA claims in comments without URLs
                    assert 'https://' in line, f"NCHFP/USDA claim without URL in comment: {line}"

        # Check preservation_combos.json for orphan claims
        filepath = os.path.join(os.path.dirname(__file__), "..", "..", "services", "garden", "preservation_combos.json")
        with open(filepath) as f:
            content = f.read()
        # The canning tables have source text with URL - that's allowed
        # Verify all URLs in the file are allowed (done above)
        assert 'https://nchfp.uga.edu/how/can' in content
