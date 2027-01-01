"""Regression tests for the response-path fixes.

Covers the two failure modes fixed in this change:
  * slow optional name enrichment must not delay the /trips response beyond
    the time budget (the enrichment runs on a bounded queue)
  * notification failure must not fail a steps sync, and notifications must
    not sit on the critical response path (they are a background task)
"""
import asyncio
import fnmatch
import json
import time

import pytest
from fastapi.testclient import TestClient

import services.geo.main as geo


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
        self.hashes.setdefault(hname, {})[key] = value

    async def hgetall(self, hname):
        return dict(self.hashes.get(hname, {}))

    async def zadd(self, zname, mapping):
        self.zsets.setdefault(zname, [])
        for val, score in mapping.items():
            self.zsets[zname] = [(v, s) for v, s in self.zsets[zname] if v != val]
            self.zsets[zname].append((val, score))

    async def zrevrange(self, zname, start, stop):
        items = self.zsets.get(zname, [])
        sorted_items = sorted(items, key=lambda x: x[1], reverse=True)
        vals = [item[0] for item in sorted_items]
        return vals[start : stop + 1] if stop >= 0 else vals[start:]

    async def keys(self, pattern):
        return [k for k in [*self.data, *self.zsets] if fnmatch.fnmatchcase(k, pattern)]


def _sample_trip(trip_id, user_id, start):
    return {
        "id": trip_id,
        "user_id": user_id,
        "user_name": user_id.title(),
        "start_time": start,
        "end_time": start + 1800,
        "duration_seconds": 1800,
        "distance_miles": 12.0,
        "top_speed_mph": 55.0,
        "start_location": {"name": "Main Street", "latitude": 39.7392, "longitude": -104.9903},
        "end_location": {"name": "Oak Street", "latitude": 39.8225, "longitude": -105.0557},
        "vehicle_id": "truck",
        "vehicle_name": "Truck",
        "fuel_type": "gasoline",
        "mpg": 24.0,
        "cost_per_gallon": 3.65,
        "fuel_used_gal": 0.5,
        "trip_cost_usd": 1.83,
        "status": "completed",
    }


def _insert_trip(r, trip):
    r.data[f"geo:trip:{trip['id']}"] = json.dumps(trip)
    r.zsets.setdefault(f"geo:trips:user:{trip['user_id']}", []).append((trip["id"], trip["start_time"]))
    r.zsets.setdefault("geo:trips:all", []).append((trip["id"], trip["start_time"]))


@pytest.fixture
def fake_redis(monkeypatch):
    r = FakeRedis()

    async def _get_r():
        return r

    monkeypatch.setattr(geo, "get_redis", _get_r)
    return r


@pytest.fixture
def client(fake_redis):
    return TestClient(geo.app, headers={"X-Internal-Secret": geo.INTERNAL_SECRET})


async def _flush_background_tasks():
    while geo._BACKGROUND_TASKS:
        await asyncio.gather(*list(geo._BACKGROUND_TASKS), return_exceptions=True)


def test_slow_place_enrichment_does_not_delay_get_trips(monkeypatch, client, fake_redis):
    """A slow optional place lookup must not delay the /trips response.

    The enrichment runs inside a bounded budget; the response returns within
    that budget even when the lookup is slower than the budget.
    """
    now = time.time()
    _insert_trip(fake_redis, _sample_trip("t_slow", "alex", now - 3600))

    async def slow(stored, lat, lon):
        await asyncio.sleep(5.0)
        return f"Place {lat}", "osm"

    monkeypatch.setattr(geo, "_resolve_place_if_better", slow)
    monkeypatch.setattr(geo, "_is_street_only_name", lambda name: True)

    started = time.time()
    resp = client.get("/trips", params={"user_id": "alex", "viewer": "alex"})
    elapsed = time.time() - started

    assert resp.status_code == 200
    assert elapsed < 3.0, f"response took {elapsed:.1f}s (budget 2.0s + overhead)"
    # The trip is still in the list with its stored label (not enriched).
    trips = resp.json()["trips"]
    assert trips[0]["start_location"]["name"] == "Main Street"


@pytest.mark.asyncio
async def test_step_goal_notification_failure_does_not_fail_steps_sync(client, fake_redis, monkeypatch):
    """A failing notification must not fail the steps sync request."""
    async def boom(payload):
        raise RuntimeError("notify is down")

    monkeypatch.setattr(geo, "_send_notice", boom)
    monkeypatch.setattr(geo, "_resolve_reporting_tz", lambda tz: "UTC")

    resp = client.post("/steps", json={"steps": 12000, "user_id": "alex"})
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"

    # The failure happened in the background; it must be swallowed, not raised.
    await _flush_background_tasks()


@pytest.mark.asyncio
async def test_step_goal_notification_is_off_the_critical_path(client, fake_redis, monkeypatch):
    """A slow notification must not delay the steps sync response."""
    async def slow(payload):
        await asyncio.sleep(2.0)
        return True

    monkeypatch.setattr(geo, "_send_notice", slow)
    monkeypatch.setattr(geo, "_resolve_reporting_tz", lambda tz: "UTC")

    started = time.time()
    resp = client.post("/steps", json={"steps": 12000, "user_id": "alex"})
    elapsed = time.time() - started

    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert elapsed < 1.5, f"steps sync took {elapsed:.1f}s - notification is not off the critical path"

    await _flush_background_tasks()


@pytest.mark.asyncio
async def test_deferred_notification_swallows_errors(monkeypatch):
    """_deferred_notify_health_goal must not raise even when notify fails."""

    async def boom(payload):
        raise RuntimeError("notify is down")

    monkeypatch.setattr(geo, "_send_notice", boom)
    # must not raise
    await geo._deferred_notify_health_goal("alex", "Title", "Body", "2026-10-18")
