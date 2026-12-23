"""Catechism/doctrine Q&A: grounded in stored documents, verified after.

The same two layers as the study-ask tests pin here. The prompt carries the
stored entries and nothing else, the selection is deterministic, the persona
quotes only what it was given, and the route verifies every citation marker
and Scripture reference against the store and the corpus before a chip is
returned -- a hallucinated citation comes back named, never served as fact.
The gateway is stubbed at the HTTP boundary, exactly as in
``test_bible_study_ask.py``.
"""

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from services.bible import doctrine, study_ask, study_sources
from services.bible.models import DoctrinalDocument, ReadingEvent

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, status: int, body: object):
        self.status = status
        self._body = body

    async def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    def __init__(self, response: _Response | None, *, boom: Exception | None = None):
        self._response = response
        self._boom = boom
        self.calls: list[tuple[str, dict, dict]] = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append((url, json or {}, headers or {}))
        if self._boom is not None:
            raise self._boom
        if self._response is None:
            raise AssertionError("unexpected call to the gateway")
        return self._response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _patch_gateway(monkeypatch, answer: str = "The church teaches one God in three persons. [wsc Q.6]"):
    session = _Session(_Response(200, {"choices": [{"message": {"content": answer}}]}))
    monkeypatch.setattr(study_ask.aiohttp, "ClientSession", lambda **kwargs: session)

    async def no_sources(**_kwargs):
        return {"related": [], "library": [], "web": []}

    monkeypatch.setattr(study_sources, "gather", no_sources)
    return session


# the persona


def test_the_doctrine_persona_never_quotes_from_memory():
    system = doctrine.system_prompt("adult")
    assert "traditional, historic Christian teaching" in system
    assert "[document-slug label]" in system
    assert "without inventing a citation" in system
    assert "Name any other passage by its reference" in system


def test_the_depth_changes_the_words_not_the_rules():
    child = doctrine.system_prompt("child")
    adult = doctrine.system_prompt("adult")
    assert "three or four sentences" in child and "without inventing a citation" in child
    assert "a few paragraphs or a short list" in adult
    assert "three or four sentences" not in adult


def test_an_unknown_depth_is_refused():
    with pytest.raises(doctrine.DoctrineError):
        doctrine.system_prompt("toddler")


# what the model is shown


def test_the_prompt_carries_the_stored_entries_and_the_question():
    items = [doctrine.SelectedItem(
        slug="wsc", name="Westminster Shorter Catechism", label="Q.6",
        text="Q. How many persons are there in the Godhead?\nA. There are three persons.",
    )]
    prompt = doctrine.build_prompt(question="What is the Trinity?", items=items)
    assert "[wsc Q.6] Q. How many persons are there in the Godhead?" in prompt
    assert "Stored catechism and confession entries" in prompt
    assert prompt.index("Stored catechism") < prompt.index("Question:")
    assert "quote stored entries only as they are written above" in prompt


def test_the_prompt_says_when_nothing_matched():
    prompt = doctrine.build_prompt(question="What about football?", items=[])
    assert "No stored catechism entry matched this question." in prompt


def test_the_prompt_carries_the_passage_when_one_was_asked():
    verse = {"reference": "Genesis 1:1", "text": "Verse 1:1 in GEN."}
    prompt = doctrine.build_prompt(
        question="Who created?", reference="Genesis 1:1", verses=[verse], items=[]
    )
    assert "Passage on screen: Genesis 1:1" in prompt
    assert "Scripture:\nGenesis 1:1 Verse 1:1 in GEN." in prompt


def test_no_passage_section_when_none_was_asked():
    prompt = doctrine.build_prompt(question="Who created?", items=[])
    assert "Passage on screen" not in prompt
    assert "No passage was asked about" in prompt


def test_an_empty_question_is_refused():
    with pytest.raises(doctrine.DoctrineError) as exc:
        doctrine.build_prompt(question="   ", items=[])
    assert "Ask a question" in str(exc.value)


def test_an_oversized_question_names_the_limit_not_the_text():
    with pytest.raises(doctrine.DoctrineError) as exc:
        doctrine.build_prompt(question="x" * 2001, items=[])
    assert "2001" in str(exc.value) and "2000" in str(exc.value)


# deterministic selection


def _install_wsc(session):
    bundle = {"documents": [doc for doc in doctrine.load_bundled() if doc["slug"] == "wsc"]}
    for document in doctrine.validate_payload(bundle):
        doctrine.import_document(session, document, source="bundled")


def test_selection_picks_the_entry_the_words_name(session):
    _install_wsc(session)
    first, _skipped = doctrine.select_items(session, "How many persons are there in the Godhead?")
    again, _skipped = doctrine.select_items(session, "How many persons are there in the Godhead?")
    assert first == again  # deterministic: same question, same entries
    assert first[0].slug == "wsc" and first[0].label == "Q.6"


def test_topics_bridge_words_the_item_text_never_uses(session):
    _install_wsc(session)
    selected, _skipped = doctrine.select_items(session, "What is the Trinity?")
    labels = [item.label for item in selected]
    assert "Q.6" in labels  # the entry says "three persons in the Godhead", never "trinity"


def test_nothing_scores_selects_nothing(session):
    _install_wsc(session)
    selected, skipped = doctrine.select_items(session, "Who won the match?")
    assert selected == [] and skipped == 0


def test_selection_is_capped_and_skips_are_counted(session):
    document = {
        "slug": "wide", "name": "Wide Document", "license": "public-domain", "complete": True,
        "items": [{"label": f"{i}", "text": f"providence provision point number {i}"} for i in range(1, 21)],
    }
    doctrine.import_document(session, document, source="admin")
    selected, skipped = doctrine.select_items(session, "What is providence?")
    assert len(selected) == doctrine.MAX_DOC_ITEMS
    assert skipped == 8  # 20 scored, 12 selected
    assert all(item.slug == "wide" for item in selected)


# the store


def test_the_bundled_starter_loads_and_is_honest_about_being_partial():
    slugs = {doc["slug"]: doc for doc in doctrine.load_bundled()}
    assert slugs["wsc"]["complete"] is False
    assert slugs["apostles-creed"]["complete"] is True and len(slugs["apostles-creed"]["items"]) == 12
    for document in slugs.values():
        assert document["license"] == "public-domain"


def test_ensure_bundled_installs_the_starter_once(session):
    doctrine.ensure_bundled(session)
    doctrine.ensure_bundled(session)
    names = session.exec(select(DoctrinalDocument)).all()
    assert len(names) == 3
    assert all(doc.source == "bundled" for doc in names)


def test_ensure_bundled_never_clobbers_a_document_the_operator_reimported(session):
    replacement = {
        "slug": "wsc", "name": "Westminster Shorter Catechism (complete)", "license": "public-domain",
        "complete": True, "items": [{"label": "Q.1", "text": "Q. What is the chief end of man?"}],
    }
    doctrine.import_document(session, replacement, source="admin")
    doctrine.ensure_bundled(session)
    (document,) = session.exec(select(DoctrinalDocument).where(DoctrinalDocument.slug == "wsc")).all()
    assert document.name == "Westminster Shorter Catechism (complete)"
    assert document.complete is True and document.source == "admin"


def test_a_reimport_replaces_the_items_wholesale(session):
    document = {
        "slug": "heidelberg", "name": "Heidelberg Catechism", "license": "public-domain",
        "complete": True, "items": [{"label": "Q.1", "text": "first"}, {"label": "Q.2", "text": "second"}],
    }
    doctrine.import_document(session, document, source="admin")
    document["items"] = [{"label": "Q.1", "text": "revised"}]
    doctrine.import_document(session, document, source="admin")
    documents = session.exec(select(DoctrinalDocument)).all()
    assert len(documents) == 1
    stored = {doc["slug"]: doc for doc in doctrine.list_documents(session)}["heidelberg"]
    assert stored["items"] == [{"label": "Q.1", "text": "revised"}]


def test_list_documents_returns_documents_with_their_items_in_order(session):
    doctrine.ensure_bundled(session)
    documents = doctrine.list_documents(session)
    wsc = next(doc for doc in documents if doc["slug"] == "wsc")
    assert [item["label"] for item in wsc["items"]] == [f"Q.{i}" for i in range(1, 11)]
    assert wsc["items"][0]["text"].startswith("Q. What is the chief end of man?")


# import validation


@pytest.mark.parametrize(
    "payload,fragment",
    [
        ({}, "documents"),
        ({"documents": []}, "documents"),
        ({"documents": [], "extra": 1}, "Only 'documents' is allowed"),
        ({"documents": [{"slug": "wsc"}]}, "name"),
        ({"documents": [{"slug": "wsc", "name": "WSC", "items": [{"label": "1", "text": "x"}]}]}, "license"),
        (
            {"documents": [{"slug": "wsc", "name": "WSC", "license": "copyrighted",
                            "items": [{"label": "1", "text": "x"}]}]},
            "public-domain or cc0",
        ),
        (
            {"documents": [{"slug": "WSC", "name": "WSC", "license": "public-domain",
                            "items": [{"label": "1", "text": "x"}]}]},
            "lowercase",
        ),
        (
            {"documents": [{"slug": "wsc", "name": "WSC", "license": "public-domain", "items": []}]},
            "non-empty",
        ),
        (
            {"documents": [{"slug": "wsc", "name": "WSC", "license": "public-domain",
                            "items": [{"label": "1", "text": "x", "hint": "y"}]}]},
            "unknown fields",
        ),
        (
            {"documents": [{"slug": "wsc", "name": "WSC", "license": "public-domain",
                            "items": [{"label": "", "text": "x"}]}]},
            "label",
        ),
        (
            {"documents": [{"slug": "wsc", "name": "WSC", "license": "public-domain",
                            "items": [{"label": "1", "text": "x" * 2001}]}]},
            "2000",
        ),
        (
            {"documents": [
                {"slug": "a", "name": "A", "license": "public-domain", "items": [{"label": "1", "text": "x"}]},
                {"slug": "a", "name": "A again", "license": "public-domain", "items": [{"label": "1", "text": "x"}]},
            ]},
            "twice",
        ),
    ],
)
def test_an_import_is_refused_before_anything_is_written(session, payload, fragment):
    with pytest.raises(doctrine.DoctrineDataError) as exc:
        doctrine.validate_payload(payload)
    assert fragment in str(exc.value)
    assert session.exec(select(DoctrinalDocument)).all() == []


def test_a_clean_import_validates_to_normalised_documents():
    documents = doctrine.validate_payload({
        "documents": [{
            "slug": "heidelberg", "name": " Heidelberg Catechism ", "license": "public-domain",
            "complete": True, "topics": ["Comfort", "grace"],
            "items": [{"label": "Q.1", "text": "What is your only comfort?"}],
        }],
    })
    (document,) = documents
    assert document["name"] == "Heidelberg Catechism"
    assert document["topics"] == ["comfort", "grace"]


def test_topics_from_an_import_are_stored_and_used(session):
    document = {
        "slug": "heidelberg", "name": "Heidelberg Catechism", "license": "public-domain",
        "complete": True, "topics": ["comfort"],
        "items": [{"label": "Q.1", "text": "What is your only comfort in life and death?"}],
    }
    doctrine.import_document(session, document, source="admin")
    (row,) = session.exec(select(DoctrinalDocument)).all()
    assert json.loads(row.topics) == ["comfort"]
    selected, _skipped = doctrine.select_items(session, "Where is comfort found?")
    assert [item.slug for item in selected] == ["heidelberg"]


# citations


def test_only_stored_markers_become_chips(session):
    _install_wsc(session)
    answer = "There are three persons in the Godhead. [wsc Q.6] Some say [wsc Q.999] or [made-up 1]."
    chips, unverified = doctrine.resolve_citations(session, answer)
    assert len(chips) == 1
    assert chips[0]["slug"] == "wsc" and chips[0]["label"] == "Q.6"
    assert chips[0]["text"].startswith("Q. How many persons")
    assert chips[0]["name"] == "Westminster Shorter Catechism (Q.1-10, starter)"
    assert sorted(unverified) == ["[made-up 1]", "[wsc Q.999]"]


def test_citation_markers_are_deduplicated():
    markers = doctrine.find_citation_markers("[wsc Q.6] Again [wsc Q.6].")
    assert markers == [("wsc", "Q.6")]


def test_find_citation_markers_reads_the_exact_shape():
    assert doctrine.find_citation_markers("[wsc Q.6] and [heidelberg Q.1]") == [("wsc", "Q.6"), ("heidelberg", "Q.1")]
    assert doctrine.find_citation_markers("[wscQ.6] and [a]") == []


# the routes


def test_doctrine_docs_lists_the_bundled_documents(loaded_client: TestClient):
    resp = loaded_client.get("/doctrine/docs")
    assert resp.status_code == 200, resp.text
    documents = {doc["slug"]: doc for doc in resp.json()["documents"]}
    assert set(documents) == {"apostles-creed", "nicene-creed", "wsc"}
    assert documents["wsc"]["complete"] is False
    assert documents["wsc"]["source"] == "bundled"


def test_the_doctrine_answer_comes_back_with_verified_chips(
    loaded_client: TestClient, reader_db, monkeypatch
):
    answer = (
        "There are three persons in the Godhead. [wsc Q.6] See John 3:1; "
        "and a marker for nothing [wsc Q.999]."
    )
    session = _patch_gateway(monkeypatch, answer)
    resp = loaded_client.post(
        "/doctrine/ask?username=alex", json={"question": "What is the Trinity?"}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["answer"] == answer
    assert [chip["label"] for chip in body["citations"]] == ["Q.6"]
    assert body["citations"][0]["text"].startswith("Q. How many persons")
    assert body["unverified_citations"] == ["[wsc Q.999]"]
    # The Scripture reference exists in the mini corpus, so it becomes a chip.
    assert body["scripture_references"] == ["John 3:1"]
    assert "wsc" in body["docs_used"]  # the nicene-creed topic "trinity" matches too
    # The doctrine persona went in front, not the study-helper one.
    _url, sent, _headers = session.calls[-1]
    assert "[document-slug label]" in sent["messages"][0]["content"]
    assert "Westminster" not in sent["messages"][0]["content"]


def test_a_fake_scripture_reference_is_not_a_chip(loaded_client: TestClient, monkeypatch):
    _patch_gateway(monkeypatch, "Read Hezekiah 4:1 and John 3:1.")
    resp = loaded_client.post("/doctrine/ask?username=alex", json={"question": "Who?"})
    assert resp.status_code == 200
    assert resp.json()["scripture_references"] == ["John 3:1"]


def test_doctrine_ask_with_a_passage_gives_the_verses_to_the_model(
    loaded_client: TestClient, monkeypatch
):
    session = _patch_gateway(monkeypatch)
    resp = loaded_client.post(
        "/doctrine/ask?username=alex",
        json={"question": "What does this say about creation?", "ref": "Gen 1:1", "depth": "child"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["reference"] == "Genesis 1:1"
    assert body["verses_used"] == 1
    _url, sent, _headers = session.calls[-1]
    user_text = sent["messages"][1]["content"]
    assert "Passage on screen: Genesis 1:1" in user_text
    assert "Verse 1:1 in Gen." in user_text
    assert "child" in sent["messages"][0]["content"]


def test_a_bad_reference_is_the_readers_mistake(loaded_client: TestClient, monkeypatch):
    _patch_gateway(monkeypatch)
    resp = loaded_client.post(
        "/doctrine/ask?username=alex", json={"question": "Who?", "ref": "Banana 4:1"}
    )
    assert resp.status_code == 400
    assert "Banana" in resp.json()["detail"]


def test_a_model_that_cannot_answer_is_a_503_not_an_empty_answer(
    loaded_client: TestClient, monkeypatch
):
    monkeypatch.setattr(
        study_ask.aiohttp,
        "ClientSession",
        lambda **kwargs: _Session(None, boom=study_ask.aiohttp.ClientError("gateway down")),
    )
    resp = loaded_client.post("/doctrine/ask?username=alex", json={"question": "Who?"})
    assert resp.status_code == 503
    assert "could not reach" in resp.json()["detail"]


def test_an_offline_model_without_a_passage_stays_offline(loaded_client: TestClient, monkeypatch):
    # No verses to send, so the online fallback cannot even carry the
    # question: the offline sentence the reader gets is the honest one.
    monkeypatch.setattr(
        study_ask.aiohttp,
        "ClientSession",
        lambda **kwargs: _Session(_Response(503, {"message": "Jarvis's local AI is offline right now.", "offline": True})),
    )
    resp = loaded_client.post("/doctrine/ask?username=alex", json={"question": "Who?"})
    assert resp.status_code == 503
    assert "offline" in resp.json()["detail"]


def test_the_question_is_recorded_but_not_its_text(loaded_client: TestClient, reader_db, monkeypatch):
    _patch_gateway(monkeypatch)
    loaded_client.post(
        "/doctrine/ask?username=alex", json={"question": "What secret doctrine did I ask about?"}
    )
    rows = reader_db.exec(select(ReadingEvent).where(ReadingEvent.kind == "assistant_ask")).all()
    assert len(rows) == 1
    assert rows[0].ref == "" and rows[0].value == 0
    # Reading events are metadata only: the row has nowhere to keep the
    # question, so none of the reader's words can end up in the table.
    assert {"kind", "ref", "value", "day"} <= {c.name for c in ReadingEvent.__table__.columns}


def test_the_route_requires_the_internal_secret(loaded_client: TestClient):
    resp = loaded_client.post(
        "/doctrine/ask?username=alex", json={"question": "Who?"},
        headers={"X-Internal-Secret": "wrong"},
    )
    assert resp.status_code == 403


def test_the_route_needs_a_question(loaded_client: TestClient):
    resp = loaded_client.post("/doctrine/ask?username=alex", json={"ref": "Gen 1:1"})
    assert resp.status_code == 422


def test_an_unknown_depth_is_a_plain_422(loaded_client: TestClient):
    resp = loaded_client.post("/doctrine/ask?username=alex", json={"question": "Who?", "depth": "baby"})
    assert resp.status_code == 422


def test_the_admin_import_installs_documents(loaded_client: TestClient):
    payload = {"documents": [{
        "slug": "heidelberg", "name": "Heidelberg Catechism", "license": "public-domain",
        "complete": True, "topics": ["comfort"],
        "items": [{"label": "Q.1", "text": "What is your only comfort in life and death?"}],
    }]}
    resp = loaded_client.post("/admin/doctrine/import", json=payload)
    assert resp.status_code == 200, resp.text
    assert resp.json()["imported"] == [{"slug": "heidelberg", "name": "Heidelberg Catechism", "items": 1, "complete": True}]
    documents = {doc["slug"]: doc for doc in loaded_client.get("/doctrine/docs").json()["documents"]}
    assert documents["heidelberg"]["source"] == "admin"
    assert documents["heidelberg"]["items"] == [{"label": "Q.1", "text": "What is your only comfort in life and death?"}]


def test_the_admin_import_refuses_a_bad_body(loaded_client: TestClient):
    resp = loaded_client.post(
        "/admin/doctrine/import",
        json={"documents": [{"slug": "x", "name": "X", "license": "copyrighted",
                             "items": [{"label": "1", "text": "t"}]}]},
    )
    assert resp.status_code == 400
    assert "public-domain or cc0" in resp.json()["detail"]


def test_a_selection_from_an_import_reaches_the_answer(loaded_client: TestClient, monkeypatch):
    payload = {"documents": [{
        "slug": "heidelberg", "name": "Heidelberg Catechism", "license": "public-domain",
        "complete": True, "topics": ["comfort"],
        "items": [{"label": "Q.1", "text": "What is your only comfort in life and death?"}],
    }]}
    loaded_client.post("/admin/doctrine/import", json=payload)
    session = _patch_gateway(monkeypatch, "Your only comfort is in Christ. [heidelberg Q.1]")
    resp = loaded_client.post("/doctrine/ask?username=alex", json={"question": "Where is comfort found?"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["docs_used"] == ["heidelberg"] and body["items_used"] == 1
    assert [chip["slug"] for chip in body["citations"]] == ["heidelberg"]
    _url, sent, _headers = session.calls[-1]
    assert "[heidelberg Q.1] What is your only comfort" in sent["messages"][1]["content"]
