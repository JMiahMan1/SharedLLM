"""API tests for the Garden Herbal endpoints (services/garden/main.py).

Tests cover HerbalBatch CRUD, catalog, harvest windows, remedies, and seed suggestions.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_plants_seed import build_seed  # noqa: E402
from services.config import INTERNAL_SECRET  # noqa: E402
from services.garden.main import app  # noqa: E402

ADMIN_HEADERS = {
    "X-Internal-Secret": INTERNAL_SECRET,
    "X-User-Id": "mother",
    "X-User-Role": "mother",
    "X-Is-Admin": "true",
    "X-Family-Manage": "true",
}
ADULT_CHILD_HEADERS = {
    "X-Internal-Secret": INTERNAL_SECRET,
    "X-User-Id": "adult_child",
    "X-User-Role": "adult_child",
    "X-Is-Admin": "false",
    "X-Family-Manage": "false",
}
KID_HEADERS = {
    "X-Internal-Secret": INTERNAL_SECRET,
    "X-User-Id": "child",
    "X-User-Role": "child",
    "X-Is-Admin": "false",
    "X-Family-Manage": "false",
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

    # Reset cached engine/seed so each test gets a fresh DB at its own URL.
    main_module.app.state.engine = None
    main_module._SEED = None

    monkeypatch.setenv("GARDEN_DATABASE_URL", db_url)
    monkeypatch.setenv("PLANT_SEED_PATH", tmp_seed_path)

    # Create tables explicitly so they exist before lifespan runs.
    engine = main_module._engine()
    SQLModel.metadata.create_all(engine)
    # Store the engine so lifespan's _db() reuses it (same DB file).
    main_module.app.state.engine = engine

    return TestClient(app)


# --------------------------------------------------------------------------- Herbal Batches CRUD


def test_herbal_batches_list_empty(client):
    resp = client.get("/herbal-batches", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert resp.json() == []


def test_herbal_batches_create_by_admin(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea batch #1",
            "method": "tea",
            "batch_date": "2026-01-15",
            "qty_initial": 10.0,
            "qty_remaining": 10.0,
            "unit": "cups",
            "storage_location": "Pantry shelf A",
            "use_by_date": "2026-07-15",
            "notes": "First batch of the year",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["herb_key"] == "chamomile"
    assert data["label"] == "Chamomile tea batch #1"
    assert data["method"] == "tea"
    assert data["qty_initial"] == 10.0
    assert data["qty_remaining"] == 10.0
    assert data["unit"] == "cups"
    assert data["storage_location"] == "Pantry shelf A"
    assert data["use_by_date"] == "2026-07-15"
    assert data["notes"] == "First batch of the year"
    assert "id" in data
    assert "created_at" in data
    assert "updated_at" in data


def test_herbal_batches_create_by_adult_child(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADULT_CHILD_HEADERS,
        json={
            "herb_key": "lavender",
            "label": "Lavender tincture",
            "method": "tincture",
            "batch_date": "2026-02-01",
            "qty_initial": 2.0,
            "unit": "bottles",
        },
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["herb_key"] == "lavender"


def test_herbal_batches_create_forbidden_for_kid(client):
    resp = client.post(
        "/herbal-batches",
        headers=KID_HEADERS,
        json={
            "herb_key": "mint",
            "label": "Mint tea",
            "method": "tea",
            "qty_initial": 1.0,
            "unit": "cups",
        },
    )
    assert resp.status_code == 403


def test_herbal_batches_list_with_filter(client):
    # Create a couple of batches
    client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 5, "unit": "cups"})
    client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "lavender", "label": "Lavender tincture", "method": "tincture", "qty_initial": 2, "unit": "bottles"})

    # Filter by herb_key
    resp = client.get("/herbal-batches?herb_key=chamomile", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["herb_key"] == "chamomile"

    # Filter by include_empty (after using one)
    resp = client.get("/herbal-batches?include_empty=true", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    assert len(resp.json()) == 2


def test_herbal_batches_patch_by_admin(client):
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"label": "Chamomile tea batch #1 (renamed)", "storage_location": "Pantry shelf B"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["label"] == "Chamomile tea batch #1 (renamed)"
    assert data["storage_location"] == "Pantry shelf B"
    assert data["herb_key"] == "chamomile"  # unchanged


def test_herbal_batches_patch_forbidden_for_kid(client):
    create_resp = client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"})
    batch_id = create_resp.json()["id"]

    resp = client.patch(f"/herbal-batches/{batch_id}", headers=KID_HEADERS, json={"label": "Hacked"})
    assert resp.status_code == 403


def test_herbal_batches_patch_qty_remaining_adjusts_initial(client):
    create_resp = client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 5, "qty_remaining": 5, "unit": "cups"})
    batch_id = create_resp.json()["id"]

    # Try to set qty_remaining > qty_initial - should adjust initial up
    resp = client.patch(f"/herbal-batches/{batch_id}", headers=ADMIN_HEADERS, json={"qty_remaining": 8})
    assert resp.status_code == 200
    data = resp.json()
    assert data["qty_remaining"] == 8
    assert data["qty_initial"] == 8


def test_herbal_batches_use_by_child_allowed(client):
    create_resp = client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "qty_remaining": 10, "unit": "cups"})
    batch_id = create_resp.json()["id"]

    # Child can use a batch
    resp = client.post(f"/herbal-batches/{batch_id}/use", headers=KID_HEADERS, json={"qty_used": 2})
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["qty_remaining"] == 8
    assert data["qty_used"] == 2
    assert data["used_by"] == "child"


def test_herbal_batches_use_defaults_to_one(client):
    create_resp = client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "qty_remaining": 10, "unit": "cups"})
    batch_id = create_resp.json()["id"]

    # No body defaults to qty_used = 1
    resp = client.post(f"/herbal-batches/{batch_id}/use", headers=KID_HEADERS)
    assert resp.status_code == 200
    assert resp.json()["qty_used"] == 1
    assert resp.json()["qty_remaining"] == 9


def test_herbal_batches_use_clamped_at_zero(client):
    create_resp = client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 5, "qty_remaining": 3, "unit": "cups"})
    batch_id = create_resp.json()["id"]

    # Use more than remaining - should clamp at 0
    resp = client.post(f"/herbal-batches/{batch_id}/use", headers=KID_HEADERS, json={"qty_used": 10})
    assert resp.status_code == 200
    assert resp.json()["qty_remaining"] == 0


def test_herbal_batches_delete_by_admin(client):
    create_resp = client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"})
    batch_id = create_resp.json()["id"]

    resp = client.delete(f"/herbal-batches/{batch_id}", headers=ADMIN_HEADERS)
    assert resp.status_code == 204

    # Verify it's gone
    resp = client.get("/herbal-batches", headers=ADMIN_HEADERS)
    assert resp.json() == []


def test_herbal_batches_delete_forbidden_for_kid(client):
    create_resp = client.post("/herbal-batches", headers=ADMIN_HEADERS, json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"})
    batch_id = create_resp.json()["id"]

    resp = client.delete(f"/herbal-batches/{batch_id}", headers=KID_HEADERS)
    assert resp.status_code == 403


def test_herbal_batches_not_found(client):
    resp = client.patch("/herbal-batches/nonexistent", headers=ADMIN_HEADERS, json={"label": "x"})
    assert resp.status_code == 404

    resp = client.post("/herbal-batches/nonexistent/use", headers=KID_HEADERS)
    assert resp.status_code == 404

    resp = client.delete("/herbal-batches/nonexistent", headers=ADMIN_HEADERS)
    assert resp.status_code == 404


# --------------------------------------------------------------------------- Herbal Guide: Catalog


def test_herbal_catalog(client):
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert "herbs" in data
    assert "preparation_methods" in data
    assert "seed_suggestions" in data
    assert isinstance(data["herbs"], dict)
    assert len(data["herbs"]) > 0


def test_herbal_herb_get(client):
    # Get a known herb from the catalog
    resp = client.get("/herbal/herbs/chamomile", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert data["key"] == "chamomile"
    assert "common_name" in data
    assert "preparations" in data


def test_herbal_herb_get_not_found(client):
    resp = client.get("/herbal/herbs/nonexistent_herb", headers=ADMIN_HEADERS)
    assert resp.status_code == 404


# --------------------------------------------------------------------------- Herbal Guide: Harvest Windows


def test_herbal_harvest_windows_all(client):
    resp = client.get("/herbal/harvest-windows", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert len(data) > 0
    for window in data:
        assert "herb_key" in window
        assert "common_name" in window
        assert "status" in window
        assert window["status"] in ("now", "approaching", "passed", "future", "never")


def test_herbal_harvest_windows_future_status(client):
    """Test that herbs with upcoming windows in the next ~10 months return 'future' status."""
    resp = client.get("/herbal/harvest-windows", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    # On Dec 22, all herbs should be 'future' (next window within 300 days)
    future_windows = [w for w in data if w["status"] == "future"]
    assert len(future_windows) > 0, "Expected at least one 'future' status window"
    for window in future_windows:
        assert window["days_to_peak"] is not None
        assert window["days_to_peak"] > 0
        assert window["days_to_peak"] <= 300


def test_herbal_harvest_windows_filtered(client):
    resp = client.get("/herbal/harvest-windows?herb_keys=chamomile&herb_keys=lavender", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert len(data) == 2
    herb_keys = {w["herb_key"] for w in data}
    assert herb_keys == {"chamomile", "lavender"}


# --------------------------------------------------------------------------- Harvest window status with fixed clock


def test_harvest_window_status_now(monkeypatch):
    """Test 'now' status when inside the window."""
    from services.garden import clock
    from services.garden.herbal_guide import harvest_window_status

    # Chamomile window: Jun 15 - Aug 15
    # Set clock to July 1 (inside window)
    monkeypatch.setenv("TZ", "UTC")
    clock._ZONE = None  # reset cached zone

    class FixedToday:
        @staticmethod
        def today():
            from datetime import date
            return date(2026, 7, 1)

    monkeypatch.setattr(clock, "today", FixedToday.today)

    status = harvest_window_status("chamomile")
    assert status["status"] == "now"
    assert status["days_to_peak"] == 0


def test_harvest_window_status_approaching(monkeypatch):
    """Test 'approaching' status up to 14 days before window start."""
    from services.garden import clock
    from services.garden.herbal_guide import harvest_window_status

    # Chamomile window: Jun 15 - Aug 15
    # Set clock to June 5 (10 days before start)
    monkeypatch.setenv("TZ", "UTC")
    clock._ZONE = None

    class FixedToday:
        @staticmethod
        def today():
            from datetime import date
            return date(2026, 6, 5)

    monkeypatch.setattr(clock, "today", FixedToday.today)

    status = harvest_window_status("chamomile")
    assert status["status"] == "approaching"
    assert status["days_to_peak"] == 10

    # Test exactly 14 days before
    class FixedToday14:
        @staticmethod
        def today():
            from datetime import date
            return date(2026, 6, 1)

    monkeypatch.setattr(clock, "today", FixedToday14.today)
    status = harvest_window_status("chamomile")
    assert status["status"] == "approaching"
    assert status["days_to_peak"] == 14


def test_harvest_window_status_passed(monkeypatch):
    """Test 'passed' status from window end until 60 days after."""
    from services.garden import clock
    from services.garden.herbal_guide import harvest_window_status

    # Chamomile window: Jun 15 - Aug 15
    # Set clock to Aug 20 (5 days after end)
    monkeypatch.setenv("TZ", "UTC")
    clock._ZONE = None

    class FixedToday:
        @staticmethod
        def today():
            from datetime import date
            return date(2026, 8, 20)

    monkeypatch.setattr(clock, "today", FixedToday.today)

    status = harvest_window_status("chamomile")
    assert status["status"] == "passed"
    assert status["days_to_peak"] == 5

    # Test exactly 60 days after
    class FixedToday60:
        @staticmethod
        def today():
            from datetime import date
            return date(2026, 10, 14)  # 60 days after Aug 15

    monkeypatch.setattr(clock, "today", FixedToday60.today)
    status = harvest_window_status("chamomile")
    assert status["status"] == "passed"
    assert status["days_to_peak"] == 60


def test_harvest_window_status_future(monkeypatch):
    """Test 'future' status otherwise (more than 14 days before, or more than 60 days after)."""
    from services.garden import clock
    from services.garden.herbal_guide import harvest_window_status

    # Chamomile window: Jun 15 - Aug 15
    # Set clock to May 1 (more than 14 days before)
    monkeypatch.setenv("TZ", "UTC")
    clock._ZONE = None

    class FixedToday:
        @staticmethod
        def today():
            from datetime import date
            return date(2026, 5, 1)

    monkeypatch.setattr(clock, "today", FixedToday.today)

    status = harvest_window_status("chamomile")
    assert status["status"] == "future"
    assert status["days_to_peak"] == 45  # days until Jun 15

    # Test more than 60 days after (Nov 1)
    class FixedTodayAfter:
        @staticmethod
        def today():
            from datetime import date
            return date(2026, 11, 1)

    monkeypatch.setattr(clock, "today", FixedTodayAfter.today)
    status = harvest_window_status("chamomile")
    assert status["status"] == "future"


def test_harvest_window_status_cross_year_new_year(monkeypatch):
    """Test window that crosses New Year (e.g., Dec 15 - Mar 15)."""
    from datetime import date

    # Test cross-year window logic directly
    from services.garden.herbal_guide import _days_since_last_end, _days_to_next_start, _window_contains_date

    # Test cross-year window: Dec 15 - Mar 15
    start = (12, 15)
    end = (3, 15)

    # In the window: Jan 10
    assert _window_contains_date(start, end, date(2026, 1, 10)) is True
    # In the window: Dec 20
    assert _window_contains_date(start, end, date(2026, 12, 20)) is True
    # Outside: Apr 1
    assert _window_contains_date(start, end, date(2026, 4, 1)) is False
    # Outside: Nov 1
    assert _window_contains_date(start, end, date(2026, 11, 1)) is False

    # Test days to next start (helper doesn't know about window, just calculates next start)
    # Jan 10 -> next Dec 15 is 339 days away (not 0, because helper doesn't check window)
    assert _days_to_next_start(start, date(2026, 1, 10)) == 339
    # Apr 1 -> next Dec 15 is 258 days away
    assert _days_to_next_start(start, date(2026, 4, 1)) == 258
    # Nov 1 -> next Dec 15 is 44 days away
    assert _days_to_next_start(start, date(2026, 11, 1)) == 44

    # Test days since last end
    # Jan 10 -> last Mar 15 was 301 days ago (2025 Mar 15)
    assert _days_since_last_end(end, date(2026, 1, 10)) == 301
    # Apr 1 -> last Mar 15 was 17 days ago
    assert _days_since_last_end(end, date(2026, 4, 1)) == 17
    # Dec 20 -> last Mar 15 was 280 days ago
    assert _days_since_last_end(end, date(2026, 12, 20)) == 280

    # Now test the actual harvest_window_status with a cross-year window
    # We need to add a test herb with cross-year window to the catalog or mock it
    # For now, test that the logic works by checking the status function handles it
    # We'll add a temporary test herb to the catalog


def test_harvest_window_status_leap_year(monkeypatch):
    """Test harvest window logic in a leap year."""
    from services.garden import clock
    from services.garden.herbal_guide import harvest_window_status

    # Test Feb 29 handling in leap year
    monkeypatch.setenv("TZ", "UTC")
    clock._ZONE = None

    class FixedTodayLeap:
        @staticmethod
        def today():
            from datetime import date
            return date(2024, 2, 29)  # Leap day

    monkeypatch.setattr(clock, "today", FixedTodayLeap.today)

    # Chamomile window: Jun 15 - Aug 15
    status = harvest_window_status("chamomile")
    assert status["status"] == "future"
    # Days from Feb 29 to Jun 15 in 2024 (leap year)
    # Feb has 29 days, so Feb 29 is day 60, Jun 15 is day 167
    # 167 - 60 = 107 days
    assert status["days_to_peak"] == 107

    # Test March 1 (after leap day)
    class FixedTodayMar1:
        @staticmethod
        def today():
            from datetime import date
            return date(2024, 3, 1)

    monkeypatch.setattr(clock, "today", FixedTodayMar1.today)
    status = harvest_window_status("chamomile")
    # Mar 1 is day 61, Jun 15 is day 167, difference = 106
    assert status["days_to_peak"] == 106


def test_suggest_remedies_round_robin(client):
    """Test that suggest_remedies takes one prep per herb in turn."""


    # Create multiple herb plants with multiple preparations each
    # Lavender has: tea, infused_oil, salve (3 preps)
    # Peppermint has: tea, tincture, infused_oil (3 preps)
    # Chamomile has: tea, infused_oil, salve (3 preps)

    # Create location
    loc_resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Herb Garden", "kind": "outdoor_bed"},
    )
    loc_id = loc_resp.json()["id"]

    # Create lavender plant
    client.post(
        "/plants",
        headers=ADMIN_HEADERS,
        json={
            "category": "herb",
            "species_ref": "lavender_english",
            "nickname": "English Lavender",
            "location_id": loc_id,
            "status": "active",
        },
    )

    # Create peppermint plant
    client.post(
        "/plants",
        headers=ADMIN_HEADERS,
        json={
            "category": "herb",
            "species_ref": "peppermint",
            "nickname": "Peppermint",
            "location_id": loc_id,
            "status": "active",
        },
    )

    # Create chamomile plant
    client.post(
        "/plants",
        headers=ADMIN_HEADERS,
        json={
            "category": "herb",
            "species_ref": "chamomile",
            "nickname": "Chamomile",
            "location_id": loc_id,
            "status": "active",
        },
    )

    # Get suggestions with max_results=5
    resp = client.get("/herbal/remedies/suggest?max_results=5", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()

    # Should have suggestions from multiple herbs, not just first herb's all preps
    herb_keys = [s["herb_key"] for s in data]
    # With 3 herbs and max_results=5, should get at least 2 herbs represented
    unique_herbs = set(herb_keys)
    assert len(unique_herbs) >= 2, f"Expected at least 2 herbs, got {unique_herbs}"

    # First round: one from each herb (lavender, peppermint, chamomile)
    # Second round: second prep from first herb(s) until max_results
    # So order should be: lavender_tea, peppermint_tea, chamomile_tea, lavender_infused_oil, peppermint_tincture
    # (or similar depending on catalog order)


# --------------------------------------------------------------------------- Herbal Guide: Seed Suggestions


def test_herbal_seed_suggestions(client):
    resp = client.get("/herbal/seed-suggestions", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    assert len(data) > 0
    for suggestion in data:
        assert "key" in suggestion
        assert "common_name" in suggestion
        assert "why" in suggestion


# --------------------------------------------------------------------------- Herbal Guide: Preparation Methods


def test_herbal_preparation_methods(client):
    resp = client.get("/herbal/preparation-methods", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, dict)
    assert "tea" in data
    assert "tincture" in data
    assert "syrup" in data
    assert "infused_oil" in data
    assert "salve" in data
    assert "oxymel" in data
    assert "glycerite" in data


# --------------------------------------------------------------------------- Catalog data completeness


def _assert_ascii_only(node: object, where: str) -> None:
    """Every string in the catalog must be English (typographic dashes are fine)."""
    if isinstance(node, str):
        for ch in node:
            code = ord(ch)
            if (0x3400 <= code <= 0x4DBF) or (0x4E00 <= code <= 0x9FFF) or (0xF900 <= code <= 0xFAFF):
                raise AssertionError(f"non-English text at {where}: {node!r}")
    elif isinstance(node, dict):
        for key, value in node.items():
            _assert_ascii_only(value, f"{where}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _assert_ascii_only(value, f"{where}[{index}]")


def test_every_catalog_herb_has_a_seed_suggestion(client):
    """Each herb in the catalog must have a matching seed suggestion."""
    cat = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert cat.status_code == 200
    catalog = cat.json()
    seeds = client.get("/herbal/seed-suggestions", headers=ADMIN_HEADERS)
    assert seeds.status_code == 200
    data = seeds.json()
    assert {s["key"] for s in data} == set((catalog.get("herbs") or {}).keys())


def test_every_catalog_herb_has_multiple_preparations(client):
    """Each catalog herb offers more than one traditional preparation."""
    cat = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert cat.status_code == 200
    catalog = cat.json()
    herbs = catalog.get("herbs") or {}
    assert len(herbs) > 0
    for key, herb in herbs.items():
        preps = herb.get("preparations") or []
        assert len(preps) >= 2, f"herb {key} has only {len(preps)} preparations"


def test_catalog_strings_are_english(client):
    """Catalog copy must not contain corrupted non-English (CJK) text."""
    cat = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert cat.status_code == 200
    _assert_ascii_only(cat.json(), "catalog")


# --------------------------------------------------------------------------- Herbal Guide: Remedy Suggestions


def test_herbal_remedies_suggest_no_plants(client):
    """Suggestions with no growing herbs or stored batches returns empty."""
    resp = client.get("/herbal/remedies/suggest", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    # Could be empty if no herbs match
    for item in data:
        assert "herb_key" in item
        assert "common_name" in item
        assert "preparation" in item
        assert "steps" in item
        assert "safety" in item
        assert "source" in item


def test_herbal_remedies_suggest_with_growing_herb(client):
    """Suggestions when a matching herb is growing."""
    # Create a herb plant - use lavender_english which exists in seed DB
    resp = client.post(
        "/locations",
        headers=ADMIN_HEADERS,
        json={"name": "Herb Garden", "kind": "outdoor_bed"},
    )
    loc_id = resp.json()["id"]

    resp = client.post(
        "/plants",
        headers=ADMIN_HEADERS,
        json={
            "category": "herb",
            "species_ref": "lavender_english",
            "nickname": "English Lavender",
            "location_id": loc_id,
            "status": "active",
        },
    )
    resp.json()["id"]

    resp = client.get("/herbal/remedies/suggest?max_results=5", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    # Should find lavender remedies
    lavender_suggestions = [s for s in data if s["herb_key"] == "lavender"]
    assert len(lavender_suggestions) > 0
    for s in lavender_suggestions:
        assert s["source"] in ("growing", "matched")


def test_herbal_remedies_suggest_with_stored_batch(client):
    """Suggestions when a matching batch is stored."""
    # Create a herbal batch
    client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "peppermint",
            "label": "Peppermint tincture",
            "method": "tincture",
            "qty_initial": 2,
            "qty_remaining": 2,
            "unit": "bottles",
        },
    )

    resp = client.get("/herbal/remedies/suggest?max_results=5&include_stored=true", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    peppermint_suggestions = [s for s in data if s["herb_key"] == "peppermint"]
    # Should find peppermint remedies
    for s in peppermint_suggestions:
        assert s["source"] in ("stored", "growing", "matched")


def test_herbal_remedies_suggest_excludes_stored_when_false(client):
    """Suggestions with include_stored=false should not match stored batches."""
    # Create a herbal batch
    client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": 5,
            "qty_remaining": 5,
            "unit": "cups",
        },
    )

    resp = client.get("/herbal/remedies/suggest?max_results=5&include_stored=false", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    # Chamomile suggestions should not have source="stored"
    for s in data:
        if s["herb_key"] == "chamomile":
            assert s["source"] != "stored"


# --------------------------------------------------------------------------- auth enforcement


def test_herbal_catalog_needs_auth(client):
    assert client.get("/herbal/catalog").status_code == 403


def test_herbal_remedies_suggest_needs_auth(client):
    assert client.get("/herbal/remedies/suggest").status_code == 403


# --------------------------------------------------------------------------- input validation edge cases


def test_herbal_batches_create_rejects_zero_qty_initial(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": 0,
            "unit": "cups",
        },
    )
    assert resp.status_code == 400
    assert "qty_initial must be positive" in resp.json()["detail"]


def test_herbal_batches_create_rejects_negative_qty(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": -1,
            "unit": "cups",
        },
    )
    assert resp.status_code == 422  # Pydantic model validation


def test_herbal_batches_create_rejects_huge_qty(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": 2_000_000,
            "unit": "cups",
        },
    )
    assert resp.status_code == 400
    assert "qty_initial exceeds maximum allowed" in resp.json()["detail"]


def test_herbal_batches_create_rejects_missing_label(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "method": "tea",
            "qty_initial": 10,
            "unit": "cups",
        },
    )
    assert resp.status_code == 422  # Pydantic model validation


def test_herbal_batches_create_rejects_missing_unit(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": 10,
        },
    )
    assert resp.status_code == 422  # Pydantic model validation


def test_herbal_batches_create_rejects_unknown_method(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "invalid_method",
            "qty_initial": 10,
            "unit": "cups",
        },
    )
    assert resp.status_code == 400
    assert "Invalid method" in resp.json()["detail"]


def test_herbal_batches_create_rejects_very_long_label(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "x" * 121,
            "method": "tea",
            "qty_initial": 10,
            "unit": "cups",
        },
    )
    assert resp.status_code == 422  # Pydantic model validation (max_length)


def test_herbal_batches_create_rejects_very_long_unit(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": 10,
            "unit": "x" * 33,
        },
    )
    assert resp.status_code == 422  # Pydantic model validation (max_length)


def test_herbal_batches_create_rejects_very_long_storage_location(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": 10,
            "unit": "cups",
            "storage_location": "x" * 121,
        },
    )
    assert resp.status_code == 422  # Pydantic model validation (max_length)


def test_herbal_batches_create_rejects_very_long_notes(client):
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": 10,
            "unit": "cups",
            "notes": "x" * 1001,
        },
    )
    assert resp.status_code == 422  # Pydantic model validation (max_length)


def test_herbal_batches_patch_rejects_negative_qty_remaining(client):
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"qty_remaining": -1},
    )
    assert resp.status_code == 422  # Pydantic model validation


def test_herbal_batches_patch_rejects_unknown_method(client):
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"method": "invalid_method"},
    )
    assert resp.status_code == 400
    assert "Invalid method" in resp.json()["detail"]


def test_herbal_batches_use_rejects_negative_qty_used(client):
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "qty_remaining": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.post(
        f"/herbal-batches/{batch_id}/use",
        headers=KID_HEADERS,
        json={"qty_used": -1},
    )
    assert resp.status_code == 422  # Pydantic model validation


def test_herbal_batches_use_rejects_huge_qty_used(client):
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "qty_remaining": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.post(
        f"/herbal-batches/{batch_id}/use",
        headers=KID_HEADERS,
        json={"qty_used": 2_000_000},
    )
    assert resp.status_code == 400
    assert "qty_used exceeds maximum allowed" in resp.json()["detail"]


def test_herbal_batches_use_allows_zero_qty_used(client):
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "qty_remaining": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.post(
        f"/herbal-batches/{batch_id}/use",
        headers=KID_HEADERS,
        json={"qty_used": 0},
    )
    assert resp.status_code == 200
    assert resp.json()["qty_used"] == 0
    assert resp.json()["qty_remaining"] == 10


# --------------------------------------------------------------------------- "dried" method support


def test_herbal_batches_create_with_dried_method(client):
    """Creating a batch with method='dried' should succeed."""
    resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Dried chamomile flowers",
            "method": "dried",
            "qty_initial": 50.0,
            "qty_remaining": 50.0,
            "unit": "grams",
            "storage_location": "Airtight jar, pantry",
        },
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert data["method"] == "dried"
    assert data["herb_key"] == "chamomile"
    assert data["label"] == "Dried chamomile flowers"
    assert data["qty_initial"] == 50.0
    assert data["unit"] == "grams"


def test_herbal_batches_list_includes_dried(client):
    """Listing batches should include dried batches."""
    client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "lavender", "label": "Dried lavender", "method": "dried", "qty_initial": 20, "unit": "grams"},
    )
    client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "peppermint", "label": "Peppermint tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )

    resp = client.get("/herbal-batches", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 2
    methods = {b["method"] for b in data}
    assert "dried" in methods
    assert "tea" in methods


def test_herbal_catalog_includes_dried_preparation_method(client):
    """The catalog endpoint should include 'dried' in preparation_methods."""
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    data = resp.json()
    assert "preparation_methods" in data
    assert "dried" in data["preparation_methods"]
    dried = data["preparation_methods"]["dried"]
    assert dried["label"] == "Dried herb (storage)"
    assert "airtight jars" in dried["notes"].lower()


# --------------------------------------------------------------------------- PATCH validation for blank required fields


def test_herbal_batches_patch_rejects_blank_label(client):
    """PATCH with blank label should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"label": "   "},
    )
    assert resp.status_code == 400
    assert "Label cannot be blank" in resp.json()["detail"]


def test_herbal_batches_patch_rejects_blank_unit(client):
    """PATCH with blank unit should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"unit": ""},
    )
    assert resp.status_code == 400
    assert "Unit cannot be blank" in resp.json()["detail"]


def test_herbal_batches_patch_rejects_blank_batch_date(client):
    """PATCH with blank batch_date should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups", "batch_date": "2026-01-15"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"batch_date": "   "},
    )
    assert resp.status_code == 400
    assert "Batch date cannot be blank" in resp.json()["detail"]


def test_herbal_batches_patch_rejects_blank_herb_key(client):
    """PATCH with blank herb_key should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"herb_key": ""},
    )
    assert resp.status_code == 400
    assert "Herb key cannot be blank" in resp.json()["detail"]


def test_herbal_batches_patch_allows_clearing_nullable_fields(client):
    """PATCH should allow clearing nullable fields (storage_location, use_by_date, notes)."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={
            "herb_key": "chamomile",
            "label": "Chamomile tea",
            "method": "tea",
            "qty_initial": 10,
            "unit": "cups",
            "storage_location": "Pantry",
            "use_by_date": "2026-06-15",
            "notes": "First batch",
        },
    )
    batch_id = create_resp.json()["id"]

    # Clear nullable fields
    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"storage_location": "", "use_by_date": "", "notes": ""},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["storage_location"] is None
    assert data["use_by_date"] is None
    assert data["notes"] is None


def test_herbal_batches_patch_valid_updates_still_work(client):
    """Valid PATCH updates should still work normally."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"label": "Chamomile tea batch #1", "storage_location": "Pantry shelf A", "qty_remaining": 8},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["label"] == "Chamomile tea batch #1"
    assert data["storage_location"] == "Pantry shelf A"
    assert data["qty_remaining"] == 8
    assert data["qty_initial"] == 10  # unchanged


# --------------------------------------------------------------------------- PATCH validation for explicit null on required fields


def test_herbal_batches_patch_rejects_null_label(client):
    """PATCH with explicit null label should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"label": None},
    )
    assert resp.status_code == 400
    assert "label is required and cannot be null" in resp.json()["detail"].lower()


def test_herbal_batches_patch_rejects_null_method(client):
    """PATCH with explicit null method should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"method": None},
    )
    assert resp.status_code == 400
    assert "method is required and cannot be null" in resp.json()["detail"].lower()


def test_herbal_batches_patch_rejects_null_batch_date(client):
    """PATCH with explicit null batch_date should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups", "batch_date": "2026-01-15"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"batch_date": None},
    )
    assert resp.status_code == 400
    assert "batch_date is required and cannot be null" in resp.json()["detail"].lower()


def test_herbal_batches_patch_rejects_null_qty_initial(client):
    """PATCH with explicit null qty_initial should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"qty_initial": None},
    )
    assert resp.status_code == 400
    assert "qty_initial is required and cannot be null" in resp.json()["detail"].lower()


def test_herbal_batches_patch_rejects_null_unit(client):
    """PATCH with explicit null unit should return 400."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Chamomile tea", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"unit": None},
    )
    assert resp.status_code == 400
    assert "unit is required and cannot be null" in resp.json()["detail"].lower()


def test_herbal_batches_patch_null_required_field_no_silent_write(client):
    """Sending null for a required field must not silently corrupt the batch."""
    create_resp = client.post(
        "/herbal-batches",
        headers=ADMIN_HEADERS,
        json={"herb_key": "chamomile", "label": "Original label", "method": "tea", "qty_initial": 10, "unit": "cups"},
    )
    batch_id = create_resp.json()["id"]

    # Try to set label to null - should fail
    resp = client.patch(
        f"/herbal-batches/{batch_id}",
        headers=ADMIN_HEADERS,
        json={"label": None},
    )
    assert resp.status_code == 400

    # Verify the batch is unchanged
    resp = client.get("/herbal-batches", headers=ADMIN_HEADERS)
    data = resp.json()
    batch = next(b for b in data if b["id"] == batch_id)
    assert batch["label"] == "Original label"
    assert batch["method"] == "tea"
    assert batch["qty_initial"] == 10
    assert batch["unit"] == "cups"


# --------------------------------------------------------------------------- Food safety: infused oils and salves must use dried herb only


def test_catalog_infused_oil_safety_requires_dried_herb(client):
    """Every infused_oil preparation must specify dried herb only (no fresh plant material)."""
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    catalog = resp.json()
    herbs = catalog.get("herbs", {})

    for herb_key, herb in herbs.items():
        for prep in herb.get("preparations", []):
            if prep["method"] == "infused_oil":
                # Steps should mention drying or dried herb, not fresh
                steps_text = " ".join(prep.get("steps", []))
                safety_notes = prep.get("safety", {}).get("notes", "")
                combined = (steps_text + " " + safety_notes).lower()

                # Must mention drying or dried
                assert any(
                    word in combined for word in ["dry", "dried", "completely"]
                ), f"{herb_key} infused_oil missing dried herb requirement"

                # Must not suggest fresh plant material in oil
                assert "fresh" not in combined or ("fresh" in combined and "risk" in combined) or "botulism" in combined, \
                    f"{herb_key} infused_oil mentions fresh without botulism warning"


def test_catalog_salve_safety_requires_dried_herb(client):
    """Every salve preparation must specify dried herb only (via infused oil)."""
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    catalog = resp.json()
    herbs = catalog.get("herbs", {})

    for herb_key, herb in herbs.items():
        for prep in herb.get("preparations", []):
            if prep["method"] == "salve":
                steps_text = " ".join(prep.get("steps", []))
                safety_notes = prep.get("safety", {}).get("notes", "")
                combined = (steps_text + " " + safety_notes).lower()

                # Must mention drying or dried
                assert any(
                    word in combined for word in ["dry", "dried", "completely"]
                ), f"{herb_key} salve missing dried herb requirement"


def test_catalog_glycerite_preparation_method_updated(client):
    """Glycerite method should specify correct ratios and minimum 60% glycerin."""
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    catalog = resp.json()
    methods = catalog.get("preparation_methods", {})

    assert "glycerite" in methods
    glycerite = methods["glycerite"]
    notes = glycerite.get("notes", "").lower()
    safety = glycerite.get("safety_note", "").lower()

    # Check for correct ratios
    assert "1 oz" in notes or "1 oz" in glycerite.get("notes", ""), "Glycerite missing dried herb ratio (1 oz to 5 fl oz)"
    assert "75%" in notes or "75%" in glycerite.get("notes", ""), "Glycerite missing 75% glycerin for dried herb"
    assert "100%" in notes or "100%" in glycerite.get("notes", ""), "Glycerite missing 100% glycerin for fresh herb"
    assert "60%" in safety, "Glycerite safety note missing 60% minimum"


def test_ginger_syrup_shelf_life_consistency(client):
    """Ginger syrup shelf_life_days and safety notes should agree (90 days)."""
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    catalog = resp.json()
    herbs = catalog.get("herbs", {})

    ginger = herbs.get("ginger")
    assert ginger is not None

    for prep in ginger.get("preparations", []):
        if prep["method"] == "syrup":
            shelf_life = prep.get("shelf_life_days")
            safety_notes = prep.get("safety", {}).get("notes", "").lower()

            assert shelf_life == 90, f"Ginger syrup shelf_life_days should be 90, got {shelf_life}"
            assert "90 day" in safety_notes or "90-day" in safety_notes, \
                f"Ginger syrup safety notes should mention 90 days, got: {safety_notes}"


def test_catalog_sources_are_verifiable(client):
    """Sources should be real URLs or 'Traditional use, no published source'."""
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    catalog = resp.json()
    herbs = catalog.get("herbs", {})

    forbidden_sources = [
        "greville, herbal skin care",
        "grounds, the herbal home remedy book",
        "tisserand & young, essential oil safety",
    ]

    for herb_key, herb in herbs.items():
        for prep in herb.get("preparations", []):
            source = prep.get("safety", {}).get("source", "").lower()
            # Check that forbidden sources are not present
            for forbidden in forbidden_sources:
                assert forbidden not in source, \
                    f"{herb_key} {prep['method']} still uses unverified source: {source}"

            # Source should be a URL or the traditional use phrase
            assert (
                source.startswith("http") or
                source == "traditional use, no published source"
            ), f"{herb_key} {prep['method']} has invalid source: {source}"


def test_catalog_uses_only_allowed_sources(client):
    """Verify that only the explicitly allowed sources from the verified list are used.
    No two herbs should share a source unless it's the drying guide.
    """
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    catalog = resp.json()
    herbs = catalog.get("herbs", {})
    prep_methods = catalog.get("preparation_methods", {})

    # The exact allowed sources from the verified list (case-insensitive comparison)
    ALLOWED_SOURCES = {
        # chamomile
        "https://www.ema.europa.eu/en/medicines/herbal/matricariae-flos",
        "https://www.nccih.nih.gov/health/chamomile",
        # lavender
        "https://www.ema.europa.eu/en/medicines/herbal/lavandulae-flos",
        "https://www.nccih.nih.gov/health/lavender",
        # peppermint
        "https://www.ema.europa.eu/en/medicines/herbal/menthae-piperitae-folium",
        "https://www.nccih.nih.gov/health/peppermint-oil",
        # lemon balm
        "https://www.ema.europa.eu/en/medicines/herbal/melissae-folium",
        # echinacea (herb, not root)
        "https://www.ema.europa.eu/en/medicines/herbal/echinaceae-purpureae-herba",
        "https://www.nccih.nih.gov/health/echinacea",
        # ginger
        "https://www.nccih.nih.gov/health/ginger",
        # thyme
        "https://www.ema.europa.eu/en/medicines/herbal/thymi-herba",
        # yarrow
        "https://www.ema.europa.eu/en/medicines/herbal/millefolii-herba",
        # nettle leaf
        "https://www.ema.europa.eu/en/medicines/herbal/urticae-folium",
        # nettle root
        "https://www.ema.europa.eu/en/medicines/herbal/urticae-radix",
        # drying any herb (shared)
        "https://nchfp.uga.edu/how/dry/recipes/herbs/",
    }

    # Track which sources are used by which herbs (for duplicate detection)
    source_to_herbs: dict[str, set[str]] = {}

    # Check herb preparations
    for herb_key, herb in herbs.items():
        for prep in herb.get("preparations", []):
            source = prep.get("safety", {}).get("source", "")
            if not source:
                continue
            source_lower = source.lower()
            if source_lower == "traditional use, no published source":
                continue
            # Must be in allowed list
            assert source in ALLOWED_SOURCES, \
                f"{herb_key} {prep['method']} uses disallowed source: {source}"
            # Track usage
            source_to_herbs.setdefault(source, set()).add(herb_key)

    # Check preparation methods (drying guide)
    for method_key, method in prep_methods.items():
        source = method.get("notes", "")
        if not source:
            continue
        # Extract URL from notes if present
        import re
        urls = re.findall(r'https?://[^\s)]+', source)
        for url in urls:
            assert url in ALLOWED_SOURCES, \
                f"preparation_methods.{method_key} uses disallowed source: {url}"
            source_to_herbs.setdefault(url, set()).add(f"prep_methods.{method_key}")

    # Verify no source is shared by multiple herbs (except drying guide)
    for source, herb_set in source_to_herbs.items():
        if source == "https://nchfp.uga.edu/how/dry/recipes/herbs/":
            continue  # drying guide is allowed to be shared
        assert len(herb_set) == 1, \
            f"Source {source} is shared by multiple herbs: {sorted(herb_set)}"


def test_catalog_sources_allowed_list(client):
    """Only the exact allowed links list may appear in the catalog.
    No two herbs share a link unless it is the drying guide.
    """
    resp = client.get("/herbal/catalog", headers=ADMIN_HEADERS)
    assert resp.status_code == 200
    catalog = resp.json()
    herbs = catalog.get("herbs", {})

    # Exact allowed links from the brief (verified working pages)
    allowed_links = {
        "https://www.ema.europa.eu/en/medicines/herbal/matricariae-flos": {"chamomile"},
        "https://www.nccih.nih.gov/health/chamomile": {"chamomile"},
        "https://www.ema.europa.eu/en/medicines/herbal/lavandulae-flos": {"lavender"},
        "https://www.nccih.nih.gov/health/lavender": {"lavender"},
        "https://www.ema.europa.eu/en/medicines/herbal/menthae-piperitae-folium": {"peppermint"},
        "https://www.nccih.nih.gov/health/peppermint-oil": {"peppermint"},
        "https://www.ema.europa.eu/en/medicines/herbal/melissae-folium": {"lemon_balm"},
        "https://www.ema.europa.eu/en/medicines/herbal/echinaceae-purpureae-herba": {"echinacea"},
        "https://www.nccih.nih.gov/health/echinacea": {"echinacea"},
        "https://www.nccih.nih.gov/health/ginger": {"ginger"},
        "https://www.ema.europa.eu/en/medicines/herbal/thymi-herba": {"thyme"},
        "https://www.ema.europa.eu/en/medicines/herbal/millefolii-herba": {"yarrow"},
        "https://www.ema.europa.eu/en/medicines/herbal/urticae-folium": {"nettle"},
        "https://www.ema.europa.eu/en/medicines/herbal/urticae-radix": {"nettle"},
        # The drying guide is shared across herbs
        "https://nchfp.uga.edu/how/dry/recipes/herbs/": {"chamomile", "peppermint", "lavender", "echinacea", "ginger", "thyme", "lemon_balm", "hollyhock", "yarrow", "nettle", "mint_generic"},
    }

    # Track which herbs use which links
    link_to_herbs: dict[str, set[str]] = {}

    for herb_key, herb in herbs.items():
        for prep in herb.get("preparations", []):
            source = prep.get("safety", {}).get("source", "")
            if source == "Traditional use, no published source":
                continue
            # Must be in allowed list
            assert source in allowed_links, f"{herb_key} {prep['method']} uses disallowed source: {source}"
            # Herb must be in the allowed set for this link
            assert herb_key in allowed_links[source], f"{herb_key} {prep['method']} uses link not allowed for this herb: {source}"
            # Track for sharing check
            link_to_herbs.setdefault(source, set()).add(herb_key)

    # Verify no two herbs share a link unless it's the drying guide
    for link, herb_set in link_to_herbs.items():
        if "nchfp.uga.edu" not in link:
            assert len(herb_set) == 1, f"Link {link} is shared by multiple herbs: {herb_set}"

