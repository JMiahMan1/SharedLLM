"""Unit tests for services/garden/preservation_tools.py."""
from __future__ import annotations

from datetime import date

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


class TestAltitudeAdjustedProcessing:

  def test_sea_level_no_adjustment(self):
        result = altitude_adjusted_processing("tomato", "water_bath_canning", 0, 30)
        assert result.adjusted_processing_min == 30
        assert result.altitude_ft == 0

  def test_below_1000ft_no_adjustment(self):
        result = altitude_adjusted_processing("tomato", "water_bath_canning", 500, 30)
        assert result.adjusted_processing_min == 30

  def test_at_1000ft_no_adjustment(self):
        result = altitude_adjusted_processing("tomato", "water_bath_canning", 1000, 30)
        assert result.adjusted_processing_min == 30

  def test_above_1000ft_adds_time(self):
        result = altitude_adjusted_processing("tomato", "water_bath_canning", 2000, 30)
        assert result.adjusted_processing_min == 31.0

  def test_high_altitude(self):
        result = altitude_adjusted_processing("tomato", "water_bath_canning", 5000, 30)
        assert result.adjusted_processing_min == 34.0

  def test_acidification_needed_for_water_bath(self):
        result = altitude_adjusted_processing("tomato", "water_bath_canning", 0, 30)
        assert result.acidification_needed is True
        assert result.acid_type == "bottled lemon juice"

  def test_no_acidification_for_pressure_canning(self):
        result = altitude_adjusted_processing("tomato", "pressure_canning", 0, 30)
        assert result.acidification_needed is False


class TestBatchAcidification:

  def test_high_acid_no_acidification(self):
        result = batch_acidification("tomato", 4.0, "high_acid")
        assert result.acidification_needed is False
        assert result.acid_type == "not needed"

  def test_low_acid_adds_acid(self):
        result = batch_acidification("zucchini", 4.0, "low_acid")
        assert result.acidification_needed is True
        assert result.acid_amount == "4.0 tbsp total for 4.0 qt"

  def test_low_acid_different_volume(self):
        result = batch_acidification("carrot", 2.5, "low_acid")
        assert result.acidification_needed is True
        assert result.acid_amount == "2.5 tbsp total for 2.5 qt"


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


class TestOxymelRatio:

  def test_basic_ratio(self):
        result = oxymel_ratio("elderflower", 8.0)
        assert result.honey_fl_oz == 8.0
        assert result.vinegar_fl_oz == 8.0

  def test_half_ratio(self):
        result = oxymel_ratio("elderflower", 4.0)
        assert result.honey_fl_oz == 4.0
        assert result.vinegar_fl_oz == 4.0


class TestGlyceriteRatio:

  def test_basic_ratio(self):
        result = glycerite_ratio("chamomile", 2.0)
        assert result.glycerin_fl_oz == 2.0
        assert result.water_fl_oz == 8.0

  def test_different_weight(self):
        result = glycerite_ratio("chamomile", 4.0)
        assert result.glycerin_fl_oz == 4.0
        assert result.water_fl_oz == 16.0


class TestInfusedOilRatio:

  def test_basic_ratio(self):
        result = infused_oil_ratio("rosemary", 2.0)
        assert result.oil_fl_oz == 2.0

  def test_different_weight(self):
        result = infused_oil_ratio("rosemary", 4.0)
        assert result.oil_fl_oz == 4.0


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


class TestBrineCalculator:

  def test_low_brine(self):
        result = brine_calculator("cucumber", 5.0, "low")
        assert result.vegetable_weight_lbs == 5.0
        assert result.brine_strength == "low"
        assert result.salt_oz == 12.0
        assert result.water_cups == 80.0

  def test_medium_brine(self):
        result = brine_calculator("cucumber", 5.0, "medium")
        assert result.salt_oz == 20.0
        assert result.brine_strength == "medium"

  def test_high_brine(self):
        result = brine_calculator("cucumber", 5.0, "high")
        assert result.salt_oz == 40.0
        assert result.brine_strength == "high"

  def test_zero_weight(self):
        result = brine_calculator("cucumber", 0.0, "medium")
        assert result.salt_oz == 0.0
        assert result.water_cups == 0.0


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
        result = build_canning_checklist("water_bath_canning", "tomato", 0, 30)
        assert result.method == "water_bath_canning"
        assert result.food == "tomato"
        assert result.altitude_ft == 0
        assert len(result.steps) == 9
        assert result.seal_check_date is not None

  def test_checklist_steps_have_timers(self):
        result = build_canning_checklist("water_bath_canning", "tomato", 0, 30)
        step7 = result.steps[6]
        assert step7.timer_minutes == 30

  def test_seal_check_reminder(self):
        result = build_canning_checklist("water_bath_canning", "tomato", 0, 30)
        step8 = result.steps[7]
        assert step8.reminder_24h is True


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
