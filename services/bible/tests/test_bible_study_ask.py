"""Study help: the question is grounded in what the reader can see, or refused.

Two layers are pinned here. ``build_prompt`` decides what the model is shown --
the passage and its study notes and nothing else -- and the limits are refusals
rather than truncations, because an answer built from quietly shortened
Scripture reads as if the whole passage had been considered. ``ask`` is the
conversation with the gateway, stubbed at the HTTP boundary the same way the
narration tests stub the speech engine, and every failure mode is asserted to
arrive as a named sentence rather than as an empty answer.
"""

import json

import pytest
from fastapi.testclient import TestClient

from services.bible import study_ask, study_sources

pytestmark = pytest.mark.unit


VERSE = {
    "reference": "John 3:16",
    "text": "For God so loved the world, that he gave his only begotten Son.",
}
NOTE = {
    "reference": "John 3:16",
    "kind": "commentary",
    "body": "The word translated 'world' is kosmos, the ordered creation.",
}


# what the model is shown


def test_the_prompt_carries_the_passage_and_its_notes():
    prompt = study_ask.build_prompt(
        reference="John 3:16",
        verses=[VERSE],
        notes=[NOTE],
        question="What does 'world' mean here?",
    )
    assert prompt.startswith("Passage: John 3:16")
    assert "Scripture:" in prompt
    assert "John 3:16 For God so loved the world" in prompt
    assert "Study notes for this passage:" in prompt
    assert "John 3:16 (commentary): The word translated 'world' is kosmos" in prompt
    assert "Question:\nWhat does 'world' mean here?" in prompt
    # The answer starts from the passage and may go beyond it, saying where
    # something is uncertain rather than papering over it.
    assert "Start from the passage" in prompt
    assert "wider knowledge of Scripture" in prompt
    assert "Say plainly where something is uncertain." in prompt


def test_the_rest_of_the_chapter_is_given_for_context_after_the_passage():
    prompt = study_ask.build_prompt(
        reference="John 3:16",
        verses=[VERSE],
        notes=[],
        question="Who is speaking?",
        context=[{"reference": "John 3:15", "text": "That whosoever believeth"}],
    )
    assert "The rest of the chapter, for context:\nJohn 3:15 That whosoever believeth" in prompt
    assert prompt.index("Scripture:") < prompt.index("The rest of the chapter") < prompt.index("Question:")


def test_no_context_heading_without_context():
    prompt = study_ask.build_prompt(reference="John 3:16", verses=[VERSE], notes=[], question="Why?")
    assert "The rest of the chapter" not in prompt


def test_the_helper_may_go_beyond_the_passage_but_never_quotes_from_memory():
    system = study_ask.system_prompt("adult")
    assert "related Scripture from the whole Bible" in system and "historical and cultural setting" in system
    assert "traditional, historic Christian teaching" in system
    assert "Quote only the text given to you" in system
    assert "Do not invent verse text, references, quotes or sources" in system


def test_a_question_is_separated_from_the_scripture_it_is_about():
    prompt = study_ask.build_prompt(
        reference="John 3:16",
        verses=[VERSE],
        notes=[],
        question="Why does this matter?",
    )
    assert "Study notes for this passage:" not in prompt
    assert prompt.index("Scripture:") < prompt.index("Question:")


def test_blank_verses_and_notes_are_left_out_rather_than_shown_empty():
    prompt = study_ask.build_prompt(
        reference="John 3:16",
        verses=[VERSE, {"reference": "John 3:17", "text": "   "}],
        notes=[NOTE, {"reference": "John 3:17", "kind": "footnote", "body": ""}],
        question="What does this mean?",
    )
    assert "John 3:17" not in prompt


def test_a_very_long_note_is_shortened_visibly():
    long_body = "x" * (study_ask.MAX_NOTE_CHARACTERS + 500)
    prompt = study_ask.build_prompt(
        reference="John 3:16",
        verses=[VERSE],
        notes=[{"reference": "John 3:16", "kind": "commentary", "body": long_body}],
        question="What does this mean?",
    )
    assert " ..." in prompt
    assert long_body not in prompt


def test_only_the_first_notes_are_shown_and_the_limit_is_a_number():
    notes = [
        {"reference": f"John 3:{n}", "kind": "footnote", "body": f"note {n}"}
        for n in range(1, study_ask.MAX_NOTES + 20)
    ]
    prompt = study_ask.build_prompt(
        reference="John 3",
        verses=[VERSE],
        notes=notes,
        question="What does this mean?",
    )
    assert f"note {study_ask.MAX_NOTES}" in prompt
    assert f"note {study_ask.MAX_NOTES + 1}" not in prompt


@pytest.mark.parametrize("question", ["", "   ", None])
def test_an_empty_question_is_refused(question):
    with pytest.raises(study_ask.StudyAskError) as exc:
        study_ask.build_prompt(
            reference="John 3:16", verses=[VERSE], notes=[], question=question
        )
    assert "Ask a question" in str(exc.value)


def test_an_over_long_question_is_refused_and_says_the_limit():
    with pytest.raises(study_ask.StudyAskError) as exc:
        study_ask.build_prompt(
            reference="John 3:16",
            verses=[VERSE],
            notes=[],
            question="x" * (study_ask.MAX_QUESTION_CHARACTERS + 1),
        )
    message = str(exc.value)
    assert str(study_ask.MAX_QUESTION_CHARACTERS) in message
    assert "shorter" in message


def test_an_over_long_passage_is_refused_rather_than_shortened():
    verses = [{"reference": f"Psalm 119:{n}", "text": "line"} for n in range(1, 200)]
    with pytest.raises(study_ask.StudyAskError) as exc:
        study_ask.build_prompt(
            reference="Psalm 119", verses=verses, notes=[], question="What is this?"
        )
    message = str(exc.value)
    assert str(len(verses)) in message
    assert str(study_ask.MAX_VERSES) in message


def test_a_passage_with_no_text_is_refused():
    with pytest.raises(study_ask.StudyAskError) as exc:
        study_ask.build_prompt(
            reference="John 3:16",
            verses=[{"reference": "John 3:16", "text": ""}],
            notes=[],
            question="What does this mean?",
        )
    assert "no text" in str(exc.value)


# reading the answer out of whatever shape comes back


def test_an_openai_reply_yields_its_content():
    data = {"choices": [{"message": {"content": "  It means love.  "}}]}
    assert study_ask._extract_answer(data) == "It means love."


@pytest.mark.parametrize(
    "data",
    [
        {"response": "The gateway's own shape."},
        {"answer": "The gateway's own shape."},
        {"message": {"content": "The gateway's own shape."}},
    ],
)
def test_a_gateway_native_reply_is_read_too(data):
    assert study_ask._extract_answer(data) == "The gateway's own shape."


@pytest.mark.parametrize("data", [None, [], {}, {"choices": []}, {"response": "   "}])
def test_an_empty_or_unknown_reply_yields_nothing(data):
    assert study_ask._extract_answer(data) == ""


# the conversation with the gateway


class _Response:
    """The aiohttp response surface ``ask`` touches."""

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


def _patch(monkeypatch, session: _Session):
    monkeypatch.setattr(study_ask.aiohttp, "ClientSession", lambda **kwargs: session)
    return session


def _answer(text: str = "It is about love.") -> _Response:
    return _Response(200, {"choices": [{"message": {"content": text}}]})


async def test_the_question_goes_to_the_gateway_with_thinking_turned_off(monkeypatch):
    session = _patch(monkeypatch, _Session(_answer()))
    result = await study_ask.ask(
        prompt="Passage: John 3:16\n\nQuestion: Why?",
        user="alex",
        gateway_url="http://gateway:11435",
        internal_secret="s3cret",
    )
    assert result == "It is about love."
    url, body, headers = session.calls[0]
    assert url == "http://gateway:11435/v1/chat/completions"
    assert body["model"] == "assistant"
    assert body["grounded"] is True
    assert "rag_user" not in body
    assert body["think"] is False
    assert body["enable_thinking"] is False
    assert body["messages"][0]["role"] == "system"
    assert "Quote only the text given to you" in body["messages"][0]["content"]
    assert body["messages"][1]["content"].startswith("Passage: John 3:16")
    assert "background" not in body  # a reader's own question is not deferrable
    assert headers == {"X-Internal-Secret": "s3cret"}


async def test_a_background_ask_is_marked_for_the_gateway_queue(monkeypatch):
    session = _patch(monkeypatch, _Session(_answer()))
    await study_ask.ask(
        prompt="Verse of the Day: Genesis 1:1",
        user="alex",
        gateway_url="http://gateway:11435",
        internal_secret="s3cret",
        background=True,
    )
    assert session.calls[0][1]["background"] is True


async def test_a_custom_persona_replaces_the_study_helper(monkeypatch):
    session = _patch(monkeypatch, _Session(_answer()))
    await study_ask.ask(
        prompt="Verse of the Day: Genesis 1:1",
        user="alex",
        gateway_url="http://gateway:11435",
        internal_secret="s3cret",
        system="You explain the passage in its historical setting.",
    )
    _url, body, _headers = session.calls[0]
    assert body["messages"][0]["content"] == "You explain the passage in its historical setting."
    assert body["messages"][1]["content"].startswith("Verse of the Day")


async def test_a_trailing_slash_on_the_gateway_url_does_not_double_up(monkeypatch):
    session = _patch(monkeypatch, _Session(_answer()))
    await study_ask.ask(
        prompt="p", user="alex", gateway_url="http://gateway:11435/", internal_secret=""
    )
    assert session.calls[0][0] == "http://gateway:11435/v1/chat/completions"


async def test_an_unset_gateway_url_names_the_setting(monkeypatch):
    _patch(monkeypatch, _Session(None))
    with pytest.raises(study_ask.StudyAskUnavailable) as exc:
        await study_ask.ask(prompt="p", user="alex", gateway_url="", internal_secret="")
    assert "GATEWAY_INTERNAL_URL" in str(exc.value)


async def test_a_gateway_error_keeps_the_gateways_own_words(monkeypatch):
    _patch(monkeypatch, _Session(_Response(503, {"detail": "model is loading"})))
    with pytest.raises(study_ask.StudyAskUnavailable) as exc:
        await study_ask.ask(
            prompt="p", user="alex", gateway_url="http://gateway:11435", internal_secret=""
        )
    assert "503" in str(exc.value)
    assert "model is loading" in str(exc.value)


async def test_a_reply_that_is_not_json_is_named(monkeypatch):
    _patch(monkeypatch, _Session(_Response(200, ValueError("not json"))))
    with pytest.raises(study_ask.StudyAskUnavailable) as exc:
        await study_ask.ask(
            prompt="p", user="alex", gateway_url="http://gateway:11435", internal_secret=""
        )
    assert "not JSON" in str(exc.value)


async def test_an_unreachable_gateway_is_reported_not_swallowed(monkeypatch):
    boom = study_ask.aiohttp.ClientConnectionError("no route to gateway")
    _patch(monkeypatch, _Session(None, boom=boom))
    with pytest.raises(study_ask.StudyAskUnavailable) as exc:
        await study_ask.ask(
            prompt="p", user="alex", gateway_url="http://gateway:11435", internal_secret=""
        )
    assert "could not reach" in str(exc.value)


async def test_an_empty_answer_is_a_failure_not_an_empty_string(monkeypatch):
    _patch(monkeypatch, _Session(_Response(200, {"choices": [{"message": {"content": "  "}}]})))
    with pytest.raises(study_ask.StudyAskUnavailable) as exc:
        await study_ask.ask(
            prompt="p", user="alex", gateway_url="http://gateway:11435", internal_secret=""
        )
    assert "empty answer" in str(exc.value)


@pytest.mark.parametrize("failure", ["http", "empty", "transport"])
async def test_no_failure_becomes_an_answer(monkeypatch, failure):
    if failure == "http":
        session = _Session(_Response(500, {"message": "boom"}))
    elif failure == "empty":
        session = _Session(_Response(200, {"response": ""}))
    else:
        session = _Session(None, boom=study_ask.aiohttp.ClientError("down"))
    _patch(monkeypatch, session)
    with pytest.raises(study_ask.StudyAskUnavailable):
        await study_ask.ask(
            prompt="p", user="alex", gateway_url="http://gateway:11435", internal_secret=""
        )


# the route, end to end against a stubbed gateway


def _patch_gateway(monkeypatch, answer: str = "It is about love."):
    session = _Session(_answer(answer))
    monkeypatch.setattr(study_ask.aiohttp, "ClientSession", lambda **kwargs: session)

    async def no_sources(**_kwargs):
        return {"related": [], "library": [], "web": []}

    # The extra sources have their own tests below; here only the answer call is seen.
    monkeypatch.setattr(study_sources, "gather", no_sources)
    return session


def test_asking_about_a_passage_returns_a_grounded_answer(
    loaded_client: TestClient, reader_db, monkeypatch
):
    _patch_gateway(monkeypatch, "God's love for the whole world.")
    resp = loaded_client.post(
        "/study/ask?username=alex",
        json={"ref": "Gen 1:1", "question": "What is being created?"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["answer"] == "God's love for the whole world."
    assert body["reference"] == "Genesis 1:1"
    assert body["version"] == "kjv"
    assert body["question"] == "What is being created?"
    assert body["verses_used"] >= 1
    # The public-domain mini corpus has no study notes, and the count says so
    # rather than the answer pretending otherwise.
    assert body["notes_used"] == 0


def test_the_question_is_recorded_but_not_its_text(
    loaded_client: TestClient, reader_db, monkeypatch
):
    from sqlmodel import select

    from services.bible.models import ReadingEvent

    _patch_gateway(monkeypatch)
    loaded_client.post(
        "/study/ask?username=alex",
        json={"ref": "Gen 1:1", "question": "What secret thing did I ask?"},
    )
    rows = reader_db.exec(select(ReadingEvent).where(ReadingEvent.kind == "assistant_ask")).all()
    assert len(rows) == 1
    assert rows[0].ref == "Genesis 1:1"
    assert rows[0].value == 0
    # Reading events are metadata only: the row has nowhere to keep the
    # question, so none of the reader's words can end up in the table.
    assert {"kind", "ref", "value", "day"} <= {c.name for c in ReadingEvent.__table__.columns}


def test_a_bad_reference_is_the_readers_mistake(loaded_client: TestClient, monkeypatch):
    session = _patch_gateway(monkeypatch)
    resp = loaded_client.post(
        "/study/ask?username=alex", json={"ref": "Foo 1:1", "question": "What is this?"}
    )
    assert resp.status_code == 400
    assert session.calls == []


def test_an_empty_question_is_refused_before_the_model_is_called(
    loaded_client: TestClient, monkeypatch
):
    session = _patch_gateway(monkeypatch)
    resp = loaded_client.post(
        "/study/ask?username=alex", json={"ref": "Gen 1:1", "question": "   "}
    )
    assert resp.status_code == 400
    assert "Ask a question" in resp.json()["detail"]
    assert session.calls == []


def test_a_model_that_cannot_answer_is_a_503_not_an_empty_answer(
    loaded_client: TestClient, monkeypatch
):
    monkeypatch.setattr(
        study_ask.aiohttp,
        "ClientSession",
        lambda **kwargs: _Session(None, boom=study_ask.aiohttp.ClientError("gateway down")),
    )
    resp = loaded_client.post(
        "/study/ask?username=alex", json={"ref": "Gen 1:1", "question": "Why?"}
    )
    assert resp.status_code == 503
    assert "could not reach" in resp.json()["detail"]


def test_an_unimported_translation_is_refused(loaded_client: TestClient, monkeypatch):
    session = _patch_gateway(monkeypatch)
    resp = loaded_client.post(
        "/study/ask?username=alex",
        json={"ref": "Gen 1:1", "question": "Why?", "version": "nkjv"},
    )
    assert resp.status_code == 400
    assert "nkjv" in resp.json()["detail"]
    assert session.calls == []


def test_the_route_requires_the_internal_secret(loaded_client: TestClient):
    resp = loaded_client.post(
        "/study/ask?username=alex",
        json={"ref": "Gen 1:1", "question": "Why?"},
        headers={"X-Internal-Secret": "wrong"},
    )
    assert resp.status_code == 403


def test_the_route_needs_a_question(loaded_client: TestClient):
    resp = loaded_client.post("/study/ask?username=alex", json={"ref": "Gen 1:1"})
    assert resp.status_code == 422


# depth and reference chips


def test_the_depth_changes_the_words_not_the_rules():
    child = study_ask.system_prompt("child")
    adult = study_ask.system_prompt("adult")
    assert "child" in child and "Do not invent verse text" in child
    assert "three or four sentences" in child
    assert "adult" in adult and "Do not invent verse text" in adult
    assert "a few paragraphs or a short list" in adult
    assert "three or four sentences" not in adult
    with pytest.raises(study_ask.StudyAskError):
        study_ask.system_prompt("toddler")


def test_only_real_references_become_chips():
    answer = (
        "Compare John 3:16 with Romans 5:8 and 1 John 4:9-10. See also Psalm 23. "
        "Chapter 3 of the story, Version 2 of the app, and Hezekiah 4:1 are not references."
    )
    assert study_ask.find_references(answer) == ["John 3:16", "Romans 5:8", "1 John 4:9-10", "Psalms 23"]


def test_the_route_sends_the_depth_and_returns_the_chips(loaded_client: TestClient, monkeypatch):
    session = _patch_gateway(monkeypatch, "Like Romans 8:28 says, God works for good.")
    resp = loaded_client.post(
        "/study/ask?username=alex",
        json={"ref": "Gen 1:1", "question": "Why?", "depth": "child"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["depth"] == "child" and body["references"] == ["Romans 8:28"]
    _url, sent, _headers = session.calls[-1]
    assert "child" in sent["messages"][0]["content"]


def test_an_unknown_depth_is_refused(loaded_client: TestClient):
    resp = loaded_client.post("/study/ask?username=alex", json={"ref": "Gen 1:1", "question": "Why?", "depth": "baby"})
    assert resp.status_code == 422


# streaming


class _StreamResp:
    def __init__(self, lines, status=200):
        self.status = status
        self._lines = lines

    @property
    def content(self):
        async def gen():
            for line in self._lines:
                yield line

        return gen()

    async def json(self):
        return {"detail": "model asleep"}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _StreamSession:
    def __init__(self, resp):
        self.resp = resp
        self.calls = []

    def post(self, url, json=None, headers=None):
        self.calls.append((url, json, headers))
        return self.resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


def _sse(*pieces):
    out = [b": keepalive\n"]
    for p in pieces:
        out.append(("data: " + json.dumps({"choices": [{"delta": {"content": p}}]}) + "\n").encode())
    out.append(b"data: [DONE]\n")
    return out


async def test_ask_stream_yields_the_answer_as_it_arrives(monkeypatch):
    session = _StreamSession(_StreamResp(_sse("God ", "so loved")))
    monkeypatch.setattr(study_ask.aiohttp, "ClientSession", lambda **kw: session)
    pieces = [p async for p in study_ask.ask_stream(prompt="p", user="u", gateway_url="http://gw", internal_secret="s")]
    assert pieces == ["God ", "so loved"]
    assert session.calls[0][1]["stream"] is True


async def test_an_empty_stream_is_a_failure(monkeypatch):
    session = _StreamSession(_StreamResp(_sse()))
    monkeypatch.setattr(study_ask.aiohttp, "ClientSession", lambda **kw: session)
    with pytest.raises(study_ask.StudyAskUnavailable, match="empty answer"):
        [p async for p in study_ask.ask_stream(prompt="p", user="u", gateway_url="http://gw", internal_secret="s")]


async def test_a_refused_stream_names_the_reason(monkeypatch):
    session = _StreamSession(_StreamResp([], status=503))
    monkeypatch.setattr(study_ask.aiohttp, "ClientSession", lambda **kw: session)
    with pytest.raises(study_ask.StudyAskUnavailable, match=r"HTTP 503\): model asleep"):
        [p async for p in study_ask.ask_stream(prompt="p", user="u", gateway_url="http://gw", internal_secret="s")]


def _events(resp):
    return [json.loads(line) for line in resp.text.splitlines() if line.strip()]


def test_the_stream_route_sends_start_text_and_done(loaded_client: TestClient, monkeypatch):
    async def fake_stream(**kw):
        for piece in ("See ", "Romans 8:28."):
            yield piece

    monkeypatch.setattr(study_ask, "ask_stream", fake_stream)
    resp = loaded_client.post("/study/ask/stream?username=alex", json={"ref": "Gen 1:1", "question": "Why?"})
    assert resp.status_code == 200
    events = _events(resp)
    assert [e["type"] for e in events] == ["start", "text", "text", "done"]
    assert events[0]["reference"] == "Genesis 1:1" and events[0]["verses_used"] >= 1
    assert events[-1] == {"type": "done", "answer": "See Romans 8:28.", "references": ["Romans 8:28"]}


def test_the_stream_route_reports_a_failure_as_an_event(loaded_client: TestClient, monkeypatch):
    async def failing(**kw):
        raise study_ask.StudyAskUnavailable("The model returned an empty answer.")
        yield  # pragma: no cover

    monkeypatch.setattr(study_ask, "ask_stream", failing)
    events = _events(loaded_client.post("/study/ask/stream?username=alex", json={"ref": "Gen 1:1", "question": "Why?"}))
    assert events[-1] == {"type": "error", "detail": "The model returned an empty answer."}


def test_a_bad_stream_request_is_a_plain_400(loaded_client: TestClient):
    resp = loaded_client.post("/study/ask/stream?username=alex", json={"ref": "Gen 1:1", "question": "  "})
    assert resp.status_code == 400


# the sources beyond the passage

def test_related_scripture_and_sources_are_labelled_in_the_prompt():
    prompt = study_ask.build_prompt(
        reference="Matthew 1:23",
        verses=[{"reference": "Matthew 1:23", "text": "Behold, a virgin shall be with child"}],
        notes=[],
        question="What prophecy is this?",
        sources={
            "related": [{"reference": "Isaiah 7:14", "verses": [{"reference": "Isaiah 7:14", "text": "Therefore the Lord himself shall give you a sign"}]}],
            "library": [{"title": "The Faithful Promiser", "author": "John R. Macduff", "chapter": "I.", "text": "The promise kept."}],
            "web": [{"title": "Matthew 1:23 Commentaries", "url": "https://biblehub.com/x", "snippet": "Isaiah foretold it."}],
        },
    )
    assert "Related Scripture from elsewhere in the Bible (this translation's text):\nIsaiah 7:14:\nIsaiah 7:14 Therefore the Lord" in prompt
    assert "- The Faithful Promiser by John R. Macduff, I.: The promise kept." in prompt
    assert "- Matthew 1:23 Commentaries (https://biblehub.com/x): Isaiah foretold it." in prompt
    assert prompt.index("Related Scripture") < prompt.index("Question:")


def test_related_scripture_is_real_text_once_each_and_never_repeats_the_passage(monkeypatch):
    calls = []

    def fetch(_session, _version, spans):
        calls.append(spans)
        span = spans[0]
        if span.book == "Isa":
            return [{"osis": "Isa", "chapter": 7, "verse": 14, "reference": "Isaiah 7:14", "text": "a sign"}]
        if span.book == "Matt":
            return [{"osis": "Matt", "chapter": 1, "verse": 23, "reference": "Matthew 1:23", "text": "asked"}]
        raise study_sources.ReferenceError("not in this version")

    monkeypatch.setattr(study_sources.corpus, "fetch_passage", fetch)
    related = study_sources._related(
        None, "KJV", ["Isaiah 7:14", "Isaiah 7:14", "Matthew 1:23", "Hezekiah 9:9", "Tobit 1:1"],
        {("Matt", 1, 23)},
    )
    assert [r["reference"] for r in related] == ["Isaiah 7:14"]


def test_a_whole_chapter_reference_gives_only_its_opening_verses():
    span = study_sources.parse_reference("Psalm 22")[0]
    short = study_sources._short(span)
    assert (short.verse_start, short.verse_end) == (1, study_sources.MAX_VERSES_PER_REF)


async def test_sources_that_fail_are_left_out_and_cited_references_are_looked_up(monkeypatch):
    async def suggest(*_a):
        return ["Isaiah 7:14"]

    async def nothing(*_a):
        return []

    async def web(*_a):
        return [{"title": "t", "url": "u", "snippet": "Compare Micah 5:2."}]

    looked_up = []
    monkeypatch.setattr(study_sources, "_suggest", suggest)
    monkeypatch.setattr(study_sources, "_library", nothing)
    monkeypatch.setattr(study_sources, "_web", web)
    monkeypatch.setattr(study_sources, "_related", lambda _s, _v, refs, _shown: looked_up.extend(refs) or [])
    out = await study_sources.gather(
        session=None, version="KJV", reference="Matthew 2:6", question="Which prophet?",
        verses=[], notes=[{"body": "See Isaiah 9:6."}], context=[], user="alex",
        gateway_url="g", rag_url="r", execution_url="e", internal_secret="s",
    )
    assert out["library"] == [] and out["web"][0]["snippet"] == "Compare Micah 5:2."
    assert looked_up == ["Isaiah 7:14", "Isaiah 9:6", "Micah 5:2"]


async def test_timeout_error_in_ask_and_stream_raises_study_ask_unavailable(monkeypatch):
    class _TimeoutSession:
        def post(self, url, json=None, headers=None):
            raise TimeoutError("timed out")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    _patch(monkeypatch, _TimeoutSession())
    with pytest.raises(study_ask.StudyAskUnavailable, match="could not reach"):
        await study_ask.ask(
            prompt="Passage: John 3:16",
            user="alex",
            gateway_url="http://gateway:11435",
            internal_secret="s3cret",
        )
    with pytest.raises(study_ask.StudyAskUnavailable, match="could not reach"):
        async for _chunk in study_ask.ask_stream(
            prompt="Passage: John 3:16",
            user="alex",
            gateway_url="http://gateway:11435",
            internal_secret="s3cret",
        ):
            pass


def test_request_sets_queue_timeout_for_foreground_and_background():
    _, fg_body, _ = study_ask._request(
        prompt="p", user="u", gateway_url="http://g", internal_secret="s", depth="adult", stream=False, background=False
    )
    _, bg_body, _ = study_ask._request(
        prompt="p", user="u", gateway_url="http://g", internal_secret="s", depth="adult", stream=False, background=True
    )
    assert fg_body["queue_timeout"] == 60.0
    assert bg_body["queue_timeout"] == 180.0
    # A waiting reader goes before other chats; a note written ahead of time does not.
    assert fg_body["source"] == "shared-llm/bible"
    assert "source" not in bg_body
    assert bg_body["background"] is True
