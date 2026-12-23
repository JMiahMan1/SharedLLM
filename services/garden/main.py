"""Jarvis Garden service: Species-Smart Houseplants MVP (Phase 1).

Port 8012, container `sharedllm_garden`.  Stores household garden state in
`/data/garden.db` (SQLite, `GARDEN_DATABASE_URL` / `GARDEN_DB_PATH` override)
and reads the read-only botanical seed at `/data/plants-seed.db`
(`PLANT_SEED_PATH` override; absent seed degrades gracefully).

Auth: `X-Internal-Secret` required on all routes except `GET /health`.
User/role headers forwarded by the Gateway: `X-User-Id`, `X-User-Role`,
`X-Is-Admin`, `X-Family-Manage`.

Phase 1 permissions ("open care, guarded structure"):
  * Everyone (child, teen, adult_child, mother, father, admin): view garden,
    log watering/care/snooze ("Still damp").
  * Adults & admins (adult_child, mother, father, admin): add/edit/archive
    locations, plants, and care rules.
"""
from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import math
import os
import re
from collections.abc import Iterator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path as FilePath
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlmodel import Session, SQLModel, create_engine, select

from services.common import household_tz
from services.common import weather_client as weather
from services.common.secrets import secret_matches
from services.common.sqlite import add_missing_columns, apply_sqlite_pragmas
from services.config import INTERNAL_SECRET
from services.garden import clock, flavor_health, herbal_guide, household, plant_seed, seed_price_checks, seed_retailer, seed_reviews, weather_care
from services.garden import homehub_hardware as hardware
from services.garden import hub_rooms as rooms_hub
from services.garden import preservation as pantry
from services.garden.achievements import evaluate as evaluate_achievements
from services.garden.cadence import (
    auto_seed_care_rules,
    compute_interval,
    nudge_calibration,
    placement_fit,
)
from services.garden.models import (
    MAX_DAILY_RUNS_LIMIT,
    MAX_RUN_MINUTES_LIMIT,
    VALVE_MODES,
    CareLog,
    CareLogIn,
    CareRule,
    CareRuleIn,
    CustomSpecies,
    GardenPlan,
    GardenPlanIn,
    GardenPlanOut,
    GardenPlanPatch,
    GardenProfile,
    GardenProfileIn,
    GardenProfileOut,
    HarvestLog,
    HarvestLogIn,
    HarvestLogOut,
    HomeHubBinding,
    HomeHubBindingIn,
    HomeHubBindingOut,
    Location,
    LocationIn,
    LocationOut,
    PantryBatch,
    PantryBatchIn,
    PantryBatchOut,
    PantryBatchPatch,
    PantryBatchUseIn,
    PantryGoal,
    PantryGoalIn,
    PantryGoalOut,
    PantryGoalPatch,
    PlanCell,
    PlanCellIn,
    Plant,
    PlantExperiment,
    PlantExperimentIn,
    PlantExperimentOut,
    PlantIn,
    PlantJournalEntry,
    PlantJournalEntryIn,
    PlantJournalEntryOut,
    PlantPhoto,
    PlantPhotoIn,
    PlantPhotoOut,
    SeedPacket,
    SeedPacketIn,
    SeedPacketOut,
    SeedPriceCheckIn,
    SeedReviewIn,
    ValveRun,
    ValveRunIn,
    utcnow,
)
from services.garden.notices import build_digest, collect_due_tasks, digest_loop
from services.garden.planner import (
    auto_arrange_bed,
    check_plan,
    default_frost_dates,
    detect_zone_for_location,
    mmdd_sort_key,
    pantry_goal_backcalc,
    planting_milestones,
    season_length_days,
    simple_sizing,
)
from services.garden.skylight_sync import mirror_care_log
from services.garden.species_lookup import (
    handle_species_custom,
    handle_species_custom_delete,
    handle_species_lookup,
    resolve_species,
)
from services.garden.weather_care import (
    _is_outdoor_uncovered as _is_outdoor_uncovered_location,
)
from services.garden.weather_care import (
    build_weather_summary,
    handle_weather_webhook,
    pause_watering,
    weather_poller,
)
from services.shared.info_endpoint import info_router

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s [%(levelname)s] [%(name)s] %(message)s"
)
log = logging.getLogger("garden")

from services.common.central_log import install_central_logging  # noqa: E402

install_central_logging("garden")

DEFAULT_DATABASE_URL = "sqlite:////data/garden.db"
DEFAULT_SEED_PATH = "/app/plants-seed.db"

ADULT_ROLES = frozenset({"adult_child", "mother", "father", "admin"})
ALL_ROLES = frozenset({"child", "teen", "adult_child", "mother", "father", "admin"})


# --------------------------------------------------------------------------- schema migrations

#: ``SQLModel.metadata.create_all`` creates missing tables and never adds a
#: column to one that exists, so every column added after the first release
#: has to be listed here or an old install crashes with "no such column".
#: ``(table, column, ALTER statement)``; additive only.
SCHEMA_COLUMNS: tuple[tuple[str, str, str], ...] = (
    # garden_profile additions
    ("garden_profile", "family_size_override",
     "ALTER TABLE garden_profile ADD COLUMN family_size_override INTEGER"),
    ("garden_profile", "zone_source",
     "ALTER TABLE garden_profile ADD COLUMN zone_source VARCHAR NOT NULL DEFAULT 'manual'"),
    ("garden_profile", "yard_canvas_json",
     "ALTER TABLE garden_profile ADD COLUMN yard_canvas_json VARCHAR"),
    # plants additions
    ("plants", "skylight_assignee",
     "ALTER TABLE plants ADD COLUMN skylight_assignee VARCHAR"),
    ("plants", "last_harvested_at",
     "ALTER TABLE plants ADD COLUMN last_harvested_at VARCHAR"),
    ("plants", "regrowth_cooldown_days",
     "ALTER TABLE plants ADD COLUMN regrowth_cooldown_days INTEGER"),
    ("plants", "expected_harvest_start",
     "ALTER TABLE plants ADD COLUMN expected_harvest_start VARCHAR"),
    ("plants", "expected_harvest_end",
     "ALTER TABLE plants ADD COLUMN expected_harvest_end VARCHAR"),
    ("plants", "planting_method",
     "ALTER TABLE plants ADD COLUMN planting_method VARCHAR"),
    ("plants", "area_sqft_used",
     "ALTER TABLE plants ADD COLUMN area_sqft_used REAL"),
    ("plants", "notes",
     "ALTER TABLE plants ADD COLUMN notes VARCHAR"),
    ("plants", "last_repotted_date",
     "ALTER TABLE plants ADD COLUMN last_repotted_date VARCHAR"),
    ("plants", "planted_date",
     "ALTER TABLE plants ADD COLUMN planted_date VARCHAR"),
    # harvest_logs additions (Phase 4)
    ("harvest_logs", "taste_rating",
     "ALTER TABLE harvest_logs ADD COLUMN taste_rating INTEGER"),
    ("harvest_logs", "flavor_notes",
     "ALTER TABLE harvest_logs ADD COLUMN flavor_notes VARCHAR"),
    # care_rules additions
    ("care_rules", "calibration_factor",
     "ALTER TABLE care_rules ADD COLUMN calibration_factor REAL NOT NULL DEFAULT 1.0"),
    ("care_rules", "rain_skip_enabled",
     "ALTER TABLE care_rules ADD COLUMN rain_skip_enabled BOOLEAN NOT NULL DEFAULT 0"),
    ("care_rules", "snoozed_until",
     "ALTER TABLE care_rules ADD COLUMN snoozed_until VARCHAR"),
    ("care_rules", "paused",
     "ALTER TABLE care_rules ADD COLUMN paused BOOLEAN NOT NULL DEFAULT 0"),
    # care_logs additions
    ("care_logs", "sensor_snapshot_json",
     "ALTER TABLE care_logs ADD COLUMN sensor_snapshot_json VARCHAR"),
    ("care_logs", "location_id",
     "ALTER TABLE care_logs ADD COLUMN location_id VARCHAR"),
    # custom_species additions
    ("custom_species", "updated_at",
     "ALTER TABLE custom_species ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    ("custom_species", "cold_draft_sensitive",
     "ALTER TABLE custom_species ADD COLUMN cold_draft_sensitive BOOLEAN NOT NULL DEFAULT 0"),
    ("custom_species", "repot_interval_months",
     "ALTER TABLE custom_species ADD COLUMN repot_interval_months REAL"),
    ("custom_species", "grooming_propagation",
     "ALTER TABLE custom_species ADD COLUMN grooming_propagation VARCHAR"),
    ("custom_species", "common_pests",
     "ALTER TABLE custom_species ADD COLUMN common_pests VARCHAR"),
    ("custom_species", "symptoms",
     "ALTER TABLE custom_species ADD COLUMN symptoms VARCHAR"),
    ("custom_species", "frost_tolerance",
     "ALTER TABLE custom_species ADD COLUMN frost_tolerance VARCHAR"),
    ("custom_species", "usda_zone_min",
     "ALTER TABLE custom_species ADD COLUMN usda_zone_min INTEGER"),
    ("custom_species", "usda_zone_max",
     "ALTER TABLE custom_species ADD COLUMN usda_zone_max INTEGER"),
    ("custom_species", "days_to_maturity",
     "ALTER TABLE custom_species ADD COLUMN days_to_maturity INTEGER"),
    ("custom_species", "tall_trellis",
     "ALTER TABLE custom_species ADD COLUMN tall_trellis INTEGER NOT NULL DEFAULT 0"),
    ("custom_species", "toxicity_level",
     "ALTER TABLE custom_species ADD COLUMN toxicity_level VARCHAR"),
    ("custom_species", "toxicity_notes",
     "ALTER TABLE custom_species ADD COLUMN toxicity_notes VARCHAR"),
    ("custom_species", "preservation_methods",
     "ALTER TABLE custom_species ADD COLUMN preservation_methods VARCHAR"),
    ("custom_species", "usda_acidity_class",
     "ALTER TABLE custom_species ADD COLUMN usda_acidity_class VARCHAR"),
    ("custom_species", "category",
     "ALTER TABLE custom_species ADD COLUMN category VARCHAR NOT NULL"),
    ("custom_species", "scientific_name",
     "ALTER TABLE custom_species ADD COLUMN scientific_name VARCHAR"),
    ("custom_species", "source",
     "ALTER TABLE custom_species ADD COLUMN source VARCHAR NOT NULL DEFAULT 'manual'"),
    ("custom_species", "reviewed_by",
     "ALTER TABLE custom_species ADD COLUMN reviewed_by VARCHAR"),
    ("custom_species", "reviewed_at",
     "ALTER TABLE custom_species ADD COLUMN reviewed_at VARCHAR"),
    # pantry_goals (Phase 5)
    ("pantry_goals", "id",
     "ALTER TABLE pantry_goals ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("pantry_goals", "item",
     "ALTER TABLE pantry_goals ADD COLUMN item VARCHAR NOT NULL"),
    ("pantry_goals", "crop_refs_json",
     "ALTER TABLE pantry_goals ADD COLUMN crop_refs_json VARCHAR NOT NULL DEFAULT '[]'"),
    ("pantry_goals", "target_qty",
     "ALTER TABLE pantry_goals ADD COLUMN target_qty REAL NOT NULL DEFAULT 0.0"),
    ("pantry_goals", "unit",
     "ALTER TABLE pantry_goals ADD COLUMN unit VARCHAR NOT NULL"),
    ("pantry_goals", "method",
     "ALTER TABLE pantry_goals ADD COLUMN method VARCHAR NOT NULL"),
    ("pantry_goals", "season_year",
     "ALTER TABLE pantry_goals ADD COLUMN season_year INTEGER NOT NULL DEFAULT 0"),
    ("pantry_goals", "notes",
     "ALTER TABLE pantry_goals ADD COLUMN notes VARCHAR"),
    ("pantry_goals", "created_at",
     "ALTER TABLE pantry_goals ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("pantry_goals", "updated_at",
     "ALTER TABLE pantry_goals ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # pantry_batches (Phase 6)
    ("pantry_batches", "id",
     "ALTER TABLE pantry_batches ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("pantry_batches", "goal_id",
     "ALTER TABLE pantry_batches ADD COLUMN goal_id VARCHAR"),
    ("pantry_batches", "label",
     "ALTER TABLE pantry_batches ADD COLUMN label VARCHAR NOT NULL"),
    ("pantry_batches", "method",
     "ALTER TABLE pantry_batches ADD COLUMN method VARCHAR NOT NULL"),
    ("pantry_batches", "batch_date",
     "ALTER TABLE pantry_batches ADD COLUMN batch_date VARCHAR NOT NULL DEFAULT ''"),
    ("pantry_batches", "qty_initial",
     "ALTER TABLE pantry_batches ADD COLUMN qty_initial REAL NOT NULL DEFAULT 0.0"),
    ("pantry_batches", "qty_remaining",
     "ALTER TABLE pantry_batches ADD COLUMN qty_remaining REAL NOT NULL DEFAULT 0.0"),
    ("pantry_batches", "unit",
     "ALTER TABLE pantry_batches ADD COLUMN unit VARCHAR NOT NULL"),
    ("pantry_batches", "storage_location",
     "ALTER TABLE pantry_batches ADD COLUMN storage_location VARCHAR"),
    ("pantry_batches", "use_by_date",
     "ALTER TABLE pantry_batches ADD COLUMN use_by_date VARCHAR"),
    ("pantry_batches", "logged_by",
     "ALTER TABLE pantry_batches ADD COLUMN logged_by VARCHAR"),
    ("pantry_batches", "notes",
     "ALTER TABLE pantry_batches ADD COLUMN notes VARCHAR"),
    ("pantry_batches", "created_at",
     "ALTER TABLE pantry_batches ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("pantry_batches", "updated_at",
     "ALTER TABLE pantry_batches ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # plant_photos (Phase 7)
    ("plant_photos", "id",
     "ALTER TABLE plant_photos ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("plant_photos", "plant_id",
     "ALTER TABLE plant_photos ADD COLUMN plant_id VARCHAR NOT NULL"),
    ("plant_photos", "nextcloud_path",
     "ALTER TABLE plant_photos ADD COLUMN nextcloud_path VARCHAR"),
    ("plant_photos", "thumb_path",
     "ALTER TABLE plant_photos ADD COLUMN thumb_path VARCHAR"),
    ("plant_photos", "taken_at",
     "ALTER TABLE plant_photos ADD COLUMN taken_at VARCHAR NOT NULL DEFAULT ''"),
    ("plant_photos", "taken_by",
     "ALTER TABLE plant_photos ADD COLUMN taken_by VARCHAR"),
    ("plant_photos", "kind",
     "ALTER TABLE plant_photos ADD COLUMN kind VARCHAR NOT NULL DEFAULT 'progress'"),
    ("plant_photos", "ai_summary_json",
     "ALTER TABLE plant_photos ADD COLUMN ai_summary_json VARCHAR"),
    ("plant_photos", "notes",
     "ALTER TABLE plant_photos ADD COLUMN notes VARCHAR"),
    ("plant_photos", "created_at",
     "ALTER TABLE plant_photos ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    # garden_plans (Phase 5)
    ("garden_plans", "id",
     "ALTER TABLE garden_plans ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("garden_plans", "name",
     "ALTER TABLE garden_plans ADD COLUMN name VARCHAR NOT NULL"),
    ("garden_plans", "season",
     "ALTER TABLE garden_plans ADD COLUMN season VARCHAR NOT NULL"),
    ("garden_plans", "year",
     "ALTER TABLE garden_plans ADD COLUMN year INTEGER NOT NULL DEFAULT 0"),
    ("garden_plans", "family_size",
     "ALTER TABLE garden_plans ADD COLUMN family_size INTEGER NOT NULL"),
    ("garden_plans", "mode",
     "ALTER TABLE garden_plans ADD COLUMN mode VARCHAR NOT NULL"),
    ("garden_plans", "status",
     "ALTER TABLE garden_plans ADD COLUMN status VARCHAR NOT NULL DEFAULT 'draft'"),
    ("garden_plans", "created_at",
     "ALTER TABLE garden_plans ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("garden_plans", "updated_at",
     "ALTER TABLE garden_plans ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # plan_cells (Phase 5)
    ("plan_cells", "id",
     "ALTER TABLE plan_cells ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("plan_cells", "plan_id",
     "ALTER TABLE plan_cells ADD COLUMN plan_id VARCHAR NOT NULL"),
    ("plan_cells", "location_id",
     "ALTER TABLE plan_cells ADD COLUMN location_id VARCHAR NOT NULL"),
    ("plan_cells", "col",
     "ALTER TABLE plan_cells ADD COLUMN col INTEGER NOT NULL DEFAULT 0"),
    ("plan_cells", "row",
     "ALTER TABLE plan_cells ADD COLUMN row INTEGER NOT NULL DEFAULT 0"),
    ("plan_cells", "species_ref",
     "ALTER TABLE plan_cells ADD COLUMN species_ref VARCHAR"),
    ("plan_cells", "plant_id",
     "ALTER TABLE plan_cells ADD COLUMN plant_id VARCHAR"),
    ("plan_cells", "crop_family",
     "ALTER TABLE plan_cells ADD COLUMN crop_family VARCHAR"),
    ("plan_cells", "quantity",
     "ALTER TABLE plan_cells ADD COLUMN quantity REAL NOT NULL DEFAULT 1.0"),
    ("plan_cells", "notes",
     "ALTER TABLE plan_cells ADD COLUMN notes VARCHAR"),
    ("plan_cells", "created_at",
     "ALTER TABLE plan_cells ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("plan_cells", "updated_at",
     "ALTER TABLE plan_cells ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # garden_homehub_bindings (Phase 8)
    ("garden_homehub_bindings", "id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("garden_homehub_bindings", "target_kind",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN target_kind VARCHAR NOT NULL"),
    ("garden_homehub_bindings", "target_id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN target_id VARCHAR NOT NULL"),
    ("garden_homehub_bindings", "moisture_entity_id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN moisture_entity_id VARCHAR"),
    ("garden_homehub_bindings", "temperature_entity_id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN temperature_entity_id VARCHAR"),
    ("garden_homehub_bindings", "humidity_entity_id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN humidity_entity_id VARCHAR"),
    ("garden_homehub_bindings", "lux_entity_id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN lux_entity_id VARCHAR"),
    ("garden_homehub_bindings", "grow_light_entity_id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN grow_light_entity_id VARCHAR"),
    ("garden_homehub_bindings", "grow_light_on_time",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN grow_light_on_time VARCHAR"),
    ("garden_homehub_bindings", "grow_light_off_time",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN grow_light_off_time VARCHAR"),
    ("garden_homehub_bindings", "grow_light_enabled",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN grow_light_enabled BOOLEAN NOT NULL DEFAULT 0"),
    ("garden_homehub_bindings", "valve_entity_id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN valve_entity_id VARCHAR"),
    ("garden_homehub_bindings", "valve_mode",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN valve_mode VARCHAR NOT NULL DEFAULT 'notify_only'"),
    ("garden_homehub_bindings", "moisture_override_enabled",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN moisture_override_enabled BOOLEAN NOT NULL DEFAULT 0"),
    ("garden_homehub_bindings", "moisture_threshold_pct",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN moisture_threshold_pct REAL NOT NULL DEFAULT 30.0"),
    ("garden_homehub_bindings", "max_run_minutes",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN max_run_minutes INTEGER NOT NULL DEFAULT 5"),
    ("garden_homehub_bindings", "daily_max_runs",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN daily_max_runs INTEGER NOT NULL DEFAULT 2"),
    ("garden_homehub_bindings", "rain_interlock",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN rain_interlock BOOLEAN NOT NULL DEFAULT 1"),
    ("garden_homehub_bindings", "active_run_started_at",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN active_run_started_at VARCHAR"),
    ("garden_homehub_bindings", "active_run_ends_at",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN active_run_ends_at VARCHAR"),
    ("garden_homehub_bindings", "nfc_tag_id",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN nfc_tag_id VARCHAR"),
    ("garden_homehub_bindings", "created_at",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("garden_homehub_bindings", "updated_at",
     "ALTER TABLE garden_homehub_bindings ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # garden_valve_runs (Phase 8)
    ("garden_valve_runs", "id",
     "ALTER TABLE garden_valve_runs ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("garden_valve_runs", "binding_id",
     "ALTER TABLE garden_valve_runs ADD COLUMN binding_id VARCHAR NOT NULL"),
    ("garden_valve_runs", "valve_entity_id",
     "ALTER TABLE garden_valve_runs ADD COLUMN valve_entity_id VARCHAR"),
    ("garden_valve_runs", "performed_by",
     "ALTER TABLE garden_valve_runs ADD COLUMN performed_by VARCHAR"),
    ("garden_valve_runs", "minutes",
     "ALTER TABLE garden_valve_runs ADD COLUMN minutes INTEGER NOT NULL DEFAULT 5"),
    ("garden_valve_runs", "trigger",
     "ALTER TABLE garden_valve_runs ADD COLUMN trigger VARCHAR NOT NULL DEFAULT 'manual'"),
    ("garden_valve_runs", "started_at",
     "ALTER TABLE garden_valve_runs ADD COLUMN started_at VARCHAR NOT NULL DEFAULT ''"),
    ("garden_valve_runs", "ends_at",
     "ALTER TABLE garden_valve_runs ADD COLUMN ends_at VARCHAR"),
    ("garden_valve_runs", "closed_at",
     "ALTER TABLE garden_valve_runs ADD COLUMN closed_at VARCHAR"),
    # seed_packets (Phase 9)
    ("seed_packets", "id",
     "ALTER TABLE seed_packets ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("seed_packets", "cultivar_name",
     "ALTER TABLE seed_packets ADD COLUMN cultivar_name VARCHAR NOT NULL"),
    ("seed_packets", "species_ref",
     "ALTER TABLE seed_packets ADD COLUMN species_ref VARCHAR NOT NULL"),
    ("seed_packets", "retailer",
     "ALTER TABLE seed_packets ADD COLUMN retailer VARCHAR NOT NULL"),
    ("seed_packets", "product_url",
     "ALTER TABLE seed_packets ADD COLUMN product_url VARCHAR"),
    ("seed_packets", "lot_year",
     "ALTER TABLE seed_packets ADD COLUMN lot_year VARCHAR"),
    ("seed_packets", "packet_count",
     "ALTER TABLE seed_packets ADD COLUMN packet_count INTEGER NOT NULL DEFAULT 1"),
    ("seed_packets", "seeds_remaining",
     "ALTER TABLE seed_packets ADD COLUMN seeds_remaining INTEGER NOT NULL DEFAULT 1"),
    ("seed_packets", "price_cents",
     "ALTER TABLE seed_packets ADD COLUMN price_cents INTEGER"),
    ("seed_packets", "organic",
     "ALTER TABLE seed_packets ADD COLUMN organic BOOLEAN NOT NULL DEFAULT 0"),
    ("seed_packets", "heirloom",
     "ALTER TABLE seed_packets ADD COLUMN heirloom BOOLEAN NOT NULL DEFAULT 0"),
    ("seed_packets", "open_pollinated",
     "ALTER TABLE seed_packets ADD COLUMN open_pollinated BOOLEAN NOT NULL DEFAULT 0"),
    ("seed_packets", "parent_plant_id",
     "ALTER TABLE seed_packets ADD COLUMN parent_plant_id VARCHAR"),
    ("seed_packets", "generation",
     "ALTER TABLE seed_packets ADD COLUMN generation INTEGER NOT NULL DEFAULT 0"),
    ("seed_packets", "isolation_notes",
     "ALTER TABLE seed_packets ADD COLUMN isolation_notes VARCHAR"),
    ("seed_packets", "viability_test_pct",
     "ALTER TABLE seed_packets ADD COLUMN viability_test_pct REAL"),
    ("seed_packets", "viability_tested_at",
     "ALTER TABLE seed_packets ADD COLUMN viability_tested_at VARCHAR"),
    ("seed_packets", "germ_days_min",
     "ALTER TABLE seed_packets ADD COLUMN germ_days_min INTEGER"),
    ("seed_packets", "germ_days_max",
     "ALTER TABLE seed_packets ADD COLUMN germ_days_max INTEGER"),
    ("seed_packets", "germ_temp_min_f",
     "ALTER TABLE seed_packets ADD COLUMN germ_temp_min_f REAL"),
    ("seed_packets", "germ_temp_max_f",
     "ALTER TABLE seed_packets ADD COLUMN germ_temp_max_f REAL"),
    ("seed_packets", "sowing_depth_in",
     "ALTER TABLE seed_packets ADD COLUMN sowing_depth_in REAL"),
    ("seed_packets", "seed_spacing_in",
     "ALTER TABLE seed_packets ADD COLUMN seed_spacing_in REAL"),
    ("seed_packets", "days_to_maturity",
     "ALTER TABLE seed_packets ADD COLUMN days_to_maturity INTEGER"),
    ("seed_packets", "sun_requirement",
     "ALTER TABLE seed_packets ADD COLUMN sun_requirement VARCHAR"),
    ("seed_packets", "usda_zone_min",
     "ALTER TABLE seed_packets ADD COLUMN usda_zone_min INTEGER"),
    ("seed_packets", "usda_zone_max",
     "ALTER TABLE seed_packets ADD COLUMN usda_zone_max INTEGER"),
    ("seed_packets", "care_tips",
     "ALTER TABLE seed_packets ADD COLUMN care_tips VARCHAR"),
    ("seed_packets", "harvest_tips",
     "ALTER TABLE seed_packets ADD COLUMN harvest_tips VARCHAR"),
    ("seed_packets", "flavor_profile_json",
     "ALTER TABLE seed_packets ADD COLUMN flavor_profile_json VARCHAR"),
    ("seed_packets", "culinary_uses_json",
     "ALTER TABLE seed_packets ADD COLUMN culinary_uses_json VARCHAR"),
    ("seed_packets", "nutrition_highlights_json",
     "ALTER TABLE seed_packets ADD COLUMN nutrition_highlights_json VARCHAR"),
    ("seed_packets", "retailer_notes",
     "ALTER TABLE seed_packets ADD COLUMN retailer_notes VARCHAR"),
    ("seed_packets", "photo_url",
     "ALTER TABLE seed_packets ADD COLUMN photo_url VARCHAR"),
    ("seed_packets", "wishlisted",
     "ALTER TABLE seed_packets ADD COLUMN wishlisted BOOLEAN NOT NULL DEFAULT 0"),
    ("seed_packets", "watch_stock_price",
     "ALTER TABLE seed_packets ADD COLUMN watch_stock_price BOOLEAN NOT NULL DEFAULT 0"),
    ("seed_packets", "source",
     "ALTER TABLE seed_packets ADD COLUMN source VARCHAR NOT NULL DEFAULT 'manual'"),
    ("seed_packets", "reviewed_by",
     "ALTER TABLE seed_packets ADD COLUMN reviewed_by VARCHAR"),
    ("seed_packets", "reviewed_at",
     "ALTER TABLE seed_packets ADD COLUMN reviewed_at VARCHAR"),
    ("seed_packets", "created_at",
     "ALTER TABLE seed_packets ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("seed_packets", "updated_at",
     "ALTER TABLE seed_packets ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # seed_reviews (Phase 9)
    ("seed_reviews", "id",
     "ALTER TABLE seed_reviews ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("seed_reviews", "species_key",
     "ALTER TABLE seed_reviews ADD COLUMN species_key VARCHAR NOT NULL"),
    ("seed_reviews", "grower",
     "ALTER TABLE seed_reviews ADD COLUMN grower VARCHAR NOT NULL"),
    ("seed_reviews", "rating",
     "ALTER TABLE seed_reviews ADD COLUMN rating INTEGER NOT NULL"),
    ("seed_reviews", "would_buy_again",
     "ALTER TABLE seed_reviews ADD COLUMN would_buy_again BOOLEAN NOT NULL DEFAULT 0"),
    ("seed_reviews", "germination_quality",
     "ALTER TABLE seed_reviews ADD COLUMN germination_quality VARCHAR"),
    ("seed_reviews", "days_to_harvest",
     "ALTER TABLE seed_reviews ADD COLUMN days_to_harvest INTEGER"),
    ("seed_reviews", "seeds_sown",
     "ALTER TABLE seed_reviews ADD COLUMN seeds_sown INTEGER"),
    ("seed_reviews", "plants_germinated",
     "ALTER TABLE seed_reviews ADD COLUMN plants_germinated INTEGER"),
    ("seed_reviews", "germination_rate_pct",
     "ALTER TABLE seed_reviews ADD COLUMN germination_rate_pct REAL"),
    ("seed_reviews", "flavor_notes",
     "ALTER TABLE seed_reviews ADD COLUMN flavor_notes VARCHAR"),
    ("seed_reviews", "climate_notes",
     "ALTER TABLE seed_reviews ADD COLUMN climate_notes VARCHAR"),
    ("seed_reviews", "disease_notes",
     "ALTER TABLE seed_reviews ADD COLUMN disease_notes VARCHAR"),
    ("seed_reviews", "yield_habit_notes",
     "ALTER TABLE seed_reviews ADD COLUMN yield_habit_notes VARCHAR"),
    ("seed_reviews", "zone",
     "ALTER TABLE seed_reviews ADD COLUMN zone VARCHAR"),
    ("seed_reviews", "tags",
     "ALTER TABLE seed_reviews ADD COLUMN tags VARCHAR"),
    ("seed_reviews", "created_at",
     "ALTER TABLE seed_reviews ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("seed_reviews", "updated_at",
     "ALTER TABLE seed_reviews ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # seed_price_checks (Phase 9)
    ("seed_price_checks", "id",
     "ALTER TABLE seed_price_checks ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("seed_price_checks", "species_key",
     "ALTER TABLE seed_price_checks ADD COLUMN species_key VARCHAR NOT NULL"),
    ("seed_price_checks", "retailer",
     "ALTER TABLE seed_price_checks ADD COLUMN retailer VARCHAR NOT NULL"),
    ("seed_price_checks", "sku",
     "ALTER TABLE seed_price_checks ADD COLUMN sku VARCHAR"),
    ("seed_price_checks", "url",
     "ALTER TABLE seed_price_checks ADD COLUMN url VARCHAR"),
    ("seed_price_checks", "kind",
     "ALTER TABLE seed_price_checks ADD COLUMN kind VARCHAR NOT NULL DEFAULT 'standard'"),
    ("seed_price_checks", "quantity",
     "ALTER TABLE seed_price_checks ADD COLUMN quantity INTEGER NOT NULL DEFAULT 0"),
    ("seed_price_checks", "total_landed_cost",
     "ALTER TABLE seed_price_checks ADD COLUMN total_landed_cost REAL NOT NULL DEFAULT 0.0"),
    ("seed_price_checks", "base_price",
     "ALTER TABLE seed_price_checks ADD COLUMN base_price REAL NOT NULL DEFAULT 0.0"),
    ("seed_price_checks", "shipping_cost",
     "ALTER TABLE seed_price_checks ADD COLUMN shipping_cost REAL NOT NULL DEFAULT 0.0"),
    ("seed_price_checks", "shipping_threshold",
     "ALTER TABLE seed_price_checks ADD COLUMN shipping_threshold REAL NOT NULL DEFAULT 0.0"),
    ("seed_price_checks", "cost_per_seed",
     "ALTER TABLE seed_price_checks ADD COLUMN cost_per_seed REAL"),
    ("seed_price_checks", "seeds_per_gram",
     "ALTER TABLE seed_price_checks ADD COLUMN seeds_per_gram REAL"),
    ("seed_price_checks", "cost_per_gram",
     "ALTER TABLE seed_price_checks ADD COLUMN cost_per_gram REAL"),
    ("seed_price_checks", "status",
     "ALTER TABLE seed_price_checks ADD COLUMN status VARCHAR NOT NULL DEFAULT 'in_stock'"),
    ("seed_price_checks", "expected_back_in_stock",
     "ALTER TABLE seed_price_checks ADD COLUMN expected_back_in_stock VARCHAR"),
    ("seed_price_checks", "recommended",
     "ALTER TABLE seed_price_checks ADD COLUMN recommended BOOLEAN NOT NULL DEFAULT 0"),
    ("seed_price_checks", "notes",
     "ALTER TABLE seed_price_checks ADD COLUMN notes VARCHAR"),
    ("seed_price_checks", "checked_at",
     "ALTER TABLE seed_price_checks ADD COLUMN checked_at VARCHAR NOT NULL DEFAULT ''"),
    # plant_experiments (Phase 9)
    ("plant_experiments", "id",
     "ALTER TABLE plant_experiments ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("plant_experiments", "title",
     "ALTER TABLE plant_experiments ADD COLUMN title VARCHAR NOT NULL"),
    ("plant_experiments", "experiment_type",
     "ALTER TABLE plant_experiments ADD COLUMN experiment_type VARCHAR NOT NULL"),
    ("plant_experiments", "hypothesis",
     "ALTER TABLE plant_experiments ADD COLUMN hypothesis VARCHAR"),
    ("plant_experiments", "status",
     "ALTER TABLE plant_experiments ADD COLUMN status VARCHAR NOT NULL DEFAULT 'planned'"),
    ("plant_experiments", "started_at",
     "ALTER TABLE plant_experiments ADD COLUMN started_at VARCHAR"),
    ("plant_experiments", "concluded_at",
     "ALTER TABLE plant_experiments ADD COLUMN concluded_at VARCHAR"),
    ("plant_experiments", "outcome",
     "ALTER TABLE plant_experiments ADD COLUMN outcome VARCHAR"),
    ("plant_experiments", "lessons_learned",
     "ALTER TABLE plant_experiments ADD COLUMN lessons_learned VARCHAR"),
    ("plant_experiments", "seed_start_id",
     "ALTER TABLE plant_experiments ADD COLUMN seed_start_id VARCHAR"),
    ("plant_experiments", "plant_id",
     "ALTER TABLE plant_experiments ADD COLUMN plant_id VARCHAR"),
    ("plant_experiments", "control_plant_id",
     "ALTER TABLE plant_experiments ADD COLUMN control_plant_id VARCHAR"),
    ("plant_experiments", "created_at",
     "ALTER TABLE plant_experiments ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("plant_experiments", "updated_at",
     "ALTER TABLE plant_experiments ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # plant_journal_entries (Phase 9)
    ("plant_journal_entries", "id",
     "ALTER TABLE plant_journal_entries ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("plant_journal_entries", "plant_id",
     "ALTER TABLE plant_journal_entries ADD COLUMN plant_id VARCHAR"),
    ("plant_journal_entries", "seed_start_id",
     "ALTER TABLE plant_journal_entries ADD COLUMN seed_start_id VARCHAR"),
    ("plant_journal_entries", "experiment_id",
     "ALTER TABLE plant_journal_entries ADD COLUMN experiment_id VARCHAR"),
    ("plant_journal_entries", "entry_date",
     "ALTER TABLE plant_journal_entries ADD COLUMN entry_date VARCHAR"),
    ("plant_journal_entries", "entry_type",
     "ALTER TABLE plant_journal_entries ADD COLUMN entry_type VARCHAR NOT NULL DEFAULT 'observation'"),
    ("plant_journal_entries", "title",
     "ALTER TABLE plant_journal_entries ADD COLUMN title VARCHAR NOT NULL"),
    ("plant_journal_entries", "body",
     "ALTER TABLE plant_journal_entries ADD COLUMN body VARCHAR"),
    ("plant_journal_entries", "metrics_json",
     "ALTER TABLE plant_journal_entries ADD COLUMN metrics_json VARCHAR NOT NULL DEFAULT '{}'"),
    ("plant_journal_entries", "tags_json",
     "ALTER TABLE plant_journal_entries ADD COLUMN tags_json VARCHAR NOT NULL DEFAULT '{}'"),
    ("plant_journal_entries", "photo_id",
     "ALTER TABLE plant_journal_entries ADD COLUMN photo_id VARCHAR"),
    ("plant_journal_entries", "weather_snapshot_json",
     "ALTER TABLE plant_journal_entries ADD COLUMN weather_snapshot_json VARCHAR NOT NULL DEFAULT '{}'"),
    ("plant_journal_entries", "logged_by",
     "ALTER TABLE plant_journal_entries ADD COLUMN logged_by VARCHAR"),
    ("plant_journal_entries", "created_at",
     "ALTER TABLE plant_journal_entries ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("plant_journal_entries", "updated_at",
     "ALTER TABLE plant_journal_entries ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
    # herbal_batches (Herbal Tracker)
    ("herbal_batches", "id",
     "ALTER TABLE herbal_batches ADD COLUMN id VARCHAR PRIMARY KEY"),
    ("herbal_batches", "herb_key",
     "ALTER TABLE herbal_batches ADD COLUMN herb_key VARCHAR NOT NULL DEFAULT ''"),
    ("herbal_batches", "label",
     "ALTER TABLE herbal_batches ADD COLUMN label VARCHAR NOT NULL"),
    ("herbal_batches", "method",
     "ALTER TABLE herbal_batches ADD COLUMN method VARCHAR NOT NULL"),
    ("herbal_batches", "batch_date",
     "ALTER TABLE herbal_batches ADD COLUMN batch_date VARCHAR NOT NULL DEFAULT ''"),
    ("herbal_batches", "qty_initial",
     "ALTER TABLE herbal_batches ADD COLUMN qty_initial REAL NOT NULL DEFAULT 0.0"),
    ("herbal_batches", "qty_remaining",
     "ALTER TABLE herbal_batches ADD COLUMN qty_remaining REAL NOT NULL DEFAULT 0.0"),
    ("herbal_batches", "unit",
     "ALTER TABLE herbal_batches ADD COLUMN unit VARCHAR NOT NULL"),
    ("herbal_batches", "storage_location",
     "ALTER TABLE herbal_batches ADD COLUMN storage_location VARCHAR"),
    ("herbal_batches", "use_by_date",
     "ALTER TABLE herbal_batches ADD COLUMN use_by_date VARCHAR"),
    ("herbal_batches", "notes",
     "ALTER TABLE herbal_batches ADD COLUMN notes VARCHAR"),
    ("herbal_batches", "created_at",
     "ALTER TABLE herbal_batches ADD COLUMN created_at VARCHAR NOT NULL DEFAULT ''"),
    ("herbal_batches", "updated_at",
     "ALTER TABLE herbal_batches ADD COLUMN updated_at VARCHAR NOT NULL DEFAULT ''"),
)


def _ensure_schema_upgrades() -> None:
    from sqlalchemy import inspect, text

    _table_columns: dict[str, set[str]] = {}
    _known_tables: set[str] = set()

    engine = _engine()

    def _table_exists(table_name: str) -> bool:
        if table_name not in _known_tables:
            try:
                _known_tables.add(table_name) if table_name in inspect(engine).get_table_names() else None
            except Exception:
                return False
        return table_name in _known_tables

    def _has_column(table_name: str, col_name: str) -> bool:
        key = table_name
        if key not in _table_columns:
            _table_columns[key] = {c["name"] for c in inspect(engine).get_columns(table_name)} if _table_exists(table_name) else set()
        return col_name in _table_columns[key]

    for table, column, ddl in SCHEMA_COLUMNS:
        if _table_exists(table) and not _has_column(table, column):
            with engine.connect() as conn:
                conn.execute(text(ddl))
                conn.commit()
            log.info("[Garden] migration: added %s.%s", table, column)


# --------------------------------------------------------------------------- database


def _database_url() -> str:
    return os.getenv("GARDEN_DATABASE_URL") or os.getenv("GARDEN_DB_PATH") or DEFAULT_DATABASE_URL


def _engine():
    url = _database_url()
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        kwargs = {"connect_args": {"check_same_thread": False, "timeout": 30}}
        # Ensure the database directory exists so the service starts cleanly
        # on a fresh host without any manual directory creation.
        try:
            from urllib.parse import urlparse
            path = urlparse(url).path
            # sqlite:////data/garden.db -> /data/garden.db
            if path.startswith("/"):
                parent = os.path.dirname(path)
                if parent and not os.path.isdir(parent):
                    os.makedirs(parent, exist_ok=True)
        except Exception:
            pass
    engine = create_engine(url, pool_pre_ping=True, **kwargs)
    apply_sqlite_pragmas(engine)
    return engine


_SEED: plant_seed.PlantSeed | None = None


def _seed() -> plant_seed.PlantSeed:
    global _SEED
    if _SEED is None:
        path = os.getenv("PLANT_SEED_PATH") or DEFAULT_SEED_PATH
        _SEED = plant_seed.PlantSeed(path)
    return _SEED


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        from services.config import resolve_runtime_config

        await resolve_runtime_config(max_retries=2, retry_delay=1.0, timeout=5.0)
    except Exception as exc:
        log.warning("[Garden] could not resolve runtime config from Identity: %s", exc)
    engine = _db()
    SQLModel.metadata.create_all(engine)
    added = add_missing_columns(engine, SQLModel.metadata)
    if added:
        log.info("[Garden] added missing column(s): %s", ", ".join(added))
    migrate_family_size(engine)
    _ensure_schema_upgrades()
    # The household zone, logged once with its source. Unset is not fatal here:
    # every route that needs "today" answers 503 with how to set it.
    await household_tz.startup("garden")
    # The home latitude (for which months are winter) comes with the forecast.
    if await weather_care._fetch_forecast() is None:
        log.warning("[Garden] no forecast at startup: winter slow-down waits for the weather location")
    log.info("[Garden] ready db=%s seed=%s", _database_url(), _seed().path)
    # Start the quiet morning digest loop (disabled under pytest).
    digest_task = asyncio.create_task(digest_loop(_db, _family_list))
    # Start the weather-smart care poller (disabled under pytest).
    weather_task = asyncio.create_task(weather_poller(_db, _family_list, _resolve_seed_get))
    # Phase 8: the valve failsafe (the one loop that must never be optional) and
    # the grow-light photoperiod, both disabled under pytest.
    valve_task = asyncio.create_task(hardware.valve_watchdog(_db, _family_list))
    grow_light_task = asyncio.create_task(hardware.grow_light_loop(_db))
    # The opt-in dry-soil trigger; a no-op unless a binding is set to `auto`.
    auto_valve_task = asyncio.create_task(
        hardware.auto_valve_loop(_db, _family_list, _auto_water_bookkeeping)
    )
    try:
        yield
    finally:
        digest_task.cancel()
        weather_task.cancel()
        valve_task.cancel()
        grow_light_task.cancel()
        auto_valve_task.cancel()


def migrate_family_size(engine) -> str | None:
    """Stop treating a copied roster count as the household's chosen size.

    ``garden_profile.family_size`` used to be filled on the first read with
    Identity's roster (or a fallback of 7) and then read forever, so the planner
    kept planting for the family as it was that day. Only an explicit override
    is stored now (``family_size_override``).

    A profile that was never edited (``updated_at == created_at``) can only have
    the copied number, so it is dropped. An edited profile may have had its size
    set on purpose, and nothing recorded which fields an edit touched, so that
    value is kept as an explicit override and logged: the owner can clear it on
    the planner page (or ``PUT /profile {"family_size": null}``). Runs once; the
    legacy column is 0 afterwards. Returns what it did, for the log and tests.
    """
    with Session(engine) as session:
        profile = session.get(GardenProfile, "household")
        if profile is None or not profile.family_size:
            return None
        legacy = int(profile.family_size)
        if profile.family_size_override is None and profile.updated_at != profile.created_at:
            profile.family_size_override = legacy
            outcome = "kept"
            log.warning(
                "[Garden] kept the stored family size %s as an explicit override: the profile was "
                "edited, so it may have been chosen on purpose. Clear it to follow Identity's roster.",
                legacy,
            )
        else:
            outcome = "dropped"
            log.info("[Garden] dropped the copied family size %s; the roster comes from Identity now", legacy)
        profile.family_size = 0
        session.add(profile)
        session.commit()
        return outcome


def _resolve_seed_get(key: str) -> dict | None:
    """Resolve a species key via the read-only botanical seed (for weather_care)."""
    return _seed().get(key)


app = FastAPI(title="Jarvis Garden Service", lifespan=lifespan)
app.state.engine = None


def _db():
    if app.state.engine is None:
        app.state.engine = _engine()
    return app.state.engine


def get_session() -> Iterator[Session]:
    with Session(_db()) as session:
        yield session


# --------------------------------------------------------------------------- auth


def _verify_internal_secret(header_secret: str | None) -> bool:
    return secret_matches(header_secret, INTERNAL_SECRET)


@app.middleware("http")
async def require_internal_secret_middleware(request: Request, call_next):
    """Only the gateway may call this service. /health is exempt."""
    if request.url.path.rstrip("/") in ("/health", ""):
        return await call_next(request)
    secret = request.headers.get("X-Internal-Secret")
    if not _verify_internal_secret(secret):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})
    return await call_next(request)


app.include_router(info_router)


@app.exception_handler(household_tz.HouseholdTimeZoneError)
async def _no_household_zone(_request: Request, exc: household_tz.HouseholdTimeZoneError):
    """Garden counts by the household's day; without a zone it says so, never UTC."""
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(household.HouseholdUnavailable)
async def _household_unavailable(_request: Request, exc: household.HouseholdUnavailable):
    """No family size and no Identity: say so, never plan for a made-up number."""
    return JSONResponse(status_code=503, content={"detail": str(exc)})


def _user(request: Request) -> str:
    """The acting username, forwarded by the gateway after authentication."""
    user = (request.headers.get("X-User-Id") or "").strip().lower()
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def _role(request: Request) -> str:
    return (request.headers.get("X-User-Role") or "").strip().lower()


def _is_admin(request: Request) -> bool:
    return (request.headers.get("X-Is-Admin") or "").lower() in ("1", "true", "yes")


def _family_manage(request: Request) -> bool:
    return (request.headers.get("X-Family-Manage") or "").lower() in ("1", "true", "yes")


def _require_admin_or_adult(request: Request) -> None:
    """403 unless the caller is an adult or admin (adult_child/mother/father/admin)."""
    role = _role(request)
    if role not in ADULT_ROLES and not _is_admin(request):
        raise HTTPException(
            status_code=403,
            detail="Adults and admins only: add/edit/archive locations, plants, and care rules.",
        )


PARENT_ROLES = frozenset({"mother", "father", "admin"})


def _require_parent_or_admin(request: Request) -> None:
    """403 unless the caller is a parent or admin (mother/father/admin only, never adult_child/teen/child)."""
    role = _role(request)
    if role not in PARENT_ROLES and not _is_admin(request):
        raise HTTPException(
            status_code=403,
            detail="Parents and admins only: assign plants/locations, toggle Skylight sync, manage garden assignments.",
        )


#: Set only by the gateway's Skylight chore routes (``garden_routes``), which
#: apply the chore chart's eligibility rules before linking a chore to a plant.
SKYLIGHT_LINK_HEADER = "X-Garden-Skylight-Link"


def _require_admin_for_hub_rooms(request: Request) -> None:
    """403 unless an admin: Home Hub's own area routes are admin-only.

    Garden calls the hub with the stack's internal secret, which the hub treats
    as an admin. Without this check any adult could add, rename or remove a house
    room through Garden that the hub itself would refuse them.
    """
    if not _is_admin(request):
        raise HTTPException(
            status_code=403,
            detail="Only an admin can add, rename or remove a Home Hub room. Ask an admin, "
            "or use Devices > Rooms & places as an admin.",
        )


#: Where a care log may say it came from when a caller sends it. The service's
#: own paths stamp ``homehub_valve`` and ``skylight_chore`` themselves; a caller
#: cannot claim them.
CARE_SOURCES = frozenset({"manual", "voice", "push_action", "nfc_tag"})


def _care_source(source: str | None) -> str:
    """A caller's ``source``, checked against :data:`CARE_SOURCES` (422 otherwise)."""
    value = (source or "manual").strip().lower()
    if value not in CARE_SOURCES:
        raise HTTPException(
            status_code=422,
            detail=f"source must be one of: {', '.join(sorted(CARE_SOURCES))}.",
        )
    return value


async def _on_behalf_of(request: Request, claimed: str | None) -> str:
    """Who did it: the signed-in person, or someone a parent or admin names.

    A body may say someone else did the watering or the picking (a parent
    logging for a child). Only a parent or an admin may, and only for someone
    in the household roster (Identity); everyone else is recorded as themselves.
    """
    user = _user(request)
    name = (claimed or "").strip().lower()
    if not name or name == user:
        return user
    if _role(request) not in PARENT_ROLES and not _is_admin(request):
        raise HTTPException(
            status_code=403,
            detail="Only a parent or an admin may log this for someone else.",
        )
    if name not in await household.usernames():
        raise HTTPException(status_code=422, detail=f"{name} is not in the household.")
    return name


def _is_minor_role(role: str) -> bool:
    return role in ("child", "teen")


async def _family_list() -> list[str]:
    """Every family member's username, fetched from identity via telemetry's
    common notify helper. Degrades gracefully to an empty list."""
    from services.common.notify import family
    try:
        return await family()
    except Exception as e:
        log.warning("[Garden] could not list family members: %s", e)
        return []


# --------------------------------------------------------------------------- helpers


def _next_due_at(session: Session, plant_id: str) -> str | None:
    """The soonest active care rule's due time for a plant (None when it has none)."""
    rules = session.exec(
        select(CareRule).where(CareRule.plant_id == plant_id, CareRule.paused == False)  # noqa: E712
    ).all()
    dues = [r.next_due_at for r in rules if r.next_due_at]
    return min(dues) if dues else None


async def _moisture_map(session: Session) -> dict[tuple[str, str], dict]:
    """Live moisture per bound target: ``{("plant", id): snapshot}``.

    Empty (after one cheap query) unless something is actually bound, which is
    what keeps a hardware-free garden exactly as fast as it was before Phase 8.
    """
    bindings = session.exec(
        select(HomeHubBinding).where(HomeHubBinding.moisture_entity_id.is_not(None))
    ).all()
    if not bindings or not hardware.enabled():
        return {}
    try:
        states = await hardware.state_map()
    except Exception as e:  # a hub that is away means no pill, not a broken page
        log.info("[Garden] live moisture unavailable: %s", e)
        return {}
    return {
        (binding.target_kind, binding.target_id): hardware.snapshot_from(binding, states)
        for binding in bindings
    }


def _plant_out(
    row: Plant,
    species: dict | None = None,
    session: Session | None = None,
    moistures: dict | None = None,
) -> dict:
    """A plant as the UI reads it, with a live moisture pill when one is bound.

    ``moistures`` is fetched once per request (``_moisture_map``) so a page of
    cards asks Home Hub once, and a household with no sensors does no work here.
    """
    data = row.model_dump()
    pct = None
    if moistures:
        snapshot = moistures.get(("plant", row.id))
        if snapshot is None and row.location_id:
            snapshot = moistures.get(("location", row.location_id))
        if snapshot:
            pct = snapshot.get("moisture_pct")
    data["live_moisture_pct"] = pct
    if session is not None:
        # The plant's next care, so a card can say "Due today"/"Next care: ..."
        # instead of a placeholder. Earliest rule wins: that is what is next.
        data["next_due_at"] = _next_due_at(session, row.id)
    if species:
        data["species"] = {
            "common_name": species.get("common_name"),
            "scientific_name": species.get("scientific_name"),
            "family": species.get("family"),
            "light_level": species.get("light_level"),
            "watering_method": species.get("watering_method"),
            "watering_interval_days": species.get("watering_interval_days"),
            "winter_multiplier": species.get("winter_multiplier"),
            "dryness_cue": species.get("dryness_cue"),
            "water_quality": species.get("water_quality"),
            "humidity_band": species.get("humidity_band"),
            "misting_rule": species.get("misting_rule"),
            "soil_mix": species.get("soil_mix"),
            "temp_min_f": species.get("temp_min_f"),
            "temp_max_f": species.get("temp_max_f"),
            "cold_draft_sensitive": species.get("cold_draft_sensitive"),
            "toxicity_level": species.get("toxicity_level"),
            "toxicity_notes": species.get("toxicity_notes"),
            "common_pests": species.get("common_pests"),
            "symptoms": species.get("symptoms"),
            "grooming_propagation": species.get("grooming_propagation"),
            "fertilizing": species.get("fertilizing"),
            "repot_interval_months": species.get("repot_interval_months"),
            "description": species.get("description"),
            "preservation_methods": species.get("preservation_methods"),
            "usda_acidity_class": species.get("usda_acidity_class"),
        }
    return data


def _today_iso() -> str:
    """The household's date (``clock``), never the UTC one."""
    return clock.today_iso()


def _validate_iso_date(name: str, value: str) -> None:
    """A date the pantry stores must be a real ISO ``YYYY-MM-DD`` day."""
    try:
        datetime.strptime(str(value)[:10], "%Y-%m-%d")
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=400,
            detail=f"{name} must be an ISO date (YYYY-MM-DD), got {value!r}.",
        ) from None


# --------------------------------------------------------------------------- health


@app.get("/health")
def health():
    return {"status": "ok", "service": "garden", "seed_present": _seed().present}


# --------------------------------------------------------------------------- species (read-only from botanical seed)


@app.get("/species/search")
def species_search(
    request: Request,
    q: str = Query("", description="Free-text search over names/descriptions"),
    category: str | None = Query(None, description="houseplant | herb | vegetable | fruit | flower"),
    usda_zone: int | None = Query(None, description="USDA hardiness zone filter"),
    limit: int = Query(20, ge=1, le=100),
):
    """Search the botanical seed and custom_species. Falls back gracefully when the seed is absent."""
    _user(request)
    seed = _seed()
    results: list[dict] = []
    if q:
        results = seed.search(q or "", limit, category=category, usda_zone=usda_zone) if seed.present else []
    # When there's no query but a category/zone filter, list by category instead.
    if not q and (category or usda_zone is not None):
        results = seed.list_by_category(category or "houseplant", limit=limit, usda_zone=usda_zone) if seed.present else []
    # Merge in custom_species matches (Phase 3: unified resolution).
    custom_results: list[dict] = []
    try:
        with Session(_db()) as session:
            custom_rows = session.exec(select(CustomSpecies).limit(limit)).all()
            for row in custom_rows:
                sp = {
                    "key": row.key,
                    "category": row.category,
                    "common_name": row.common_name,
                    "scientific_name": row.scientific_name,
                    "family": row.family,
                    "description": row.description,
                    "watering_method": row.watering_method,
                    "dryness_cue": row.dryness_cue,
                    "water_quality": row.water_quality,
                    "light_level": row.light_level,
                    "toxicity_level": row.toxicity_level,
                    "frost_tolerance": row.frost_tolerance,
                    "source": row.source,
                    "custom": True,
                }
                # Apply the same filters as seed results.
                if category and sp["category"] != category:
                    continue
                if q and q.lower() not in (sp["common_name"] or "").lower() and q.lower() not in (sp["scientific_name"] or "").lower():
                    continue
                custom_results.append(sp)
    except Exception as e:
        log.info("[Garden] custom_species not ready: %s", e)
    results.extend(custom_results)
    return {
        "query": q,
        "category": category,
        "usda_zone": usda_zone,
        "count": len(results),
        "results": results,
        "seed_present": seed.present,
    }


@app.get("/species/{key}")
def species_get(key: str = PathParam(..., description="Botanical seed key or custom species key")):
    """Get one species, resolving across custom_species and the botanical seed."""
    _require_auth = None  # species read is open to anyone who passed the internal secret
    with Session(_db()) as session:
        species = resolve_species(session, key)
    if species is None:
        raise HTTPException(status_code=404, detail=f"Species {key!r} not found")
    return {"key": key, "present": True, "species": species}


@app.get("/species")
def species_list(
    request: Request,
    category: str | None = Query(None),
    usda_zone: int | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    """List species in a category (or all when no category given), including custom_species."""
    _user(request)
    seed = _seed()
    results: list[dict] = []
    if category:
        results = seed.list_by_category(category, limit=limit, usda_zone=usda_zone) if seed.present else []
    else:
        for cat in ("houseplant", "herb", "vegetable", "fruit", "flower"):
            results.extend(seed.list_by_category(cat, limit=limit, usda_zone=usda_zone) if seed.present else [])
    # Merge in custom_species (Phase 3: unified resolution).
    try:
        with Session(_db()) as session:
            custom_rows = session.exec(select(CustomSpecies).limit(limit)).all()
            for row in custom_rows:
                sp = {
                    "key": row.key,
                    "category": row.category,
                    "common_name": row.common_name,
                    "scientific_name": row.scientific_name,
                    "family": row.family,
                    "description": row.description,
                    "watering_method": row.watering_method,
                    "dryness_cue": row.dryness_cue,
                    "water_quality": row.water_quality,
                    "light_level": row.light_level,
                    "toxicity_level": row.toxicity_level,
                    "frost_tolerance": row.frost_tolerance,
                    "source": row.source,
                    "custom": True,
                }
                if category and sp["category"] != category:
                    continue
                results.append(sp)
    except Exception as e:
        log.info("[Garden] custom_species not ready: %s", e)
    return {
        "category": category,
        "usda_zone": usda_zone,
        "count": len(results),
        "results": results,
        "seed_present": seed.present,
    }


# --------------------------------------------------------------------------- species lookup (3-tier unknown/rare species, Phase 3)


@app.post("/species/lookup", status_code=201)
async def species_lookup(
    request: Request,
    session: Session = Depends(get_session),
):
    """Look up an unknown/rare species (3-tier: seed -> Wikipedia + LLM draft -> custom_species).

    Accepts ``{"name": "...", "category": "..."}``.  Returns a draft for user
    review; never auto-saves unreviewed AI drafts.  Adults and admins only.
    """
    _require_admin_or_adult(request)
    body = await request.json()

    _require_admin_or_adult(request)
    return await handle_species_lookup(
        session, body, _user(request), _is_admin(request),
        is_adult=_role(request) in ADULT_ROLES or _is_admin(request),
    )


@app.post("/species/custom", status_code=201)
async def species_custom(
    request: Request,
    session: Session = Depends(get_session),
):
    """Save a user-reviewed custom species permanently (adults and admins only)."""
    _require_admin_or_adult(request)
    body = await request.json()
    from services.garden.species_lookup import CustomSpeciesIn

    try:
        validated = CustomSpeciesIn.model_validate(body)
    except ValueError as exc:  # pydantic's ValidationError is a ValueError
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return await handle_species_custom(
        session, validated, _user(request), _is_admin(request),
        is_adult=_role(request) in ADULT_ROLES or _is_admin(request),
    )


@app.delete("/species/custom/{key}")
async def species_custom_delete(
    key: str = PathParam(..., description="Custom species key"),
    request: Request = None,
    session: Session = Depends(get_session),
):
    """Delete a custom species (adults and admins only)."""
    _require_admin_or_adult(request)

    return await handle_species_custom_delete(
        session, key, _user(request), _is_admin(request),
        is_adult=_role(request) in ADULT_ROLES or _is_admin(request),
    )


# --------------------------------------------------------------------------- internal weather webhook (Phase 3)


@app.post("/hooks/weather")
async def hooks_weather(request: Request):
    """Internal webhook for weather:events (X-Internal-Secret authenticated).

    Evaluates rain-skip + frost/heat/wind alerts and sends urgent garden
    notices via Telemetry when household plants are at risk.
    """
    secret = request.headers.get("X-Internal-Secret")
    if not _verify_internal_secret(secret):
        return JSONResponse(status_code=403, content={"detail": "Forbidden"})
    return await handle_weather_webhook(_db, _family_list, _resolve_seed_get)


@app.post("/internal/weather/pause")
async def internal_weather_pause(request: Request, session: Session = Depends(get_session)):
    """Pause care schedules for a weather rule (X-Internal-Secret authenticated).

    The scheduler resumes on its own once the snooze window ends.
    """
    if not _verify_internal_secret(request.headers.get("X-Internal-Secret")):
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=422, detail="The body is not valid JSON.") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be a JSON object.")
    reason = str(body.get("reason") or "weather rule").strip()[:200]
    origin = str(body.get("origin") or request.headers.get("X-Jarvis-Origin") or "weather rule").strip()
    raw_actions = body.get("actions")
    if raw_actions is None:
        actions = ["water"]
    elif isinstance(raw_actions, str):
        actions = [raw_actions]
    elif isinstance(raw_actions, list):
        actions = [str(item) for item in raw_actions if str(item).strip()]
    else:
        raise HTTPException(status_code=422, detail="actions must be a list of care actions.")
    raw_plants = body.get("plant_ids")
    plant_ids = [str(item) for item in raw_plants] if isinstance(raw_plants, list) else None
    try:
        hours = float(body.get("hours") or 24)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="hours must be a number.") from None
    return await pause_watering(
        session,
        hours=hours,
        reason=reason,
        performed_by=origin or "weather rule",
        actions=actions,
        plant_ids=plant_ids,
    )


# --------------------------------------------------------------------------- Skylight chore completion


def _advance_care_rule(
    session: Session, plant: Plant, action: str, *, since: datetime | None = None
) -> CareRule | None:
    """Push a plant's next due date forward as if that care had just been logged.

    ``since`` is when the care happened (default now): an undone Skylight tick
    reschedules from the watering before it.

    The same arithmetic every care path uses (``compute_interval`` with the
    plant's pot/window/soil, the rule's winter multiplier and the calibration
    factor), so a chore ticked off in Skylight schedules exactly what ticking it
    off in Garden would.
    """
    rule = session.exec(
        select(CareRule).where(CareRule.plant_id == plant.id, CareRule.action == action)
    ).first()
    if rule is None:
        return None
    result = compute_interval(
        base_interval_days=rule.interval_days or 7.0,
        winter_multiplier=rule.winter_multiplier or 1.0,
        pot_material=plant.pot_material,
        pot_size_in=plant.pot_size_in,
        soil_mix=plant.soil_mix,
        window_direction=plant.window_direction,
        distance_from_window=plant.distance_from_window,
        season_winter=_is_winter(),
        calibration_factor=rule.calibration_factor or 1.0,
        action=action,
    )
    rule.next_due_at = ((since or datetime.now(UTC)) + timedelta(days=result.next_due_offset_days)).isoformat()
    rule.updated_at = utcnow()
    rule.snoozed_until = None  # care happened; any snooze is spent
    session.add(rule)
    return rule


@app.post("/hooks/skylight-chore-completed")
async def hooks_skylight_chore_completed(request: Request, session: Session = Depends(get_session)):
    """Internal: a linked Skylight chore was ticked off -- log the watering here.

    Execution calls this whenever it completes a chore in Skylight
    (``complete_skylight_chore``, the one path every tick-off takes: the app,
    Jarvis, the chores handler), so the garden's schedule follows the chore
    chart. It never mirrors back to Skylight: the chore is already done, and a
    loop is how two systems keep re-completing each other (a completion that
    Garden itself mirrored is not reported back, see ``origin=garden``).

    Skylight has no push of its own: a chore ticked on the Skylight display or
    in Skylight's app reaches Garden only when it next goes through Execution.

    ``chore_id`` may be a dated instance (``52409380-2026-11-20``) or the series
    id; the plant stores the series id, so both are matched. Idempotent per
    plant per household day -- phones retry, and the same completion can be
    reported twice.
    """
    matches, performed_by = await _chore_hook_plants(request, session)
    if not matches:
        return {"ok": True, "matched": 0, "logged": 0, "skipped_duplicate": 0}

    day_start, day_end = clock.day_bounds_utc()
    logged = skipped = 0
    for plant in matches:
        already = session.exec(
            select(CareLog).where(
                CareLog.plant_id == plant.id,
                CareLog.source == "skylight_chore",
                CareLog.created_at >= day_start,
                CareLog.created_at < day_end,
            )
        ).first()
        if already is not None:
            skipped += 1
            continue
        session.add(
            CareLog(
                plant_id=plant.id,
                action="water",
                performed_by=performed_by,
                source="skylight_chore",
                notes="Completed via Skylight chore",
            )
        )
        _advance_care_rule(session, plant, "water")
        plant.updated_at = utcnow()
        session.add(plant)
        logged += 1
    session.commit()
    return {"ok": True, "matched": len(matches), "logged": logged, "skipped_duplicate": skipped}


async def _chore_hook_plants(request: Request, session: Session) -> tuple[list[Plant], str | None]:
    """The plants a Skylight chore hook names, and who did it (internal secret only)."""
    if not _verify_internal_secret(request.headers.get("X-Internal-Secret")):
        raise HTTPException(status_code=403, detail="Forbidden")
    try:
        body = await request.json()
    except ValueError:
        raise HTTPException(status_code=422, detail="The body is not valid JSON.") from None
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="The body must be a JSON object.")
    chore_id = str(body.get("chore_id") or "").strip()
    if not chore_id:
        raise HTTPException(status_code=422, detail="chore_id is required")
    base_id = chore_id.split("-")[0]
    linked = session.exec(
        select(Plant).where(Plant.skylight_sync_enabled == True)  # noqa: E712
    ).all()
    matches = [plant for plant in linked if plant.skylight_chore_id in (chore_id, base_id)]
    return matches, (str(body.get("performed_by") or "").strip().lower() or None)


@app.post("/hooks/skylight-chore-uncompleted")
async def hooks_skylight_chore_uncompleted(request: Request, session: Session = Depends(get_session)):
    """Internal: a linked chore was un-ticked -- undo the watering it logged today.

    Removes today's ``skylight_chore`` watering for each linked plant and
    reschedules from the watering before it (or from now when there is none),
    so a mistaken tick in Skylight does not leave a plant marked watered.
    """
    matches, _who = await _chore_hook_plants(request, session)
    day_start, day_end = clock.day_bounds_utc()
    undone = 0
    for plant in matches:
        rows = session.exec(
            select(CareLog).where(
                CareLog.plant_id == plant.id,
                CareLog.source == "skylight_chore",
                CareLog.created_at >= day_start,
                CareLog.created_at < day_end,
            )
        ).all()
        if not rows:
            continue
        for row in rows:
            session.delete(row)
        session.flush()
        previous = session.exec(
            select(CareLog)
            .where(CareLog.plant_id == plant.id, CareLog.action == "water")
            .order_by(CareLog.created_at.desc())
        ).first()
        since = datetime.fromisoformat(previous.created_at) if previous else datetime.now(UTC)
        if since.tzinfo is None:
            since = since.replace(tzinfo=UTC)
        _advance_care_rule(session, plant, "water", since=since)
        plant.updated_at = utcnow()
        session.add(plant)
        undone += 1
    session.commit()
    return {"ok": True, "matched": len(matches), "undone": undone}


# --------------------------------------------------------------------------- profile


def _family_override(session: Session) -> int | None:
    """The family size a person set on the profile, if any."""
    profile = session.get(GardenProfile, "household")
    return profile.family_size_override if profile else None


async def _profile_out(profile: GardenProfile | None) -> dict:
    """The profile as the UI reads it, with the family size resolved now.

    The size is the explicit override when a person set one, otherwise Identity's
    roster read at this moment; ``None`` with ``family_size_source="unavailable"``
    when Identity cannot be asked (the rest of the profile still answers).
    """
    data = GardenProfileOut.model_validate(profile or GardenProfile()).model_dump()
    override = profile.family_size_override if profile else None
    data["family_size_override"] = override
    if override:
        data.update(family_size=override, family_size_source="override")
        return data
    members = await household.size()
    data.update(family_size=members, family_size_source="identity" if members else "unavailable")
    if members is None:
        data["family_size_detail"] = household.UNAVAILABLE_DETAIL
    return data


@app.get("/profile")
async def get_profile(request: Request, session: Session = Depends(get_session)):
    """The household's garden profile. Reading it never stores anything."""
    _user(request)
    return await _profile_out(session.get(GardenProfile, "household"))


@app.put("/profile")
async def put_profile(
    body: GardenProfileIn, request: Request, session: Session = Depends(get_session)
):
    _require_admin_or_adult(request)
    profile = session.get(GardenProfile, "household")
    if profile is None:
        profile = GardenProfile(user_id="household")
        session.add(profile)
    changes = body.model_dump(exclude_unset=True)
    if "family_size" in changes:
        # A size typed on purpose is an override; null hands it back to Identity.
        profile.family_size_override = changes.pop("family_size")
    for key, value in changes.items():
        setattr(profile, key, value)
    profile.updated_at = utcnow()
    session.commit()
    session.refresh(profile)
    return await _profile_out(profile)


# --------------------------------------------------------------------------- locations
#
# Indoor rooms are Home Hub's areas (``services/garden/hub_rooms.py``): the hub's
# area registry is the house's only list of rooms, so a room added from the
# Garden page is added there and the Garden keeps no rooms of its own. What the
# Garden does own are the outdoor places the hub knows nothing about -- raised
# beds, herb stations, greenhouses.


async def _place(session: Session, loc_id: str | None):
    """A location id as a place: Garden's own row, else a Home Hub room.

    Plants store whichever id they were given. A room is a hub area, so a plant
    in the living room holds the area id and has no local row; the care paths
    still need its name and to know that rain does not reach it.
    """
    if not loc_id:
        return None
    row = session.get(Location, loc_id)
    if row is not None:
        return row
    area = await rooms_hub.room(loc_id)
    return rooms_hub.as_place(area) if area else None


def _room_names(areas: list[dict] | None) -> dict[str, str]:
    """``area_id -> name`` for the places a plant's ``location_id`` may hold."""
    return {str(a["area_id"]): str(a["name"]) for a in areas or []}


async def _adopt_garden_rooms(session: Session, areas: list[dict]) -> list[dict]:
    """Move rooms the Garden made before the hub owned them into the hub.

    Such a row is only a name. Each is matched to a hub area by name (or the
    area is made), its plants are repointed at the area id, and the row is
    dropped -- so the house is left with one list of rooms, not two. With no
    leftover rows this costs one query; a hub that refuses leaves the row for
    the next read rather than losing it.
    """
    legacy = [r for r in session.exec(select(Location)).all() if r.kind == "indoor_room"]
    if not legacy:
        return areas
    by_name = {str(a["name"]).strip().lower(): a for a in areas}
    for row in legacy:
        area = by_name.get(row.name.strip().lower())
        if area is None:
            area = await rooms_hub.create_room(row.name)
            if area is None:
                continue
            by_name[str(area["name"]).strip().lower()] = area
            areas = [*areas, area]
        for plant in session.exec(select(Plant).where(Plant.location_id == row.id)).all():
            plant.location_id = str(area["area_id"])
            plant.updated_at = utcnow()
            session.add(plant)
        session.delete(row)
        session.commit()
        log.info("[rooms] moved garden room %r into Home Hub as %s", row.name, area["area_id"])
    return areas


@app.get("/locations")
async def list_locations(request: Request, session: Session = Depends(get_session)):
    """Every place a plant can sit: Home Hub's rooms, then the Garden's beds."""
    _user(request)
    areas = await rooms_hub.list_rooms()
    if areas is not None:
        areas = await _adopt_garden_rooms(session, areas)
        rooms = [rooms_hub.room_view(a) for a in areas]
        own_rows = session.exec(
            select(Location).where(Location.kind != "indoor_room").order_by(Location.name)
        ).all()
    else:
        # No hub configured, or it is away: the garden's own rows still answer,
        # so the page works and every plant keeps the room name it was given.
        rooms = []
        own_rows = session.exec(select(Location).order_by(Location.name)).all()
    places = rooms + [LocationOut.model_validate(r).model_dump() for r in own_rows]
    return sorted(places, key=lambda place: place["name"].lower())


@app.post("/locations", status_code=201)
async def create_location(
    body: LocationIn, request: Request, session: Session = Depends(get_session)
):
    """Add a place. An indoor room is added to Home Hub, where rooms live."""
    _require_admin_or_adult(request)
    if body.kind == "indoor_room" and rooms_hub.enabled():
        _require_admin_for_hub_rooms(request)
        area = await rooms_hub.create_room(body.name)
        if area is None:
            raise HTTPException(
                status_code=502,
                detail="Home Hub did not add the room. Try again from Devices > Rooms & places.",
            )
        return rooms_hub.room_view(area)
    row = Location(**body.model_dump(exclude_unset=True))
    session.add(row)
    session.commit()
    session.refresh(row)
    return LocationOut.model_validate(row).model_dump()


@app.patch("/locations/{loc_id}")
async def patch_location(
    loc_id: str,
    body: LocationIn,
    request: Request,
    session: Session = Depends(get_session),
):
    area = await rooms_hub.room(loc_id)
    if area is not None:
        # A room lives in Home Hub; a rename goes there, and Garden's own
        # columns (assignments, Skylight) mean nothing to the hub.
        _require_admin_for_hub_rooms(request)
        fields_set = body.model_fields_set
        if "assigned_to" in fields_set or "skylight_sync_enabled" in fields_set:
            raise HTTPException(
                status_code=400,
                detail="Home Hub rooms carry no Garden assignment; assign the plants instead.",
            )
        if "name" not in fields_set or body.name == area["name"]:
            return rooms_hub.room_view(area)
        updated = await rooms_hub.update_room(loc_id, {"name": body.name})
        if updated is None:
            raise HTTPException(status_code=502, detail="Home Hub did not rename the room.")
        return rooms_hub.room_view(updated)
    row = session.get(Location, loc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Location not found")
    # Assignment / Skylight sync changes are parent+ only.
    if "assigned_to" in body.model_fields_set or "skylight_sync_enabled" in body.model_fields_set:
        _require_parent_or_admin(request)
    else:
        _require_admin_or_adult(request)
    fields = body.model_dump(exclude_unset=True)
    if "name" in fields and not (fields["name"] or "").strip():
        raise HTTPException(status_code=422, detail="A place needs a name.")
    for key, value in fields.items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    return LocationOut.model_validate(row).model_dump()


async def _cleanup_deleted_target(
    session: Session, *, target_kind: str, target_id: str
) -> None:
    """Stop a deleted target's hardware, then remove what pointed at it.

    Without this a deleted bed could keep an auto-valve or a grow light running
    (the binding outlived its plant) and its rows would linger as orphans.
    """
    from sqlmodel import delete as _delete

    bindings = session.exec(
        select(HomeHubBinding).where(
            HomeHubBinding.target_kind == target_kind,
            HomeHubBinding.target_id == target_id,
        )
    ).all()
    for binding in bindings:
        if hardware.active_run(binding):
            try:
                await hardware.stop_valve(session, binding)
            except hardware.HardwareBlocked as exc:
                # The valve will not confirm. Keep going: the failsafe watchdog
                # is already shouting about it, and the rows must not survive.
                log.warning("[Garden] could not close %s before deleting: %s", binding.valve_entity_id, exc.reason)
        session.exec(_delete(ValveRun).where(ValveRun.binding_id == binding.id))
        session.delete(binding)


@app.delete("/locations/{loc_id}", status_code=204)
async def delete_location(
    loc_id: str, request: Request, session: Session = Depends(get_session)
):
    _require_admin_or_adult(request)
    area = await rooms_hub.room(loc_id)
    if area is not None:
        _require_admin_for_hub_rooms(request)
        plants = session.exec(select(Plant).where(Plant.location_id == loc_id)).all()
        if plants:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot delete room: {len(plants)} plant(s) still in it. Move or archive them first.",
            )
        if not await rooms_hub.delete_room(loc_id):
            raise HTTPException(status_code=502, detail="Home Hub did not remove the room.")
        return JSONResponse(status_code=204, content=None)
    row = session.get(Location, loc_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Location not found")
    # Refuse to delete a location that still has plants.
    plants = session.exec(select(Plant).where(Plant.location_id == loc_id)).all()
    if plants:
        raise HTTPException(
            status_code=409,
            detail=f"Cannot delete location: {len(plants)} plant(s) still assigned. Move or archive them first.",
        )
    await _cleanup_deleted_target(session, target_kind="location", target_id=loc_id)
    for log_row in session.exec(select(CareLog).where(CareLog.location_id == loc_id)).all():
        session.delete(log_row)
    session.delete(row)
    session.commit()
    return JSONResponse(status_code=204, content=None)


# --------------------------------------------------------------------------- location assignment (parent+ only)


class LocationAssignmentIn(SQLModel):
    assigned_to: str | None = None
    skylight_sync_enabled: bool | None = None


@app.patch("/locations/{loc_id}/assign")
async def assign_location(
    loc_id: str,
    body: LocationAssignmentIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Assign a location to a family member (parent+ only).

    Uses ``model_fields_set`` so ``{"assigned_to": null}`` actually unassigns
    (distinguishes an explicit null from an omitted field).
    """
    _require_parent_or_admin(request)
    row = session.get(Location, loc_id)
    if row is None:
        if await rooms_hub.room(loc_id) is not None:
            raise HTTPException(
                status_code=400,
                detail="Home Hub rooms carry no Garden assignment; assign the plants instead.",
            )
        raise HTTPException(status_code=404, detail="Location not found")
    fields_set = body.model_fields_set
    if "assigned_to" in fields_set:
        row.assigned_to = body.assigned_to  # None = unassign
    if "skylight_sync_enabled" in fields_set:
        row.skylight_sync_enabled = body.skylight_sync_enabled
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    return LocationOut.model_validate(row).model_dump()


# --------------------------------------------------------------------------- plant assignment (parent+ only)


class PlantAssignmentIn(SQLModel):
    assigned_to: str | None = None
    skylight_sync_enabled: bool | None = None
    skylight_chore_id: str | None = None
    skylight_assignee: str | None = None


#: Which fields the plant's own caregiver (a non-parent `adult_child`) may set.
SKYLIGHT_ASSIGNMENT_FIELDS = frozenset({"skylight_sync_enabled", "skylight_chore_id", "skylight_assignee"})


@app.patch("/plants/{plant_id}/assign")
def assign_plant(
    plant_id: str,
    body: PlantAssignmentIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Assign a plant to a family member, or link/unlink its Skylight chore.

    Uses ``model_fields_set`` so ``{"assigned_to": null}`` actually unassigns.

    Who may do what: changing ``assigned_to`` is parents/admins only. Linking or
    clearing the Skylight chore is also allowed for an ``adult_child`` who is
    *currently assigned this plant* -- they look after it, so they may put its
    watering on the family's chore chart. They still cannot hand the plant (or
    the chore) to someone else; the gateway decides who a chore may go to.
    """
    row = session.get(Plant, plant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    fields_set = body.model_fields_set
    if not fields_set:
        return _plant_out(row, resolve_species(session, row.species_ref), session)

    if "assigned_to" in fields_set:
        _require_parent_or_admin(request)
    if fields_set - {"assigned_to"} - SKYLIGHT_ASSIGNMENT_FIELDS:
        _require_admin_or_adult(request)
    if fields_set & SKYLIGHT_ASSIGNMENT_FIELDS and request.headers.get(SKYLIGHT_LINK_HEADER) != "chore-link":
        # The chore link has rules (who a chore may go to, that the person is on
        # the chart, that the chore exists) which only the gateway's Skylight
        # chore routes apply. Anything else setting these fields bypassed them.
        raise HTTPException(
            status_code=403,
            detail="A Skylight chore is linked through the plant's Skylight chore option, not set directly.",
        )
    if fields_set & SKYLIGHT_ASSIGNMENT_FIELDS and "assigned_to" not in fields_set:
        # Skylight linkage: a parent/admin, or the adult_child this plant is
        # assigned to (narrower than "any adult" on purpose).
        role = _role(request)
        is_assignee = role == "adult_child" and row.assigned_to == _user(request)
        if not (_is_admin(request) or role in PARENT_ROLES or is_assignee):
            raise HTTPException(
                status_code=403,
                detail="Parents, admins, or the adult this plant is assigned to may link its Skylight chore.",
            )

    if "assigned_to" in fields_set:
        row.assigned_to = body.assigned_to  # None = unassign
    if "skylight_sync_enabled" in fields_set:
        row.skylight_sync_enabled = bool(body.skylight_sync_enabled)
    if "skylight_chore_id" in fields_set:
        row.skylight_chore_id = body.skylight_chore_id  # None = clear
    if "skylight_assignee" in fields_set:
        row.skylight_assignee = body.skylight_assignee  # None = clear
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    species = resolve_species(session, row.species_ref)
    return _plant_out(row, species, session)


# --------------------------------------------------------------------------- plants


@app.get("/plants/resolve")
def resolve_plant_target(
    request: Request,
    q: str = Query(..., description="A personal name, species or room, as spoken or typed"),
    whole: bool = Query(False, description="Match only names the whole phrase makes up (voice)"),
    session: Session = Depends(get_session),
):
    """Match a spoken name to a plant, its species, or a room (Tier 1 & 2 helpers).

    Personal name beats species, species beats room, and a tie is reported as
    ``ambiguous`` with every candidate: the caller must ask, never guess.
    """
    _user(request)
    needle = _normalize_target(q)
    if not needle:
        raise HTTPException(status_code=400, detail="Name a plant, a species or a room.")

    rows = session.exec(select(Plant).where(Plant.status == "active")).all()
    loc_rows = session.exec(select(Location)).all()
    loc_names = {loc.id: loc.name for loc in loc_rows}

    def species_of(row: Plant) -> dict | None:
        return resolve_species(session, row.species_ref)

    best: dict[str, tuple[int, dict]] = {}
    for row in rows:
        species = species_of(row)
        ranks = [
            _match_rank(needle, row.nickname, whole=whole),
            _match_rank(needle, (species or {}).get("common_name"), whole=whole),
            _match_rank(needle, (species or {}).get("scientific_name"), whole=whole),
            _match_rank(needle, row.species_ref.replace("_", " "), whole=whole),
        ]
        found = [r for r in ranks if r is not None]
        if found:
            best[row.id] = (min(found), _plant_summary(row, species, loc_names.get(row.location_id or "")))

    if best:
        top = min(rank for rank, _ in best.values())
        plants = [summary for rank, summary in best.values() if rank == top]
        plants.sort(key=lambda p: (p["nickname"] or p["common_name"] or "").lower())
        return {
            "query": q,
            "match_type": "plant" if len(plants) == 1 else "ambiguous",
            "plants": plants,
            "location": None,
        }

    room_hits = sorted(
        (
            (rank, loc_names[loc.id], loc)
            for loc in loc_rows
            if (rank := _match_rank(needle, loc.name, whole=whole)) is not None
        ),
        key=lambda hit: (hit[0], hit[1]),
    )
    if room_hits:
        top_rank = room_hits[0][0]
        tied = [hit for hit in room_hits if hit[0] == top_rank]
        if len(tied) > 1:
            return {
                "query": q,
                "match_type": "ambiguous",
                "plants": [],
                "locations": [{"location_id": hit[2].id, "name": hit[1]} for hit in tied],
                "location": None,
            }
        _, name, loc = tied[0]
        return {
            "query": q,
            "match_type": "location",
            "plants": [],
            "location": {"location_id": loc.id, "name": name, "kind": loc.kind},
        }

    return {"query": q, "match_type": "none", "plants": [], "location": None}


@app.get("/plants/{plant_id}")
async def get_plant(plant_id: str, request: Request, session: Session = Depends(get_session)):
    """One plant, with its species cues, next care date and live moisture."""
    _user(request)
    row = session.get(Plant, plant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    moistures = await _moisture_map(session)
    return _plant_out(row, resolve_species(session, row.species_ref), session, moistures)


@app.get("/plants")
async def list_plants(request: Request, session: Session = Depends(get_session)):
    _user(request)
    rows = session.exec(select(Plant).where(Plant.status == "active").order_by(Plant.updated_at.desc())).all()
    moistures = await _moisture_map(session)
    out = []
    for row in rows:
        species = resolve_species(session, row.species_ref)
        out.append(_plant_out(row, species, session, moistures))
    return out


@app.post("/plants", status_code=201)
async def create_plant(
    body: PlantIn, request: Request, session: Session = Depends(get_session)
):
    """Add a plant, optionally assigning it to a household member.

    A parent/admin may hand the new plant to anyone (adding a plant *for* another
    adult is the point of the picker). Any other adult may only take it
    themselves -- the same rule as re-assigning an existing plant, so creating
    one cannot be used to get around it.
    """
    _require_admin_or_adult(request)
    if body.assigned_to:
        role = _role(request)
        if not (_is_admin(request) or role in PARENT_ROLES):
            me = _user(request)
            if body.assigned_to.strip().lower() != me:
                raise HTTPException(
                    status_code=403,
                    detail="Only parents and admins may assign a new plant to someone else.",
                )
            body.assigned_to = me
    seed = _seed()
    species = seed.get(body.species_ref) if seed.present else None
    if species is None:
        # Graceful degradation when the seed is absent: still allow creating
        # a plant with just a species_ref (care cues will be unavailable).
        species = {}

    # Auto-enable rain_skip_enabled for outdoor uncovered plants so rain-skip
    # applies to them (Phase 3).  Indoor rooms, greenhouses, and covered pots
    # never rain-skip.
    location = None
    if body.location_id:
        location = await _place(session, body.location_id)
    if location and _is_outdoor_uncovered_location(location):
        pass

    row = Plant(**body.model_dump(exclude_unset=True))
    session.add(row)
    session.commit()
    session.refresh(row)

    # Auto-seed species-appropriate care rules (no rules if seed absent).
    for rule in auto_seed_care_rules(species):
        # Outdoor uncovered watering rules get rain_skip_enabled = True.
        if location and _is_outdoor_uncovered_location(location) and rule["action"] == "water":
            rule["rain_skip_enabled"] = True
        session.add(
            CareRule(
                plant_id=row.id,
                action=rule["action"],
                interval_days=rule["interval_days"],
                winter_multiplier=rule["winter_multiplier"],
                rain_skip_enabled=rule["rain_skip_enabled"],
                next_due_at=_compute_next_due(rule, species, row),
            )
        )
    session.commit()

    species_full = resolve_species(session, row.species_ref)
    return _plant_out(row, species_full, session)


_warned_no_latitude = False


def _is_winter() -> bool:
    """Winter at home: the hemisphere comes from the household's location.

    The latitude is the weather location's (``weather_care.home_latitude``).
    Before it is known no seasonal slow-down is applied, and that is logged
    once with what to set, rather than assuming the northern hemisphere.
    """
    global _warned_no_latitude
    winter = clock.is_winter(weather_care.home_latitude())
    if winter is None:
        if not _warned_no_latitude:
            log.warning(
                "[Garden] the home latitude is not known yet (no weather location), so no winter "
                "slow-down is applied to care intervals. Set the weather location to fix this."
            )
            _warned_no_latitude = True
        return False
    return winter


def _compute_next_due(rule: dict, species: dict, plant: Plant | None = None) -> str | None:
    """First due date for a care rule using compute_interval().

    Uses the plant's pot_material, pot_size_in, soil_mix, window_direction,
    distance_from_window, calibration_factor, and actual winter check
    (Nov-Feb in northern hemisphere, not multiplying by winter_multiplier
    year-round).
    """
    interval = rule.get("interval_days")
    if interval is None:
        return None
    winter_mult = rule.get("winter_multiplier") or 1.0
    season_winter = _is_winter()

    cal = plant.calibration_factor if plant else 1.0
    result = compute_interval(
        base_interval_days=interval,
        winter_multiplier=winter_mult,
        pot_material=plant.pot_material if plant else None,
        pot_size_in=plant.pot_size_in if plant else None,
        soil_mix=plant.soil_mix if plant else None,
        window_direction=plant.window_direction if plant else None,
        distance_from_window=plant.distance_from_window if plant else None,
        season_winter=season_winter,
        calibration_factor=cal,
        action=str(rule.get("action") or "water"),
    )
    due = datetime.now(UTC) + timedelta(days=result.next_due_offset_days)
    return due.isoformat()


@app.patch("/plants/{plant_id}")
def patch_plant(
    plant_id: str,
    body: PlantIn,
    request: Request,
    session: Session = Depends(get_session),
):
    row = session.get(Plant, plant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    # Assignment / Skylight sync changes are parent+ only.
    if "assigned_to" in body.model_fields_set or "skylight_sync_enabled" in body.model_fields_set:
        _require_parent_or_admin(request)
    else:
        _require_admin_or_adult(request)
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    species = resolve_species(session, row.species_ref)
    return _plant_out(row, species, session)


@app.delete("/plants/{plant_id}", status_code=204)
async def delete_plant(
    plant_id: str, request: Request, session: Session = Depends(get_session)
):
    _require_admin_or_adult(request)
    row = session.get(Plant, plant_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    await _cleanup_deleted_target(session, target_kind="plant", target_id=plant_id)
    for photo in session.exec(select(PlantPhoto).where(PlantPhoto.plant_id == plant_id)).all():
        if photo.thumb_path:
            with suppress(OSError):
                (_thumbs_dir() / photo.thumb_path).unlink()
        session.delete(photo)
    for model in (CareRule, CareLog, HarvestLog, PlanCell):
        for child in session.exec(select(model).where(model.plant_id == plant_id)).all():
            session.delete(child)
    session.delete(row)
    session.commit()
    return JSONResponse(status_code=204, content=None)


# --------------------------------------------------------------------------- today


@app.get("/today")
async def today(
    request: Request,
    assigned_to: str | None = Query(None, description="Filter to plants assigned to this member"),
    mine: bool = Query(False, description="Filter to plants assigned to the calling user (or unassigned)"),
    session: Session = Depends(get_session),
):
    """Due and overdue care tasks grouped by room/category, with species cues,
    plus a weather summary (rain-skip, frost/heat/wind alerts) when relevant."""
    user = _user(request)
    seed = _seed()
    now = datetime.now(UTC)

    # Build filter: assigned_to explicit member takes priority over mine.
    effective_assigned_to: str | None = None
    if assigned_to is not None:
        effective_assigned_to = assigned_to
    elif mine:
        effective_assigned_to = "__MINE__"  # sentinel: assigned to user OR unassigned

    rules = session.exec(
        select(CareRule).where(CareRule.paused == False)  # noqa: E712
    ).all()

    # Phase 8: a live soil reading may move a plant in or out of today's list.
    # Fetched once (and only when something is bound) so the loop stays cheap.
    moisture_bindings = session.exec(
        select(HomeHubBinding).where(HomeHubBinding.moisture_override_enabled == True)  # noqa: E712
    ).all()
    moisture_states = await hardware.state_map() if moisture_bindings and hardware.enabled() else {}
    moisture_by_target = {
        (binding.target_kind, binding.target_id): binding for binding in moisture_bindings
    }
    held_tasks: list[dict] = []

    def _verdict(plant: Plant, plant_location, action: str) -> dict:
        """This plant's moisture verdict, from its own binding or its room's.

        Only watering: a dry pot says nothing about fertilizing, and holding
        back a mist because the soil is damp would be nonsense.
        """
        if action != "water":
            return {"applies": False}
        binding = moisture_by_target.get(("plant", plant.id))
        if binding is None and plant.location_id:
            binding = moisture_by_target.get(("location", plant.location_id))
        if binding is None:
            return {"applies": False}
        snapshot = hardware.snapshot_from(binding, moisture_states)
        return hardware.moisture_verdict(binding, snapshot)

    due_tasks = []
    for rule in rules:
        plant = session.get(Plant, rule.plant_id)
        if plant is None or plant.status != "active":
            continue

        # Effective assignment: plant.assigned_to, else location.assigned_to.
        location = await _place(session, plant.location_id) if plant.location_id else None
        plant_assigned = plant.assigned_to or (location.assigned_to if location else None)

        # Apply assignment filter.
        if effective_assigned_to == "__MINE__":
            if plant_assigned is not None and plant_assigned != user:
                continue
        elif effective_assigned_to is not None and plant_assigned != effective_assigned_to:
            continue

        next_due = rule.next_due_at
        if next_due:
            try:
                due_dt = datetime.fromisoformat(next_due)
            except ValueError:
                due_dt = None
        else:
            due_dt = None
        # A rule is due when next_due_at is in the past OR its snooze has
        # expired (snoozed_until <= now).
        if due_dt is None:
            continue
        if rule.snoozed_until:
            try:
                snooze_dt = datetime.fromisoformat(rule.snoozed_until)
            except ValueError:
                snooze_dt = None
            if snooze_dt and snooze_dt > now:
                continue  # still snoozed, skip
        verdict = _verdict(plant, location, rule.action)
        sensor_due = bool(verdict.get("due"))
        if due_dt > now and not sensor_due:
            continue
        if verdict.get("hold") and due_dt and due_dt <= now:
            # The timer says water, the soil says no. Say why, do not nag.
            held_tasks.append(
                {
                    "plant_id": plant.id,
                    "nickname": plant.nickname,
                    "location_name": location.name if location else None,
                    "action": rule.action,
                    "next_due_at": rule.next_due_at,
                    "moisture_pct": verdict.get("moisture_pct"),
                    "reason": verdict.get("reason"),
                }
            )
            continue
        species = resolve_species(session, plant.species_ref) if seed.present else None
        # Location already fetched above for assignment inheritance.

        # Build the species-specific care cue.
        cue_parts = []
        if species:
            wm = species.get("watering_method")
            dc = species.get("dryness_cue")
            wq = species.get("water_quality")
            if wm:
                cue_parts.append(wm.replace("_", " "))
            if dc:
                cue_parts.append(f"{dc.replace('_', ' ')}")
            if wq:
                cue_parts.append(wq.replace("_", " "))
        cue = " | ".join(cue_parts) if cue_parts else "Check plant"

        # Placement warning.
        placement = None
        if species:
            pf = placement_fit(
                species,
                window_direction=plant.window_direction,
                distance_from_window=plant.distance_from_window,
                has_drainage=bool(plant.has_drainage),
            )
            if pf.warning:
                placement = {"warning": pf.warning, "severity": pf.severity}

        due_tasks.append(
            {
                "plant_id": plant.id,
                "nickname": plant.nickname,
                "common_name": species.get("common_name") if species else plant.species_ref,
                "scientific_name": species.get("scientific_name") if species else None,
                "category": plant.category,
                "location_name": location.name if location else None,
                "location_id": plant.location_id,
                "action": rule.action,
                "next_due_at": rule.next_due_at,
                "overdue": due_dt < now if due_dt else False,
                "care_cue": cue,
                "watering_method": species.get("watering_method") if species else None,
                "dryness_cue": species.get("dryness_cue") if species else None,
                "water_quality": species.get("water_quality") if species else None,
                "toxicity_level": species.get("toxicity_level") if species else None,
                "toxicity_notes": species.get("toxicity_notes") if species else None,
                "has_drainage": plant.has_drainage,
                "placement_warning": placement,
                "calibration_factor": rule.calibration_factor,
                "assigned_to": plant_assigned,
                "moisture_pct": verdict.get("moisture_pct"),
                "moisture_reason": verdict.get("reason"),
                "moisture_offline": bool(verdict.get("offline")),
            }
        )

    # Group by location.
    by_room: dict[str, list[dict]] = {}
    for task in due_tasks:
        room = task["location_name"] or "Unplaced"
        by_room.setdefault(room, []).append(task)

    # Weather summary (Phase 3): None when weather is unavailable or calm.
    weather_summary = None
    try:
        weather_summary = await build_weather_summary(session, _resolve_seed_get)
    except Exception as e:
        log.info("[Garden] weather summary unavailable: %s", e)

    # Phase 4: ready-to-harvest herbs/produce summary.
    _now = datetime.now(UTC)
    _ready = []
    for _p in session.exec(
        select(Plant).where(
            Plant.category.in_(("herb", "vegetable", "fruit")), Plant.status == "active"
        )
    ).all():
        _species = resolve_species(session, _p.species_ref) or {}
        _aliases_raw = _species.get("culinary_aliases") or ""
        _aliases = [a.strip() for a in _aliases_raw.split(",") if a.strip()]
        _in_cooldown = False
        _cooldown_until = None
        if _p.category == "herb" and _p.last_harvested_at and _p.regrowth_cooldown_days:
            try:
                _h = datetime.fromisoformat(_p.last_harvested_at)
                _cooldown_until = _h + timedelta(days=_p.regrowth_cooldown_days)
                if _now < _cooldown_until:
                    _in_cooldown = True
            except (ValueError, TypeError):
                pass
        _is_ready = False
        if _p.category == "herb":
            _is_ready = not _in_cooldown
        elif _p.category in ("vegetable", "fruit"):
            if _p.status == "harvesting":
                _is_ready = True
            else:
                try:
                    if _p.expected_harvest_start:
                        _s = datetime.fromisoformat(_p.expected_harvest_start)
                        if _p.expected_harvest_end:
                            _e = datetime.fromisoformat(_p.expected_harvest_end)
                            if _s <= _now <= _e:
                                _is_ready = True
                        elif _now >= _s:
                            _is_ready = True
                except (ValueError, TypeError):
                    pass
                if not _is_ready and _p.last_harvested_at:
                    try:
                        if _now - datetime.fromisoformat(_p.last_harvested_at) <= timedelta(days=14):
                            _is_ready = True
                    except (ValueError, TypeError):
                        pass
        if _is_ready:
            _ready.append(
                {
                    "plant_id": _p.id,
                    "nickname": _p.nickname,
                    "common_name": _species.get("common_name") or _p.species_ref,
                    "category": _p.category,
                    "species_ref": _p.species_ref,
                    "culinary_aliases": _aliases,
                    "in_cooldown": _in_cooldown,
                    "cooldown_until": _cooldown_until.isoformat() if _cooldown_until else None,
                    "pinching_bolting_notes": _species.get("pinching_bolting_notes"),
                    "herb_preservation_tips": _species.get("herb_preservation_tips"),
                }
            )

    return {
        "date": _today_iso(),
        "due_count": len(due_tasks),
        "overdue_count": sum(1 for t in due_tasks if t["overdue"]),
        "by_room": by_room,
        "all": due_tasks,
        "weather": weather_summary,
        "ready_to_harvest": _ready,
        "held_by_moisture": held_tasks,
    }


# --------------------------------------------------------------------------- streaks


@app.get("/streaks")
def get_streaks(
    request: Request,
    session: Session = Depends(get_session),
):
    """Care streaks derived from care_logs: current streak (consecutive days
    with at least one care log) and longest streak per user, plus earned
    garden achievements and points."""
    user = _user(request)
    now = clock.today()

    # All care logs for this user, ordered by date.
    logs = session.exec(
        select(CareLog)
        .where(CareLog.performed_by == user)
        .order_by(CareLog.created_at.desc())
    ).all()

    # Extract distinct dates with at least one log.
    logged_dates: set = set()
    for log in logs:
        try:
            logged_dates.add(clock.local_date(log.created_at))
        except (ValueError, TypeError):
            continue

    if not logged_dates:
        streaks = {
            "user_id": user,
            "current_streak": 0,
            "longest_streak": 0,
            "total_logs": 0,
        }
    else:
        # Current streak: count backwards from today -- or from yesterday while
        # today's care is still to come, so a streak does not read 0 each morning.
        current_streak = 0
        d = now if now in logged_dates else now - timedelta(days=1)
        while d in logged_dates:
            current_streak += 1
            d -= timedelta(days=1)

        # Longest streak: find max consecutive run.
        sorted_dates = sorted(logged_dates, reverse=True)
        longest_streak = 1
        run = 1
        for i in range(1, len(sorted_dates)):
            if sorted_dates[i - 1] - sorted_dates[i] == timedelta(days=1):
                run += 1
                longest_streak = max(longest_streak, run)
            else:
                run = 1

        streaks = {
            "user_id": user,
            "current_streak": current_streak,
            "longest_streak": longest_streak,
            "total_logs": len(logs),
        }

    # Achievements are this person's: the plants they have cared for, not every
    # plant in the house (a child was "Plant Parent" the day a parent added ten).
    plants_total = len({
        row.plant_id
        for row in session.exec(select(CareLog).where(CareLog.performed_by == user)).all()
        if row.plant_id
    })

    # Count harvests for this user (Phase 4: first_harvest achievement).
    harvests_total = len(
        session.exec(select(HarvestLog).where(HarvestLog.harvested_by == user)).all()
    )

    # Evaluate garden achievements.
    ach = evaluate_achievements(
        session,
        user,
        plants_total=plants_total,
        harvests_total=harvests_total,
        snoozes_total=len(
            session.exec(select(CareLog).where(CareLog.performed_by == user, CareLog.action == "snooze")).all()
        ),
        room_water_total=len(
            session.exec(select(CareLog).where(CareLog.performed_by == user, CareLog.notes.like("%batch water room%"))).all()
        ),
        pantry_batches_total=len(session.exec(select(PantryBatch).where(PantryBatch.logged_by == user)).all()),
    )

    return {**streaks, **ach}


# --------------------------------------------------------------------------- notices (quiet morning digest test)


@app.post("/notices/test")
async def test_notice(
    request: Request,
    session: Session = Depends(get_session),
):
    """Send a test morning digest to the calling user (parent/admin only).

    Dispatches a real notice via Telemetry. Test digests omit the ``once``
    key so they never suppress that day's real morning digest.
    """
    _require_parent_or_admin(request)
    user = _user(request)
    # Build a minimal digest: just the caller's due tasks.
    from services.common import notify
    tasks = collect_due_tasks(session, user, room_names=_room_names(await rooms_hub.list_rooms()))
    digest = build_digest(user, tasks)
    if digest is None:
        payload = notify.notice(
            user=user,
            category="garden",
            title="Garden Morning Digest (test)",
            body=f"{user}, everything is caught up; no plants need care today.",
            link=notify.link("garden"),
            kind="garden_digest_test",
        )
    else:
        payload = notify.notice(
            user=user,
            category="garden",
            title=digest["title"],
            body=digest["body"],
            actions=digest["actions"],
            link=digest["link"],
            kind="garden_digest_test",
        )
    # Dispatch via Telemetry (actually await it, no fire-and-forget).
    try:
        from services.common import notify as _notify
        await _notify.send(payload)
    except Exception as e:
        return {"ok": False, "user_id": user, "error": str(e)}
    return {
        "ok": True,
        "user_id": user,
        "dispatched": True,
        "payload": payload,
    }


# --------------------------------------------------------------------------- care log


@app.post("/plants/{plant_id}/care")
async def log_care(
    plant_id: str,
    body: CareLogIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Log a care action: advances next_due_at and writes care_logs."""
    source = _care_source(body.source)
    performed_by = await _on_behalf_of(request, body.performed_by)
    plant = session.get(Plant, plant_id)
    if plant is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    if plant.status != "active":
        raise HTTPException(status_code=409, detail="Plant is not active")

    log_row, rule = _record_care(
        session,
        plant,
        action=body.action,
        source=source,
        performed_by=performed_by,
        notes=body.notes,
        sensor_snapshot=body.sensor_snapshot,
    )

    return {
        "ok": True,
        "action": body.action,
        "plant_id": plant_id,
        "logged_by": log_row.performed_by,
        "next_due_at": rule.next_due_at if rule else None,
    }


@app.post("/plants/{plant_id}/snooze")
def snooze_plant(
    plant_id: str,
    request: Request,
    still_damp: bool = Query(True, description="\"Still damp\" (nudges calibration factor upward)"),
    postpone_days: float = Query(2.0, ge=0.5, le=14.0, description="Days to postpone the next due date"),
    session: Session = Depends(get_session),
):
    """Snooze a plant's watering. "Still damp" nudges calibration_factor upward
    (self-calibrating) and postpones next_due_at to now + postpone_days."""
    user = _user(request)
    plant = session.get(Plant, plant_id)
    if plant is None:
        raise HTTPException(status_code=404, detail="Plant not found")

    resolve_species(session, plant.species_ref)

    # Snooze the water care rule: postpone next_due_at to now + postpone_days,
    # nudge calibration_factor upward if still_damp.
    rules = session.exec(select(CareRule).where(CareRule.plant_id == plant_id)).all()
    water_rule = None
    for rule in rules:
        if rule.action == "water":
            water_rule = rule
            # Self-calibrating: "Still damp" nudges calibration_factor up.
            new_cal = nudge_calibration(rule.calibration_factor or 1.0, still_damp=still_damp)
            rule.calibration_factor = new_cal
            next_due = datetime.now(UTC) + timedelta(days=postpone_days)
            rule.next_due_at = next_due.isoformat()
            rule.snoozed_until = next_due.isoformat()
            rule.updated_at = utcnow()
            session.add(rule)
            break

    # Log the snooze as a care entry.
    session.add(
        CareLog(
            plant_id=plant_id,
            action="snooze",
            performed_by=user,
            source="manual",
            notes=f"still_damp={still_damp}, postpone={postpone_days}d",
        )
    )
    plant.updated_at = utcnow()
    session.commit()

    return {
        "ok": True,
        "plant_id": plant_id,
        "still_damp": still_damp,
        "postpone_days": postpone_days,
        "calibration_factor": water_rule.calibration_factor if water_rule else plant.calibration_factor,
        "next_due_at": water_rule.next_due_at if water_rule else None,
    }


# --------------------------------------------------------------------------- watering, one way


def _record_care(
    session: Session,
    plant: Plant,
    *,
    action: str,
    source: str,
    performed_by: str | None,
    notes: str | None = None,
    sensor_snapshot: dict | None = None,
) -> tuple[CareLog, CareRule | None]:
    """Write one care log, mirror it to Skylight, and advance the next due date.

    The single implementation behind a logged care action, a room watering and a
    Home Hub valve run -- they differ only in ``action`` and ``source``.
    """
    log_row = CareLog(
        plant_id=plant.id,
        action=action,
        performed_by=performed_by,
        source=source,
        notes=notes,
        sensor_snapshot_json=json.dumps(sensor_snapshot) if sensor_snapshot else None,
    )
    session.add(log_row)
    # Never mirror a completion that came *from* Skylight: that chore is already
    # done, and reflecting it back is how two systems loop.
    if source != "skylight_chore":
        mirror_care_log(session, plant_id=plant.id, action=action, performed_by=performed_by)
    rule = _advance_care_rule(session, plant, action)
    plant.updated_at = utcnow()
    session.commit()
    session.refresh(log_row)
    if rule:
        session.refresh(rule)
    return log_row, rule


def _water_location_plants(
    session: Session,
    *,
    loc_id: str,
    location_name: str,
    performed_by: str,
    source: str,
    due_only: bool = True,
    notes_prefix: str = "batch water room",
    sensor_snapshot: dict | None = None,
) -> list[dict]:
    """Water every (due) plant in a place, and return what was watered.

    One implementation for the room button, a spoken "watered the living room"
    and an irrigation valve run: same cadence advance, same Skylight mirror.
    """
    now = datetime.now(UTC)
    snapshot_json = json.dumps(sensor_snapshot) if sensor_snapshot else None
    plants = session.exec(
        select(Plant).where(Plant.location_id == loc_id, Plant.status == "active")
    ).all()
    watered = []
    for plant in plants:
        species = resolve_species(session, plant.species_ref)
        rule = session.exec(
            select(CareRule).where(CareRule.plant_id == plant.id, CareRule.action == "water")
        ).first()
        if rule:
            # Skip plants that aren't due yet when due_only=True.
            if due_only and rule.next_due_at:
                try:
                    due_dt = datetime.fromisoformat(rule.next_due_at)
                except ValueError:
                    due_dt = None
                if due_dt and due_dt > now:
                    continue
            result = compute_interval(
                base_interval_days=rule.interval_days or 7.0,
                winter_multiplier=rule.winter_multiplier or 1.0,
                pot_material=plant.pot_material,
                pot_size_in=plant.pot_size_in,
                soil_mix=plant.soil_mix,
                window_direction=plant.window_direction,
                distance_from_window=plant.distance_from_window,
                season_winter=_is_winter(),
                calibration_factor=rule.calibration_factor or 1.0,
            )
            next_due = now + timedelta(days=result.next_due_offset_days)
            rule.next_due_at = next_due.isoformat()
            rule.updated_at = utcnow()
            # Clear any snooze when watering.
            rule.snoozed_until = None
            session.add(rule)
        session.add(
            CareLog(
                plant_id=plant.id,
                location_id=loc_id,
                action="water",
                performed_by=performed_by,
                source=source,
                notes=f"{notes_prefix}: {location_name}",
                sensor_snapshot_json=snapshot_json,
            )
        )
        if source != "skylight_chore":
            mirror_care_log(session, plant_id=plant.id, action="water", performed_by=performed_by)
        plant.updated_at = utcnow()
        common_name = species.get("common_name") if species else plant.species_ref
        watered.append(
            {
                "plant_id": plant.id,
                "nickname": plant.nickname,
                "common_name": common_name,
                "next_due_at": rule.next_due_at if rule else None,
            }
        )
    session.commit()
    return watered


@app.post("/locations/{loc_id}/water-all")
async def water_all(
    loc_id: str,
    request: Request,
    due_only: bool = Query(True, description="Only water due/overdue plants"),
    source: str = Query("manual", description="Where this came from: manual, voice, push_action, nfc_tag"),
    session: Session = Depends(get_session),
):
    """Batch-water all (due) plants in a room (Home Hub rooms included)."""
    user = _user(request)
    source = _care_source(source)
    location = await _place(session, loc_id)
    if location is None:
        raise HTTPException(status_code=404, detail="Location not found")
    watered = _water_location_plants(
        session,
        loc_id=loc_id,
        location_name=location.name,
        performed_by=user,
        source=source,
        due_only=due_only,
    )
    return {
        "ok": True,
        "location_id": loc_id,
        "location_name": location.name,
        "watered_count": len(watered),
        "watered": watered,
    }


# --------------------------------------------------------------------------- care logs


@app.get("/plants/{plant_id}/logs")
def get_plant_logs(
    plant_id: str,
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    session: Session = Depends(get_session),
):
    _user(request)
    plant = session.get(Plant, plant_id)
    if plant is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    rows = (
        session.exec(
            select(CareLog)
            .where(CareLog.plant_id == plant_id)
            .order_by(CareLog.created_at.desc())
            .limit(limit)
        )
        .all()
    )
    return {
        "plant_id": plant_id,
        "count": len(rows),
        "logs": [
            {
                "id": r.id,
                "action": r.action,
                "performed_by": r.performed_by,
                "source": r.source,
                "notes": r.notes,
                "created_at": r.created_at,
            }
            for r in rows
        ],
    }


# --------------------------------------------------------------------------- harvest log (Phase 4)


@app.post("/plants/{plant_id}/harvest", status_code=201)
async def log_harvest(
    plant_id: str,
    body: HarvestLogIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Log a harvest (open to all family roles).

    Writes a HarvestLog, updates plant.last_harvested_at and
    regrowth_cooldown_days, and pushes a yield metric to weather_client
    best-effort (never fails the request if weather is unavailable).
    """
    harvested_by = await _on_behalf_of(request, body.harvested_by)
    plant = session.get(Plant, plant_id)
    if plant is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    if plant.status != "active":
        raise HTTPException(status_code=409, detail="Plant is not active")

    # Validate disposition.
    valid_dispositions = {"fresh", "canned", "frozen", "dried", "fermented", "shared"}
    if body.disposition not in valid_dispositions:
        raise HTTPException(
            status_code=422,
            detail=f"disposition must be one of: {', '.join(sorted(valid_dispositions))}",
        )

    # Resolve species for harvest yield metric name.
    species = resolve_species(session, plant.species_ref) or {}
    species_key = plant.species_ref

    row = HarvestLog(
        plant_id=plant_id,
        harvested_at=body.harvested_at or utcnow(),
        harvested_by=harvested_by,
        quantity=body.quantity,
        unit=body.unit,
        disposition=body.disposition,
        notes=body.notes,
        taste_rating=body.taste_rating,
        flavor_notes=body.flavor_notes,
    )
    session.add(row)

    # Update plant harvest tracking.
    plant.last_harvested_at = row.harvested_at
    # Derive regrowth cooldown from species (herbs) if not already set.
    if plant.regrowth_cooldown_days is None and species.get("regrowth_cadence"):
        plant.regrowth_cooldown_days = (
            5 if species["regrowth_cadence"] == "cut_and_come_again" else 7
        )
    plant.updated_at = utcnow()

    # Best-effort push harvest yield metric (never fails the request).
    try:
        await weather.push_metric(
            f"garden_harvest_{species_key}",
            body.quantity,
            unit=body.unit,
            label=body.disposition,
        )
    except Exception as e:
        log.info("[Garden] harvest metric push best-effort failed: %s", e)

    session.commit()
    session.refresh(row)
    session.refresh(plant)

    return {
        "ok": True,
        "harvest_id": row.id,
        "plant_id": plant_id,
        "harvested_at": row.harvested_at,
        "harvested_by": row.harvested_by,
        "quantity": row.quantity,
        "unit": row.unit,
        "disposition": row.disposition,
        "plant": HarvestLogOut.model_validate(row).model_dump(),
    }


@app.get("/harvests")
def list_harvests(
    request: Request,
    plant_id: str | None = Query(None, description="Filter to a specific plant"),
    days: int | None = Query(None, ge=1, le=365, description="Lookback window in days"),
    disposition: str | None = Query(None, description="Filter by disposition"),
    session: Session = Depends(get_session),
):
    """Harvest log history with optional filters + per-crop seasonal yield totals."""
    _user(request)
    query = select(HarvestLog)
    if plant_id:
        query = query.where(HarvestLog.plant_id == plant_id)
    if days is not None:
        from datetime import UTC, datetime, timedelta

        cutoff = datetime.now(UTC) - timedelta(days=days)
        query = query.where(HarvestLog.harvested_at >= cutoff.isoformat())
    if disposition:
        query = query.where(HarvestLog.disposition == disposition)
    query = query.order_by(HarvestLog.harvested_at.desc())
    rows = session.exec(query).all()

    # Per-crop seasonal yield totals.
    totals: dict[str, dict] = {}
    for row in rows:
        key = row.plant_id
        if key not in totals:
            p = session.get(Plant, key)
            species = resolve_species(session, p.species_ref) if p else None
            totals[key] = {
                "plant_id": key,
                "nickname": p.nickname if p else None,
                "common_name": (species or {}).get("common_name") if species else None,
                "category": p.category if p else None,
                "species_ref": p.species_ref if p else None,
                "total_quantity": 0.0,
                "unit": row.unit,
                "count": 0,
            }
        totals[key]["total_quantity"] += row.quantity
        totals[key]["count"] += 1

    return {
        "count": len(rows),
        "filters": {
            "plant_id": plant_id,
            "days": days,
            "disposition": disposition,
        },
        "harvests": [
            {
                "id": r.id,
                "plant_id": r.plant_id,
                "harvested_at": r.harvested_at,
                "harvested_by": r.harvested_by,
                "quantity": r.quantity,
                "unit": r.unit,
                "disposition": r.disposition,
                "notes": r.notes,
                "taste_rating": r.taste_rating,
                "flavor_notes": r.flavor_notes,
                "created_at": r.created_at,
            }
            for r in rows
        ],
        "totals": list(totals.values()),
    }


@app.delete("/harvests/{harvest_id}", status_code=204)
def delete_harvest(
    harvest_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Delete a harvest log (adult/admin only, or the user who logged it)."""
    user = _user(request)
    role = _role(request)
    is_admin = _is_admin(request)
    row = session.get(HarvestLog, harvest_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Harvest not found")
    if row.harvested_by != user and role not in ADULT_ROLES and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="Only the person who logged the harvest, or adults/admins, may delete it.",
        )
    session.delete(row)
    session.commit()
    return JSONResponse(status_code=204, content=None)


@app.get("/harvest/ready")
def harvest_ready(
    request: Request,
    session: Session = Depends(get_session),
):
    """Currently harvest-ready herbs, vegetables, and fruits.

    - Active herb plants not in regrowth cooldown
      (now >= last_harvested_at + regrowth_cooldown_days)
    - Active vegetable/fruit plants in status "harvesting" or inside
      [expected_harvest_start, expected_harvest_end] or harvested
      within the last 14 days.
    """
    from datetime import UTC, datetime, timedelta

    _user(request)
    now = datetime.now(UTC)
    plants = session.exec(
        select(Plant).where(Plant.category.in_(("herb", "vegetable", "fruit")), Plant.status == "active")
    ).all()

    ready = []
    for plant in plants:
        species = resolve_species(session, plant.species_ref) or {}
        culinary_aliases_raw = species.get("culinary_aliases") or ""
        culinary_aliases = [a.strip() for a in culinary_aliases_raw.split(",") if a.strip()]

        in_cooldown = False
        cooldown_until = None
        if plant.category == "herb" and plant.last_harvested_at and plant.regrowth_cooldown_days:
            try:
                harvested_dt = datetime.fromisoformat(plant.last_harvested_at)
                cooldown_until = harvested_dt + timedelta(days=plant.regrowth_cooldown_days)
                if now < cooldown_until:
                    in_cooldown = True
            except (ValueError, TypeError):
                pass

        is_ready = False
        if plant.category == "herb":
            is_ready = not in_cooldown
        elif plant.category in ("vegetable", "fruit"):
            # Ready if in harvesting status, inside harvest window, or harvested recently.
            if plant.status == "harvesting":
                is_ready = True
            else:
                try:
                    if plant.expected_harvest_start:
                        start = datetime.fromisoformat(plant.expected_harvest_start)
                        if plant.expected_harvest_end:
                            end = datetime.fromisoformat(plant.expected_harvest_end)
                            if start <= now <= end:
                                is_ready = True
                        elif now >= start:
                            is_ready = True
                except (ValueError, TypeError):
                    pass
                if not is_ready and plant.last_harvested_at:
                    try:
                        harvested_dt = datetime.fromisoformat(plant.last_harvested_at)
                        if now - harvested_dt <= timedelta(days=14):
                            is_ready = True
                    except (ValueError, TypeError):
                        pass

        if is_ready:
            ready.append(
                {
                    "plant_id": plant.id,
                    "nickname": plant.nickname,
                    "common_name": species.get("common_name") or plant.species_ref,
                    "category": plant.category,
                    "species_ref": plant.species_ref,
                    "culinary_aliases": culinary_aliases,
                    "in_cooldown": in_cooldown,
                    "cooldown_until": cooldown_until.isoformat() if cooldown_until else None,
                    "pinching_bolting_notes": species.get("pinching_bolting_notes"),
                    "herb_preservation_tips": species.get("herb_preservation_tips"),
                }
            )

    return {"count": len(ready), "ready": ready}


# --------------------------------------------------------------------------- Flavor & Health Integration (Phase 9)


def _parse_utc_dt(value: str | None):
    """Parse an ISO date or datetime string as timezone-aware UTC, or None."""
    from datetime import UTC, datetime

    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


@app.get("/flavor/health-summary")
def flavor_health_summary(
    request: Request,
    session: Session = Depends(get_session),
):
    """Get flavor and nutrient summary for harvest-ready produce.

    Returns nutrient highlights, flavor tags, and family taste ratings
    for currently harvest-ready plants.
    """
    _user(request)

    from datetime import UTC, datetime, timedelta

    now = datetime.now(UTC)
    plants = session.exec(
        select(Plant).where(
            Plant.category.in_(("herb", "vegetable", "fruit")),
            Plant.status.in_(("active", "harvesting")),
        )
    ).all()

    ready = []
    for plant in plants:
        species = resolve_species(session, plant.species_ref) or {}
        culinary_aliases_raw = species.get("culinary_aliases") or ""
        culinary_aliases = [a.strip() for a in culinary_aliases_raw.split(",") if a.strip()]

        in_cooldown = False
        cooldown_until = None
        if plant.category == "herb" and plant.last_harvested_at and plant.regrowth_cooldown_days:
            harvested_dt = _parse_utc_dt(plant.last_harvested_at)
            if harvested_dt is not None:
                cooldown_until = harvested_dt + timedelta(days=plant.regrowth_cooldown_days)
                if now < cooldown_until:
                    in_cooldown = True

        is_ready = False
        if plant.category == "herb":
            is_ready = not in_cooldown
        elif plant.category in ("vegetable", "fruit"):
            if plant.status == "harvesting":
                is_ready = True
            else:
                start = _parse_utc_dt(plant.expected_harvest_start)
                if start is not None:
                    end = _parse_utc_dt(plant.expected_harvest_end)
                    if end is not None:
                        if start <= now <= end:
                            is_ready = True
                    elif now >= start:
                        is_ready = True
                if not is_ready and plant.last_harvested_at:
                    harvested_dt = _parse_utc_dt(plant.last_harvested_at)
                    if harvested_dt is not None and now - harvested_dt <= timedelta(days=14):
                        is_ready = True

        if is_ready:
            flavor_profile = flavor_health.parse_json_list(species.get("flavor_profile_json"))
            culinary_uses = flavor_health.parse_json_list(species.get("culinary_uses_json"))

            crop_family = species.get("crop_family")
            nutrient_highlights = flavor_health.get_nutrient_highlights(plant.species_ref, crop_family)

            recent_harvests = session.exec(
                select(HarvestLog)
                .where(HarvestLog.plant_id == plant.id)
                .order_by(HarvestLog.harvested_at.desc())
                .limit(10)
            ).all()

            taste_rating_avg = flavor_health.get_family_taste_rating_avg([
                {"taste_rating": h.taste_rating} for h in recent_harvests if h.taste_rating
            ])

            ready.append({
                "plant_id": plant.id,
                "nickname": plant.nickname,
                "common_name": species.get("common_name") or plant.species_ref,
                "category": plant.category,
                "species_ref": plant.species_ref,
                "culinary_aliases": culinary_aliases,
                "flavor_profile": flavor_profile,
                "culinary_uses": culinary_uses,
                "nutrient_highlights": nutrient_highlights,
                "taste_rating_avg": taste_rating_avg,
                "harvest_count": len(recent_harvests),
                "in_cooldown": in_cooldown,
                "cooldown_until": cooldown_until.isoformat() if cooldown_until else None,
                "pinching_bolting_notes": species.get("pinching_bolting_notes"),
                "herb_preservation_tips": species.get("herb_preservation_tips"),
            })

    return {"count": len(ready), "ready": ready}


@app.get("/flavor/meal-plan-feedback")
def flavor_meal_plan_feedback(
    request: Request,
    session: Session = Depends(get_session),
):
    """Get seed planning feedback based on meal plan usage.

    Analyzes garden plans and harvest history to suggest what to plant
    next season based on what the family actually cooks.
    """
    _user(request)

    plans = session.exec(
        select(GardenPlan).where(GardenPlan.status == "active")
    ).all()

    from datetime import UTC, datetime, timedelta

    cutoff = datetime.now(UTC) - timedelta(days=180)
    harvest_logs = session.exec(
        select(HarvestLog)
        .where(HarvestLog.harvested_at >= cutoff.isoformat())
        .order_by(HarvestLog.harvested_at.desc())
    ).all()

    plant_ids = {h.plant_id for h in harvest_logs}
    plant_refs = {
        pid: p.species_ref
        for pid in plant_ids
        if (p := session.get(Plant, pid)) is not None
    }
    harvest_data = [
        {
            "id": h.id,
            "plant_id": h.plant_id,
            "species_ref": plant_refs.get(h.plant_id),
            "quantity": h.quantity,
            "unit": h.unit,
            "taste_rating": h.taste_rating,
            "flavor_notes": h.flavor_notes,
        }
        for h in harvest_logs
    ]

    top_cultivars = flavor_health.get_most_liked_cultivars(harvest_data)
    ps = _seed()

    seed_suggestions = []
    for cultivar in top_cultivars[:5]:
        species = ps.get(cultivar["species_ref"])
        if species:
            seed_suggestions.append({
                "species_ref": cultivar["species_ref"],
                "common_name": species.get("common_name"),
                "crop_family": species.get("crop_family"),
                "avg_rating": cultivar["avg_rating"],
                "harvest_count": cultivar["harvest_count"],
                "reason": f"Family rated {cultivar['avg_rating']}/5 over {cultivar['harvest_count']} harvests",
                "flavor_profile": flavor_health.parse_json_list(species.get("flavor_profile_json")),
                "culinary_uses": flavor_health.parse_json_list(species.get("culinary_uses_json")),
                "days_to_maturity": species.get("days_to_maturity"),
                "usda_zone_min": species.get("usda_zone_min"),
                "usda_zone_max": species.get("usda_zone_max"),
            })

    planned_crops = set()
    for plan in plans:
        cells = session.exec(select(PlanCell).where(PlanCell.plan_id == plan.id)).all()
        for cell in cells:
            if cell.species_ref:
                planned_crops.add(cell.species_ref)

    for species_ref in planned_crops:
        species = ps.get(species_ref)
        if species and not any(s["species_ref"] == species_ref for s in seed_suggestions):
            seed_suggestions.append({
                "species_ref": species_ref,
                "common_name": species.get("common_name"),
                "crop_family": species.get("crop_family"),
                "reason": "In active garden plan",
                "flavor_profile": flavor_health.parse_json_list(species.get("flavor_profile_json")),
                "culinary_uses": flavor_health.parse_json_list(species.get("culinary_uses_json")),
                "days_to_maturity": species.get("days_to_maturity"),
                "usda_zone_min": species.get("usda_zone_min"),
                "usda_zone_max": species.get("usda_zone_max"),
            })

    return {
        "top_rated_cultivars": top_cultivars[:10],
        "seed_suggestions": seed_suggestions[:15],
        "active_plans_count": len(plans),
        "recent_harvests_count": len(harvest_data),
    }


@app.get("/flavor/nutrient-mapping")
def flavor_nutrient_mapping(
    request: Request,
    session: Session = Depends(get_session),
):
    """Map garden crops to nutrient contributions using FDC seed data.

    Returns nutrient analysis for recent harvests and planned crops.
    """
    _user(request)

    from datetime import UTC, datetime, timedelta

    cutoff = datetime.now(UTC) - timedelta(days=90)
    harvest_logs = session.exec(
        select(HarvestLog)
        .where(HarvestLog.harvested_at >= cutoff.isoformat())
        .order_by(HarvestLog.harvested_at.desc())
    ).all()

    plant_ids = {h.plant_id for h in harvest_logs}
    plant_refs = {
        pid: p.species_ref
        for pid in plant_ids
        if (p := session.get(Plant, pid)) is not None
    }
    harvest_data = [
        {
            "id": h.id,
            "plant_id": h.plant_id,
            "species_ref": plant_refs.get(h.plant_id),
            "quantity": h.quantity,
            "unit": h.unit,
        }
        for h in harvest_logs
    ]

    ps = _seed()
    from services.health.food_seed import FoodSeed

    fdc_path = os.getenv("FDC_SEED_PATH") or "/data/fdc-seed.db"
    fs = FoodSeed(fdc_path)

    nutrient_mapping = flavor_health.map_harvest_to_nutrients(harvest_data, ps, fs if fs.present else None)

    total_nutrients: dict[str, float] = {}
    for item in nutrient_mapping:
        for nutrient, value in item.get("fdc_nutrients", {}).items():
            total_nutrients[nutrient] = total_nutrients.get(nutrient, 0.0) + value

    return {
        "period_days": 90,
        "harvest_count": len(harvest_data),
        "harvest_nutrients": nutrient_mapping,
        "total_nutrients": {k: round(v, 1) for k, v in total_nutrients.items()},
        "top_nutrient_sources": sorted(
            [{"species_ref": n["species_ref"], "common_name": n["common_name"], "nutrients": n["fdc_nutrients"]}
             for n in nutrient_mapping if n["fdc_nutrients"]],
            key=lambda x: sum(x["nutrients"].values()) if x["nutrients"] else 0,
            reverse=True,
        )[:10],
    }


# --------------------------------------------------------------------------- care rules (admin+)


@app.get("/plants/{plant_id}/care-rules")
def list_care_rules(
    plant_id: str, request: Request, session: Session = Depends(get_session)
):
    _user(request)
    plant = session.get(Plant, plant_id)
    if plant is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    rows = session.exec(select(CareRule).where(CareRule.plant_id == plant_id)).all()
    return {
        "plant_id": plant_id,
        "rules": [
            {
                "id": r.id,
                "action": r.action,
                "interval_days": r.interval_days,
                "winter_multiplier": r.winter_multiplier,
                "calibration_factor": r.calibration_factor,
                "rain_skip_enabled": r.rain_skip_enabled,
                "next_due_at": r.next_due_at,
                "snoozed_until": r.snoozed_until,
                "paused": r.paused,
            }
            for r in rows
        ],
    }


def _validate_care_rule(body: CareRuleIn) -> None:
    """A cadence that cannot work is refused, not stored."""
    if body.interval_days is not None and body.interval_days <= 0:
        raise HTTPException(status_code=422, detail="interval_days must be greater than zero")
    if body.winter_multiplier is not None and body.winter_multiplier < 1.0:
        raise HTTPException(status_code=422, detail="winter_multiplier cannot be below 1.0")


@app.post("/plants/{plant_id}/care-rules", status_code=201)
def create_care_rule(
    plant_id: str,
    body: CareRuleIn,
    request: Request,
    session: Session = Depends(get_session),
):
    _require_admin_or_adult(request)
    plant = session.get(Plant, plant_id)
    if plant is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    _validate_care_rule(body)
    row = CareRule(
        plant_id=plant_id,
        action=body.action,
        interval_days=body.interval_days,
        winter_multiplier=body.winter_multiplier,
        rain_skip_enabled=True if body.rain_skip_enabled is None else body.rain_skip_enabled,
        next_due_at=_compute_next_due(
            {"interval_days": body.interval_days, "winter_multiplier": body.winter_multiplier or 1.0},
            plant.model_dump(),
        ),
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return {
        "id": row.id,
        "action": row.action,
        "interval_days": row.interval_days,
        "winter_multiplier": row.winter_multiplier,
        "next_due_at": row.next_due_at,
    }


@app.patch("/plants/{plant_id}/care-rules/{rule_id}")
def patch_care_rule(
    plant_id: str,
    rule_id: str,
    body: CareRuleIn,
    request: Request,
    session: Session = Depends(get_session),
):
    _require_admin_or_adult(request)
    rule = session.get(CareRule, rule_id)
    if rule is None or rule.plant_id != plant_id:
        raise HTTPException(status_code=404, detail="Care rule not found")
    fields = body.model_dump(exclude_unset=True)
    if fields.get("plant_id") not in (None, plant_id):
        raise HTTPException(status_code=400, detail="A care rule cannot be moved to another plant")
    fields.pop("plant_id", None)
    _validate_care_rule(body)
    for key, value in fields.items():
        setattr(rule, key, value)
    if "interval_days" in fields or "winter_multiplier" in fields:
        # A changed cadence must move the next date with it, or the plant keeps
        # the old schedule it was created with.
        plant = session.get(Plant, plant_id)
        rule.next_due_at = _compute_next_due(
            {
                "interval_days": rule.interval_days,
                "winter_multiplier": rule.winter_multiplier or 1.0,
            },
            plant.model_dump() if plant else {},
        )
    rule.updated_at = utcnow()
    session.commit()
    session.refresh(rule)
    return {"id": rule.id, "action": rule.action, "next_due_at": rule.next_due_at}


@app.delete("/plants/{plant_id}/care-rules/{rule_id}", status_code=204)
def delete_care_rule(
    plant_id: str, rule_id: str, request: Request, session: Session = Depends(get_session)
):
    _require_admin_or_adult(request)
    rule = session.get(CareRule, rule_id)
    if rule is None or rule.plant_id != plant_id:
        raise HTTPException(status_code=404, detail="Care rule not found")
    session.delete(rule)
    session.commit()
    return JSONResponse(status_code=204, content=None)


# ========================= Phase 5: Garden Planner =========================

@app.post("/profile/detect-zone")
async def profile_detect_zone(request: Request, session: Session = Depends(get_session)):
    """Auto-detect USDA zone + frost dates from household lat/lon (weather config).

    Degrades gracefully with a clear message when geo/weather is unconfigured.
    Never hardcodes coordinates.
    """
    _require_admin_or_adult(request)
    profile = session.exec(select(GardenProfile)).first()
    if not profile:
        # Auto-initialize default profile row if none exists yet.
        profile = GardenProfile(user_id="household", zone_source="manual")
        session.add(profile)
        session.commit()
        session.refresh(profile)

    zone = None
    source = "manual"
    lat = None
    lon = None
    min_temp_f = None
    try:
        forecast = await weather.forecast()
        location = (forecast or {}).get("location") or {}
        lat = location.get("latitude")
        lon = location.get("longitude")
        if lat is not None and lon is not None:
            zone, min_temp_f = await detect_zone_for_location(float(lat), float(lon))
            if zone:
                source = "auto"
    except Exception as e:
        log.info("[Garden] zone auto-detect unavailable: %s", e)

    if not zone:
        if lat is None or lon is None:
            message = "Geo/weather not configured; set zone manually in Garden Profile."
        else:
            message = (
                "Could not read historical winter temperatures; "
                "set zone manually in Garden Profile."
            )
        return {
            "zone": profile.hardiness_zone,
            "zone_source": profile.zone_source or "manual",
            "last_spring_frost_mmdd": profile.last_spring_frost_mmdd,
            "first_fall_frost_mmdd": profile.first_fall_frost_mmdd,
            "latitude": lat,
            "longitude": lon,
            "min_temp_f": min_temp_f,
            "message": message,
        }

    spring_mmdd, fall_mmdd = default_frost_dates(zone)

    # Auto-detect was explicitly requested by the user (tap on Auto-detect),
    # so persist the detected zone and the frost dates it implies.
    profile.hardiness_zone = zone
    profile.zone_source = "auto"
    profile.last_spring_frost_mmdd = spring_mmdd or profile.last_spring_frost_mmdd
    profile.first_fall_frost_mmdd = fall_mmdd or profile.first_fall_frost_mmdd
    profile.updated_at = utcnow()
    session.add(profile)
    session.commit()
    session.refresh(profile)

    return {
        "zone": zone,
        "zone_source": source,
        "latitude": lat,
        "longitude": lon,
        "min_temp_f": min_temp_f,
        "last_spring_frost_mmdd": spring_mmdd,
        "first_fall_frost_mmdd": fall_mmdd,
        "season_length_days": season_length_days(zone) if zone else None,
        "message": "Zone detected from the household's historical winter minimum.",
    }


@app.get("/pantry-goals")
def list_pantry_goals(
    request: Request,
    season_year: int | None = Query(None, description="Filter by calendar year"),
    session: Session = Depends(get_session),
):
    """List pantry preservation goals."""
    _user(request)
    query = select(PantryGoal)
    if season_year is not None:
        query = query.where(PantryGoal.season_year == season_year)
    query = query.order_by(PantryGoal.season_year.desc(), PantryGoal.created_at.desc())
    rows = session.exec(query).all()
    return {
        "count": len(rows),
        "goals": [
            {
                "id": r.id,
                "item": r.item,
                "crop_refs_json": r.crop_refs_json,
                "target_qty": r.target_qty,
                "unit": r.unit,
                "method": r.method,
                "season_year": r.season_year,
                "notes": r.notes,
                "created_at": r.created_at,
                "updated_at": r.updated_at,
            }
            for r in rows
        ],
    }


@app.post("/pantry-goals", status_code=201)
def create_pantry_goal(
    body: PantryGoalIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Create a pantry preservation goal."""
    _require_admin_or_adult(request)
    row = PantryGoal(
        item=body.item,
        crop_refs_json=body.crop_refs_json or "[]",
        target_qty=body.target_qty,
        unit=body.unit,
        method=body.method,
        season_year=body.season_year or datetime.now(UTC).year,
        notes=body.notes,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return PantryGoalOut.model_validate(row).model_dump()


@app.patch("/pantry-goals/{goal_id}")
def patch_pantry_goal(
    goal_id: str,
    body: PantryGoalPatch,
    request: Request,
    session: Session = Depends(get_session),
):
    """Update a pantry goal."""
    _require_admin_or_adult(request)
    row = session.get(PantryGoal, goal_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Pantry goal not found")
    fields = body.model_dump(exclude_unset=True)
    # An explicit null on a required column is a mistake, not "clear it".
    for key in ("item", "unit", "method", "target_qty"):
        if key in fields and fields[key] is None:
            fields.pop(key)
    for key, value in fields.items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    return PantryGoalOut.model_validate(row).model_dump()


@app.delete("/pantry-goals/{goal_id}", status_code=204)
def delete_pantry_goal(
    goal_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Delete a pantry goal."""
    _require_admin_or_adult(request)
    row = session.get(PantryGoal, goal_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Pantry goal not found")
    session.delete(row)
    session.commit()
    return JSONResponse(status_code=204, content=None)


@app.get("/pantry-goals/calculate")
def calculate_pantry_goal(
    request: Request,
    item: str = Query(..., description="Preserved item name"),
    crop_refs: str = Query("", description="Comma-separated species_refs"),
    target_qty: float = Query(..., ge=0, description="Target quantity"),
    unit: str = Query("quarts", description="Output unit"),
    method: str = Query("water_bath_canning", description="Preservation method"),
    session: Session = Depends(get_session),
):
    """Back-calculate raw lbs, plant counts, and sq ft from a pantry goal."""
    _user(request)
    crop_list = [c.strip() for c in crop_refs.split(",") if c.strip()] if crop_refs else []
    goal_in = PantryGoalIn(
        item=item,
        crop_refs_json=json.dumps(crop_list),
        target_qty=target_qty,
        unit=unit,
        method=method,
    )
    return pantry_goal_backcalc(session, goal_in, crop_list)


@app.get("/plans")
def list_plans(
    request: Request,
    status: str | None = Query(None, description="Filter by plan status"),
    season: str | None = Query(None, description="Filter by season"),
    session: Session = Depends(get_session),
):
    """List seasonal garden plans."""
    _user(request)
    query = select(GardenPlan)
    if status:
        query = query.where(GardenPlan.status == status)
    if season:
        query = query.where(GardenPlan.season == season)
    query = query.order_by(GardenPlan.year.desc(), GardenPlan.created_at.desc())
    rows = session.exec(query).all()
    return {
        "count": len(rows),
        "plans": [
            {
                "id": r.id,
                "name": r.name,
                "season": r.season,
                "year": r.year,
                "family_size": r.family_size,
                "mode": r.mode,
                "status": r.status,
                "created_at": r.created_at,
                "updated_at": r.updated_at,
            }
            for r in rows
        ],
    }


@app.post("/plans", status_code=201)
async def create_plan(
    body: GardenPlanIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Create a seasonal garden plan."""
    _require_admin_or_adult(request)
    row = GardenPlan(
        name=body.name,
        season=body.season,
        year=body.year or datetime.now(UTC).year,
        # An explicit size wins, then the profile's override, then Identity's
        # roster; with none of them answering this is a 503, never a guess.
        family_size=body.family_size or await household.family_size(_family_override(session)),
        mode=body.mode or "fresh_only",
        status=body.status or "draft",
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return GardenPlanOut.model_validate(row).model_dump()


@app.get("/plans/{plan_id}")
def get_plan(
    plan_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Get a plan with its cells."""
    _user(request)
    plan = session.get(GardenPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    cells = session.exec(select(PlanCell).where(PlanCell.plan_id == plan_id)).all()
    return {
        "plan": GardenPlanOut.model_validate(plan).model_dump(),
        "cells": [
            {
                "id": c.id,
                "plan_id": c.plan_id,
                "location_id": c.location_id,
                "col": c.col,
                "row": c.row,
                "species_ref": c.species_ref,
                "plant_id": c.plant_id,
                "crop_family": c.crop_family,
                "quantity": c.quantity,
                "notes": c.notes,
            }
            for c in cells
        ],
    }


@app.patch("/plans/{plan_id}")
def patch_plan(
    plan_id: str,
    body: GardenPlanPatch,
    request: Request,
    session: Session = Depends(get_session),
):
    """Update a plan."""
    _require_admin_or_adult(request)
    plan = session.get(GardenPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    fields = body.model_dump(exclude_unset=True)
    for key in ("name", "season", "year", "mode", "status", "family_size"):
        if key in fields and fields[key] is None:
            fields.pop(key)
    for key, value in fields.items():
        setattr(plan, key, value)
    plan.updated_at = utcnow()
    session.commit()
    session.refresh(plan)
    return GardenPlanOut.model_validate(plan).model_dump()


@app.delete("/plans/{plan_id}", status_code=204)
def delete_plan(
    plan_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Delete a plan and its cells."""
    _require_admin_or_adult(request)
    plan = session.get(GardenPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    cells = session.exec(select(PlanCell).where(PlanCell.plan_id == plan_id)).all()
    for cell in cells:
        session.delete(cell)
    session.delete(plan)
    session.commit()
    return JSONResponse(status_code=204, content=None)


@app.get("/plans/{plan_id}/beds/{bed_id}/cells")
def list_plan_cells(
    plan_id: str,
    bed_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """List plan cells for a bed within a plan."""
    _user(request)
    cells = session.exec(
        select(PlanCell).where(PlanCell.plan_id == plan_id, PlanCell.location_id == bed_id)
    ).all()
    return {
        "plan_id": plan_id,
        "bed_id": bed_id,
        "cells": [
            {
                "id": c.id,
                "col": c.col,
                "row": c.row,
                "species_ref": c.species_ref,
                "plant_id": c.plant_id,
                "crop_family": c.crop_family,
                "quantity": c.quantity,
                "notes": c.notes,
            }
            for c in cells
        ],
    }


@app.put("/plans/{plan_id}/beds/{bed_id}/cells")
def upsert_plan_cells(
    plan_id: str,
    bed_id: str,
    body: list[PlanCellIn],
    request: Request,
    session: Session = Depends(get_session),
):
    """Upsert plan cells for a bed (replace all cells for that bed in the plan)."""
    _require_admin_or_adult(request)
    # Remove existing cells for this bed in this plan
    existing = session.exec(
        select(PlanCell).where(PlanCell.plan_id == plan_id, PlanCell.location_id == bed_id)
    ).all()
    for e in existing:
        session.delete(e)

    # Insert new cells
    for cell_in in body:
        cell = PlanCell(
            plan_id=plan_id,
            location_id=bed_id,
            col=cell_in.col,
            row=cell_in.row,
            species_ref=cell_in.species_ref,
            plant_id=cell_in.plant_id,
            crop_family=cell_in.crop_family,
            quantity=cell_in.quantity,
            notes=cell_in.notes,
        )
        session.add(cell)

    session.commit()
    return {"plan_id": plan_id, "bed_id": bed_id, "cells_upserted": len(body)}


class AutoArrangeRequest(BaseModel):
    """Optional body for the auto-arrange endpoint."""

    species_refs: list[str] | None = None
    apply: bool = True


@app.post("/plans/{plan_id}/beds/{bed_id}/auto-arrange")
def auto_arrange_bed_endpoint(
    plan_id: str,
    bed_id: str,
    request: Request,
    body: AutoArrangeRequest | None = None,
    session: Session = Depends(get_session),
):
    """Auto-arrange crops in a bed: tall crops north, companions paired, antagonists separated.

    Accepts optional ``{"species_refs": [...], "apply": true}``.  When
    ``apply`` is true (the default) the arranged cells are persisted and the
    updated checks are returned alongside the placements.
    """
    _require_admin_or_adult(request)
    plan = session.get(GardenPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")

    existing = session.exec(
        select(PlanCell).where(PlanCell.plan_id == plan_id, PlanCell.location_id == bed_id)
    ).all()

    refs = list(body.species_refs) if body and body.species_refs else [
        c.species_ref for c in existing if c.species_ref
    ]
    if not refs:
        return {
            "plan_id": plan_id,
            "bed_id": bed_id,
            "placements": [],
            "checks": [],
            "warning_count": 0,
            "applied": False,
            "message": "No crops in bed",
        }

    placements = auto_arrange_bed(
        session, existing, bed_id, refs, plan=plan
    )
    applied = bool(body.apply) if body else True

    if applied:
        for cell in existing:
            session.delete(cell)
        for placement in placements:
            if placement.get("col", -1) < 0:
                continue
            session.add(PlanCell(
                plan_id=plan_id,
                location_id=bed_id,
                col=int(placement["col"]),
                row=int(placement["row"]),
                species_ref=placement.get("species_ref"),
                crop_family=placement.get("crop_family"),
                quantity=float(placement.get("quantity") or 1.0),
            ))
        session.commit()

    cells = session.exec(select(PlanCell).where(PlanCell.plan_id == plan_id)).all()
    checks = check_plan(session, plan, cells)

    return {
        "plan_id": plan_id,
        "bed_id": bed_id,
        "placements": placements,
        "checks": checks,
        "warning_count": len([c for c in checks if c.get("kind") != "companion"]),
        "applied": applied,
    }


@app.get("/plans/{plan_id}/checks")
def plan_checks(
    plan_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Run companion/antagonist/rotation checks across all beds in a plan."""
    _user(request)
    plan = session.get(GardenPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")

    cells = session.exec(select(PlanCell).where(PlanCell.plan_id == plan_id)).all()
    warnings = check_plan(session, plan, cells)

    return {
        "plan_id": plan_id,
        "checks": warnings,
        "warning_count": len([w for w in warnings if w.get("kind") != "companion"]),
    }


@app.get("/plans/{plan_id}/timeline")
def plan_timeline(
    plan_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Seasonal planting timeline with dated milestones per crop."""
    _user(request)
    plan = session.get(GardenPlan, plan_id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")

    profile = session.exec(select(GardenProfile)).first()
    spring_mmdd = profile.last_spring_frost_mmdd if profile else None
    fall_mmdd = profile.first_fall_frost_mmdd if profile else None

    cells = session.exec(select(PlanCell).where(PlanCell.plan_id == plan_id)).all()
    timeline: list[dict] = []
    for cell in cells:
        species = resolve_species(session, cell.species_ref) if cell.species_ref else None
        if not species:
            continue
        milestones = planting_milestones(species, spring_mmdd, fall_mmdd)
        timeline.append({
            "cell_id": cell.id,
            "col": cell.col,
            "row": cell.row,
            "species_ref": cell.species_ref,
            "common_name": species.get("common_name", cell.species_ref),
            "category": species.get("category", ""),
            "milestones": milestones,
        })

    # Sort by first milestone date
    timeline.sort(
        key=lambda t: mmdd_sort_key(
            t["milestones"][0]["mmdd"] if t["milestones"] else None
        )
    )
    return {
        "plan_id": plan_id,
        "plan_name": plan.name,
        "season": plan.season,
        "year": plan.year,
        "spring_frost_mmdd": spring_mmdd,
        "first_fall_frost_mmdd": fall_mmdd,
        "timeline": timeline,
    }


@app.get("/planner/sizing")
async def planner_sizing(
    request: Request,
    mode: str = Query("fresh_only", description="fresh_only | fresh_plus_preserving | pantry_goals"),
    family_size: int | None = Query(None, ge=1, description="Override family size"),
    species_refs: str = Query("", description="Comma-separated species_refs"),
    session: Session = Depends(get_session),
):
    """Simple mode sizing calculator: plant counts & sq ft per crop."""
    _user(request)
    fs = family_size or await household.family_size(_family_override(session))
    refs = [c.strip() for c in species_refs.split(",") if c.strip()] if species_refs else []
    results = simple_sizing(session, fs, mode, refs)
    return {
        "mode": mode,
        "family_size": fs,
        "crops": results,
        "total_sqft": round(sum(c["sqft"] for c in results), 1),
        "total_plants": sum(c["plant_count"] for c in results),
    }


# --------------------------------------------------------------------------- Phase 6: harvest forecast, preservation & pantry


@app.get("/harvest/forecast")
async def harvest_forecast(
    request: Request,
    days: int = Query(28, ge=1, le=120, description="Rolling window of days to look ahead"),
    session: Session = Depends(get_session),
):
    """Coming Ready Soon: maturity forecast, refined with growing degree days.

    Weather is an optional extra: when the forecast is unavailable the estimate
    is plain ``planted_date + days_to_maturity`` and every item says
    ``gdd_adjusted: false``.
    """
    _user(request)
    forecast = await weather.forecast()
    return pantry.compute_harvest_forecast(session, days=days, daily=(forecast or {}).get("daily"))


@app.get("/preservation/advice")
async def preservation_advice(
    request: Request,
    days: int = Query(28, ge=1, le=120, description="Forecast window used for prep timing"),
    session: Session = Depends(get_session),
):
    """Methods per growing crop, USDA safety callouts, combos and the prep checklist."""
    _user(request)
    weather_data = await weather.forecast()
    forecast = pantry.compute_harvest_forecast(session, days=days, daily=(weather_data or {}).get("daily"))
    return pantry.build_preservation_advice(session, forecast=forecast)


@app.get("/pantry-batches")
def list_pantry_batches(
    request: Request,
    goal_id: str | None = Query(None, description="Only batches counting towards this goal"),
    include_empty: bool = Query(False, description="Include batches with nothing left"),
    session: Session = Depends(get_session),
):
    """The pantry shelf, with use-first flags and per-goal progress."""
    _user(request)
    return pantry.build_pantry_view(session, goal_id=goal_id, include_empty=include_empty)


@app.post("/pantry-batches", status_code=201)
def create_pantry_batch(
    body: PantryBatchIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Log a preserved batch (adults and admins)."""
    user = _user(request)
    _require_admin_or_adult(request)
    batch_date = body.batch_date or _today_iso()
    _validate_iso_date("batch_date", batch_date)
    use_by = body.use_by_date or pantry.suggest_use_by(batch_date, body.method)
    if use_by:
        _validate_iso_date("use_by_date", use_by)
    qty_remaining = body.qty_initial if body.qty_remaining is None else body.qty_remaining
    row = PantryBatch(
        goal_id=body.goal_id,
        label=body.label,
        method=body.method,
        batch_date=batch_date,
        qty_initial=body.qty_initial,
        qty_remaining=qty_remaining,
        unit=body.unit,
        storage_location=body.storage_location,
        use_by_date=use_by,
        logged_by=user,
        notes=body.notes,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    data = PantryBatchOut.model_validate(row).model_dump()
    data["method_label"] = pantry.method_label(row.method)
    return data


@app.patch("/pantry-batches/{batch_id}")
def patch_pantry_batch(
    batch_id: str,
    body: PantryBatchPatch,
    request: Request,
    session: Session = Depends(get_session),
):
    """Edit a batch (adults and admins)."""
    _user(request)
    _require_admin_or_adult(request)
    row = session.get(PantryBatch, batch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Pantry batch not found")
    fields = body.model_dump(exclude_unset=True)
    if fields.get("batch_date"):
        _validate_iso_date("batch_date", fields["batch_date"])
    if fields.get("use_by_date"):
        _validate_iso_date("use_by_date", fields["use_by_date"])
    for key, value in fields.items():
        if key == "qty_remaining" and value is None:
            continue
        setattr(row, key, value)
    if row.qty_remaining > row.qty_initial:
        row.qty_initial = row.qty_remaining
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    data = PantryBatchOut.model_validate(row).model_dump()
    data["method_label"] = pantry.method_label(row.method)
    return data


@app.post("/pantry-batches/{batch_id}/use")
def use_pantry_batch(
    batch_id: str,
    request: Request,
    body: PantryBatchUseIn | None = None,
    session: Session = Depends(get_session),
):
    """Take something out of the pantry (every family role, children included)."""
    user = _user(request)
    row = session.get(PantryBatch, batch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Pantry batch not found")
    used = body.qty_used if body is not None else 1.0
    row.qty_remaining = max(0.0, round(row.qty_remaining - used, 3))
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    data = PantryBatchOut.model_validate(row).model_dump()
    data.update(pantry.batch_flags(row, today=clock.today()))
    data["method_label"] = pantry.method_label(row.method)
    data["used_by"] = user
    data["qty_used"] = used
    return data


@app.delete("/pantry-batches/{batch_id}", status_code=204)
def delete_pantry_batch(
    batch_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Delete a batch (adults and admins)."""
    _user(request)
    _require_admin_or_adult(request)
    row = session.get(PantryBatch, batch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Pantry batch not found")
    session.delete(row)
    session.commit()
    return JSONResponse(status_code=204, content=None)


# --------------------------------------------------------------------------- Herbal Batches


@app.get("/herbal-batches")
def list_herbal_batches(
    request: Request,
    herb_key: str | None = Query(None, description="Filter by herb key"),
    include_empty: bool = Query(False, description="Include batches with nothing left"),
    session: Session = Depends(get_session),
):
    """List stored herbal preparation batches."""
    _user(request)

    statement = select(herbal_guide.HerbalBatch)
    if herb_key:
        statement = statement.where(herbal_guide.HerbalBatch.herb_key == herb_key)
    if not include_empty:
        statement = statement.where(herbal_guide.HerbalBatch.qty_remaining > 0)
    batches = session.exec(statement).all()
    return [herbal_guide.HerbalBatchOut.model_validate(b).model_dump() for b in batches]


VALID_HERBAL_METHODS = frozenset({"tea", "tincture", "syrup", "infused_oil", "salve", "oxymel", "glycerite", "dried"})

MAX_QTY = 1_000_000.0


def _validate_herbal_batch_in(body: herbal_guide.HerbalBatchIn, is_patch: bool = False) -> None:
    """Validate herbal batch input, raising HTTPException(400) with a clear message."""
    if not is_patch:
        if not body.label or not body.label.strip():
            raise HTTPException(status_code=400, detail="Label is required")
        if not body.unit or not body.unit.strip():
            raise HTTPException(status_code=400, detail="Unit is required")
        if body.method not in VALID_HERBAL_METHODS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid method '{body.method}'. Must be one of: {', '.join(sorted(VALID_HERBAL_METHODS))}",
            )
    else:
        if body.method is not None and body.method not in VALID_HERBAL_METHODS:
            raise HTTPException(
                status_code=400,
                detail=f"Invalid method '{body.method}'. Must be one of: {', '.join(sorted(VALID_HERBAL_METHODS))}",
            )
        # For PATCH, reject blank required fields (NOT NULL columns)
        # These fields cannot be cleared to empty/None
        if body.label is not None and not body.label.strip():
            raise HTTPException(status_code=400, detail="Label cannot be blank")
        if body.unit is not None and not body.unit.strip():
            raise HTTPException(status_code=400, detail="Unit cannot be blank")
        if body.batch_date is not None and not body.batch_date.strip():
            raise HTTPException(status_code=400, detail="Batch date cannot be blank")
        if body.herb_key is not None and not body.herb_key.strip():
            raise HTTPException(status_code=400, detail="Herb key cannot be blank")

    # Validate quantities
    for field_name, value in [
        ("qty_initial", body.qty_initial),
        ("qty_remaining", body.qty_remaining),
    ]:
        if value is None:
            continue
        if not isinstance(value, (int, float)):
            raise HTTPException(status_code=400, detail=f"{field_name} must be a number")
        if math.isnan(value) or math.isinf(value):
            raise HTTPException(status_code=400, detail=f"{field_name} must be a finite number")
        if value < 0:
            raise HTTPException(status_code=400, detail=f"{field_name} must be non-negative")
        if value > MAX_QTY:
            raise HTTPException(status_code=400, detail=f"{field_name} exceeds maximum allowed ({MAX_QTY})")

    # For create, qty_initial must be positive
    if not is_patch and body.qty_initial <= 0:
        raise HTTPException(status_code=400, detail="qty_initial must be positive")

    # Validate string lengths (beyond model max_length for clearer messages)
    if body.label is not None and len(body.label) > 120:
        raise HTTPException(status_code=400, detail="Label must be at most 120 characters")
    if body.unit is not None and len(body.unit) > 32:
        raise HTTPException(status_code=400, detail="Unit must be at most 32 characters")
    if body.storage_location is not None and len(body.storage_location) > 120:
        raise HTTPException(status_code=400, detail="Storage location must be at most 120 characters")
    if body.notes is not None and len(body.notes) > 1000:
        raise HTTPException(status_code=400, detail="Notes must be at most 1000 characters")
    if body.herb_key is not None and len(body.herb_key) > 120:
        raise HTTPException(status_code=400, detail="Herb key must be at most 120 characters")


@app.post("/herbal-batches", status_code=201)
def create_herbal_batch(
    body: herbal_guide.HerbalBatchIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Log a herbal preparation batch (adults and admins)."""
    _user(request)
    _require_admin_or_adult(request)

    _validate_herbal_batch_in(body, is_patch=False)

    batch_date = body.batch_date or _today_iso()
    _validate_iso_date("batch_date", batch_date)
    use_by = body.use_by_date
    if use_by:
        _validate_iso_date("use_by_date", use_by)
    qty_remaining = body.qty_initial if body.qty_remaining is None else body.qty_remaining
    row = herbal_guide.HerbalBatch(
        herb_key=body.herb_key or "",
        label=body.label.strip(),
        method=body.method,
        batch_date=batch_date,
        qty_initial=body.qty_initial,
        qty_remaining=qty_remaining,
        unit=body.unit.strip(),
        storage_location=body.storage_location.strip() if body.storage_location else None,
        use_by_date=use_by,
        notes=body.notes.strip() if body.notes else None,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return herbal_guide.HerbalBatchOut.model_validate(row).model_dump()


@app.patch("/herbal-batches/{batch_id}")
def patch_herbal_batch(
    batch_id: str,
    body: herbal_guide.HerbalBatchPatch,
    request: Request,
    session: Session = Depends(get_session),
):
    """Edit a herbal batch (adults and admins)."""
    _user(request)
    _require_admin_or_adult(request)

    _validate_herbal_batch_in(body, is_patch=True)

    row = session.get(herbal_guide.HerbalBatch, batch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Herbal batch not found")
    fields = body.model_dump(exclude_unset=True)
    if fields.get("batch_date"):
        _validate_iso_date("batch_date", fields["batch_date"])
    if fields.get("use_by_date"):
        _validate_iso_date("use_by_date", fields["use_by_date"])
    for key, value in fields.items():
        if key == "qty_remaining" and value is None:
            continue
        if isinstance(value, str):
            stripped = value.strip()
            # Only nullable fields can be cleared to None; required fields were validated as non-blank
            if stripped == "":
                # Nullable fields: storage_location, use_by_date, notes
                if key in ("storage_location", "use_by_date", "notes"):
                    value = None
                else:
                    # Required field - validation already caught this, but keep existing value as safety
                    continue
            else:
                value = stripped
        setattr(row, key, value)
    if row.qty_remaining > row.qty_initial:
        row.qty_initial = row.qty_remaining
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    return herbal_guide.HerbalBatchOut.model_validate(row).model_dump()


@app.post("/herbal-batches/{batch_id}/use")
def use_herbal_batch(
    batch_id: str,
    request: Request,
    body: herbal_guide.HerbalBatchUseIn | None = None,
    session: Session = Depends(get_session),
):
    """Use some of a herbal batch (every family role, children included)."""
    _user(request)

    row = session.get(herbal_guide.HerbalBatch, batch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Herbal batch not found")
    used = body.qty_used if body is not None else 1.0
    if not isinstance(used, (int, float)) or math.isnan(used) or math.isinf(used):
        raise HTTPException(status_code=400, detail="qty_used must be a finite number")
    if used < 0:
        raise HTTPException(status_code=400, detail="qty_used must be non-negative")
    if used > MAX_QTY:
        raise HTTPException(status_code=400, detail=f"qty_used exceeds maximum allowed ({MAX_QTY})")
    if used == 0:
        # Allow but don't change anything
        data = herbal_guide.HerbalBatchOut.model_validate(row).model_dump()
        data["used_by"] = _user(request)
        data["qty_used"] = 0
        return data
    row.qty_remaining = max(0.0, round(row.qty_remaining - used, 3))
    row.updated_at = utcnow()
    session.commit()
    session.refresh(row)
    data = herbal_guide.HerbalBatchOut.model_validate(row).model_dump()
    data["used_by"] = _user(request)
    data["qty_used"] = used
    return data


@app.delete("/herbal-batches/{batch_id}", status_code=204)
def delete_herbal_batch(
    batch_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Delete a herbal batch (adults and admins)."""
    _user(request)
    _require_admin_or_adult(request)

    row = session.get(herbal_guide.HerbalBatch, batch_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Herbal batch not found")
    session.delete(row)
    session.commit()
    return JSONResponse(status_code=204, content=None)


# --------------------------------------------------------------------------- Herbal Guide (catalog, harvest windows, remedy suggestions)


@app.get("/herbal/catalog")
def herbal_catalog(
    request: Request,
):
    """Full herbal remedy catalog."""
    _user(request)
    return herbal_guide.catalog()


@app.get("/herbal/herbs/{key}")
def herbal_herb_get(
    key: str,
    request: Request,
):
    """One herb's entry from the catalog."""
    _user(request)
    herb = herbal_guide.herb_info(key)
    if herb is None:
        raise HTTPException(status_code=404, detail="Herb not found")
    return herb


@app.get("/herbal/harvest-windows")
def herbal_harvest_windows(
    request: Request,
    herb_keys: list[str] = Query(None, description="Specific herb keys; omit for all"),
):
    """Harvest-window status for one or more herbs."""
    _user(request)
    return herbal_guide.harvest_windows_for_herbs(herb_keys)


@app.get("/herbal/seed-suggestions")
def herbal_seed_suggestions(
    request: Request,
):
    """Herb seed suggestions from the catalog."""
    _user(request)
    return herbal_guide.seed_suggestions()


@app.get("/herbal/preparation-methods")
def herbal_preparation_methods(
    request: Request,
):
    """Preparation method descriptions from the catalog."""
    _user(request)
    return herbal_guide.preparation_methods()


@app.get("/herbal/remedies/suggest")
def herbal_remedies_suggest(
    request: Request,
    max_results: int = Query(10, ge=1, le=50),
    include_stored: bool = Query(True),
    session: Session = Depends(get_session),
):
    """Suggest remedies the household can make with what they have."""
    _user(request)
    return herbal_guide.suggest_remedies(session, max_results=max_results, include_stored=include_stored)


# --------------------------------------------------------------------------- Phase 7: photos, journal & name resolution

PHOTO_KINDS = frozenset({"progress", "id", "diagnosis"})
#: A thumbnail is a small JPEG the caller already made; this is the ceiling.
MAX_THUMB_BYTES = 256 * 1024


def _thumbs_dir() -> FilePath:
    """Where local thumbnails live: beside the database, or ``GARDEN_THUMB_DIR``."""
    override = os.getenv("GARDEN_THUMB_DIR")
    if override:
        return FilePath(override)
    url = _database_url()
    if url.startswith("sqlite:///"):
        return FilePath(url[len("sqlite:///"):]).parent / "thumbs"
    return FilePath("/data/thumbs")


def _normalize_target(text: str) -> str:
    """A spoken or typed name, reduced to what a person meant ("the Monty!" -> monty)."""
    words = [w for w in re.split(r"[^a-z0-9']+", (text or "").lower()) if w]
    words = [w for w in words if w not in ("the", "a", "an", "my", "our")]
    return " ".join(words)


def _singular(word: str) -> str:
    """A spoken plural, back to the word species names use (tomatoes -> tomato)."""
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("es") and len(word) > 4:
        return word[:-2]
    if word.endswith("s") and len(word) > 3:
        return word[:-1]
    return word


def _match_rank(needle: str, candidate: str | None, *, whole: bool = False) -> int | None:
    """0 exact, 1 prefix, 2 substring, None when it does not match at all.

    Spoken plurals match (\"tomatoes\" finds Roma Tomato), and a phrase that
    *contains* the candidate matches too (\"kitchen herbs\" finds the Kitchen).

    ``whole`` is the voice fast path's mode: every word of the phrase must be part
    of the name, matched as whole words. "bedroom" finds the Bedroom and
    "tomatoes" finds Roma Tomato, but "the plants in the bedroom at 6" finds
    nothing, and "hair" does not find a Maidenhair Fern.
    """
    if not needle or not candidate:
        return None
    value = _normalize_target(candidate)
    if not value:
        return None
    words = needle.split()
    forms = {needle, " ".join([*words[:-1], _singular(words[-1])])} if words else {needle}
    if whole:
        padded = f" {value} "
        for form in forms:
            if value == form:
                return 0
            if padded.startswith(f" {form} "):
                return 1
            if f" {form} " in padded:
                return 2
        return None
    for form in forms:
        if value == form:
            return 0
        if value.startswith(form):
            return 1
        if form in value:
            return 2
    if value in needle:
        return 2
    return None


def _plant_summary(row: Plant, species: dict | None, location_name: str | None) -> dict:
    return {
        "plant_id": row.id,
        "nickname": row.nickname,
        "common_name": (species or {}).get("common_name"),
        "scientific_name": (species or {}).get("scientific_name"),
        "species_ref": row.species_ref,
        "category": row.category,
        "location_id": row.location_id,
        "location_name": location_name,
        "assigned_to": row.assigned_to,
    }


@app.get("/plants/{plant_id}/photos")
def list_plant_photos(
    plant_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """A plant's growth journal, newest first (every family role may read it)."""
    _user(request)
    if session.get(Plant, plant_id) is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    rows = session.exec(
        select(PlantPhoto)
        .where(PlantPhoto.plant_id == plant_id)
        .order_by(PlantPhoto.taken_at.desc(), PlantPhoto.created_at.desc())
    ).all()
    return {
        "plant_id": plant_id,
        "count": len(rows),
        "photos": [PlantPhotoOut.model_validate(row).model_dump() for row in rows],
    }


@app.post("/plants/{plant_id}/photos", status_code=201)
def create_plant_photo(
    plant_id: str,
    body: PlantPhotoIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Add a photo to a plant's timeline (everyone: it is the family's journal)."""
    user = _user(request)
    if session.get(Plant, plant_id) is None:
        raise HTTPException(status_code=404, detail="Plant not found")
    kind = (body.kind or "progress").strip().lower()
    if kind not in PHOTO_KINDS:
        raise HTTPException(
            status_code=400,
            detail=f"kind must be one of {', '.join(sorted(PHOTO_KINDS))}.",
        )
    if body.taken_at:
        _validate_iso_date("taken_at", body.taken_at)

    row = PlantPhoto(
        plant_id=plant_id,
        nextcloud_path=body.nextcloud_path,
        taken_at=body.taken_at or utcnow(),
        taken_by=user,
        kind=kind,
        ai_summary_json=body.ai_summary_json,
        notes=body.notes,
    )
    if body.thumb_base64:
        try:
            raw = base64.b64decode(body.thumb_base64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=400, detail="thumb_base64 is not valid base64.") from None
        if len(raw) > MAX_THUMB_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"The thumbnail is larger than {MAX_THUMB_BYTES // 1024} KB.",
            )
        if not (raw.startswith(b"\xff\xd8") or raw.startswith(b"\x89PNG")):
            raise HTTPException(status_code=400, detail="The thumbnail must be a JPEG or PNG image.")
        folder = _thumbs_dir()
        folder.mkdir(parents=True, exist_ok=True)
        # The extension has to match the bytes: the thumb route sets the
        # Content-Type from it, and a PNG labelled .jpg is a corrupt image.
        name = f"{row.id}.png" if raw.startswith(b"\x89PNG") else f"{row.id}.jpg"
        (folder / name).write_bytes(raw)
        row.thumb_path = name

    session.add(row)
    session.commit()
    session.refresh(row)
    return PlantPhotoOut.model_validate(row).model_dump()


@app.get("/plants/{plant_id}/photos/{photo_id}/thumb")
def plant_photo_thumb(
    plant_id: str,
    photo_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """The cached local thumbnail, so the journal loads without Nextcloud."""
    _user(request)
    row = session.get(PlantPhoto, photo_id)
    if row is None or row.plant_id != plant_id or not row.thumb_path:
        raise HTTPException(status_code=404, detail="No thumbnail for this photo")
    path = _thumbs_dir() / row.thumb_path
    if not path.is_file():
        raise HTTPException(status_code=404, detail="No thumbnail for this photo")
    media = "image/png" if row.thumb_path.endswith(".png") else "image/jpeg"
    return Response(content=path.read_bytes(), media_type=media, headers={"Cache-Control": "private, max-age=86400"})


@app.delete("/plants/{plant_id}/photos/{photo_id}", status_code=204)
def delete_plant_photo(
    plant_id: str,
    photo_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Remove a photo: whoever took it, or any adult/admin (everyone's journal, guarded)."""
    user = _user(request)
    row = session.get(PlantPhoto, photo_id)
    if row is None or row.plant_id != plant_id:
        raise HTTPException(status_code=404, detail="Photo not found")
    if (row.taken_by or "").lower() != user and not (_role(request) in ADULT_ROLES or _is_admin(request)):
        raise HTTPException(status_code=403, detail="Only the person who took the photo, or adults/admins, may delete it.")
    if row.thumb_path:
        with suppress(OSError):
            (_thumbs_dir() / row.thumb_path).unlink()
    session.delete(row)
    session.commit()
    return JSONResponse(status_code=204, content=None)


# --------------------------------------------------------------------------- Home Hub hardware (Phase 8)

#: A wall-clock time the grow-light schedule accepts.
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _require_binding_target(session: Session, target_kind: str, target_id: str) -> None:
    """A binding must point at a plant or a bed that exists."""
    if target_kind not in ("plant", "location"):
        raise HTTPException(status_code=400, detail="target_kind must be 'plant' or 'location'")
    model = Plant if target_kind == "plant" else Location
    if session.get(model, target_id) is None:
        label = "Plant" if target_kind == "plant" else "Location"
        raise HTTPException(status_code=404, detail=f"{label} not found")


#: Binding columns that may be cleared (everything but the numbers/booleans).
_CLEARABLE_BINDING_FIELDS = (
    "moisture_entity_id", "temperature_entity_id", "humidity_entity_id",
    "lux_entity_id", "grow_light_entity_id", "grow_light_on_time",
    "grow_light_off_time", "valve_entity_id", "nfc_tag_id",
)


def _normalize_clears(fields: dict) -> dict:
    """Turn "" into None on the fields that can be unbound.

    The pickers send an empty string for "not bound"; storing "" would look like
    a binding to an entity called nothing.
    """
    out = dict(fields)
    for key in _CLEARABLE_BINDING_FIELDS:
        if key in out and out[key] == "":
            out[key] = None
    return out


def _validate_binding_fields(fields: dict) -> dict:
    """Every safety cap, checked before anything is stored.

    Refusing an impossible binding here means the valve runner never has to guess
    what a ``max_run_minutes`` of 0 meant.
    """
    mode = fields.get("valve_mode")
    if mode is not None and mode not in VALVE_MODES:
        raise HTTPException(
            status_code=400,
            detail=f"valve_mode must be one of {', '.join(VALVE_MODES)}",
        )
    minutes = fields.get("max_run_minutes")
    if minutes is not None and not 1 <= int(minutes) <= MAX_RUN_MINUTES_LIMIT:
        raise HTTPException(
            status_code=400, detail=f"max_run_minutes must be between 1 and {MAX_RUN_MINUTES_LIMIT}"
        )
    runs = fields.get("daily_max_runs")
    if runs is not None and not 1 <= int(runs) <= MAX_DAILY_RUNS_LIMIT:
        raise HTTPException(
            status_code=400, detail=f"daily_max_runs must be between 1 and {MAX_DAILY_RUNS_LIMIT}"
        )
    threshold = fields.get("moisture_threshold_pct")
    if threshold is not None and not 5.0 <= float(threshold) <= 80.0:
        raise HTTPException(status_code=400, detail="moisture_threshold_pct must be between 5 and 80")
    for key in ("grow_light_on_time", "grow_light_off_time"):
        value = fields.get(key)
        if value and not _HHMM.match(str(value)):
            raise HTTPException(status_code=400, detail=f"{key} must be HH:MM")
    return fields


#: Which discovered bucket each bound entity must come from.
_BINDING_BUCKETS = {
    "valve_entity_id": ("valves", "a valve (valve.*, or a switch named for watering)"),
    "grow_light_entity_id": ("grow_lights", "a grow light (a light or switch named for growing)"),
    "moisture_entity_id": ("moisture_sensors", "a soil moisture sensor"),
    "temperature_entity_id": ("temperature_sensors", "a temperature sensor"),
    "humidity_entity_id": ("humidity_sensors", "a humidity sensor"),
    "lux_entity_id": ("lux_sensors", "a light-level sensor"),
}


async def _check_bound_entities(fields: dict) -> None:
    """Every entity being bound must be one Home Hub reports as that kind.

    A light bound as a valve would be "opened" for 30 minutes; a temperature
    sensor bound as moisture would trigger the dry-soil watering. With the hub
    unreachable nothing can be checked, so nothing new is bound (503).
    """
    wanted = {key: value for key, value in fields.items() if key in _BINDING_BUCKETS and value}
    if not wanted:
        return
    found = await hardware.discover_hardware(fresh=True)
    if not found.get("available"):
        raise HTTPException(
            status_code=503,
            detail="Home Hub is not answering, so the device cannot be checked. Try again shortly.",
        )
    for key, entity_id in wanted.items():
        bucket, what = _BINDING_BUCKETS[key]
        if entity_id not in {row.get("entity_id") for row in found.get(bucket) or []}:
            raise HTTPException(status_code=400, detail=f"{entity_id} is not {what} in Home Hub.")


def _binding_target_name(session: Session, binding: HomeHubBinding) -> str | None:
    if binding.target_kind == "plant":
        plant = session.get(Plant, binding.target_id)
        return (plant.nickname or plant.species_ref) if plant else None
    location = session.get(Location, binding.target_id)
    return location.name if location else None


def _binding_out(
    session: Session,
    binding: HomeHubBinding,
    *,
    snapshot: dict | None = None,
    runs: int | None = None,
) -> dict:
    """A binding as the UI reads it: the ids, the caps, the readings, the count."""
    out = HomeHubBindingOut(**binding.model_dump())
    out.target_name = _binding_target_name(session, binding)
    out.readings = snapshot or {}
    out.runs_today = hardware.runs_today(session, binding) if runs is None else runs
    return out.model_dump()


@app.get("/hardware/discover")
async def discover_hardware(
    request: Request,
    fresh: bool = Query(False, description="Skip the short cache and ask Home Hub again"),
):
    """What garden hardware Home Hub has, and whether there is any at all."""
    _user(request)
    return await hardware.discover_hardware(fresh=fresh)


@app.get("/bindings")
async def list_bindings(
    request: Request,
    plant_id: str | None = Query(None),
    location_id: str | None = Query(None),
    session: Session = Depends(get_session),
):
    """Bindings, each with its live readings and today's valve runs.

    A plant's bindings include its room's, so a card can show the moisture of the
    bed the pot stands in without a second round-trip.
    """
    _user(request)
    wanted: list[tuple[str, str]] = []
    if plant_id:
        wanted.append(("plant", plant_id))
        plant = session.get(Plant, plant_id)
        if plant is not None and plant.location_id:
            wanted.append(("location", plant.location_id))
    elif location_id:
        wanted.append(("location", location_id))

    rows = session.exec(select(HomeHubBinding).order_by(HomeHubBinding.created_at)).all()
    if wanted:
        rows = [row for row in rows if (row.target_kind, row.target_id) in wanted]
        rows.sort(key=lambda row: wanted.index((row.target_kind, row.target_id)))

    states = await hardware.state_map() if rows and hardware.enabled() else {}
    return {
        "count": len(rows),
        "bindings": [
            _binding_out(session, row, snapshot=hardware.snapshot_from(row, states))
            for row in rows
        ],
    }


@app.put("/bindings/{target_kind}/{target_id}")
async def upsert_binding(
    target_kind: str,
    target_id: str,
    body: HomeHubBindingIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Create or update a plant's or bed's hardware binding (parents/admins)."""
    _require_parent_or_admin(request)
    _require_binding_target(session, target_kind, target_id)
    # ``exclude_unset`` only: a field sent as "" or null is a request to clear
    # it. ``exclude_none`` made an individual sensor, valve or tag impossible
    # to unbind.
    raw_fields = body.model_dump(exclude_unset=True)
    fields = _validate_binding_fields(_normalize_clears(raw_fields))
    await _check_bound_entities(fields)

    binding = session.exec(
        select(HomeHubBinding).where(
            HomeHubBinding.target_kind == target_kind, HomeHubBinding.target_id == target_id
        )
    ).first()
    if binding is None:
        binding = HomeHubBinding(target_kind=target_kind, target_id=target_id)
    for key, value in fields.items():
        setattr(binding, key, value)

    if binding.grow_light_enabled and not (
        binding.grow_light_entity_id and binding.grow_light_on_time and binding.grow_light_off_time
    ):
        raise HTTPException(
            status_code=400,
            detail="A grow-light schedule needs an entity, an on time and an off time",
        )
    if binding.nfc_tag_id:
        clash = session.exec(
            select(HomeHubBinding).where(
                HomeHubBinding.nfc_tag_id == binding.nfc_tag_id,
                HomeHubBinding.id != binding.id,
            )
        ).first()
        if clash is not None:
            raise HTTPException(
                status_code=409,
                detail=f"That tag is already linked to {_binding_target_name(session, clash) or 'another target'}",
            )

    binding.updated_at = utcnow()
    session.add(binding)
    session.commit()
    session.refresh(binding)
    return _binding_out(session, binding, snapshot=await hardware.read_binding_snapshot(binding))


@app.delete("/bindings/{target_kind}/{target_id}")
async def delete_binding(
    target_kind: str,
    target_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Remove a binding -- closing a valve it left open first (parents/admins)."""
    _require_parent_or_admin(request)
    binding = session.exec(
        select(HomeHubBinding).where(
            HomeHubBinding.target_kind == target_kind, HomeHubBinding.target_id == target_id
        )
    ).first()
    if binding is None:
        raise HTTPException(status_code=404, detail="No binding for that target")
    if hardware.active_run(binding):
        try:
            await hardware.stop_valve(session, binding)
        except hardware.HardwareBlocked as exc:
            raise HTTPException(status_code=exc.status, detail=exc.reason) from None
    session.delete(binding)
    session.commit()
    return JSONResponse(status_code=204, content=None)


async def _binding_place(session: Session, binding: HomeHubBinding):
    """The place a binding waters: the bed itself, or the plant's bed."""
    if binding.target_kind == "location":
        return await _place(session, binding.target_id)
    plant = session.get(Plant, binding.target_id)
    return await _place(session, plant.location_id) if plant and plant.location_id else None


def _bookkeep_valve_water(
    session: Session,
    binding: HomeHubBinding,
    result: dict,
    *,
    performed_by: str,
) -> dict:
    """Record what a valve run actually watered, through the normal care path.

    A tap on Run and the opt-in dry-soil trigger both land here, so a valve
    watering looks exactly like a hand watering: one care log per plant, the due
    date pushed forward, the Skylight chore mirrored.
    """
    minutes = int(result.get("minutes") or 0)
    readings = result.get("readings")
    if binding.target_kind == "plant":
        plant = session.get(Plant, binding.target_id)
        if plant is not None:
            log_row, rule = _record_care(
                session,
                plant,
                action="water",
                source="homehub_valve",
                performed_by=performed_by,
                notes=f"irrigation valve: {minutes} min",
                sensor_snapshot=readings,
            )
            result["care_log_id"] = log_row.id
            result["next_due_at"] = rule.next_due_at if rule else None
    else:
        location = session.get(Location, binding.target_id)
        watered = _water_location_plants(
            session,
            loc_id=binding.target_id,
            location_name=location.name if location else binding.target_id,
            performed_by=performed_by,
            source="homehub_valve",
            due_only=False,
            notes_prefix="irrigation valve",
            sensor_snapshot=readings,
        )
        result["watered_count"] = len(watered)
    return result


def _auto_water_bookkeeping(session: Session, binding: HomeHubBinding, result: dict) -> None:
    """The background auto-water callback: the same bookkeeping, one implementation."""
    _bookkeep_valve_water(session, binding, result, performed_by="jarvis-auto")


@app.post("/bindings/{binding_id}/valve/run")
async def run_binding_valve(
    binding_id: str,
    body: ValveRunIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Open a bound valve, guarded by every cap (parents/admins)."""
    user = _user(request)
    _require_parent_or_admin(request)
    binding = session.get(HomeHubBinding, binding_id)
    if binding is None:
        raise HTTPException(status_code=404, detail="Binding not found")

    profile = session.get(GardenProfile, "household")
    location = await _binding_place(session, binding)
    try:
        result = await hardware.run_valve(
            session,
            binding,
            performed_by=user,
            minutes=body.minutes,
            override_rain=body.override_rain,
            profile=profile,
            location=location,
        )
    except hardware.HardwareBlocked as exc:
        raise HTTPException(status_code=exc.status, detail=exc.reason) from None

    return _bookkeep_valve_water(session, binding, result, performed_by=user)


@app.post("/bindings/{binding_id}/valve/stop")
async def stop_binding_valve(
    binding_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Close a bound valve now (parents/admins)."""
    _require_parent_or_admin(request)
    binding = session.get(HomeHubBinding, binding_id)
    if binding is None:
        raise HTTPException(status_code=404, detail="Binding not found")
    try:
        return await hardware.stop_valve(session, binding)
    except hardware.HardwareBlocked as exc:
        raise HTTPException(status_code=exc.status, detail=exc.reason) from None


@app.get("/tags/{tag_id}")
async def scan_tag(tag_id: str, request: Request, session: Session = Depends(get_session)):
    """Scan an NFC/QR tag: which plant or bed is it, and what is owed (every role)."""
    _user(request)
    try:
        return await hardware.resolve_tag(session, tag_id)
    except hardware.HardwareBlocked as exc:
        raise HTTPException(status_code=exc.status, detail=exc.reason) from None


# ========================= Phase 9: Seed Packet Vault, Reviews & Prices =========================


class SeedImportUrlIn(BaseModel):
    url: str
    use_llm: bool = True


class SeedImportPasteIn(BaseModel):
    text: str


class CartOptimizeIn(BaseModel):
    species_keys: list[str]
    kind: str | None = None


def _packet_out(row: SeedPacket) -> dict[str, Any]:
    pct, status = seed_retailer.compute_viability_estimate(
        species_ref=row.species_ref,
        lot_year=row.lot_year,
        viability_test_pct=row.viability_test_pct,
        viability_tested_at=row.viability_tested_at,
    )
    out = SeedPacketOut.model_validate(row).model_dump()
    out["viability_estimate_pct"] = pct
    out["viability_status"] = status
    return out


@app.post("/seed-packets/import/url")
async def import_seed_packet_url(body: SeedImportUrlIn, request: Request):
    """Extract a reviewable seed packet draft from an allowlisted retailer URL (never auto-saves)."""
    _user(request)
    try:
        if "rareseeds.com" in body.url.lower():
            draft = await seed_retailer.extract_rareseeds(body.url)
        else:
            draft = await seed_retailer.extract_from_url(body.url, use_llm=body.use_llm)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"draft": draft, "auto_saved": False}


@app.post("/seed-packets/import/paste")
def import_seed_packet_paste(body: SeedImportPasteIn, request: Request):
    """Parse pasted seed-packet or OCR text into a reviewable draft (never auto-saves)."""
    _user(request)
    if not body.text or not body.text.strip():
        raise HTTPException(status_code=422, detail="text is required")
    return {"draft": seed_retailer.parse_paste_text(body.text), "auto_saved": False}


@app.get("/seed-packets")
def list_seed_packets(
    request: Request,
    species_ref: str | None = None,
    retailer: str | None = None,
    wishlisted: bool | None = None,
    source: str | None = None,
    session: Session = Depends(get_session),
):
    """List household seed packets with species-aware viability estimates."""
    _user(request)
    query = select(SeedPacket)
    if species_ref:
        query = query.where(SeedPacket.species_ref == species_ref.strip().lower())
    if retailer:
        query = query.where(SeedPacket.retailer == retailer.strip().lower())
    if wishlisted is not None:
        query = query.where(SeedPacket.wishlisted == wishlisted)
    if source:
        query = query.where(SeedPacket.source == source.strip().lower())
    rows = session.exec(query.order_by(SeedPacket.updated_at.desc())).all()
    packets = [_packet_out(r) for r in rows]
    return {"packets": packets, "count": len(packets)}


@app.post("/seed-packets", status_code=201)
def create_seed_packet(
    body: SeedPacketIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Create a seed packet after user review (auto-increments generation for home-saved lineage)."""
    actor = _user(request)
    cultivar = (body.cultivar_name or "").strip()
    if not cultivar:
        raise HTTPException(status_code=422, detail="cultivar_name is required")
    species_ref = (body.species_ref or "").strip().lower() or seed_retailer._normalize_key(cultivar)
    retailer = (body.retailer or "manual").strip().lower()
    data = body.model_dump(exclude_unset=True)
    data["cultivar_name"] = cultivar
    data["species_ref"] = species_ref
    data["retailer"] = retailer
    if data.get("parent_plant_id") and "generation" not in data:
        parent = session.get(SeedPacket, data["parent_plant_id"])
        if parent is not None:
            data["generation"] = int(parent.generation) + 1
    data["reviewed_by"] = actor
    data["reviewed_at"] = datetime.now(UTC).isoformat()
    row = SeedPacket(**data)
    session.add(row)
    session.commit()
    session.refresh(row)
    return _packet_out(row)


@app.get("/seed-packets/{packet_id}")
def get_seed_packet(
    packet_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Get one seed packet along with its home-saved lineage (ancestors + offspring)."""
    _user(request)
    row = session.get(SeedPacket, packet_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Seed packet not found")
    ancestors: list[dict[str, Any]] = []
    seen = {row.id}
    cursor = row.parent_plant_id
    while cursor and cursor not in seen and len(ancestors) < 10:
        seen.add(cursor)
        parent = session.get(SeedPacket, cursor)
        if parent is None:
            break
        ancestors.append({"id": parent.id, "cultivar_name": parent.cultivar_name, "generation": parent.generation, "lot_year": parent.lot_year})
        cursor = parent.parent_plant_id
    children = session.exec(select(SeedPacket).where(SeedPacket.parent_plant_id == row.id)).all()
    out = _packet_out(row)
    out["lineage"] = {
        "ancestors": ancestors,
        "offspring": [{"id": c.id, "cultivar_name": c.cultivar_name, "generation": c.generation, "lot_year": c.lot_year} for c in children],
    }
    return out


@app.patch("/seed-packets/{packet_id}")
def patch_seed_packet(
    packet_id: str,
    body: SeedPacketIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Update a seed packet (remaining count, paper-towel viability test, wishlist, etc.)."""
    actor = _user(request)
    row = session.get(SeedPacket, packet_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Seed packet not found")
    updates = body.model_dump(exclude_unset=True)
    if updates.get("species_ref"):
        updates["species_ref"] = str(updates["species_ref"]).strip().lower()
    if updates.get("retailer"):
        updates["retailer"] = str(updates["retailer"]).strip().lower()
    if "viability_test_pct" in updates and "viability_tested_at" not in updates:
        updates["viability_tested_at"] = datetime.now(UTC).date().isoformat()
    for key, value in updates.items():
        setattr(row, key, value)
    row.reviewed_by = actor
    row.reviewed_at = datetime.now(UTC).isoformat()
    row.updated_at = datetime.now(UTC).isoformat()
    session.commit()
    session.refresh(row)
    return _packet_out(row)


@app.delete("/seed-packets/{packet_id}")
def delete_seed_packet(
    packet_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Delete a seed packet."""
    _user(request)
    row = session.get(SeedPacket, packet_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Seed packet not found")
    session.delete(row)
    session.commit()
    return {"deleted": packet_id}


# --- Seed Reviews ---


@app.get("/seed-reviews/species/{species_key}")
def get_species_seed_reviews(
    species_key: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Aggregated grower seed reviews for a species (separate from family taste ratings)."""
    _user(request)
    return seed_reviews.list_species_reviews(session, species_key)


@app.get("/seed-reviews")
def list_seed_reviews(
    request: Request,
    species_key: str | None = None,
    zone: str | None = None,
    min_rating: int | None = None,
    would_buy_again: bool | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_reviews.list_reviews(
        session,
        species_key=species_key,
        zone=zone,
        min_rating=min_rating,
        would_buy_again=would_buy_again,
        limit=limit,
    )


@app.post("/seed-reviews", status_code=201)
def create_seed_review(
    body: SeedReviewIn,
    request: Request,
    session: Session = Depends(get_session),
):
    actor = _user(request)
    return seed_reviews.create_review(session, body, grower=actor)


@app.get("/seed-reviews/{review_id}")
def get_seed_review(
    review_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_reviews.get_review(session, review_id)


@app.patch("/seed-reviews/{review_id}")
def patch_seed_review(
    review_id: str,
    body: SeedReviewIn,
    request: Request,
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_reviews.patch_review(session, review_id, body)


@app.delete("/seed-reviews/{review_id}")
def delete_seed_review(
    review_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_reviews.delete_review(session, review_id)


# --- Seed Price Checks & Total Landed Cost Cart Optimizer ---


@app.post("/seed-prices/optimize-cart")
def optimize_seed_cart(
    body: CartOptimizeIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Optimize a multi-species seed cart across 1-2 retailers for lowest Total Landed Cost."""
    _user(request)
    return seed_price_checks.optimize_cart(session, body.species_keys, kind=body.kind)


@app.get("/seed-prices/parity/{species_key}")
def seed_price_parity(
    species_key: str,
    request: Request,
    session: Session = Depends(get_session),
):
    """Compare standard vs organic/heirloom cost per seed for a species."""
    _user(request)
    return seed_price_checks.check_organic_parity(session, species_key)


@app.get("/seed-prices")
def list_seed_prices(
    request: Request,
    species_key: str | None = None,
    retailer: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_price_checks.list_price_checks(
        session,
        species_key=species_key,
        retailer=retailer,
        kind=kind,
        status=status,
        limit=limit,
    )


@app.post("/seed-prices", status_code=201)
def create_seed_price(
    body: SeedPriceCheckIn,
    request: Request,
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_price_checks.create_price_check(session, body)


@app.get("/seed-prices/{check_id}")
def get_seed_price(
    check_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_price_checks.get_price_check(session, check_id)


@app.patch("/seed-prices/{check_id}")
def patch_seed_price(
    check_id: str,
    body: SeedPriceCheckIn,
    request: Request,
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_price_checks.patch_price_check(session, check_id, body)


@app.delete("/seed-prices/{check_id}")
def delete_seed_price(
    check_id: str,
    request: Request,
    session: Session = Depends(get_session),
):
    _user(request)
    return seed_price_checks.delete_price_check(session, check_id)


# ========================= Phase 9: Plant Experiments & Journal API =========================

_VALID_EXPERIMENT_TYPES = (
    "new_cultivar",
    "timing",
    "soil_amendment",
    "microclimate",
    "companion",
    "propagation",
)
_VALID_EXPERIMENT_STATUS = ("planned", "active", "concluded")
_VALID_EXPERIMENT_OUTCOMES = ("thrived", "mixed", "failed", "grow_again", "skip_next_year")
_VALID_JOURNAL_ENTRY_TYPES = (
    "sowing",
    "germination",
    "milestone",
    "observation",
    "pest_disease",
    "weather_event",
    "taste_test",
    "harvest_review",
    "experiment_note",
    "season_wrap",
)


@app.post("/plant-experiments", status_code=201)
def create_plant_experiment(
    body: PlantExperimentIn, request: Request, session: Session = Depends(get_session)
):
    """Create a new plant experiment/trial. Adults and admins only."""
    _require_admin_or_adult(request)
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=422, detail="title is required")
    if body.experiment_type not in _VALID_EXPERIMENT_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"experiment_type must be one of: {', '.join(_VALID_EXPERIMENT_TYPES)}",
        )
    if body.status and body.status not in _VALID_EXPERIMENT_STATUS:
        raise HTTPException(
            status_code=422,
            detail=f"status must be one of: {', '.join(_VALID_EXPERIMENT_STATUS)}",
        )
    if body.outcome and body.outcome not in _VALID_EXPERIMENT_OUTCOMES:
        raise HTTPException(
            status_code=422,
            detail=f"outcome must be one of: {', '.join(_VALID_EXPERIMENT_OUTCOMES)}",
        )
    data = body.model_dump(exclude_unset=True)
    data["title"] = title
    experiment = PlantExperiment(**data)
    session.add(experiment)
    session.commit()
    session.refresh(experiment)
    return PlantExperimentOut.model_validate(experiment).model_dump()


@app.get("/plant-experiments")
def list_plant_experiments(
    request: Request,
    session: Session = Depends(get_session),
    experiment_type: str | None = Query(None),
    status: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    """List plant experiments. Open to any authenticated user."""
    _user(request)
    query = select(PlantExperiment)
    if experiment_type:
        query = query.where(PlantExperiment.experiment_type == experiment_type)
    if status:
        query = query.where(PlantExperiment.status == status)
    query = query.order_by(PlantExperiment.created_at.desc()).limit(limit)
    experiments = session.exec(query).all()
    return {
        "experiments": [PlantExperimentOut.model_validate(e).model_dump() for e in experiments],
        "count": len(experiments),
    }


@app.get("/plant-experiments/{experiment_id}")
def get_plant_experiment(
    experiment_id: str, request: Request, session: Session = Depends(get_session)
):
    """Get one plant experiment. Open to any authenticated user."""
    _user(request)
    experiment = session.get(PlantExperiment, experiment_id)
    if experiment is None:
        raise HTTPException(status_code=404, detail=f"Experiment {experiment_id!r} not found")
    return PlantExperimentOut.model_validate(experiment).model_dump()


@app.patch("/plant-experiments/{experiment_id}")
def patch_plant_experiment(
    experiment_id: str,
    body: PlantExperimentIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Patch a plant experiment. Parents and admins only."""
    _require_parent_or_admin(request)
    experiment = session.get(PlantExperiment, experiment_id)
    if experiment is None:
        raise HTTPException(status_code=404, detail=f"Experiment {experiment_id!r} not found")
    update_data = body.model_dump(exclude_unset=True)
    if "experiment_type" in update_data and update_data["experiment_type"] not in _VALID_EXPERIMENT_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"experiment_type must be one of: {', '.join(_VALID_EXPERIMENT_TYPES)}",
        )
    if "status" in update_data and update_data["status"] not in _VALID_EXPERIMENT_STATUS:
        raise HTTPException(
            status_code=422,
            detail=f"status must be one of: {', '.join(_VALID_EXPERIMENT_STATUS)}",
        )
    if update_data.get("outcome") and update_data["outcome"] not in _VALID_EXPERIMENT_OUTCOMES:
        raise HTTPException(
            status_code=422,
            detail=f"outcome must be one of: {', '.join(_VALID_EXPERIMENT_OUTCOMES)}",
        )
    for key, value in update_data.items():
        setattr(experiment, key, value)
    experiment.updated_at = utcnow()
    session.add(experiment)
    session.commit()
    session.refresh(experiment)
    return PlantExperimentOut.model_validate(experiment).model_dump()


@app.delete("/plant-experiments/{experiment_id}")
def delete_plant_experiment(
    experiment_id: str, request: Request, session: Session = Depends(get_session)
):
    """Delete a plant experiment. Parents and admins only."""
    _require_parent_or_admin(request)
    experiment = session.get(PlantExperiment, experiment_id)
    if experiment is None:
        raise HTTPException(status_code=404, detail=f"Experiment {experiment_id!r} not found")
    session.delete(experiment)
    session.commit()
    return {"deleted": experiment_id}


@app.post("/plant-journal-entries", status_code=201)
def create_plant_journal_entry(
    body: PlantJournalEntryIn, request: Request, session: Session = Depends(get_session)
):
    """Create a new plant journal entry. Open to any authenticated user."""
    actor = _user(request)
    title = (body.title or "").strip()
    if not title:
        raise HTTPException(status_code=422, detail="title is required")
    entry_type = (body.entry_type or "observation").strip().lower()
    if entry_type not in _VALID_JOURNAL_ENTRY_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"entry_type must be one of: {', '.join(_VALID_JOURNAL_ENTRY_TYPES)}",
        )
    data = body.model_dump(exclude_unset=True)
    data["title"] = title
    data["entry_type"] = entry_type
    data.setdefault("entry_date", datetime.now(UTC).date().isoformat())
    data["logged_by"] = data.get("logged_by") or actor
    entry = PlantJournalEntry(**data)
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return PlantJournalEntryOut.model_validate(entry).model_dump()


@app.get("/plant-journal-entries")
def list_plant_journal_entries(
    request: Request,
    session: Session = Depends(get_session),
    entry_type: str | None = Query(None),
    plant_id: str | None = Query(None),
    experiment_id: str | None = Query(None),
    limit: int = Query(100, ge=1, le=500),
):
    """List plant journal entries. Open to any authenticated user."""
    _user(request)
    query = select(PlantJournalEntry)
    if entry_type:
        query = query.where(PlantJournalEntry.entry_type == entry_type)
    if plant_id:
        query = query.where(PlantJournalEntry.plant_id == plant_id)
    if experiment_id:
        query = query.where(PlantJournalEntry.experiment_id == experiment_id)
    query = query.order_by(PlantJournalEntry.entry_date.desc(), PlantJournalEntry.created_at.desc()).limit(limit)
    entries = session.exec(query).all()
    return {
        "entries": [PlantJournalEntryOut.model_validate(e).model_dump() for e in entries],
        "count": len(entries),
    }


@app.get("/plant-journal-entries/{entry_id}")
def get_plant_journal_entry(
    entry_id: str, request: Request, session: Session = Depends(get_session)
):
    """Get one plant journal entry. Open to any authenticated user."""
    _user(request)
    entry = session.get(PlantJournalEntry, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Journal entry {entry_id!r} not found")
    return PlantJournalEntryOut.model_validate(entry).model_dump()


@app.patch("/plant-journal-entries/{entry_id}")
def patch_plant_journal_entry(
    entry_id: str,
    body: PlantJournalEntryIn,
    request: Request,
    session: Session = Depends(get_session),
):
    """Patch a plant journal entry. Open to any authenticated user."""
    _user(request)
    entry = session.get(PlantJournalEntry, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Journal entry {entry_id!r} not found")
    update_data = body.model_dump(exclude_unset=True)
    if update_data.get("entry_type") and update_data["entry_type"] not in _VALID_JOURNAL_ENTRY_TYPES:
        raise HTTPException(
            status_code=422,
            detail=f"entry_type must be one of: {', '.join(_VALID_JOURNAL_ENTRY_TYPES)}",
        )
    for key, value in update_data.items():
        setattr(entry, key, value)
    entry.updated_at = utcnow()
    session.add(entry)
    session.commit()
    session.refresh(entry)
    return PlantJournalEntryOut.model_validate(entry).model_dump()


@app.delete("/plant-journal-entries/{entry_id}")
def delete_plant_journal_entry(
    entry_id: str, request: Request, session: Session = Depends(get_session)
):
    """Delete a plant journal entry. Open to any authenticated user."""
    _user(request)
    entry = session.get(PlantJournalEntry, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"Journal entry {entry_id!r} not found")
    session.delete(entry)
    session.commit()
    return {"deleted": entry_id}


def _build_garden_journal_index(session: Session) -> dict[str, list[dict[str, Any]]]:
    """Build an in-memory keyword index from journal entries for natural language recall."""
    entries = session.exec(select(PlantJournalEntry)).all()
    index: dict[str, list[dict[str, Any]]] = {}
    for entry in entries:
        data = PlantJournalEntryOut.model_validate(entry).model_dump()
        text_to_index = " ".join(
            [
                str(data.get("title") or ""),
                str(data.get("body") or ""),
                str(data.get("metrics_json") or ""),
                str(data.get("tags_json") or ""),
            ]
        ).lower()
        for word in set(re.findall(r"\w+", text_to_index)):
            index.setdefault(word, []).append(data)
    return index


@app.post("/internal/garden-journal/build-index")
def internal_build_garden_journal_index(request: Request, session: Session = Depends(get_session)):
    """Build the garden_journal RAG index (internal, admin-only)."""
    if not _is_admin(request):
        raise HTTPException(status_code=403, detail="Admin required")
    index = _build_garden_journal_index(session)
    return {"service": "garden", "garden_journal_index_size": len(index)}


@app.get("/internal/garden-journal/query")
def internal_garden_journal_query(
    request: Request,
    q: str = Query(..., description="Natural language query"),
    session: Session = Depends(get_session),
):
    """Query the garden_journal keyword index (internal, admin-only)."""
    if not _is_admin(request):
        raise HTTPException(status_code=403, detail="Admin required")
    index = _build_garden_journal_index(session)
    words = set(re.findall(r"\w+", q.lower()))
    matched: dict[str, dict[str, Any]] = {}
    for word in words:
        for entry in index.get(word, []):
            matched[entry["id"]] = entry
    return {
        "query": q,
        "results": list(matched.values()),
        "index_size": len(index),
    }


# --- Deleting a person, and finding references they left behind --------------
# The garden is the household's, so a deleted person's plants and beds stay:
# only the "assigned to / logged by" names are cleared. Protected by the
# internal-secret middleware at the top of this file.

class OrphanRequest(BaseModel):
    usernames: list[str] = []
    clean: bool = False


_GARDEN_REFERENCES = (
    (Location, Location.assigned_to),
    (Plant, Plant.assigned_to),
    (Plant, Plant.skylight_assignee),
    (HarvestLog, HarvestLog.harvested_by),
    (CareLog, CareLog.performed_by),
    (CustomSpecies, CustomSpecies.reviewed_by),
    (PantryBatch, PantryBatch.logged_by),
    (PlantPhoto, PlantPhoto.taken_by),
    (ValveRun, ValveRun.performed_by),
    (SeedPacket, SeedPacket.reviewed_by),
    (PlantJournalEntry, PlantJournalEntry.logged_by),
)


def purge_garden_user(session: Session, username: str) -> dict[str, int]:
    name = (username or "").strip().lower()
    counts: dict[str, int] = {}
    if not name:
        return counts
    for model, column in _GARDEN_REFERENCES:
        rows = session.exec(select(model).where(column == name)).all()
        if rows:
            for row in rows:
                setattr(row, column.key, None)
            counts[f"{model.__tablename__}.{column.key}"] = len(rows)
    session.commit()
    return counts


def _garden_orphans(session: Session, known: set[str]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for model, column in _GARDEN_REFERENCES:
        values = [v[0] if hasattr(v, '_mapping') else v for v in session.exec(select(column).distinct()).all() if (v[0] if hasattr(v, '_mapping') else v) and (v[0] if hasattr(v, '_mapping') else v) not in known]
        if values:
            found[f"{model.__tablename__}.{column.name}"] = sorted(set(values))
    return found


@app.post("/internal/users/{username}/purge")
def internal_purge_user(username: str, session: Session = Depends(get_session)):
    return {"service": "garden", "username": username, "cleared": purge_garden_user(session, username)}


@app.post("/internal/orphans")
def internal_orphans(body: OrphanRequest, session: Session = Depends(get_session)):
    known = {name.strip().lower() for name in body.usernames if name and name.strip()}
    orphans = _garden_orphans(session, known)
    cleaned = 0
    if body.clean:
        for names in orphans.values():
            for name in names:
                if name.lower() not in known:
                    purge_garden_user(session, name)
                    cleaned += 1
    return {"service": "garden", "orphans": orphans, "cleaned": cleaned}
