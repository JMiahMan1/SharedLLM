"""Where family members are never goes to an outside service.

Naming a position (reverse geocoding, city names, nearby businesses for a
trip) uses the household Nominatim only. The public Nominatim may only be
asked to search for text someone typed, and never with a position bias.
"""
import pytest

import services.geo.main as geo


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
    """Answers like a Nominatim that has nothing (as outside its regions)."""

    def __init__(self, answers=None):
        self.calls, self.answers = [], answers or {}

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        for key, data in self.answers.items():
            if key in url and (params or {}).get("lat", "x") == data.get("_for_lat", (params or {}).get("lat", "x")):
                return Resp(data)
        return Resp([] if url.endswith("/search") else {"error": "Unable to geocode"})

    def post(self, url, data=None, headers=None, timeout=None):  # Overpass used this
        self.calls.append((url, data))
        return Resp({})


@pytest.fixture
def client(monkeypatch):
    c = Client()
    monkeypatch.setattr(geo, "get_client_insecure", lambda: c)
    monkeypatch.setattr(geo, "NOMINATIM_URL", "http://nominatim:8080")
    return c


def _outside(calls):
    return [url for url, _ in calls if not url.startswith("http://nominatim:8080")]


@pytest.mark.asyncio
async def test_naming_a_position_never_asks_the_public_service(client):
    await geo._nominatim("reverse", {"lat": 44.0, "lon": -120.0})
    assert client.calls and _outside(client.calls) == []


@pytest.mark.asyncio
async def test_nearby_places_for_a_trip_stay_home(client):
    assert await geo._nearby_pois(44.0, -120.0) == []
    assert client.calls and _outside(client.calls) == []


@pytest.mark.asyncio
async def test_typed_text_may_go_public_but_without_the_position(client):
    await geo._nominatim("search", {"q": "12 Oak St, Portland", "viewbox": "-121,45,-119,43"}, allow_public=True)
    public = [(u, p) for u, p in client.calls if u.startswith(geo.NOMINATIM_PUBLIC_URL)]
    assert public and all("viewbox" not in p and "lat" not in p for _, p in public)


@pytest.mark.asyncio
async def test_search_stays_home_unless_the_caller_allows_public(client):
    await geo._nominatim("search", {"q": "Portland"})
    assert _outside(client.calls) == []


@pytest.mark.asyncio
async def test_nearby_places_keep_named_businesses_within_250_m(monkeypatch):
    lat, lon = 33.4255, -111.94
    answers = iter([
        {"lat": "33.42552", "lon": "-111.94003", "category": "amenity", "type": "bank", "namedetails": {"name": "Comerica Bank"}},
        {"lat": "33.4266", "lon": "-111.9400", "category": "amenity", "type": "bicycle_parking", "name": ""},
        {"lat": "33.4268", "lon": "-111.9399", "category": "amenity", "type": "restaurant", "namedetails": {"name": "Snakes & Lattes"}},
        {"lat": "33.4400", "lon": "-111.9400", "category": "tourism", "type": "hotel", "namedetails": {"name": "Too Far Inn"}},
        {"lat": "33.42552", "lon": "-111.94003", "category": "amenity", "type": "bank", "namedetails": {"name": "Comerica Bank"}},
    ])

    class C:
        def get(self, url, params=None, timeout=None, headers=None):
            return Resp(next(answers, {"error": "none"}))

    monkeypatch.setattr(geo, "get_client_insecure", lambda: C())
    monkeypatch.setattr(geo, "NOMINATIM_URL", "http://nominatim:8080")
    got = await geo._nearby_pois(lat, lon)
    assert [p["name"] for p in got] == ["Comerica Bank", "Snakes & Lattes"]
    assert got[0]["distance_m"] < got[1]["distance_m"] <= 250
