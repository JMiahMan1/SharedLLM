"""Nearby real places (restaurants, parks, gas stations, stores) for Wander.

Wander needs real places near a point: restaurants, parks, gas stations and
stores. The household's own Nominatim database (PostgreSQL + PostGIS, table
placex) holds every OpenStreetMap place in our regions. Positions are
private: this module reads only that local database and never calls any
outside service.
"""
from __future__ import annotations

import logging
import math
import os

log = logging.getLogger("geo.nearby_places")

#: OpenStreetMap (class, type) pairs per kind of place the family asks for.
KINDS: dict[str, tuple[tuple[str, str], ...]] = {
    "food": (("amenity", "restaurant"), ("amenity", "fast_food"), ("amenity", "cafe"),
             ("amenity", "ice_cream"), ("amenity", "food_court")),
    "park": (("leisure", "park"), ("leisure", "playground"), ("leisure", "dog_park"), ("leisure", "garden")),
    "fuel": (("amenity", "fuel"),),
    "shop": (("shop", "supermarket"), ("shop", "convenience"), ("shop", "department_store"), ("shop", "mall"),
             ("shop", "hardware"), ("shop", "general"), ("shop", "variety_store"), ("shop", "wholesale")),
}

#: Bounds that keep a search useful but fast: the envelope filter has to fit
#: the GIST index and the radius filter, and 60 slots fill any map view.
MIN_RADIUS_M = 200
MAX_RADIUS_M = 25000
MIN_LIMIT = 1
MAX_LIMIT = 60

#: OSM often has one place twice, a node plus its building outline, so same
#: names closer than this are the same place.
DEDUPE_RADIUS_M = 30

#: Ask for twice the limit per kind because dedupe may drop some.
FETCH_MULTIPLIER = 2

# The asyncpg pool, created on first use and kept for later calls. asyncpg is
# imported inside _pool so this module imports without it installed.
_POOL = None

# Log why nearby places are unavailable once, not on every request.
_warned_unavailable = False


def parse_kinds(raw: str | list[str]) -> list[str]:
    """Parse a comma string or list into known kinds, asked order, deduped."""
    parts = raw.split(",") if isinstance(raw, str) else list(raw)
    kinds: list[str] = []
    for part in parts:
        kind = part.strip().lower()
        if not kind:
            continue  # a trailing or doubled comma is not a kind
        if kind not in KINDS:
            raise ValueError(f"unknown place kind: {kind!r}")
        if kind not in kinds:
            kinds.append(kind)
    if not kinds:
        raise ValueError("no place kinds requested")
    return kinds


def clamp(radius_m: float, limit: int) -> tuple[int, int]:
    """Clamp the radius to 200..25000 m and the limit to 1..60 results."""
    radius = max(MIN_RADIUS_M, min(MAX_RADIUS_M, int(radius_m)))
    count = max(MIN_LIMIT, min(MAX_LIMIT, int(limit)))
    return radius, count


def build_query(kinds: list[str]) -> str:
    """The SQL for all the asked kinds in one scan: $1 lat, $2 lon, $3 west,
    $4 south, $5 east, $6 north, $7 radius_m, $8 per-kind limit. The (class,
    type) pairs come only from KINDS, never from caller text.
    """
    for kind in kinds:
        if kind not in KINDS:
            raise ValueError(f"unknown place kind: {kind!r}")
    whens = []
    for kind in kinds:
        kind_pairs = ", ".join(f"('{osm_class}','{osm_type}')" for osm_class, osm_type in KINDS[kind])
        whens.append(f"WHEN (class, type) IN ({kind_pairs}) THEN '{kind}'")
    case = " ".join(whens)
    class_list = ", ".join(
        f"'{osm_class}'" for osm_class in dict.fromkeys(osm_class for kind in kinds for osm_class, _ in KINDS[kind])
    )
    pairs = ", ".join(f"('{osm_class}','{osm_type}')" for kind in kinds for osm_class, osm_type in KINDS[kind])
    # The envelope filter runs on plain geometry so Postgres uses the GIST
    # index; without it the radius filter alone read the whole region and the
    # query took 10 s. The plain class IN (...) line is on purpose: it lets
    # Postgres drop most rows before the pair check.
    return f"""
SELECT * FROM (
  SELECT osm_type, osm_id, class, type, name->'name' AS name,
         extratags->'brand' AS brand, extratags->'cuisine' AS cuisine,
         extratags->'opening_hours' AS opening_hours,
         COALESCE(housenumber, address->'housenumber') AS housenumber, address->'street' AS street,
         ST_Y(centroid) AS lat, ST_X(centroid) AS lon,
         ST_Distance(centroid::geography, ST_SetSRID(ST_MakePoint($2, $1), 4326)::geography) AS distance_m,
         CASE {case} END AS kind,
         row_number() OVER (PARTITION BY CASE {case} END ORDER BY
           ST_Distance(centroid::geography, ST_SetSRID(ST_MakePoint($2, $1), 4326)::geography)) AS kind_rank
  FROM placex
  WHERE geometry && ST_MakeEnvelope($3, $4, $5, $6, 4326)
    AND name ? 'name'
    AND class IN ({class_list})
    AND (class, type) IN ({pairs})
    AND ST_DWithin(centroid::geography, ST_SetSRID(ST_MakePoint($2, $1), 4326)::geography, $7)
) ranked
WHERE kind_rank <= $8
ORDER BY kind, distance_m
"""


def envelope(lat: float, lon: float, radius_m: float) -> tuple[float, float, float, float]:
    """Bounding box in degrees around the point: west, south, east, north.

    A degree of latitude is about 111320 m; longitude shrinks with the
    cosine of the latitude, floored so a pole cannot divide by zero.
    """
    dlat = radius_m / 111320
    dlon = radius_m / (111320 * max(math.cos(math.radians(lat)), 0.01))
    return lon - dlon, lat - dlat, lon + dlon, lat + dlat


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres between two lat/lon points."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    half_dlat = (p2 - p1) / 2
    half_dlon = math.radians(lon2 - lon1) / 2
    a = math.sin(half_dlat) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(half_dlon) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(a))


def dedupe(places: list[dict]) -> list[dict]:
    """Drop a place matching an earlier kept place by name within 30 m."""
    kept: list[dict] = []
    for place in places:
        duplicate = any(
            place["name"].casefold() == other["name"].casefold()
            and haversine_m(place["lat"], place["lon"], other["lat"], other["lon"]) <= DEDUPE_RADIUS_M
            for other in kept
        )
        if not duplicate:
            kept.append(place)
    return kept


def spread(per_kind: dict[str, list[dict]], limit: int) -> list[dict]:
    """Round-robin across the kinds in the asked order until limit is met.

    Each kind's list is already nearest first, so one place per kind per
    round keeps a single kind from taking every slot.
    """
    chosen: list[dict] = []
    positions = {kind: 0 for kind in per_kind}
    while len(chosen) < limit:
        took_any = False
        for kind, places in per_kind.items():
            if len(chosen) >= limit:
                break
            index = positions[kind]
            if index < len(places):
                chosen.append(places[index])
                positions[kind] = index + 1
                took_any = True
        if not took_any:
            break
    return chosen


def _place(row, kind: str) -> dict:
    """Map one placex row (a mapping) to the shape Wander's UI expects."""
    place = {
        "id": f"{row['osm_type']}{row['osm_id']}",
        "name": row["name"],
        "kind": kind,
        "type": row["type"],
        "lat": row["lat"],
        "lon": row["lon"],
        "distance_m": round(row["distance_m"]),
    }
    for key in ("brand", "cuisine", "opening_hours"):
        if row[key]:
            place[key] = row[key]
    street = row["street"]
    if street:
        housenumber = row["housenumber"]
        place["address"] = f"{housenumber} {street}".strip() if housenumber else street
    return place


async def query_kinds(conn, kinds: list[str], lat: float, lon: float, radius_m: int, per_kind: int) -> dict[str, list[dict]]:
    """Ask the database for all the asked kinds in one query.

    Returns each asked kind's places nearest first, already passed through
    _place; $7 goes to Postgres as a float because the radius filter is
    metres, not degrees.
    """
    west, south, east, north = envelope(lat, lon, radius_m)
    rows = await conn.fetch(build_query(kinds), lat, lon, west, south, east, north, float(radius_m), per_kind)
    places: dict[str, list[dict]] = {kind: [] for kind in kinds}
    for row in rows:  # the SQL orders by kind then distance, so appending keeps each kind nearest first
        places[row["kind"]].append(_place(row, row["kind"]))
    return places


def _warn_unavailable(reason: str) -> None:
    """Log the reason nearby places are off, once, not per request."""
    global _warned_unavailable
    if _warned_unavailable:
        return
    log.warning("Nearby places unavailable (%s); returning no places", reason)
    _warned_unavailable = True


async def _pool():
    """Create the asyncpg pool on first use and keep it for later calls."""
    global _POOL
    if _POOL is None:
        import asyncpg

        dsn = os.environ["PLACES_DB_DSN"].strip()
        _POOL = await asyncpg.create_pool(dsn, min_size=0, max_size=2, command_timeout=5)
    return _POOL


async def close() -> None:
    """Close the database pool (service shutdown)."""
    global _POOL
    if _POOL is not None:
        await _POOL.close()
        _POOL = None


async def nearby(lat: float, lon: float, radius_m: float, kinds: str | list[str], limit: int) -> dict:
    """Real places near the point, spread across the asked kinds.

    A bad kind is the caller's mistake and raises; database trouble never
    does - it just reports the places as unavailable.
    """
    asked = parse_kinds(kinds)
    radius, count = clamp(radius_m, limit)
    dsn = os.environ.get("PLACES_DB_DSN", "").strip()
    if not dsn:
        _warn_unavailable("PLACES_DB_DSN is not set")
        return {"available": False, "places": []}
    try:
        pool = await _pool()
        async with pool.acquire() as conn:
            fetched = await query_kinds(conn, asked, lat, lon, radius, count * FETCH_MULTIPLIER)
            per_kind = {kind: dedupe(places) for kind, places in fetched.items()}
    except Exception as exc:  # any pool or query failure: report, never raise
        _warn_unavailable(f"{type(exc).__name__}: {exc}")
        return {"available": False, "places": []}
    return {"available": True, "places": spread(per_kind, count)}
