"""Grouped presence notifications for people arriving or leaving together."""
import fnmatch
import time

import pytest
from fastapi import HTTPException

import services.geo.main as geo

HOME = {"entity_id": "zone.home", "name": "Home", "latitude": 39.7392, "longitude": -104.9903, "radius": 100.0}
SCHOOL = {"entity_id": "zone.school", "name": "School", "latitude": 39.8725, "longitude": -105.2257, "radius": 150.0}


class FakeRedis:
    def __init__(self):
        self.kv = {}

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, ex=None, nx=False):
        if nx and k in self.kv:
            return None
        self.kv[k] = v
        return True

    async def keys(self, pattern):
        return [k for k in self.kv if fnmatch.fnmatchcase(k, pattern)]


@pytest.fixture
def env(monkeypatch):
    sent = []
    spawned = []
    co_map: dict[str, set[str]] = {}
    children: dict[str, dict] = {}
    eta_by_person: dict[str, dict | Exception] = {}
    recipients = ["dana", "mom", "dad", "sam"]

    def may_see_fn(viewer, target):
        return True

    geo._zone_cache.update({"at": time.time(), "zones": [HOME, SCHOOL]})
    monkeypatch.setattr(geo, "PRESENCE_GROUP_WINDOW_S", 90.0)
    monkeypatch.setattr(geo, "_alert_recipients", lambda r: _async(list(recipients)))
    monkeypatch.setattr(geo, "_guardian_children_cached", lambda: _async(dict(children)))
    monkeypatch.setattr(geo, "_co_travelers", lambda r, p: _async(set(co_map.get(p, set()))))
    monkeypatch.setattr(geo, "_viewer_may_see", lambda v, t: _async(may_see_fn(v, t)))

    async def fake_send(payload):
        sent.append(payload)
        return True

    async def fake_eta(person, to="home"):
        val = eta_by_person.get(person, {"arrived": False, "duration_s": 1320})
        if isinstance(val, Exception):
            raise val
        return val

    def fake_spawn(coro):
        spawned.append(coro)
        coro.close()

    monkeypatch.setattr(geo, "_send_notice", fake_send)
    monkeypatch.setattr(geo, "compute_eta", fake_eta)
    monkeypatch.setattr(geo, "_spawn", fake_spawn)

    yield {
        "sent": sent,
        "spawned": spawned,
        "co_map": co_map,
        "children": children,
        "eta_by_person": eta_by_person,
        "recipients": recipients,
    }
    geo._zone_cache.update({"at": 0.0, "zones": []})


async def _async(val):
    return val


@pytest.mark.asyncio
async def test_two_cotravelers_arriving_home_produce_one_notice_per_viewer_and_none_for_travelers(env):
    r = FakeRedis()
    t = 1000.0
    env["co_map"]["mom"] = {"sam"}
    env["co_map"]["sam"] = {"mom"}

    await geo._notify_presence(r, "mom", "arrived", HOME, now=t)
    await geo._notify_presence(r, "sam", "arrived", HOME, now=t + 20)
    assert env["sent"] == []
    assert len(env["spawned"]) == 1  # one flush scheduled for the group

    key = geo._presence_group_key(HOME["entity_id"], "arrived")
    assert await geo._flush_presence_group(r, key, now=t + 90) is True

    by_user = {n["user"]: n for n in env["sent"]}
    assert set(by_user) == {"dana", "dad"}
    assert "mom" not in by_user and "sam" not in by_user
    assert by_user["dana"]["title"] == "Mom and Sam arrived at Home"
    assert by_user["dana"]["data"]["url"] == "/wander?person=mom"
    assert by_user["dana"]["data"]["people"] == ["mom", "sam"]


@pytest.mark.asyncio
async def test_three_people_use_natural_list_without_oxford_comma(env):
    r = FakeRedis()
    t = 1000.0
    await geo._notify_presence(r, "mom", "departed", SCHOOL, now=t)
    await geo._notify_presence(r, "dad", "departed", SCHOOL, now=t + 10)
    await geo._notify_presence(r, "sam", "departed", SCHOOL, now=t + 20)

    key = geo._presence_group_key(SCHOOL["entity_id"], "departed")
    assert await geo._flush_presence_group(r, key, now=t + 90) is True

    by_user = {n["user"]: n for n in env["sent"]}
    assert by_user["dana"]["title"] == "Mom, Dad and Sam left School"
    assert by_user["dana"]["body"] == "Home in about 22 min by road."


@pytest.mark.asyncio
async def test_single_person_stays_unchanged(env):
    r = FakeRedis()
    t = 1000.0
    await geo._notify_presence(r, "sam", "arrived", SCHOOL, now=t)
    key = geo._presence_group_key(SCHOOL["entity_id"], "arrived")
    await geo._flush_presence_group(r, key, now=t + 90)

    by_user = {n["user"]: n for n in env["sent"]}
    assert by_user["dana"]["title"] == "Sam arrived at School"
    assert by_user["dana"]["body"] == ""


@pytest.mark.asyncio
async def test_child_geofence_parent_gets_one_combined_family_safety_notice(env):
    r = FakeRedis()
    t = 1000.0
    env["children"]["jordan"] = {
        "username": "jordan",
        "display_name": "Jordan",
        "parents": ["mom"],
        "geofence_alerts": {"zone.home": {"arrive": True}},
    }
    env["recipients"][:] = ["mom", "dana", "jordan"]

    await geo._notify_presence(r, "sam", "arrived", HOME, now=t)
    await geo._notify_presence(r, "jordan", "arrived", HOME, now=t + 15)

    key = geo._presence_group_key(HOME["entity_id"], "arrived")
    await geo._flush_presence_group(r, key, now=t + 90)

    by_user = {n["user"]: n for n in env["sent"]}
    # Minor viewer (jordan) is excluded; mom gets one combined family_safety notice; dana gets family_presence.
    assert "jordan" not in by_user
    assert by_user["mom"]["category"] == "family_safety"
    assert by_user["mom"]["priority"] == 4
    assert by_user["mom"]["title"] == "Sam and Jordan arrived at Home"
    assert by_user["mom"]["data"]["geofence"] is True
    assert by_user["dana"]["category"] == "family_presence"
    assert by_user["dana"]["title"] == "Sam and Jordan arrived at Home"


@pytest.mark.asyncio
async def test_minor_viewer_excluded_from_others_movements(env):
    r = FakeRedis()
    t = 1000.0
    env["children"]["jordan"] = {"username": "jordan", "display_name": "Jordan", "parents": ["mom"]}
    env["recipients"][:] = ["mom", "jordan"]

    await geo._notify_presence(r, "sam", "arrived", HOME, now=t)
    key = geo._presence_group_key(HOME["entity_id"], "arrived")
    await geo._flush_presence_group(r, key, now=t + 90)

    assert [n["user"] for n in env["sent"]] == ["mom"]


@pytest.mark.asyncio
async def test_late_arrival_inside_window_updates_same_tag(env):
    r = FakeRedis()
    t = 1000.0
    env["recipients"][:] = ["dana"]

    await geo._notify_presence(r, "mom", "arrived", HOME, now=t)
    key = geo._presence_group_key(HOME["entity_id"], "arrived")
    await geo._flush_presence_group(r, key, now=t + 90)
    assert len(env["sent"]) == 1
    first = env["sent"][0]
    assert first["title"] == "Mom arrived at Home"

    # Sam arrives just after the flush, still inside the same window.
    await geo._notify_presence(r, "sam", "arrived", HOME, now=t + 110)
    assert len(env["sent"]) == 2
    second = env["sent"][1]
    assert second["title"] == "Mom and Sam arrived at Home"
    assert second["tag"] == first["tag"]
    assert second.get("replace") is True


@pytest.mark.asyncio
async def test_different_zones_and_kinds_are_not_merged(env):
    r = FakeRedis()
    t = 1000.0
    env["recipients"][:] = ["dana"]

    await geo._notify_presence(r, "mom", "arrived", HOME, now=t)
    await geo._notify_presence(r, "sam", "arrived", SCHOOL, now=t + 10)
    await geo._notify_presence(r, "dad", "departed", HOME, now=t + 20)

    await geo._sweep_presence_groups(r, now=t + 120)
    titles = [n["title"] for n in env["sent"]]
    assert titles == [
        "Mom arrived at Home",
        "Sam arrived at School",
        "Dad left Home",
    ]


@pytest.mark.asyncio
async def test_departure_eta_omitted_when_etas_differ_or_missing(env):
    r = FakeRedis()
    t = 1000.0
    env["recipients"][:] = ["dana"]
    env["eta_by_person"]["mom"] = {"arrived": False, "duration_s": 1320}
    env["eta_by_person"]["sam"] = {"arrived": False, "duration_s": 600}

    await geo._notify_presence(r, "mom", "departed", SCHOOL, now=t)
    await geo._notify_presence(r, "sam", "departed", SCHOOL, now=t + 10)
    key = geo._presence_group_key(SCHOOL["entity_id"], "departed")
    await geo._flush_presence_group(r, key, now=t + 90)

    assert len(env["sent"]) == 1
    assert env["sent"][0]["title"] == "Mom and Sam left School"
    assert env["sent"][0]["body"] == ""

    # Missing ETA for one traveler also omits the ETA body.
    r2 = FakeRedis()
    env["sent"].clear()
    env["eta_by_person"]["sam"] = HTTPException(status_code=503, detail="no route")
    await geo._notify_presence(r2, "mom", "departed", SCHOOL, now=t)
    await geo._notify_presence(r2, "sam", "departed", SCHOOL, now=t + 10)
    await geo._flush_presence_group(r2, key, now=t + 90)
    assert env["sent"][0]["body"] == ""


@pytest.mark.asyncio
async def test_two_people_leaving_school_together_are_not_notified_without_a_co_map(env):
    """Both phones left the same place in the same window: neither gets a
    notice about the other, while the rest of the family gets one combined
    notice."""
    r = FakeRedis()
    t = 1000.0

    await geo._notify_presence(r, "mom", "departed", SCHOOL, now=t)
    await geo._notify_presence(r, "dad", "departed", SCHOOL, now=t + 10)

    key = geo._presence_group_key(SCHOOL["entity_id"], "departed")
    assert await geo._flush_presence_group(r, key, now=t + 90) is True

    by_user = {n["user"]: n for n in env["sent"]}
    assert "mom" not in by_user and "dad" not in by_user
    assert by_user["dana"]["title"] == "Mom and Dad left School"


@pytest.mark.asyncio
async def test_cotravelers_found_only_at_flush_time_are_still_suppressed(env):
    """The second phone's trip starts after the first crossing, so the first
    notice buffered no co-travelers; the flush re-check still keeps each
    traveler from hearing about the other."""
    r = FakeRedis()
    t = 1000.0

    await geo._notify_presence(r, "mom", "arrived", HOME, now=t)
    await geo._notify_presence(r, "dad", "departed", SCHOOL, now=t + 20)

    # Only now does Wander show them on the same drive.
    env["co_map"]["mom"] = {"dad"}
    env["co_map"]["dad"] = {"mom"}

    await geo._sweep_presence_groups(r, now=t + 120)

    viewers = {n["user"] for n in env["sent"]}
    assert "mom" not in viewers and "dad" not in viewers
    assert {n["title"] for n in env["sent"] if n["user"] == "dana"} == {
        "Mom arrived at Home",
        "Dad left School",
    }


@pytest.mark.asyncio
async def test_restart_sweeper_flushes_overdue_and_reschedules_pending(env):
    r = FakeRedis()
    t = 1000.0
    env["recipients"][:] = ["dana"]

    await geo._notify_presence(r, "mom", "arrived", HOME, now=t)
    await geo._notify_presence(r, "sam", "arrived", SCHOOL, now=t + 60)
    env["spawned"].clear()

    # Simulate restart at t + 95: HOME (flush_at=1090) is overdue, SCHOOL (flush_at=1150) is still pending.
    flushed = await geo._sweep_presence_groups(r, now=t + 95, reschedule=True)
    assert flushed == 1
    assert [n["title"] for n in env["sent"]] == ["Mom arrived at Home"]
    assert len(env["spawned"]) == 1
