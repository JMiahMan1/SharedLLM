"""Tests for Phase 9 Seed Packet Vault, viability clock, lineage, and import endpoints."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.config import INTERNAL_SECRET
from services.garden import main as garden_main
from services.garden.seed_retailer import compute_viability_estimate


@pytest.fixture
def garden_client(tmp_path, monkeypatch):
    monkeypatch.setenv("GARDEN_DATABASE_URL", f"sqlite:///{tmp_path / 'garden.db'}")
    monkeypatch.setenv("PLANT_SEED_PATH", str(tmp_path / "missing-seed.db"))
    garden_main.app.state.engine = None
    garden_main._SEED = None
    with TestClient(
        garden_main.app,
        headers={"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": "mom", "X-User-Role": "mother"},
    ) as client:
        yield client
    garden_main.app.state.engine = None
    garden_main._SEED = None


def test_viability_decay_clock_species_aware_and_paper_towel_override():
    # Onions decay faster (2-yr shelf life) than tomatoes (5-yr shelf life)
    onion_pct, onion_status = compute_viability_estimate(species_ref="red_onion", lot_year="2022", now_year=2026)
    tomato_pct, tomato_status = compute_viability_estimate(species_ref="cherokee_purple_tomato", lot_year="2022", now_year=2026)
    assert onion_pct is not None and tomato_pct is not None
    assert onion_pct < tomato_pct
    assert tomato_status in ("fresh", "aging")
    assert onion_status in ("test_recommended", "expired")

    # Recent paper-towel germination test overrides age decay estimate
    tested_pct, tested_status = compute_viability_estimate(
        species_ref="red_onion",
        lot_year="2021",
        viability_test_pct=88.0,
        viability_tested_at="2026-02-01",
        now_year=2026,
    )
    assert tested_pct == 88.0
    assert tested_status == "fresh"


def test_seed_packet_crud_viability_and_home_saved_lineage(garden_client: TestClient):
    # 1. Create parent purchase packet
    r1 = garden_client.post(
        "/seed-packets",
        json={
            "cultivar_name": "Cherokee Purple Tomato",
            "species_ref": "cherokee_purple_tomato",
            "retailer": "rareseeds.com",
            "lot_year": "2024",
            "packet_count": 25,
            "seeds_remaining": 20,
            "price_cents": 399,
            "heirloom": True,
            "open_pollinated": True,
            "source": "retailer_import",
        },
    )
    assert r1.status_code == 201, r1.text
    parent = r1.json()
    assert parent["generation"] == 0
    assert parent["viability_estimate_pct"] is not None
    assert parent["reviewed_by"] == "mom"

    # 2. Save home-saved offspring packet; generation auto-increments to 1
    r2 = garden_client.post(
        "/seed-packets",
        json={
            "cultivar_name": "Cherokee Purple Tomato (2025 saved)",
            "species_ref": "cherokee_purple_tomato",
            "retailer": "home_saved",
            "lot_year": "2025",
            "parent_plant_id": parent["id"],
            "isolation_notes": "Bagged blossoms",
            "source": "home_saved",
        },
    )
    assert r2.status_code == 201, r2.text
    child = r2.json()
    assert child["generation"] == 1

    # 3. Detail view exposes full lineage
    detail = garden_client.get(f"/seed-packets/{child['id']}")
    assert detail.status_code == 200
    assert detail.json()["lineage"]["ancestors"][0]["id"] == parent["id"]

    parent_detail = garden_client.get(f"/seed-packets/{parent['id']}")
    assert parent_detail.json()["lineage"]["offspring"][0]["id"] == child["id"]

    # 4. Log a paper-towel viability test via PATCH
    patched = garden_client.patch(
        f"/seed-packets/{parent['id']}",
        json={"viability_test_pct": 92.0, "seeds_remaining": 15},
    )
    assert patched.status_code == 200
    assert patched.json()["viability_estimate_pct"] == 92.0
    assert patched.json()["viability_status"] == "fresh"
    assert patched.json()["seeds_remaining"] == 15

    # 5. List filter + delete
    listed = garden_client.get("/seed-packets", params={"source": "home_saved"})
    assert listed.status_code == 200
    assert listed.json()["count"] == 1

    deleted = garden_client.delete(f"/seed-packets/{child['id']}")
    assert deleted.status_code == 200
    assert garden_client.get(f"/seed-packets/{child['id']}").status_code == 404


def test_seed_packet_import_endpoints_never_auto_save(garden_client: TestClient):
    # Paste-text import returns reviewable draft and does NOT create a row
    resp = garden_client.post(
        "/seed-packets/import/paste",
        json={"text": "Organic heirloom tomato. Germination: 7-10 days at 75F. Days to maturity: 75-80. USDA zone 5-9."},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["auto_saved"] is False
    assert payload["draft"]["germ_days_min"] == 7
    assert payload["draft"]["germ_days_max"] == 10
    assert payload["draft"]["days_to_maturity"] == 80
    assert payload["draft"]["usda_zone_min"] == 5
    assert payload["draft"]["usda_zone_max"] == 9
    assert garden_client.get("/seed-packets").json()["count"] == 0

    # SSRF-blocked URL returns 400
    bad = garden_client.post(
        "/seed-packets/import/url",
        json={"url": "http://127.0.0.1:8080/internal"},
    )
    assert bad.status_code == 400
