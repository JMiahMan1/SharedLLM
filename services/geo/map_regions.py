"""Which map regions trips need that the road network (OSRM) does not have.

OSRM serves the regions listed in osrm/regions.txt. A trip that starts or ends
outside them cannot be snapped to roads. Rather than keep a second copy of
that list here, OSRM is asked directly: its /nearest road for a point outside
the map is kilometres away. The region to add is then the smallest Geofabrik
extract containing the point, found in Geofabrik's public index (region
outlines with their download URLs). Needed regions are kept in Redis
(``osrm:regions:needed``) for the map to be extended with. Each entry keeps
the point it was noted for, so ``needed`` can prune entries that outlived
their reason: the control plane commits everything ``needed`` returns, and
a stale entry would be committed again every hour.
"""
from __future__ import annotations

import json
import logging
import time

import aiohttp

log = logging.getLogger("geo.map_regions")

GEOFABRIK_INDEX_URL = "https://download.geofabrik.de/index-v1.json"
INDEX_KEY = "geo:geofabrik_index"
INDEX_TTL_S = 7 * 86400
NEEDED_KEY = "osrm:regions:needed"
#: A road further than this from a point means the point is off the map.
OFF_MAP_M = 2000.0


async def off_map(lat: float, lon: float, osrm_url: str | None) -> bool | None:
    """True when OSRM's map does not cover the point; None when it cannot say."""
    base = (osrm_url or "").rstrip("/")
    if not base:
        return None
    try:
        async with aiohttp.ClientSession() as s, s.get(
            f"{base}/nearest/v1/driving/{lon:.6f},{lat:.6f}", params={"number": "1"},
            timeout=aiohttp.ClientTimeout(total=5),
        ) as resp:
            data = await resp.json(content_type=None)
    except Exception as e:
        log.info("[map_regions] OSRM unavailable: %s", e)
        return None
    if data.get("code") != "Ok" or not data.get("waypoints"):
        return True
    return float(data["waypoints"][0].get("distance") or 0.0) > OFF_MAP_M


def _in_ring(lat: float, lon: float, ring: list) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi:
            inside = not inside
        j = i
    return inside


def _contains(geometry: dict, lat: float, lon: float) -> bool:
    polys = geometry.get("coordinates") or []
    if geometry.get("type") == "Polygon":
        polys = [polys]
    return any(poly and _in_ring(lat, lon, poly[0]) and not any(_in_ring(lat, lon, hole) for hole in poly[1:]) for poly in polys)


def _area(geometry: dict) -> float:
    """Bounding-box area in square degrees: enough to rank outlines by size."""
    polys = geometry.get("coordinates") or []
    if geometry.get("type") == "Polygon":
        polys = [polys]
    pts = [pt for poly in polys if poly for pt in poly[0]]
    if not pts:
        return float("inf")
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (max(xs) - min(xs)) * (max(ys) - min(ys))


def region_for(index: dict, lat: float, lon: float) -> dict | None:
    """The smallest downloadable region containing the point:
    {"id", "name", "url"} or None.

    Ranked by outline size, not by the index's parent links: Geofabrik's
    groupings overlap (US West has no subregions of its own, while the
    states in it belong to US), so "has no subregions" alone picked US West,
    a build too large for the server, over the one state a trip was in.
    """
    features = index.get("features") or []
    parents = {f.get("properties", {}).get("parent") for f in features}
    best, best_area = None, float("inf")
    for f in features:
        props = f.get("properties") or {}
        url = (props.get("urls") or {}).get("pbf")
        if not url or props.get("id") in parents or not f.get("geometry"):
            continue  # not downloadable, or has subregions (prefer the smallest)
        if _contains(f["geometry"], lat, lon):
            area = _area(f["geometry"])
            if area < best_area:
                best = {"id": props.get("id"), "name": props.get("name"), "url": url}
                best_area = area
    return best


async def _index(r) -> dict | None:
    cached = await r.get(INDEX_KEY) if r else None
    if cached:
        try:
            return json.loads(cached)
        except ValueError:
            pass
    try:
        async with aiohttp.ClientSession() as s, s.get(
            GEOFABRIK_INDEX_URL, timeout=aiohttp.ClientTimeout(total=60)) as resp:
            index = await resp.json(content_type=None)
    except Exception as e:
        log.warning("[map_regions] Geofabrik index unavailable: %s", e)
        return None
    if r:
        await r.set(INDEX_KEY, json.dumps(index), ex=INDEX_TTL_S)
    return index


async def note_if_off_map(r, lat: float, lon: float, osrm_url: str | None) -> dict | None:
    """Record the region for a point the map does not cover; returns it."""
    if not await off_map(lat, lon, osrm_url):
        return None
    index = await _index(r)
    region = region_for(index or {}, lat, lon)
    if not region:
        return None
    if r and await r.hget(NEEDED_KEY, region["url"]) is None:
        await r.hset(NEEDED_KEY, region["url"], json.dumps(
            {**region, "first_seen": time.time(), "lat": lat, "lon": lon}))
        log.info("[map_regions] Trips need map region %s (%s)", region["name"], region["url"])
    return region


async def needed(r, osrm_url: str | None = None, index: dict | None = None) -> list[dict]:
    """Regions trips have needed that the map lacks, oldest first.

    Also prunes the hash in place: the control plane commits everything
    this returns, so a stale entry here means a stale commit there.
    """
    raw = await r.hgetall(NEEDED_KEY) if r else {}
    out = []
    for url, value in raw.items():
        try:
            entry = json.loads(value)
        except ValueError:
            continue
        lat, lon = entry.get("lat"), entry.get("lon")
        if lat is None or lon is None:
            # Stored before entries kept their point: it can never be
            # rechecked, so it would be committed for ever. Drop it.
            await r.hdel(NEEDED_KEY, url)
            continue
        if not index:
            # Nothing to recheck the point against, keep it as is.
            out.append(entry)
            continue
        covered = await off_map(lat, lon, osrm_url)
        if covered is None:
            # OSRM could not say whether the map covers the point now:
            # keep the entry for the next round.
            out.append(entry)
            continue
        if not covered:
            # The map covers the point now: the region is not needed.
            await r.hdel(NEEDED_KEY, url)
            continue
        region = region_for(index, lat, lon)
        if region and region["url"] != url:
            # The index or the smallest-region rule changed: follow it,
            # keeping first_seen so the oldest entry still sorts first.
            await r.hdel(NEEDED_KEY, url)
            if await r.hget(NEEDED_KEY, region["url"]) is None:
                stored = {**region, "first_seen": entry.get("first_seen", time.time()),
                          "lat": lat, "lon": lon}
                await r.hset(NEEDED_KEY, region["url"], json.dumps(stored))
                out.append(stored)
            continue
        out.append(entry)
    return sorted(out, key=lambda x: x.get("first_seen", 0))
