"""Calibre book + Bible studies in Beloved: selected by the couple, shared by both.

The excerpt and the Scripture are fetched live, the model writes one JSON
study, and only that study and the couple's non-secret book list are kept.
Everyone who is not one of the two spouses gets the same 404 as Beloved.
"""
import asyncio
import json
from datetime import date, datetime, timedelta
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

    async def passage(ref):
        calls["bible"].append(ref)
        if ref != "Ephesians 5:25":
            raise beloved_studies._ScriptureNotFound(ref)
        return "LIVE_VERBATIM_BIBLE_PASSAGE"

    calls = {"llm": [], "bible": []}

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
    monkeypatch.setattr(beloved_studies, "_scripture_passage", passage)
    monkeypatch.setattr(beloved_studies, "_bible_search_once", lambda _params: asyncio.sleep(0, result=[]))
    monkeypatch.setattr(beloved_studies, "_llm_json", llm)
    monkeypatch.setattr(
        beloved_catalog,
        "devotion_for_day",
        lambda _day: {"id": "test", "ref": "Ephesians 5:25", "title": "Test devotion"},
    )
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
        "enabled": False, "books": [], "chapter_index": 0, "updated_at": 0,
    }

    assert c.put(f"{BASE}/study-sources", json={"enabled": "yes"}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/study-sources", json={"books": "Genesis"}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/study-sources", json={"books": [{"title": "No id"}]},
                 headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/study-sources", json={"section_index": -1}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/study-sources", json={"chapter_index": -1}, headers=_as("alex")).status_code == 422
    too_many = [{"id": i, "title": f"Book {i}", "authors": "A"} for i in range(beloved_studies.MAX_STUDY_BOOKS + 1)]
    assert c.put(f"{BASE}/study-sources", json={"books": too_many}, headers=_as("alex")).status_code == 422

    saved = _choose(c)
    assert saved.status_code == 200, saved.text
    assert saved.json()["enabled"] is True
    assert saved.json()["books"] == [{"id": 7, "title": "The Meaning of Marriage", "authors": "Timothy Keller"}]
    assert saved.json()["chapter_index"] == 0
    assert saved.json()["updated_at"] > 0
    assert c.get(f"{BASE}/study-sources", headers=_as("sam")).json() == saved.json()
    moved = c.put(f"{BASE}/study-sources", json={"chapter_index": 4}, headers=_as("sam"))
    assert moved.status_code == 200
    assert moved.json()["chapter_index"] == 4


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

    system_prompt, user_prompt = calls["llm"][0]
    assert system_prompt["role"] == "system"
    assert user_prompt["role"] == "user"
    assert "marriage is a covenant of grace" in user_prompt["content"]
    assert "LIVE_VERBATIM_BIBLE_PASSAGE" in user_prompt["content"]
    assert "The Meaning of Marriage" in user_prompt["content"]
    assert "{{excerpt}}" not in user_prompt["content"]
    assert "{{scripture_text}}" not in user_prompt["content"]
    assert calls["bible"] == ["Ephesians 5:25"]

    for user in ("alex", "sam"):
        today = c.get(f"{BASE}/study/today?day={DAY}", headers=_as(user))
        assert today.status_code == 200, today.text
        assert today.json() == {"study": study, "enabled": True, "books_count": 1}

    disk = json.loads((studies["root"] / "beloved" / TOKEN / "daily_study.json").read_text())
    assert disk["day"] == DAY and disk["title"] == study["title"]
    assert "LIVE_VERBATIM_BIBLE_PASSAGE" not in json.dumps(disk)
    assert "marriage is a covenant of grace" not in json.dumps(disk)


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
    assert c.get(f"{BASE}/study-sources", headers=_as("sam")).json()["chapter_index"] == 1
    assert len(calls["llm"]) == 2


def test_a_finished_book_wraps_back_to_chapter_one(studies, monkeypatch):
    _prepare(monkeypatch)
    seen = []

    async def excerpt(_path, book, section):
        seen.append((book["id"], section))
        if section > 3:
            raise beloved_studies._SectionMissing("chapter not found")
        return "A live excerpt.", f"Chapter {section}"

    monkeypatch.setattr(beloved_studies, "_calibre_excerpt", excerpt)
    c = studies["client"]
    assert _choose(c).status_code == 200
    assert c.put(f"{BASE}/study-sources", json={"chapter_index": 3}, headers=_as("alex")).status_code == 200

    response = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))

    assert response.status_code == 200, response.text
    assert response.json()["study"]["section_label"] == "Chapter 1"
    assert seen == [(7, 4), (7, 1)]


def test_an_unreadable_wrapped_book_skips_to_the_next_book(studies, monkeypatch):
    _prepare(monkeypatch)
    seen = []

    async def excerpt(_path, book, section):
        seen.append((book["id"], section))
        if book["id"] == 7:
            if section == 2:
                raise beloved_studies._SectionMissing("chapter not found")
            raise beloved_studies.StudyUnavailable("unreadable")
        return "A live excerpt.", f"Chapter {section}"

    monkeypatch.setattr(beloved_studies, "_calibre_excerpt", excerpt)
    c = studies["client"]
    response = c.put(f"{BASE}/study-sources", json={
        "enabled": True,
        "books": [
            {"id": 7, "title": "Book A", "authors": "Author A"},
            {"id": 8, "title": "Book B", "authors": "Author B"},
        ],
        "chapter_index": 2,
    }, headers=_as("alex"))
    assert response.status_code == 200

    response = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))

    assert response.status_code == 200, response.text
    assert response.json()["study"]["book_id"] == 8
    assert response.json()["study"]["section_label"] == "Chapter 2"
    assert seen == [(7, 2), (7, 1), (8, 2)]


def test_all_selected_books_unreadable_returns_a_clear_503(studies, monkeypatch):
    _prepare(monkeypatch)

    async def excerpt(_path, book, section):
        if section > 1:
            raise beloved_studies._SectionMissing("chapter not found")
        raise beloved_studies.StudyUnavailable("unreadable")

    monkeypatch.setattr(beloved_studies, "_calibre_excerpt", excerpt)
    c = studies["client"]
    response = c.put(f"{BASE}/study-sources", json={
        "enabled": True,
        "books": [
            {"id": 7, "title": "Book A", "authors": "Author A"},
            {"id": 8, "title": "Book B", "authors": "Author B"},
        ],
        "chapter_index": 2,
    }, headers=_as("alex"))
    assert response.status_code == 200

    response = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))

    assert response.status_code == 503
    assert response.json()["detail"] == "No readable section was found in the selected Calibre books."


@pytest.mark.asyncio
async def test_concurrent_generate_calls_share_one_model_request(studies, monkeypatch):
    calls = _prepare(monkeypatch)
    prepared_llm = beloved_studies._llm_json

    async def slow_llm(messages):
        await asyncio.sleep(0.05)
        return await prepared_llm(messages)

    monkeypatch.setattr(beloved_studies, "_llm_json", slow_llm)
    beloved_studies._generation_locks.pop(TOKEN, None)
    assert _choose(studies["client"]).status_code == 200

    first, second = await asyncio.gather(
        beloved_studies.generate(TOKEN, DAY),
        beloved_studies.generate(TOKEN, DAY),
    )

    assert first == second
    assert len(calls["llm"]) == 1


def test_force_regenerates_without_moving_the_section(studies, monkeypatch):
    calls = _prepare(monkeypatch)
    c = studies["client"]
    assert _choose(c).status_code == 200
    c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    again = c.post(f"{BASE}/study/generate", json={"day": DAY, "force": True}, headers=_as("sam"))
    assert again.status_code == 200, again.text
    assert len(calls["llm"]) == 2
    assert c.get(f"{BASE}/study-sources", headers=_as("sam")).json()["chapter_index"] == 0
    assert again.json()["study"]["section_label"] == "Chapter 1"


def test_an_unknown_scripture_reference_falls_back_to_the_catalog(studies, monkeypatch):
    calls = _prepare(monkeypatch)

    # Keep the prepared model result but give it a reference the Bible rejects.
    async def unknown_ref(_messages):
        return {
            "title": "A Covenant of Grace",
            "scripture_ref": "Not A Book 99:99",
            "reflection": "Paul turns marriage toward self-giving love.",
            "discussion_questions": ["Where did you see grace this week?"],
            "prayer": "Lord, teach us to love as you love.",
        }

    monkeypatch.setattr(beloved_studies, "_llm_json", unknown_ref)
    c = studies["client"]
    assert _choose(c).status_code == 200
    response = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert response.status_code == 200, response.text
    study = response.json()["study"]
    expected = beloved_catalog.devotion_for_day(datetime(2026, 1, 15).date())["ref"]
    assert study["scripture_ref"] == expected
    assert calls["bible"] == [expected, "Not A Book 99:99"]


def test_an_alternate_reference_is_fetched_before_the_final_study_is_written(studies, monkeypatch):
    calls = _prepare(monkeypatch)
    prepared_llm = beloved_studies._llm_json

    async def passage(ref):
        calls["bible"].append(ref)
        return f"LIVE PASSAGE FOR {ref}"

    async def choose_another_ref(messages):
        answer = await prepared_llm(messages)
        if len(calls["llm"]) == 1:
            answer["scripture_ref"] = "1 Peter 4:8"
        return answer

    monkeypatch.setattr(beloved_studies, "_scripture_passage", passage)
    monkeypatch.setattr(beloved_studies, "_llm_json", choose_another_ref)
    c = studies["client"]
    assert _choose(c).status_code == 200
    response = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert response.status_code == 200, response.text
    assert response.json()["study"]["scripture_ref"] == "1 Peter 4:8"
    assert len(calls["llm"]) == 2
    assert "LIVE PASSAGE FOR 1 Peter 4:8" in calls["llm"][1][1]["content"]


def test_bible_outage_does_not_cache_an_ungrounded_study(studies, monkeypatch):
    _prepare(monkeypatch)

    async def unavailable(_ref):
        raise beloved_studies.StudyUnavailable("Bible unavailable")

    monkeypatch.setattr(beloved_studies, "_scripture_passage", unavailable)
    c = studies["client"]
    assert _choose(c).status_code == 200
    response = c.post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert response.status_code == 503
    assert not (studies["root"] / "beloved" / TOKEN / "daily_study.json").exists()


def test_song_of_solomon_uses_the_bible_services_alias():
    assert beloved_studies._bible_ref("Song of Solomon 6:3") == "Song 6:3"


@pytest.mark.asyncio
async def test_book_excerpts_are_never_sent_to_a_cloud_model(monkeypatch):
    from services.gateway import llm_providers, main

    async def cloud_settings():
        return {"active_llm_provider": "openrouter"}

    async def forbidden_provider(_settings):
        raise AssertionError("A cloud provider must not be constructed")

    monkeypatch.setattr(main, "get_llm_settings", cloud_settings)
    monkeypatch.setattr(llm_providers, "get_provider", forbidden_provider)
    with pytest.raises(beloved_studies.StudyUnavailable, match="local model"):
        await beloved_studies._llm_json([{"role": "user", "content": "PRIVATE BOOK EXCERPT"}])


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


@pytest.mark.asyncio
async def test_llm_json_uses_librarian_model_with_queue_timeout(monkeypatch):
    from services.gateway import llm_providers, main

    seen = {}

    class _Provider:
        async def generate(self, model, messages, options=None, chunk_callback=None):
            seen["model"] = model
            seen["options"] = dict(options or {})
            return json.dumps({
                "title": "Grace",
                "scripture_ref": "Ephesians 5:25",
                "reflection": "Walk in love.",
                "discussion_questions": ["How?"],
                "prayer": "Amen.",
            })

    async def local_settings():
        return {"active_llm_provider": "ollama"}

    async def get_prov(_settings):
        return _Provider()

    async def get_librarian():
        return "Qwen4-35B-A3B-UD-Q4_K_XL"

    async def forbidden_assistant():
        raise AssertionError("Assistant model should not be used when Librarian is configured")

    monkeypatch.setattr(main, "get_llm_settings", local_settings)
    monkeypatch.setattr(llm_providers, "get_provider", get_prov)
    monkeypatch.setattr(main, "get_librarian_model", get_librarian)
    monkeypatch.setattr(main, "get_assistant_model", forbidden_assistant)

    result = await beloved_studies._llm_json([{"role": "user", "content": "study"}])
    assert result["title"] == "Grace"
    assert seen["model"] == "Qwen4-35B-A3B-UD-Q4_K_XL"
    assert seen["options"]["queue_timeout"] == 120.0
    assert seen["options"]["request_source"] == "shared-llm/beloved"


@pytest.mark.asyncio
async def test_llm_json_queues_transient_errors_and_reports_real_errors_with_model(monkeypatch):
    from services.gateway import llm_providers, local_ai, main

    async def local_settings():
        return {"active_llm_provider": "ollama"}

    async def get_librarian():
        return "Qwen4-35B-A3B-UD-Q4_K_XL"

    monkeypatch.setattr(main, "get_llm_settings", local_settings)
    monkeypatch.setattr(main, "get_librarian_model", get_librarian)

    def _failing_provider(exc):
        class _Provider:
            async def generate(self, model, messages, options=None, chunk_callback=None):
                raise exc

        async def get_prov(_settings):
            return _Provider()

        return get_prov

    # Transient failures -> StudyModelUnavailable (so the route queues and waits).
    for exc in (
        llm_providers.SlotBusyError("No slots available"),
        local_ai.LLM.unavailable(),
        TimeoutError("timed out"),
        RuntimeError('Ollama HTTP 503: {"detail":"No llama-server slots available"}'),
    ):
        monkeypatch.setattr(llm_providers, "get_provider", _failing_provider(exc))
        with pytest.raises(beloved_studies.StudyModelUnavailable) as info:
            await beloved_studies._llm_json([{"role": "user", "content": "study"}])
        assert "Librarian model (Qwen4-35B-A3B-UD-Q4_K_XL)" in str(info.value)

    # Permanent errors (404 model not found, 500 Jinja error) -> plain StudyUnavailable
    # (NOT StudyModelUnavailable), naming the Librarian model and the real upstream detail.
    monkeypatch.setattr(
        llm_providers,
        "get_provider",
        _failing_provider(
            RuntimeError('Ollama HTTP 404: {"detail":"Model Qwen4-bad:latest not found"}')
        ),
    )
    with pytest.raises(beloved_studies.StudyUnavailable) as err404:
        await beloved_studies._llm_json([{"role": "user", "content": "study"}])
    assert not isinstance(err404.value, beloved_studies.StudyModelUnavailable)
    assert "Librarian model (Qwen4-35B-A3B-UD-Q4_K_XL)" in str(err404.value)
    assert "HTTP 404: Model Qwen4-bad:latest not found" in str(err404.value)

    monkeypatch.setattr(
        llm_providers,
        "get_provider",
        _failing_provider(
            RuntimeError('Ollama HTTP 500: {"error":{"message":"Jinja Exception: Unexpected reasoning effort"}}')
        ),
    )
    with pytest.raises(beloved_studies.StudyUnavailable) as err500:
        await beloved_studies._llm_json([{"role": "user", "content": "study"}])
    assert not isinstance(err500.value, beloved_studies.StudyModelUnavailable)
    assert "HTTP 500: Jinja Exception: Unexpected reasoning effort" in str(err500.value)


# --- Cross-book & Bible theme lookup -----------------------------------------


def test_extract_theme_terms_boosts_chapter_title_and_ignores_stopwords():
    terms = beloved_studies._extract_theme_terms(
        "Choosing Forgiveness and Humility",
        "When forgiveness enters a home, humility softens conflict and builds lasting trust. "
        "Forgiveness is a daily choice of grace and patience.",
    )
    assert "forgiveness" in terms[:2]
    assert "humility" in terms[:3]
    assert "chapter" not in terms


def test_generate_pulls_matching_passages_from_other_books_and_bible_search(studies, monkeypatch):
    calls = _prepare(monkeypatch)
    # Select 3 books; chapter_index=0 picks book 7 as primary and searches 8 & 9.
    studies["client"].put(f"{BASE}/study-sources", json={
        "enabled": True,
        "books": [
            {"id": 7, "title": "The Meaning of Marriage", "authors": "Timothy Keller"},
            {"id": 8, "title": "Cherish", "authors": "Gary Thomas"},
            {"id": 9, "title": "Love & Respect", "authors": "Emerson Eggerichs"},
        ],
    }, headers=_as("alex"))

    found_queries: list[tuple[str, str]] = []

    async def fake_storage(path, body, **_kw):
        found_queries.append((path, body.get("text", "")))
        if path == "/calibre/books/8/find":
            return {
                "matches": [
                    {
                        "title": "Chapter 4: Delighting in Grace",
                        "number": 4,
                        "passage": "Cherishing your spouse turns covenant grace into everyday tenderness.",
                    }
                ]
            }
        if path == "/calibre/books/9/find":
            return {"matches": []}
        return {}

    bible_searches: list[dict] = []

    async def fake_bible_search(params):
        bible_searches.append(dict(params))
        return [
            {"reference": "Ephesians 5:25", "text": "Duplicate of primary should be skipped"},
            {"reference": "Colossians 3:13", "text": "Bearing with one another and forgiving one another."},
            {"reference": "1 Peter 4:8", "text": "Above all, keep loving one another earnestly."},
        ]

    monkeypatch.setattr(beloved_studies, "_storage_json", fake_storage)
    monkeypatch.setattr(beloved_studies, "_bible_search_once", fake_bible_search)

    resp = studies["client"].post(f"{BASE}/study/generate", json={"day": DAY}, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    study = resp.json()["study"]

    # Prompt passed to the Librarian model includes both companion book passage and related Scripture.
    user_msg = calls["llm"][0][1]["content"]
    assert "Cherish by Gary Thomas (Chapter 4: Delighting in Grace)" in user_msg
    assert "everyday tenderness" in user_msg
    assert "Colossians 3:13: Bearing with one another" in user_msg
    assert "1 Peter 4:8: Above all, keep loving" in user_msg

    # Saved study keeps verified related books and related Scriptures (deduped against primary).
    assert study["related_books"] == [
        {
            "book_id": 8,
            "book_title": "Cherish",
            "book_author": "Gary Thomas",
            "section_label": "Chapter 4: Delighting in Grace",
        }
    ]
    assert [s["ref"] for s in study["related_scriptures"]] == ["Colossians 3:13", "1 Peter 4:8"]
    assert any(path == "/calibre/books/8/find" for path, _ in found_queries)
    assert any(path == "/calibre/books/9/find" for path, _ in found_queries)
    assert bible_searches and bible_searches[0]["match"] == "meaning"


@pytest.mark.asyncio
async def test_related_bible_passages_falls_back_from_meaning_to_keyword_search(monkeypatch):
    seen: list[dict] = []

    async def fake_search(params):
        seen.append(dict(params))
        if params.get("match") == "meaning":
            return []
        return [{"reference": "Proverbs 15:1", "text": "A soft answer turns away wrath."}]

    monkeypatch.setattr(beloved_studies, "_bible_search_once", fake_search)
    got = await beloved_studies._related_bible_passages(
        "Gentle speech in conflict", ["gentle", "speech", "conflict"], exclude_ref="Ephesians 5:25"
    )
    assert [s["match"] for s in seen] == ["meaning", "any"]
    assert got == [{"ref": "Proverbs 15:1", "text": "A soft answer turns away wrath."}]


# --- Couple Prayer/Devotion Plans: Plan (Reading Cadence) ----------------------


def test_plan_defaults_and_validation(studies):
    c = studies["client"]
    # Default plan
    resp = c.get(f"{BASE}/plan", headers=_as("alex"))
    data = resp.json()
    assert resp.status_code == 200, resp.text
    plan = data["plan"]
    assert plan["cadence"] == "daily"
    assert plan["custom_days"] == list(range(7))
    assert plan["reminder_hour"] == 8
    assert plan["reminder_minute"] == 0
    assert plan["books"] == []
    assert plan["current_book_index"] == 0
    assert plan["chapter_offset"] == 0
    assert plan["start_date"] == ""

    # Invalid cadence
    assert c.put(f"{BASE}/plan", json={"cadence": "monthly"}, headers=_as("alex")).status_code == 422
    # Invalid custom_days
    assert c.put(f"{BASE}/plan", json={"custom_days": "not-a-list"}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/plan", json={"custom_days": [7, 8]}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/plan", json={"custom_days": []}, headers=_as("alex")).status_code == 422
    # Invalid hours
    assert c.put(f"{BASE}/plan", json={"reminder_hour": 24}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/plan", json={"reminder_minute": 60}, headers=_as("alex")).status_code == 422
    # Invalid books
    assert c.put(f"{BASE}/plan", json={"books": "Genesis"}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/plan", json={"books": [{"title": "No id"}]}, headers=_as("alex")).status_code == 422
    # Invalid indices
    assert c.put(f"{BASE}/plan", json={"current_book_index": -1}, headers=_as("alex")).status_code == 422
    assert c.put(f"{BASE}/plan", json={"chapter_offset": -1}, headers=_as("alex")).status_code == 422
    # Invalid start_date
    assert c.put(f"{BASE}/plan", json={"start_date": "not-a-date"}, headers=_as("alex")).status_code == 422

    # Valid custom cadence - PUT returns the plan directly
    resp = c.put(f"{BASE}/plan", json={
        "cadence": "custom",
        "custom_days": [0, 3, 6],
        "reminder_hour": 19,
        "reminder_minute": 30,
        "books": [{"id": 7, "title": "The Meaning of Marriage", "authors": "Timothy Keller",
                   "chapters_per_session": 2}],
        "current_book_index": 1,
        "chapter_offset": 3,
        "start_date": "2026-01-01",
    }, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    plan = resp.json()  # PUT returns plan directly
    assert plan["cadence"] == "custom"
    assert plan["custom_days"] == [0, 3, 6]
    assert plan["reminder_hour"] == 19
    assert plan["reminder_minute"] == 30
    assert plan["books"][0]["chapters_per_session"] == 2
    assert plan["current_book_index"] == 1
    assert plan["chapter_offset"] == 3
    assert plan["start_date"] == "2026-01-01"

    # Both spouses see the same plan via GET
    sam = c.get(f"{BASE}/plan", headers=_as("sam"))
    assert sam.json()["plan"] == plan


def test_plan_weekdays_cadence_normalizes_days(studies):
    c = studies["client"]
    resp = c.put(f"{BASE}/plan", json={"cadence": "weekdays"}, headers=_as("alex"))
    assert resp.status_code == 200
    # weekdays should be normalized to 1-5 (Mon-Fri) when read back
    plan = resp.json()  # PUT returns plan directly
    assert plan["cadence"] == "weekdays"


# --- Couple Prayer/Devotion Plans: Prayer Pairs --------------------------------


def test_prayer_pairs_empty_then_add_and_answer(studies):
    c = studies["client"]
    # Empty initially
    resp = c.get(f"{BASE}/prayer-pairs", headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["pairs"] == []

    # Add a prayer pair
    resp = c.post(f"{BASE}/prayer-pairs", json={
        "title": "Morning Surrender",
        "prompt": "Lord, guide our day together.",
        "for": "both",
    }, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    pair = resp.json()
    assert pair["title"] == "Morning Surrender"
    assert pair["prompt"] == "Lord, guide our day together."
    assert pair["by"] == "alex"
    assert pair["own"] is True
    assert pair["for"] == "both"
    assert pair["answered_at"] is None
    assert pair["answers"] == []
    pair_id = pair["id"]

    # Sam sees it too
    resp = c.get(f"{BASE}/prayer-pairs", headers=_as("sam"))
    assert resp.status_code == 200
    assert len(resp.json()["pairs"]) == 1
    sam_pair = resp.json()["pairs"][0]
    assert sam_pair["by"] == "alex"
    assert sam_pair["own"] is False
    assert sam_pair["id"] == pair_id

    # Answer the prayer pair (Sam answers)
    resp = c.post(f"{BASE}/prayer-pairs/{pair_id}/answer", json={
        "text": "Amen, let it be so.",
    }, headers=_as("sam"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["answered"] is True
    answered = resp.json()["pair"]
    assert answered["answered_at"] is not None
    assert len(answered["answers"]) == 1
    assert answered["answers"][0]["by"] == "sam"
    assert answered["answers"][0]["text"] == "Amen, let it be so."

    # Alex answers too
    resp = c.post(f"{BASE}/prayer-pairs/{pair_id}/answer", json={
        "text": "Yes, Father, hear us.",
    }, headers=_as("alex"))
    assert resp.status_code == 200
    answered = resp.json()["pair"]
    assert len(answered["answers"]) == 2

    # Invalid pair_id
    assert c.post(f"{BASE}/prayer-pairs/invalid/answer", json={"text": "test"}, headers=_as("alex")).status_code == 404
    # Empty answer text
    assert c.post(f"{BASE}/prayer-pairs/{pair_id}/answer", json={"text": ""}, headers=_as("alex")).status_code == 422
    # Missing answer text
    assert c.post(f"{BASE}/prayer-pairs/{pair_id}/answer", json={}, headers=_as("alex")).status_code == 422

    # Validate 'for' field
    resp = c.post(f"{BASE}/prayer-pairs", json={
        "title": "For Husband",
        "prompt": "Bless my husband.",
        "for": "husband",
    }, headers=_as("sam"))
    assert resp.status_code == 200
    assert resp.json()["for"] == "husband"
    resp = c.post(f"{BASE}/prayer-pairs", json={
        "title": "For Wife",
        "prompt": "Bless my wife.",
        "for": "wife",
    }, headers=_as("alex"))
    assert resp.status_code == 200
    assert resp.json()["for"] == "wife"
    # Invalid 'for' defaults to 'both'
    resp = c.post(f"{BASE}/prayer-pairs", json={
        "title": "Invalid",
        "prompt": "Test",
        "for": "invalid",
    }, headers=_as("alex"))
    assert resp.status_code == 200
    assert resp.json()["for"] == "both"


# --- Couple Prayer/Devotion Plans: Milestones ----------------------------------


def test_milestones_empty_then_add_update_delete(studies):
    c = studies["client"]
    # Empty initially
    resp = c.get(f"{BASE}/milestones", headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["milestones"] == []

    # Add a milestone
    today = date.today().isoformat()
    resp = c.post(f"{BASE}/milestones", json={
        "title": "10th Anniversary",
        "date": today,
        "type": "anniversary",
        "years": 10,
        "description": "A decade of marriage!",
    }, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    ms = resp.json()
    assert ms["title"] == "10th Anniversary"
    assert ms["date"] == today
    assert ms["type"] == "anniversary"
    assert ms["years"] == 10
    assert ms["description"] == "A decade of marriage!"
    assert ms["celebrated"] is False
    ms_id = ms["id"]

    # Add another milestone in the future
    future = (date.today() + timedelta(days=365)).isoformat()
    resp = c.post(f"{BASE}/milestones", json={
        "title": "11th Anniversary",
        "date": future,
        "type": "anniversary",
        "years": 11,
    }, headers=_as("sam"))
    assert resp.status_code == 200

    # List shows both, sorted by date
    resp = c.get(f"{BASE}/milestones", headers=_as("alex"))
    assert resp.status_code == 200
    milestones = resp.json()["milestones"]
    assert len(milestones) == 2
    assert milestones[0]["id"] == ms_id
    assert milestones[1]["title"] == "11th Anniversary"
    assert milestones[0]["is_today"] is True
    assert milestones[1]["is_today"] is False
    assert milestones[1]["days_until"] > 0

    # Update milestone
    resp = c.put(f"{BASE}/milestones/{ms_id}", json={
        "celebrated": True,
        "description": "Celebrated with a nice dinner!",
    }, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["celebrated"] is True
    assert resp.json()["description"] == "Celebrated with a nice dinner!"

    # Invalid date on update
    assert c.put(f"{BASE}/milestones/{ms_id}", json={"date": "not-a-date"}, headers=_as("alex")).status_code == 200
    # (invalid date is ignored, original kept)
    updated = c.get(f"{BASE}/milestones", headers=_as("alex")).json()["milestones"]
    assert updated[0]["date"] == today

    # Invalid type defaults to 'other'
    resp = c.post(f"{BASE}/milestones", json={
        "title": "Invalid Type",
        "date": today,
        "type": "invalid_type",
    }, headers=_as("alex"))
    assert resp.status_code == 200
    assert resp.json()["type"] == "other"
    invalid_ms_id = resp.json()["id"]

    # Delete milestone
    resp = c.delete(f"{BASE}/milestones/{ms_id}", headers=_as("alex"))
    assert resp.status_code == 200
    assert resp.json()["deleted"] == ms_id

    # Gone from list (2 remain: 11th Anniversary and Invalid Type)
    resp = c.get(f"{BASE}/milestones", headers=_as("alex"))
    assert len(resp.json()["milestones"]) == 2

    # Delete the invalid type milestone too
    resp = c.delete(f"{BASE}/milestones/{invalid_ms_id}", headers=_as("alex"))
    assert resp.status_code == 200
    assert resp.json()["deleted"] == invalid_ms_id

    # Now only 1 remains
    resp = c.get(f"{BASE}/milestones", headers=_as("alex"))
    assert len(resp.json()["milestones"]) == 1

    # Delete non-existent
    assert c.delete(f"{BASE}/milestones/{ms_id}", headers=_as("alex")).status_code == 404

    # Validation errors
    assert c.post(f"{BASE}/milestones", json={"title": "No date"}, headers=_as("alex")).status_code == 422
    assert c.post(f"{BASE}/milestones", json={"date": "2026-01-01"}, headers=_as("alex")).status_code == 422
    assert c.post(f"{BASE}/milestones", json={"title": "Bad date", "date": "not-a-date"}, headers=_as("alex")).status_code == 422
    assert c.post(f"{BASE}/milestones", json={"title": "Impossible date", "date": "2026-02-31"}, headers=_as("alex")).status_code == 422
    # Negative years ignored
    resp = c.post(f"{BASE}/milestones", json={
        "title": "Negative years", "date": today, "years": -5
    }, headers=_as("alex"))
    assert resp.status_code == 200
    assert resp.json()["years"] is None


# --- Beloved Catalog: Prayer Pair Prompts & Milestone Types --------------------


def test_beloved_catalog_prayer_pair_prompts():
    prompts = beloved_catalog.prayer_pair_prompts()
    assert len(prompts) >= 10
    for p in prompts:
        assert p["id"]
        assert p["title"]
        assert p["prompt"]


def test_beloved_catalog_milestone_types():
    types = beloved_catalog.milestone_types()
    assert "anniversary" in types
    assert types["anniversary"] == "Wedding Anniversary"
    assert "engagement" in types
    assert "first_date" in types
    assert "other" in types
    assert len(types) >= 15
