"""The daily reading reminder: only after the chosen time, only if unread, once a day."""
from __future__ import annotations

import asyncio
from datetime import datetime

from fastapi.testclient import TestClient
from sqlmodel import Session

from services.bible import main as bible_main
from services.bible import reminders
from services.bible.models import ReadingEvent, UserBibleState
from services.common.tests.asyncio_stub import stub_sleep


def _now(hhmm: str) -> datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return datetime.now().replace(hour=h, minute=m, second=0, microsecond=0)


def _due(hhmm: str):
    with Session(bible_main.app.state.engine) as session:
        return reminders.due_now(session, _now(hhmm))


def test_the_reminder_time_is_a_validated_preference(loaded_client: TestClient):
    body = loaded_client.put("/state", params={"username": "sam"}, json={"reminder_time": "19:00"}).json()
    assert body["preferences"]["reminder_time"] == "19:00"
    assert loaded_client.put("/state", params={"username": "sam"}, json={"reminder_time": "25:00"}).status_code == 422
    off = loaded_client.put("/state", params={"username": "sam"}, json={"reminder_time": ""}).json()
    assert off["preferences"]["reminder_time"] == ""


def test_due_only_after_the_time_and_only_if_unread(loaded_client: TestClient):
    loaded_client.put("/state", params={"username": "sam"}, json={"reminder_time": "19:00"})
    assert _due("18:59") == []
    assert [u for u, _ in _due("19:05")] == ["sam"]
    loaded_client.post("/events", params={"username": "sam"}, json={"kind": "app_open"})
    assert [u for u, _ in _due("19:05")] == ["sam"], "opening the app is not reading"
    loaded_client.post("/events", params={"username": "sam"}, json={"kind": "chapter_complete", "ref": "John 3"})
    assert _due("19:05") == []


def test_the_message_names_todays_plan_reading(loaded_client: TestClient):
    loaded_client.put("/state", params={"username": "sam"}, json={"reminder_time": "07:00"})
    loaded_client.post("/plans/john-21/start", params={"username": "sam"})
    [(_user, note)] = _due("08:00")
    assert note["title"] == "Today in John in 21 Days" and note["body"] == "Day 1: John 1"


def test_the_message_falls_back_to_memory_verses(loaded_client: TestClient):
    loaded_client.put("/state", params={"username": "sam"}, json={"reminder_time": "07:00"})
    loaded_client.post("/memorize", params={"username": "sam"}, json={"ref": "Genesis 1:2"})
    [(_user, note)] = _due("08:00")
    assert note["body"] == "1 verse ready for review." and note["data"]["url"] == "/bible?tab=memorize"


async def test_sending_uses_a_once_key_per_day(monkeypatch):
    sent = []

    class _Resp:
        status = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class _Client:
        def post(self, url, json=None, headers=None, timeout=None):
            sent.append((url, json, headers))
            return _Resp()

    from services.common import http

    monkeypatch.setattr(http, "get_client", _Client)
    ok = await reminders.send("sam", {"title": "t", "body": "b"}, "2026-10-13", "http://telemetry:11438", "s3")
    assert ok
    url, body, headers = sent[0]
    assert url.endswith("/api/telemetry/notify") and headers == {"X-Internal-Secret": "s3"}
    assert body["once"] == "bible-nudge:2026-10-13" and body["user"] == "sam"
    assert body["category"] == "bible" and body["tag"] == "bible:reminder"


def test_a_failing_reminder_pass_is_logged_and_the_loop_continues(monkeypatch, caplog):
    """The loop used to suppress every exception, so a pass failing each time left no trace."""
    import asyncio
    import logging

    import pytest

    class _Stop(Exception):
        pass

    calls = {"pass": 0, "sleep": 0}

    async def failing(*_a):
        calls["pass"] += 1
        raise RuntimeError("telemetry gone")

    async def fake_sleep(_s):
        calls["sleep"] += 1
        if calls["sleep"] > 2:
            raise _Stop

    monkeypatch.setattr(reminders, "remind_once", failing)
    stub_sleep(monkeypatch, reminders, fake_sleep)
    with caplog.at_level(logging.WARNING), pytest.raises(_Stop):
        asyncio.run(reminders.reminder_loop(lambda: None, "http://telemetry:11438", "s"))
    assert calls["pass"] == 2
    assert sum("RuntimeError: telemetry gone" in r.getMessage() for r in caplog.records) == 2


def test_a_reminder_is_not_sent_hours_late(loaded_client: TestClient):
    """Setting 07:00 in the evening (or a late restart) must not push at once."""
    loaded_client.put("/state", params={"username": "sam"}, json={"reminder_time": "07:00"})
    assert [u for u, _ in _due("08:59")] == ["sam"]
    assert _due("09:00") == []
    assert _due("21:00") == []


def test_the_plan_link_is_url_encoded(loaded_client: TestClient):
    loaded_client.put("/state", params={"username": "sam"}, json={"reminder_time": "07:00"})
    loaded_client.post("/plans/john-21/start", params={"username": "sam"})
    [(_, note)] = _due("07:30")
    # The reader opens the whole chapter from ref, scrolled to the verse (the page
    # reads book= only as a study book id, so a chapter link never uses it).
    assert note["data"]["url"] == "/bible?tab=read&ref=John%201%3A1&verse=1#v1"
    lnk = note["data"]["link"]
    assert lnk["route"] == "bible"
    assert lnk["query"] == {"tab": "read", "ref": "John 1:1", "verse": "1"}
    assert lnk["hash"] == "v1"

RENGAGE_NOW = datetime(2026, 2, 10, 10, 0)
RENGAGE_TODAY = "2026-02-10"


class _HouseholdResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload or {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def json(self):
        return self._payload


class _HouseholdSession:
    def __init__(self, payload, fail=False):
        self._payload = payload
        self.fail = fail
        self.calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    def get(self, url, headers=None, timeout=None):
        self.calls += 1
        if self.fail:
            return _HouseholdResponse(500, {})
        return _HouseholdResponse(200, self._payload)


def _seed(engine, states, events):
    with Session(engine) as session:
        for username, fields in states.items():
            session.add(UserBibleState(username=username, **fields))
        for username, day, kind in events:
            session.add(ReadingEvent(username=username, day=day, kind=kind))
        session.commit()


def test_reengage_due_steps():
    today = "2026-02-10"
    assert reminders.reengage_due("2026-02-07", "", today) is True  # step 3 reached
    assert reminders.reengage_due("2026-02-07", today, today) is False  # never twice a day
    assert reminders.reengage_due("2026-02-07", "2026-02-09", today) is True  # nudged before the step date
    assert reminders.reengage_due("2026-02-03", "", today) is True  # step 7
    assert reminders.reengage_due("2026-01-27", "", today) is True  # step 14
    assert reminders.reengage_due("2026-01-11", "", today) is True  # step 30
    assert reminders.reengage_due("2026-01-11", today, today) is False  # already nudged at step 30
    assert reminders.reengage_due("2025-12-12", "", today) is True  # step 60: every 30 after 30
    assert reminders.reengage_due("2026-02-08", "", today) is False  # step 3 not reached yet
    assert reminders.reengage_due(None, "", today) is True  # never read: first check is day 3
    assert reminders.reengage_due(None, today, today) is False


def test_reengage_once_household(engine, monkeypatch):
    states = {
        "reader-a": {"reengage": True, "reminder_time": ""},   # read 10 days ago: due (step 7)
        "reader-b": {"reengage": True, "reminder_time": ""},   # read today: skip
        "reader-c": {"reengage": False, "reminder_time": ""},  # reengage off: skip
        "reader-d": {"reengage": True, "reminder_time": "07:00"},  # reminder set: skip
        "reader-f": {"reengage": True, "reminder_time": ""},   # read yesterday: not due yet
    }
    events = [
        ("reader-a", "2026-01-31", "chapter_complete"),
        ("reader-b", RENGAGE_TODAY, "chapter_complete"),
        ("reader-f", "2026-02-09", "chapter_complete"),
    ]
    _seed(engine, states, events)

    bodies = []

    async def fake_notify(body, telemetry=None, secret=None):
        bodies.append(body)
        return True

    household = _HouseholdSession({"usernames": ["reader-a", "reader-b", "reader-c", "reader-d", "reader-e", "reader-f"]})
    monkeypatch.setattr(reminders.aiohttp, "ClientSession", lambda *a, **k: household)
    monkeypatch.setattr(reminders.notify, "send", fake_notify)

    n = asyncio.run(
        reminders.reengage_once(
            engine, "http://telemetry:11438", "s3", "http://identity:11439", now=RENGAGE_NOW
        )
    )
    assert n == 2
    assert [body["user"] for body in bodies] == ["reader-a", "reader-e"]
    for body in bodies:
        assert body["kind"] == "bible_reengage"
        assert body["tag"] == "bible:reengage"
        assert body["once"] == f"bible-reengage:{RENGAGE_TODAY}"
        assert body["category"] == "bible"
        # Every nudge carries what to show: a title, a warm body and a link back to the reader.
        assert body["title"] == "Bible" and body["body"]
        # The shape telemetry's notify accepts (the same as the daily reminder's).
        assert "link" not in body and body["data"]["url"] == body["data"]["link"]["href"]
    # The reader with no state row got one, stamped today.
    with Session(engine) as session:
        assert session.get(UserBibleState, "reader-e").reengage_last_sent == RENGAGE_TODAY

    # Same hour again: nobody nudged twice.
    bodies.clear()
    n = asyncio.run(
        reminders.reengage_once(
            engine, "http://telemetry:11438", "s3", "http://identity:11439", now=RENGAGE_NOW
        )
    )
    assert n == 0
    assert bodies == []

    # Outside REENGAGE_HOUR: nothing sent, identity never consulted.
    household.calls = 0
    bodies.clear()
    n = asyncio.run(
        reminders.reengage_once(
            engine, "http://telemetry:11438", "s3", "http://identity:11439",
            now=datetime(2026, 2, 10, 9, 0),
        )
    )
    assert n == 0
    assert bodies == []
    assert household.calls == 0

    # Identity unreachable: nothing sent, warning logged.
    bodies.clear()
    broken = _HouseholdSession(None, fail=True)
    monkeypatch.setattr(reminders.aiohttp, "ClientSession", lambda *a, **k: broken)
    n = asyncio.run(
        reminders.reengage_once(
            engine, "http://telemetry:11438", "s3", "http://identity:11439", now=RENGAGE_NOW
        )
    )
    assert n == 0
    assert bodies == []


def test_reminder_loop_runs_reengage_after_remind(monkeypatch):
    calls = []

    async def fake_remind_once(*_a):
        calls.append("remind")

    async def fake_reengage_once(*_a):
        calls.append("reengage")
        return 0

    monkeypatch.setattr(reminders, "remind_once", fake_remind_once)
    monkeypatch.setattr(reminders, "reengage_once", fake_reengage_once)

    class _Stop(Exception):
        pass

    sleeps = {"n": 0}

    async def fake_sleep(_s):
        sleeps["n"] += 1
        if sleeps["n"] > 1:
            raise _Stop

    stub_sleep(monkeypatch, reminders, fake_sleep)
    import pytest

    with pytest.raises(_Stop):
        asyncio.run(
            reminders.reminder_loop(
                lambda: None, "http://telemetry:11438", "s", "http://identity:11439"
            )
        )
    assert calls == ["remind", "reengage"]


# --- Brief: VOTD, study, streak, reengage deep links, JSON encouragements ---


def _seed_state(engine, username="sam", **kwargs):
    with Session(engine) as session:
        state = session.get(UserBibleState, username)
        if state is None:
            state = UserBibleState(username=username, **kwargs)
            session.add(state)
        else:
            for k, v in kwargs.items():
                setattr(state, k, v)
        session.commit()


def test_votd_morning_reminder_fires_once_and_deep_links(loaded_client: TestClient, monkeypatch):
    from services.bible import votd as votd_mod

    engine = bible_main.app.state.engine
    _seed_state(engine, "sam", reminder_time="08:00")
    today = datetime.now().date().isoformat()
    now = datetime.now().replace(hour=8, minute=5, second=0, microsecond=0)

    with Session(engine) as session:
        pick = votd_mod.pick(session, day=now.date(), version="kjv")
        due = reminders.votd_due_now(session, now)

    assert len(due) == 1
    username, note = due[0]
    assert username == "sam"
    assert note["once"] == f"bible:votd:sam:{today}"
    link = note["data"]["link"]
    assert link["route"] == "bible"
    assert link["query"]["tab"] == "read"
    assert link["query"]["ref"] == f"{pick['osis']} {pick['chapter']}:{pick['verse']}"
    assert link["query"]["verse"] == str(pick["verse"])
    assert link["hash"] == f"v{pick['verse']}"
    assert note["data"]["url"] == link["href"]
    assert note["actions"] == [{"label": "Open", "type": "view", "url": link["href"]}]

    # once-per-day: sending with same once key relies on notify; due_now still returns it,
    # but the once key is stable.
    with Session(engine) as session:
        due2 = reminders.votd_due_now(session, now)
    assert due2[0][1]["once"] == note["once"]


def test_votd_reminder_respects_quiet_hours(loaded_client: TestClient):
    engine = bible_main.app.state.engine
    _seed_state(engine, "sam", reminder_time="08:00")
    now = datetime.now().replace(hour=22, minute=5, second=0, microsecond=0)
    with Session(engine) as session:
        assert reminders.votd_due_now(session, now) == []
    now = datetime.now().replace(hour=6, minute=30, second=0, microsecond=0)
    with Session(engine) as session:
        assert reminders.votd_due_now(session, now) == []


def test_study_reminder_deep_links_to_studies(loaded_client: TestClient):
    engine = bible_main.app.state.engine
    _seed_state(engine, "sam", last_study_book_id=7, last_study_section_ordinal=3)
    today = datetime.now().date().isoformat()
    with Session(engine) as session:
        msg = reminders.study_message_for(session, "sam", today)
    assert msg is not None
    link = msg["data"]["link"]
    assert link["route"] == "bible"
    assert link["query"]["tab"] == "studies"
    assert link["query"]["book"] == "7"
    assert link["query"]["ordinal"] == "3"
    assert msg["actions"][0]["url"] == link["href"]


def test_message_for_fallback_uses_votd(loaded_client: TestClient):
    from services.bible import votd as votd_mod

    engine = bible_main.app.state.engine
    _seed_state(engine, "sam", reminder_time="07:00", last_book="", last_chapter=0, last_study_book_id=0)
    today = datetime.now().date().isoformat()
    with Session(engine) as session:
        note = reminders.message_for(session, "sam", today)
        pick = votd_mod.pick(session, day=datetime.now().date(), version="kjv")
    link = note["data"]["link"]
    assert link["query"]["tab"] == "read"
    assert link["query"]["ref"] == f"{pick['osis']} {pick['chapter']}:{pick['verse']}"
    assert link["hash"] == f"v{pick['verse']}"
    assert note["actions"][0]["type"] == "view"


def test_streak_encouragement_deep_links(loaded_client: TestClient, monkeypatch):
    from services.bible import metrics as metrics_mod
    from services.bible import votd as votd_mod

    engine = bible_main.app.state.engine
    today = datetime.now().date().isoformat()
    # active study
    _seed_state(engine, "sam", reminder_time="07:00", last_study_book_id=5, last_study_section_ordinal=2)
    monkeypatch.setattr(metrics_mod, "compute", lambda *a, **k: {"read_streak_current": 5})
    with Session(engine) as session:
        msg = reminders.streak_message_for(session, "sam", today)
    assert msg["data"]["link"]["query"]["tab"] == "studies"
    assert msg["data"]["link"]["query"]["book"] == "5"
    assert msg["actions"][0]["url"] == msg["data"]["link"]["href"]

    # last reading chapter+verse
    _seed_state(engine, "sam", last_study_book_id=0, last_book="John", last_chapter=3, last_verse=16)
    with Session(engine) as session:
        msg = reminders.streak_message_for(session, "sam", today)
    assert msg["data"]["link"]["query"]["ref"] == "John 3:16"
    assert msg["data"]["link"]["hash"] == "v16"

    # VOTD fallback
    _seed_state(engine, "sam", last_study_book_id=0, last_book="", last_chapter=0, last_verse=0)
    with Session(engine) as session:
        msg = reminders.streak_message_for(session, "sam", today)
        pick = votd_mod.pick(session, day=datetime.now().date(), version="kjv")
    assert msg["data"]["link"]["query"]["ref"] == f"{pick['osis']} {pick['chapter']}:{pick['verse']}"


def test_reengage_nudge_deep_links_to_votd(loaded_client: TestClient):
    from services.bible import votd as votd_mod

    engine = bible_main.app.state.engine
    today = datetime.now().date().isoformat()
    with Session(engine) as session:
        note = reminders.reengage_message(3, session=session, today=today, version="kjv")
        pick = votd_mod.pick(session, day=datetime.now().date(), version="kjv")
    link = note["data"]["link"]
    assert link["query"]["tab"] == "read"
    assert link["query"]["ref"] == f"{pick['osis']} {pick['chapter']}:{pick['verse']}"
    assert link["hash"] == f"v{pick['verse']}"
    assert note["actions"][0]["url"] == link["href"]


def test_reengage_falls_back_to_today_when_no_bible(engine):
    # No bible imported in this engine
    with Session(engine) as session:
        note = reminders.reengage_message(3, session=session, today="2026-02-10", version="kjv")
    assert note["data"]["link"]["query"]["tab"] == "today"


def test_encouragements_load_from_json_and_env_override(tmp_path, monkeypatch):
    import json

    from services.bible import encouragement

    data = {
        "welcome_back": [{"osis": "John", "book": "John", "chapter": 3, "verse": 16, "end_verse": 16}],
        "streak_milestone": {"1": {"osis": "John", "book": "John", "chapter": 3, "verse": 16, "end_verse": 16}},
        "daily_encouragement": [{"osis": "John", "book": "John", "chapter": 3, "verse": 16, "end_verse": 16}],
        "templates": {"reengage": {"title": "Bible", "bodies": ["Test body."]}},
    }
    p = tmp_path / "enc.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("BIBLE_ENCOURAGEMENTS_PATH", str(p))
    encouragement._CACHE.update({"path": None, "mtime": None, "data": None})
    loaded = encouragement.load_encouragements()
    assert loaded["daily_encouragement"][0]["osis"] == "John"
    verse = encouragement.pick_daily_encouragement()
    assert verse.reference == "John 3:16"
    assert verse.book == "John"
    # no hardcoded text in python; with no session, text resolves to empty
    assert verse.text == ""


def test_no_hardcoded_verse_texts_in_python():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for name in ["encouragement.py", "reminders.py"]:
        text = (root / name).read_text(encoding="utf-8")
        # No known verse text fragments from the old hardcoded lists.
        assert "steadfast love of the LORD never ceases" not in text
        assert "lamp to my feet and a light to my path" not in text
        assert "All Scripture is breathed out by God" not in text
        assert "I can do all things through him" not in text
