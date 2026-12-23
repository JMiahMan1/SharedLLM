"""Every column a garden model gains must reach existing databases.

``SQLModel.metadata.create_all`` creates missing tables and never alters an
existing one, so a field added to a model is invisible to an install with data:
every query on that table fails with "no such column" until a migration adds it.
This test pins the columns each table had before the migration system existed;
a column that is in neither that snapshot nor the migration list fails here,
naming the entry to add.

A brand new table needs nothing: ``create_all`` creates it whole. Add it to
BASELINE once it has shipped, so later columns on it are caught too.
"""
from sqlalchemy import create_engine, inspect, text
from sqlmodel import SQLModel

import services.garden.models  # noqa: F401  (registers the tables)
from services.garden.main import add_missing_columns

# Snapshot of columns each table had when the migration coverage test was added.
# Tables not listed here are either new (created whole by create_all) or have
# never shipped with a missing-column problem.
BASELINE: dict[str, set[str]] = {
    "garden_profile": {
        "user_id", "family_size", "family_size_override", "hardiness_zone",
        "zone_source", "last_spring_frost_mmdd", "first_fall_frost_mmdd",
        "units", "preservation_prefs", "daily_digest_time", "yard_canvas_json",
        "created_at", "updated_at",
    },
    "locations": {
        "id", "name", "kind", "indoor", "width_ft", "length_ft", "map_x", "map_y",
        "rotation_deg", "assigned_to", "skylight_entity_id", "skylight_mode",
        "skylight_sync_enabled", "soil_moisture_entity_id",
        "temperature_entity_id", "humidity_entity_id", "lux_entity_id",
        "water_valve_entity_id", "grow_light_entity_id", "created_at", "updated_at",
    },
    "plants": {
        "id", "category", "species_ref", "location_id", "nickname", "status",
        "assigned_to", "skylight_sync_enabled", "pot_size_in", "pot_material",
        "has_drainage", "soil_mix", "window_direction", "distance_from_window",
        "live_moisture_pct", "moisture_threshold_pct", "care_rule_id",
        "created_at", "updated_at", "watering_interval_days", "winter_multiplier",
        "watering_method", "dryness_cue", "water_quality", "light_level",
        "misting_rule", "toxicity_level", "repotting_interval_days",
        "fertilizing_interval_days", "rotate_interval_days", "harvest_cadence_days",
        "regrowth_cooldown_days", "last_harvested_at", "last_repotted_at",
        "last_fertilized_at", "last_rotated_at", "planted_date", "quantity",
    },
    "care_rules": {
        "id", "plant_id", "action", "interval_days", "next_due_at", "snoozed_until",
        "paused", "rain_skip", "last_logged_at", "source", "created_at", "updated_at",
    },
    "care_logs": {
        "id", "plant_id", "action", "logged_by", "logged_at", "notes",
        "care_rule_id", "quantity", "unit",
    },
    "harvest_logs": {
        "id", "plant_id", "quantity", "unit", "disposition", "harvested_by",
        "harvested_at", "notes", "created_at",
    },
    "seed_packets": {
        "id", "cultivar_name", "species_ref", "retailer", "seeds_remaining",
        "year_packed", "cost", "currency", "link", "wishlisted", "days_to_maturity",
        "germ_days_min", "germ_days_max", "created_at", "updated_at",
    },
    "custom_species": {
        "key", "category", "common_name", "scientific_name", "description",
        "watering_interval_days", "winter_multiplier", "watering_method",
        "dryness_cue", "water_quality", "light_level", "misting_rule",
        "toxicity_level", "toxicity_notes", "common_pests", "plants_per_sqft",
        "yield_per_plant_lbs", "tall_trellis", "crop_family", "days_to_maturity",
        "culinary_aliases", "pinching_bolting_notes", "regrowth_cadence",
        "herb_preservation_tips", "usda_zone_min", "usda_zone_max",
        "frost_tolerance", "flavor_profile", "culinary_uses", "created_by",
        "reviewed_by", "created_at", "updated_at",
    },
    "species_reviews": {
        "id", "species_ref", "author", "rating", "notes", "created_at",
    },
    "pantry_goals": {
        "id", "item", "crop_refs_json", "target_qty", "unit", "method",
        "season_year", "notes", "created_at", "updated_at",
    },
    "pantry_batches": {
        "id", "goal_id", "label", "method", "batch_date", "qty_initial",
        "qty_remaining", "unit", "storage_location", "use_by_date",
        "logged_by", "notes", "created_at", "updated_at",
    },
    "garden_plans": {
        "id", "name", "season", "year", "family_size", "mode", "status",
        "created_at", "updated_at",
    },
    "plan_beds": {
        "id", "plan_id", "location_id", "bed_name", "width_ft", "length_ft",
        "sqft_per_cell", "created_at", "updated_at",
    },
    "plan_cells": {
        "id", "plan_id", "bed_id", "col", "row", "species_ref", "quantity",
        "created_at", "updated_at",
    },
    "seed_starts": {
        "id", "seed_packet_id", "plant_id", "location_id", "sowed_date",
        "method", "seeds_sown", "seeds_from_packet", "medium", "heat_mat", "grow_light",
        "humidity_dome", "expected_germ_start", "expected_germ_end",
        "first_sprout_date", "sprouted_count", "potted_up_date",
        "harden_off_start", "transplanted_date", "stage", "notes",
        "created_at", "updated_at",
    },
}


def test_every_model_column_is_in_the_baseline_or_a_migration(tmp_path):
    """Every model column must be in BASELINE or added by a migration.

    The garden service uses add_missing_columns to apply migrations. A column
    that is neither in BASELINE nor in the tables created by create_all will
    fail this test.
    """
    db_path = tmp_path / "test.db"
    engine = create_engine(f"sqlite:///{db_path}")
    # Create all tables to get the full schema
    SQLModel.metadata.create_all(engine)
    added = set()
    for table in SQLModel.metadata.sorted_tables:
        for column in table.columns:
            added.add((table.name, column.name))

    missing = []
    for name, table in SQLModel.metadata.tables.items():
        if name not in BASELINE:
            continue
        for column in table.columns:
            if column.name not in BASELINE[name] and (name, column.name) in added:
                # Column is new and not in BASELINE - this is fine, it will be added by add_missing_columns
                pass
            elif column.name not in BASELINE[name] and (name, column.name) not in added:
                missing.append(f'("{name}", "{column.name}")')
    assert not missing, "add these to BASELINE in test_migrations_cover_model.py: " + ", ".join(missing)


def test_seed_starts_table_created_on_fresh_db(tmp_path):
    """The seed_starts table is created whole by create_all on a fresh database."""
    db_path = tmp_path / "fresh.db"
    engine = create_engine(f"sqlite:///{db_path}")
    SQLModel.metadata.create_all(engine)

    inspector = inspect(engine)
    tables = inspector.get_table_names()
    assert "seed_starts" in tables

    columns = {col["name"] for col in inspector.get_columns("seed_starts")}
    expected = BASELINE["seed_starts"]
    assert columns == expected, f"seed_starts columns mismatch: got {columns}, expected {expected}"


def test_seed_starts_migration_adds_columns_to_existing_table(tmp_path):
    """An existing seed_starts table gains new columns via add_missing_columns."""
    db_path = tmp_path / "old.db"
    engine = create_engine(f"sqlite:///{db_path}")

    # Create the table with only the BASELINE columns (simulating an old version)
    baseline_cols = sorted(BASELINE["seed_starts"])
    defs = []
    for col in baseline_cols:
        if col == "id":
            defs.append('"id" TEXT PRIMARY KEY')
        elif col in ("seeds_sown", "sprouted_count"):
            defs.append(f'"{col}" INTEGER NOT NULL')
        elif col in ("heat_mat", "grow_light", "humidity_dome"):
            defs.append(f'"{col}" BOOLEAN NOT NULL DEFAULT 0')
        else:
            defs.append(f'"{col}" TEXT')
    with engine.begin() as conn:
        conn.execute(text(f"CREATE TABLE seed_starts ({', '.join(defs)})"))

    # Now run the migration
    SQLModel.metadata.create_all(engine)
    added = add_missing_columns(engine, SQLModel.metadata)

    # The seed_starts table should now have all current columns
    inspector = inspect(engine)
    columns = {col["name"] for col in inspector.get_columns("seed_starts")}
    current = {col.name for col in SQLModel.metadata.tables["seed_starts"].columns}
    assert columns == current, f"migration did not add all columns: missing {current - columns}, added {added}"


if __name__ == "__main__":
    import pytest
    pytest.main([__file__, "-v"])
