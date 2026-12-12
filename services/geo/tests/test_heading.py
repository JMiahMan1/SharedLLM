"""The "on the way" heading: the pure decision, and the route's consent.

The decision lives in ``services/geo/heading.py`` as pure functions so the
window rules (ten minutes, two fixes, movement, the ETA/distance drop
thresholds) are testable without Redis or the road network.
"""
import json
import time

from fastapi.testclient import TestClient

import services.geo.heading as heading_mod
import services.geo.main as geo
from services.config import INTERNAL_SECRET

SECRET = {"X-Internal-Secret": INTERNAL_SECRET}

HOME = {"id": "zone.home", "name": "Home", "entity_id": "zone.home",
        "latitude": 39.7392, "longitude": -104.9903, "radius": 100.0}
WORK = {"id": "zone.work", "name": "Work", "entity_id": "zone.work",
        "latitude": 39.8725, "longitude": -105.2257, "radius": 150.0}


def _fix(t, lat, lon, spd=0.0):
    return {"t": t, "lat": lat, "lon": lon, "spd": spd}


def _route(duration_s, distance_m=1000.0):
    return {"duration_s": duration_s, "distance_m": distance_m}


def _pair(start, end):
    return {"start": start, "end": end}


# --- the pure decision -------------------------------------------------------

def test_approaching_to_home_reports_the_drop():
    """The person moved toward home and the road ETA dropped by at least
    two minutes over the window, so home is the heading."""
    fixes = [_fix(0, 39.80, -104.99), _fix(60, 39.745, -104.99)]
    etas = [_pair(_route(900.0), _route(300.0))]
    out = heading_mod.heading_decision(fixes, [HOME], etas, now=1000.0)
    assert out["heading_to"] == {"name": "Home", "id": "zone.home"}
    assert out["eta_s"] == 300
    assert out["eta_at"] == 1300


def test_a_distance_drop_alone_counts():
    """No ETA drop (the road time did not move), but the straight-line
    distance to home fell by at least 25 percent over the window."""
    fixes = [_fix(0, 39.80, -104.99), _fix(60, 39.745, -104.9903)]
    etas = [_pair(_route(900.0), _route(900.0))]
    out = heading_mod.heading_decision(fixes, [HOME], etas, now=1000.0)
    assert out["heading_to"] == {"name": "Home", "id": "zone.home"}


def test_moving_away_has_no_heading():
    """The person moved away from home: no drop to any place."""
    fixes = [_fix(0, 39.7395, -104.9903), _fix(60, 39.80, -104.99)]
    etas = [_pair(_route(300.0), _route(900.0))]
    out = heading_mod.heading_decision(fixes, [HOME], etas, now=1000.0)
    assert out == {"heading_to": None}


def test_parked_has_no_heading():
    """Two fixes at one spot, no speed: not moving, so no heading."""
    fixes = [_fix(0, 39.7395, -104.9903), _fix(60, 39.7395, -104.9903)]
    etas = [_pair(_route(900.0), _route(300.0))]
    out = heading_mod.heading_decision(fixes, [HOME], etas, now=1000.0)
    assert out == {"heading_to": None}


def test_too_few_fixes_has_no_heading():
    """One fix in the window is not a comparison over the window."""
    fixes = [_fix(0, 39.80, -104.99)]
    etas = [_pair(_route(900.0), _route(300.0))]
    out = heading_mod.heading_decision(fixes, [HOME], etas, now=1000.0)
    assert out == {"heading_to": None}


def test_gps_jitter_while_parked_is_not_moving():
    """Parked 150 m from home with fixes wandering 40 m: not travelling."""
    fixes = [_fix(0, 39.7405, -104.9903), _fix(60, 39.74085, -104.9903)]
    etas = [_pair(_route(120.0), _route(60.0))]
    out = heading_mod.heading_decision(fixes, [HOME], etas, now=1000.0)
    assert out == {"heading_to": None}


def test_already_at_the_place_has_no_heading():
    """The last fix is inside home's radius: that is arriving, not on the way."""
    fixes = [_fix(0, 39.80, -104.99), _fix(60, 39.7393, -104.9903)]
    etas = [_pair(_route(900.0), _route(10.0))]
    out = heading_mod.heading_decision(fixes, [HOME], etas, now=1000.0)
    assert out == {"heading_to": None}


def test_order_places_puts_home_first():
    ordered = heading_mod.order_places([WORK, HOME])
    assert [p["id"] for p in ordered] == ["zone.home", "zone.work"]


# --- the route ----------------------------------------------------------------


def test_endpoint_refuses_a_viewer_who_may_not_see_the_person(monkeypatch):
    """Consent first: a viewer who may not see the person gets 404, the
    same shape the other per-user geo reads use."""
    async def _sharing():
        return {"users": []}

    monkeypatch.setattr(geo, "_fetch_activity_sharing", _sharing)
    client = TestClient(geo.app, headers=SECRET)
    r = client.get("/people/gracie/heading", params={"viewer": "pat"})
    assert r.status_code == 404, r.text
    assert "not shared" in r.text


def test_endpoint_requires_the_internal_secret():
    client = TestClient(geo.app)
    r = client.get("/people/gracie/heading")
    assert r.status_code == 403, r.text


class _FakeRedis:
    """Just enough Redis for the heading route: the fix zset and the
    per-person decision cache."""

    def __init__(self, fixes=None):
        self.fixes = {k: list(v) for k, v in (fixes or {}).items()}
        self.store = {}

    async def zrangebyscore(self, key, min, max):
        return [json.dumps(f) for f in self.fixes.get(key, []) if min <= f["t"] <= max]

    async def get(self, key):
        return self.store.get(key)

    async def set(self, key, value, ex=None):
        self.store[key] = value


def _stub_heading_backend(monkeypatch, home=HOME, work=WORK):
    """Redis with two fixes inside the ten-minute window, the places from
    HomeHub, and road routes that get shorter as the person nears home.
    Returns the fake Redis instance."""
    now = time.time()
    redis = _FakeRedis({
        "geo:history:gracie": [
            _fix(now - 300, 39.80, -104.99),
            _fix(now - 60, 39.7450, -104.9903),
        ],
    })

    async def _get_redis():
        return redis

    async def _zones():
        return [home, work]

    async def _route(a, b, osrm_url, profile="driving"):
        d = heading_mod.distance(a[0], a[1], b[0], b[1])
        if d > 1000.0:
            return {"duration_s": 900.0, "distance_m": d}
        return {"duration_s": 300.0, "distance_m": d}

    monkeypatch.setattr(geo, "get_redis", _get_redis)
    monkeypatch.setattr(geo, "_zones_cached", _zones)
    monkeypatch.setattr(geo.map_match, "route", _route)
    return redis


def test_endpoint_reports_a_heading_from_the_window(monkeypatch):
    """End to end: two fixes in the window, moving toward home, and the
    road ETA to home dropped by at least two minutes."""
    _stub_heading_backend(monkeypatch)
    client = TestClient(geo.app, headers=SECRET)
    r = client.get("/people/gracie/heading")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["heading_to"] == {"name": "Home", "id": "zone.home"}
    assert body["eta_s"] == 300
    assert body["eta_at"] > time.time()


def test_endpoint_caches_the_decision_per_person(monkeypatch):
    """The decision is cached under the person's key, and the second
    request is served from the cache."""
    redis = _stub_heading_backend(monkeypatch)
    client = TestClient(geo.app, headers=SECRET)
    r = client.get("/people/gracie/heading")
    assert r.status_code == 200, r.text
    assert "geo:heading:gracie:own" in redis.store
    r2 = client.get("/people/gracie/heading")
    assert r2.status_code == 200, r2.text
    assert r2.json() == r.json()
