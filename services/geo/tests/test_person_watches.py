"""Person watches: "tell me when Ava gets home"."""
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

import services.geo.main as geo
from services.geo import person_watches

HOME = {"entity_id": "zone.home", "name": "Home", "latitude": 39.7392, "longitude": -104.9903, "radius": 100.0}
WORK = {"entity_id": "zone.work", "name": "Work", "latitude": 39.8725, "longitude": -105.2257, "radius": 150.0}
AWAY = (39.8225, -105.1257)
TZ = "America/Denver"

#: Fixed "now" for the wall-clock dependent tests: 20:00 in the household
#: timezone. Ten hours earlier the household clock read 10:00, so a
#: "16:30" not_there_by watch is due by the fixed now, and a watch added
#: at the fixed now still has its by-time in the future.
_FIXED_CLOCK_NOW = datetime(2026, 12, 18, 20, 0, tzinfo=ZoneInfo(TZ)).timestamp()


@pytest.fixture
def frozen_clock(monkeypatch):
    """Freeze time.time() at a fixed household time so the tests that mix
    wall-clock and by-time values are deterministic regardless of run time."""
    monkeypatch.setattr(time, "time", lambda: _FIXED_CLOCK_NOW)


class R:
    def __init__(self):
        self.kv, self.h, self.s = {}, {}, {}

    async def get(self, k):
        return self.kv.get(k)

    async def set(self, k, v, ex=None, nx=False):
        if nx and k in self.kv:
            return None
        self.kv[k] = v
        return True

    async def hgetall(self, k):
        return dict(self.h.get(k, {}))

    async def hget(self, k, f):
        return self.h.get(k, {}).get(f)

    async def hset(self, k, f, v):
        self.h.setdefault(k, {})[f] = v

    async def hdel(self, k, f):
        return 1 if self.h.get(k, {}).pop(f, None) is not None else 0

    async def sadd(self, k, *members):
        s = self.s.setdefault(k, set())
        s.update(members)
        return len(members)

    async def srem(self, k, *members):
        s = self.s.get(k, set())
        before = len(s)
        s.difference_update(members)
        return before - len(s)

    async def smembers(self, k):
        return set(self.s.get(k, set()))


@pytest.fixture
def world(monkeypatch):
    sent = []
    geo._zone_cache.update({"at": time.time(), "zones": [HOME, WORK]})

    async def tracked(r):
        return ["alex", "sam", "ava"]

    async def may_see(viewer, target):
        return True

    async def send(payload):
        sent.append(payload)
        return True

    async def eta(person, to="home"):
        return {"arrived": False, "duration_s": 1320}

    monkeypatch.setattr(geo, "_tracked_users", tracked)
    monkeypatch.setattr(geo, "_viewer_may_see", may_see)
    monkeypatch.setattr(geo, "_send_notice", send)
    monkeypatch.setattr(geo, "compute_eta", eta)
    monkeypatch.setattr(geo, "_spawn", lambda coro: coro.close())
    yield sent
    geo._zone_cache.update({"at": 0.0, "zones": []})


def _watches(sent):
    return [p for p in sent if p["category"] == "timers"]


async def _watch(r, watcher="sam", person="alex", zone="zone.home", on="arrive", by=None, zone_name="Home"):
    return await person_watches.add(
        r, watcher, person_watches.validate({"person": person, "zone": zone, "on": on, "by": by}), zone_name, TZ)


def test_validate_refuses_bad_watches():
    good = {"person": "ava", "zone": "zone.home", "on": "arrive"}
    assert person_watches.validate(good) == {"person": "ava", "zone": "zone.home", "on": "arrive", "by": None}
    by_ok = {**good, "on": "not_there_by", "by": "16:30"}
    assert person_watches.validate(by_ok)["by"] == "16:30"
    for bad in (
        None,
        {**good, "person": "Ava!"},
        {**good, "person": ""},
        {**good, "zone": "place.aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"},
        {**good, "zone": "zone.Home"},
        {**good, "on": "nearby"},
        {**good, "on": "not_there_by"},                       # by missing
        {**good, "on": "not_there_by", "by": "4:30"},          # not 24h HH:MM
        {**good, "on": "not_there_by", "by": "25:00"},
        {**good, "on": "arrive", "by": "16:30"},               # by forbidden otherwise
        {**good, "on": "leave", "by": "16:30"},
    ):
        with pytest.raises(ValueError):
            person_watches.validate(bad)


@pytest.mark.asyncio
async def test_dedupe_same_watch_returns_the_one_waiting():
    r = R()
    first = await _watch(r)
    second = await _watch(r)
    assert first["id"] == second["id"]
    assert len(await person_watches.list_for(r, "sam")) == 1


@pytest.mark.asyncio
async def test_cap_at_twenty_watches_per_watcher():
    r = R()
    # each "by" minute makes a distinct not_there_by watch
    for minute in range(person_watches.MAX_PER_USER):
        await _watch(r, on="not_there_by", by=f"16:{minute:02d}")
    with pytest.raises(ValueError):
        await _watch(r, on="not_there_by", by="17:30")
    # but the exact same watch again dedupes instead of hitting the cap
    again = await _watch(r, on="not_there_by", by="16:00")
    assert again["by"] == "16:00"


@pytest.mark.asyncio
async def test_due_fires_for_every_watcher_of_that_person():
    r = R()
    await _watch(r, watcher="sam", person="ava")
    await _watch(r, watcher="leo", person="ava")
    await _watch(r, watcher="sam", person="alex")
    fired = await person_watches.due(r, "ava", "arrived", "zone.home")
    assert {f["watcher"] for f in fired} == {"sam", "leo"}
    assert all(f["person"] == "ava" for f in fired)
    assert await person_watches.list_for(r, "sam") != []          # the alex watch remains
    assert await person_watches.due(r, "ava", "arrived", "zone.home") == []   # gone once fired


@pytest.mark.asyncio
async def test_wrong_event_does_not_fire():
    r = R()
    await _watch(r, on="arrive")
    assert await person_watches.due(r, "alex", "departed", "zone.home") == []
    assert len(await person_watches.list_for(r, "sam")) == 1


@pytest.mark.asyncio
async def test_arrival_silently_cancels_a_pending_not_there_by():
    r = R()
    await _watch(r, on="not_there_by", by="16:30")
    assert await person_watches.due(r, "alex", "arrived", "zone.home") == []
    assert await person_watches.list_for(r, "sam") == []


@pytest.mark.asyncio
async def test_departure_does_not_cancel_a_pending_not_there_by():
    r = R()
    await _watch(r, on="not_there_by", by="16:30")
    assert await person_watches.due(r, "alex", "departed", "zone.home") == []
    assert len(await person_watches.list_for(r, "sam")) == 1


@pytest.mark.asyncio
async def test_overdue_fires_when_person_is_away(frozen_clock):
    r = R()
    entry = await person_watches.add(
        r, "sam",
        person_watches.validate({"person": "ava", "zone": "zone.home", "on": "not_there_by", "by": "16:30"}),
        "Home", TZ, now=time.time() - 10 * 3600,
    )
    r.kv["geo:zone_state:ava"] = '{"zone": "zone.work", "t": 1}'
    out = await person_watches.overdue(r, now=time.time())
    assert [e["id"] for e in out] == [entry["id"]]
    assert out[0]["notify"] is True
    assert out[0]["watcher"] == "sam"
    assert await person_watches.list_for(r, "sam") == []


@pytest.mark.asyncio
async def test_overdue_is_quiet_when_person_arrived_late(frozen_clock):
    r = R()
    await person_watches.add(
        r, "sam",
        person_watches.validate({"person": "ava", "zone": "zone.home", "on": "not_there_by", "by": "16:30"}),
        "Home", TZ, now=time.time() - 10 * 3600,
    )
    r.kv["geo:zone_state:ava"] = '{"zone": "zone.home", "t": 1}'
    out = await person_watches.overdue(r, now=time.time())
    assert len(out) == 1
    assert out[0]["notify"] is False
    assert await person_watches.list_for(r, "sam") == []


@pytest.mark.asyncio
async def test_overdue_notifies_when_no_zone_state_is_known(frozen_clock):
    r = R()
    await person_watches.add(
        r, "sam",
        person_watches.validate({"person": "ava", "zone": "zone.home", "on": "not_there_by", "by": "16:30"}),
        "Home", TZ, now=time.time() - 10 * 3600,
    )
    out = await person_watches.overdue(r, now=time.time())
    assert [e["notify"] for e in out] == [True]


@pytest.mark.asyncio
async def test_overdue_leaves_a_watch_whose_time_has_not_passed(frozen_clock):
    r = R()
    future = time.time() + 2 * 3600
    await person_watches.add(
        r, "sam",
        person_watches.validate({"person": "ava", "zone": "zone.home", "on": "not_there_by", "by": "16:30"}),
        "Home", TZ, now=future,
    )
    assert await person_watches.overdue(r, now=time.time()) == []
    assert len(await person_watches.list_for(r, "sam")) == 1


@pytest.mark.asyncio
async def test_a_watch_expires_after_a_day():
    r = R()
    entry = await _watch(r)
    # backdate the entry past its expiry, as if stored yesterday
    raw = await r.hget(person_watches.KEY.format(watcher="sam"), entry["id"])
    import json
    stored = json.loads(raw)
    stored["expires_at"] = time.time() - 1
    await r.hset(person_watches.KEY.format(watcher="sam"), entry["id"], json.dumps(stored))
    assert await person_watches.list_for(r, "sam") == []
    assert await person_watches.due(r, "alex", "arrived", "zone.home") == []


@pytest.mark.asyncio
async def test_watcher_who_lost_permission_gets_nothing(monkeypatch, world):
    r = R()
    await _watch(r, watcher="kate", person="ava")

    async def no_see(viewer, target):
        return False

    monkeypatch.setattr(geo, "_viewer_may_see", no_see)
    t = time.time()
    await geo._presence_transition(r, "ava", *AWAY, t)
    await geo._presence_transition(r, "ava", 39.7393, -104.9903, t + 600, speed=0.0, activity="still")
    assert _watches(world) == []


@pytest.mark.asyncio
async def test_fires_through_presence_transition_once(world):
    r = R()
    entry = await _watch(r, watcher="sam", person="ava")
    t = time.time()
    await geo._presence_transition(r, "ava", *AWAY, t)
    assert _watches(world) == []                      # first sighting is silent
    await geo._presence_transition(r, "ava", 39.7393, -104.9903, t + 600, speed=0.0, activity="still")
    sent = _watches(world)
    assert len(sent) == 1
    assert sent[0]["user"] == "sam"
    assert sent[0]["title"] == "Ava got home"
    assert sent[0]["once"] == f"person-watch:{entry['id']}"
    assert sent[0]["actions"][0]["label"] == "Map"
    # leaving and coming back does not ring it again
    await geo._presence_transition(r, "ava", *AWAY, t + 1200)
    await geo._presence_transition(r, "ava", *AWAY, t + 1200 + geo.DEPART_DWELL_S)
    await geo._presence_transition(r, "ava", 39.7393, -104.9903, t + 3000, speed=0.0, activity="still")
    # the watch fired once and is gone; the re-arrival rings nothing
    assert len(_watches(world)) == 1


@pytest.fixture
def routes(monkeypatch):
    r = R()

    async def redis():
        return r

    async def zones():
        return [HOME, WORK]

    async def may_see(viewer, target):
        return True

    monkeypatch.setattr(geo, "get_redis", redis)
    monkeypatch.setattr(geo, "_zones", zones)
    monkeypatch.setattr(geo, "INTERNAL_SECRET", "s3cret")
    monkeypatch.setattr(geo, "_viewer_may_see", may_see)
    return TestClient(geo.app), r


def test_routes_add_list_and_remove(routes):
    client, _ = routes
    headers = {"X-Internal-Secret": "s3cret"}
    made = client.post("/person-watches", params={"user": "sam"}, headers=headers,
                       json={"person": "ava", "zone": "zone.home", "on": "arrive"})
    assert made.status_code == 200
    entry = made.json()["watch"]
    assert entry["zone_name"] == "Home" and entry["by"] is None
    listed = client.get("/person-watches", params={"user": "sam"}, headers=headers).json()["watches"]
    assert [e["id"] for e in listed] == [entry["id"]]
    assert client.get("/person-watches", params={"user": "pat"}, headers=headers).json()["watches"] == []
    assert client.delete(f"/person-watches/{entry['id']}", params={"user": "sam"}, headers=headers).status_code == 200
    assert client.delete(f"/person-watches/{entry['id']}", params={"user": "sam"}, headers=headers).status_code == 404


def test_routes_refuse_an_unknown_place_and_a_missing_secret(routes):
    client, _ = routes
    headers = {"X-Internal-Secret": "s3cret"}
    body = {"person": "ava", "zone": "zone.moon", "on": "arrive"}
    assert client.post("/person-watches", params={"user": "sam"}, headers=headers, json=body).status_code == 422
    assert client.get("/person-watches", params={"user": "sam"}).status_code == 403


def test_routes_refuse_when_the_viewer_may_not_see_the_person(routes, monkeypatch):
    client, _ = routes
    headers = {"X-Internal-Secret": "s3cret"}

    async def cannot_see(viewer, target):
        return False

    monkeypatch.setattr(geo, "_viewer_may_see", cannot_see)
    reply = client.post("/person-watches", params={"user": "sam"}, headers=headers,
                        json={"person": "ava", "zone": "zone.home", "on": "arrive"})
    assert reply.status_code == 403


def test_routes_refuse_a_bad_kind_and_a_zone_with_a_timestamp(routes):
    client, _ = routes
    headers = {"X-Internal-Secret": "s3cret"}
    bad = {"person": "ava", "zone": "zone.home", "on": "arrive", "by": "17:00"}
    assert client.post("/person-watches", params={"user": "sam"}, headers=headers, json=bad).status_code == 422
    bad2 = {"person": "ava", "zone": "zone.home", "on": "not_there_by"}
    assert client.post("/person-watches", params={"user": "sam"}, headers=headers, json=bad2).status_code == 422
