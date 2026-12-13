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


#: Ref prefixes that mark a step as on a motorway or trunk road (OSRM refs
#: like "I 10", "US 60", "SR 123", "Loop 12").
_HIGHWAY_REF_PREFIXES = ("I ", "US ", "SR ", "Loop ")
#: OSM writes state routes with the state's code ("AZ 202", "TX 71"); those
#: count too. County and farm roads ("CR 5", "FM 1960") do not.
_STATE_CODES = frozenset(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ"
    " NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
#: Words that mark a step's name as a motorway or trunk road name.
_HIGHWAY_NAME_WORDS = ("Freeway", "Expressway", "Highway", "Fwy", "Hwy", "Interstate")


def _is_highway_step(step: dict) -> bool:
    """Whether ``step`` is on a motorway or trunk road.

    This is a heuristic: OSRM only gives refs and names, no road class, so
    the prefix/word list is the best signal there is."""
    ref = (step.get("ref") or "").strip()
    if ref.startswith(_HIGHWAY_REF_PREFIXES):
        return True
    code, _, number = ref.partition(" ")
    if code in _STATE_CODES and number[:1].isdigit():
        return True
    name = step.get("name") or ""
    return any(word in name for word in _HIGHWAY_NAME_WORDS)


def _is_turn_step(step: dict) -> bool:
    """Whether ``step`` is a real decision (a turn, fork, merge, ...).

    Route ends (depart, arrive) are not decisions, and a continue straight
    (or a new name with no road) is not a turn either."""
    m = step.get("maneuver") or {}
    kind = m.get("type") or ""
    mod = m.get("modifier") or ""
    if kind in ("depart", "arrive", "new name"):
        return False
    if kind == "continue":
        return mod not in ("", "straight")
    return True


def _lane_list(lanes) -> list[dict] | None:
    """The lane info of an OSRM intersection, as [{indications, valid}]."""
    if not lanes:
        return None
    out = []
    for lane in lanes:
        if not isinstance(lane, dict):
            continue
        out.append({"indications": list(lane.get("indications") or []),
                    "valid": bool(lane.get("valid", False))})
    return out or None


def _same_point(a, b) -> bool:
    try:
        return len(a) == 2 and len(b) == 2 and all(abs(float(x) - float(y)) < 1e-9 for x, y in zip(a, b, strict=True))
    except (TypeError, ValueError):
        return False


def _step_lanes(step: dict, previous: dict | None = None) -> list[dict] | None:
    """The lane info for a step's manoeuvre, or None.

    OSRM's http.md says ``intersections[0]`` corresponds to the step's
    maneuver, so the maneuver's lanes are there, not on ``intersections[-1]``
    (a later crossway on the step, whose lanes are for a later turn). The
    same junction is also the previous step's last intersection, and some
    OSRM responses carry a manoeuvre's lanes only there, so that
    intersection is used when it is at the maneuver's location and this
    step's own matching intersection has none."""
    ints = [i for i in (step.get("intersections") or []) if isinstance(i, dict)]
    loc = (step.get("maneuver") or {}).get("location")
    prev_ints = [i for i in ((previous or {}).get("intersections") or []) if isinstance(i, dict)]
    candidates: list[dict] = []
    if loc:
        candidates.extend(i for i in ints if _same_point(i.get("location"), loc))
        if prev_ints and _same_point(prev_ints[-1].get("location"), loc):
            candidates.append(prev_ints[-1])
    if ints:
        candidates.append(ints[0])
    if prev_ints:
        candidates.append(prev_ints[-1])
    for inter in candidates:
        lanes = _lane_list(inter.get("lanes"))
        if lanes:
            return lanes
    return None


def route_from(raw: dict) -> dict:
    """One OSRM route as {duration_s, distance_m, summary, geometry, steps,
    turns, highway_m, label}. ``label`` stays None here (it is a property of
    the whole set of routes); ``answer_from`` fills it in."""
    steps: list[dict] = []
    legs = raw.get("legs") or []
    all_steps = [s for leg in legs for s in (leg.get("steps") or [])]
    # A step is a real decision unless the route ends (depart, arrive) or it
    # only continues straight / carries no road (new name). Steps with no
    # line of their own (an exit from a roundabout, a lane notice) are still
    # decisions, so count over every step, not just the drawn ones.
    turns = sum(1 for s in all_steps if _is_turn_step(s))
    highway_m = sum(float(s.get("distance") or 0.0) for s in all_steps if _is_highway_step(s))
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
            "lanes": _step_lanes(s, all_steps[i - 1] if i else None),
        })
    summary = ", ".join(x for x in ((leg.get("summary") or "").strip() for leg in legs) if x)
    geometry = (raw.get("geometry") or {}).get("coordinates") or []
    return {
        "duration_s": float(raw.get("duration") or 0.0),
        "distance_m": float(raw.get("distance") or 0.0),
        "summary": summary,
        "geometry": geometry,
        "steps": steps,
        "turns": turns,
        "highway_m": highway_m,
        "label": None,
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
    _add_route_labels(routes)
    return {"routes": routes} if routes else {"routes": [], "problem": "no_route"}


def _add_route_labels(routes: list[dict]) -> None:
    """Give each route a label for the set of routes, one label each:
    the quickest is "fastest"; another route gets "fewest_turns" when it has
    the fewest turns and at least two fewer than the fastest, else
    "no_highway" when it has no motorway metres while the fastest has some,
    else "shortest" when it is the shortest by distance. A label is used at
    most once, so among routes tied for the shortest only the first gets it;
    a route whose label was already taken falls through to its next one."""
    if not routes:
        return
    fastest = min(routes, key=lambda r: r["duration_s"])
    taken = {"fastest"}
    min_turns = min(r["turns"] for r in routes)
    min_distance = min(r["distance_m"] for r in routes)
    for r in routes:
        if r is fastest:
            r["label"] = "fastest"
            continue
        # A label already given to an earlier route is skipped, so a route
        # that also qualifies for a later label can still get that one.
        r["label"] = None
        for label, applies in (
            ("fewest_turns", r["turns"] == min_turns and fastest["turns"] - r["turns"] >= 2),
            ("no_highway", r["highway_m"] == 0 and fastest["highway_m"] > 0),
            ("shortest", r["distance_m"] == min_distance),
        ):
            if applies and label not in taken:
                r["label"] = label
                taken.add(label)
                break


async def directions(a: tuple[float, float], b: tuple[float, float], osrm_url: str | None,
                     profile: str = "driving", timeout_s: float = 8.0) -> dict:
    """The route from a to b ((lat, lon) each), with alternatives and steps."""
    base = (osrm_url or "").rstrip("/")
    if not base:
        return {"routes": [], "problem": "unavailable"}
    url = f"{base}/route/v1/{profile}/{a[1]:.6f},{a[0]:.6f};{b[1]:.6f},{b[0]:.6f}"
    # steps=true is also what makes OSRM attach each step's intersections,
    # with the lane info for the step's manoeuvre.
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
