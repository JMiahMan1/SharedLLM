"""Preservation equipment: household-owned gear shapes advice and shopping list.

Covers the "Garden: preserving that fits what the household has" item:
- household ticks equipment it already owns
- shopping list leaves those out and adds the parts that go with them
- advice puts ways first that work with what is there
- every way stays available, and a vacuum sealer is never required
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from scripts.build_plants_seed import build_seed
from services.config import INTERNAL_SECRET
from services.garden.main import app
from services.garden.models import Plant


def _headers(user: str, role: str) -> dict[str, str]:
    return {
        "X-Internal-Secret": INTERNAL_SECRET,
        "X-User-Id": user,
        "X-User-Role": role,
        "X-Is-Admin": "true" if role == "admin" else "false",
        "X-Family-Manage": "true" if role in ("mother", "father") else "false",
    }


PARENT = _headers("mother", "mother")
CHILD = _headers("jamie", "child")
TODAY = date(2026, 11, 20)


@pytest.fixture()
def tmp_seed_path(tmp_path):
    seed_path = tmp_path / "plants-seed.db"
    build_seed(seed_path)
    return str(seed_path)


@pytest.fixture()
def client(tmp_seed_path, tmp_path, monkeypatch):
    import services.garden.main as main_module

    main_module.app.state.engine = None
    main_module._SEED = None
    monkeypatch.setenv("GARDEN_DATABASE_URL", f"sqlite:///{tmp_path / 'garden.db'}")
    monkeypatch.setenv("PLANT_SEED_PATH", tmp_seed_path)
    engine = main_module._engine()
    SQLModel.metadata.create_all(engine)
    main_module.app.state.engine = engine
    return TestClient(app)


@pytest.fixture()
def session(client):
    import services.garden.main as main_module

    with Session(main_module.app.state.engine) as db:
        yield db


def _grow(session: Session, species_ref: str, *, category: str = "vegetable", planted: date | None = None) -> Plant:
    plant = Plant(
        category=category,
        species_ref=species_ref,
        nickname=species_ref.split("_")[0].title(),
        planted_date=(planted or (TODAY - timedelta(days=40))).isoformat(),
    )
    session.add(plant)
    session.commit()
    session.refresh(plant)
    return plant


def _forecast_for(client: TestClient) -> dict:
    # Use the service directly via the API to build a forecast context; easiest is to
    # call advice which computes forecast internally.
    resp = client.get("/preservation/advice?days=120", headers=PARENT)
    assert resp.status_code == 200
    return resp.json()


def test_profile_stores_equipment_owned(client):
    # default: nothing owned
    resp = client.get("/profile", headers=PARENT)
    assert resp.status_code == 200
    assert resp.json()["equipment_owned"] == []

    # tick equipment
    resp = client.put("/profile", json={"equipment_owned": ["freezer", "canning_jars", "vacuum_sealer"]}, headers=PARENT)
    assert resp.status_code == 200
    assert resp.json()["equipment_owned"] == ["freezer", "canning_jars", "vacuum_sealer"]

    # persists
    resp = client.get("/profile", headers=PARENT)
    assert resp.json()["equipment_owned"] == ["freezer", "canning_jars", "vacuum_sealer"]


def test_profile_ignores_unknown_equipment_keys(client):
    resp = client.put(
        "/profile",
        json={"equipment_owned": ["freezer", "not_a_real_thing", "vacuum_sealer", "freezer"]},
        headers=PARENT,
    )
    assert resp.status_code == 200
    # unknown dropped, duplicates dropped, known kept
    assert resp.json()["equipment_owned"] == ["freezer", "vacuum_sealer"]


def test_prep_checklist_leaves_out_owned_supplies_and_adds_parts(session, client):
    # A crop that supports freezing (and water-bath canning etc.) gives us freezer supplies.
    _grow(session, "green_bean_bush")  # beans: freezing/canning etc depending on seed
    # Sanity: without equipment, freezer bags show up if freezing is a method.
    advice = client.get("/preservation/advice?days=120", headers=PARENT).json()
    base_items = advice["prep_checklist"]["items"]
    # Find a method that is in play to anchor expectations.
    methods = {m["method"] for m in advice["prep_checklist"]["methods"]}

    # Own canning jars and canning tools: jar/lifter/funnel should be left out, lids stay.
    resp = client.put(
        "/profile",
        json={"equipment_owned": ["canning_jars", "canning_tools"]},
        headers=PARENT,
    )
    assert resp.status_code == 200
    advice2 = client.get("/preservation/advice?days=120", headers=PARENT).json()
    items2 = advice2["prep_checklist"]["items"]
    left_out = advice2["prep_checklist"]["left_out"]
    # jars/tools covered
    for covered in ["Quart canning jars", "Pint canning jars", "Canning funnel", "Jar lifter"]:
        if covered in base_items:
            assert covered not in items2
            assert covered in left_out
    # consumable lids are NOT removed just because jars are owned
    if "New two-piece lids and bands" in base_items:
        assert "New two-piece lids and bands" in items2

    # vacuum sealer: never required; when freezing is in play it adds bags/rolls (parts that go with it)
    resp = client.put("/profile", json={"equipment_owned": ["vacuum_sealer"]}, headers=PARENT)
    assert resp.status_code == 200
    advice3 = client.get("/preservation/advice?days=120", headers=PARENT).json()
    items3 = advice3["prep_checklist"]["items"]
    if "freezing" in methods:
        assert "Vacuum sealer bags or rolls" in items3
        assert "Vacuum sealer bags or rolls" in advice3["prep_checklist"]["added_for_equipment"]
    # vacuum sealer itself is never listed as a required supply
    assert "Vacuum sealer" not in items3


def test_advice_puts_ways_that_fit_owned_equipment_first(session, client):
    # Grow a crop with multiple methods including freezing.
    _grow(session, "green_bean_bush")
    base = client.get("/preservation/advice?days=120", headers=PARENT).json()
    # Pick a crop that has freezing among its methods.
    crop = next((c for c in base["crops"] if any(m["method"] == "freezing" for m in c["methods"])), None)
    assert crop is not None, "expected a crop with a freezing method in fixtures"
    # Own a freezer: freezing should come first and be marked.
    client.put("/profile", json={"equipment_owned": ["freezer"]}, headers=PARENT)
    advised = client.get("/preservation/advice?days=120", headers=PARENT).json()
    crop2 = next(c for c in advised["crops"] if c["species_ref"] == crop["species_ref"])
    methods = crop2["methods"]
    assert methods[0]["method"] == "freezing"
    assert methods[0]["fits_equipment"] is True
    # Every way stays available (no methods removed).
    assert {m["method"] for m in methods} == {m["method"] for m in crop["methods"]}
    # Non-fitting methods are still present and marked False.
    others = [m for m in methods if m["method"] != "freezing"]
    assert others  # there is at least one other way
    assert all(m["fits_equipment"] is False for m in others)


def test_every_way_stays_available_and_vacuum_sealer_never_required(session, client):
    _grow(session, "green_bean_bush")
    # No equipment owned at all.
    client.put("/profile", json={"equipment_owned": []}, headers=PARENT)
    advice = client.get("/preservation/advice?days=120", headers=PARENT).json()
    crop = advice["crops"][0]
    # Methods are present.
    assert len(crop["methods"]) > 0
    # Nothing is marked as fitting (no equipment owned) and nothing removed.
    assert all(m.get("fits_equipment") is False for m in crop["methods"])
    # Vacuum sealer never appears as a required supply item.
    assert all("vacuum sealer" not in s.lower() for s in advice["prep_checklist"]["items"])
    # Equipment catalog is exposed for the UI ticks and includes vacuum sealer as an option.
    keys = [e["key"] for e in advice["equipment_catalog"]]
    assert "vacuum_sealer" in keys
    assert "freezer" in keys
