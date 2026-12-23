"""The gateway's phone notices: chat, jobs, Raven, app updates and the family
safety buttons (docs/PUSH.md, Senders)."""
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services.common import notify
from services.gateway import chat_notify, family_safety, notices, push_callbacks, raven_approval


class _Resp:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Redis:
    def __init__(self):
        self.h, self.s = {}, {}

    async def hset(self, key, field, value):
        self.h.setdefault(key, {})[field] = value

    async def hdel(self, key, field):
        self.h.get(key, {}).pop(field, None)

    async def hgetall(self, key):
        return dict(self.h.get(key, {}))

    async def sadd(self, key, value):
        members = self.s.setdefault(key, set())
        if value in members:
            return 0
        members.add(value)
        return 1

    # Strings with a TTL, enough for SET NX EX cooldowns.
    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.s:
            return None
        self.s[key] = (value, ex)
        return True

    async def get(self, key):
        found = self.s.get(key)
        return found[0] if isinstance(found, tuple) else None

    async def ttl(self, key):
        return self.s[key][1] if key in self.s else -2

    async def delete(self, key):
        self.s.pop(key, None)

    # Lists, for the crash reports.
    async def lpush(self, key, value):
        self.h.setdefault(key, [])
        self.h[key].insert(0, value)

    async def ltrim(self, key, start, end):
        self.h[key] = self.h.get(key, [])[start:end + 1]

    async def lrange(self, key, start, end):
        return list(self.h.get(key, [])[start:end + 1])


@pytest.fixture
def sent(monkeypatch):
    out = []

    async def send(payload, **kw):
        out.append(payload)
        return True

    async def family(**kw):
        return ["alex", "leo", "sam"]

    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(notify, "family", family)
    return out


# --------------------------------------------------------------------- chat


def test_a_chat_notice_has_its_category_tag_and_buttons():
    conv = {"token": "fam", "display_name": "Rivera Family", "type": 2, "last_message_id": 7,
            "last_message": "Dinner at 6", "last_message_actor": "Sam", "last_message_actor_id": "sam",
            "unread_messages": 1}
    notice = chat_notify.notice_for(conv, "alex", "alex")
    assert notice["user"] == "alex" and notice["category"] == "chat" and notice["kind"] == "chat"
    assert notice["tag"] == "chat:fam" and notice["once"] == "chat:fam:7"
    assert notice["actions"] == [
        {"label": "Reply", "type": "reply", "callback": "chat_reply", "params": {"token": "fam"}},
        {"label": "Open", "type": "view", "url": "/family?chat=fam&focus=msg-7"},
    ]


# -------------------------------------------------------------------- songs


async def test_a_finished_song_is_announced_once_and_forgotten(sent, monkeypatch):
    monkeypatch.setattr(notices, "ALPACA_AUDIO_URL", "http://audio")
    r = _Redis()
    await notices.song_started("aaa111", "leo", "a song about dogs", r)
    await notices.song_started("bbb222", "leo", "still going", r)
    await notices.song_started("ccc333", "leo", "broken", r)
    states = {"aaa111": "done", "bbb222": "running", "ccc333": "error"}

    class Client:
        def get(self, url, **kw):
            return _Resp(200, {"id": url.rsplit("/", 1)[-1], "status": states[url.rsplit("/", 1)[-1]]})

    assert await notices.check_songs_once(r, Client()) == 1
    notice = sent[0]
    assert notice["user"] == "leo" and notice["category"] == "jobs"
    assert "expires in 30 minutes" in notice["body"]
    assert notice["data"]["url"] == "/family?tab=create" and notice["once"] == "song:aaa111"
    assert list(r.h[notices.PENDING_SONGS_KEY]) == ["bbb222"], "done and failed songs are dropped"


async def test_a_song_waits_while_telemetry_or_the_audio_server_is_down(monkeypatch):
    monkeypatch.setattr(notices, "ALPACA_AUDIO_URL", "http://audio")
    r = _Redis()
    await notices.song_started("aaa111", "leo", "dogs", r)

    async def refused(payload, **kw):
        return False

    monkeypatch.setattr(notify, "send", refused)

    class Done:
        def get(self, url, **kw):
            return _Resp(200, {"status": "done"})

    class Down:
        def get(self, url, **kw):
            return _Resp(502, None)

    assert await notices.check_songs_once(r, Done()) == 0
    assert await notices.check_songs_once(r, Down()) == 0
    assert "aaa111" in r.h[notices.PENDING_SONGS_KEY]


# ----------------------------------------------------------------- pictures


async def test_an_improved_picture_tells_who_asked(sent):
    assert await notices.picture_ready("leo")
    assert sent[0]["user"] == "leo" and sent[0]["category"] == "jobs"
    assert sent[0]["actions"] == [{"label": "Open", "type": "view", "url": "/family?tab=create"}]


# --------------------------------------------------------------- find phone


async def test_find_phone_is_urgent_and_asks_the_phone_to_ring(sent):
    assert await notices.find_phone("leo")
    notice = sent[0]
    assert notice["user"] == "leo" and notice["category"] == "family_safety"
    assert notice["priority"] == 5 and notice["kind"] == "find_phone"
    assert notice["tag"] == "find_phone" and notice["data"]["find_phone"] is True
    assert notice["title"] == "Find my phone"


# -------------------------------------------------------------- app updates


async def test_a_new_apk_is_recorded_not_announced_to_everyone(sent):
    """Every UI push publishes an APK; telling the whole family each time sent
    several notices a day to phones already up to date. The build is recorded
    for telemetry's missed-update reminder instead."""
    r = _Redis()
    assert await notices.app_update_published(412, "2.4.1", "Faster maps", r) is True
    assert await notices.app_update_published(412, "2.4.1", "Faster maps", r) is False
    assert sent == []
    latest = json.loads(await r.get(notices.LATEST_APK_KEY))
    assert latest["version_code"] == 412 and latest["version_name"] == "2.4.1" and latest["notes"] == "Faster maps"


async def test_an_older_build_published_late_does_not_replace_the_newest(sent):
    r = _Redis()
    await notices.app_update_published(413, "2.4.1", "Android build 31ccc366", r)
    assert await notices.app_update_published(410, "2.4.0", "Old", r) is False
    latest = json.loads(await r.get(notices.LATEST_APK_KEY))
    assert latest["version_code"] == 413
    assert latest["notes"] == ""  # CI's placeholder is not shown as the update's notes


# -------------------------------------------------------------------- raven


async def test_a_finished_mission_tells_its_owner_with_a_summary(sent):
    await notices.mission_finished("sam", 42, "completed", "Built the site.\n\nAll tests pass.", "ws1")
    notice = sent[0]
    assert notice["category"] == "raven" and notice["title"] == "Mission #42 finished"
    assert notice["body"] == "Built the site. All tests pass."
    assert notice["data"]["url"] == "/workspaces?select=ws1"
    assert not await notices.mission_finished("", 43, "failed", "x", None)


async def test_a_mission_waiting_for_approval_goes_to_admins_with_both_buttons(sent):
    await notices.mission_needs_approval({"id": 9, "target_container": "geo", "error_summary": "Detected 12 errors."})
    notice = sent[0]
    assert notice["user"] == "@admins" and notice["category"] == "raven"
    assert [a.get("callback") for a in notice["actions"][:2]] == ["raven_approve", "raven_reject"]
    assert notice["actions"][0]["params"] == {"mission_id": 9}
    assert notice["audience"] == "parents"


def test_mission_notices_skip_the_system_account():
    from services.gateway.background_worker import _mission_owner

    assert _mission_owner({"creds": {"user": "sam"}}) == "sam"
    assert _mission_owner({"creds": {"user": "default"}}) == ""
    assert _mission_owner({}) == ""


@pytest.fixture
def missions(monkeypatch):
    """A fake identity for missions: GET, the conditional transition, DELETE."""
    store = {7: {"id": 7, "status": "pending", "user_id": None, "mission_type": "admin_fix"}}
    deleted, dispatched = [], []

    class Client:
        def get(self, url, **kw):
            mission = store.get(int(url.rsplit("/", 1)[-1]))
            return _Resp(200 if mission else 404, mission)

        def post(self, url, json=None, **kw):
            mission = store.get(int(url.rsplit("/", 2)[-2]))
            if mission is None:
                return _Resp(404, {"detail": "Mission not found"})
            if mission["status"] != json["from_status"]:
                return _Resp(409, {"detail": f"Mission #{mission['id']} is already {mission['status']}"})
            mission["status"] = json["to_status"]
            return _Resp(200, {"status": "SUCCESS"})

        def delete(self, url, **kw):
            deleted.append(int(url.rsplit("/", 1)[-1]))
            return _Resp(200, {})

    async def dispatch(mission_id, creds):
        dispatched.append((mission_id, creds["user"]))
        return {"status": "SUCCESS", "message": "Mission dispatched."}

    from services.gateway import main

    monkeypatch.setattr(raven_approval, "get_client", lambda: Client())
    monkeypatch.setattr(main, "dispatch_admin_mission", dispatch)
    return store, deleted, dispatched


ADMIN = {"user": "alex", "id": 1, "is_admin": True}


def test_the_raven_buttons_are_registered():
    assert {"raven_approve", "raven_reject"} <= set(push_callbacks.PUSH_CALLBACKS)


async def test_an_admin_approves_or_rejects_a_waiting_mission(missions):
    store, deleted, dispatched = missions
    assert (await raven_approval.approve(ADMIN, {"mission_id": 7}))["status"] == "SUCCESS"
    assert dispatched == [(7, "alex")] and store[7]["status"] == "queued"
    store[8] = {"id": 8, "status": "pending", "user_id": 5}
    assert (await raven_approval.reject(ADMIN, {"mission_id": "8"}))["status"] == "SUCCESS"
    assert deleted == [8]


async def test_only_an_admin_may_act_even_on_their_own_mission(missions):
    """As Execute in Raven Ops: the owner of a mission is not enough."""
    store, deleted, dispatched = missions
    store[8] = {"id": 8, "status": "pending", "user_id": 5, "mission_type": "user"}
    leo = {"user": "leo", "id": 5, "is_admin": False}
    for act in (raven_approval.approve, raven_approval.reject):
        with pytest.raises(HTTPException) as e:
            await act(leo, {"mission_id": 8})
        assert e.value.status_code == 403
    assert deleted == [] and dispatched == [] and store[8]["status"] == "pending"


async def test_only_while_it_waits(missions):
    store, _, dispatched = missions
    store[7]["status"] = "queued"
    with pytest.raises(HTTPException) as e:
        await raven_approval.approve(ADMIN, {"mission_id": 7})
    assert e.value.status_code == 409
    assert dispatched == []


async def test_a_mission_waits_for_the_one_it_depends_on(missions):
    store, _, dispatched = missions
    store[7]["depends_on_mission_id"] = 6
    store[6] = {"id": 6, "status": "executing"}
    with pytest.raises(HTTPException) as e:
        await raven_approval.approve(ADMIN, {"mission_id": 7})
    assert e.value.status_code == 409 and "#6" in e.value.detail
    del store[6]
    with pytest.raises(HTTPException):
        await raven_approval.approve(ADMIN, {"mission_id": 7})
    assert dispatched == [] and store[7]["status"] == "pending"
    store[6] = {"id": 6, "status": "completed"}
    await raven_approval.approve(ADMIN, {"mission_id": 7})
    assert dispatched == [(7, "alex")]


async def test_two_taps_enqueue_once(missions, monkeypatch):
    """Both taps read ``pending``; only the first claims it in identity."""
    import asyncio

    _, _, dispatched = missions
    real = raven_approval._waiting_mission

    async def both_see_it_waiting(creds, params):
        mission = dict(await real(creds, params))
        await asyncio.sleep(0)
        return mission

    monkeypatch.setattr(raven_approval, "_waiting_mission", both_see_it_waiting)
    results = await asyncio.gather(raven_approval.approve(ADMIN, {"mission_id": 7}),
                                   raven_approval.approve(ADMIN, {"mission_id": 7}),
                                   return_exceptions=True)

    assert dispatched == [(7, "alex")]
    assert sum(isinstance(r, HTTPException) and r.status_code == 409 for r in results) == 1


async def test_a_failed_dispatch_puts_the_mission_back(missions, monkeypatch):
    store, _, _ = missions
    from services.gateway import main

    async def broken(mission_id, creds):
        raise RuntimeError("queue down")

    monkeypatch.setattr(main, "dispatch_admin_mission", broken)
    with pytest.raises(RuntimeError):
        await raven_approval.approve(ADMIN, {"mission_id": 7})
    assert store[7]["status"] == "pending"


# ------------------------------------------------------------ family safety


@pytest.fixture
def safety_client(sent, monkeypatch):
    from contextlib import asynccontextmanager

    from services.gateway import main

    async def caller(request):
        return "leo"

    who = {"creds": {"user": "alex", "id": 1, "is_admin": True}}

    async def identity(request, body=None):
        return who["creds"]

    redis = _Redis()

    @asynccontextmanager
    async def shared_redis(r=None):
        yield redis

    answers = {}

    class Client:
        def get(self, url, **kw):
            for part, body in answers.items():
                if part in url:
                    return _Resp(200, body)
            return _Resp(404, None)

        def put(self, url, json=None, **kw):
            answers["put"] = (url, json)
            return _Resp(200, {"zone": "zone.school", **json})

    monkeypatch.setattr(main, "_require_authenticated", caller)
    monkeypatch.setattr(main, "_resolve_identity_from_request", identity)
    monkeypatch.setattr(notices, "_redis", shared_redis)
    monkeypatch.setattr(family_safety, "get_client", lambda: Client())
    # Mock _my_parents to return alex as the parent of leo
    async def mock_my_parents(user: str) -> tuple[list[str], str]:
        if user == "leo":
            return (["alex"], "Leo")
        return ([], user)
    monkeypatch.setattr(main, "_my_parents", mock_my_parents)
    answers["who"] = who
    # Everyone carries a phone unless a test says otherwise (identity's owned-devices).
    answers["/owned-devices/"] = {"details": [{"kind": "phone"}, {"kind": "tablet", "revoked": True}]}
    return TestClient(main.app), answers


def test_on_my_way_tells_everyone_else_with_the_drive_time(safety_client, sent):
    client, answers = safety_client
    answers["/eta"] = {"arrived": False, "duration_s": 1260, "eta": 1}
    body = client.post("/api/family/on-my-way").json()
    assert body["sent"] == 2 and body["eta_s"] == 1260
    assert {n["user"] for n in sent} == {"alex", "sam"}
    assert sent[0]["category"] == "family_safety" and sent[0]["body"] == "Home in about 21 min by road."


def test_on_my_way_without_a_position_still_goes_out(safety_client, sent):
    client, _ = safety_client
    assert client.post("/api/family/on-my-way").json()["sent"] == 2
    assert sent[0]["title"] == "Leo is on the way home" and sent[0]["body"] == "No drive time yet."


def test_sos_must_be_confirmed(safety_client, sent):
    client, _ = safety_client
    assert client.post("/api/family/sos", json={}).status_code == 422
    assert client.post("/api/family/sos", json={"confirm": "yes"}).status_code == 422
    assert sent == []


def test_sos_is_urgent_and_carries_the_last_position(safety_client, sent):
    import time

    client, answers = safety_client
    answers["/location"] = {"latitude": 40.0484, "longitude": -105.574, "timestamp": time.time() - 120}
    body = client.post("/api/family/sos", json={"confirm": True}).json()
    assert body == {"status": "SUCCESS", "sent": 1, "parents": 1, "located": True}
    notice = sent[0]
    assert notice["priority"] == 5 and notice["category"] == "family_safety"
    assert notice["title"] == "SOS from Leo"
    assert "Last seen 2 min ago at 40.04840, -105.57400" in notice["body"]
    assert notice["actions"][1]["url"].startswith("https://www.openstreetmap.org/?mlat=40.04840")
    assert notice["audience"] == "parents"
    assert notice["user"] == "alex"


def test_sos_text_without_a_position_or_with_an_old_one():
    assert family_safety.sos_text("Leo", None, 1000.0) == ("SOS from Leo", "Leo needs help. No position is known.", None)
    _, body, _ = family_safety.sos_text("Leo", {"latitude": 1, "longitude": 2, "timestamp": 0}, 7200.0)
    assert "2 h ago (may be out of date)" in body


def test_find_phone_rings_the_authenticated_person(safety_client, sent):
    client, _ = safety_client
    assert client.post("/api/phone/find").json() == {
        "status": "SUCCESS", "message": "Your phone is ringing."}
    assert len(sent) == 1 and sent[0]["user"] == "leo"
    assert sent[0]["kind"] == "find_phone" and sent[0]["priority"] == 5


def test_find_phone_says_so_when_the_phone_cannot_be_reached(safety_client, monkeypatch):
    client, _ = safety_client

    async def refused(payload, **kw):
        return False

    monkeypatch.setattr(notify, "send", refused)
    resp = client.post("/api/phone/find")
    assert resp.status_code == 502 and resp.json()["detail"] == "Could not reach your phone"


def _allow_raw(monkeypatch):
    from services.gateway import main

    async def allowed(request, subject):
        return True

    monkeypatch.setattr(main, "_raw_data_access", allowed)


def test_a_parent_can_ring_a_childs_phone(safety_client, sent, monkeypatch):
    _allow_raw(monkeypatch)
    client, _ = safety_client
    assert client.post("/api/guardian/find-phone/kiddo").json() == {
        "status": "SUCCESS", "message": "The phone is ringing."}
    assert len(sent) == 1 and sent[0]["user"] == "kiddo"
    assert sent[0]["kind"] == "find_phone" and sent[0]["priority"] == 5


def test_a_tablet_is_rung_as_a_tablet(safety_client, sent, monkeypatch):
    _allow_raw(monkeypatch)
    client, answers = safety_client
    answers["/owned-devices/"] = {"details": [{"kind": "tablet"}]}
    assert client.post("/api/guardian/find-phone/kiddo").json() == {
        "status": "SUCCESS", "message": "The tablet is ringing."}
    assert sent[0]["title"] == "Find my tablet" and sent[0]["body"] == "Your tablet is ringing."
    assert client.post("/api/guardian/find-phone/kiddo").json()["detail"].startswith("That tablet is already ringing.")
    # Nothing known about the member's devices: neither word is guessed.
    answers.pop("/owned-devices/")
    assert client.post("/api/phone/find").json()["message"] == "Your device is ringing."


def test_crash_and_check_in_name_the_device(safety_client, sent):
    client, answers = safety_client
    answers["/owned-devices/"] = {"details": [{"kind": "tablet"}]}
    assert client.post("/api/family/check-in", json={}).json()["detail"] == (
        "Your tablet could not tell where you are, so nothing was sent")
    _, body, _ = family_safety.crash_text("Jordan", True, None, None, 0.0, "tablet")
    assert body.startswith("Jordan's tablet detected a possible crash")


def test_ringing_is_refused_when_the_visibility_rule_says_no(safety_client, sent, monkeypatch):
    from services.gateway import main

    async def refused(request, subject):
        raise HTTPException(status_code=403, detail="Only a parent can see this")

    monkeypatch.setattr(main, "_raw_data_access", refused)
    client, _ = safety_client
    assert client.post("/api/guardian/find-phone/kiddo").status_code == 403
    assert sent == []


def test_ringing_waits_between_sends(safety_client, sent, monkeypatch):
    _allow_raw(monkeypatch)
    client, _ = safety_client
    assert client.post("/api/guardian/find-phone/kiddo").status_code == 200
    again = client.post("/api/guardian/find-phone/kiddo")
    assert again.status_code == 429 and again.headers["Retry-After"] == "30"
    assert again.json()["detail"].startswith("That phone is already ringing.")
    assert len(sent) == 1  # the second ring never reached the phone


def test_ringing_says_so_when_the_phone_cannot_be_reached(safety_client, monkeypatch):
    _allow_raw(monkeypatch)

    async def refused(payload, **kw):
        return False

    monkeypatch.setattr(notify, "send", refused)
    client, _ = safety_client
    resp = client.post("/api/guardian/find-phone/kiddo")
    assert resp.status_code == 502 and resp.json()["detail"] == "Could not reach that phone"



def test_sos_and_on_my_way_wait_between_sends(safety_client, sent):
    """One SOS a minute and one On my way every five minutes per person, with
    a 429 the app shows as is."""
    client, _ = safety_client
    assert client.post("/api/family/sos", json={"confirm": True}).status_code == 200
    again = client.post("/api/family/sos", json={"confirm": True})
    assert again.status_code == 429 and again.headers["Retry-After"] == "60"
    assert again.json()["detail"] == "Your SOS went out less than a minute ago. You can send it again in 1 min."
    assert client.post("/api/family/on-my-way").status_code == 200
    way = client.post("/api/family/on-my-way")
    assert way.status_code == 429
    assert way.json()["detail"] == ("Your family was already told you are on the way. "
                                    "You can send it again in 5 min.")
    # SOS now only goes to parents (1 parent), on-my-way goes to all family (2 others)
    assert len(sent) == 3  # 1 parent for SOS + 2 family for on-my-way
    assert family_safety._wait_text(45) == "45 s" and family_safety._wait_text(61) == "2 min"


def test_a_notice_nobody_got_can_be_sent_again_at_once(safety_client, monkeypatch):
    client, _ = safety_client

    async def refused(payload, **kw):
        return False

    monkeypatch.setattr(notify, "send", refused)
    assert client.post("/api/family/sos", json={"confirm": True}).json()["sent"] == 0
    assert client.post("/api/family/sos", json={"confirm": True}).status_code == 200


def test_an_sos_still_goes_out_when_redis_is_down(safety_client, sent, monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def down(r=None):
        raise ConnectionError("redis down")
        yield

    monkeypatch.setattr(notices, "_redis", down)
    client, _ = safety_client
    for _ in range(2):
        assert client.post("/api/family/sos", json={"confirm": True}).status_code == 200
    # 2 SOS calls, each goes to 1 parent
    assert len(sent) == 2


def test_marking_a_place_important_goes_to_homehub(safety_client, monkeypatch):
    from services.gateway import discovery_routes

    client, answers = safety_client
    calls = []

    async def hub(method, path, *, params=None, json=None, timeout=None, request=None):
        calls.append((method, path, params, json))
        if method == "GET":
            return 200, {"zones": [{"id": "school1", "entity_id": "zone.school", "name": "School"}]}
        return 200, {"id": "school1", "important": True, "notify": json["notify"], "pin": json.get("pin", "")}

    async def refreshed():
        answers["refreshed"] = True

    monkeypatch.setattr(discovery_routes, "_hub", hub)
    monkeypatch.setattr(family_safety, "places_changed", refreshed)
    resp = client.put("/api/geo/places/zone.school", json={"important": True, "notify": ["Sam", "leo", "leo"]})
    assert resp.status_code == 200
    assert calls[0] == ("GET", "/hub/zones", {"viewer": "alex"}, None)
    assert calls[1] == ("PATCH", "/hub/zones/school1", {"viewer": "alex"}, {"important": True,
                                                                            "notify": ["sam", "leo"]})
    assert resp.json() == {"zone": "zone.school", "important": True, "notify": ["sam", "leo"], "icon": ""}
    assert answers["refreshed"] is True
    assert client.put("/api/geo/places/zone.gone", json={"important": True}).status_code == 404


@pytest.mark.parametrize("body", [
    [True],
    {"notify": []},
    {"important": "yes"},
    {"important": 1},
    {"important": True, "notify": "sam"},
    {"important": True, "notify": ["sam", 3]},
    {"important": True, "notify": ["stranger"]},
])
def test_place_settings_are_validated(safety_client, body):
    client, _answers = safety_client
    assert client.put("/api/geo/places/zone.school", json=body).status_code == 422


def test_only_an_admin_changes_a_place(safety_client):
    client, answers = safety_client
    answers["who"]["creds"] = {"user": "leo", "id": 5, "is_admin": False}
    resp = client.put("/api/geo/places/zone.school", json={"important": True})
    assert resp.status_code == 403


def test_notice_builder_caps_actions_and_priority():
    n = notify.notice("leo", "jobs", "t", link=notify.link("home"), priority=9, actions=[{}] * 5)
    assert n["priority"] == 5 and len(n["actions"]) == 3
    assert json.dumps(n)


def test_notice_builder_only_sends_a_non_default_audience():
    home = notify.link("home")
    assert "audience" not in notify.notice("leo", "app_updates", "t", link=home)
    assert notify.notice("leo", "app_updates", "t", link=home, audience="parents")["audience"] == "parents"


# ------------------------------------------------------- gateway route hooks


def test_an_improved_drawing_notifies_the_person_who_asked(monkeypatch):
    from contextlib import asynccontextmanager

    from services.gateway import main

    class Client:
        async def post(self, url, **kw):
            body = {"status": "SUCCESS", "detail": {"b64_json": "AAAA", "model": "m"}} if "image_edit_inline" in url else {}
            return type("R", (), {"status": 200, "json": staticmethod(lambda: _async(body))})()

    async def _async(value):
        return value

    @asynccontextmanager
    async def shared():
        yield Client()

    told = []

    async def user(request):
        return "leo"

    async def picture_ready(name):
        told.append(name)
        return True

    monkeypatch.setattr(main, "shared_http_client", shared)
    monkeypatch.setattr(main, "_sd_request_authorized", lambda request: _async(True))
    monkeypatch.setattr(main, "_user_id_from_request", user)
    monkeypatch.setattr(notices, "picture_ready", picture_ready)
    resp = TestClient(main.app).post("/api/images/edit", json={"prompt": "better", "image": "data:image/png;base64,AA=="})
    assert resp.json()["status"] == "SUCCESS"
    assert told == ["leo"]


def test_sos_uses_the_position_the_phone_just_took(safety_client, sent):
    import time

    client, answers = safety_client
    answers["/location"] = {"latitude": 1.0, "longitude": 1.0, "timestamp": time.time() - 3 * 3600}  # stale
    now_ms = time.time() * 1000
    body = client.post("/api/family/sos", json={"confirm": True, "position": {"lat": 40.1, "lon": -105.6, "at": now_ms}}).json()
    assert body == {"status": "SUCCESS", "sent": 1, "parents": 1, "located": True}
    assert "Last seen just now at 40.10000, -105.60000" in sent[0]["body"]
    assert sent[0]["audience"] == "parents"
    assert sent[0]["user"] == "alex"


def test_a_stale_or_bad_position_is_ignored():
    now = 10_000.0
    assert family_safety.fresh_position({"position": {"lat": 40.1, "lon": -105.6, "at": (now - 60) * 1000}}, now)["latitude"] == 40.1
    assert family_safety.fresh_position({"position": {"lat": 40.1, "lon": -105.6, "at": (now - 3600) * 1000}}, now) is None
    assert family_safety.fresh_position({"position": {"lat": 0, "lon": 0}}, now) is None
    assert family_safety.fresh_position({"position": {"lat": 120, "lon": 0}}, now) is None
    assert family_safety.fresh_position({}, now) is None


def test_check_in_names_the_place_and_tells_everyone_else(safety_client, sent):
    import time

    client, answers = safety_client
    answers["/place-name"] = {"name": "Lincoln Elementary", "zone": "place.abc"}
    body = client.post("/api/family/check-in", json={"position": {"lat": 39.9, "lon": -105.1, "at": time.time() * 1000}}).json()
    assert body == {"status": "SUCCESS", "sent": 2, "place": "Lincoln Elementary"}
    assert {n["user"] for n in sent} == {"alex", "sam"}
    assert sent[0]["title"] == "Leo checked in" and sent[0]["body"] == "Leo is at Lincoln Elementary."
    # Again straight away: the family is not told twice.
    assert client.post("/api/family/check-in", json={"position": {"lat": 39.9, "lon": -105.1, "at": time.time() * 1000}}).status_code == 429


def test_check_in_without_a_position_sends_nothing(safety_client, sent):
    client, _ = safety_client
    assert client.post("/api/family/check-in", json={}).status_code == 422
    assert sent == []


def test_a_detected_crash_is_the_most_urgent_notice_with_where_and_how_fast(safety_client, sent):
    import time

    client, _ = safety_client
    body = {"auto": True, "speed_before_mph": 41.6, "peak_g": 5.2,
            "position": {"lat": 40.1, "lon": -105.6, "at": time.time() * 1000}}
    assert client.post("/api/family/crash", json=body).json()["sent"] == 2
    notice = sent[0]
    assert notice["priority"] == 5 and notice["category"] == "family_safety"
    assert notice["title"] == "Possible crash: Leo"
    assert notice["body"].startswith("Leo's phone detected a possible crash at about 42 mph and they did not answer for a minute.")
    assert "40.10000, -105.60000" in notice["body"]
    # One alert per crash: a retry (its answer was lost) is told it went out.
    again = client.post("/api/family/crash", json=body)
    assert again.status_code == 200 and again.json()["already_sent"] is True
    assert len(sent) == 2


def test_get_help_after_a_crash_says_they_asked(safety_client, sent):
    import time

    client, _ = safety_client
    body = {"auto": False, "speed_before_mph": 30, "position": {"lat": 40.1, "lon": -105.6, "at": time.time() * 1000}}
    client.post("/api/family/crash", json=body)
    assert sent[0]["body"].startswith("Leo asked for help after a possible crash at about 30 mph.")


@pytest.fixture
def as_admin(monkeypatch):
    from services.gateway import main

    async def acting(request):
        return {"user": "alex", "is_admin": True}

    monkeypatch.setattr(main, "_acting_identity", acting)


def _crash_diagnostics(**extra):
    return {"confirmed_by": "gps_lost", "first_g": 4.3, "peak_g": 4.8, "gps_steady": False, "fall_ms": -1,
            "accel_before": [[-20, 9.8], [0, 52.0]], "fixes_after": [],
            "device": {"kind": "tablet", "model": "samsung SM-X520", "app_build": 604}, **extra}


def test_a_crash_alert_is_kept_with_what_the_phone_decided_on(safety_client, sent, as_admin):
    import time

    client, _ = safety_client
    body = {"auto": True, "speed_before_mph": 41.6, "peak_g": 4.8, "detected_at": 1,
            "position": {"lat": 40.1, "lon": -105.6, "at": time.time() * 1000},
            "diagnostics": _crash_diagnostics()}
    client.post("/api/family/crash", json=body)
    reports = client.get("/api/family/crash-reports").json()["reports"]
    assert len(reports) == 1
    r = reports[0]
    assert r["user"] == "leo" and r["kind"] == "sent" and r["auto"] is True and r["notices"] == 2
    assert r["diagnostics"]["confirmed_by"] == "gps_lost"
    assert r["diagnostics"]["device"]["kind"] == "tablet"
    assert r["diagnostics"]["accel_before"][1] == [0, 52.0]


def test_im_ok_and_hits_let_go_are_kept_beside_the_alerts(safety_client, sent, monkeypatch):
    from services.gateway import main

    client, _ = safety_client

    async def acting(request):
        return {"user": "Leo", "is_admin": True}

    async def proxied(request, path, payload, as_user=None):
        return {"status": "SUCCESS"}

    monkeypatch.setattr(main, "_acting_identity", acting)
    monkeypatch.setattr(main, "_proxy_execution_with_identity", proxied)
    client.post("/api/activity", json={"feature": "safety", "event": "crash_false_alarm", "item": "",
                                       "detail": {"at": 1, "peak_g": 4.4, "answered_after_s": 12,
                                                  "diagnostics": _crash_diagnostics(confirmed_by="stop")}})
    client.post("/api/activity", json={"feature": "safety", "event": "crash_candidate_ignored", "item": "",
                                       "detail": {"at": 2, "reason": "drop",
                                                  "diagnostics": _crash_diagnostics(ignored="drop", fall_ms=220)}})
    client.post("/api/activity", json={"feature": "notes", "event": "view"})
    kinds = [r["kind"] for r in client.get("/api/family/crash-reports", params={"user": "leo"}).json()["reports"]]
    assert kinds == ["ignored", "false_alarm"]
    only = client.get("/api/family/crash-reports", params={"kind": "false_alarm"}).json()["reports"]
    assert only[0]["answered_after_s"] == 12 and only[0]["diagnostics"]["confirmed_by"] == "stop"


def test_a_huge_report_keeps_its_summary(safety_client, sent, as_admin):
    import time

    client, _ = safety_client
    big = _crash_diagnostics(accel_before=[[i, 9.8] for i in range(20_000)])
    client.post("/api/family/crash", json={"auto": True, "position": {"lat": 1, "lon": 2, "at": time.time() * 1000},
                                           "diagnostics": big})
    r = client.get("/api/family/crash-reports").json()["reports"][0]
    assert r["traces_dropped"] is True and "accel_before" not in r["diagnostics"]
    assert r["diagnostics"]["first_g"] == 4.3


def test_only_an_admin_reads_crash_reports(safety_client, sent, monkeypatch):
    from services.gateway import main

    client, _ = safety_client

    async def not_admin(request):
        return {"user": "leo", "is_admin": False}

    monkeypatch.setattr(main, "_acting_identity", not_admin)
    assert client.get("/api/family/crash-reports").status_code == 403
