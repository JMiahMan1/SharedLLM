"""The nearby-places route: kinds are checked, fuel prices ride along."""
import pytest
from fastapi import HTTPException

import services.geo.main as geo

NEAR = "33.425512,-111.940013"


def _park():
    return {"id": "w123", "name": "City Park", "kind": "park", "lat": 33.43, "lon": -111.95, "distance_m": 900}


def _station():
    return {"id": "n456", "name": "Circle K", "kind": "fuel", "lat": 33.42, "lon": -111.94, "distance_m": 400}


def _patch_common(monkeypatch, places, prices=None, vehicles=None, redis=None):
    calls: dict = {}

    async def nearby(lat, lon, radius_m, kinds, limit):
        calls["nearby"] = (lat, lon, radius_m, kinds, limit)
        return {"available": True, "places": places}

    async def prices_for(location, **kw):
        calls["prices_location"] = location
        if isinstance(prices, Exception):
            raise prices
        return prices or {}

    async def get_redis():
        return redis

    async def all_vehicles(r):
        calls["vehicles"] = r
        return vehicles or []

    monkeypatch.setattr(geo, "_verify_internal_secret", lambda header: True)
    monkeypatch.setattr(geo.nearby_places, "nearby", nearby)
    monkeypatch.setattr(geo, "_fuel_prices_for_location", prices_for)
    monkeypatch.setattr(geo, "get_redis", get_redis)
    monkeypatch.setattr(geo, "_all_vehicles", all_vehicles)
    return calls


async def test_a_bad_kind_is_a_400(monkeypatch):
    _patch_common(monkeypatch, [])

    async def bad(lat, lon, radius_m, kinds, limit):
        raise ValueError("unknown place kind: 'restaurant'")

    monkeypatch.setattr(geo.nearby_places, "nearby", bad)
    with pytest.raises(HTTPException) as err:
        await geo.get_places_nearby(near=NEAR, kinds="restaurant", x_internal_secret="x")
    assert err.value.status_code == 400
    assert "unknown place kind" in err.value.detail


async def test_no_fuel_place_skips_the_price_lookup(monkeypatch):
    calls = _patch_common(monkeypatch, [_park()], prices={"source": "AZ", "prices": {"regular": 3.19}})
    out = await geo.get_places_nearby(near=NEAR, x_internal_secret="x")
    assert out["places"] == [_park()]
    assert "fuel_prices" not in out
    assert "prices_location" not in calls


async def test_a_fuel_place_adds_the_regular_average(monkeypatch):
    _patch_common(
        monkeypatch,
        [_station()],
        prices={"source": "Arizona state average", "prices": {"regular": 3.19, "diesel": 3.89}},
    )
    out = await geo.get_places_nearby(near=NEAR, x_internal_secret="x")
    assert out["fuel_prices"] == {"source": "Arizona state average", "regular": 3.19}


async def test_a_diesel_vehicle_adds_diesel(monkeypatch):
    _patch_common(
        monkeypatch,
        [_station()],
        prices={"source": "Arizona state average", "prices": {"regular": 3.19, "diesel": 3.89}},
        vehicles=[{"id": "v1", "fuel_type": "diesel"}],
        redis=object(),
    )
    out = await geo.get_places_nearby(near=NEAR, x_internal_secret="x")
    assert out["fuel_prices"]["diesel"] == 3.89


async def test_asking_for_diesel_adds_it_without_a_diesel_vehicle(monkeypatch):
    _patch_common(
        monkeypatch,
        [_station()],
        prices={"source": "Arizona state average", "prices": {"regular": 3.19, "diesel": 3.89}},
    )
    out = await geo.get_places_nearby(near=NEAR, fuel="diesel", x_internal_secret="x")
    assert out["fuel_prices"]["diesel"] == 3.89


async def test_a_price_lookup_failure_omits_fuel_prices_only(monkeypatch):
    _patch_common(monkeypatch, [_station()], prices=HTTPException(status_code=502, detail="AAA down"))
    out = await geo.get_places_nearby(near=NEAR, x_internal_secret="x")
    assert out["places"] == [_station()]
    assert "fuel_prices" not in out


async def test_the_price_lookup_gets_the_point_rounded_to_two_decimals(monkeypatch):
    calls = _patch_common(
        monkeypatch,
        [_station()],
        prices={"source": "Arizona state average", "prices": {"regular": 3.19}},
    )
    await geo.get_places_nearby(near=NEAR, x_internal_secret="x")
    assert calls["prices_location"] == "33.43,-111.94"
