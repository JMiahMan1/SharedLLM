"""Finding the map regions trips need that the road network lacks."""
import json

import pytest

from services.geo import map_regions

# Two squares, a parent containing a child: the child is the one to add.
INDEX = {"features": [
    {"properties": {"id": "us-west", "name": "US West", "parent": "us",
                    "urls": {"pbf": "https://download.geofabrik.de/north-america/us-west-latest.osm.pbf"}},
     "geometry": {"type": "Polygon", "coordinates": [[[-125, 30], [-100, 30], [-100, 50], [-125, 50], [-125, 30]]]}},
    {"properties": {"id": "us/new-mexico", "name": "New Mexico", "parent": "us-west",
                    "urls": {"pbf": "https://download.geofabrik.de/north-america/us/new-mexico-latest.osm.pbf"}},
     "geometry": {"type": "MultiPolygon", "coordinates": [[[[-109, 31], [-103, 31], [-103, 37], [-109, 37], [-109, 31]]]]}},
]}


def test_the_smallest_region_containing_the_point():
    got = map_regions.region_for(INDEX, 35.08, -106.65)  # Albuquerque
    assert got["name"] == "New Mexico" and got["url"].endswith("new-mexico-latest.osm.pbf")


# As Geofabrik lists them: US West is a grouping with no subregions of its
# own, listed before the states, which belong to US.
REAL_SHAPE = {"features": [
    {"properties": {"id": "us", "name": "United States", "parent": "north-america",
                    "urls": {"pbf": "https://download.geofabrik.de/north-america/us-latest.osm.pbf"}},
     "geometry": {"type": "Polygon", "coordinates": [[[-125, 24], [-66, 24], [-66, 50], [-125, 50], [-125, 24]]]}},
    {"properties": {"id": "us-west", "name": "US West", "parent": "north-america",
                    "urls": {"pbf": "https://download.geofabrik.de/north-america/us-west-latest.osm.pbf"}},
     "geometry": {"type": "Polygon", "coordinates": [[[-125, 30], [-100, 30], [-100, 50], [-125, 50], [-125, 30]]]}},
    {"properties": {"id": "us/utah", "name": "Utah", "parent": "us",
                    "urls": {"pbf": "https://download.geofabrik.de/north-america/us/utah-latest.osm.pbf"}},
     "geometry": {"type": "MultiPolygon", "coordinates": [[[[-114, 37], [-109, 37], [-109, 42], [-114, 42], [-114, 37]]]]}},
]}


def test_a_state_beats_an_overlapping_grouping_listed_first():
    got = map_regions.region_for(REAL_SHAPE, 40.76, -111.89)  # Salt Lake City
    assert got["id"] == "us/utah"


def test_no_region_outside_every_outline():
    assert map_regions.region_for(INDEX, 10.0, 10.0) is None


class FakeRedis:
    def __init__(self):
        self.h, self.s = {}, {}

    async def get(self, k):
        return self.s.get(k)

    async def set(self, k, v, ex=None):
        self.s[k] = v

    async def hget(self, k, f):
        return self.h.get(k, {}).get(f)

    async def hset(self, k, f, v):
        self.h.setdefault(k, {})[f] = v

    async def hdel(self, k, f):
        self.h.get(k, {}).pop(f, None)

    async def hgetall(self, k):
        return dict(self.h.get(k, {}))


@pytest.mark.asyncio
async def test_an_off_map_trip_end_is_recorded_once(monkeypatch):
    r = FakeRedis()
    await r.set(map_regions.INDEX_KEY, json.dumps(INDEX))

    async def off(lat, lon, url):
        return True
    monkeypatch.setattr(map_regions, "off_map", off)
    await map_regions.note_if_off_map(r, 35.08, -106.65, "http://osrm:5000")
    await map_regions.note_if_off_map(r, 35.10, -106.60, "http://osrm:5000")
    needed = await map_regions.needed(r)
    assert [n["name"] for n in needed] == ["New Mexico"]


@pytest.mark.asyncio
async def test_an_on_map_point_records_nothing(monkeypatch):
    r = FakeRedis()

    async def on(lat, lon, url):
        return False
    monkeypatch.setattr(map_regions, "off_map", on)
    assert await map_regions.note_if_off_map(r, 39.9725, -105.3257, "http://osrm:5000") is None
    assert await map_regions.needed(r) == []


# Pruning stale entries: the control plane commits everything needed()
# returns, so an entry that outlived its reason would be committed again.
UTAH_URL = "https://download.geofabrik.de/north-america/us/utah-latest.osm.pbf"
WEST_URL = "https://download.geofabrik.de/north-america/us-west-latest.osm.pbf"


async def _store(r, url, entry):
    await r.hset(map_regions.NEEDED_KEY, url, json.dumps(entry))


@pytest.mark.asyncio
async def test_a_legacy_entry_without_a_point_is_removed():
    r = FakeRedis()
    await _store(r, WEST_URL, {"id": "us-west", "name": "US West", "url": WEST_URL,
                               "first_seen": 100.0})

    got = await map_regions.needed(r, "http://osrm:5000", REAL_SHAPE)

    assert got == []
    assert await r.hget(map_regions.NEEDED_KEY, WEST_URL) is None


@pytest.mark.asyncio
async def test_an_entry_whose_point_the_map_now_covers_is_removed(monkeypatch):
    r = FakeRedis()
    await _store(r, UTAH_URL, {"id": "us/utah", "name": "Utah", "url": UTAH_URL,
                               "first_seen": 100.0, "lat": 40.76, "lon": -111.89})

    async def covered(lat, lon, url):
        return False
    monkeypatch.setattr(map_regions, "off_map", covered)
    got = await map_regions.needed(r, "http://osrm:5000", REAL_SHAPE)

    assert got == []
    assert await r.hget(map_regions.NEEDED_KEY, UTAH_URL) is None


@pytest.mark.asyncio
async def test_an_entry_whose_point_now_maps_to_a_state_replaces_the_grouping(monkeypatch):
    r = FakeRedis()
    await _store(r, WEST_URL, {"id": "us-west", "name": "US West", "url": WEST_URL,
                               "first_seen": 100.0, "lat": 40.76, "lon": -111.89})

    async def off(lat, lon, url):
        return True
    monkeypatch.setattr(map_regions, "off_map", off)
    got = await map_regions.needed(r, "http://osrm:5000", REAL_SHAPE)

    assert [n["url"] for n in got] == [UTAH_URL]
    assert got[0]["name"] == "Utah" and got[0]["id"] == "us/utah"
    assert got[0]["first_seen"] == 100.0  # first_seen kept
    assert got[0]["lat"] == 40.76 and got[0]["lon"] == -111.89
    assert await r.hget(map_regions.NEEDED_KEY, WEST_URL) is None


@pytest.mark.asyncio
async def test_with_osrm_unavailable_entries_are_kept(monkeypatch):
    r = FakeRedis()
    entry = {"id": "us/utah", "name": "Utah", "url": UTAH_URL,
             "first_seen": 100.0, "lat": 40.76, "lon": -111.89}
    await _store(r, UTAH_URL, entry)

    async def cannot_say(lat, lon, url):
        return None
    monkeypatch.setattr(map_regions, "off_map", cannot_say)
    got = await map_regions.needed(r, "http://osrm:5000", REAL_SHAPE)

    assert [n["url"] for n in got] == [UTAH_URL]
    assert await r.hget(map_regions.NEEDED_KEY, UTAH_URL) == json.dumps(entry)
