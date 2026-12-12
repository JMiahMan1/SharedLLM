"""The maps' search box: only the household's Nominatim, and results the UI can draw."""

import pytest

from services.geo import place_search as ps

PHOENIX = {
    "lat": "33.4484", "lon": "-112.0741", "class": "boundary", "type": "administrative",
    "display_name": "Phoenix, Maricopa County, Arizona, United States",
    "namedetails": {"name": "Phoenix"},
    "address": {"city": "Phoenix", "state": "Arizona", "ISO3166-2-lvl4": "US-AZ"},
    "boundingbox": ["33.29", "33.92", "-112.32", "-111.92"],
}
CAFE = {
    "lat": "33.4255", "lon": "-111.9400", "class": "amenity", "type": "cafe",
    "namedetails": {"name": "Starbucks"},
    "address": {"house_number": "680", "road": "South Mill Avenue", "city": "Tempe", "ISO3166-2-lvl4": "US-AZ"},
}
HOUSE = {
    "lat": "33.4480", "lon": "-112.0730", "class": "place", "type": "house",
    "address": {"house_number": "1", "road": "East Washington Street", "city": "Phoenix", "ISO3166-2-lvl4": "US-AZ"},
}


def test_a_city_with_its_outline():
    r = ps.result_from(PHOENIX)
    assert r["name"] == "Phoenix" and r["kind"] == "area"
    assert r["bbox"] == [-112.32, 33.29, -111.92, 33.92]


def test_a_business_with_a_short_address():
    r = ps.result_from(CAFE)
    assert r == {"name": "Starbucks", "address": "680 South Mill Avenue, Tempe, AZ",
                 "lat": 33.4255, "lon": -111.94, "kind": "place", "bbox": None}


def test_a_plain_address_reads_street_then_town():
    r = ps.result_from(HOUSE)
    assert r["name"] == "1 East Washington Street" and r["address"] == "Phoenix, AZ"


def test_duplicates_and_unusable_matches_are_dropped():
    assert len(ps.results_from([CAFE, dict(CAFE), {"lat": "x"}, "junk"])) == 1


def test_nearby_bias_and_coarse_cache_key():
    params = ps.params_for("starbucks", (33.42, -111.94), 5)
    assert params["viewbox"] and "bounded" not in params and params["limit"] == "5"
    assert ps.cache_key("Starbucks", (33.4255, -111.9401)) == "geo:search:33.4,-111.9:starbucks"


class R:
    def __init__(self):
        self.kv = {}

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, ex=None):
        self.kv[k] = v


class Resp:
    def __init__(self, data, status=200):
        self.data, self.status = data, status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self, content_type=None):
        return self.data


class Session:
    def __init__(self, data=None, status=200, boom=False):
        self.data, self.status, self.boom, self.urls = data, status, boom, []

    def get(self, url, params=None, timeout=None):
        self.urls.append(url)
        if self.boom:
            raise OSError("down")
        return Resp(self.data, self.status)


@pytest.mark.asyncio
async def test_asks_only_the_household_nominatim_and_caches():
    s, r = Session([CAFE]), R()
    got = await ps.search("Starbucks Tempe", (33.4, -111.9), "http://nominatim:8080", s, r)
    assert got["available"] and got["results"][0]["name"] == "Starbucks"
    assert s.urls == ["http://nominatim:8080/search"]
    again = await ps.search("starbucks  tempe", (33.41, -111.91), "http://nominatim:8080", s, r)
    assert again == got and len(s.urls) == 1


@pytest.mark.asyncio
async def test_no_household_nominatim_means_unavailable_not_the_public_one():
    s = Session([CAFE])
    got = await ps.search("Starbucks", None, "", s, R())
    assert got == {"results": [], "available": False} and s.urls == []


@pytest.mark.asyncio
async def test_down_or_failing_is_unavailable_and_not_cached():
    r = R()
    assert (await ps.search("Phoenix", None, "http://n", Session(boom=True), r))["available"] is False
    assert (await ps.search("Phoenix", None, "http://n", Session([], status=500), r))["available"] is False
    assert r.kv == {}


@pytest.mark.asyncio
async def test_short_queries_are_not_sent():
    s = Session([CAFE])
    assert await ps.search(" ab ", None, "http://n", s, R()) == {"results": [], "available": True}
    assert s.urls == []


def test_endpoint_needs_the_internal_secret():
    from fastapi.testclient import TestClient

    import services.geo.main as geo
    client = TestClient(geo.app)
    assert client.get("/search", params={"q": "Phoenix"}).status_code == 403
