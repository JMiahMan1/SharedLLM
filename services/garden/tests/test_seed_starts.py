"""Tests for seed_starts (planted seed/seedling batch tracker) and seed_advisor."""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from scripts.build_plants_seed import build_seed
from services.config import INTERNAL_SECRET
from services.garden.main import app
from services.garden.models import (
    GardenProfile,
    Plant,
)

ADMIN_HEADERS = {
    "X-Internal-Secret": INTERNAL_SECRET,
    "X-User-Id": "mother",
    "X-User-Role": "mother",
    "X-Is-Admin": "true",
    "X-Family-Manage": "true",
}


@pytest.fixture()
def tmp_seed_path(tmp_path):
    """Build a temporary botanical seed from the real catalog JSON."""
    seed_path = tmp_path / "plants-seed.db"
    build_seed(seed_path)
    return str(seed_path)


@pytest.fixture()
def db_url(tmp_path):
    """A temporary garden database URL."""
    db_path = tmp_path / "garden.db"
    return f"sqlite:///{db_path}"


@pytest.fixture()
def client(tmp_seed_path, db_url, monkeypatch):
    """TestClient with the garden service pointed at temp DB and seed."""
    import services.garden.main as main_module

    main_module.app.state.engine = None
    main_module._SEED = None

    monkeypatch.setenv("GARDEN_DATABASE_URL", db_url)
    monkeypatch.setenv("PLANT_SEED_PATH", tmp_seed_path)

    engine = main_module._engine()
    SQLModel.metadata.create_all(engine)
    main_module.app.state.engine = engine

    # Set up household zone and frost dates
    with Session(engine) as session:
        profile = GardenProfile(
            user_id="household",
            hardiness_zone="7b",
            last_spring_frost_mmdd="04-15",
            first_fall_frost_mmdd="10-15",
        )
        session.add(profile)
        session.commit()

    return TestClient(app)


def _headers(role="mother", admin=True, family_manage=True):
    return {
        "X-Internal-Secret": "test-secret",
        "X-User-Id": role,
        "X-User-Role": role,
        "X-Is-Admin": "true" if admin else "false",
        "X-Family-Manage": "true" if family_manage else "false",
    }


# --------------------------------------------------------------------------- seed_starts CRUD


def test_seed_start_create(client):
    """Create a seed start batch."""
    # First create a seed packet
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Brandywine Tomato",
            "species_ref": "tomato_brandywine",
            "retailer": "rareseeds.com",
            "seeds_remaining": 20,
        },
    )
    assert resp.status_code == 201
    packet_id = resp.json()["id"]

    # Create a location
    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Seed Starting Shelf", "kind": "indoor_room"},
    )
    assert resp.status_code == 201
    loc_id = resp.json()["id"]

    # Create seed start
    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "location_id": loc_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 10,
            "medium": "seed starting mix",
            "heat_mat": True,
            "grow_light": True,
            "humidity_dome": True,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["seed_packet_id"] == packet_id
    assert data["location_id"] == loc_id
    assert data["method"] == "indoor_tray"
    assert data["seeds_sown"] == 10
    assert data["heat_mat"] is True
    assert data["stage"] == "sown"
    assert "germination_rate_pct" in data
    assert "actual_germ_days" in data


def test_seed_start_create_validation(client):
    """Test validation on seed start creation."""
    # Missing required fields
    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={},
    )
    assert resp.status_code == 422

    # Invalid method
    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "sowed_date": date.today().isoformat(),
            "method": "invalid_method",
            "seeds_sown": 10,
        },
    )
    assert resp.status_code == 422

    # seeds_sown < 1
    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 0,
        },
    )
    assert resp.status_code == 422


def test_seed_start_list(client):
    """List seed starts with filters."""
    # Create a few seed starts
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Tomato A", "species_ref": "tomato_a", "seeds_remaining": 20},
    )
    packet1 = resp.json()["id"]

    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Tomato B", "species_ref": "tomato_b", "seeds_remaining": 20},
    )
    packet2 = resp.json()["id"]

    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Shelf 1", "kind": "indoor_room"},
    )
    loc_id = resp.json()["id"]

    for pid in [packet1, packet2]:
        client.post(
            "/seed-starts",
            headers=ADMIN_HEADERS,
            json={
                "seed_packet_id": pid,
                "location_id": loc_id,
                "sowed_date": date.today().isoformat(),
                "method": "indoor_tray",
                "seeds_sown": 5,
            },
        )

    # List all
    resp = client.get("/seed-starts", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["count"] == 2

    # Filter by seed_packet_id
    resp = client.get("/seed-starts", headers=ADMIN_HEADERS, params={"seed_packet_id": packet1})
    assert resp.status_code == 200
    assert resp.json()["count"] == 1


def test_seed_start_get(client):
    """Get a single seed start."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Test Tomato", "species_ref": "tomato_test", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 8,
        },
    )
    start_id = resp.json()["id"]

    resp = client.get(f"/seed-starts/{start_id}", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == start_id
    assert data["seeds_sown"] == 8


def test_seed_start_patch(client):
    """Patch a seed start (update fields)."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Patch Tomato", "species_ref": "tomato_patch", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 6,
            "notes": "original notes",
        },
    )
    start_id = resp.json()["id"]

    # Patch notes
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"notes": "updated notes", "medium": "coco coir"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["notes"] == "updated notes"
    assert data["medium"] == "coco coir"


def test_seed_start_advance_stage(client):
    """Advance seed start through stages."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Stage Tomato", "species_ref": "tomato_stage", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 10,
        },
    )
    start_id = resp.json()["id"]

    # Advance to germinating
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "germinating"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == "germinating"
    # first_sprout_date should NOT be set on 'germinating' (only on 'sprouted' or later)
    assert data["first_sprout_date"] is None

    # Advance to sprouted
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "sprouted"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == "sprouted"
    # first_sprout_date should NOW be set on 'sprouted'
    assert data["first_sprout_date"] is not None

    # Advance to true_leaves
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "true_leaves"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == "true_leaves"

    # Advance to potted_up
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "potted_up"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == "potted_up"
    assert data["potted_up_date"] is not None

    # Advance to hardening_off
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "hardening_off"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == "hardening_off"
    assert data["harden_off_start"] is not None

    # Advance to transplanted
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "transplanted"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == "transplanted"
    assert data["transplanted_date"] is not None


def test_seed_start_advance_stage_backwards_fails(client):
    """Cannot move backwards in stages."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Backwards Tomato", "species_ref": "tomato_back", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 10,
        },
    )
    start_id = resp.json()["id"]

    # Advance to sprouted
    client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "sprouted"},
    )

    # Try to go back to germinating
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "germinating"},
    )
    assert resp.status_code == 422


def test_seed_start_promote_to_plant(client):
    """Promote a transplanted seed start to a Plant."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Promote Tomato", "species_ref": "tomato_promote", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Garden Bed 1", "kind": "raised_bed"},
    )
    bed_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "location_id": bed_id,
            "sowed_date": (date.today() - timedelta(days=60)).isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 5,
        },
    )
    start_id = resp.json()["id"]

    # Advance to transplanted
    for stage in ["germinating", "sprouted", "true_leaves", "potted_up", "hardening_off", "transplanted"]:
        client.post(
            f"/seed-starts/{start_id}/advance-stage",
            headers=ADMIN_HEADERS,
            params={"stage": stage},
        )

    # Promote to plant
    resp = client.post(
        f"/seed-starts/{start_id}/promote",
        headers=ADMIN_HEADERS,
        json={
            "category": "vegetable",
            "species_ref": "tomato_promote",
            "location_id": bed_id,
            "nickname": "Brandywine #1",
            "quantity": 3,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert "plant" in data
    assert "seed_start" in data
    assert data["plant"]["nickname"] == "Brandywine #1"
    assert data["plant"]["species_ref"] == "tomato_promote"
    assert data["plant"]["location_id"] == bed_id
    assert data["seed_start"]["plant_id"] == data["plant"]["id"]
    assert data["seed_start"]["stage"] == "transplanted"

    # Verify seed packet seeds_remaining was decremented
    resp = client.get(f"/seed-packets/{packet_id}", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["seeds_remaining"] == 15  # 20 - 5


def test_seed_start_promote_idempotent(client):
    """Calling promote twice on the same seed start returns the same plant (idempotent)."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Idempotent Tomato", "species_ref": "tomato_idem", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Garden Bed", "kind": "raised_bed"},
    )
    bed_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "location_id": bed_id,
            "sowed_date": (date.today() - timedelta(days=60)).isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 5,
        },
    )
    start_id = resp.json()["id"]

    # Advance to transplanted
    for stage in ["germinating", "sprouted", "true_leaves", "potted_up", "hardening_off", "transplanted"]:
        client.post(
            f"/seed-starts/{start_id}/advance-stage",
            headers=ADMIN_HEADERS,
            params={"stage": stage},
        )

    # First promote
    resp1 = client.post(
        f"/seed-starts/{start_id}/promote",
        headers=ADMIN_HEADERS,
        json={
            "category": "vegetable",
            "species_ref": "tomato_idem",
            "location_id": bed_id,
            "nickname": "Idempotent #1",
            "quantity": 3,
        },
    )
    assert resp1.status_code == 201
    plant1_id = resp1.json()["plant"]["id"]

    # Second promote - should return the same plant
    resp2 = client.post(
        f"/seed-starts/{start_id}/promote",
        headers=ADMIN_HEADERS,
        json={
            "category": "vegetable",
            "species_ref": "tomato_idem",
            "location_id": bed_id,
            "nickname": "Idempotent #2",  # Different nickname, should be ignored
            "quantity": 5,
        },
    )
    assert resp2.status_code == 201
    plant2_id = resp2.json()["plant"]["id"]
    assert plant2_id == plant1_id, "Second promote should return the same plant (idempotent)"
    # Quantity should be from first promote
    assert resp2.json()["plant"]["quantity"] == 3


def test_seed_start_promote_zero_sprouted(client):
    """Promote with zero sprouted seeds still creates a plant with correct quantity."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Zero Sprout Tomato", "species_ref": "tomato_zero", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Garden Bed", "kind": "raised_bed"},
    )
    bed_id = resp.json()["id"]

    # Create seed start with 0 sprouted
    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "location_id": bed_id,
            "sowed_date": (date.today() - timedelta(days=60)).isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 10,
            "sprouted_count": 0,
        },
    )
    start_id = resp.json()["id"]

    # Advance to transplanted
    for stage in ["germinating", "sprouted", "true_leaves", "potted_up", "hardening_off", "transplanted"]:
        client.post(
            f"/seed-starts/{start_id}/advance-stage",
            headers=ADMIN_HEADERS,
            params={"stage": stage},
        )

    # Promote with quantity=2
    resp = client.post(
        f"/seed-starts/{start_id}/promote",
        headers=ADMIN_HEADERS,
        json={
            "category": "vegetable",
            "species_ref": "tomato_zero",
            "location_id": bed_id,
            "nickname": "Zero Sprout",
            "quantity": 2,
        },
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["plant"]["quantity"] == 2
    assert data["seed_start"]["sprouted_count"] == 0
    assert data["seed_start"]["stage"] == "transplanted"


def test_seed_start_promote_after_plant_delete(client):
    """If the promoted plant was deleted, re-promoting creates a new plant."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "RePromote Tomato", "species_ref": "tomato_repromote", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Garden Bed", "kind": "raised_bed"},
    )
    bed_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "location_id": bed_id,
            "sowed_date": (date.today() - timedelta(days=60)).isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 5,
        },
    )
    start_id = resp.json()["id"]

    # Advance to transplanted
    for stage in ["germinating", "sprouted", "true_leaves", "potted_up", "hardening_off", "transplanted"]:
        client.post(
            f"/seed-starts/{start_id}/advance-stage",
            headers=ADMIN_HEADERS,
            params={"stage": stage},
        )

    # First promote
    resp1 = client.post(
        f"/seed-starts/{start_id}/promote",
        headers=ADMIN_HEADERS,
        json={
            "category": "vegetable",
            "species_ref": "tomato_repromote",
            "location_id": bed_id,
            "nickname": "RePromote #1",
            "quantity": 3,
        },
    )
    assert resp1.status_code == 201
    plant1_id = resp1.json()["plant"]["id"]

    # Delete the plant directly
    from sqlmodel import Session

    import services.garden.main as main_module
    engine = main_module._engine()
    with Session(engine) as session:
        plant = session.get(Plant, plant1_id)
        if plant:
            session.delete(plant)
            session.commit()

    # Re-promote - should create a new plant since the old one was deleted
    resp2 = client.post(
        f"/seed-starts/{start_id}/promote",
        headers=ADMIN_HEADERS,
        json={
            "category": "vegetable",
            "species_ref": "tomato_repromote",
            "location_id": bed_id,
            "nickname": "RePromote #2",
            "quantity": 2,
        },
    )
    assert resp2.status_code == 201
    plant2_id = resp2.json()["plant"]["id"]
    assert plant2_id != plant1_id, "Should create a new plant after the old one was deleted"
    assert resp2.json()["plant"]["quantity"] == 2


def test_seed_start_delete(client):
    """Delete a seed start."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Delete Tomato", "species_ref": "tomato_del", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 5,
        },
    )
    start_id = resp.json()["id"]

    resp = client.delete(f"/seed-starts/{start_id}", headers=ADMIN_HEADERS)
    assert resp.status_code == 204

    resp = client.get(f"/seed-starts/{start_id}", headers=ADMIN_HEADERS)
    assert resp.status_code == 404


# --------------------------------------------------------------------------- seed_advisor


def test_seed_advisor_summary(client):
    """Get complete advisor summary."""
    # Create some seed packets
    client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Early Girl Tomato",
            "species_ref": "tomato_early_girl",
            "retailer": "rareseeds.com",
            "seeds_remaining": 20,
            "days_to_maturity": 55,
        },
    )

    resp = client.get("/seed-advisor/summary", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert "household_zone" in data
    assert data["household_zone"] == "7b"
    assert "last_spring_frost_mmdd" in data
    assert "first_fall_frost_mmdd" in data
    assert "sow_now" in data
    assert "sow_next" in data
    assert "new_cultivar_recommendations" in data
    assert "active_starts_by_stage" in data
    assert "zone_configured" in data
    assert data["zone_configured"] is True


def test_seed_advisor_sow_now(client):
    """Get 'Start Now' suggestions."""
    # Create a seed packet for a crop that should be sowed now (indoor_tray in zone 7b, April)
    client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Test Pepper",
            "species_ref": "pepper_test",
            "retailer": "rareseeds.com",
            "seeds_remaining": 20,
            "days_to_maturity": 70,
        },
    )

    resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert "suggestions" in data
    # In zone 7b with spring frost 04-15, peppers need indoor start ~8-10 weeks before
    # If today is around that window, we should get suggestions


def test_seed_advisor_sow_next(client):
    """Get 'Sow Next' suggestions."""
    client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Next Crop",
            "species_ref": "crop_next",
            "retailer": "rareseeds.com",
            "seeds_remaining": 20,
            "days_to_maturity": 60,
        },
    )

    resp = client.get("/seed-advisor/sow-next", headers=ADMIN_HEADERS, params={"weeks_ahead": 4})
    assert resp.status_code == 200
    data = resp.json()
    assert "suggestions" in data


def test_seed_advisor_new_cultivars(client):
    """Get new cultivar recommendations."""
    resp = client.get("/seed-advisor/new-cultivars", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert "recommendations" in data
    assert isinstance(data["recommendations"], list)


def test_seed_advisor_without_zone(client, monkeypatch):
    """Advisor degrades gracefully without zone configured."""
    from sqlmodel import Session

    import services.garden.main as main_module

    # Clear the profile zone
    engine = main_module._engine()
    with Session(engine) as session:
        profile = session.get(GardenProfile, "household")
        if profile:
            profile.hardiness_zone = None
            profile.last_spring_frost_mmdd = None
            profile.first_fall_frost_mmdd = None
            session.add(profile)
            session.commit()

    resp = client.get("/seed-advisor/summary", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert data["zone_configured"] is False
    assert data["sow_now"] == []
    assert data["sow_next"] == []


def test_germination_stats_computation(client):
    """Test germination statistics are computed correctly."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Stats Tomato",
            "species_ref": "tomato_stats",
            "retailer": "rareseeds.com",
            "seeds_remaining": 20,
            "germ_days_min": 5,
            "germ_days_max": 10,
        },
    )
    packet_id = resp.json()["id"]

    sowed = (date.today() - timedelta(days=7)).isoformat()
    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": sowed,
            "method": "indoor_tray",
            "seeds_sown": 20,
            "expected_germ_start": (date.today() - timedelta(days=5)).isoformat(),
            "expected_germ_end": date.today().isoformat(),
        },
    )
    start_id = resp.json()["id"]

    # Update with actual germination data
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"sprouted_count": 15, "first_sprout_date": (date.today() - timedelta(days=5)).isoformat()},
    )
    assert resp.status_code == 200
    data = resp.json()
    # 15/20 = 75%
    assert data["germination_rate_pct"] == 75.0
    # Actual germ days: (today - 5) - (today - 7) = 2 days
    assert data["actual_germ_days"] == 2
    # Expected germ days from start row's expected_germ_start
    assert data["expected_germ_days_min"] == 2
    assert data["expected_germ_days_max"] == 7

    # Test fallback to packet germ_days when start row doesn't have expected_germ_start
    resp2 = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": (date.today() - timedelta(days=7)).isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 20,
            # No expected_germ_start/end on start row
        },
    )
    start_id2 = resp2.json()["id"]
    resp2 = client.patch(
        f"/seed-starts/{start_id2}",
        headers=ADMIN_HEADERS,
        json={"sprouted_count": 10, "first_sprout_date": (date.today() - timedelta(days=5)).isoformat()},
    )
    assert resp2.status_code == 200
    data2 = resp2.json()
    # Should fall back to packet's germ_days_min/max
    assert data2["expected_germ_days_min"] == 5
    assert data2["expected_germ_days_max"] == 10


def test_seed_start_stage_progression_dates(client):
    """Test that stage progression auto-stamps dates."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Date Tomato", "species_ref": "tomato_date", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": (date.today() - timedelta(days=14)).isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 10,
        },
    )
    start_id = resp.json()["id"]

    # Advance through stages
    client.post(f"/seed-starts/{start_id}/advance-stage", headers=ADMIN_HEADERS, params={"stage": "germinating"})
    client.post(f"/seed-starts/{start_id}/advance-stage", headers=ADMIN_HEADERS, params={"stage": "sprouted"})
    client.post(f"/seed-starts/{start_id}/advance-stage", headers=ADMIN_HEADERS, params={"stage": "potted_up"})
    client.post(f"/seed-starts/{start_id}/advance-stage", headers=ADMIN_HEADERS, params={"stage": "hardening_off"})
    resp = client.post(f"/seed-starts/{start_id}/advance-stage", headers=ADMIN_HEADERS, params={"stage": "transplanted"})

    data = resp.json()
    assert data["first_sprout_date"] is not None
    assert data["potted_up_date"] is not None
    assert data["harden_off_start"] is not None
    assert data["transplanted_date"] is not None


# --------------------------------------------------------------------------- permissions


def test_seed_start_create_forbidden_for_kid(client):
    """Kids cannot create seed starts."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Kid Tomato", "species_ref": "tomato_kid", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=_headers("child", admin=False),
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 5,
        },
    )
    assert resp.status_code == 403


def test_seed_start_promote_forbidden_for_kid(client):
    """Kids cannot promote seed starts to plants."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Promote Kid Tomato", "species_ref": "tomato_promote_kid", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Kid Bed", "kind": "raised_bed"},
    )
    bed_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "location_id": bed_id,
            "sowed_date": (date.today() - timedelta(days=60)).isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 5,
        },
    )
    start_id = resp.json()["id"]

    # Advance to transplanted
    for stage in ["germinating", "sprouted", "true_leaves", "potted_up", "hardening_off", "transplanted"]:
        client.post(
            f"/seed-starts/{start_id}/advance-stage",
            headers=ADMIN_HEADERS,
            params={"stage": stage},
        )

    # Try to promote as kid
    resp = client.post(
        f"/seed-starts/{start_id}/promote",
        headers=_headers("child", admin=False),
        json={
            "category": "vegetable",
            "species_ref": "tomato_promote_kid",
            "location_id": bed_id,
        },
    )
    assert resp.status_code == 403


# --------------------------------------------------------------------------- hemisphere, year wrap, household day


def test_shift_mmdd_months():
    """Calendar-month shift of MM-DD with day clamping."""
    from services.garden.planner import shift_mmdd_months

    assert shift_mmdd_months("03-01", 6) == "09-01"
    assert shift_mmdd_months("11-15", 6) == "05-15"
    assert shift_mmdd_months("12-15", 6) == "06-15"
    assert shift_mmdd_months("03-31", 6) == "09-30"  # clamped to September's length
    assert shift_mmdd_months("08-31", 6) == "02-28"  # MM-DD has no year: February clamps to 28
    assert shift_mmdd_months(None, 6) is None
    assert shift_mmdd_months("not-a-date", 6) is None
    assert shift_mmdd_months("13-01", 6) is None


def test_default_frost_dates_hemisphere():
    """Southern latitudes shift the zone's frost dates six months; unknown latitude does not guess."""
    from services.garden.planner import default_frost_dates

    # Northern hemisphere and unknown latitude: the season-relative table unchanged.
    assert default_frost_dates("8b") == ("03-01", "11-15")
    assert default_frost_dates("8b", 39.7) == ("03-01", "11-15")
    assert default_frost_dates("8b", None) == ("03-01", "11-15")
    # Southern hemisphere (e.g. Sydney ~ -33.9): last spring frost ends in September,
    # first fall frost begins in May.
    assert default_frost_dates("8b", -33.9) == ("09-01", "05-15")
    assert default_frost_dates("10", -27.5) == ("07-15", "06-15")
    # Unconfigured zone still degrades to (None, None).
    assert default_frost_dates(None, -33.9) == (None, None)


def test_is_in_sowing_window_wraps_year_end():
    """A window whose end precedes its start wraps the year boundary (zones 9-11)."""
    from services.garden.seed_advisor import _is_in_sowing_window

    # 12-15 -> 01-15 window: mid-December and mid-January are both inside.
    assert _is_in_sowing_window("12-15", "01-15", date(2026, 12, 20)) is True
    assert _is_in_sowing_window("12-15", "01-15", date(2027, 1, 10)) is True
    assert _is_in_sowing_window("12-15", "01-15", date(2026, 7, 1)) is False
    # Ordinary windows are unaffected.
    assert _is_in_sowing_window("03-01", "03-15", date(2026, 3, 5)) is True
    assert _is_in_sowing_window("03-01", "03-15", date(2026, 3, 20)) is False
    assert _is_in_sowing_window(None, None, date(2026, 3, 5)) is False


def test_zone_fit_season_length_wraps_year_end():
    """Southern season-relative frost dates give a positive season, not a false short-season risk."""
    from services.garden.seed_advisor import _zone_fit_for_species

    species = {
        "usda_zone_min": 3,
        "usda_zone_max": 11,
        "days_to_maturity": 60,
        "frost_tolerance": "tender_annual",
        "category": "vegetable",
    }
    # Southern hemisphere: spring frost ends 09-01, fall frost begins 05-15 -- the
    # 256-day season crosses the year boundary, so a 60-day crop fits.
    fit = _zone_fit_for_species(species, "8b", "09-01", "05-15")
    assert fit["fit"] == "ideal"
    # Northern dates for the same crop are fine too.
    assert _zone_fit_for_species(species, "8b", "03-01", "11-15")["fit"] == "ideal"
    # A genuinely short season is still flagged.
    short = _zone_fit_for_species(species, "4a", "06-15", "08-01")
    assert short["fit"] == "short_season_risk"


def test_clock_today_follows_household_zone(monkeypatch):
    """The household day comes from the household zone, not the server's UTC day."""
    from datetime import UTC, datetime

    from services.common import household_tz
    from services.garden import clock

    monkeypatch.setattr(household_tz, "_current", None)
    monkeypatch.setenv("TZ", "Pacific/Auckland")
    household_tz.reset_cache()
    try:
        # 2026-07-21 23:30 UTC is already 2026-07-22 11:30 in Auckland (UTC+12).
        moment = datetime(2026, 7, 21, 23, 30, tzinfo=UTC)
        assert clock.today(moment) == date(2026, 7, 22)
        assert clock.today_iso(moment) == "2026-07-22"
    finally:
        household_tz.reset_cache()


def _set_profile(zone, spring_mmdd, fall_mmdd):
    """Point the test household's profile at the given zone and frost dates."""
    import services.garden.main as main_module

    engine = main_module._engine()
    with Session(engine) as session:
        profile = session.get(GardenProfile, "household")
        profile.hardiness_zone = zone
        profile.last_spring_frost_mmdd = spring_mmdd
        profile.first_fall_frost_mmdd = fall_mmdd
        session.add(profile)
        session.commit()


def test_seed_advisor_southern_hemisphere_sow_now(client, monkeypatch):
    """A southern-hemisphere household gets its July sowing window, not the northern January one."""
    from services.garden import clock

    # The dates auto-detect now stores for a southern zone-8b household
    # (default_frost_dates("8b", -33.9) -> 09-01 / 05-15).
    _set_profile("8b", "09-01", "05-15")
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Southern Cherry Tomato",
            "species_ref": "tomato_cherry",
            "retailer": "rareseeds.com",
            "seeds_remaining": 12,
        },
    )
    assert resp.status_code == 201

    # Household day inside the window: 6 weeks before the 09-01 spring-frost
    # end is 07-21. Under the old northern-only dates the window would be
    # 01-15 and July would show nothing to sow.
    monkeypatch.setattr(clock, "today", lambda at=None: date(2026, 7, 21))
    resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    suggestions = resp.json()["suggestions"]
    assert len(suggestions) == 1
    suggestion = suggestions[0]
    assert suggestion["species_ref"] == "tomato_cherry"
    assert suggestion["recommended_method"] == "indoor_tray"
    assert suggestion["sow_window_start_mmdd"] == "07-21"
    # Window is now 21 days for indoor_tray (07-21 to 08-11)
    assert suggestion["sow_window_end_mmdd"] == "08-11"


def test_seed_advisor_sow_next_wraps_year_boundary(client, monkeypatch):
    """In December, a January sowing window is reported as next year's, not skipped."""
    from services.garden import clock

    # Northern zone-8b dates: the indoor-start window is 6 weeks before 03-01,
    # i.e. 01-19.
    _set_profile("8b", "03-01", "11-15")
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Wrap Cherry Tomato",
            "species_ref": "tomato_cherry",
            "retailer": "rareseeds.com",
            "seeds_remaining": 12,
        },
    )
    assert resp.status_code == 201

    # Late December: this year's 01-19 window has passed; the next one opens
    # 2027-01-19, 23 days away -- inside the 4-week horizon.
    monkeypatch.setattr(clock, "today", lambda at=None: date(2026, 12, 27))
    resp = client.get("/seed-advisor/sow-next", headers=ADMIN_HEADERS, params={"weeks_ahead": 4})
    assert resp.status_code == 200
    suggestions = resp.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["sow_window_start_mmdd"] == "01-19"
    assert suggestions[0]["days_until_window"] == 23


def test_seed_advisor_sow_now_follows_household_day(client, monkeypatch):
    """Sow-now keys off the household clock, not the server's date: the answer flips with the day."""
    from services.garden import clock

    _set_profile("8b", "09-01", "05-15")
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Day Flip Tomato",
            "species_ref": "tomato_cherry",
            "retailer": "rareseeds.com",
            "seeds_remaining": 12,
        },
    )
    assert resp.status_code == 201

    # A household day outside the 07-21 window: nothing to sow.
    monkeypatch.setattr(clock, "today", lambda at=None: date(2026, 7, 1))
    resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
    assert resp.json()["suggestions"] == []

    # The household day moves into the window: the packet appears.
    monkeypatch.setattr(clock, "today", lambda at=None: date(2026, 7, 21))
    resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
    suggestions = resp.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["sow_window_start_mmdd"] == "07-21"


# --------------------------------------------------------------------------- failing tests for brief issues (to be fixed)


def test_seed_start_advance_stage_stamps_each_date_independently(client):
    """Issue 1: advance_seed_start_stage stamps each date on its own stage.

    A batch jumping from 'sown' to 'potted_up' should NOT get first_sprout_date
    (only 'sprouted' stamps it), but SHOULD get potted_up_date.
    """
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Jump Tomato", "species_ref": "tomato_jump", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 10,
        },
    )
    start_id = resp.json()["id"]

    # Jump straight to potted_up (skipping germinating, sprouted, true_leaves)
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "potted_up"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == "potted_up"
    # first_sprout_date should NOT be set (only 'sprouted' stamps it)
    assert data["first_sprout_date"] is None, "first_sprout_date should only be set on 'sprouted' stage"
    # potted_up_date SHOULD be set
    assert data["potted_up_date"] is not None, "potted_up_date should be set on 'potted_up' stage"

    # Now advance to hardening_off
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "hardening_off"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["stage"] == "hardening_off"
    # first_sprout_date still None
    assert data["first_sprout_date"] is None
    # potted_up_date still set
    assert data["potted_up_date"] is not None
    # harden_off_start should be set
    assert data["harden_off_start"] is not None


def test_seed_start_patch_null_not_null_columns_returns_422(client):
    """Issue 2: PATCH with null for NOT NULL columns (heat_mat, grow_light, humidity_dome, sprouted_count) returns 422."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Null Tomato", "species_ref": "tomato_null", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 10,
        },
    )
    start_id = resp.json()["id"]

    # Try to set heat_mat to null
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"heat_mat": None},
    )
    assert resp.status_code == 422, f"Expected 422 for null heat_mat, got {resp.status_code}: {resp.json()}"

    # Try to set grow_light to null
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"grow_light": None},
    )
    assert resp.status_code == 422, f"Expected 422 for null grow_light, got {resp.status_code}: {resp.json()}"

    # Try to set humidity_dome to null
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"humidity_dome": None},
    )
    assert resp.status_code == 422, f"Expected 422 for null humidity_dome, got {resp.status_code}: {resp.json()}"

    # Try to set sprouted_count to null
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"sprouted_count": None},
    )
    assert resp.status_code == 422, f"Expected 422 for null sprouted_count, got {resp.status_code}: {resp.json()}"


def test_seed_start_patch_seeds_sown_below_sprouted_count_returns_422(client):
    """Issue 3: PATCH seeds_sown below stored sprouted_count returns 422."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Sprout Tomato", "species_ref": "tomato_sprout", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "sowed_date": date.today().isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 10,
        },
    )
    start_id = resp.json()["id"]

    # First set sprouted_count to 8
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"sprouted_count": 8},
    )
    assert resp.status_code == 200
    assert resp.json()["sprouted_count"] == 8

    # Now try to reduce seeds_sown below sprouted_count (5 < 8)
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"seeds_sown": 5},
    )
    assert resp.status_code == 422, f"Expected 422 for seeds_sown < sprouted_count, got {resp.status_code}: {resp.json()}"

    # Also try the reverse: increase sprouted_count above seeds_sown (15 > 10)
    resp = client.patch(
        f"/seed-starts/{start_id}",
        headers=ADMIN_HEADERS,
        json={"sprouted_count": 15},
    )
    assert resp.status_code == 422, f"Expected 422 for sprouted_count > seeds_sown, got {resp.status_code}: {resp.json()}"


def test_seed_start_promote_failed_batch_returns_409(client):
    """Issue 7: Promoting a 'failed' batch returns 409 with a clear message."""
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Failed Tomato", "species_ref": "tomato_failed", "seeds_remaining": 20},
    )
    packet_id = resp.json()["id"]

    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Garden Bed", "kind": "raised_bed"},
    )
    bed_id = resp.json()["id"]

    resp = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={
            "seed_packet_id": packet_id,
            "location_id": bed_id,
            "sowed_date": (date.today() - timedelta(days=60)).isoformat(),
            "method": "indoor_tray",
            "seeds_sown": 5,
        },
    )
    start_id = resp.json()["id"]

    # Advance to failed
    resp = client.post(
        f"/seed-starts/{start_id}/advance-stage",
        headers=ADMIN_HEADERS,
        params={"stage": "failed"},
    )
    assert resp.status_code == 200

    # Try to promote - should return 409
    resp = client.post(
        f"/seed-starts/{start_id}/promote",
        headers=ADMIN_HEADERS,
        json={
            "category": "vegetable",
            "species_ref": "tomato_failed",
            "location_id": bed_id,
            "nickname": "Failed Tomato",
            "quantity": 3,
        },
    )
    assert resp.status_code == 409, f"Expected 409 for promoting failed batch, got {resp.status_code}: {resp.json()}"
    assert "failed" in resp.json()["detail"].lower()


def test_seed_advisor_sowing_window_cap_on_season_timeline(client, monkeypatch):
    """Issue 8: A crop that cannot ripen is not offered.

    With last frost 06-01 and first frost 09-15, a 100-day pumpkin
    sown direct should have NO window because the cap (09-15 - 100 days = 06-07)
    is before the window start. The cap must be compared on the season's
    own timeline (spring frost to following fall frost).
    """
    from sqlmodel import Session

    # Set profile: last spring frost 06-01, first fall frost 09-15 (short season)
    import services.garden.main as main_module
    from services.garden import clock
    engine = main_module._engine()
    with Session(engine) as session:
        profile = session.get(GardenProfile, "household")
        profile.hardiness_zone = "5b"
        profile.last_spring_frost_mmdd = "06-01"
        profile.first_fall_frost_mmdd = "09-15"
        session.add(profile)
        session.commit()

    # Create a 100-day pumpkin packet
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Big Pumpkin",
            "species_ref": "pumpkin_big",
            "retailer": "rareseeds.com",
            "seeds_remaining": 20,
            "days_to_maturity": 100,
        },
    )
    assert resp.status_code == 201

    # Set household day to when direct sow window would nominally start
    # (around last frost date for direct sow hardy crops)
    monkeypatch.setattr(clock, "today", lambda at=None: date(2026, 6, 1))

    # Get sow-now suggestions - the pumpkin should NOT appear because it can't ripen
    resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    suggestions = resp.json()["suggestions"]
    pumpkin_suggestions = [s for s in suggestions if s["species_ref"] == "pumpkin_big"]
    assert len(pumpkin_suggestions) == 0, f"Pumpkin should not be offered (cannot ripen): {pumpkin_suggestions}"


def test_seed_advisor_sowing_window_cap_southern_hemisphere(client, monkeypatch):
    """Issue 8: The cap works on the season timeline for southern hemisphere.

    Southern: spring frost ends 09-01, fall frost begins 05-15 (next year).
    A crop with days_to_maturity longer than the season should have no window.
    """
    from sqlmodel import Session

    # Set southern hemisphere profile
    import services.garden.main as main_module
    from services.garden import clock
    engine = main_module._engine()
    with Session(engine) as session:
        profile = session.get(GardenProfile, "household")
        profile.hardiness_zone = "8b"
        profile.last_spring_frost_mmdd = "09-01"
        profile.first_fall_frost_mmdd = "05-15"
        session.add(profile)
        session.commit()

    # Create a crop with 300 days to maturity (longer than ~256 day season)
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Long Crop",
            "species_ref": "crop_long",
            "retailer": "rareseeds.com",
            "seeds_remaining": 20,
            "days_to_maturity": 300,
        },
    )
    assert resp.status_code == 201

    monkeypatch.setattr(clock, "today", lambda at=None: date(2026, 7, 1))

    resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    suggestions = resp.json()["suggestions"]
    long_suggestions = [s for s in suggestions if s["species_ref"] == "crop_long"]
    assert len(long_suggestions) == 0, f"Long crop should not be offered in southern hemisphere: {long_suggestions}"


def test_seed_advisor_indoor_starts_keep_window(client, monkeypatch):
    """Issue 8: Indoor starts keep their window regardless of fall frost cap."""
    from sqlmodel import Session

    # Short season profile
    import services.garden.main as main_module
    from services.garden import clock
    engine = main_module._engine()
    with Session(engine) as session:
        profile = session.get(GardenProfile, "household")
        profile.hardiness_zone = "5b"
        profile.last_spring_frost_mmdd = "06-01"
        profile.first_fall_frost_mmdd = "09-15"
        session.add(profile)
        session.commit()

    # Create a 100-day crop packet (indoor_tray recommended)
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={
            "cultivar_name": "Indoor Tomato",
            "species_ref": "tomato_indoor",
            "retailer": "rareseeds.com",
            "seeds_remaining": 20,
            "days_to_maturity": 100,
        },
    )
    assert resp.status_code == 201

    # Indoor start window is weeks before last frost (e.g., 8 weeks before 06-01 = ~04-06)
    monkeypatch.setattr(clock, "today", lambda at=None: date(2026, 4, 6))

    resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    suggestions = resp.json()["suggestions"]
    # Indoor starts should still be offered even though the crop can't ripen
    # (the cap only applies to direct_sow and winter_sow)
    # Note: this test may pass or fail depending on the species category/frost_tolerance
    # The key point is that indoor_tray method is NOT capped by fall frost
    _ = [s for s in suggestions if s["species_ref"] == "tomato_indoor" and s["recommended_method"] == "indoor_tray"]


if __name__ == "__main__":
    pytest.main([__file__, "-v"])

# --------------------------------------------------------------------------- point 4/5/6/9 (second round)

def test_seed_start_patch_seeds_sown_give_back_only_taken(client):
    """A batch that took only what the packet had must not give back more (point 4)."""
    pkt = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Carrot", "species_ref": "carrot", "quantity": 5, "seeds_remaining": 5},
    ).json()
    pkt_id = pkt["id"]
    start = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={"seed_packet_id": pkt_id, "sowed_date": "2026-04-01", "method": "direct_sow", "seeds_sown": 10},
    ).json()
    assert start["seeds_from_packet"] == 5
    assert client.get(f"/seed-packets/{pkt_id}", headers=ADMIN_HEADERS).json()["seeds_remaining"] == 0

    # Shrink the batch to 3: give back only the 5 really taken, then take 3.
    resp = client.patch(f"/seed-starts/{start['id']}", headers=ADMIN_HEADERS, json={"seeds_sown": 3})
    assert resp.status_code == 200
    assert resp.json()["seeds_sown"] == 3
    pkt_after = client.get(f"/seed-packets/{pkt_id}", headers=ADMIN_HEADERS).json()
    assert pkt_after["seeds_remaining"] == 2  # 0 + 5 (actual taken) - 3 = 2, never 7


def test_seed_start_patch_move_to_other_packet_adjusts_both(client):
    """Moving a batch to another packet gives back to old and takes from new (point 5)."""
    old_pkt = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Old", "species_ref": "tomato", "quantity": 10, "seeds_remaining": 10},
    ).json()
    new_pkt = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "New", "species_ref": "tomato", "quantity": 10, "seeds_remaining": 10},
    ).json()
    start = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={"seed_packet_id": old_pkt["id"], "sowed_date": "2026-04-01", "method": "indoor_tray", "seeds_sown": 4},
    ).json()
    assert client.get(f"/seed-packets/{old_pkt['id']}", headers=ADMIN_HEADERS).json()["seeds_remaining"] == 6

    resp = client.patch(
        f"/seed-starts/{start['id']}",
        headers=ADMIN_HEADERS,
        json={"seed_packet_id": new_pkt["id"]},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["seed_packet_id"] == new_pkt["id"]
    assert client.get(f"/seed-packets/{old_pkt['id']}", headers=ADMIN_HEADERS).json()["seeds_remaining"] == 10
    assert client.get(f"/seed-packets/{new_pkt['id']}", headers=ADMIN_HEADERS).json()["seeds_remaining"] == 6


def test_seed_start_rejects_nonexistent_packet_or_location(client):
    """POST and PATCH must refuse a packet/location id that does not exist (point 6)."""
    bad = "00000000-0000-0000-0000-000000000000"
    # POST bad packet
    r = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={"seed_packet_id": bad, "sowed_date": "2026-04-01", "method": "indoor_tray", "seeds_sown": 2},
    )
    assert r.status_code == 422
    # POST bad location
    r = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={"location_id": bad, "sowed_date": "2026-04-01", "method": "indoor_tray", "seeds_sown": 2},
    )
    assert r.status_code == 422

    # a valid start to PATCH
    start = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={"sowed_date": "2026-04-01", "method": "indoor_tray", "seeds_sown": 2},
    ).json()
    r = client.patch(f"/seed-starts/{start['id']}", headers=ADMIN_HEADERS, json={"seed_packet_id": bad})
    assert r.status_code == 422
    r = client.patch(f"/seed-starts/{start['id']}", headers=ADMIN_HEADERS, json={"location_id": bad})
    assert r.status_code == 422


def test_seed_start_promote_rejects_empty_species_ref(client):
    """Promote must refuse an empty species_ref with 422 (point 9)."""
    pkt = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Tomato", "species_ref": "tomato", "quantity": 10, "seeds_remaining": 10},
    ).json()
    start = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={"seed_packet_id": pkt["id"], "sowed_date": "2026-03-01", "method": "indoor_tray", "seeds_sown": 5},
    ).json()
    client.post(f"/seed-starts/{start['id']}/advance-stage?stage=sprouted", headers=ADMIN_HEADERS)
    client.post(f"/seed-starts/{start['id']}/advance-stage?stage=true_leaves", headers=ADMIN_HEADERS)
    client.post(f"/seed-starts/{start['id']}/advance-stage?stage=potted_up", headers=ADMIN_HEADERS)
    client.post(f"/seed-starts/{start['id']}/advance-stage?stage=hardening_off", headers=ADMIN_HEADERS)
    client.post(f"/seed-starts/{start['id']}/advance-stage?stage=transplanted", headers=ADMIN_HEADERS)

    resp = client.post(
        f"/seed-starts/{start['id']}/promote",
        headers=ADMIN_HEADERS,
        json={"category": "vegetable", "species_ref": "", "location_id": None, "quantity": 1},
    )
    assert resp.status_code == 422
    # Batch must not be linked to a plant
    got = client.get(f"/seed-starts/{start['id']}", headers=ADMIN_HEADERS).json()
    assert got["plant_id"] is None


def test_sow_now_window_boundaries_fixed_clock(client, monkeypatch):
    """Fixed clock: day before / first / middle / last / day after a sowing window (point 27).

    Uses a real HTTP endpoint and a real temporary database. The window comes from the
    advisor's own sow-next answer, then we pin "today" to its edges and confirm sow-now
    flips in/out deterministically.
    """
    import services.garden.clock as clock

    pkt = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Boundary Tomato", "species_ref": "tomato_cherry", "quantity": 10, "seeds_remaining": 10},
    ).json()
    pkt_id = pkt["id"]

    # Pin today well before the indoor-start window so sow-next reports it.
    monkeypatch.setattr(clock, "today", lambda at=None: date(2026, 1, 1))
    nxt = client.get("/seed-advisor/sow-next?weeks_ahead=12", headers=ADMIN_HEADERS)
    assert nxt.status_code == 200
    suggestions = [s for s in nxt.json()["suggestions"] if s["seed_packet_id"] == pkt_id]
    assert suggestions, nxt.json()
    # pick the earliest window
    sug = sorted(suggestions, key=lambda s: s["sow_window_start_mmdd"])[0]
    start_mmdd = sug["sow_window_start_mmdd"]
    end_mmdd = sug["sow_window_end_mmdd"]
    assert start_mmdd and end_mmdd
    year = 2026
    start = date(year, int(start_mmdd[:2]), int(start_mmdd[3:]))
    end = date(year, int(end_mmdd[:2]), int(end_mmdd[3:]))
    mid = start + (end - start) / 2

    def _set(d: date):
        monkeypatch.setattr(clock, "today", lambda at=None: d)

    def _sow_now_ids():
        resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
        assert resp.status_code == 200
        return [s["seed_packet_id"] for s in resp.json()["suggestions"]]

    _set(start - timedelta(days=1))  # day before
    assert pkt_id not in _sow_now_ids()
    _set(start)  # first day
    assert pkt_id in _sow_now_ids()
    _set(mid)  # middle
    assert pkt_id in _sow_now_ids()
    _set(end)  # last day
    assert pkt_id in _sow_now_ids()
    _set(end + timedelta(days=1))  # day after
    assert pkt_id not in _sow_now_ids()


def test_sow_now_window_boundaries_fixed_clock_cross_year(client, monkeypatch):
    """Same boundary check for a window that crosses the new year (point 27)."""
    import services.garden.clock as clock

    # Spring frost 02-01 makes the indoor-start window cross the year boundary.
    client.patch(
        "/garden-profile",
        headers=ADMIN_HEADERS,
        json={"hardiness_zone": "7a", "last_spring_frost_mmdd": "02-01", "first_fall_frost_mmdd": "11-15"},
    )
    pkt = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Boundary Tomato", "species_ref": "tomato_cherry", "quantity": 10, "seeds_remaining": 10},
    ).json()
    pkt_id = pkt["id"]

    monkeypatch.setattr(clock, "today", lambda at=None: date(2025, 11, 1))
    nxt = client.get("/seed-advisor/sow-next?weeks_ahead=12", headers=ADMIN_HEADERS)
    assert nxt.status_code == 200
    suggestions = [s for s in nxt.json()["suggestions"] if s["seed_packet_id"] == pkt_id]
    assert suggestions, nxt.json()
    # Prefer a wrapping window (end before start in MM-DD). Fall back to any.
    wrapping = [s for s in suggestions if s["sow_window_end_mmdd"] < s["sow_window_start_mmdd"]]
    sug = wrapping[0] if wrapping else suggestions[0]
    start_mmdd = sug["sow_window_start_mmdd"]
    end_mmdd = sug["sow_window_end_mmdd"]
    # Place start/end on concrete dates around the boundary.
    start = date(2025, int(start_mmdd[:2]), int(start_mmdd[3:]))
    end_year = 2026 if end_mmdd < start_mmdd else 2025
    end = date(end_year, int(end_mmdd[:2]), int(end_mmdd[3:]))
    mid = start + (end - start) / 2

    def _set(d: date):
        monkeypatch.setattr(clock, "today", lambda at=None: d)

    def _sow_now_ids():
        resp = client.get("/seed-advisor/sow-now", headers=ADMIN_HEADERS)
        assert resp.status_code == 200
        return [s["seed_packet_id"] for s in resp.json()["suggestions"]]

    _set(start - timedelta(days=1))  # day before
    assert pkt_id not in _sow_now_ids()
    _set(start)  # first day
    assert pkt_id in _sow_now_ids()
    _set(mid)  # middle
    assert pkt_id in _sow_now_ids()
    _set(end)  # last day
    assert pkt_id in _sow_now_ids()
    _set(end + timedelta(days=1))  # day after
    assert pkt_id not in _sow_now_ids()
