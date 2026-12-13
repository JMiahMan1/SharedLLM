"""Routes drawn in the app: OSRM's answer as a line, alternatives and sentences."""
import pytest

from services.geo import directions as d


def step(kind, mod="", name="", ref="", **extra):
    return {"maneuver": {"type": kind, "modifier": mod, **extra.pop("m", {})}, "name": name, "ref": ref,
            "distance": extra.pop("distance", 100.0), "duration": extra.pop("duration", 10.0), **extra}


@pytest.mark.parametrize("s,last,text", [
    (step("depart", name="East 5th Street", m={"bearing_after": 90}), False, "Head east on East 5th Street"),
    (step("depart", m={"bearing_after": 315}), False, "Head northwest"),
    (step("turn", "left", "South Mill Avenue", "US 80 Hist"), False, "Turn left onto South Mill Avenue (US 80 Hist)"),
    (step("turn", "slight right", "Rural Road"), False, "Bear right onto Rural Road"),
    (step("turn", "uturn", "Main Street"), False, "Make a U-turn onto Main Street"),
    (step("new name", "straight", "North Mill Avenue"), False, "Continue onto North Mill Avenue"),
    (step("merge", "slight left", "Red Mountain Freeway", "AZ 202 Loop"), False, "Merge left onto Red Mountain Freeway (AZ 202 Loop)"),
    (step("on ramp", "right", destinations="I 10 West"), False, "Take the ramp on the right toward I 10 West"),
    (step("off ramp", "slight right", exits="145A", destinations="7th Street"), False, "Take exit 145A toward 7th Street"),
    (step("fork", "slight left"), False, "Keep left at the fork"),
    (step("end of road", "left", "Elm Street"), False, "Turn left at the end of the road onto Elm Street"),
    (step("roundabout", "right", "Oak Lane", m={"exit": 2}), False, "At the roundabout, take the 2nd exit onto Oak Lane"),
    (step("arrive", "right"), True, "Arrive at your destination, on the right"),
])
def test_steps_read_as_sentences(s, last, text):
    assert d.instruction(s, is_last=last) == text


def test_steps_with_no_line_of_their_own_are_folded_into_the_one_before():
    raw = {"duration": 60, "distance": 600, "geometry": {"coordinates": [[-111.94, 33.42], [-111.95, 33.43]]},
           "legs": [{"summary": "Mill Avenue", "steps": [
               step("depart", name="Mill Avenue", m={"bearing_after": 0}, distance=300),
               step("exit roundabout", distance=50),
               step("new name", "straight", "", distance=20),
               step("arrive", distance=0),
           ]}]}
    r = d.route_from(raw)
    assert [s["text"] for s in r["steps"]] == ["Head north on Mill Avenue", "Arrive at your destination"]
    assert r["steps"][0]["distance_m"] == 370
    assert r["summary"] == "Mill Avenue" and r["geometry"][0] == [-111.94, 33.42]


def test_a_point_far_from_any_road_is_outside_the_map_not_a_wrong_route():
    data = {"code": "Ok", "routes": [{"legs": []}], "waypoints": [{"distance": 3.0}, {"distance": 464_000.0}]}
    assert d.answer_from(data) == {"routes": [], "problem": "outside_map"}


def test_no_route_and_unavailable_are_told_apart():
    assert d.answer_from({"code": "NoRoute"})["problem"] == "no_route"
    assert d.answer_from({"code": "InvalidUrl"})["problem"] == "unavailable"


def test_at_most_two_alternatives():
    data = {"code": "Ok", "waypoints": [], "routes": [{"legs": [], "duration": i} for i in range(5)]}
    assert len(d.answer_from(data)["routes"]) == 3


@pytest.mark.asyncio
async def test_no_osrm_is_unavailable():
    assert await d.directions((1, 2), (3, 4), "") == {"routes": [], "problem": "unavailable"}


def test_endpoint_checks_the_secret_and_the_points(monkeypatch):
    from fastapi.testclient import TestClient

    import services.geo.main as geo
    client = TestClient(geo.app)
    assert client.get("/route", params={"from": "1,2", "to": "3,4"}).status_code == 403
    h = {"X-Internal-Secret": geo.INTERNAL_SECRET}
    assert client.get("/route", params={"from": "here", "to": "3,4"}, headers=h).status_code == 422
    assert client.get("/route", params={"from": "95,2", "to": "3,4"}, headers=h).status_code == 422

    seen = {}

    async def fake(a, b, server, profile):
        seen.update(a=a, b=b, profile=profile)
        return {"routes": []}

    monkeypatch.setattr(geo.directions, "directions", fake)
    got = client.get("/route", params={"from": "33.42,-111.94", "to": "33.44,-112.07", "mode": "walking"}, headers=h)
    assert got.json() == {"mode": "walking", "routes": []}
    assert seen == {"a": (33.42, -111.94), "b": (33.44, -112.07), "profile": "foot"}



def raw_route(steps, duration=1000.0, distance=5000.0, summary="s"):
    return {"duration": duration, "distance": distance, "geometry": {"coordinates": []},
            "legs": [{"summary": summary, "steps": steps}]}


def test_turns_counts_only_real_decisions():
    raw = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("continue", "straight", "", distance=100),
        step("turn", "left", "B Avenue", distance=100),
        step("arrive", "right", distance=0),
    ])
    r = d.route_from(raw)
    assert r["turns"] == 1
    assert [s["type"] for s in r["steps"]] == ["depart", "continue", "turn", "arrive"]


def test_a_single_route_has_no_label_until_the_set_is_labelled():
    raw = raw_route([step("depart", name="A", m={"bearing_after": 0}, distance=100),
                     step("arrive", "right", distance=0)])
    r = d.route_from(raw)
    assert r["label"] is None
    out = d.answer_from({"code": "Ok", "routes": [raw], "waypoints": []})
    assert out["routes"][0]["label"] == "fastest"


def test_turns_count_each_decision_step():
    raw = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", distance=100),
        step("turn", "right", "C Avenue", distance=100),
        step("turn", "uturn", "D Avenue", distance=100),
        step("arrive", "right", distance=0),
    ])
    r = d.route_from(raw)
    assert r["turns"] == 3


def test_highway_m_sums_the_highway_steps():
    raw = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "I 10", "I 10", distance=200),
        step("turn", "right", "Main Street", "US 80", distance=300),
        step("turn", "uturn", "Red Mountain Freeway", "AZ 202", distance=400),
        step("turn", "left", "Elm Highway", "", distance=150),
        step("arrive", "right", distance=0),
    ])
    r = d.route_from(raw)
    assert r["highway_m"] == 200 + 300 + 400 + 150


def test_not_highway_when_ref_and_name_say_no():
    raw = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", "", distance=100),
        step("arrive", "right", distance=0),
    ])
    assert d.route_from(raw)["highway_m"] == 0


def test_lanes_come_from_the_intersection_at_the_maneuver_location():
    s = step("turn", "left", "B Avenue", "", distance=100,
             intersections=[
                 {"location": [0.0, 0.0], "lanes": [{"indications": ["straight"], "valid": False}]},
                 {"location": [-111.94, 33.42], "lanes": [{"indications": ["left"], "valid": True}]},
             ],
             m={"location": [-111.94, 33.42]})
    raw = raw_route([s, step("arrive", "right", distance=0)])
    r = d.route_from(raw)
    assert r["steps"][0]["lanes"] == [{"indications": ["left"], "valid": True}]


def test_lanes_come_from_the_first_intersection_not_a_later_crossway():
    # OSRM's http.md: intersections[0] corresponds to the step's maneuver;
    # a later intersection's lanes are for a later turn, not this one.
    s = step("turn", "left", "B Avenue", "", distance=100,
             intersections=[
                 {"location": [-111.94, 33.42], "lanes": [{"indications": ["left"], "valid": True}]},
                 {"location": [-111.95, 33.43], "lanes": [{"indications": ["straight"], "valid": False}]},
             ])
    raw = raw_route([s, step("arrive", "right", distance=0)])
    r = d.route_from(raw)
    assert r["steps"][0]["lanes"] == [{"indications": ["left"], "valid": True}]


def test_lanes_can_come_from_the_previous_steps_last_intersection():
    # The same junction is the previous step's last intersection, and some
    # OSRM responses carry the manoeuvre's lanes only there.
    depart = step("depart", name="A Avenue", m={"bearing_after": 0, "location": [-111.90, 33.40]},
                  distance=100,
                  intersections=[
                      {"location": [-111.90, 33.40]},
                      {"location": [-111.94, 33.42], "lanes": [{"indications": ["left"], "valid": True}]},
                  ])
    turn = step("turn", "left", "B Avenue", "", distance=100,
                intersections=[{"location": [-111.94, 33.42]}],
                m={"location": [-111.94, 33.42]})
    raw = raw_route([depart, turn, step("arrive", "right", distance=0)])
    r = d.route_from(raw)
    assert r["steps"][1]["lanes"] == [{"indications": ["left"], "valid": True}]


def test_lanes_are_none_without_intersections():
    raw = raw_route([step("turn", "left", "B Avenue", "", distance=100),
                      step("arrive", "right", distance=0)])
    r = d.route_from(raw)
    assert r["steps"][0]["lanes"] is None


def test_the_fastest_route_is_fastest_and_the_fewest_turns_gets_fewest_turns():
    raw_fast = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", distance=100),
        step("turn", "right", "C Avenue", distance=100),
        step("turn", "uturn", "D Avenue", distance=100),
        step("arrive", "right", distance=0),
    ], duration=1000.0, distance=5000.0)
    raw_few = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", distance=100),
        step("arrive", "right", distance=0),
    ], duration=2000.0, distance=4000.0)
    out = d.answer_from({"code": "Ok", "routes": [raw_fast, raw_few], "waypoints": []})
    labels = [r["label"] for r in out["routes"]]
    assert labels == ["fastest", "fewest_turns"]


def test_no_highway_label_goes_to_a_route_without_motorway_metres():
    raw_fast = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "I 10", "I 10", distance=500),
        step("arrive", "right", distance=0),
    ], duration=1000.0, distance=5000.0)
    raw_plain = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", distance=100),
        step("arrive", "right", distance=0),
    ], duration=2000.0, distance=4000.0)
    out = d.answer_from({"code": "Ok", "routes": [raw_fast, raw_plain], "waypoints": []})
    assert [r["label"] for r in out["routes"]] == ["fastest", "no_highway"]


def test_shortest_label_goes_to_the_shortest_by_distance():
    raw_fast = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", distance=100),
        step("arrive", "right", distance=0),
    ], duration=1000.0, distance=5000.0)
    raw_short = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", distance=100),
        step("arrive", "right", distance=0),
    ], duration=2000.0, distance=4000.0)
    out = d.answer_from({"code": "Ok", "routes": [raw_fast, raw_short], "waypoints": []})
    assert [r["label"] for r in out["routes"]] == ["fastest", "shortest"]


def test_a_label_is_used_only_once():
    raw_fast = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "I 10", "I 10", distance=500),
        step("arrive", "right", distance=0),
    ], duration=1000.0, distance=5000.0)
    raw_one = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", distance=100),
        step("arrive", "right", distance=0),
    ], duration=2000.0, distance=4000.0)
    raw_two = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "C Avenue", distance=100),
        step("arrive", "right", distance=0),
    ], duration=3000.0, distance=3000.0)
    out = d.answer_from({"code": "Ok", "routes": [raw_fast, raw_one, raw_two], "waypoints": []})
    labels = [r["label"] for r in out["routes"]]
    assert labels.count("fastest") == 1
    assert labels.count("no_highway") == 1
    assert labels[1] == "no_highway"
    # raw_two also has no highway, but that label is taken; it is the
    # shortest route, so it falls through to "shortest" instead.
    assert labels[2] == "shortest"


def test_a_route_that_qualifies_for_no_label_gets_none():
    raw_fast = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "I 10", "I 10", distance=500),
        step("turn", "right", "C Avenue", distance=500),
        step("turn", "left", "D Avenue", distance=500),
        step("arrive", "right", distance=0),
    ], duration=1000.0, distance=5000.0)
    raw_plain = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("turn", "left", "B Avenue", distance=400),
        step("turn", "right", "Red Mountain Expressway", "AZ 202", distance=100),
        step("arrive", "right", distance=0),
    ], duration=2000.0, distance=6000.0)
    out = d.answer_from({"code": "Ok", "routes": [raw_fast, raw_plain], "waypoints": []})
    labels = [r["label"] for r in out["routes"]]
    assert labels == ["fastest", None]


@pytest.mark.parametrize("ref,name", [
    ("I 10", ""), ("US 60", ""), ("SR 123", ""), ("Loop 12", ""), ("AZ 202", ""), ("TX 71", ""),
    ("", "Red Mountain Freeway"), ("", "I-90 Expressway"),
    ("", "Elm Highway"), ("", "Fwy 99"), ("", "US Interstate"),
])
def test_is_highway_step_matches_the_ref_prefixes_and_name_words(ref, name):
    assert d._is_highway_step(step("turn", "left", name, ref)) is True


@pytest.mark.parametrize("ref,name", [
    ("", "B Avenue"), ("", "Main Street"), ("CR 5", ""), ("FM 1960", ""), ("AZ", ""), ("", ""),
])
def test_is_highway_step_is_false_without_a_highway_ref_or_name(ref, name):
    assert d._is_highway_step(step("turn", "left", name, ref)) is False


def test_is_turn_step_excludes_only_depart_arrive_new_name_and_steady_continue():
    def t(kind, mod=""):
        return d._is_turn_step({"maneuver": {"type": kind, "modifier": mod}})

    assert t("depart") is False
    assert t("arrive") is False
    assert t("new name") is False
    assert t("continue", "straight") is False
    assert t("turn", "left") is True
    assert t("merge") is True
    assert t("exit roundabout") is True


def test_steps_without_their_own_line_still_count_as_turns():
    raw = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("exit roundabout", distance=50),
        step("turn", "left", "B Avenue", distance=100),
        step("arrive", "right", distance=0),
    ])
    r = d.route_from(raw)
    assert r["turns"] == 2


def test_new_name_and_steady_continues_are_not_turns():
    raw = raw_route([
        step("depart", name="A", m={"bearing_after": 0}, distance=100),
        step("new name", "straight", "North Mill Avenue", distance=20),
        step("continue", "straight", "", distance=30),
        step("arrive", "right", distance=0),
    ])
    r = d.route_from(raw)
    assert r["turns"] == 0
