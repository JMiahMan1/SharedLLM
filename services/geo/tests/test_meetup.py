"""Meet in the middle: places where the named people can all get soonest."""
import time

import pytest
from fastapi import HTTPException

import services.geo.main as geo


def _fix(lat, lon, age_s=30):
    return {"lat": lat, "lon": lon, "t": time.time() - age_s}


def _patch_common(monkeypatch, fixes, may_view=None):
    async def get_redis():
        return None

    async def latest(r, clean):
        return fixes.get(clean)

    async def view(viewer, target, is_admin=None):
        if may_view is not None and not may_view(viewer, target):
            raise HTTPException(status_code=404, detail="activity not shared")
        return target

    monkeypatch.setattr(geo, "get_redis", get_redis)
    monkeypatch.setattr(geo, "_latest_fix", latest)
    monkeypatch.setattr(geo, "_require_may_view", view)
    monkeypatch.setattr(geo, "_verify_internal_secret", lambda header: True)


def _table(monkeypatch, matrix):
    seen: dict = {}

    async def table(sources, destinations, server, profile="driving"):
        seen["sources"] = sources
        seen["destinations"] = destinations
        return matrix

    monkeypatch.setattr(geo.map_match, "table", table)
    return seen


async def test_meetup_ranks_by_the_slowest_person_then_the_sum(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})
    seen = _table(monkeypatch, [[600.0, 900.0], [400.0, 800.0]])
    out = await geo.get_meetup(people="ava,bo", candidates="A@39.75,-105.0|B@39.85,-105.3",
                               mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert out["people"] == ["ava", "bo"]
    assert out["skipped"] == []
    assert [p["name"] for p in out["places"]] == ["A", "B"]
    assert out["places"][0]["max_s"] == 600
    assert out["places"][0]["per_person"] == {"ava": 600, "bo": 400}
    assert out["places"][1]["max_s"] == 900
    assert seen["destinations"] == [(39.75, -105.0), (39.85, -105.3)]
    assert seen["sources"] == [(39.70, -104.95), (39.80, -105.20)]


async def test_meetup_breaks_max_s_ties_by_the_sum(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})
    _table(monkeypatch, [[600.0, 600.0], [550.0, 500.0]])
    out = await geo.get_meetup(people="ava,bo", candidates="A@39.75,-105.0|B@39.85,-105.3",
                               mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    # A: max 600, sum 1150; B: max 600, sum 1100, so B is first.
    assert [p["name"] for p in out["places"]] == ["B", "A"]
    assert out["places"][0]["max_s"] == 600


async def test_a_person_not_shared_or_stale_is_skipped(monkeypatch):
    now = time.time()
    fixes = {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20),
             "old": {"lat": 39.72, "lon": -104.97, "t": now - 7200}}
    _patch_common(monkeypatch, fixes,
                  may_view=lambda viewer, target: target != "kate")
    _table(monkeypatch, [[600.0, 900.0], [400.0, 800.0]])
    out = await geo.get_meetup(people="ava,kate,old,bo", candidates="A@39.75,-105.0|B@39.85,-105.3",
                               mode="driving", viewer="ava", is_admin=None, x_internal_secret="s")
    assert out["people"] == ["ava", "bo"]
    assert out["skipped"] == [{"user_id": "kate", "reason": "not_shared"},
                              {"user_id": "old", "reason": "stale"}]


async def test_fewer_than_two_usable_people_is_a_400(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95)})
    with pytest.raises(HTTPException) as err:
        await geo.get_meetup(people="ava", mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert err.value.status_code == 400
    with pytest.raises(HTTPException) as err:
        await geo.get_meetup(people="ava,kate", mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert err.value.status_code == 400


async def test_more_than_six_people_is_a_400(monkeypatch):
    _patch_common(monkeypatch, {})
    with pytest.raises(HTTPException) as err:
        await geo.get_meetup(people="1,2,3,4,5,6,7", mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert err.value.status_code == 400


async def test_a_bad_candidate_is_a_400(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})
    with pytest.raises(HTTPException) as err:
        await geo.get_meetup(people="ava,bo", candidates="NoAt", mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert err.value.status_code == 400


async def test_no_time_from_one_person_drops_the_place(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})
    _table(monkeypatch, [[600.0, 900.0], [None, 800.0]])
    out = await geo.get_meetup(people="ava,bo", candidates="A@39.75,-105.0|B@39.85,-105.3",
                               mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert [p["name"] for p in out["places"]] == ["B"]
    assert out["places"][0]["max_s"] == 900


async def test_osrm_unavailable_is_a_503(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})

    async def table(sources, destinations, server, profile="driving"):
        return None

    monkeypatch.setattr(geo.map_match, "table", table)
    with pytest.raises(HTTPException) as err:
        await geo.get_meetup(people="ava,bo", candidates="A@39.75,-105.0",
                              mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert err.value.status_code == 503


async def test_the_response_never_contains_a_people_position(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})
    _table(monkeypatch, [[600.0, 900.0], [400.0, 800.0]])
    out = await geo.get_meetup(people="ava,bo", candidates="A@39.75,-105.0|B@39.85,-105.3",
                               mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    for p in out["places"]:
        assert (p["lat"], p["lon"]) not in {(39.70, -104.95), (39.80, -105.20)}
    assert out["people"] == ["ava", "bo"]


async def test_without_candidates_the_household_places_are_used(monkeypatch):
    async def zones():
        return [
            {"name": "Home", "latitude": 39.74, "longitude": -104.99, "radius": 100.0, "private": False},
            {"name": "Work", "latitude": 39.87, "longitude": -105.22, "radius": 150.0, "private": False},
            {"name": "Mine", "latitude": 39.80, "longitude": -105.20, "radius": 50.0, "private": True, "owner": "ava"},
        ]

    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})
    monkeypatch.setattr(geo, "_zones", zones)
    seen = _table(monkeypatch, [[600.0, 900.0], [400.0, 800.0]])
    out = await geo.get_meetup(people="ava,bo", mode="driving", candidates=None, viewer=None,
                               is_admin=None, x_internal_secret="s")
    # Only the household's (non-private) places are candidates, never a
    # private place of one of the people.
    assert [p["name"] for p in out["places"]] == ["Home", "Work"]
    assert seen["destinations"] == [(39.74, -104.99), (39.87, -105.22)]


async def test_people_names_are_cleaned_like_the_consent_check(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})
    _table(monkeypatch, [[600.0], [400.0]])
    out = await geo.get_meetup(people="AVA,Bo,ava", candidates="A@39.75,-105.0",
                               mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert out["people"] == ["ava", "bo"]
    assert out["skipped"] == []


async def test_candidates_are_kept_within_the_osrm_table_size(monkeypatch):
    names = [f"p{i}" for i in range(6)]
    _patch_common(monkeypatch, {n: _fix(39.70 + i * 0.01, -104.95) for i, n in enumerate(names)})
    candidates = "|".join(f"C{i}@{39.75 + i * 0.001},-105.0" for i in range(30))
    seen = _table(monkeypatch, [[600.0] * 16 for _ in names])
    out = await geo.get_meetup(people=",".join(names), candidates=candidates,
                               mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    # 6 people x 16 candidates stays within OSRM's default table size of 100.
    assert len(seen["destinations"]) == 16
    assert len(out["places"]) == 5


async def test_a_candidate_at_a_people_position_is_dropped(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})
    _table(monkeypatch, [[600.0, 900.0], [400.0, 800.0]])
    out = await geo.get_meetup(people="ava,bo",
                               candidates="AvaPos@39.70,-104.95|B@39.85,-105.3",
                               mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    # Ava's own position is an origin, never a meetup place.
    assert [p["name"] for p in out["places"]] == ["B"]


def _patch_nearby(monkeypatch, places, available=True, seen=None):
    async def nearby(lat, lon, radius_m, kinds, limit):
        if seen is not None:
            seen.update(centre=(lat, lon), radius_m=radius_m, kinds=kinds, limit=limit)
        return {"available": available, "places": places}

    monkeypatch.setattr(geo.nearby_places, "nearby", nearby)


async def test_kinds_meet_at_real_places_near_the_middle(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -104.95)})
    seen: dict = {}
    _patch_nearby(monkeypatch, [
        {"id": 1, "name": "Tacos", "kind": "food", "type": "restaurant", "lat": 39.75, "lon": -104.96,
         "distance_m": 100, "brand": "Taqueria", "cuisine": "mexican", "opening_hours": "11-21"},
        {"id": 2, "name": "Green", "kind": "park", "type": "park", "lat": 39.76, "lon": -104.95,
         "distance_m": 200},
    ], seen=seen)
    _table(monkeypatch, [[600.0, 900.0], [400.0, 800.0]])
    out = await geo.get_meetup(people="ava,bo", kinds="food,park", mode="driving", viewer=None,
                               is_admin=None, x_internal_secret="s")
    # The candidates come from the household's nearby lookup, around the
    # middle of the group: two people 0.1 degree apart give a radius above
    # 1500 m and at most 25000 m, and the table stays inside OSRM's limit.
    assert seen["centre"] == (39.75, -104.95)
    assert seen["kinds"] == "food,park"
    assert 1500 < seen["radius_m"] <= 25000
    assert seen["limit"] == 50
    assert [p["name"] for p in out["places"]] == ["Tacos", "Green"]
    assert out["places"][0]["kind"] == "food"
    assert out["places"][0]["type"] == "restaurant"
    assert out["places"][0]["brand"] == "Taqueria"
    # Only the place fields the answer needs; no person's position, no centre.
    assert "cuisine" not in out["places"][0] and "opening_hours" not in out["places"][0]
    assert all((p["lat"], p["lon"]) not in {(39.70, -104.95), (39.80, -104.95), (39.75, -104.95)}
               for p in out["places"])
    assert "nearby_available" not in out
    assert "fuel_prices" not in out


async def test_the_best_of_each_asked_kind_is_kept_even_when_a_kind_ranks_lower(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -104.95)})
    _patch_nearby(monkeypatch, [
        {"id": i, "name": name, "kind": "food", "type": "restaurant", "lat": 39.75, "lon": -104.96,
         "distance_m": 100 * i}
        for i, name in enumerate(["F1", "F2", "F3", "F4", "F5", "F6"], start=1)
    ] + [{"id": 7, "name": "Park", "kind": "park", "type": "park", "lat": 39.76, "lon": -104.95,
          "distance_m": 700}])
    # F1..F6 and Park rank in that order, so a plain top 5 would drop the park.
    _table(monkeypatch, [[10, 20, 30, 40, 50, 60, 70], [5, 6, 7, 8, 9, 10, 11]])
    out = await geo.get_meetup(people="ava,bo", kinds="food,park", mode="driving", viewer=None,
                               is_admin=None, x_internal_secret="s")
    # The best of each asked kind is kept, then filled by rank up to
    # max(5, kinds): the park survives, F5 and F6 do not.
    assert [p["name"] for p in out["places"]] == ["F1", "F2", "F3", "F4", "Park"]
    maxes = [p["max_s"] for p in out["places"]]
    assert maxes == sorted(maxes)


async def test_explicit_candidates_mean_nearby_is_not_called(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})

    async def nearby(lat, lon, radius_m, kinds, limit):
        raise AssertionError("nearby must not be called when candidates are given")

    monkeypatch.setattr(geo.nearby_places, "nearby", nearby)
    _table(monkeypatch, [[600.0], [400.0]])
    out = await geo.get_meetup(people="ava,bo", candidates="A@39.75,-105.0", kinds="food,park",
                               mode="driving", viewer=None, is_admin=None, x_internal_secret="s")
    assert [p["name"] for p in out["places"]] == ["A"]
    assert "nearby_available" not in out


async def test_an_unknown_kind_is_a_400(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -105.20)})

    async def nearby(lat, lon, radius_m, kinds, limit):
        raise ValueError(f"unknown kind: {kinds}")

    monkeypatch.setattr(geo.nearby_places, "nearby", nearby)
    with pytest.raises(HTTPException) as err:
        await geo.get_meetup(people="ava,bo", kinds="volcano", mode="driving", viewer=None,
                             is_admin=None, x_internal_secret="s")
    assert err.value.status_code == 400
    assert "unknown kind" in err.value.detail


async def test_nearby_unavailable_means_no_places(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -104.95)})
    _patch_nearby(monkeypatch, [], available=False)
    out = await geo.get_meetup(people="ava,bo", kinds="food", mode="driving", viewer=None,
                               is_admin=None, x_internal_secret="s")
    assert out["places"] == []
    assert out["nearby_available"] is False


async def test_a_fuel_place_carries_the_area_prices(monkeypatch):
    _patch_common(monkeypatch, {"ava": _fix(39.70, -104.95), "bo": _fix(39.80, -104.95)})
    _patch_nearby(monkeypatch, [
        {"id": 1, "name": "Gas", "kind": "fuel", "type": "fuel", "lat": 39.76, "lon": -104.96,
         "distance_m": 100},
    ])
    seen: dict = {}

    async def area_prices(lat, lon, fuel):
        seen["point"] = (lat, lon)
        seen["fuel"] = fuel
        return {"source": "aaa", "regular": 3.11}

    monkeypatch.setattr(geo, "_area_fuel_prices", area_prices)
    _table(monkeypatch, [[600.0], [400.0]])
    out = await geo.get_meetup(people="ava,bo", kinds="fuel", mode="driving", viewer=None,
                               is_admin=None, x_internal_secret="s")
    assert [p["name"] for p in out["places"]] == ["Gas"]
    assert out["places"][0]["kind"] == "fuel"
    assert out["fuel_prices"] == {"source": "aaa", "regular": 3.11}
    # Priced around the middle of the group, never for one vehicle's fuel.
    assert seen["point"] == (39.75, -104.95)
    assert seen["fuel"] is None
