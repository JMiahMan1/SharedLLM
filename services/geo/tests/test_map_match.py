"""Snapping trip routes to roads with OSRM, and serving raw points when it
cannot (no OSRM configured, OSRM down, too few good fixes)."""
import pytest

from services.geo import map_match


def test_only_accurate_fixes_are_matched():
    pts = [{"t": 3, "lat": 1.0, "lon": 1.0, "acc": 8}, {"t": 1, "lat": 2.0, "lon": 2.0, "acc": 600},
           {"t": 2, "lat": 3.0, "lon": 3.0, "acc": 20}, {"t": 4, "lat": 1.0, "lon": 1.0, "acc": 5}]
    used = map_match.usable(pts)
    assert [p["t"] for p in used] == [2, 3]  # time order, coarse fix out, repeat out


@pytest.mark.asyncio
async def test_no_osrm_means_no_match():
    assert await map_match.match([{"t": 1, "lat": 1, "lon": 1, "acc": 5}, {"t": 2, "lat": 2, "lon": 2, "acc": 5}], None) is None


@pytest.mark.asyncio
async def test_osrm_down_means_no_match():
    pts = [{"t": 1, "lat": 39.6725, "lon": -104.9257, "acc": 5}, {"t": 2, "lat": 39.7725, "lon": -104.9257, "acc": 5}]
    assert await map_match.match(pts, "http://127.0.0.1:9") is None


@pytest.mark.asyncio
async def test_a_match_returns_the_road_path(monkeypatch):
    async def fake_chunk(session, base, chunk, profile="driving"):
        # OSRM returns [lon, lat]; the road bends through an extra vertex
        return [[-104.9257, 39.6725], [-104.9157, 39.7225], [-104.9257, 39.7725]], 6000.0, 6000.0 * 0.8
    monkeypatch.setattr(map_match, "_match_chunk", fake_chunk)
    pts = [{"t": 1, "lat": 39.6725, "lon": -104.9257, "acc": 5}, {"t": 2, "lat": 39.7725, "lon": -104.9257, "acc": 5}]
    got = await map_match.match(pts, "http://osrm:5000")
    assert got["coordinates"] == [[39.6725, -104.9257], [39.7225, -104.9157], [39.7725, -104.9257]]
    assert got["distance_m"] == 6000.0
    assert got["matched"] is True and abs(got["confidence"] - 0.8) < 1e-9


@pytest.mark.asyncio
async def test_long_trails_are_matched_in_overlapping_chunks(monkeypatch):
    calls = []

    async def fake_chunk(session, base, chunk, profile="driving"):
        calls.append(len(chunk))
        return [[p["lon"], p["lat"]] for p in chunk], 1.0, 1.0
    monkeypatch.setattr(map_match, "_match_chunk", fake_chunk)
    pts = [{"t": i, "lat": 33 + i * 0.001, "lon": -104.9257, "acc": 5} for i in range(250)]
    got = await map_match.match(pts, "http://osrm:5000")
    assert calls == [100, 100, 52]
    assert len(got["coordinates"]) == 250  # shared boundary fixes are not doubled


@pytest.mark.asyncio
async def test_no_road_path_is_reported_not_hidden(monkeypatch):
    """A trail that fits no road is a phantom; that must differ from OSRM
    being unavailable (None), or real trips would be discarded when it is down."""
    async def no_match(session, base, chunk, profile="driving"):
        raise map_match._NoMatch("NoMatch")
    monkeypatch.setattr(map_match, "_match_chunk", no_match)
    pts = [{"t": 1, "lat": 39.6725, "lon": -104.9257, "acc": 5}, {"t": 2, "lat": 39.7725, "lon": -104.9257, "acc": 5}]
    assert await map_match.match(pts, "http://osrm:5000") == {"matched": False, "used": 2}


@pytest.mark.asyncio
async def test_route_and_table_without_osrm_are_none():
    assert await map_match.route((39.6725, -104.9257), (39.7725, -104.9257), None) is None
    assert await map_match.table([(39.6725, -104.9257)], [(39.7725, -104.9257)], None) is None


class _TableResp:
    def __init__(self, payload: dict):
        self._payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    async def json(self, content_type=None):
        return self._payload


class _TableSession:
    """A stand-in for aiohttp's session that records the table request."""

    def __init__(self, payload: dict, seen: list):
        self._payload = payload
        self._seen = seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_exc):
        return False

    def get(self, url, params=None, timeout=None):
        self._seen.append((url, params))
        return _TableResp(self._payload)


@pytest.mark.asyncio
async def test_table_tolerates_a_null_duration_row(monkeypatch):
    seen: list = []
    payload = {"code": "Ok", "durations": [None, [30.0]]}
    monkeypatch.setattr(map_match.aiohttp, "ClientSession", lambda: _TableSession(payload, seen))
    out = await map_match.table([(1.0, 2.0), (3.0, 4.0)], [(5.0, 6.0)], "http://osrm:5000")
    assert out == [[], [30.0]]


@pytest.mark.asyncio
async def test_table_many_sources_and_destinations(monkeypatch):
    seen: list = []
    payload = {"code": "Ok", "durations": [[10.0, 20.0, None], [30.0, 40.0, None]]}
    monkeypatch.setattr(map_match.aiohttp, "ClientSession", lambda: _TableSession(payload, seen))
    out = await map_match.table([(1.0, 2.0), (3.0, 4.0)],
                                 [(5.0, 6.0), (7.0, 8.0), (9.0, 10.0)],
                                 "http://osrm:5000")
    assert out == [[10.0, 20.0, None], [30.0, 40.0, None]]
    url, params = seen[0]
    assert "/table/v1/driving/" in url
    assert params["sources"] == "0;1"
    assert params["destinations"] == "2;3;4"
    assert params["annotations"] == "duration"
