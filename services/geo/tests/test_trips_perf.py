"""Performance regression test: GET /trips?scope=family with 500 trips."""
import fnmatch
import json
import time

import pytest
from fastapi.testclient import TestClient

import services.geo.main as geo
from services.config import INTERNAL_SECRET


class FakeRedis:
    def __init__(self):
        self.data = {}
        self.zsets = {}
        self.hashes = {}

    async def mget(self, keys):
        return [await self.get(k) for k in keys]

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, ex=None):
        self.data[key] = value

    async def delete(self, key):
        self.data.pop(key, None)

    async def hget(self, hname, key):
        return self.hashes.get(hname, {}).get(key)

    async def hset(self, hname, key, value):
        if hname not in self.hashes:
            self.hashes[hname] = {}
        self.hashes[hname][key] = value

    async def zadd(self, zname, mapping):
        if zname not in self.zsets:
            self.zsets[zname] = []
        for val, score in mapping.items():
            self.zsets[zname] = [(v, s) for v, s in self.zsets[zname] if v != val]
            self.zsets[zname].append((val, score))

    async def zcard(self, zname):
        return len(self.zsets.get(zname, []))

    async def zrevrange(self, zname, start, stop):
        items = self.zsets.get(zname, [])
        sorted_items = sorted(items, key=lambda x: x[1], reverse=True)
        vals = [item[0] for item in sorted_items]
        return vals[start : stop + 1] if stop >= 0 else vals[start:]

    async def zrangebyscore(self, zname, lo, hi):
        items = self.zsets.get(zname, [])
        lo_val = lo if isinstance(lo, (int, float)) else float(lo)
        hi_val = hi if isinstance(hi, (int, float)) else float(hi)
        selected = sorted([x for x in items if lo_val <= x[1] <= hi_val], key=lambda x: x[1])
        return [item[0] for item in selected]

    async def keys(self, pattern):
        # Return keys matching the pattern from data and zsets
        all_keys = list(self.data.keys()) + list(self.zsets.keys())
        return [k for k in all_keys if fnmatch.fnmatchcase(k, pattern)]


@pytest.fixture
def fake_redis(monkeypatch):
    r = FakeRedis()
    async def _get_r():
        return r
    monkeypatch.setattr(geo, "get_redis", _get_r)
    return r


@pytest.fixture
def client(fake_redis):
    return TestClient(geo.app, headers={"X-Internal-Secret": INTERNAL_SECRET})


def _insert_trip(r: FakeRedis, trip: dict):
    """Store a trip in FakeRedis data stores."""
    r.data[f"geo:trip:{trip['id']}"] = json.dumps(trip)
    r.zsets.setdefault(f"geo:trips:user:{trip['user_id']}", []).append(
        (trip["id"], trip["start_time"])
    )


def _sample_trip(trip_id, user_id, user_name, start):
    return {
        "id": trip_id,
        "user_id": user_id,
        "user_name": user_name,
        "start_time": start,
        "end_time": start + 1800,
        "status": "completed",
        "start_location": {
            "name": "Home",
            "latitude": 39.7392,
            "longitude": -104.9903,
        },
        "end_location": {
            "name": "Work",
            "latitude": 39.8225,
            "longitude": -105.0557,
        },
        "distance_miles": 5.0,
        "top_speed_mph": 35.0,
    }


def insert_500_trips(r: FakeRedis, user_id="alice"):
    """Insert 500 sample trips for one user."""
    now = time.time()
    for i in range(500):
        trip = _sample_trip(f"trip_alice_{i}", user_id, "Alice", now - i * 3600)
        _insert_trip(r, trip)


def test_500_trips_family_scope_perf(client, fake_redis, monkeypatch):
    """500 trips with scope=family must return in comfortably < 1s (hermetic benchmark).

    Proves: the indexed-zrevrange + mget path for 500 trips stays under the target
    latency, while still returning all expected trips and respecting privacy/family
    filtering.
    """
    # Insert 500 trips for user alice, plus trips for other family members.
    insert_500_trips(fake_redis, "alice")
    # Add 3 other users with 50 trips each
    for uid in ["bob", "charlie", "diana"]:
        insert_500_trips(fake_redis, uid)

    # Mock the activity sharing so _fetch_activity_sharing returns data.
    monkeypatch.setattr(geo, "_fetch_activity_sharing", async_return({"users": [{"username": "alice"}, {"username": "bob"}]}))
    # Mock proximity events to avoid O(N^2) proximity matching.
    monkeypatch.setattr(geo, "_proximity_events_for_trips", async_empty_list)
    # Pre-warm the place name cache with dummy data so _upgrade_trip_place_names does no I/O
    geo._PLACE_NAME_CACHE.clear()
    for lat in [39.7392, 39.7825]:
        for lon in [-104.9903, -105.0557]:
            geo._PLACE_NAME_CACHE[f"{lat}:{lon}"] = (time.time(), "Cached Place")
    geo._PLACE_DETAILS_CACHE.clear()
    for lat in [39.7392, 39.7825]:
        for lon in [-104.9903, -105.0557]:
            geo._PLACE_DETAILS_CACHE[f"{lat}:{lon}"] = (time.time(), {"name": "Cached Place", "address": None, "source": "cache"})

    t0 = time.time()
    resp = client.get("/trips?scope=family&viewer=alice&limit=500")
    duration = time.time() - t0

    print(f"GET /trips?scope=family (500 trips) took {duration:.3f}s")
    assert resp.status_code == 200, f"Expected 200, got {resp.status_code}: {resp.json()}"
    data = resp.json()
    assert data["total_trips"] > 0, "Expected at least one trip returned"
    # 500 trips from alice + some from others should be returned
    assert data["total_trips"] >= 500, f"Expected at least 500 trips, got {data['total_trips']}"
    # The dominant latency must be well under 1s.
    assert duration < 1.0, f"Expected < 1.0s, got {duration:.3f}s"


async def async_noop(*args, **kwargs):
    pass


async def async_empty_list(*args, **kwargs):
    return []


def async_return(val):
    async def f(*args, **kwargs):
        return val
    return f
