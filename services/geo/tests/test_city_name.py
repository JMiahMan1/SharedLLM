"""City name resolution from Nominatim reverse geocoding (cached in Redis)."""
import pytest

import services.geo.main as geo
from services.config import INTERNAL_SECRET


class R:
    def __init__(self):
        self.kv = {}

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, ex=None):
        self.kv[k] = v


class Resp:
    def __init__(self, data):
        self.data = data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self.data


class Client:
    def __init__(self, data):
        self.data, self.calls = data, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, params))
        return Resp(self.data)


class Routed:
    """A client answering per base URL; an Exception value means unreachable."""

    def __init__(self, answers):
        self.answers, self.urls = answers, []

    def get(self, url, params=None, headers=None, timeout=None):
        self.urls.append(url)
        for base, data in self.answers.items():
            if url.startswith(base):
                if isinstance(data, Exception):
                    raise data
                return Resp(data)
        raise AssertionError(url)


@pytest.fixture
def env(monkeypatch):
    r = R()

    async def redis():
        return r

    monkeypatch.setattr(geo, "get_redis", redis)
    return r


# --- _city_label_from_nominatim ------------------------------------------------


def test_city_label_us_city_with_iso():
    data = {
        "address": {
            "city": "El Paso",
            "county": "El Paso County",
            "state": "Texas",
            "ISO3166-2-lvl4": "US-TX",
            "country": "United States",
            "country_code": "us",
        }
    }
    assert geo._city_label_from_nominatim(data) == "El Paso, TX"


def test_city_label_town_without_state():
    data = {
        "address": {
            "town": "San Tan Valley",
            "county": "Pinal County",
            "country": "United States",
            "country_code": "us",
        }
    }
    assert geo._city_label_from_nominatim(data) == "San Tan Valley"


def test_city_label_non_us_city_with_state():
    data = {
        "address": {
            "city": "Toronto",
            "state": "Ontario",
            "ISO3166-2-lvl4": "CA-ON",
            "country": "Canada",
            "country_code": "ca",
        }
    }
    assert geo._city_label_from_nominatim(data) == "Toronto, ON"


def test_city_label_non_us_city_with_country():
    data = {
        "address": {
            "city": "Paris",
            "state": "Ile-de-France",
            "country": "France",
            "country_code": "fr",
        }
    }
    # Non-US: uses state when available (ISO3166-2-lvl4 not present for FR)
    assert geo._city_label_from_nominatim(data) == "Paris, Ile-de-France"


def test_city_label_country_only_returns_none():
    data = {"address": {"country": "United States", "country_code": "us"}}
    assert geo._city_label_from_nominatim(data) is None


def test_city_label_empty_or_invalid_input_returns_none():
    assert geo._city_label_from_nominatim({}) is None
    assert geo._city_label_from_nominatim({"address": {}}) is None
    assert geo._city_label_from_nominatim({"address": None}) is None
    assert geo._city_label_from_nominatim(None) is None
    assert geo._city_label_from_nominatim("not a dict") is None


# --- _resolve_city_name --------------------------------------------------------


@pytest.mark.asyncio
async def test_resolve_city_name_local_nominatim_hit_skips_public(env, monkeypatch):
    client = Client({
        "address": {
            "city": "El Paso",
            "county": "El Paso County",
            "state": "Texas",
            "ISO3166-2-lvl4": "US-TX",
            "country": "United States",
            "country_code": "us",
        }
    })
    monkeypatch.setattr(geo, "NOMINATIM_URL", "http://nominatim:8080")
    monkeypatch.setattr(geo, "get_client_insecure", lambda: client)
    name = await geo._resolve_city_name(31.72, -106.31)
    assert name == "El Paso, TX"
    # Only the local base was called
    assert len(client.calls) == 1
    assert client.calls[0][0].startswith("http://nominatim:8080/reverse")


@pytest.mark.asyncio
async def test_resolve_city_name_local_country_only_falls_back_to_public(env, monkeypatch):
    monkeypatch.setattr(geo, "NOMINATIM_URL", "http://nominatim:8080")
    routed = Routed({
        "http://nominatim:8080": {"address": {"country": "United States", "country_code": "us"}},
        geo.NOMINATIM_PUBLIC_URL: {
            "address": {
                "city": "El Paso",
                "county": "El Paso County",
                "state": "Texas",
                "ISO3166-2-lvl4": "US-TX",
                "country": "United States",
                "country_code": "us",
            }
        },
    })
    monkeypatch.setattr(geo, "get_client_insecure", lambda: routed)
    name = await geo._resolve_city_name(31.72, -106.31)
    assert name == "El Paso, TX"
    # Both bases were tried
    assert len(routed.urls) == 2
    assert routed.urls[0].startswith("http://nominatim:8080/reverse")
    assert routed.urls[1].startswith(geo.NOMINATIM_PUBLIC_URL + "/reverse")


@pytest.mark.asyncio
async def test_resolve_city_name_redis_cache_hit_avoids_http(env, monkeypatch):
    # Pre-populate Redis cache
    env.kv["geo:city:31.72,-106.31"] = "Cached City, TX"
    monkeypatch.setattr(geo, "get_client_insecure", lambda: (_ for _ in ()).throw(AssertionError("no HTTP")))
    name = await geo._resolve_city_name(31.72, -106.31)
    assert name == "Cached City, TX"


@pytest.mark.asyncio
async def test_resolve_city_name_redis_miss_sentinel_caches_miss(env, monkeypatch):
    client = Client({"address": {"country": "United States", "country_code": "us"}})
    monkeypatch.setattr(geo, "get_client_insecure", lambda: client)
    monkeypatch.setattr(geo, "NOMINATIM_PUBLIC_URL", "")  # only one base, returns country-only
    name = await geo._resolve_city_name(31.72, -106.31)
    assert name is None
    # Miss sentinel stored
    assert env.kv.get("geo:city:31.72,-106.31") == "__miss__"


@pytest.mark.asyncio
async def test_resolve_city_name_both_failing_returns_none(env, monkeypatch):
    routed = Routed({
        "http://nominatim:8080": OSError("down"),
        geo.NOMINATIM_PUBLIC_URL: OSError("down"),
    })
    monkeypatch.setattr(geo, "NOMINATIM_URL", "http://nominatim:8080")
    monkeypatch.setattr(geo, "get_client_insecure", lambda: routed)
    name = await geo._resolve_city_name(31.72, -106.31)
    assert name is None


# --- GET /city-name route ------------------------------------------------------


@pytest.mark.asyncio
async def test_city_name_route_returns_name(env, monkeypatch):
    from fastapi.testclient import TestClient

    client = Client({
        "address": {
            "city": "El Paso",
            "state": "Texas",
            "ISO3166-2-lvl4": "US-TX",
            "country": "United States",
            "country_code": "us",
        }
    })
    monkeypatch.setattr(geo, "NOMINATIM_URL", "http://nominatim:8080")
    monkeypatch.setattr(geo, "get_client_insecure", lambda: client)
    monkeypatch.setattr(geo, "NOMINATIM_PUBLIC_URL", "")

    tc = TestClient(geo.app, headers={"X-Internal-Secret": INTERNAL_SECRET})
    resp = tc.get("/city-name?lat=31.72&lon=-106.31")
    assert resp.status_code == 200
    assert resp.json() == {"name": "El Paso, TX"}


@pytest.mark.asyncio
async def test_city_name_route_returns_none_when_no_locality(env, monkeypatch):
    from fastapi.testclient import TestClient

    client = Client({"address": {"country": "United States", "country_code": "us"}})
    monkeypatch.setattr(geo, "NOMINATIM_URL", "http://nominatim:8080")
    monkeypatch.setattr(geo, "get_client_insecure", lambda: client)
    monkeypatch.setattr(geo, "NOMINATIM_PUBLIC_URL", "")

    tc = TestClient(geo.app, headers={"X-Internal-Secret": INTERNAL_SECRET})
    resp = tc.get("/city-name?lat=31.72&lon=-106.31")
    assert resp.status_code == 200
    assert resp.json() == {"name": None}
