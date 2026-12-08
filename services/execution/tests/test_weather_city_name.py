"""Weather city name resolution: 'Where you are' -> actual city via geo service."""
import json

import pytest

import services.execution.weather as w
from services.common import http as common_http


def hour(i, **kw):
    base = {"ts": 1_800_000_000 + i * 3600, "temp": 70.0, "precip_prob": 5.0, "precip": 0.0,
            "snow": 0.0, "icon": "clear", "label": "Clear", "gust": 10.0, "code": 0}
    return {**base, **kw}


def forecast(hours, units="imperial", name="Test Location"):
    u = {"imperial": {"temp": "°F", "wind": "mph", "precip": "in"},
         "metric": {"temp": "°C", "wind": "km/h", "precip": "mm"}}[units]
    return {"units": {"system": units, **u}, "utc_offset_seconds": -6 * 3600, "hourly": hours,
            "daily": [], "current": {"temp": hours[0]["temp"] if hours else None},
            "location": {"name": name, "latitude": 0.0, "longitude": 0.0},
            "cache_version": w.wx._CACHE_VERSION, "fetched_at": 1_800_000_000}


class FakeRedis:
    def __init__(self):
        self.kv = {}

    async def get(self, key):
        return self.kv.get(key)

    async def set(self, key, value, ex=None):
        self.kv[key] = value


class FakeResp:
    def __init__(self, status, data):
        self.status, self.data = status, data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self.data


class FakeClient:
    def __init__(self):
        self.calls = []
        self.responses = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params, headers))
        resp = self.responses.pop(0) if self.responses else FakeResp(200, {"name": "El Paso, TX"})
        return resp


@pytest.fixture
def geo_client(monkeypatch):
    client = FakeClient()
    monkeypatch.setattr(common_http, "get_client", lambda: client)
    return client


@pytest.fixture
def redis_fake(monkeypatch):
    redis = FakeRedis()
    async def fake_r():
        return redis
    monkeypatch.setattr(w, "_r", fake_r)
    return redis


@pytest.fixture
def cfg():
    return {w.SETTING_UNITS: "imperial", w.SETTING_API_URL: ""}


# --- _needs_city_name ----------------------------------------------------------


def test_needs_city_name_true_for_where_you_are():
    assert w._needs_city_name("Where you are") is True
    assert w._needs_city_name("where you are") is True
    assert w._needs_city_name("  Where you are  ") is True


def test_needs_city_name_true_for_blank_or_none():
    assert w._needs_city_name("") is True
    assert w._needs_city_name(None) is True
    assert w._needs_city_name("   ") is True


def test_needs_city_name_false_for_custom_names():
    assert w._needs_city_name("Denver") is False
    assert w._needs_city_name("Home") is False
    assert w._needs_city_name("Grandma's cabin") is False
    assert w._needs_city_name("My Office") is False


# --- _city_name_for ------------------------------------------------------------


@pytest.mark.asyncio
async def test_city_name_for_returns_city(geo_client):
    geo_client.responses = [FakeResp(200, {"name": "El Paso, TX"})]
    name = await w._city_name_for(31.72, -106.31)
    assert name == "El Paso, TX"
    assert len(geo_client.calls) == 1
    url, params, headers = geo_client.calls[0]
    assert url.endswith("/city-name")
    assert params == {"lat": 31.72, "lon": -106.31}
    assert headers.get("X-Internal-Secret") is not None


@pytest.mark.asyncio
async def test_city_name_for_returns_none_on_non_200(geo_client):
    geo_client.responses = [FakeResp(500, {"detail": "error"})]
    name = await w._city_name_for(31.72, -106.31)
    assert name is None


@pytest.mark.asyncio
async def test_city_name_for_returns_none_on_exception(geo_client):
    geo_client.responses = [Exception("network down")]
    name = await w._city_name_for(31.72, -106.31)
    assert name is None


@pytest.mark.asyncio
async def test_city_name_for_returns_none_on_empty_name(geo_client):
    geo_client.responses = [FakeResp(200, {"name": ""})]
    name = await w._city_name_for(31.72, -106.31)
    assert name is None


# --- forecast_for --------------------------------------------------------------


@pytest.mark.asyncio
async def test_forecast_for_resolves_city_on_fresh_fetch(cfg, geo_client, redis_fake, monkeypatch):
    geo_client.responses = [FakeResp(200, {"name": "El Paso, TX"})]

    async def fetch_forecast(lat, lon, units=None, base_url=None, name=None):
        assert name == "El Paso, TX"
        return forecast([hour(0)], units, name=name)

    monkeypatch.setattr(w.wx, "fetch_forecast", fetch_forecast)

    loc = {"name": "Where you are", "latitude": 31.72, "longitude": -106.31}
    fc = await w.forecast_for(loc, cfg)
    assert fc is not None
    assert fc["location"]["name"] == "El Paso, TX"


@pytest.mark.asyncio
async def test_forecast_for_resolves_city_on_cached_fetch(cfg, geo_client, redis_fake, monkeypatch):
    geo_client.responses = [FakeResp(200, {"name": "San Tan Valley"})]

    async def fetch_forecast(lat, lon, units=None, base_url=None, name=None):
        assert name == "San Tan Valley"
        return forecast([hour(0)], units, name=name)

    monkeypatch.setattr(w.wx, "fetch_forecast", fetch_forecast)

    # Pre-populate cache with a fresh forecast
    key = w._forecast_key({"latitude": 33.17, "longitude": -111.56}, "imperial")
    cached = {
        "cache_version": w.wx._CACHE_VERSION,
        "fetched_at": w.time.time(),
        "location": {"name": "Where you are", "latitude": 33.17, "longitude": -111.56},
        "hourly": [hour(0)],
        "daily": [],
        "current": {"temp": 70},
        "units": {"system": "imperial", "temp": "°F", "wind": "mph", "precip": "in"},
        "utc_offset_seconds": -6 * 3600,
    }
    redis_fake.kv[key] = json.dumps(cached)

    loc = {"name": "Where you are", "latitude": 33.17, "longitude": -111.56}
    fc = await w.forecast_for(loc, cfg)
    assert fc is not None
    assert fc["location"]["name"] == "San Tan Valley"


@pytest.mark.asyncio
async def test_forecast_for_resolves_city_on_stale_fallback(cfg, geo_client, redis_fake, monkeypatch):
    geo_client.responses = [FakeResp(200, {"name": "El Paso, TX"})]

    async def fetch_forecast(lat, lon, units=None, base_url=None, name=None):
        raise RuntimeError("Open-Meteo down")

    monkeypatch.setattr(w.wx, "fetch_forecast", fetch_forecast)

    # Pre-populate cache with a stale forecast
    key = w._forecast_key({"latitude": 31.72, "longitude": -106.31}, "imperial")
    cached = {
        "cache_version": w.wx._CACHE_VERSION,
        "fetched_at": w.time.time() - 20 * 60,  # older than FRESH_S
        "location": {"name": "Where you are", "latitude": 31.72, "longitude": -106.31},
        "hourly": [hour(0)],
        "daily": [],
        "current": {"temp": 70},
        "units": {"system": "imperial", "temp": "°F", "wind": "mph", "precip": "in"},
        "utc_offset_seconds": -6 * 3600,
    }
    redis_fake.kv[key] = json.dumps(cached)

    loc = {"name": "Where you are", "latitude": 31.72, "longitude": -106.31}
    fc = await w.forecast_for(loc, cfg)
    assert fc is not None
    assert fc.get("stale") is True
    assert fc["location"]["name"] == "El Paso, TX"


@pytest.mark.asyncio
async def test_forecast_for_preserves_custom_name_without_geo_call(cfg, geo_client, redis_fake, monkeypatch):
    async def fetch_forecast(lat, lon, units=None, base_url=None, name=None):
        assert name == "Denver"
        return forecast([hour(0)], units, name=name)

    monkeypatch.setattr(w.wx, "fetch_forecast", fetch_forecast)

    loc = {"name": "Denver", "latitude": 39.74, "longitude": -104.99}
    fc = await w.forecast_for(loc, cfg)
    assert fc is not None
    assert fc["location"]["name"] == "Denver"
    assert len(geo_client.calls) == 0  # no geo call


@pytest.mark.asyncio
async def test_forecast_for_preserves_home_name_without_geo_call(cfg, geo_client, redis_fake, monkeypatch):
    async def fetch_forecast(lat, lon, units=None, base_url=None, name=None):
        assert name == "Home"
        return forecast([hour(0)], units, name=name)

    monkeypatch.setattr(w.wx, "fetch_forecast", fetch_forecast)

    loc = {"name": "Home", "latitude": 39.74, "longitude": -104.99}
    fc = await w.forecast_for(loc, cfg)
    assert fc is not None
    assert fc["location"]["name"] == "Home"
    assert len(geo_client.calls) == 0


@pytest.mark.asyncio
async def test_forecast_for_keeps_where_you_are_when_geo_returns_none(cfg, geo_client, redis_fake, monkeypatch):
    geo_client.responses = [FakeResp(200, {"name": None})]

    async def fetch_forecast(lat, lon, units=None, base_url=None, name=None):
        assert name == "Where you are"
        return forecast([hour(0)], units, name=name)

    monkeypatch.setattr(w.wx, "fetch_forecast", fetch_forecast)

    loc = {"name": "Where you are", "latitude": 31.72, "longitude": -106.31}
    fc = await w.forecast_for(loc, cfg)
    assert fc is not None
    assert fc["location"]["name"] == "Where you are"


@pytest.mark.asyncio
async def test_forecast_for_keeps_where_you_are_when_geo_down(cfg, geo_client, redis_fake, monkeypatch):
    geo_client.responses = [Exception("geo down")]

    async def fetch_forecast(lat, lon, units=None, base_url=None, name=None):
        assert name == "Where you are"
        return forecast([hour(0)], units, name=name)

    monkeypatch.setattr(w.wx, "fetch_forecast", fetch_forecast)

    loc = {"name": "Where you are", "latitude": 31.72, "longitude": -106.31}
    fc = await w.forecast_for(loc, cfg)
    assert fc is not None
    assert fc["location"]["name"] == "Where you are"
