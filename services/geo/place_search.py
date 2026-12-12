"""Search for addresses, businesses and places, for the search box on Wander's maps.

Only the household's own Nominatim is asked, never the public one that
``main._nominatim`` falls back to: a search box sends what someone types,
often as they type it, and nominatim.openstreetmap.org's usage policy forbids
search-as-you-type (and the family's searches would leave the house). Outside
the regions in osrm/regions.txt this finds nothing rather than guessing.

Nominatim matches whole words ("Phoenix", not "Phoen"); the UI matches the
family's own places by prefix on the device and asks here after a pause.
"""
from __future__ import annotations

import json
import logging

import aiohttp

log = logging.getLogger("geo.place_search")

MIN_QUERY = 3
MAX_QUERY = 120
MAX_RESULTS = 8
#: Half-width of the box results are preferred in (not limited to), in degrees:
#: about 80 km, so "Starbucks" means the ones nearby.
BIAS_DEG = 0.75
CACHE_TTL_S = 86400
CACHE_PREFIX = "geo:search:"

#: Nominatim classes that name the kind of result, for the result's icon.
_KINDS = {
    "amenity": "place", "shop": "shop", "tourism": "place", "leisure": "park",
    "building": "address", "place": "area", "boundary": "area", "highway": "street",
    "railway": "transit", "aeroway": "transit", "natural": "nature", "office": "place",
    "healthcare": "place", "historic": "place", "landuse": "area",
}


def clean_query(text: str | None) -> str:
    return " ".join((text or "").split())[:MAX_QUERY]


def cache_key(query: str, near: tuple[float, float] | None) -> str:
    # Rounded to about 10 km: nearby searches share a cache entry, and the
    # key says nothing more precise about where the searcher is.
    where = f"{near[0]:.1f},{near[1]:.1f}" if near else "-"
    return f"{CACHE_PREFIX}{where}:{query.lower()}"


def params_for(query: str, near: tuple[float, float] | None, limit: int) -> dict:
    params = {
        "q": query, "format": "json", "limit": str(limit),
        "addressdetails": "1", "namedetails": "1", "dedupe": "1",
    }
    if near:
        lat, lon = near
        params["viewbox"] = f"{lon - BIAS_DEG},{lat + BIAS_DEG},{lon + BIAS_DEG},{lat - BIAS_DEG}"
    return params


def _short_address(addr: dict) -> str:
    """"12 Oak St, Tempe, AZ" from Nominatim's address parts."""
    parts: list[str] = []
    road = addr.get("road") or addr.get("pedestrian") or addr.get("footway")
    if road:
        house = addr.get("house_number")
        parts.append(f"{house} {road}" if house else road)
    town = addr.get("city") or addr.get("town") or addr.get("village") or addr.get("hamlet") or addr.get("suburb")
    if town:
        parts.append(town)
    state = addr.get("ISO3166-2-lvl4", "")
    state = state.split("-", 1)[1] if "-" in state else addr.get("state")
    if state:
        parts.append(state)
    return ", ".join(p for p in parts if p)


def result_from(raw: dict) -> dict | None:
    """One Nominatim match as {name, address, lat, lon, kind, bbox}; None if unusable."""
    try:
        lat, lon = float(raw["lat"]), float(raw["lon"])
    except (KeyError, TypeError, ValueError):
        return None
    addr = raw.get("address") or {}
    names = raw.get("namedetails") or {}
    address = _short_address(addr)
    name = names.get("name") or raw.get("name") or ""
    if not name:
        # A plain address: the street line is the name, the town the detail.
        name = address.split(", ", 1)[0] if address else (raw.get("display_name") or "").split(",")[0]
        address = address.split(", ", 1)[1] if ", " in address else address
    bbox = None
    box = raw.get("boundingbox")
    if isinstance(box, list) and len(box) == 4:
        try:
            south, north, west, east = (float(v) for v in box)
            bbox = [west, south, east, north]
        except (TypeError, ValueError):
            bbox = None
    return {
        "name": name.strip(),
        "address": address if address != name else "",
        "lat": lat,
        "lon": lon,
        "kind": _KINDS.get(raw.get("class", ""), "place"),
        "bbox": bbox,
    }


def results_from(data) -> list[dict]:
    out, seen = [], set()
    for raw in data if isinstance(data, list) else []:
        res = result_from(raw) if isinstance(raw, dict) else None
        if not res or not res["name"]:
            continue
        key = (res["name"].lower(), round(res["lat"], 3), round(res["lon"], 3))
        if key in seen:
            continue
        seen.add(key)
        out.append(res)
    return out


async def search(query: str, near: tuple[float, float] | None, nominatim_url: str | None,
                 session: aiohttp.ClientSession, r=None, limit: int = MAX_RESULTS) -> dict:
    """{"results": [...], "available": bool}. ``available`` is False when there
    is no self-hosted Nominatim or it did not answer, so the UI can say search
    is down instead of "nothing found"."""
    query = clean_query(query)
    if len(query) < MIN_QUERY:
        return {"results": [], "available": True}
    base = (nominatim_url or "").rstrip("/")
    if not base:
        return {"results": [], "available": False}
    limit = max(1, min(int(limit), MAX_RESULTS))
    key = cache_key(query, near)
    if r is not None:
        cached = await r.get(key)
        if cached:
            try:
                return {"results": json.loads(cached)[:limit], "available": True}
            except ValueError:
                pass
    try:
        async with session.get(f"{base}/search", params=params_for(query, near, limit),
                               timeout=aiohttp.ClientTimeout(total=6)) as resp:
            if resp.status != 200:
                log.warning("[place_search] Nominatim answered %s", resp.status)
                return {"results": [], "available": False}
            data = await resp.json(content_type=None)
    except Exception as e:  # noqa: BLE001 - search down is reported, not raised
        log.warning("[place_search] Nominatim unavailable: %s", e)
        return {"results": [], "available": False}
    results = results_from(data)
    if r is not None:
        await r.set(key, json.dumps(results), ex=CACHE_TTL_S)
    return {"results": results, "available": True}
