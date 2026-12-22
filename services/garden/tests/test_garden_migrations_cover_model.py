"""Every column a garden model gains must reach existing databases.

``SQLModel.metadata.create_all`` creates missing tables and never alters an
existing one, so a field added to a model is invisible to an install with data:
every query on that table fails with "no such column" until a migration adds it.
This test pins the columns each table had before ``main.SCHEMA_COLUMNS`` existed;
a column that is in neither that snapshot nor SCHEMA_COLUMNS fails here, naming
the entry to add.

A brand new table needs nothing: ``create_all`` creates it whole. Add it to
BASELINE once it has shipped, so later columns on it are caught too.
"""
from sqlalchemy import create_engine, inspect, text
from sqlmodel import SQLModel

import services.garden.models  # noqa: F401  (registers the tables)
from services.garden import main as garden_main
from services.garden.main import SCHEMA_COLUMNS

# Baseline columns per table as of the commit that introduced SCHEMA_COLUMNS.
# Any column present in the model but NOT in BASELINE must be in SCHEMA_COLUMNS.
BASELINE: dict[str, set[str]] = {
    "garden_profile": {
        "created_at",
        "daily_digest_time",
        "family_size",
        "family_size_override",
        "first_fall_frost_mmdd",
        "hardiness_zone",
        "last_spring_frost_mmdd",
        "preservation_prefs",
        "units",
        "updated_at",
        "user_id",
        "yard_canvas_json",
        "zone_source",
    },
    "locations": {
        "area_id",
        "area_sqft",
        "assigned_to",
        "covered",
        "created_at",
        "draft_notes",
        "id",
        "kind",
        "length_ft",
        "light_notes",
        "map_x",
        "map_y",
        "name",
        "rotation_deg",
        "skylight_chore_id",
        "skylight_sync_enabled",
        "sun_exposure",
        "updated_at",
        "width_ft",
    },
    "plants": {
        "area_sqft_used",
        "assigned_to",
        "calibration_factor",
        "category",
        "created_at",
        "distance_from_window",
        "expected_harvest_end",
        "expected_harvest_start",
        "has_drainage",
        "id",
        "last_harvested_at",
        "last_repotted_date",
        "location_id",
        "nickname",
        "notes",
        "planting_method",
        "pot_material",
        "pot_size_in",
        "quantity",
        "regrowth_cooldown_days",
        "skylight_assignee",
        "skylight_chore_id",
        "skylight_sync_enabled",
        "soil_mix",
        "species_ref",
        "status",
        "updated_at",
        "window_direction",
    },
    "harvest_logs": {
        "created_at",
        "disposition",
        "flavor_notes",
        "harvested_at",
        "harvested_by",
        "id",
        "notes",
        "plant_id",
        "quantity",
        "taste_rating",
        "unit",
    },
    "care_rules": {
        "action",
        "calibration_factor",
        "created_at",
        "id",
        "interval_days",
        "next_due_at",
        "plant_id",
        "paused",
        "rain_skip_enabled",
        "snoozed_until",
        "updated_at",
        "winter_multiplier",
    },
    "care_logs": {
        "action",
        "created_at",
        "id",
        "location_id",
        "notes",
        "performed_by",
        "plant_id",
        "sensor_snapshot_json",
        "source",
    },
    "custom_species": {
        "cold_draft_sensitive",
        "common_name",
        "common_pests",
        "created_at",
        "days_to_maturity",
        "description",
        "dryness_cue",
        "family",
        "fertilizing",
        "frost_tolerance",
        "grooming_propagation",
        "humidity_band",
        "key",
        "light_level",
        "misting_rule",
        "preservation_methods",
        "repot_interval_months",
        "reviewed_at",
        "reviewed_by",
        "source",
        "soil_mix",
        "symptoms",
        "temp_max_f",
        "temp_min_f",
        "tall_trellis",
        "toxicity_level",
        "toxicity_notes",
        "updated_at",
        "usda_acidity_class",
        "usda_zone_max",
        "usda_zone_min",
        "water_quality",
        "watering_interval_days",
        "watering_method",
        "winter_multiplier",
    },
    "pantry_goals": {
        "created_at",
        "crop_refs_json",
        "id",
        "item",
        "method",
        "notes",
        "season_year",
        "target_qty",
        "unit",
        "updated_at",
    },
    "pantry_batches": {
        "batch_date",
        "created_at",
        "goal_id",
        "id",
        "label",
        "logged_by",
        "method",
        "notes",
        "qty_initial",
        "qty_remaining",
        "storage_location",
        "unit",
        "updated_at",
        "use_by_date",
    },
    "plant_photos": {
        "ai_summary_json",
        "created_at",
        "id",
        "kind",
        "nextcloud_path",
        "notes",
        "plant_id",
        "taken_at",
        "taken_by",
        "thumb_path",
    },
    "garden_plans": {
        "created_at",
        "family_size",
        "id",
        "mode",
        "name",
        "season",
        "status",
        "updated_at",
        "year",
    },
    "plan_cells": {
        "col",
        "created_at",
        "crop_family",
        "id",
        "location_id",
        "notes",
        "plan_id",
        "plant_id",
        "quantity",
        "row",
        "species_ref",
        "updated_at",
    },
    "garden_homehub_bindings": {
        "active_run_ends_at",
        "active_run_started_at",
        "created_at",
        "daily_max_runs",
        "grow_light_enabled",
        "grow_light_entity_id",
        "grow_light_off_time",
        "grow_light_on_time",
        "humidity_entity_id",
        "id",
        "lux_entity_id",
        "max_run_minutes",
        "moisture_entity_id",
        "moisture_override_enabled",
        "moisture_threshold_pct",
        "nfc_tag_id",
        "rain_interlock",
        "target_id",
        "target_kind",
        "temperature_entity_id",
        "updated_at",
        "valve_entity_id",
        "valve_mode",
    },
    "garden_valve_runs": {
        "binding_id",
        "closed_at",
        "ends_at",
        "id",
        "minutes",
        "performed_by",
        "started_at",
        "trigger",
        "valve_entity_id",
    },
    "seed_packets": {
        "care_tips",
        "created_at",
        "culinary_uses_json",
        "cultivar_name",
        "days_to_maturity",
        "flavor_profile_json",
        "generation",
        "germ_days_max",
        "germ_days_min",
        "germ_temp_max_f",
        "germ_temp_min_f",
        "harvest_tips",
        "id",
        "isolation_notes",
        "lot_year",
        "nutrition_highlights_json",
        "open_pollinated",
        "organic",
        "packet_count",
        "parent_plant_id",
        "photo_url",
        "price_cents",
        "product_url",
        "retailer",
        "retailer_notes",
        "reviewed_at",
        "reviewed_by",
        "seed_spacing_in",
        "seeds_remaining",
        "sowing_depth_in",
        "species_ref",
        "source",
        "sun_requirement",
        "updated_at",
        "usda_zone_max",
        "usda_zone_min",
        "viability_test_pct",
        "viability_tested_at",
        "watch_stock_price",
        "wishlisted",
    },
    "seed_reviews": {
        "climate_notes",
        "created_at",
        "days_to_harvest",
        "disease_notes",
        "flavor_notes",
        "germination_quality",
        "germination_rate_pct",
        "grower",
        "id",
        "plants_germinated",
        "rating",
        "seeds_sown",
        "species_key",
        "tags",
        "updated_at",
        "would_buy_again",
        "yield_habit_notes",
        "zone",
    },
    "seed_price_checks": {
        "base_price",
        "checked_at",
        "cost_per_gram",
        "cost_per_seed",
        "expected_back_in_stock",
        "id",
        "kind",
        "notes",
        "quantity",
        "recommended",
        "retailer",
        "seeds_per_gram",
        "shipping_cost",
        "shipping_threshold",
        "sku",
        "species_key",
        "status",
        "total_landed_cost",
        "url",
    },
    "plant_experiments": {
        "concluded_at",
        "control_plant_id",
        "created_at",
        "experiment_type",
        "hypothesis",
        "id",
        "lessons_learned",
        "outcome",
        "plant_id",
        "seed_start_id",
        "started_at",
        "status",
        "title",
        "updated_at",
    },
    "plant_journal_entries": {
        "body",
        "created_at",
        "entry_date",
        "entry_type",
        "experiment_id",
        "id",
        "logged_by",
        "metrics_json",
        "photo_id",
        "plant_id",
        "seed_start_id",
        "tags_json",
        "title",
        "updated_at",
        "weather_snapshot_json",
    },
    "herbal_batches": {
        "batch_date",
        "created_at",
        "herb_key",
        "id",
        "label",
        "method",
        "notes",
        "qty_initial",
        "qty_remaining",
        "storage_location",
        "unit",
        "updated_at",
        "use_by_date",
    },
}


def test_every_model_column_is_in_the_baseline_or_a_migration():
    added = {(table, column) for table, column, _ in SCHEMA_COLUMNS}
    missing = []
    for name, table in SQLModel.metadata.tables.items():
        if name not in BASELINE:
            continue
        for column in table.columns:
            if column.name not in BASELINE[name] and (name, column.name) not in added:
                missing.append(f'("{name}", "{column.name}", <SQL>)')
    assert not missing, "add these to services/garden/main.py SCHEMA_COLUMNS: " + ", ".join(missing)


def test_an_old_garden_profile_table_gains_every_new_column(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    SQLModel.metadata.create_all(engine)
    keep = sorted(BASELINE["garden_profile"])
    defs = ['"user_id" VARCHAR PRIMARY KEY' if column == "user_id" else f'"{column}"' for column in keep]
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE garden_profile"))
        conn.execute(text(f"CREATE TABLE garden_profile ({', '.join(defs)})"))

    garden_main.app.state.engine = engine
    garden_main._ensure_schema_upgrades()

    have = {column["name"] for column in inspect(engine).get_columns("garden_profile")}
    wanted = {column.name for column in SQLModel.metadata.tables["garden_profile"].columns}
    assert wanted <= have, sorted(wanted - have)


def test_an_old_herbal_batches_table_gains_every_new_column(tmp_path, monkeypatch):
    """Test that the new herbal_batches table gets all columns via migration."""
    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    SQLModel.metadata.create_all(engine)
    keep = sorted(BASELINE["herbal_batches"])
    defs = ['"id" VARCHAR PRIMARY KEY' if column == "id" else f'"{column}"' for column in keep]
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE herbal_batches"))
        conn.execute(text(f"CREATE TABLE herbal_batches ({', '.join(defs)})"))

    garden_main.app.state.engine = engine
    garden_main._ensure_schema_upgrades()

    have = {column["name"] for column in inspect(engine).get_columns("herbal_batches")}
    wanted = {column.name for column in SQLModel.metadata.tables["herbal_batches"].columns}
    assert wanted <= have, sorted(wanted - have)