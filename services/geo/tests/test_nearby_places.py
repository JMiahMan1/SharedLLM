"""Tests for the nearby-places module: fake connections, no database."""
from contextlib import asynccontextmanager

import pytest

import services.geo.nearby_places as nearby_places


class FakeConn:
    """Stands in for an asyncpg connection: records SQL and returns dict rows."""

    def __init__(self, rows_per_call):
        self.rows_per_call = rows_per_call
        self.calls = []

    async def fetch(self, sql, *args):
        self.calls.append((sql, args))
        index = min(len(self.calls) - 1, len(self.rows_per_call) - 1)
        return self.rows_per_call[index]


class FakePool:
    """Stands in for an asyncpg pool handing back one fake connection."""

    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        conn = self.conn

        @asynccontextmanager
        async def lease():
            yield conn

        return lease()


def _pool_returning(pool):
    async def fake_pool():
        return pool

    return fake_pool


@pytest.fixture(autouse=True)
def fresh_module_state():
    nearby_places._POOL = None
    nearby_places._warned_unavailable = False
    yield
    nearby_places._POOL = None
    nearby_places._warned_unavailable = False


def _row(osm_type="N", osm_id=101, cls="amenity", typ="restaurant", name="The Spot", brand=None,
         kind="food", cuisine=None, opening_hours=None, housenumber=None, street=None, lat=40.0, lon=-111.0,
         distance_m=100.0):
    return {
        "osm_type": osm_type, "osm_id": osm_id, "class": cls, "type": typ, "name": name, "kind": kind,
        "brand": brand, "cuisine": cuisine, "opening_hours": opening_hours,
        "housenumber": housenumber, "street": street, "lat": lat, "lon": lon,
        "distance_m": distance_m,
    }


def _place(name, lat, lon):
    return {"id": f"{name}{lat}", "name": name, "kind": "food", "type": "restaurant",
            "lat": lat, "lon": lon, "distance_m": 0}


def test_parse_kinds_trims_lowercases_dedupes_in_order():
    assert nearby_places.parse_kinds(" Park, food ,PARK, shop ") == ["park", "food", "shop"]


def test_parse_kinds_accepts_a_list():
    assert nearby_places.parse_kinds(["fuel", " Food "]) == ["fuel", "food"]


def test_parse_kinds_unknown_kind_raises_naming_it():
    with pytest.raises(ValueError, match="museum"):
        nearby_places.parse_kinds("food,museum")


def test_parse_kinds_empty_raises():
    with pytest.raises(ValueError):
        nearby_places.parse_kinds("")
    with pytest.raises(ValueError):
        nearby_places.parse_kinds([])


def test_parse_kinds_ignores_empty_pieces():
    assert nearby_places.parse_kinds("food,") == ["food"]
    assert nearby_places.parse_kinds("food, ,park") == ["food", "park"]
    with pytest.raises(ValueError):  # nothing left once the empty pieces go
        nearby_places.parse_kinds(",")
    with pytest.raises(ValueError, match="museum"):  # an unknown kind still raises
        nearby_places.parse_kinds("food,,museum")


def test_clamp_bounds():
    assert nearby_places.clamp(10, 0) == (200, 1)
    assert nearby_places.clamp(99999, 500) == (25000, 60)
    assert nearby_places.clamp(3000, 5) == (3000, 5)


def test_build_query_uses_envelope_and_param_order():
    sql = nearby_places.build_query(["food"])
    assert "geometry && ST_MakeEnvelope($3, $4, $5, $6, 4326)" in sql
    assert "ST_DWithin" in sql
    assert "row_number()" in sql
    assert "PARTITION BY" in sql
    assert "WHERE kind_rank <= $8" in sql
    assert "ORDER BY kind, distance_m" in sql


def test_build_query_has_only_that_kinds_pairs():
    sql = nearby_places.build_query(["fuel"])
    assert "('amenity','fuel')" in sql
    assert "('amenity','restaurant')" not in sql
    assert "('shop','supermarket')" not in sql


def test_build_query_filters_the_asked_kinds_only():
    sql = nearby_places.build_query(["food", "park"])
    # The plain class IN filter carries the distinct classes of the asked kinds.
    assert "AND class IN ('amenity', 'leisure')" in sql
    assert "THEN 'food'" in sql
    assert "THEN 'park'" in sql
    assert "THEN 'fuel'" not in sql
    assert "('amenity','restaurant')" in sql
    assert "('leisure','park')" in sql
    assert "('amenity','fuel')" not in sql
    assert "('shop','supermarket')" not in sql


def test_build_query_unknown_kind_raises():
    with pytest.raises(ValueError):
        nearby_places.build_query(["museum"])


def test_envelope_math_at_the_equator():
    west, south, east, north = nearby_places.envelope(0.0, 0.0, 111320.0)
    assert (west, south, east, north) == pytest.approx((-1.0, -1.0, 1.0, 1.0))


def test_envelope_narrows_in_longitude_with_latitude():
    west, south, east, north = nearby_places.envelope(60.0, 10.0, 55660.0)
    assert east - west == pytest.approx(2.0)  # cos(60) is 0.5: twice the degrees per metre
    assert north - south == pytest.approx(1.0)
    assert (west, south) == pytest.approx((9.0, 59.5))


def test_envelope_longitude_floors_at_the_poles():
    west, _, east, _ = nearby_places.envelope(90.0, 0.0, 1113.2)
    assert east - west == pytest.approx(2.0)  # the 0.01 cosine floor caps the spread


async def test_query_kinds_maps_rows_and_params():
    conn = FakeConn([[_row(housenumber="12", street="Main St", cuisine="pizza", distance_m=100.4)]])
    places = await nearby_places.query_kinds(conn, ["food"], 40.0, -111.0, 3000, 5)

    (sql, args), = conn.calls
    assert "('amenity','restaurant')" in sql
    assert (args[0], args[1]) == (40.0, -111.0)
    assert args[2:6] == pytest.approx(nearby_places.envelope(40.0, -111.0, 3000))
    assert isinstance(args[6], float)  # $7 radius_m goes to Postgres as a float
    assert args[6] == 3000.0
    assert args[7] == 5

    assert list(places.keys()) == ["food"]
    place = places["food"][0]
    assert place["id"] == "N101"
    assert place["name"] == "The Spot"
    assert place["kind"] == "food"
    assert place["type"] == "restaurant"
    assert (place["lat"], place["lon"]) == (40.0, -111.0)
    assert place["distance_m"] == 100
    assert place["cuisine"] == "pizza"
    assert place["address"] == "12 Main St"
    assert "brand" not in place
    assert "opening_hours" not in place


async def test_query_kinds_groups_rows_by_kind():
    food_near = _row(name="The Spot", distance_m=100.0)
    food_far = _row(osm_id=102, name="Far Cafe", typ="cafe", distance_m=400.0)
    park = _row(osm_id=103, cls="leisure", typ="park", kind="park", name="City Park", distance_m=200.0)
    # The SQL returns rows ordered by kind then distance, food first here.
    conn = FakeConn([[food_near, food_far, park]])
    places = await nearby_places.query_kinds(conn, ["food", "park"], 40.0, -111.0, 3000, 10)

    assert list(places.keys()) == ["food", "park"]  # asked order, empty kinds included
    assert [p["name"] for p in places["food"]] == ["The Spot", "Far Cafe"]
    assert [p["name"] for p in places["park"]] == ["City Park"]
    assert places["park"][0]["kind"] == "park"


async def test_query_kinds_address_variants():
    street_only = _row(street="Elm St")
    no_street = _row(housenumber="12")
    conn = FakeConn([[street_only, no_street]])
    places = await nearby_places.query_kinds(conn, ["food"], 40.0, -111.0, 500, 2)
    assert places["food"][0]["address"] == "Elm St"
    assert "address" not in places["food"][1]


def test_dedupe_drops_same_name_within_30m():
    near = _place("Beans", 40.0, -111.0)
    twin = _place("beans", 40.00025, -111.0)  # about 28 m north, same place
    assert nearby_places.dedupe([near, twin]) == [near]


def test_dedupe_keeps_same_name_past_30m():
    near = _place("Beans", 40.0, -111.0)
    far = _place("Beans", 40.00028, -111.0)  # about 31 m north, a different branch
    assert nearby_places.dedupe([near, far]) == [near, far]


def test_dedupe_keeps_different_names_close_together():
    coffee = _place("Beans", 40.0, -111.0)
    roasters = _place("Roasters", 40.0001, -111.0)  # 11 m away but another place
    assert nearby_places.dedupe([coffee, roasters]) == [coffee, roasters]


def test_spread_round_robins_in_asked_order():
    food = [_place("F0", 40.0, -111.0), _place("F1", 40.01, -111.0), _place("F2", 40.02, -111.0)]
    park = [_place("P0", 40.0, -111.01), _place("P1", 40.0, -111.02)]
    out = nearby_places.spread({"food": food, "park": park}, 4)
    assert [p["name"] for p in out] == ["F0", "P0", "F1", "P1"]


def test_spread_stops_at_limit_and_at_empty_lists():
    food = [_place("F0", 40.0, -111.0)]
    park = [_place("P0", 40.0, -111.01), _place("P1", 40.0, -111.02), _place("P2", 40.0, -111.03)]
    out = nearby_places.spread({"food": food, "park": park}, 10)
    assert [p["name"] for p in out] == ["F0", "P0", "P1", "P2"]


async def test_nearby_without_dsn_is_unavailable(monkeypatch):
    monkeypatch.delenv("PLACES_DB_DSN", raising=False)
    out = await nearby_places.nearby(40.0, -111.0, 3000, "food", 5)
    assert out == {"available": False, "places": []}


async def test_nearby_bad_kind_raises(monkeypatch):
    monkeypatch.delenv("PLACES_DB_DSN", raising=False)
    with pytest.raises(ValueError):
        await nearby_places.nearby(40.0, -111.0, 3000, "food,museum", 5)


async def test_nearby_pool_failure_is_unavailable(monkeypatch):
    monkeypatch.setenv("PLACES_DB_DSN", "postgresql://wander_places:pw@nominatim:5432/nominatim")

    async def broken_pool():
        raise RuntimeError("database down")

    monkeypatch.setattr(nearby_places, "_pool", broken_pool)
    out = await nearby_places.nearby(40.0, -111.0, 3000, "food", 5)
    assert out == {"available": False, "places": []}


async def test_nearby_query_failure_is_unavailable(monkeypatch):
    monkeypatch.setenv("PLACES_DB_DSN", "postgresql://wander_places:pw@nominatim:5432/nominatim")

    class BrokenConn:
        async def fetch(self, sql, *args):
            raise RuntimeError("query failed")

    monkeypatch.setattr(nearby_places, "_pool", _pool_returning(FakePool(BrokenConn())))
    out = await nearby_places.nearby(40.0, -111.0, 3000, "food", 5)
    assert out == {"available": False, "places": []}


async def test_nearby_happy_path_spreads_across_kinds(monkeypatch):
    monkeypatch.setenv("PLACES_DB_DSN", "postgresql://wander_places:pw@nominatim:5432/nominatim")
    food = [
        _row(name="The Spot", cuisine="pizza", housenumber="12", street="Main St", distance_m=100.4),
        _row(osm_type="W", osm_id=202, name="the spot", lat=40.0001, distance_m=111.0),
    ]
    park = [_row(osm_type="W", osm_id=303, cls="leisure", typ="park", kind="park", name="City Park", lat=40.002, lon=-111.002, distance_m=305.0)]
    # One fetch for both kinds: rows ordered by kind then distance, food first.
    conn = FakeConn([food + park])
    monkeypatch.setattr(nearby_places, "_pool", _pool_returning(FakePool(conn)))

    out = await nearby_places.nearby(40.0, -111.0, 3000, "food, park", 3)

    assert out["available"] is True
    # The two food rows are one place 11 m apart; dedupe keeps the nearer.
    # Spread round-robins, so the park is not pushed out by the food rows.
    assert [p["id"] for p in out["places"]] == ["N101", "W303"]
    assert out["places"][0]["address"] == "12 Main St"

    # One query for all asked kinds, radius clamped through, limit doubled for dedupe.
    assert len(conn.calls) == 1
    (sql, args), = conn.calls
    assert "('amenity','restaurant')" in sql
    assert "('leisure','park')" in sql
    assert "('shop','supermarket')" not in sql
    assert "AND class IN (" in sql
    assert isinstance(args[6], float)  # $7 radius_m goes to Postgres as a float
    assert (args[6], args[7]) == (3000.0, 6)
    assert args[2:6] == pytest.approx(nearby_places.envelope(40.0, -111.0, 3000))
