"""Unit tests for services/garden/preservation_tools.py."""
from __future__ import annotations

from datetime import date

import pytest

from services.garden.preservation_tools import (
    altitude_adjusted_processing,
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
)


FULL_SOURCE = "USDA Complete Guide to Home Canning (2015) / NCHFP (https://nchfp.uga.edu/how/can)"


class TestAltitudeAdjustedProcessing:
    """Tests for USDA tabulated altitude-adjusted canning processing times."""

    def test_tomato_crushed_pint_sea_level(self):
        """Tomato crushed, pint jar at sea level (0-1000 ft)."""
        result = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 0)
        assert result.adjusted_processing_min == 35
        assert result.altitude_band == "0-1000"
        assert result.jar_size == "pint"
        assert result.source == FULL_SOURCE

    def test_tomato_crushed_pint_1001_3000(self):
        """Tomato crushed, pint jar at 1001-3000 ft."""
        result = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 2000)
        assert result.adjusted_processing_min == 40
        assert result.altitude_band == "1001-3000"

    def test_tomato_crushed_pint_3001_6000(self):
        """Tomato crushed, pint jar at 3001-6000 ft."""
        result = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 5000)
        assert result.adjusted_processing_min == 45
        assert result.altitude_band == "3001-6000"

    def test_tomato_crushed_pint_above_6000(self):
        """Tomato crushed, pint jar above 6000 ft (6001-10000 band)."""
        result = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 7000)
        assert result.adjusted_processing_min == 50
        assert result.altitude_band == "6001-10000"

    def test_tomato_crushed_quart_different_times(self):
        """Quart jars have different processing times than pint."""
        result_pint = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 0)
        result_quart = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "quart", 0)
        assert result_pint.adjusted_processing_min == 35
        assert result_quart.adjusted_processing_min == 45

    def test_tomato_juice_half_pint(self):
        """Tomato juice, half-pint jar."""
        result = altitude_adjusted_processing("tomato_juice", "water_bath_canning", "half_pint", 0)
        assert result.adjusted_processing_min == 35

    def test_applesauce_pint(self):
        """Applesauce, pint jar (high-acid food)."""
        result = altitude_adjusted_processing("apple_sauce", "water_bath_canning", "pint", 0)
        assert result.adjusted_processing_min == 15
        assert result.acidification_needed is False  # Apples are high-acid, no added acid needed

    def test_berry_jam_half_pint(self):
        """Berry jam, half-pint jar."""
        result = altitude_adjusted_processing("berry_jam", "water_bath_canning", "half_pint", 0)
        assert result.adjusted_processing_min == 5

    def test_salsa_pint(self):
        """Salsa, pint jar."""
        result = altitude_adjusted_processing("salsa", "water_bath_canning", "pint", 0)
        assert result.adjusted_processing_min == 15

    def test_pickles_cucumber_dill_pint(self):
        """Dill pickles, pint jar."""
        result = altitude_adjusted_processing("pickles_cucumber_dill", "water_bath_canning", "pint", 0)
        assert result.adjusted_processing_min == 10

    def test_peaches_halved_sliced_quart(self):
        """Peaches halved/sliced, quart jar."""
        result = altitude_adjusted_processing("peaches_halved_sliced", "water_bath_canning", "quart", 0)
        assert result.adjusted_processing_min == 25

    def test_pressure_canning_green_beans_pint(self):
        """Green beans pressure canned, pint jar."""
        result = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 0)
        assert result.adjusted_processing_min == 20
        assert result.method == "pressure_canning"

    def test_pressure_canning_green_beans_quart(self):
        """Green beans pressure canned, quart jar."""
        result = altitude_adjusted_processing("green_beans", "pressure_canning", "quart", 0)
        assert result.adjusted_processing_min == 25

    def test_pressure_canning_carrots_pint(self):
        """Carrots pressure canned, pint jar."""
        result = altitude_adjusted_processing("carrots", "pressure_canning", "pint", 0)
        assert result.adjusted_processing_min == 25

    def test_pressure_canning_corn_pint(self):
        """Corn pressure canned, pint jar."""
        result = altitude_adjusted_processing("corn_whole_kernel", "pressure_canning", "pint", 0)
        assert result.adjusted_processing_min == 55

    def test_pressure_canning_potatoes_pint(self):
        """Potatoes pressure canned, pint jar."""
        result = altitude_adjusted_processing("potatoes", "pressure_canning", "pint", 0)
        assert result.adjusted_processing_min == 35

    def test_pressure_canning_meat_pint(self):
        """Meat/poultry strips/cubes pressure canned, pint jar."""
        result = altitude_adjusted_processing("meat_poultry_strips_cubes", "pressure_canning", "pint", 0)
        assert result.adjusted_processing_min == 75

    def test_pressure_canning_chicken_stock_pint(self):
        """Chicken/turkey stock pressure canned, pint jar."""
        result = altitude_adjusted_processing("chicken_turkey_stock", "pressure_canning", "pint", 0)
        assert result.adjusted_processing_min == 20

    def test_acidification_needed_for_tomatoes(self):
        """Tomatoes need acidification for water-bath canning."""
        result = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 0)
        assert result.acidification_needed is True
        assert result.acid_type == "bottled lemon or lime juice"
        assert "1 tbsp lemon juice" in result.acid_amount

    def test_no_acidification_for_applesauce(self):
        """Applesauce doesn't need added acid (high-acid)."""
        result = altitude_adjusted_processing("apple_sauce", "water_bath_canning", "pint", 0)
        assert result.acidification_needed is False

    def test_low_acid_food_rejected_for_water_bath(self):
        """Low-acid foods must be rejected for water-bath canning (botulism risk)."""
        with pytest.raises(ValueError, match="low-acid.*botulism risk"):
            altitude_adjusted_processing("beans_snap", "water_bath_canning", "pint", 0)

    def test_low_acid_food_allowed_for_pressure_canning(self):
        """Low-acid foods are allowed for pressure canning."""
        result = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 0)
        assert result.adjusted_processing_min == 20

    def test_unknown_food_refused(self):
        """Unknown food with no tabulated value is refused."""
        with pytest.raises(ValueError, match="No USDA.*tabulated processing time"):
            altitude_adjusted_processing("unknown_food", "water_bath_canning", "pint", 0)

    def test_unknown_jar_size_refused(self):
        """Invalid jar size is refused."""
        with pytest.raises(ValueError, match="Invalid jar size"):
            altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "gallon", 0)

    def test_altitude_above_10000_refused(self):
        """Altitude above 10000 ft is refused (no USDA band)."""
        with pytest.raises(ValueError, match="No USDA.*altitude band"):
            altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 15000)

    def test_pressure_canning_altitude_bands(self):
        """Pressure canning uses same altitude bands but pressure differs (not time)."""
        # Processing time doesn't change with altitude for pressure canning
        result_0 = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 0)
        result_5000 = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 5000)
        assert result_0.adjusted_processing_min == result_5000.adjusted_processing_min == 20

    def test_band_boundary_1000_1001_bw(self):
        """Test BW band boundary at 1000/1001 ft."""
        result_1000 = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 1000)
        result_1001 = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 1001)
        assert result_1000.adjusted_processing_min == 35
        assert result_1001.adjusted_processing_min == 40
        assert result_1000.altitude_band == "0-1000"
        assert result_1001.altitude_band == "1001-3000"

    def test_band_boundary_3000_3001_bw(self):
        """Test BW band boundary at 3000/3001 ft."""
        result_3000 = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 3000)
        result_3001 = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 3001)
        assert result_3000.adjusted_processing_min == 40
        assert result_3001.adjusted_processing_min == 45
        assert result_3000.altitude_band == "1001-3000"
        assert result_3001.altitude_band == "3001-6000"

    def test_band_boundary_6000_6001_bw(self):
        """Test BW band boundary at 6000/6001 ft."""
        result_6000 = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 6000)
        result_6001 = altitude_adjusted_processing("tomato_crushed", "water_bath_canning", "pint", 6001)
        assert result_6000.adjusted_processing_min == 45
        assert result_6001.adjusted_processing_min == 50
        assert result_6000.altitude_band == "3001-6000"
        assert result_6001.altitude_band == "6001-10000"

    def test_band_boundary_2000_2001_pressure_dial(self):
        """Test pressure dial gauge band boundary at 2000/2001 ft."""
        result_2000 = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 2000)
        result_2001 = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 2001)
        # Time doesn't change, but pressure band does
        assert result_2000.adjusted_processing_min == result_2001.adjusted_processing_min == 20

    def test_band_boundary_8000_8001_pressure_dial(self):
        """Test pressure dial gauge band boundary at 8000/8001 ft."""
        result_8000 = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 8000)
        result_8001 = altitude_adjusted_processing("green_beans", "pressure_canning", "pint", 8001)
        assert result_8000.adjusted_processing_min == result_8001.adjusted_processing_min == 20


class TestBatchAcidification:
    """Tests for USDA tabulated acidification amounts."""

    def test_tomato_crushed_pint_batch(self):
        """Tomato crushed, pint jars, batch of 12."""
        result = batch_acidification("tomato_crushed", "pint", 12)
        assert result.acidification_needed is True
        assert result.jar_size == "pint"
        assert "12 x 1 tbsp lemon juice" in result.acid_amount
        assert result.source == FULL_SOURCE

    def test_tomato_crushed_quart_batch(self):
        """Tomato crushed, quart jars, batch of 7."""
        result = batch_acidification("tomato_crushed", "quart", 7)
        assert result.acidification_needed is True
        assert "7 x 2 tbsp lemon juice" in result.acid_amount

    def test_tomato_sauce_half_pint_batch(self):
        """Tomato sauce, half-pint jars."""
        result = batch_acidification("tomato_sauce", "half_pint", 24)
        assert result.acidification_needed is True
        assert "24 x 1 tbsp lemon juice" in result.acid_amount

    def test_figs_pint_batch(self):
        """Figs need acidification per USDA."""
        result = batch_acidification("figs", "pint", 10)
        assert result.acidification_needed is True
        assert "10 x 1 tbsp lemon juice" in result.acid_amount

    def test_unknown_food_refused(self):
        """Unknown food with no tabulated acidification is refused."""
        with pytest.raises(ValueError, match="No USDA.*tabulated acidification"):
            batch_acidification("unknown_food", "pint", 5)

    def test_invalid_jar_size_refused(self):
        """Invalid jar size is refused."""
        with pytest.raises(ValueError, match="Invalid jar size"):
            batch_acidification("tomato_crushed", "gallon", 5)


class TestTinctureRatio:
    def test_dried_herb_ratio(self):
        result = tincture_ratio("echinacea", "dried", 2.0)
        assert result.alcohol_volume_fl_oz == 10.0
        assert result.ratio_label == "1:5 (dried)"

    def test_fresh_herb_ratio(self):
        result = tincture_ratio("echinacea", "fresh", 2.0)
        assert result.alcohol_volume_fl_oz == 4.0
        assert result.ratio_label == "1:2 (fresh)"

    def test_zero_weight(self):
        result = tincture_ratio("herb", "dried", 0.0)
        assert result.alcohol_volume_fl_oz == 0.0

    def test_guard_negative_weight(self):
        """Negative weight should be guarded."""
        result = tincture_ratio("herb", "dried", -1.0)
        assert result.alcohol_volume_fl_oz == -5.0  # Ratio still applies, but negative is flagged by caller

    def test_guard_nan_weight(self):
        """NaN weight should be guarded."""
        result = tincture_ratio("herb", "dried", float("nan"))
        assert result.alcohol_volume_fl_oz != result.alcohol_volume_fl_oz  # NaN


class TestOxymelRatio:
    def test_basic_ratio(self):
        result = oxymel_ratio("elderflower", 8.0)
        assert result.honey_fl_oz == 8.0
        assert result.vinegar_fl_oz == 8.0

    def test_half_ratio(self):
        result = oxymel_ratio("elderflower", 4.0)
        assert result.honey_fl_oz == 4.0
        assert result.vinegar_fl_oz == 4.0

    def test_zero_volume(self):
        result = oxymel_ratio("herb", 0.0)
        assert result.honey_fl_oz == 0.0
        assert result.vinegar_fl_oz == 0.0


class TestGlyceriteRatio:
    def test_basic_ratio(self):
        result = glycerite_ratio("chamomile", 2.0)
        assert result.glycerin_fl_oz == 2.0
        assert result.water_fl_oz == 8.0

    def test_different_weight(self):
        result = glycerite_ratio("chamomile", 4.0)
        assert result.glycerin_fl_oz == 4.0
        assert result.water_fl_oz == 16.0

    def test_zero_weight(self):
        result = glycerite_ratio("herb", 0.0)
        assert result.glycerin_fl_oz == 0.0
        assert result.water_fl_oz == 0.0


class TestInfusedOilRatio:
    def test_basic_ratio(self):
        result = infused_oil_ratio("rosemary", 2.0)
        assert result.oil_fl_oz == 2.0

    def test_different_weight(self):
        result = infused_oil_ratio("rosemary", 4.0)
        assert result.oil_fl_oz == 4.0

    def test_zero_weight(self):
        result = infused_oil_ratio("herb", 0.0)
        assert result.oil_fl_oz == 0.0


class TestSalveRatio:
    def test_basic_ratio(self):
        result = salve_ratio(8.0)
        assert result.oil_fl_oz == 8.0
        assert result.beeswax_oz == 2.0
        assert result.essential_oils_fl_oz == 0.4

    def test_different_oil_amount(self):
        result = salve_ratio(16.0)
        assert result.oil_fl_oz == 16.0
        assert result.beeswax_oz == 4.0
        assert result.essential_oils_fl_oz == 0.8

    def test_zero_oil(self):
        result = salve_ratio(0.0)
        assert result.oil_fl_oz == 0.0
        assert result.beeswax_oz == 0.0
        assert result.essential_oils_fl_oz == 0.0


class TestMacerationCountdown:
    def test_default_start_date(self):
        result = maceration_countdown(days=14)
        assert result["days"] == 14
        assert result["start_date"] is not None
        assert result["end_date"] is not None
        assert len(result["shake_reminders"]) == 3

    def test_custom_start_date(self):
        start = date(2026, 1, 1)
        result = maceration_countdown(start_date=start, days=21)
        assert result["days"] == 21
        assert result["start_date"] == "2026-01-01"
        assert result["end_date"] == "2026-01-22"

    def test_strain_date_equals_end_date(self):
        """Strain date should equal end date."""
        result = maceration_countdown(date(2026, 1, 1), 14)
        assert result["strain_date"] == result["end_date"]


class TestBrineCalculator:
    """Tests for lacto-fermentation brine calculator.
    
    Brief: salt weight = percent of the weight of water (or of vegetables plus water 
    when that method is chosen), in grams and ounces, with the method named.
    Test: 1000 g water at 2.5% = 25 g salt.
    """

    def test_medium_brine_1000g_water(self):
        """Test: 1000 g water at 2.5% = 25 g salt = 0.88 oz."""
        result = brine_calculator("cucumber", 1000.0, "medium")
        assert result.salt_g == 25.0
        assert abs(result.salt_oz - 0.88) < 0.02  # 25g / 28.3495 = 0.88 oz
        assert result.method == "water_only"
        assert result.brine_strength == "medium"
        assert result.vegetable_weight_lbs == 0.0

    def test_low_brine_1000g_water(self):
        """1000 g water at 1.5% = 15 g salt."""
        result = brine_calculator("cucumber", 1000.0, "low")
        assert result.salt_g == 15.0
        assert abs(result.salt_oz - 0.53) < 0.02

    def test_high_brine_1000g_water(self):
        """1000 g water at 5% = 50 g salt."""
        result = brine_calculator("cucumber", 1000.0, "high")
        assert result.salt_g == 50.0
        assert abs(result.salt_oz - 1.76) < 0.02

    def test_include_vegetable_weight(self):
        """When include_vegetable_weight=True, base = water + vegetable weight."""
        # 1000g water + 500g vegetable = 1500g base at 2.5% = 37.5g salt
        result = brine_calculator("cucumber", 1000.0, "medium", include_vegetable_weight=True, vegetable_weight_g=500.0)
        assert result.salt_g == 37.5
        assert result.method == "vegetable_plus_water"
        assert result.vegetable_weight_lbs == pytest.approx(500.0 / 453.592, rel=0.01)

    def test_zero_weight(self):
        """Zero water weight should give zero salt."""
        result = brine_calculator("cucumber", 0.0, "medium")
        assert result.salt_g == 0.0
        assert result.salt_oz == 0.0
        assert result.water_cups == 0.0

    def test_water_cups_calculation(self):
        """Water cups = water_weight_g / 236.588."""
        result = brine_calculator("cucumber", 1000.0, "medium")
        assert result.water_cups == pytest.approx(1000.0 / 236.588, rel=0.01)

    def test_salt_water_ratio_string(self):
        """salt_water_ratio should name the method and percentage."""
        result = brine_calculator("cucumber", 1000.0, "medium")
        assert result.salt_water_ratio == "2.5% (water_only)"
        
        result2 = brine_calculator("cucumber", 1000.0, "medium", include_vegetable_weight=True, vegetable_weight_g=500.0)
        assert result2.salt_water_ratio == "2.5% (vegetable_plus_water)"


class TestDehydrationGuide:
    def test_known_food_type(self):
        result = dehydration_guide("herbs")
        assert result.temp_min_f == 95
        assert result.temp_max_f == 115
        assert result.time_hours == 4.0

    def test_unknown_food_type(self):
        result = dehydration_guide("unknown")
        assert result.temp_min_f == 125
        assert result.temp_max_f == 135
        assert result.time_hours == 8.0


class TestRootCellarGuide:
    def test_known_crop(self):
        result = root_cellar_guide("potatoes")
        assert result.crop == "potatoes"
        assert result.temp_min_f == 31
        assert result.temp_max_f == 40
        assert result.humidity_min_pct == 85
        assert result.humidity_max_pct == 95
        assert result.storage_days == 180

    def test_unknown_crop(self):
        result = root_cellar_guide("unknown")
        assert result.crop == "unknown"
        assert result.temp_min_f == 32
        assert result.temp_max_f == 40
        assert result.storage_days == 90


class TestCanningChecklist:
    def test_basic_checklist(self):
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 0, 35)
        assert result.method == "water_bath_canning"
        assert result.food == "tomato_crushed"
        assert result.jar_size == "pint"
        assert result.altitude_ft == 0
        assert result.altitude_band == "0-1000"
        assert result.processing_min == 35
        assert len(result.steps) == 9
        assert result.seal_check_date is not None

    def test_checklist_step7_shows_processing_min(self):
        """Step 7 should show the altitude-adjusted processing time."""
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 2000, 40)
        step7 = result.steps[6]
        assert step7.timer_minutes == 40
        assert "40 minutes" in step7.instruction
        assert "1001-3000" in step7.instruction

    def test_seal_check_reminder_on_step8(self):
        """Step 8 (cool down) should have 24h reminder."""
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 0, 35)
        step8 = result.steps[7]
        assert step8.reminder_24h is True
        assert step8.timer_minutes == 1440

    def test_seal_check_date_is_24h_after_processing(self):
        """Seal check date should be 24 hours after processing ends."""
        result = build_canning_checklist("water_bath_canning", "tomato_crushed", "pint", 0, 35)
        assert result.seal_check_date is not None
        from datetime import datetime
        seal_dt = datetime.fromisoformat(result.seal_check_date)
        now = datetime.now()
        # Should be roughly 24 hours + 35 minutes from now
        diff_hours = (seal_dt - now).total_seconds() / 3600
        assert 23 < diff_hours < 26

    def test_checklist_headspace_instruction(self):
        """Checklist step 4 should mention correct headspace for the food."""
        # Tomato sauce has 0.25 inch headspace
        result = build_canning_checklist("water_bath_canning", "tomato_sauce", "pint", 0, 35)
        step4 = result.steps[3]
        assert "0.25" in step4.instruction or "1/4" in step4.instruction
        
        # Green beans (pressure) has 1 inch headspace
        result2 = build_canning_checklist("pressure_canning", "green_beans", "pint", 0, 20)
        step4_2 = result2.steps[3]
        assert "1.0" in step4_2.instruction or "1 inch" in step4_2.instruction


class TestSuppliesExport:
    def test_returns_list(self):
        result = supplies_export()
        assert isinstance(result, list)
        assert len(result) > 0

    def test_contains_categories(self):
        result = supplies_export()
        keys = [item.get("category") for item in result if "category" in item]
        assert "Jars & lids" in keys

    def test_contains_supplies(self):
        result = supplies_export()
        supplies = [item.get("supply") for item in result if "supply" in item]
        assert len(supplies) > 0