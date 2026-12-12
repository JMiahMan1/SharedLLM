"""The "on the way" heading: is a person travelling toward one of the family's places?

A member card says "Heading home, about 12 min" when a person is on the way
to one of the family's places: within the last ten minutes they moved, and
their route to that place (by road, from the fixes) has dropped by at least
two minutes or their straight-line distance by at least 25 percent over
that window. "Home" is the first place in the order; the other saved places
and zones follow, in the order the viewer's places give.

Pure functions only; ``main.py`` reads Redis, resolves the places and asks
the road network, and checks consent.
"""
from __future__ import annotations

import itertools
import math
import time
from typing import Any

#: A person's fixes in the last this many seconds form the window the
#: heading is decided over.
FIX_WINDOW_S = 600.0
#: Fewer fixes than this, and there is no "over the window" comparison.
MIN_FIXES = 2
#: A fix this fast (m/s) is movement; the same threshold compute_eta uses.
MOVING_SPEED_MPS = 2.0
#: The road ETA to the heading place must drop by this much, or the
#: straight-line distance must drop by this fraction, over the window.
ETA_DROP_S = 120.0
DIST_DROP_PCT = 0.25
#: Without a fast fix, the person must have covered at least this much
#: ground (metres, first fix to last): GPS jitter while parked moves a few
#: tens of metres and must not read as travelling.
MIN_MOVE_M = 200.0


def distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points, in metres."""
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    a = math.sin((p2 - p1) / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


def path_distance(fixes: list[dict[str, Any]]) -> float:
    """How far the fixes carried the person, on the great-circle path."""
    total = 0.0
    for a, b in itertools.pairwise(fixes):
        total += distance(a["lat"], a["lon"], b["lat"], b["lon"])
    return total


def is_moving(fixes: list[dict[str, Any]]) -> bool:
    """Whether the person moved in the window: a fast fix, or real ground
    covered from the first fix to the last (not GPS jitter)."""
    if any(float(f.get("spd") or 0) >= MOVING_SPEED_MPS for f in fixes):
        return True
    a, b = fixes[0], fixes[-1]
    return distance(a["lat"], a["lon"], b["lat"], b["lon"]) >= MIN_MOVE_M


def distance_to_place(fix: dict[str, Any], place: dict[str, Any]) -> float:
    """Straight-line distance from a fix to a place, in metres."""
    return distance(fix["lat"], fix["lon"], float(place["latitude"]), float(place["longitude"]))


def _is_home(place: dict[str, Any]) -> bool:
    name = str(place.get("name") or "").strip().lower()
    entity = str(place.get("entity_id") or "").strip().lower()
    return name == "home" or entity.endswith(".home")


def order_places(places: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Home first, then the others in the given order."""
    home = [p for p in places if _is_home(p)]
    rest = [p for p in places if not _is_home(p)]
    return home + rest


def heading_decision(
    fixes: list[dict[str, Any]],
    places: list[dict[str, Any]],
    etas: list[dict[str, Any] | None],
    now: float | None = None,
) -> dict[str, Any]:
    """The decision, as the endpoint answers it.

    ``fixes`` are the person's fixes in the window, oldest first;
    ``places`` and ``etas`` are parallel (home first, then the others).
    ``etas[i]`` is None or {"start": route or None, "end": route or None},
    where a route is {"duration_s", "distance_m"} from the road network.

    A place is the heading when the person moved in the window and the road
    ETA to it, or its straight-line distance, dropped by the thresholds
    over the window. The first such place in the order wins.
    """
    if len(fixes) < MIN_FIXES or not is_moving(fixes):
        return {"heading_to": None}
    start, end = fixes[0], fixes[-1]
    for place, eta in zip(places, etas, strict=True):
        if not eta:
            continue
        start_route, end_route = eta["start"], eta["end"]
        if start_route is None or end_route is None:
            continue
        start_d = distance_to_place(start, place)
        if start_d <= 0.0:
            continue
        end_d = distance_to_place(end, place)
        # Already there: arriving is the presence code's job, not "on the way".
        if end_d <= float(place.get("radius") or 100.0):
            continue
        eta_dropped = (start_route["duration_s"] - end_route["duration_s"]) >= ETA_DROP_S
        dist_dropped = (start_d - end_d) >= DIST_DROP_PCT * start_d
        if not (eta_dropped or dist_dropped):
            continue
        eta_s = round(end_route["duration_s"])
        eta_at = round((now if now is not None else time.time()) + end_route["duration_s"])
        return {
            "heading_to": {"name": str(place["name"]), "id": str(place["id"])},
            "eta_s": eta_s,
            "eta_at": eta_at,
        }
    return {"heading_to": None}
