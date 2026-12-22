"""Tests for Phase 9 Seed Reviews, Multi-Site Price Checks & Total Landed Cost Cart Optimizer."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.config import INTERNAL_SECRET
from services.garden import main as garden_main


@pytest.fixture
def garden_client(tmp_path, monkeypatch):
    monkeypatch.setenv("GARDEN_DATABASE_URL", f"sqlite:///{tmp_path / 'garden.db'}")
    monkeypatch.setenv("PLANT_SEED_PATH", str(tmp_path / "missing-seed.db"))
    garden_main.app.state.engine = None
    garden_main._SEED = None
    with TestClient(
        garden_main.app,
        headers={"X-Internal-Secret": INTERNAL_SECRET, "X-User-Id": "dad", "X-User-Role": "father"},
    ) as client:
        yield client
    garden_main.app.state.engine = None
    garden_main._SEED = None


def test_seed_reviews_crud_and_species_aggregation(garden_client: TestClient):
    r1 = garden_client.post(
        "/seed-reviews",
        json={
            "species_key": "cherokee_purple_tomato",
            "rating": 5,
            "would_buy_again": True,
            "germination_quality": "excellent",
            "seeds_sown": 20,
            "plants_germinated": 18,
            "zone": "7b",
            "flavor_notes": "Rich and smoky, better than catalog",
        },
    )
    assert r1.status_code == 201, r1.text
    rev1 = r1.json()
    assert rev1["grower"] == "dad"
    assert rev1["germination_rate_pct"] == 90.0

    r2 = garden_client.post(
        "/seed-reviews",
        json={
            "species_key": "cherokee_purple_tomato",
            "rating": 3,
            "would_buy_again": False,
            "germination_quality": "average",
            "seeds_sown": 10,
            "plants_germinated": 6,
            "zone": "7b",
        },
    )
    assert r2.status_code == 201

    agg = garden_client.get("/seed-reviews/species/cherokee_purple_tomato")
    assert agg.status_code == 200
    summary = agg.json()
    assert summary["total_reviews"] == 2
    assert summary["avg_rating"] == 4.0
    assert summary["would_buy_again_pct"] == 50.0
    assert summary["avg_germination_rate_pct"] == 75.0

    # Patch updates germination rate automatically
    patched = garden_client.patch(
        f"/seed-reviews/{rev1['id']}",
        json={"plants_germinated": 16, "rating": 4},
    )
    assert patched.status_code == 200
    assert patched.json()["germination_rate_pct"] == 80.0
    assert patched.json()["rating"] == 4

    assert garden_client.delete(f"/seed-reviews/{rev1['id']}").status_code == 200
    assert garden_client.get(f"/seed-reviews/{rev1['id']}").status_code == 404


def test_seed_price_checks_cart_optimizer_consolidates_shipping_and_parity(garden_client: TestClient):
    # Retailer A: cheaper base prices individually, $6 shipping, free shipping at $10
    # Retailer B: slightly cheaper on tomato alone ($3.50 vs $4.00) with $6 shipping (threshold $25)
    # Retailer C: only carries basil ($3.00 + $7 shipping)
    offers = [
        {"species_key": "tomato", "retailer": "retailer_a", "base_price": 4.00, "shipping_cost": 6.00, "shipping_threshold": 10.00, "quantity": 40, "kind": "standard"},
        {"species_key": "pepper", "retailer": "retailer_a", "base_price": 4.00, "shipping_cost": 6.00, "shipping_threshold": 10.00, "quantity": 30, "kind": "standard"},
        {"species_key": "basil", "retailer": "retailer_a", "base_price": 3.50, "shipping_cost": 6.00, "shipping_threshold": 10.00, "quantity": 100, "kind": "standard"},
        {"species_key": "tomato", "retailer": "retailer_b", "base_price": 3.50, "shipping_cost": 6.00, "shipping_threshold": 25.00, "quantity": 40, "kind": "standard"},
        {"species_key": "tomato", "retailer": "retailer_b", "base_price": 4.50, "shipping_cost": 6.00, "shipping_threshold": 25.00, "quantity": 40, "kind": "organic"},
        {"species_key": "basil", "retailer": "retailer_c", "base_price": 3.00, "shipping_cost": 7.00, "shipping_threshold": 50.00, "quantity": 100, "kind": "standard"},
    ]
    for offer in offers:
        r = garden_client.post("/seed-prices", json=offer)
        assert r.status_code == 201, r.text

    # Buying all 3 at retailer_a costs $4.00 + $4.00 + $3.50 = $11.50 (meets $10 threshold -> $0 shipping!)
    # Splitting tomato to retailer_b ($3.50 + $6 ship = $9.50) + pepper/basil at retailer_a ($7.50 + $6 ship = $13.50) = $23.00!
    opt = garden_client.post(
        "/seed-prices/optimize-cart",
        json={"species_keys": ["tomato", "pepper", "basil", "unobtainium"]},
    )
    assert opt.status_code == 200, opt.text
    result = opt.json()
    assert result["recommended_retailers"] == ["retailer_a"]
    assert result["total_cost"] == 11.5
    assert result["retailer_shipping"] == {"retailer_a": 0.0}
    assert result["unavailable_species"] == ["unobtainium"]
    assert len(result["lines"]) == 3
    assert result["shipping_savings"] > 0

    # Organic parity comparison for tomato
    parity = garden_client.get("/seed-prices/parity/tomato")
    assert parity.status_code == 200
    p = parity.json()
    assert len(p["standard"]) == 2
    assert len(p["organic"]) == 1
    assert p["avg_organic_cost_per_seed"] > p["avg_standard_cost_per_seed"]
    assert p["organic_premium_pct"] > 0
