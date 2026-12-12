"""Routes drawn in the app: the road (or path) between two points, with turns.

OSRM's ``/route`` already knows the line and every manoeuvre; the ETAs only
ever asked it for the time and distance. This asks for the full route,
up to two alternatives, and the steps, and writes each step as a sentence
("Turn left onto Mill Avenue") so the app needs no routing knowledge.

Like everything in geo, it uses the household's own OSRM, so a route (often
from where a family member is) never goes to an outside service. A point
outside the regions OSRM has (osrm/regions.txt) snaps to a road far away; that
is reported as ``outside_map`` rather than drawn as a wrong route.
"""
from __future__ import annotations

import logging

import aiohttp

log = logging.getLogger("geo.directions")

#: A start or end further than this from any road is off the map.
OFF_MAP_M = 2000.0
MAX_ALTERNATIVES = 2

_ORDINALS = {1: "1st", 2: "2nd", 3: "3rd"}
_COMPASS = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"]


def _ordinal(n: int) -> str:
    return _ORDINALS.get(n, f"{n}th")


def _heading(bearing: float | int | None) -> str:
    if bearing is None:
        return ""
    return _COMPASS[int(((float(bearing) % 360) + 22.5) // 45) % 8]


def _road(step: dict) -> str:
    """"Mill Avenue", "I 10", or "Main Street (US 60)"."""
    name = (step.get("name") or "").strip()
    ref = (step.get("ref") or "").strip().split(";")[0]
    if name and ref and ref not in name:
        return f"{name} ({ref})"
    return name or ref


def instruction(step: dict, is_last: bool = False) -> str | None:
    """One OSRM step as a sentence, or None for a step worth no line of its own
    (leaving a roundabout, a lane notice)."""
    m = step.get("maneuver") or {}
    kind = m.get("type") or ""
    mod = (m.get("modifier") or "").replace("_", " ")
    road = _road(step)
    onto = f" onto {road}" if road else ""
    if kind == "depart":
        way = _heading(m.get("bearing_after"))
        start = f"Head {way}" if way else "Start"
        return f"{start} on {road}" if road else start
    if kind == "arrive":
        side = f", on the {mod}" if mod in ("left", "right") else ""
        return f"Arrive at your destination{side}" if is_last else f"Arrive at the stop{side}"
    if kind in ("exit roundabout", "exit rotary", "notification", "use lane"):
        return None
    if kind in ("roundabout", "rotary", "roundabout turn"):
        exit_n = m.get("exit")
        if exit_n:
            return f"At the roundabout, take the {_ordinal(int(exit_n))} exit{onto}"
        return f"Go through the roundabout{onto}"
    if mod == "uturn":
        return f"Make a U-turn{onto}"
    if kind == "new name":
        return f"Continue{onto}" if road else None
    if kind == "continue":
        if mod in ("straight", ""):
            return f"Continue straight{onto}"
        return f"Bear {mod.replace('slight ', '')}{onto}" if mod.startswith("slight") else f"Turn {mod}{onto}"
    if kind == "merge":
        return f"Merge{(' ' + mod.replace('slight ', '')) if mod and mod != 'straight' else ''}{onto}"
    if kind == "on ramp":
        side = f" on the {mod.replace('slight ', '').replace('sharp ', '')}" if mod not in ("", "straight") else ""
        toward = (step.get("destinations") or "").split(",")[0].strip()
        return f"Take the ramp{side}{onto if road else (' toward ' + toward if toward else '')}"
    if kind == "off ramp":
        exits = (step.get("exits") or "").split(";")[0]
        toward = (step.get("destinations") or "").split(",")[0].strip()
        what = f"exit {exits}" if exits else "the exit"
        return f"Take {what}{' toward ' + toward if toward else onto}"
    if kind == "fork":
        side = "left" if "left" in mod else "right" if "right" in mod else "straight"
        return f"Keep {side} at the fork{onto}"
    if kind == "end of road":
        return f"Turn {mod.replace('slight ', '').replace('sharp ', '') or 'right'} at the end of the road{onto}"
    # "turn" and anything newer OSRM adds.
    if mod in ("straight", ""):
        return f"Continue straight{onto}"
    if mod.startswith("slight "):
        return f"Bear {mod[len('slight '):]}{onto}"
    return f"Turn {mod}{onto}"


def route_from(raw: dict) -> dict:
    """One OSRM route as {duration_s, distance_m, summary, geometry, steps}."""
    steps: list[dict] = []
    legs = raw.get("legs") or []
    all_steps = [s for leg in legs for s in (leg.get("steps") or [])]
    for i, s in enumerate(all_steps):
        text = instruction(s, is_last=i == len(all_steps) - 1)
        loc = (s.get("maneuver") or {}).get("location")
        if text is None:
            # Its distance belongs to the step before it.
            if steps:
                steps[-1]["distance_m"] += float(s.get("distance") or 0.0)
                steps[-1]["duration_s"] += float(s.get("duration") or 0.0)
            continue
        steps.append({
            "text": text,
            "distance_m": float(s.get("distance") or 0.0),
            "duration_s": float(s.get("duration") or 0.0),
            "type": (s.get("maneuver") or {}).get("type") or "",
            "modifier": (s.get("maneuver") or {}).get("modifier") or "",
            "location": loc if isinstance(loc, list) and len(loc) == 2 else None,
        })
    summary = ", ".join(x for x in ((leg.get("summary") or "").strip() for leg in legs) if x)
    geometry = (raw.get("geometry") or {}).get("coordinates") or []
    return {
        "duration_s": float(raw.get("duration") or 0.0),
        "distance_m": float(raw.get("distance") or 0.0),
        "summary": summary,
        "geometry": geometry,
        "steps": steps,
    }


def answer_from(data: dict) -> dict:
    """OSRM's whole answer as {"routes": [...]} or {"routes": [], "problem": ...}."""
    if not isinstance(data, dict) or data.get("code") != "Ok":
        code = data.get("code") if isinstance(data, dict) else None
        return {"routes": [], "problem": "no_route" if code in ("NoRoute", "NoSegment") else "unavailable"}
    for wp in data.get("waypoints") or []:
        if float(wp.get("distance") or 0.0) > OFF_MAP_M:
            return {"routes": [], "problem": "outside_map"}
    routes = [route_from(r) for r in (data.get("routes") or [])[: 1 + MAX_ALTERNATIVES]]
    return {"routes": routes} if routes else {"routes": [], "problem": "no_route"}


async def directions(a: tuple[float, float], b: tuple[float, float], osrm_url: str | None,
                     profile: str = "driving", timeout_s: float = 8.0) -> dict:
    """The route from a to b ((lat, lon) each), with alternatives and steps."""
    base = (osrm_url or "").rstrip("/")
    if not base:
        return {"routes": [], "problem": "unavailable"}
    url = f"{base}/route/v1/{profile}/{a[1]:.6f},{a[0]:.6f};{b[1]:.6f},{b[0]:.6f}"
    params = {"overview": "full", "geometries": "geojson", "steps": "true",
              "alternatives": str(MAX_ALTERNATIVES)}
    try:
        async with aiohttp.ClientSession() as session, session.get(
                url, params=params, timeout=aiohttp.ClientTimeout(total=timeout_s)) as resp:
            data = await resp.json(content_type=None)
    except Exception as e:  # noqa: BLE001 - reported to the app, not raised
        log.info("[directions] OSRM unavailable: %s", e)
        return {"routes": [], "problem": "unavailable"}
    return answer_from(data)
