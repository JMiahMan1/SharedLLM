"""Calibre book + Bible studies in Beloved: selected by the couple, shared by both.

The excerpt and the Scripture are fetched live, the model writes one JSON
study, and only that study and the couple's non-secret book list are kept.
Everyone who is not one of the two spouses gets the same 404 as Beloved.
"""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services.gateway import beloved_catalog, beloved_studies, private_chat
from services.gateway.tests.test_private_chat import PEOPLE, _as, _create, env  # noqa: F401  (env is a fixture)

TOKEN = "room123abc"
BASE = f"/api/private-chat/chats/{TOKEN}/beloved"
DAY = "2026-01-15"


@pytest.fixture
def studies(env, monkeypatch):  # noqa: F811  (the imported fixture)
    async def people():
        return dict(PEOPLE)

    monkeypatch.setattr(private_chat, "_people", people)
    assert _create(env).status_code == 200
    return env


def _choose(client, user="alex"):
    return client.put(f"{BASE}/study-sources", json={
        "enabled": True,
        "books": [{"id": 7, "title": "The Meaning of Marriage", "authors": "Timothy Keller"}],
    }, headers=_as(user))


def _prepare(monkeypatch):
    async def library():
        return "/library"

    async def excerpt(_path, book, section):
        return (f"Chapter {section} of {book['title']}: marriage is a covenant of grace.", f"Chapter {section}")

    async def exists(ref):
        return ref == "Ephesians 5:25"

    calls = {"llm": []}

    async def llm(messages):
        calls["llm"].append(messages)
        return {
            "title": "A Covenant of Grace",
            "scripture_ref": "Ephesians 5:25",
            "reflection": "Paul turns marriage toward self-giving love.",
            "discussion_questions": ["Where did you see grace this week?", "What would self-giving look like today?"],
            "prayer": "Lord, teach us to love as you love.",
        }

    monkeypatch.setattr(beloved_studies, "_library_path", library)
    monkeypatch.setattr(beloved_studies, "_calibre_excerpt", excerpt)
    monkeypatch.setattr(beloved_studies, "_scripture_exists", exists)
    monkeypatch.setattr(beloved_studies, "_llm_json", llm)
    return calls


# --- Who may see it -----------------------------------------------------------


@pytest.mark.parametrize("user", ["kid", "teen", "gran", "uncle", "nochat"])
def test_only_the_couple_reaches_study_routes(studies, user):
    c = studies["client"]
    answers = [
        c.get(f"{BASE}/calibre-books", headers=_as(user)),
        c.get(f"{BASE}/study-sources", headers=_as(user)),
        c.put(f"{BASE}/study-sources", json={"enabled": True}, headers=_as(user)),
        c.get(f"{BASE}/study/today?day={DAY}", headers=_as(user)),
        c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as(user)),
    ]
    for resp in answers:
        assert resp.status_code == 404, (user, resp.status_code, resp.text)
        assert "beloved" not in resp.text.lower()


# --- Searching the Calibre library -------------------------------------------


def test_calibre_search_says_cleanly_when_no_library_is_configured(studies, monkeypatch):
    async def no_library():
        return ""

    monkeypatch.setattr(beloved_studies, "_library_path", no_library)
    resp = studies["client"].get(f"{BASE}/calibre-books", headers=_as("alex"))
    assert resp.status_code == 200
    assert resp.json()["available"] is False
    assert resp.json()["books"] == []
    assert "Calibre" in resp.json()["reason"]


def test_calibre_search_returns_only_book_identity_and_tags(studies, monkeypatch):
    seen = {}

    async def library():
        return "/library"

    async def storage(path, body, **_kw):
        seen["path"], seen["body"] = path, body
        return {"books": [
            {"id": 7, "title": "The Meaning of Marriage", "authors": "Timothy Keller",
             "tags": ["Marriage", "Love"], "formats": ["EPUB"], "path": "/secret/path"},
            {"id": 8, "title": "Love & Respect", "authors": ["Emerson Eggerichs"], "tags": "not-a-list"},
        ]}

    monkeypatch.setattr(beloved_studies, "_library_path", library)
    monkeypatch.setattr(beloved_studies, "_storage_json", storage)
    resp = studies["client"].get(f"{BASE}/calibre-books?q=marriage&limit=5", headers=_as("sam"))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["available"] is True
    assert seen["path"] == "/calibre/books" and seen["body"]["q"] == "marriage"
    assert seen["body"]["limit"] == 5
    assert data["books"] == [
        {"id": 7, "title": "The Meaning of Marriage", "authors": "Timothy Keller",
         "tags": ["Marriage", "Love"]},
        {"id": 8, "title": "Love & Respect", "authors": "Emerson Eggerichs", "tags": []},
    ]
    assert "secret/path" not in resp.text
    assert "EPUB" not in resp.text


# --- Saving the couple's choices ---------------------------------------------


def test_study_sources_validate_books_and_the_toggle(studies):
    c = studies["client"]
    assert c.get(f"{BASE}/study-sources", headers=_as("alex")).json() == {
        "enabled": False, "books": [], "section_index": 0, "updated_at": 0,
    }

    assert c.put(f"{BASE}/study-sources", json={"enabled": "yes"}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/study-sources", json={"books": "Genesis"}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/study-sources", json={"books": [{"title": "No id"}]},
                 headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/study-sources", json={"section_index": -1}, headers=_as("alex")).status_code == 422
    too_many = [{"id": i, "title": f"Book {i}", "authors": "A"} for i in range(beloved_studies.MAX_STUDY_BOOKS + 1)]
    assert c.put(f"{BASE}/study-sources", json={"books": too_many}, headers=_as("alex")).status_code == 422

    saved = _choose(c)
    assert saved.status_code == 200, saved.text
    assert saved.json()["enabled"] is True
    assert saved.json()["books"] == [{"id": 7, "title": "The Meaning of Marriage", "authors": "Timothy Keller"}]
    assert saved.json()["section_index"] == 0
    assert saved.json()["updated_at"] > 0
    assert c.get(f"{BASE}/study-sources", headers=_as("sam")).json() == saved.json()


# --- Generating and sharing one day ------------------------------------------


def test_generate_uses_the_prompt_excerpt_and_bible_then_caches_for_both(studies, monkeypatch):
    calls = _prepare(monkeypatch)
    c = studies["client"]
    assert _choose(c).status_code == 200

    resp = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    study = resp.json()["study"]
    assert study["day"] == DAY
    assert study["title"] == "A Covenant of Grace"
    assert study["book_id"] == 7
    assert study["book_title"] == "The Meaning of Marriage"
    assert study["book_author"] == "Timothy Keller"
    assert study["section_label"] == "Chapter 1"
    assert study["scripture_ref"] == "Ephesians 5:25"
    assert study["discussion_questions"] == [
        "Where did you see grace this week?", "What would self-giving look like today?",
    ]
    assert study["prayer"] == "Lord, teach us to love as you love."
    assert study["generated_at"] > 0

    prompt = calls["llm"][0][0]["content"]
    assert "marriage is a covenant of grace" in prompt
    assert "The Meaning of Marriage" in prompt
    assert "{{excerpt}}" not in prompt

    for user in ("alex", "sam"):
        today = c.get(f"{BASE}/study/today?day={DAY}", headers=_as(user))
        assert today.status_code == 200, today.text
        assert today.json() == {"study": study, "enabled": True, "books_count": 1}

    disk = json.loads((studies["root"] / "beloved" / TOKEN / "daily_study.json").read_text())
    assert disk["day"] == DAY and disk["title"] == study["title"]


def test_advance_moves_to_the_next_section(studies, monkeypatch):
    calls = _prepare(monkeypatch)
    seen = []
    original = beloved_studies._calibre_excerpt

    async def record(path, book, section):
        seen.append(section)
        return await original(path, book, section)

    monkeypatch.setattr(beloved_studies, "_calibre_excerpt", record)
    c = studies["client"]
    assert _choose(c).status_code == 200

    first = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("sam"))
    assert first.status_code == 200, first.text
    assert first.json()["study"]["section_label"] == "Chapter 1"

    second = c.post(f"{BASE}/study/generate", json={"day": DAY, "advance": True}, headers=_as("alex"))
    assert second.status_code == 200, second.text
    assert second.json()["study"]["section_label"] == "Chapter 2"
    assert seen == [1, 2]
    assert c.get(f"{BASE}/study-sources", headers=_as("sam")).json()["section_index"] == 1
    assert len(calls["llm"]) == 2


def test_force_regenerates_without_moving_the_section(studies, monkeypatch):
    calls = _prepare(monkeypatch)
    c = studies["client"]
    assert _choose(c).status_code == 200
    c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    again = c.post(f"{BASE}/study/generate", json={"day": DAY, "force": True}, headers=_as("sam"))
    assert again.status_code == 200, again.text
    assert len(calls["llm"]) == 2
    assert c.get(f"{BASE}/study-sources", headers=_as("sam")).json()["section_index"] == 0
    assert again.json()["study"]["section_label"] == "Chapter 1"


def test_an_unknown_scripture_reference_falls_back_to_the_catalog(studies, monkeypatch):
    _prepare(monkeypatch)

    async def missing(_ref):
        return False

    monkeypatch.setattr(beloved_studies, "_scripture_exists", missing)
    c = studies["client"]
    assert _choose(c).status_code == 200
    study = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex")).json()["study"]
    expected = beloved_catalog.devotion_for_day(datetime(2026, 1, 15).date())["ref"]
    assert study["scripture_ref"] == expected


def test_generate_refuses_when_turned_off_or_no_books(studies, monkeypatch):
    _prepare(monkeypatch)
    c = studies["client"]
    assert c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex")).status_code == 409
    assert c.put(f"{BASE}/study-sources", json={"enabled": True}, headers=_as("alex")).status_code == 200
    assert c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex")).status_code == 409


def test_today_does_not_generate_and_reports_when_disabled(studies):
    c = studies["client"]
    data = c.get(f"{BASE}/study/today?day={DAY}", headers=_as("sam")).json()
    assert data == {"study": None, "enabled": False, "books_count": 0}


# --- The morning reminder names the cached study -----------------------------


def test_morning_devotion_uses_the_cached_study(studies, monkeypatch):
    from services.gateway.tests import test_beloved_encouragements as enc_tests

    enc_tests._DIRECTORY.clear()
    enc_tests._DIRECTORY.update({u: dict(p) for u, p in PEOPLE.items()})
    enc_tests._enroll()
    beloved_studies.save_sources(TOKEN, {
        "enabled": True, "books": [{"id": 7, "title": "The Meaning of Marriage", "authors": "Timothy Keller"}],
    })
    beloved_studies._save_daily(TOKEN, {
        "day": "2026-01-15", "title": "A Covenant of Grace", "book_id": 7,
        "book_title": "The Meaning of Marriage", "book_author": "Timothy Keller",
        "section_label": "Chapter 1", "scripture_ref": "Ephesians 5:25",
        "reflection": "Grace.", "discussion_questions": ["Talk?"], "prayer": "Lord, help us.",
        "generated_at": 1,
    })
    eight = datetime(2026, 1, 15, 8, 0, tzinfo=ZoneInfo("UTC")).timestamp()
    _sent, _redis = enc_tests._run(monkeypatch, eight)
    devotions = [n for n in enc_tests._SENT if str(n.get("tag", "")).startswith("beloved-devotion:")]
    assert len(devotions) == 2
    for notice in devotions:
        assert "Ephesians 5:25" in notice["body"]
        assert "A Covenant of Grace" in notice["body"]
        assert "The Meaning of Marriage" not in notice["body"]


def test_the_devotion_decision_prefers_the_study_ref_and_title():
    from services.gateway import beloved_encouragements as enc

    eight = datetime(2026, 1, 15, 8, 0, tzinfo=ZoneInfo("UTC")).timestamp()
    prefs = {"devotion_reminders": True, "devotion_hour": 8}
    body = enc.choose_devotion_message(
        prefs=prefs, other_name="Sam", now=eight, tz=ZoneInfo("UTC"), sent_today=False,
        study={"scripture_ref": "Ephesians 5:25", "title": "A Covenant of Grace"},
    )
    assert "Ephesians 5:25" in body and "A Covenant of Grace" in body
    assert "Sam" in body


def test_a_cached_study_from_another_day_is_not_today(studies):
    c = studies["client"]
    beloved_studies._save_daily(TOKEN, {
        "day": "2026-01-14", "title": "Yesterday", "book_id": 7, "book_title": "Book",
        "book_author": "A", "section_label": "Chapter 1", "scripture_ref": "John 3:16",
        "reflection": "R", "discussion_questions": ["Q"], "prayer": "P", "generated_at": 1,
    })
    assert c.get(f"{BASE}/study/today?day={DAY}", headers=_as("alex")).json()["study"] is None
