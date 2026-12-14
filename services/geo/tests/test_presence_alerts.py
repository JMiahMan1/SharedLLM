"""Arrival / departure notices from HA zones, with an ETA home on departure."""
import json
import time

import pytest

import services.geo.main as geo

HOME = {"entity_id": "zone.home", "name": "Home", "latitude": 39.7392, "longitude": -104.9903, "radius": 100.0}
WORK = {"entity_id": "zone.work", "name": "Work", "latitude": 39.8725, "longitude": -105.2257, "radius": 150.0}


class R:
    def __init__(self):
        self.kv, self.h, self.z, self.s = {}, {}, {}, {}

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
        self.h.get(k, {}).pop(f, None)

    async def sadd(self, k, *members):
        self.s.setdefault(k, set()).update(members)
        return len(members)

    async def srem(self, k, *members):
        current = self.s.get(k, set())
        before = len(current)
        current.difference_update(members)
        return before - len(current)

    async def smembers(self, k):
        return set(self.s.get(k, set()))

    async def zrevrange(self, k, a, b):
        items = sorted(self.z.get(k, {}).items(), key=lambda kv: kv[1], reverse=True)
        members = [m for m, _ in items]
        return members[a:b + 1]

    async def zadd(self, k, mapping):
        zs = self.z.setdefault(k, {})
        zs.update({m: float(s) for m, s in mapping.items()})
        return len(mapping)

    async def zrevrangebyscore(self, k, maxv, minv, start=None, num=None):
        maxf = float(maxv)
        minf = float(minv)
        items = [(m, s) for m, s in self.z.get(k, {}).items() if minf <= s <= maxf]
        items.sort(key=lambda kv: kv[1], reverse=True)
        members = [m for m, _ in items]
        if start is not None and num is not None:
            members = members[start:start + num]
        return members

    async def keys(self, pattern):
        import fnmatch
        return [k for k in self.kv if fnmatch.fnmatchcase(k, pattern)]


class _Sent(list):
    """(user, title, body) per notice, with the whole notices in ``payloads``."""

    def __init__(self):
        super().__init__()
        self.payloads = []


@pytest.fixture
def world(monkeypatch):
    sent = _Sent()
    payloads = sent.payloads
    geo._zone_cache.update({"at": time.time(), "zones": [HOME, WORK]})

    async def tracked(r):
        return ["alex", "kate", "sam"]

    async def may_see(viewer, target):
        return viewer != "kate"   # kate is not in the circle

    async def send(payload):
        assert payload["category"] in ("family_presence", "family_safety")
        sent.append((payload["user"], payload["title"], payload["body"]))
        payloads.append(payload)
        return True

    async def eta(person, to="home"):
        return {"arrived": False, "duration_s": 1320}
    monkeypatch.setattr(geo, "_tracked_users", tracked)
    monkeypatch.setattr(geo, "_viewer_may_see", may_see)
    monkeypatch.setattr(geo, "_send_notice", send)
    monkeypatch.setattr(geo, "compute_eta", eta)
    monkeypatch.setattr(geo, "PRESENCE_GROUP_WINDOW_S", 0.0)
    # The later look at a pending arrival is a background timer; tests run it
    # by hand (``_confirm_pending_arrival``) instead of waiting two minutes.
    later = []

    def spawn(coro):
        later.append(coro)
        coro.close()

    monkeypatch.setattr(geo, "_spawn", spawn)
    sent.later = later
    yield sent
    geo._zone_cache.update({"at": 0.0, "zones": []})


@pytest.mark.asyncio
async def test_leaving_work_tells_the_family_with_an_eta_home(world):
    r = R()
    t = time.time()
    assert await geo._presence_transition(r, "alex", 39.8725, -105.2257, t) == []   # first sighting: silent
    assert await geo._presence_transition(r, "alex", 39.8225, -105.1257, t + 60) == []   # leaving...
    events = await geo._presence_transition(r, "alex", 39.8125, -105.1057, t + 60 + geo.DEPART_DWELL_S)
    assert [e["kind"] for e in events] == ["departed"]
    assert world == [("sam", "Alex left Work", "Home in about 22 min by road.")]  # not kate, not himself


@pytest.mark.asyncio
async def test_arriving_home(world):
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.8225, -105.1257, t)
    await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 600)
    await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 750)   # still there
    assert ("alex", "Sam arrived at Home", "") in world


@pytest.mark.asyncio
async def test_jitter_at_the_edge_does_not_flap(world):
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.7392, -104.9903, t)            # home
    # 130 m out: past the 100 m radius but inside the 50 m exit margin
    await geo._presence_transition(r, "sam", 39.74037, -104.9903, t + 30)
    assert world == []


@pytest.mark.asyncio
async def test_a_vague_fix_at_the_edge_is_not_a_departure(world):
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.7392, -104.9903, t)            # home
    # 180 m out with 90 m uncertainty: could well be inside
    await geo._presence_transition(r, "sam", 39.74082, -104.9903, t + 30, acc=90.0)
    assert world == []
    # The same spot, precisely: gone
    await geo._presence_transition(r, "sam", 39.74082, -104.9903, t + 60, acc=8.0)
    await geo._presence_transition(r, "sam", 39.74082, -104.9903, t + 60 + geo.DEPART_DWELL_S, acc=8.0)
    assert ("alex", "Sam left Home", "") in world


@pytest.mark.asyncio
async def test_a_zone_drawn_tighter_than_a_phone_can_resolve_does_not_flap(world):
    """A 40 m zone.home and an indoor fix 200 m out flapped "left Home" all day.

    The drawn radius is floored for the presence decision only, so an uncertain
    fix near a tight zone is not a departure; a genuinely distant one still is.
    """
    r = R()
    t = time.time()
    geo._zone_cache.update({"at": time.time(), "zones": [{**HOME, "radius": 40.0}, WORK]})
    try:
        await geo._presence_transition(r, "alex", 39.7392, -104.9903, t)          # home
        # 195 m out, and the phone admits 76 m of uncertainty: not a departure.
        await geo._presence_transition(r, "alex", 39.740955, -104.9903, t + 60, acc=76.0)
        assert world == []
        # A kilometre away, though, is a real departure.
        await geo._presence_transition(r, "alex", 39.7482, -104.9903, t + 120, acc=10.0)
        await geo._presence_transition(r, "alex", 39.7525, -104.9903, t + 120 + geo.DEPART_DWELL_S, acc=10.0)
        assert ("sam", "Alex left Home", "") in world
    finally:
        geo._zone_cache.update({"at": time.time(), "zones": [HOME, WORK]})


@pytest.mark.asyncio
async def test_a_tight_home_zone_does_not_flap_on_a_bad_fix(world):
    """``zone.home`` here is drawn 40 m across while an indoor fix can sit 200 m
    out, which flapped "left Home" / "arrived at Home" all day. A zone tighter
    than a phone can resolve is widened for the presence decision, so the same
    phone reads as home while a real trip away still counts."""
    r = R()
    t = time.time()
    geo._zone_cache.update({"at": time.time(), "zones": [{**HOME, "radius": 40.0}, WORK]})
    await geo._presence_transition(r, "sam", 39.7392, -104.9903, t)              # home
    # 195 m out with 76 m of uncertainty: still home, the zone is only 40 m wide
    await geo._presence_transition(r, "sam", 39.740952, -104.9903, t + 30, acc=76.0)
    assert world == []
    # 500 m out is a real departure, however tight the zone was drawn
    await geo._presence_transition(r, "sam", 39.743691, -104.9903, t + 60, acc=76.0)
    await geo._presence_transition(r, "sam", 39.743691, -104.9903, t + 60 + geo.DEPART_DWELL_S, acc=76.0)
    assert ("alex", "Sam left Home", "") in world


@pytest.mark.asyncio
async def test_the_old_switch_moves_to_the_family_presence_preference_once(monkeypatch):
    """Geo's own presence switch is gone: whoever had it off gets
    family_presence=false in identity, and the old entry is dropped only once
    identity took it."""
    r = R()
    await r.hset(geo.LEGACY_PRESENCE_ALERTS_KEY, "sam", "off")
    await r.hset(geo.LEGACY_PRESENCE_ALERTS_KEY, "kate", "off")
    await r.hset(geo.LEGACY_PRESENCE_ALERTS_KEY, "leo", "on")
    calls, status = [], {"sam": 200, "kate": 503}

    class Resp:
        def __init__(self, code):
            self.status = code

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class Client:
        def put(self, url, params=None, json=None, **kw):
            calls.append((url, params["username"], json))
            return Resp(status[params["username"]])

    monkeypatch.setattr(geo, "get_client", lambda: Client())
    assert await geo._migrate_presence_switches(r) == 1
    assert ("sam", {"family_presence": False}) in [(u, j) for _, u, j in calls]
    assert calls[0][0].endswith("/api/internal/push/preferences")
    assert r.h[geo.LEGACY_PRESENCE_ALERTS_KEY] == {"kate": "off"}, "kept until identity answers"
    status["kate"] = 200
    assert await geo._migrate_presence_switches(r) == 1
    assert r.h[geo.LEGACY_PRESENCE_ALERTS_KEY] == {}
    assert await geo._migrate_presence_switches(r) == 0


@pytest.mark.asyncio
async def test_the_same_notice_is_not_repeated_within_minutes(world):
    r = R()
    t = time.time()
    # Leave work, come back, leave again inside ten minutes: one notice.
    for dt, (lat, lon) in [(0, (39.8725, -105.2257)), (60, (39.8225, -105.1257)), (260, (39.8225, -105.1257)),
                           (320, (39.8725, -105.2257)), (450, (39.8725, -105.2257)),
                           (500, (39.8225, -105.1257)), (700, (39.8225, -105.1257))]:
        await geo._presence_transition(r, "alex", lat, lon, t + dt)
    departures = [s for s in world if s[1] == "Alex left Work"]
    assert len(departures) == 1


@pytest.mark.asyncio
async def test_presence_notices_are_family_presence_with_a_map_button(world):
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.8225, -105.1257, t)
    await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 600)
    await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 750)   # still there
    notice = world.payloads[0]
    assert notice["category"] == "family_presence" and notice["tag"].startswith("presence:zone.home:arrived:")
    assert notice["data"]["url"] == "/wander?person=sam"
    assert notice["actions"] == [{"label": "Map", "type": "view", "url": "/wander?person=sam"}]


@pytest.mark.asyncio
async def test_an_important_place_is_a_safety_notice_for_the_chosen_people(world, monkeypatch):
    async def tracked(r):
        return ["alex", "kate", "leo", "sam"]

    async def may_see(viewer, target):
        return True

    monkeypatch.setattr(geo, "_tracked_users", tracked)
    monkeypatch.setattr(geo, "_viewer_may_see", may_see)
    r = R()
    # Important, and who hears, are kept with the place on HomeHub.
    geo._zone_cache.update({"at": time.time(), "zones": [HOME, {**WORK, "important": True, "notify": ["sam", "kate"]}]})
    t = time.time()
    await geo._presence_transition(r, "leo", 39.8225, -105.1257, t)
    await geo._presence_transition(r, "leo", 39.8725, -105.2257, t + 60)
    await geo._presence_transition(r, "leo", 39.8725, -105.2257, t + 200)
    by_user = {n["user"]: n for n in world.payloads}
    assert by_user["sam"]["category"] == "family_safety" and by_user["sam"]["priority"] == 4
    assert by_user["kate"]["category"] == "family_safety"
    # Not chosen for the place: the ordinary arrival.
    assert by_user["alex"]["category"] == "family_presence"
    assert "leo" not in by_user


@pytest.mark.asyncio
async def test_an_important_place_is_family_safety_for_everyone_when_none_chosen(world):
    r = R()
    geo._zone_cache.update({"at": time.time(), "zones": [HOME, {**WORK, "important": True, "notify": []}]})
    t = time.time()
    await geo._presence_transition(r, "alex", 39.8725, -105.2257, t)
    await geo._presence_transition(r, "alex", 39.8225, -105.1257, t + 60)
    await geo._presence_transition(r, "alex", 39.8225, -105.1257, t + 60 + geo.DEPART_DWELL_S)
    assert [(n["user"], n["category"]) for n in world.payloads] == [("sam", "family_safety")]


@pytest.mark.asyncio
async def test_child_geofence_arrival_and_departure_alerts(world, monkeypatch):
    async def mock_children():
        return {
            "jordan": {
                "username": "jordan",
                "display_name": "Jordan",
                "parents": ["alex", "sam"],
                "geofence_alerts": {
                    "zone.work": {"arrive": True, "depart": True},
                },
            }
        }
    monkeypatch.setattr(geo, "_guardian_children_cached", mock_children)
    r = R()
    t = time.time()
    # Jordan starts outside
    await geo._presence_transition(r, "jordan", 39.8225, -105.1257, t)
    # Jordan arrives at zone.work
    await geo._presence_transition(r, "jordan", 39.8725, -105.2257, t + 60)
    await geo._presence_transition(r, "jordan", 39.8725, -105.2257, t + 200)
    by_user = {n["user"]: n for n in world.payloads}
    assert "alex" in by_user and "sam" in by_user
    assert by_user["alex"]["category"] == "family_safety"
    assert by_user["alex"]["title"] == "Jordan arrived at Work"
    assert by_user["alex"]["data"]["geofence"] is True

    # Jordan leaves zone.work
    world.payloads.clear()
    world.clear()
    await geo._presence_transition(r, "jordan", 39.8225, -105.1257, t + 320)
    await geo._presence_transition(r, "jordan", 39.8225, -105.1257, t + 320 + geo.DEPART_DWELL_S)
    by_user = {n["user"]: n for n in world.payloads}
    assert "alex" in by_user and "sam" in by_user
    assert by_user["alex"]["category"] == "family_safety"
    assert by_user["alex"]["title"] == "Jordan left Work"
    assert "Home in about 22 min by road" in by_user["alex"]["body"]



@pytest.mark.asyncio
async def test_a_parent_who_does_not_share_location_still_hears(world, monkeypatch):
    """Recipients were only people with a breadcrumb history; a parent whose
    phone does not run tracking never heard about anyone."""

    async def family(**_kw):
        return ["dana", "alex", "kate", "sam"]

    monkeypatch.setattr(geo.notify, "family", family)
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.8225, -105.1257, t)
    await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 600)
    await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 750)   # still there
    assert ("dana", "Sam arrived at Home", "") in world
    assert not any(user == "kate" for user, *_ in world)  # still not in the circle


@pytest.mark.asyncio
async def test_driving_past_a_place_does_not_say_you_arrived(world):
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.8225, -105.1257, t)
    # One fix inside Work at 30 mph, the next one already past it.
    assert await geo._presence_transition(r, "sam", 39.8725, -105.2257, t + 20, speed=13.0) == []
    assert await geo._presence_transition(r, "sam", 39.8825, -105.2457, t + 40, speed=13.0) == []
    assert world == []
    # The look two minutes later finds nothing pending.
    assert await geo._confirm_pending_arrival(r, "sam", "zone.work", t + 20, now=t + 200) is False
    assert world == []


@pytest.mark.asyncio
async def test_a_pending_arrival_is_not_counted_while_still_travelling(world):
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.8225, -105.1257, t)
    await geo._presence_transition(r, "sam", 39.8725, -105.2257, t + 20, speed=13.0)
    # Still inside 3 minutes later but moving at speed (a big place, a long road).
    assert await geo._presence_transition(r, "sam", 39.8730, -105.2262, t + 200, speed=12.0) == []
    assert world == []


@pytest.mark.asyncio
async def test_arriving_on_foot_counts_at_once(world):
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.8225, -105.1257, t)
    events = await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 600, speed=0.4, activity="still")
    assert [e["kind"] for e in events] == ["arrived"]
    assert ("alex", "Sam arrived at Home", "") in world


@pytest.mark.asyncio
async def test_a_phone_that_goes_quiet_after_arriving_is_counted_by_the_later_look(world):
    r = R()
    t = time.time()
    await geo._presence_transition(r, "sam", 39.8225, -105.1257, t)
    await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 600)
    assert world == [] and len(world.later) == 1
    # Too soon: still pending.
    assert await geo._confirm_pending_arrival(r, "sam", "zone.home", t + 600, now=t + 650) is False
    assert await geo._confirm_pending_arrival(r, "sam", "zone.home", t + 600, now=t + 730) is True
    assert ("alex", "Sam arrived at Home", "") in world
    # Counted once: the next fix at home is no change.
    world.clear()
    assert await geo._presence_transition(r, "sam", 39.7393, -104.9903, t + 900) == []
    assert world == []


def _active_trip(user, start):
    return json.dumps({
        "id": f"trip_{user}_{int(start)}",
        "user_id": user,
        "user_name": user.title(),
        "start_time": start,
        "last_moving_time": start + 600,
        "last_point_time": start + 600,
        "start_location": {"name": "Work", "latitude": 39.8725, "longitude": -105.2257},
        "end_location": {"name": "Home", "latitude": 39.7392, "longitude": -104.9903},
        "distance_miles": 14.2,
        "status": "in_progress",
        "vehicle_name": None,
    })


async def _drive_home_arrive(r, person, t):
    await geo._presence_transition(r, person, 39.8225, -105.1257, t)             # away, silent
    await geo._presence_transition(r, person, 39.7393, -104.9903, t + 600)   # home
    await geo._presence_transition(r, person, 39.7393, -104.9903, t + 750)   # still home


@pytest.mark.asyncio
async def test_a_shared_drive_does_not_notify_each_traveler(world):
    """Two people on the same drive home: nobody gets an arrival notice for
    the person they rode with."""
    r = R()
    t = time.time()
    for user in ("alex", "sam"):
        r.kv[f"geo:active_trip:{user}"] = _active_trip(user, t - 1800)
    await _drive_home_arrive(r, "alex", t)
    assert world == []


@pytest.mark.asyncio
async def test_a_solo_drive_still_notifies_the_family(world):
    r = R()
    t = time.time()
    r.kv["geo:active_trip:alex"] = _active_trip("alex", t - 1800)   # sam not driving
    await _drive_home_arrive(r, "alex", t)
    assert ("sam", "Alex arrived at Home", "") in world


@pytest.mark.asyncio
async def test_a_shared_drive_whose_trip_already_finalized_still_suppresses(world):
    r = R()
    t = time.time()
    mine = json.loads(_active_trip("alex", t - 1800))
    theirs = json.loads(_active_trip("sam", t - 1790))
    for trip in (mine, theirs):
        trip.pop("last_moving_time")
        trip.pop("last_point_time")
        trip["end_time"] = trip["start_time"] + 600
        trip["status"] = "completed"
    for trip in (mine, theirs):
        r.kv[f"geo:trip:{trip['id']}"] = json.dumps(trip)
        await r.zadd(f"geo:trips:user:{trip['user_id']}", {trip["id"]: trip["start_time"]})
        await r.zadd("geo:trips:all", {trip["id"]: trip["start_time"]})
    await _drive_home_arrive(r, "alex", t)
    assert ("sam", "Alex arrived at Home", "") not in world


@pytest.mark.asyncio
async def test_a_phantom_trip_while_the_phone_sits_at_home_says_nothing(world):
    """Jordan's phone, on the nightstand overnight, "drove" 1 km east in 48 s
    (the fused provider extrapolating, accuracy growing 40 -> 93 m) and was
    back home 2.5 minutes later; it did that 27 times in one night, and each
    told the family he had left. Leaving now takes staying out."""
    r = R()
    t = time.time()
    await geo._presence_transition(r, "jordan", 39.7392, -104.9903, t)                       # home
    for i, (lon, acc) in enumerate([(-104.9878, 40.0), (-104.9851, 52.0), (-104.9826, 64.0), (-104.9804, 93.0)]):
        assert await geo._presence_transition(r, "jordan", 39.7372, lon, t + 16 * (i + 1), acc=acc, speed=20.0) == []
    # Back home 2.5 minutes on: it never left.
    assert await geo._presence_transition(r, "jordan", 39.7392, -104.9903, t + 150, acc=15.0) == []
    # Even a later stray fix outside starts afresh rather than counting the old one.
    assert await geo._presence_transition(r, "jordan", 39.7372, -104.9878, t + 400, acc=20.0) == []
    assert world == []


@pytest.mark.asyncio
async def test_a_phantom_followed_by_silence_is_still_not_a_departure(world):
    """05:29 the phone "drove" 1 km out, then sent nothing for 2.5 minutes and
    came back home. The silence is not proof of a trip; only a fix still
    outside after the dwell is."""
    r = R()
    t = time.time()
    await geo._presence_transition(r, "jordan", 39.7392, -104.9903, t)                       # home
    await geo._presence_transition(r, "jordan", 39.7350, -104.9804, t + 48, acc=93.0, speed=17.0)
    assert await geo._presence_transition(r, "jordan", 39.7391, -104.9900, t + 200, acc=15.0) == []
    assert world == []


# --- Co-traveler detection -------------------------------------------------

def _trip(user, start, *, end=None, end_loc=None, bt_vehicle=None):
    end = start + 1800 if end is None else end
    trip = {
        "id": f"trip_{user}_{int(start)}",
        "user_id": user,
        "user_name": user.title(),
        "start_time": start,
        "end_time": end,
        "last_moving_time": end,
        "last_point_time": end,
        "start_location": {"name": "Work", "latitude": 39.8725, "longitude": -105.2257},
        "end_location": end_loc or {"name": "Home", "latitude": 39.7392, "longitude": -104.9903},
        "distance_miles": 14.2,
        "status": "in_progress",
    }
    if bt_vehicle:
        trip["bt_vehicle_id"] = bt_vehicle
    return trip


def _fix(r, user, lat, lon, t):
    r.z.setdefault(f"geo:history:{user}", {})[json.dumps({"lat": lat, "lon": lon, "t": t})] = t


@pytest.mark.asyncio
async def test_active_trips_with_offset_gps_are_the_same_drive(world, monkeypatch):
    """Two phones report their end points 30-60 s apart at highway speed, so
    the recorded end locations are ~1.2 km apart even though the trip started
    together. They are still one drive."""
    async def tracked(r):
        return ["alex", "jordan", "sam"]
    monkeypatch.setattr(geo, "_tracked_users", tracked)

    r = R()
    t = time.time()
    home = {"name": "Home", "latitude": 39.7392, "longitude": -104.9903}
    drift = {"name": "Location (39.7500, -104.9903)", "latitude": 39.7500, "longitude": -104.9903}
    for user, start, end, loc in (
        ("alex", t - 1800, t - 200, home),
        ("jordan", t - 1790, t - 50, drift),
    ):
        r.kv[f"geo:active_trip:{user}"] = json.dumps(_trip(user, start, end=end, end_loc=loc))

    assert "jordan" in await geo._co_travelers(r, "alex")
    assert "alex" in await geo._co_travelers(r, "jordan")

    await geo._notify_presence(r, "alex", "departed", WORK, now=t)
    await geo._notify_presence(r, "alex", "arrived", HOME, now=t)
    assert not any(user == "jordan" for user, *_ in world)
    assert ("sam", "Alex arrived at Home", "") in world


@pytest.mark.asyncio
async def test_trips_in_the_same_bluetooth_vehicle_are_one_drive(world):
    r = R()
    t = time.time()
    drift = {"name": "Location (39.7500, -104.9903)", "latitude": 39.7500, "longitude": -104.9903}
    r.kv["geo:active_trip:alex"] = json.dumps(_trip("alex", t - 1800, end=t - 200, bt_vehicle="car-1"))
    r.kv["geo:active_trip:jordan"] = json.dumps(
        _trip("jordan", t - 1790, end=t - 50, end_loc=drift, bt_vehicle="car-1"),
    )
    assert "jordan" in await geo._co_travelers(r, "alex")
    assert "alex" in await geo._co_travelers(r, "jordan")


@pytest.mark.asyncio
async def test_bluetooth_close_trips_are_one_drive(world, monkeypatch):
    r = R()
    t = time.time()
    drift = {"name": "Location (39.7500, -104.9903)", "latitude": 39.7500, "longitude": -104.9903}
    r.kv["geo:active_trip:alex"] = json.dumps(_trip("alex", t - 1800, end=t - 200))
    r.kv["geo:active_trip:jordan"] = json.dumps(_trip("jordan", t - 1790, end=t - 50, end_loc=drift))
    events = [{
        "observer": "alex", "person": "jordan", "band": "next_to",
        "first_seen": t - 1700, "last_seen": t - 300, "samples": 12,
    }]

    async def proximity_events(r, users, lo, hi):
        return events
    monkeypatch.setattr(geo, "_proximity_events", proximity_events)

    assert "jordan" in await geo._co_travelers(r, "alex")


@pytest.mark.asyncio
async def test_departing_work_together_before_trips_start(world, monkeypatch):
    """Two phones leave Work together before either trip is recorded; the
    companion is not told about the departure they just shared, while someone
    far away is."""
    async def tracked(r):
        return ["alex", "jordan", "sam"]
    monkeypatch.setattr(geo, "_tracked_users", tracked)

    r = R()
    t = time.time()
    _fix(r, "alex", 39.8705, -105.2257, t)
    _fix(r, "jordan", 39.8696, -105.2257, t - 10)
    _fix(r, "sam", 39.7392, -104.9903, t)

    await geo._notify_presence(r, "alex", "departed", WORK, now=t)

    assert not any(user == "jordan" for user, *_ in world)
    assert ("sam", "Alex left Work", "Home in about 22 min by road.") in world


@pytest.mark.asyncio
async def test_someone_still_inside_work_still_hears_the_departure(world, monkeypatch):
    """Alex leaves, Jordan is still sitting inside Work (and their phones are
    close because they are in the same building): Jordan must still hear that
    Alex left."""
    async def tracked(r):
        return ["alex", "jordan", "sam"]
    monkeypatch.setattr(geo, "_tracked_users", tracked)
    r = R()
    t = time.time()
    _fix(r, "alex", 39.8705, -105.2257, t)
    _fix(r, "jordan", 39.8725, -105.2257, t)
    r.kv["geo:zone_state:jordan"] = json.dumps({"zone": "zone.work", "t": t})

    async def proximity_events(r, users, lo, hi):
        return [{
            "observer": "jordan", "person": "alex", "band": "same_room",
            "first_seen": t - 60, "last_seen": t, "samples": 8,
        }]
    monkeypatch.setattr(geo, "_proximity_events", proximity_events)

    await geo._notify_presence(r, "alex", "departed", WORK, now=t)

    assert ("jordan", "Alex left Work", "Home in about 22 min by road.") in world


@pytest.mark.asyncio
async def test_someone_already_home_still_hears_an_arrival(world, monkeypatch):
    """Jordan is already sitting at Home when Alex arrives after a solo drive.
    Their phones are naturally close and share the same GPS area, but Jordan
    must still get the arrival notice."""
    async def tracked(r):
        return ["alex", "jordan", "sam"]
    monkeypatch.setattr(geo, "_tracked_users", tracked)
    r = R()
    t = time.time()
    _fix(r, "jordan", 39.7392, -104.9903, t)
    r.kv["geo:zone_state:jordan"] = json.dumps({"zone": "zone.home", "t": t - 3600})

    async def proximity_events(r, users, lo, hi):
        return [{
            "observer": "jordan", "person": "alex", "band": "next_to",
            "first_seen": t - 30, "last_seen": t, "samples": 10,
        }]
    monkeypatch.setattr(geo, "_proximity_events", proximity_events)

    await geo._notify_presence(r, "alex", "arrived", HOME, now=t)

    assert ("jordan", "Alex arrived at Home", "") in world


@pytest.mark.asyncio
async def test_two_people_arriving_together_do_not_notify_each_other(world, monkeypatch):
    async def tracked(r):
        return ["alex", "jordan", "sam", "dana"]
    monkeypatch.setattr(geo, "_tracked_users", tracked)
    r = R()
    t = time.time()
    for user in ("alex", "jordan"):
        r.kv[f"geo:active_trip:{user}"] = json.dumps(_trip(user, t - 1800, end=t - 200))

    await geo._notify_presence(r, "alex", "arrived", HOME, now=t)
    await geo._notify_presence(r, "jordan", "arrived", HOME, now=t)

    assert not any(user in ("alex", "jordan") for user, *_ in world)
    assert ("dana", "Alex arrived at Home", "") in world
    assert ("dana", "Jordan arrived at Home", "") in world
    assert ("sam", "Alex arrived at Home", "") in world


@pytest.mark.asyncio
async def test_the_proximity_key_hash_is_never_a_candidate_person(world):
    """``geo:proximity:keys`` is a Redis hash of the household keys, not a
    user's sightings sorted set. Treating it as a person adds a fake "keys"
    candidate and every presence event then hits WRONGTYPE on it."""
    r = R()
    r.kv["geo:proximity:keys"] = "not-a-user-sorted-set"
    r.h["geo:proximity:keys"] = {"key": "abc", "created_at": "1"}
    r.kv["geo:proximity:jordan"] = "[]"

    candidates = await geo._presence_other_candidates(r, "alex", None)

    assert "keys" not in candidates
    assert "jordan" in candidates
    assert "alex" not in candidates


@pytest.mark.parametrize("same_vehicle", [False, True])
@pytest.mark.asyncio
async def test_a_finalized_trip_and_a_live_trip_are_one_drive(world, same_vehicle):
    """At arrival one phone's trip finalizes into ``geo:trips:all`` while the
    other's is still in ``geo:active_trip:*``; their GPS end points drifted
    apart (or they share a Bluetooth vehicle). They are still one drive, and
    the live phone must treat the finished one as a co-traveler."""
    r = R()
    t = time.time()
    home = {"name": "Home", "latitude": 39.7392, "longitude": -104.9903}
    drift = {"name": "Location (39.7500, -104.9903)", "latitude": 39.7500, "longitude": -104.9903}

    live = _trip("sam", t - 1790, end=t - 50, end_loc=drift)
    r.kv["geo:active_trip:sam"] = json.dumps(live)
    done = _trip("alex", t - 1800, end=t - 200, end_loc=home)
    done["status"] = "completed"
    if same_vehicle:
        live["bt_vehicle_id"] = "car-1"
        done["bt_vehicle_id"] = "car-1"
        r.kv["geo:active_trip:sam"] = json.dumps(live)
    r.kv[f"geo:trip:{done['id']}"] = json.dumps(done)
    await r.zadd("geo:trips:all", {done["id"]: done["start_time"]})

    assert "alex" in await geo._co_travelers(r, "sam")


@pytest.mark.asyncio
async def test_a_stale_bluetooth_sighting_before_a_departure_does_not_hide_it(world, monkeypatch):
    """Jordan stayed at Home. Their phone saw Alex seven minutes before Alex
    left (same house), and Jordan has no zone_state yet. The old sighting must
    not suppress the departure notice; Jordan's fresh fix at Home proves they
    stayed behind."""
    async def tracked(r):
        return ["alex", "jordan", "sam"]
    monkeypatch.setattr(geo, "_tracked_users", tracked)

    r = R()
    t = time.time()
    _fix(r, "alex", 39.7500, -104.9800, t)       # Alex has already driven off
    _fix(r, "jordan", 39.7392, -104.9903, t)     # Jordan is still at Home
    # Deliberately no geo:zone_state:jordan.

    async def proximity_events(r, users, lo, hi):
        return [{
            "observer": "jordan", "person": "alex", "band": "same_room",
            "first_seen": t - 430, "last_seen": t - 420, "samples": 6,
        }]
    monkeypatch.setattr(geo, "_proximity_events", proximity_events)

    await geo._notify_presence(r, "alex", "departed", HOME, now=t)

    assert ("jordan", "Alex left Home", "") in world
    assert ("sam", "Alex left Home", "") in world


@pytest.mark.asyncio
async def test_a_departure_only_counts_bluetooth_after_the_dwell(monkeypatch):
    """A seven-minute-old sighting is outside the departure dwell window, so
    it cannot make two people count as travelling together now."""
    r = R()
    t = time.time()

    async def proximity_events(r, users, lo, hi):
        return [{
            "observer": "jordan", "person": "alex", "band": "same_room",
            "first_seen": t - 430, "last_seen": t - 420, "samples": 4,
        }]
    monkeypatch.setattr(geo, "_proximity_events", proximity_events)

    assert await geo._close_others_now(
        r, "alex", {"jordan"}, t, window_s=geo.DEPART_DWELL_S,
    ) == set()
    assert await geo._close_others_now(
        r, "alex", {"jordan"}, t, window_s=geo.proximity.NEAR_NOW_S,
    ) == {"jordan"}
