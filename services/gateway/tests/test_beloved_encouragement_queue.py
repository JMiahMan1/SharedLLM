"""Gratitude journal + love-language encouragement queue (gateway).

Covers:
- gratitude is a sealed, author-only Beloved record kind (journal) with a
  content-free notice to the other spouse
- couple-authored encouragement queue CRUD (couple-only, server-readable by
  design so the picker can deliver it)
- the daily encouragement picker delivers queued entries first (FIFO), marks
  them sent, and falls back to the normal rules when the queue is empty
"""
from __future__ import annotations

import asyncio
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services.gateway import beloved, private_chat
from services.gateway import beloved_encouragements as enc
from services.gateway.tests.test_private_chat import PEOPLE, SEALED, _as, _create, env  # noqa: F401

TOKEN = "room123abc"
BASE = f"/api/private-chat/chats/{TOKEN}/beloved"
TZ = ZoneInfo("UTC")
DAY = 86400
NOON = datetime(2026, 1, 15, 12, 0, tzinfo=TZ).timestamp()
SEVEN_PM = datetime(2026, 1, 15, 19, 0, tzinfo=TZ).timestamp()


def _envelope(iv: bytes = bytes(12), ct: bytes = bytes(40)) -> str:
    import base64
    body = {"kind": "sealed", "title": "Encrypted message", "v": 1,
            "iv": base64.b64encode(iv).decode(), "ct": base64.b64encode(ct).decode()}
    return f"\U0001f512 Encrypted message\n\n```jarvis-envelope\n{json.dumps(body)}\n```"


@pytest.fixture
def couple(env, monkeypatch):  # noqa: F811
    async def people():
        return dict(PEOPLE)

    monkeypatch.setattr(private_chat, "_people", people)
    # identity children lookup is not relevant here; make it harmless
    from services.gateway import app_vetting_routes

    async def identity_call(method, path, request=None, **kwargs):
        return 200, {"children": []}

    monkeypatch.setattr(app_vetting_routes, "identity_call", identity_call)
    assert _create(env).status_code == 200
    env["redis"].kv.clear()
    return env


def _add(e, kind="note", user="alex", **body):
    return e["client"].post(f"{BASE}/{kind}", json={"sealed": _envelope(), **body}, headers=_as(user))


# --- Gratitude journal (sealed record kind) -----------------------------------


def test_gratitude_is_a_sealed_journal_record_visible_to_the_couple(couple):
    c = couple["client"]
    r = _add(couple, "gratitude", "alex")
    assert r.status_code == 200, r.text
    rec = r.json()
    assert rec["kind"] == "gratitude"
    assert rec["own"] is True

    for user, own in (("alex", True), ("sam", False)):
        data = c.get(BASE, headers=_as(user)).json()
        kinds = [x["kind"] for x in data["records"]]
        assert "gratitude" in kinds
        g = next(x for x in data["records"] if x["kind"] == "gratitude")
        assert g["own"] is own
        # sealed envelope is stored, not plaintext
        assert g["sealed"].startswith("\U0001f512")


def test_gratitude_is_author_only_for_edit_and_delete(couple):
    c = couple["client"]
    rec = _add(couple, "gratitude", "alex").json()
    rid = rec["id"]

    # other spouse cannot edit or delete
    denied = c.put(f"{BASE}/gratitude/{rid}", json={"sealed": _envelope()}, headers=_as("sam"))
    assert denied.status_code == 403
    denied = c.delete(f"{BASE}/gratitude/{rid}", headers=_as("sam"))
    assert denied.status_code == 403

    # author can edit and delete
    ok = c.put(f"{BASE}/gratitude/{rid}", json={"sealed": _envelope()}, headers=_as("alex"))
    assert ok.status_code == 200
    ok = c.delete(f"{BASE}/gratitude/{rid}", headers=_as("alex"))
    assert ok.status_code == 200
    assert ok.json()["deleted"] == rid


def test_gratitude_notice_is_content_free(couple, monkeypatch):
    sent = []

    async def fake_send_many(users, build, **kw):
        for u in users:
            sent.append({"user": u, **build(u)})
        return [1] * len(users)

    monkeypatch.setattr(enc.notify, "send_many", fake_send_many)
    # beloved.py uses notify from services.common.notify
    from services.common import notify as common_notify
    monkeypatch.setattr(common_notify, "send_many", fake_send_many)

    r = _add(couple, "gratitude", "alex", notify=True)
    assert r.status_code == 200
    # notice goes to the other spouse only
    assert len(sent) == 1
    assert sent[0]["user"] == "sam"
    body = sent[0]["body"]
    assert "Alex" in body
    assert "grateful" in body.lower()
    # no sealed/content leaked
    assert "Encrypted message" not in body
    assert "jarvis-envelope" not in body


# --- Encouragement queue (server-readable, couple-only) -----------------------


def test_queue_add_list_delete_round_trip(couple):
    c = couple["client"]
    # add
    r = c.post(f"{BASE}/encouragement-queue",
               json={"text": "I love how you care for our family.", "love_language": "words_of_affirmation"},
               headers=_as("alex"))
    assert r.status_code == 200, r.text
    item = r.json()
    assert item["own"] is True
    assert item["status"] == "queued"
    assert item["love_language"] == "words_of_affirmation"
    assert item["text"] == "I love how you care for our family."

    # list (other spouse sees it too)
    listed = c.get(f"{BASE}/encouragement-queue", headers=_as("sam"))
    assert listed.status_code == 200
    data = listed.json()
    assert data["summary"]["queued"] == 1
    assert len(data["queue"]) == 1
    assert data["queue"][0]["by"] == "alex"
    assert data["queue"][0]["own"] is False

    # delete
    d = c.delete(f"{BASE}/encouragement-queue/{item['id']}", headers=_as("sam"))
    assert d.status_code == 200
    assert d.json()["deleted"] == item["id"]
    listed2 = c.get(f"{BASE}/encouragement-queue", headers=_as("alex")).json()
    assert listed2["summary"]["queued"] == 0


def test_queue_validates_input(couple):
    c = couple["client"]
    bad = c.post(f"{BASE}/encouragement-queue", json={"text": "   "}, headers=_as("alex"))
    assert bad.status_code == 422
    long = c.post(f"{BASE}/encouragement-queue", json={"text": "x" * 501}, headers=_as("alex"))
    assert long.status_code == 422
    bad_lang = c.post(f"{BASE}/encouragement-queue",
                      json={"text": "hi", "love_language": "bad language!"},
                      headers=_as("alex"))
    assert bad_lang.status_code == 422
    # missing body
    missing = c.post(f"{BASE}/encouragement-queue", json={}, headers=_as("alex"))
    assert missing.status_code == 422


def test_queue_is_couple_only(couple):
    c = couple["client"]
    r = c.get(f"{BASE}/encouragement-queue", headers=_as("kid"))
    assert r.status_code == 404
    r = c.post(f"{BASE}/encouragement-queue", json={"text": "hi"}, headers=_as("kid"))
    assert r.status_code == 404


# --- Picker extension ---------------------------------------------------------


def _facts(*, records=(), activity=(), prefs=None, sent_today=frozenset()):
    prefs = prefs or {m: {"share_activity": True, "encouragements": True, "encourage_hour": 19}
                      for m in ("alex", "sam")}
    return enc.CoupleFacts(records=list(records), activity=list(activity), prefs=dict(prefs),
                           sent_today=set(sent_today))


def _decide(facts, spouse="alex", other="sam", now=SEVEN_PM, token=TOKEN, tz=TZ, queued_text=None):
    other_name = "Sam" if other == "sam" else "Alex"
    return enc.decide(facts=facts, spouse=spouse, other=other, other_name=other_name, now=now, tz=tz,
                      token=token, queued_text=queued_text)


def test_decide_prefers_queued_couple_authored_encouragement():
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}])
    body = _decide(facts, queued_text="Thank you for making dinner tonight.")
    assert body == "Thank you for making dinner tonight."


def test_decide_queued_respects_quiet_hours_and_prefs():
    facts = _facts()
    # outside encourage hour
    assert _decide(facts, now=NOON, queued_text="hi") is None
    # encouragements off
    prefs = {"alex": {"share_activity": True, "encouragements": False, "encourage_hour": 19}}
    facts2 = _facts(prefs=prefs)
    assert _decide(facts2, now=SEVEN_PM, queued_text="hi") is None


def test_decide_falls_back_when_no_queue():
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}])
    body = _decide(facts, queued_text=None)
    assert body in enc.TIPS


def test_gratitude_counts_as_love_for_rule_a():
    # only a gratitude entry recently from alex means rule a (no heart/note/gratitude in 2 days) does NOT fire
    recent_gratitude = [("gratitude", "alex", NOON - 3600)]
    facts = _facts(records=recent_gratitude, activity=[{"who": "sam", "what": "page", "at": NOON}])
    body = _decide(facts, now=SEVEN_PM)
    assert body != enc._encouragement("no_love_recent").format(other_name="Sam")


# --- check_once integration with queue ---------------------------------------


class _Redis:
    def __init__(self):
        self.kv: dict[str, str] = {}

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.kv:
            return None
        self.kv[key] = value
        return True

    def get(self, key):
        return self.kv.get(key)

    def delete(self, key):
        self.kv.pop(key, None)
        return 1


class _Client:
    def get(self, url, headers=None, timeout=None):
        class _Resp:
            status = 200
            async def json(self, content_type=None):
                return list(_DIRECTORY.values())
            async def __aenter__(self):
                return self
            async def __aexit__(self, *exc):
                return False
        return _Resp()


_DIRECTORY: dict[str, dict] = {}


@pytest.fixture
def couple_env(env, monkeypatch):  # noqa: F811
    async def people():
        return dict(PEOPLE)
    monkeypatch.setattr(private_chat, "_people", people)
    _create(env)
    _DIRECTORY.clear()
    _DIRECTORY.update({u: dict(p) for u, p in PEOPLE.items()})
    return env


def _setup(monkeypatch, redis):
    import services.gateway.cache as gateway_cache
    from services.common import notify

    async def send(payload, **kw):
        _SENT.append(payload)
        return True

    _SENT.clear()
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: redis)
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(enc, "ENABLED", True)
    monkeypatch.setattr(enc, "_household_tz", lambda: TZ)


_SENT: list = []


def _enroll():
    token = private_chat.get_store().all()[0]["token"]
    beloved.record_activity(token, "alex", "page")
    return token


def test_check_once_delivers_queued_encouragement_and_marks_sent(couple_env, monkeypatch):
    token = _enroll()
    # Sam authors an encouragement for Alex
    beloved.add_encouragement_entry(token, "sam", "You make our home feel peaceful.", "words_of_affirmation")
    redis = _Redis()
    _setup(monkeypatch, redis)

    count = asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM))
    assert count >= 1

    # Alex (recipient) got the authored text
    bodies = [(p.get("user"), p.get("body")) for p in _SENT]
    assert ("alex", "You make our home feel peaceful.") in bodies

    # queue entry marked sent
    q = beloved.list_encouragement_queue(token)
    assert len(q) == 1
    assert q[0]["status"] == "sent"
    assert q[0]["delivered_to"] == "alex"

    # running again same day does not resend (once-per-day claim)
    _SENT.clear()
    asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM))
    assert ("alex", "You make our home feel peaceful.") not in [(p.get("user"), p.get("body")) for p in _SENT]


def test_check_once_queue_fifo_and_skips_own_entries(couple_env, monkeypatch):
    token = _enroll()
    # alex queues one (should not be delivered to alex)
    beloved.add_encouragement_entry(token, "alex", "Note to self")
    # sam queues two for alex in order
    beloved.add_encouragement_entry(token, "sam", "First for you", "quality_time")
    beloved.add_encouragement_entry(token, "sam", "Second for you", "quality_time")
    redis = _Redis()
    _setup(monkeypatch, redis)

    asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM))
    alex_msgs = [p["body"] for p in _SENT if p.get("user") == "alex"]
    assert "First for you" in alex_msgs
    assert "Second for you" not in alex_msgs
    assert "Note to self" not in alex_msgs

    # next day delivers the second
    _SENT.clear()
    next_day = SEVEN_PM + DAY
    # clear redis once-per-day claim for next day by using a fresh redis? no - claim key includes today string.
    # fresh redis is enough because key is different day; but our _Redis is in-memory and we kept same instance.
    # The key includes the date string, so same redis is fine.
    asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=next_day))
    alex_msgs2 = [p["body"] for p in _SENT if p.get("user") == "alex"]
    assert "Second for you" in alex_msgs2
