"""Review-fix tests for seed_starts (points 1-8).

Each test hits the real HTTP endpoint against a real temporary database.
"""
from __future__ import annotations

from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from scripts.build_plants_seed import build_seed
from services.garden.main import app
from services.garden.models import GardenProfile, SeedPacket
from services.garden.seed_advisor import _compute_sowing_window, _is_in_sowing_window


ADMIN_HEADERS = {
    "X-Internal-Secret": "test-secret",
    "X-User-Id": "mother",
    "X-User-Role": "mother",
    "X-Is-Admin": "true",
    "X-Family-Manage": "true",
}


@pytest.fixture()
def client(tmp_path, monkeypatch):
    seed_path = tmp_path / "plants-seed.db"
    build_seed(seed_path)
    db_url = f"sqlite:///{tmp_path / 'garden.db'}"
    import services.garden.main as main_module

    main_module.app.state.engine = None
    main_module._SEED = None
    monkeypatch.setenv("GARDEN_DATABASE_URL", db_url)
    monkeypatch.setenv("PLANT_SEED_PATH", str(seed_path))

    engine = main_module._engine()
    SQLModel.metadata.create_all(engine)
    main_module.app.state.engine = engine
    with Session(engine) as session:
        session.add(
            GardenProfile(
                user_id="household",
                hardiness_zone="7b",
                last_spring_frost_mmdd="04-15",
                first_fall_frost_mmdd="10-15",
            )
        )
        session.commit()
    return TestClient(app)


def _packet(client, seeds_remaining=5, species_ref="tomato-brandywine"):
    resp = client.post(
        "/seed-packets",
        headers=ADMIN_HEADERS,
        json={"cultivar_name": "Test", "species_ref": species_ref, "seeds_remaining": seeds_remaining},
    )
    assert resp.status_code == 201
    return resp.json()["id"]


def _start(client, packet_id=None, seeds_sown=10, **extra):
    body = {"sowed_date": "2026-03-01", "method": "indoor_tray", "seeds_sown": seeds_sown}
    if packet_id:
        body["seed_packet_id"] = packet_id
    body.update(extra)
    resp = client.post("/seed-starts", headers=ADMIN_HEADERS, json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


# Point 1: jumping stages stamps each date independently and never invents a sprout date.
def test_point1_jump_stamps_target_date_only(client):
    s = _start(client)
    # Jump straight to potted_up: must stamp potted_up_date, must NOT invent first_sprout_date.
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"stage": "potted_up"})
    assert r.status_code == 200
    body = r.json()
    assert body["potted_up_date"] is not None
    assert body["first_sprout_date"] is None
    assert body["harden_off_start"] is None
    assert body["transplanted_date"] is None


def test_point1_jump_to_hardening_off_stamps_only_harden_off(client):
    s = _start(client)
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"stage": "hardening_off"})
    assert r.status_code == 200
    body = r.json()
    assert body["harden_off_start"] is not None
    assert body["first_sprout_date"] is None
    assert body["potted_up_date"] is None
    assert body["transplanted_date"] is None


def test_point1_sprouted_stamps_first_sprout_date(client):
    s = _start(client)
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"stage": "sprouted"})
    assert r.status_code == 200
    body = r.json()
    assert body["first_sprout_date"] is not None


# Point 2: null for NOT NULL columns returns 422, not 500.
@pytest.mark.parametrize("field", ["heat_mat", "grow_light", "humidity_dome", "sprouted_count"])
def test_point2_patch_null_not_null_column_returns_422(client, field):
    s = _start(client)
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={field: None})
    assert r.status_code == 422, (field, r.status_code, r.text)


# Point 3: sprouted_count cannot exceed seeds_sown (either side sent).
def test_point3_patch_seeds_sown_below_sprouted_count_rejected(client):
    s = _start(client)
    # set sprouted_count to 5
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"sprouted_count": 5})
    assert r.status_code == 200
    # lower seeds_sown below sprouted_count
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"seeds_sown": 3})
    assert r.status_code == 422


def test_point3_patch_sprouted_above_sown_rejected(client):
    s = _start(client, seeds_sown=5)
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"sprouted_count": 6})
    assert r.status_code == 422


# Point 4: seeds left uses actual taken amount, never exceeds what existed.
def test_point4_shrink_batch_does_not_over_return_seeds(client):
    pid = _packet(client, seeds_remaining=5)
    s = _start(client, packet_id=pid, seeds_sown=10)
    # packet had 5, batch took 10 => only 5 actually taken, packet at 0
    pkt = client.get(f"/seed-packets/{pid}", headers=ADMIN_HEADERS).json()
    assert pkt["seeds_remaining"] == 0

    # shrink batch to 3: should give back only 2 (5 taken - 3), not 7
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"seeds_sown": 3})
    assert r.status_code == 200
    pkt = client.get(f"/seed-packets/{pid}", headers=ADMIN_HEADERS).json()
    assert pkt["seeds_remaining"] == 2


# Point 5: moving batch to another packet returns seeds to old and takes from new.
def test_point5_move_batch_transfers_seeds_between_packets(client):
    old_pid = _packet(client, seeds_remaining=10)
    new_pid = _packet(client, seeds_remaining=8)
    s = _start(client, packet_id=old_pid, seeds_sown=4)

    pkt_old = client.get(f"/seed-packets/{old_pid}", headers=ADMIN_HEADERS).json()
    pkt_new = client.get(f"/seed-packets/{new_pid}", headers=ADMIN_HEADERS).json()
    assert pkt_old["seeds_remaining"] == 6
    assert pkt_new["seeds_remaining"] == 8

    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"seed_packet_id": new_pid})
    assert r.status_code == 200
    pkt_old = client.get(f"/seed-packets/{old_pid}", headers=ADMIN_HEADERS).json()
    pkt_new = client.get(f"/seed-packets/{new_pid}", headers=ADMIN_HEADERS).json()
    assert pkt_old["seeds_remaining"] == 10  # returned
    assert pkt_new["seeds_remaining"] == 4   # taken


# Point 6: nonexistent seed_packet_id / location_id -> 422.
def test_point6_post_nonexistent_packet_rejected(client):
    r = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={"sowed_date": "2026-03-01", "method": "indoor_tray", "seeds_sown": 5, "seed_packet_id": "nope"},
    )
    assert r.status_code == 422


def test_point6_post_nonexistent_location_rejected(client):
    r = client.post(
        "/seed-starts",
        headers=ADMIN_HEADERS,
        json={"sowed_date": "2026-03-01", "method": "indoor_tray", "seeds_sown": 5, "location_id": "nope"},
    )
    assert r.status_code == 422


def test_point6_patch_nonexistent_packet_rejected(client):
    s = _start(client)
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"seed_packet_id": "nope"})
    assert r.status_code == 422


def test_point6_patch_nonexistent_location_rejected(client):
    s = _start(client)
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"location_id": "nope"})
    assert r.status_code == 422


# Point 7: promoting a failed batch returns 409, not 500.
def test_point7_promote_failed_batch_returns_409(client):
    s = _start(client)
    r = client.patch(f"/seed-starts/{s['id']}", headers=ADMIN_HEADERS, json={"stage": "failed"})
    assert r.status_code == 200
    r = client.post(
        f"/seed-starts/{s['id']}/promote",
        headers=ADMIN_HEADERS,
        json={"category": "vegetable", "species_ref": "tomato-brandywine", "nickname": "X"},
    )
    assert r.status_code == 409
    assert "failed" in r.json()["detail"].lower()


# Point 8: crop that cannot ripen is not offered; indoor keeps window.
def test_point8_direct_sow_no_window_when_crop_cannot_ripen():
    # last frost 06-01, first frost 09-15, 100 day pumpkin sown direct
    # direct sow 2 weeks after last frost => start 06-15, cap 09-15-100 = 06-07 => no window
    species = {"direct_sow_weeks_before_last_frost": -2, "days_to_maturity": 100}
    start, end = _compute_sowing_window(species, "06-01", "09-15", "direct_sow")
    assert (start, end) == (None, None)


def test_point8_indoor_keeps_window_even_if_crop_cannot_ripen_outdoors():
    species = {
        "seed_start_weeks_before_last_frost": 6,
        "direct_sow_weeks_before_last_frost": -2,
        "days_to_maturity": 100,
    }
    start, end = _compute_sowing_window(species, "06-01", "09-15", "indoor_tray")
    assert start is not None and end is not None


def test_point8_normal_direct_sow_window_still_works():
    # Can ripen easily: 60 day crop, long season.
    species = {"direct_sow_weeks_before_last_frost": 2, "days_to_maturity": 60}
    start, end = _compute_sowing_window(species, "05-15", "10-15", "direct_sow")
    assert start == "05-01"
    assert end == "05-22"


# Window boundary tests (fixed clock / date comparisons).
def test_window_boundaries_normal_window():
    # A window 04-01 to 04-21
    assert not _is_in_sowing_window("04-01", "04-21", date(2026, 3, 31))  # day before
    assert _is_in_sowing_window("04-01", "04-21", date(2026, 4, 1))       # first day
    assert _is_in_sowing_window("04-01", "04-21", date(2026, 4, 10))      # middle
    assert _is_in_sowing_window("04-01", "04-21", date(2026, 4, 21))      # last day
    assert not _is_in_sowing_window("04-01", "04-21", date(2026, 4, 22))  # day after


def test_window_boundaries_cross_new_year():
    # A window that wraps: 12-15 to 01-15
    assert not _is_in_sowing_window("12-15", "01-15", date(2026, 12, 14))  # day before
    assert _is_in_sowing_window("12-15", "01-15", date(2026, 12, 15))      # first day
    assert _is_in_sowing_window("12-15", "01-15", date(2026, 12, 31))      # middle (Dec side)
    assert _is_in_sowing_window("12-15", "01-15", date(2027, 1, 5))        # middle (Jan side)
    assert _is_in_sowing_window("12-15", "01-15", date(2027, 1, 15))       # last day
    assert not _is_in_sowing_window("12-15", "01-15", date(2027, 1, 16))   # day after
