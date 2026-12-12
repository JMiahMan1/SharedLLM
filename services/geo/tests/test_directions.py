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
