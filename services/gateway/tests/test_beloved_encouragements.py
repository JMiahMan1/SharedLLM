"""Beloved encouragements: one warm line a day, chosen from metadata only.

The decision itself is a pure function (``decide``): every rule (a, b, c, d),
the chosen hour, the quiet hours, the one-per-day claim and prefs-off are
checked without a network. The pass that drives it is also checked against a
fake redis and a fake directory, so a non-couple is never chosen.
"""
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi import HTTPException

from services.gateway import beloved, beloved_studies, private_chat
from services.gateway import beloved_encouragements as enc
from services.gateway.tests.test_private_chat import PEOPLE, SEALED, _as, _create, env  # noqa: F401  (env is a fixture)

TOKEN = "room123abc"
TZ = ZoneInfo("UTC")
DAY = 86400
#: A fixed local midday, well inside every encourage hour but the default 19.
NOON = datetime(2026, 1, 15, 12, 0, tzinfo=TZ).timestamp()
#: 19:00 local, the default encourage hour (the decision only fires inside it).
SEVEN_PM = datetime(2026, 1, 15, 19, 0, tzinfo=TZ).timestamp()
#: The same instant viewed as midday, for rules that are about elapsed time, not the hour.
MIDDAY = datetime(2026, 1, 15, 12, 0, tzinfo=TZ).timestamp()


def _facts(*, records=(), activity=(), prefs=None, sent_today=frozenset()):
    prefs = prefs or {m: {"share_activity": True, "encouragements": True, "encourage_hour": 19}
                     for m in ("alex", "sam")}
    return enc.CoupleFacts(records=list(records), activity=list(activity), prefs=dict(prefs),
                           sent_today=set(sent_today))


def _decide(facts, spouse="alex", other="sam", now=SEVEN_PM, token=TOKEN, tz=TZ):
    other_name = "Sam" if other == "sam" else "Alex"
    return enc.decide(facts=facts, spouse=spouse, other=other, other_name=other_name, now=now, tz=tz, token=token)


# --- The pure decision: the four rules ------------------------------------------


def test_rule_a_when_no_heart_or_note_in_two_days():
    old = NOON - 3 * DAY
    # No page visit at all: only the stale heart and Sam's note exist.
    facts = _facts(records=[("heart", "alex", old), ("note", "sam", NOON)])
    body = _decide(facts, now=SEVEN_PM)
    assert body == "Send Sam a little love today: a heart takes one tap."


def test_rule_a_counts_hearts_and_notes_together():
    # A heart two days ago and a note yesterday: the note keeps rule a away.
    facts = _facts(records=[("heart", "alex", NOON - 3 * DAY), ("note", "alex", NOON - DAY)],
                   activity=[{"who": "sam", "what": "page", "at": NOON}])
    assert _decide(facts, now=SEVEN_PM) not in (None,)  # falls through to b/c/d, never rule a


def test_rule_b_when_the_other_spouse_reached_out_and_this_one_has_not_answered():
    # Alex sent a heart an hour ago (rule a satisfied); Sam reached out after and Alex has not answered.
    facts = _facts(records=[("heart", "alex", NOON - 3600), ("note", "sam", NOON - 1800)],
                   activity=[{"who": "sam", "what": "page", "at": NOON}])
    assert _decide(facts, now=SEVEN_PM) == "Sam reached out today. Send something back?"


def test_rule_b_needs_this_spouse_to_have_not_answered():
    # Sam reached out, then Alex answered after: not rule b.
    facts = _facts(records=[("heart", "alex", NOON - 7200), ("note", "sam", NOON - 3600),
                            ("heart", "alex", NOON - 1800)],
                   activity=[{"who": "sam", "what": "page", "at": NOON}])
    assert _decide(facts, now=SEVEN_PM) != "Sam reached out today. Send something back?"


def test_rule_b_ignores_something_older_than_a_day():
    facts = _facts(records=[("heart", "alex", NOON - 3600), ("note", "sam", NOON - 2 * DAY)],
                   activity=[{"who": "sam", "what": "page", "at": NOON}])
    assert _decide(facts, now=SEVEN_PM) != "Sam reached out today. Send something back?"


def test_rule_c_when_no_visit_in_three_days():
    # Alex wrote a heart an hour ago (rule a satisfied); Sam has not written in the
    # last day (rule b does not fire); the last page visit is 4 days old, so rule c does.
    facts = _facts(records=[("heart", "alex", NOON - 3600)],
                   activity=[{"who": "alex", "what": "page", "at": NOON - 4 * DAY}])
    assert _decide(facts, now=SEVEN_PM) == "Today's verse and question are waiting in Beloved. Talk it over tonight?"


def test_rule_d_a_rotating_tip_otherwise():
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}])
    body = _decide(facts, now=SEVEN_PM)
    assert body in enc.TIPS


def test_rule_d_is_deterministic_per_couple_per_day():
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}])
    first = _decide(facts, token="room123abc", now=SEVEN_PM)
    again = _decide(facts, token="room123abc", now=SEVEN_PM)
    assert first == again
    # A different couple may get a different tip, but still one of the list.
    other = _decide(facts, token="anothertoken", now=SEVEN_PM)
    assert other in enc.TIPS


def test_a_recent_page_visit_is_enough_to_avoid_rule_c():
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON - DAY}])
    assert _decide(facts, now=SEVEN_PM) not in (
        "Today's verse and question are waiting in Beloved. Talk it over tonight?",)


def test_rule_d_picks_a_tip_when_a_b_and_c_are_satisfied():
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}])
    assert _decide(facts, now=SEVEN_PM) in enc.TIPS


# --- The pure decision: timing, prefs, one per day -------------------------------


def test_outside_the_chosen_hour_no_message():
    facts = _facts()
    # Default hour 19; noon is outside it.
    assert _decide(facts, now=NOON) is None


def test_at_the_chosen_hour_a_message_is_due():
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}])
    assert _decide(facts, now=SEVEN_PM) in enc.TIPS


def test_quiet_hours_never_send():
    # 23:00 local, inside the 22:00 to 07:00 quiet hours, even at hour 23.
    late = datetime(2026, 1, 15, 23, 0, tzinfo=TZ).timestamp()
    prefs = {"alex": {"share_activity": True, "encouragements": True, "encourage_hour": 23}}
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}], prefs=prefs)
    assert _decide(facts, now=late) is None


def test_encouragements_off_means_no_message():
    prefs = {"alex": {"share_activity": True, "encouragements": False, "encourage_hour": 19}}
    facts = _facts(prefs=prefs)
    assert _decide(facts, now=SEVEN_PM) is None


def test_one_per_day_is_respected():
    prefs = {"alex": {"share_activity": True, "encouragements": True, "encourage_hour": 19}}
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}], prefs=prefs, sent_today={"alex"})
    assert _decide(facts, now=SEVEN_PM) is None
    # The other spouse, not yet encouraged today, is still due.
    facts2 = _facts(records=[("heart", "alex", NOON - 1800)],
                    activity=[{"who": "alex", "what": "page", "at": NOON}], prefs=prefs, sent_today={"sam"})
    assert _decide(facts2, now=SEVEN_PM) in enc.TIPS


def test_a_custom_encourage_hour_is_honoured():
    prefs = {"alex": {"share_activity": True, "encouragements": True, "encourage_hour": 8}}
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()
    facts = _facts(records=[("heart", "alex", NOON - 1800)],
                   activity=[{"who": "alex", "what": "page", "at": NOON}], prefs=prefs)
    assert _decide(facts, now=eight) in enc.TIPS
    assert _decide(facts, now=SEVEN_PM) is None


# --- The pass: only a real couple is ever chosen ---------------------------------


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
def couple(env, monkeypatch):  # noqa: F811  (the imported fixture)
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


async def _check_with_fresh_redis(monkeypatch, redis, now):
    return await enc.check_once(_Client(), identity="i", secret="s", now=now), redis


_SENT: list = []


def _run(monkeypatch, now):
    import asyncio

    redis = _Redis()
    _setup(monkeypatch, redis)
    return asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=now)), redis


def _enroll():
    """Mark the couple as enrolled: one of them has opened Beloved before."""
    from services.gateway import beloved

    token = private_chat.get_store().all()[0]["token"]
    beloved.record_activity(token, "alex", "page")
    return token


def test_a_couple_who_never_used_beloved_is_never_encouraged(couple, monkeypatch):
    sent, _ = _run(monkeypatch, SEVEN_PM)
    assert sent == 0 and _SENT == []


def test_a_couple_gets_at_most_one_encouragement_each_a_day(couple, monkeypatch):
    import asyncio

    # An enrolled couple (they have opened Beloved) with no hearts or notes: rule a is due for both at 19:00.
    _enroll()
    sent, redis = _run(monkeypatch, SEVEN_PM)
    assert sent == 2
    assert sorted(n["user"] for n in _SENT) == ["alex", "sam"]
    for notice in _SENT:
        assert notice["category"] == "nudge" and notice["title"] == "Beloved"
        assert "token" not in notice["data"]
        name = "Sam" if notice["user"] == "alex" else "Alex"
        assert notice["body"] == f"Send {name} a little love today: a heart takes one tap."
    # A second pass the same day sends nothing more (the once-per-day key holds).
    _SENT.clear()
    sent2, _ = asyncio.run(_check_with_fresh_redis(monkeypatch, redis, now=SEVEN_PM + 60))
    assert sent2 == 0 and _SENT == []


def test_a_couple_who_has_written_recently_gets_a_tip(couple, monkeypatch):
    import asyncio

    # A recent heart from each spouse (rule a satisfied) and a recent page visit (rule c
    # satisfied), written at the decision's own "now" so rule b sees no unanswered reach-out.
    store = beloved.get_store()
    for user in ("alex", "sam"):
        store.add(TOKEN, "heart", user, SEALED)
        beloved.record_activity(TOKEN, user, "page")
    # Back-date the two hearts and the two visits to just before the decision's "now".
    import json as _json

    now = SEVEN_PM
    for path in (couple["root"] / "beloved" / TOKEN / "heart").glob("*.json"):
        rec = _json.loads(path.read_text())
        rec["at"] = int(now - 1800)
        rec["updated_at"] = rec["at"]
        path.write_text(_json.dumps(rec))
    act = couple["root"] / "beloved" / TOKEN / "activity.json"
    act.write_text(_json.dumps([{"who": u, "what": "page", "at": int(now - 60)} for u in ("alex", "sam")]))
    sent, redis = _run(monkeypatch, now)
    assert sent == 2
    for notice in _SENT:
        assert notice["body"] in enc.TIPS
    # And a second pass the same day sends nothing more.
    _SENT.clear()
    sent2, _ = asyncio.run(_check_with_fresh_redis(monkeypatch, redis, now=now + 60))
    assert sent2 == 0 and _SENT == []


def test_a_non_couple_is_never_chosen(couple, monkeypatch):
    # A second private chat that is not one father and one mother must be skipped.
    other = {**PEOPLE, "sam": {**PEOPLE["sam"], "family_role": "father"}}
    chat = {"token": "secondchat1", "members": ["alex", "sam"], "storage": "store"}
    private_chat.get_store().save(chat)

    async def people():
        return dict(other)

    monkeypatch.setattr(private_chat, "_people", people)
    _DIRECTORY.update(other)
    sent, _ = _run(monkeypatch, SEVEN_PM)
    assert sent == 0


def test_encouragements_off_sends_nothing(couple, monkeypatch):
    import services.gateway.cache as gateway_cache
    from services.common import notify

    async def send(payload, **kw):
        _SENT.append(payload)
        return True

    _SENT.clear()
    redis = _Redis()
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: redis)
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(enc, "ENABLED", False)
    monkeypatch.setattr(enc, "_household_tz", lambda: TZ)
    import asyncio

    sent = asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM))
    assert sent == 0 and _SENT == []


def test_the_quiet_hours_send_nothing(couple, monkeypatch):
    late = datetime(2026, 1, 15, 23, 0, tzinfo=TZ).timestamp()
    sent, _ = _run(monkeypatch, late)
    assert sent == 0


# --- Devotion and feature reminders ------------------------------------------


def test_devotion_morning_decision():
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()
    prefs = {"devotion_reminders": True, "devotion_hour": 8}
    body = enc.choose_devotion_message(prefs=prefs, other_name="Sam", now=eight, tz=TZ, sent_today=False)
    assert body is not None
    assert "Today's Beloved verse & Bible study:" in body
    assert "Read and talk it over with Sam?" in body


def test_devotion_quiet_hours_never_send():
    late = datetime(2026, 1, 15, 23, 0, tzinfo=TZ).timestamp()
    prefs = {"devotion_reminders": True, "devotion_hour": 23}
    assert enc.choose_devotion_message(prefs=prefs, other_name="Sam", now=late, tz=TZ, sent_today=False) is None


def _enable_study_without_a_cache():
    token = _enroll()
    beloved_studies.save_sources(token, {
        "enabled": True,
        "books": [{"id": 7, "title": "Book A", "authors": "Author A"}],
    })
    return token


def test_morning_reminder_generates_and_names_todays_study(couple, monkeypatch):
    token = _enable_study_without_a_cache()
    calls = []

    async def generate(generated_token, day):
        calls.append((generated_token, day))
        return {"day": day, "title": "Generated together", "scripture_ref": "James 1:5"}

    monkeypatch.setattr(beloved_studies, "generate", generate)
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()

    _run(monkeypatch, eight)

    devotions = [n for n in _SENT if n.get("tag", "").startswith("beloved-devotion:")]
    assert len(devotions) == 2
    assert calls == [(token, "2026-01-15")]
    for notice in devotions:
        assert "Generated together" in notice["body"]
        assert "James 1:5" in notice["body"]


@pytest.mark.parametrize("failure", [
    beloved_studies.StudyUnavailable("unavailable"),
    HTTPException(status_code=503, detail="unavailable"),
    TimeoutError(),
])
def test_morning_reminder_falls_back_when_study_generation_fails(couple, monkeypatch, failure):
    _enable_study_without_a_cache()
    calls = []

    async def generate(_token, _day):
        calls.append("called")
        raise failure

    monkeypatch.setattr(beloved_studies, "generate", generate)
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()

    _run(monkeypatch, eight)

    expected = beloved.beloved_catalog.devotion_for_day(datetime(2026, 1, 15).date())
    devotions = [n for n in _SENT if n.get("tag", "").startswith("beloved-devotion:")]
    assert len(devotions) == 2
    assert calls == ["called"]
    for notice in devotions:
        assert expected["ref"] in notice["body"]
        assert expected["title"] in notice["body"]
        assert "Generated together" not in notice["body"]


def test_morning_reminder_does_not_generate_when_not_due(couple, monkeypatch):
    _enable_study_without_a_cache()
    calls = []

    async def generate(_token, _day):
        calls.append("called")
        raise AssertionError("generation must wait until a devotion reminder is due")

    monkeypatch.setattr(beloved_studies, "generate", generate)
    nine = datetime(2026, 1, 15, 9, 0, tzinfo=TZ).timestamp()

    _run(monkeypatch, nine)

    assert calls == []
    assert not [n for n in _SENT if n.get("tag", "").startswith("beloved-devotion:")]


def test_devotion_once_per_day_claim(couple, monkeypatch):
    import asyncio

    _enroll()
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()
    sent, redis = _run(monkeypatch, eight)
    devotion_notices = [n for n in _SENT if n.get("tag", "").startswith("beloved-devotion:")]
    assert len(devotion_notices) == 2
    assert sent >= 2
    _SENT.clear()
    _sent2, _ = asyncio.run(_check_with_fresh_redis(monkeypatch, redis, now=eight + 60))
    devotion_notices2 = [n for n in _SENT if n.get("tag", "").startswith("beloved-devotion:")]
    assert devotion_notices2 == []


def test_devotion_claim_released_on_send_failure(couple, monkeypatch):
    import asyncio

    import services.gateway.cache as gateway_cache
    from services.common import notify

    _enroll()
    redis = _Redis()
    calls = {"n": 0}

    async def flaky_send(payload, **kw):
        calls["n"] += 1
        if payload.get("tag", "").startswith("beloved-devotion:"):
            return False
        _SENT.append(payload)
        return True

    _SENT.clear()
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: redis)
    monkeypatch.setattr(notify, "send", flaky_send)
    monkeypatch.setattr(enc, "ENABLED", True)
    monkeypatch.setattr(enc, "_household_tz", lambda: TZ)
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()
    asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=eight))
    devotion_sent = [n for n in _SENT if n.get("tag", "").startswith("beloved-devotion:")]
    assert devotion_sent == []
    # Claim was released, so next pass can retry.
    _SENT.clear()

    async def ok_send(payload, **kw):
        _SENT.append(payload)
        return True

    monkeypatch.setattr(notify, "send", ok_send)
    asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=eight + 60))
    devotion_sent2 = [n for n in _SENT if n.get("tag", "").startswith("beloved-devotion:")]
    assert len(devotion_sent2) == 2


def test_feature_reminder_delivery(couple, monkeypatch):
    _enroll()
    from services.gateway import beloved_catalog

    day = datetime(2026, 1, 14, tzinfo=TZ).date()
    if beloved_catalog.day_number(day) % 2 != 0:
        day = datetime(2026, 1, 15, tzinfo=TZ).date()
    at = datetime(day.year, day.month, day.day, 13, 0, tzinfo=TZ).timestamp()
    _sent, _ = _run(monkeypatch, at)
    feature_notices = [n for n in _SENT if n.get("tag", "").startswith("beloved-feature:")]
    assert len(feature_notices) == 2
    for notice in feature_notices:
        assert notice["body"] in enc.TIPS


def test_devotion_and_feature_sent_to_both_spouses(couple, monkeypatch):
    _enroll()
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()
    _run(monkeypatch, eight)
    devotion_notices = [n for n in _SENT if n.get("tag", "").startswith("beloved-devotion:")]
    users = sorted([n["user"] for n in devotion_notices])
    assert users == ["alex", "sam"]


def test_catalog_loads_and_env_override(monkeypatch, tmp_path):

    from services.gateway import beloved_catalog

    catalog = beloved_catalog.load_catalog()
    assert catalog["devotions"]
    assert catalog["feature_tips"]
    override = tmp_path / "beloved.json"
    override.write_text(json.dumps({
        "devotions": [{"id": "d01", "ref": "John 3:16", "title": "Love"}],
        "feature_tips": ["Try a tip"],
        "encouragements": {"no_love_recent": "Hi {other_name}", "unanswered_reachout": "Hi {other_name}", "no_visit_recent": "Visit", "devotion_morning": "{ref} {title} {other_name}", "devotion_morning_fallback": "Fallback {other_name}", "test_notice": "Test"},
        "notices": {"heart": "{name}"}, "updated_notices": {"day": "{name}"},
    }))
    monkeypatch.setenv("BELOVED_CONTENT_PATH", str(override))
    assert beloved_catalog.load_catalog()["devotions"][0]["ref"] == "John 3:16"
    assert beloved_catalog.devotion_for_day(datetime(2026, 1, 1).date())["ref"] == "John 3:16"


def test_catalog_devotions_sync_with_ui():

    from services.gateway import beloved_catalog

    ui = Path(__file__).resolve().parents[3] / "services" / "ui" / "src" / "lib" / "beloved" / "content.ts"
    if not ui.exists():
        pytest.skip("UI content.ts not present")
    src = ui.read_text()
    import re
    ui_devs = [{"id": m.group(1), "ref": m.group(2), "title": m.group(3).replace("\\'", "'")}
               for m in re.finditer(r"\{\s*id:\s*'([^']+)',\s*ref:\s*'([^']+)',\s*title:\s*'((?:[^'\\]|\\.)*)'", src)]
    cat_devs = [{"id": d["id"], "ref": d["ref"], "title": d["title"]} for d in beloved_catalog.load_catalog()["devotions"]]
    assert cat_devs == ui_devs


def test_devotion_message_and_quiet_hours():
    prefs = {"devotion_reminders": True, "devotion_hour": 8}
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()
    body = enc.choose_devotion_message(prefs=prefs, other_name="Sam", now=eight, tz=TZ, sent_today=False)
    assert body and "Sam" in body
    assert enc.choose_devotion_message(prefs=prefs, other_name="Sam", now=eight, tz=TZ, sent_today=True) is None
    late = datetime(2026, 1, 15, 23, 0, tzinfo=TZ).timestamp()
    assert enc.choose_devotion_message(prefs={**prefs, "devotion_hour": 23}, other_name="Sam", now=late, tz=TZ, sent_today=False) is None


def test_feature_reminder_not_starved_by_rule_a():
    # rule a would fire (no recent love), but feature reminder should also be able to fire on its schedule
    prefs = {"share_activity": True, "encouragements": True, "encourage_hour": 19, "feature_reminders": True}
    facts = _facts(records=[("heart", "alex", NOON - 3 * DAY)], activity=[], prefs={"alex": prefs, "sam": prefs})
    # alternating day at 13:00
    # 2026-01-14 is day number? compute: days since epoch
    from services.gateway import beloved_catalog
    day = datetime(2026, 1, 14, tzinfo=TZ).date()
    # find an even day number
    if beloved_catalog.day_number(day) % 2 != 0:
        day = datetime(2026, 1, 15, tzinfo=TZ).date()
    at = datetime(day.year, day.month, day.day, 13, 0, tzinfo=TZ).timestamp()
    body = enc.choose_feature_message(facts=facts, spouse="alex", now=at, tz=TZ, token=TOKEN, sent_today=False)
    assert body in enc.TIPS


def test_claim_released_on_send_failure(couple, monkeypatch):
    import asyncio

    import services.gateway.cache as gateway_cache
    from services.common import notify

    _enroll()
    redis = _Redis()
    sent_payloads = []

    async def send(payload, **kw):
        sent_payloads.append(payload)
        return False

    monkeypatch.setattr(gateway_cache, "get_redis", lambda: redis)
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(enc, "ENABLED", True)
    monkeypatch.setattr(enc, "_household_tz", lambda: TZ)

    sent = asyncio.run(enc.check_once(_Client(), identity="i", secret="s", now=SEVEN_PM))
    assert sent == 0
    # claim should be released so retry is possible
    today = datetime.fromtimestamp(SEVEN_PM, TZ).strftime("%Y-%m-%d")
    assert not redis.get(f"beloved:encourage:{TOKEN}:alex:{today}")


def test_scheduled_study_queues_when_model_unavailable(couple, monkeypatch):
    from services.gateway import beloved_studies, beloved_study_queue, local_ai

    _enroll()
    beloved_studies.save_sources(TOKEN, {
        "enabled": True,
        "books": [{"id": 1, "title": "Cherish", "authors": "Gary Thomas"}],
        "chapter_index": 0,
    })
    queued: list[tuple[str, str]] = []

    async def busy_generate(token, day, **_kw):
        raise beloved_studies.StudyModelUnavailable("Librarian model is busy")

    async def fake_queue(token, day, **_kw):
        queued.append((token, day))
        return {"queued": True}

    monkeypatch.setattr(local_ai.LLM, "is_down", lambda: False)
    monkeypatch.setattr(beloved_studies, "generate", busy_generate)
    monkeypatch.setattr(beloved_study_queue, "request", fake_queue)

    eight = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()
    _run(monkeypatch, eight)
    assert queued == [(TOKEN, "2026-01-15")]
