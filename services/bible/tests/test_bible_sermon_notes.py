"""Sermon notes: private per-user text, outlined only by the local model.

The CRUD routes are scoped to the caller on every read, another member's
note does not exist (404 either way, never a leak), and the outline call
carries the note and nothing else with a persona that may not invent what
the note does not say. There is deliberately no online fallback: a note
never leaves the machine.
"""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import select

from services.bible import sermon_notes as sermon_notes_mod
from services.bible import study_ask
from services.bible.models import SermonNote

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


def _patch_gateway(monkeypatch, answer: str = "I. The text\nII. The point\nIII. The use"):
    session = _Session(_Response(200, {"choices": [{"message": {"content": answer}}]}))
    monkeypatch.setattr(study_ask.aiohttp, "ClientSession", lambda **kwargs: session)
    return session


NOTE = {
    "title": "Grace alone",
    "speaker": "Pastor Abel",
    "delivered_on": "2026-12-20",
    "reference": "Ephesians 2:8-9",
    "text": "Preached on salvation by grace. Main point: nothing we do earns it.",
}


# the outline prompt


def test_the_prompt_carries_the_note_and_nothing_else():
    prompt = sermon_notes_mod.build_outline_prompt(**NOTE)
    assert prompt.startswith("Sermon note: Grace alone")
    assert "Speaker: Pastor Abel" in prompt
    assert "Date: 2026-12-20" in prompt
    assert "Passage: Ephesians 2:8-9" in prompt
    assert "Preached on salvation by grace." in prompt
    assert "Every point must come from the note" in prompt


def test_the_persona_may_not_invent_what_the_note_does_not_say():
    system = sermon_notes_mod.OUTLINE_SYSTEM
    assert "must come from what the note says" in system
    assert "Do not" in system and "invent verse text" in system
    assert "name any other passage by its reference" in system
    assert "no prose paragraphs" in system


def test_a_note_without_text_cannot_be_outlined():
    with pytest.raises(study_ask.StudyAskError) as exc:
        sermon_notes_mod.build_outline_prompt(title="Empty", speaker="", delivered_on="", reference="", text="   ")
    assert "no text" in str(exc.value)


def test_an_oversized_note_is_refused_not_truncated():
    with pytest.raises(study_ask.StudyAskError) as exc:
        sermon_notes_mod.build_outline_prompt(
            title="Long", speaker="", delivered_on="", reference="", text="x" * 20_001
        )
    assert "20001" in str(exc.value) and "20000" in str(exc.value)


# the CRUD routes


def _create(client: TestClient, username: str = "sam", **overrides) -> dict:
    payload = {**NOTE, **overrides}
    resp = client.post(f"/sermon-notes?username={username}", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_a_note_is_created_listed_read_updated_and_deleted(client: TestClient):
    created = _create(client)
    assert created["title"] == "Grace alone" and created["text"] == NOTE["text"]
    assert created["has_outline"] is False

    listed = client.get("/sermon-notes?username=sam").json()["notes"]
    assert [row["id"] for row in listed] == [created["id"]]
    assert listed[0]["has_text"] is True and "text" not in listed[0]

    updated = client.put(
        f"/sermon-notes/{created['id']}?username=sam", json={"title": "Grace alone (edited)"}
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["title"] == "Grace alone (edited)"
    assert body["text"] == NOTE["text"], "a field left out must keep its value"
    assert body["speaker"] == "Pastor Abel"

    deleted = client.delete(f"/sermon-notes/{created['id']}?username=sam")
    assert deleted.status_code == 200
    assert client.get(f"/sermon-notes/{created['id']}?username=sam").status_code == 404


def test_another_members_note_does_not_exist_here(client: TestClient):
    created = _create(client, username="sam")
    assert client.get(f"/sermon-notes/{created['id']}?username=alex").status_code == 404
    assert client.put(
        f"/sermon-notes/{created['id']}?username=alex", json={"title": "Mine now"}
    ).status_code == 404
    assert client.delete(f"/sermon-notes/{created['id']}?username=alex").status_code == 404
    assert client.get("/sermon-notes?username=alex").json()["notes"] == []


def test_a_created_note_stays_untouched_for_other_users(client: TestClient, session):
    created = _create(client, username="sam")
    rows = session.exec(select(SermonNote).where(SermonNote.username == "alex")).all()
    assert rows == []
    row = session.get(SermonNote, created["id"])
    assert row is not None and row.username == "sam"


def test_delivered_on_must_be_a_date_or_empty(client: TestClient):
    resp = client.post("/sermon-notes?username=sam", json={**NOTE, "delivered_on": "not-a-date"})
    assert resp.status_code == 400
    assert "YYYY-MM-DD" in resp.json()["detail"]
    ok = client.post("/sermon-notes?username=sam", json={**NOTE, "delivered_on": ""})
    assert ok.status_code == 200 and ok.json()["delivered_on"] == ""


def test_a_note_requires_a_title(client: TestClient):
    resp = client.post("/sermon-notes?username=sam", json={**NOTE, "title": ""})
    assert resp.status_code == 422


def test_an_oversized_note_text_is_refused_by_the_api(client: TestClient):
    resp = client.post("/sermon-notes?username=sam", json={**NOTE, "text": "x" * 20_001})
    assert resp.status_code == 422


# the outline route


def test_the_outline_comes_from_the_local_model_and_is_kept(
    client: TestClient, monkeypatch
):
    session = _patch_gateway(monkeypatch)
    created = _create(client)
    resp = client.post(f"/sermon-notes/{created['id']}/outline?username=sam")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["outline"].startswith("I. The text")
    # The outline is stored on the note, not just handed back.
    stored = client.get(f"/sermon-notes/{created['id']}?username=sam").json()
    assert stored["outline"] == body["outline"] and stored["has_outline"] is True
    # The note went in front of the model, with the outline persona.
    _url, sent, _headers = session.calls[-1]
    assert "must come from what the note says" in sent["messages"][0]["content"]
    assert "Preached on salvation by grace." in sent["messages"][1]["content"]


def test_the_outline_asks_in_the_foreground_not_the_background_queue(
    client: TestClient, monkeypatch
):
    session = _patch_gateway(monkeypatch)
    created = _create(client)
    client.post(f"/sermon-notes/{created['id']}/outline?username=sam")
    _url, sent, _headers = session.calls[-1]
    assert "background" not in sent and sent.get("queue_timeout") == 60.0


def test_an_outlined_note_reports_its_references(client: TestClient, monkeypatch):
    _patch_gateway(monkeypatch, "I. Read Ephesians 2:8-9 and John 3:16.")
    created = _create(client)
    resp = client.post(f"/sermon-notes/{created['id']}/outline?username=sam")
    assert resp.json()["references"] == ["Ephesians 2:8-9", "John 3:16"]


def test_a_note_with_no_text_cannot_be_outlined(client: TestClient, monkeypatch):
    _patch_gateway(monkeypatch)
    created = _create(client, text="")
    resp = client.post(f"/sermon-notes/{created['id']}/outline?username=sam")
    assert resp.status_code == 400
    assert "no text" in resp.json()["detail"]


def test_an_unreachable_model_is_reported_not_swallowed(client: TestClient, monkeypatch):
    monkeypatch.setattr(
        study_ask.aiohttp,
        "ClientSession",
        lambda **kwargs: _Session(None, boom=study_ask.aiohttp.ClientError("gateway down")),
    )
    created = _create(client)
    resp = client.post(f"/sermon-notes/{created['id']}/outline?username=sam")
    assert resp.status_code == 503
    assert "could not reach" in resp.json()["detail"]


def test_an_offline_model_gives_the_offline_sentence(client: TestClient, monkeypatch):
    monkeypatch.setattr(
        study_ask.aiohttp,
        "ClientSession",
        lambda **kwargs: _Session(
            _Response(503, {"message": "Jarvis's local AI is offline right now.", "offline": True})
        ),
    )
    created = _create(client)
    resp = client.post(f"/sermon-notes/{created['id']}/outline?username=sam")
    assert resp.status_code == 503
    assert "offline" in resp.json()["detail"]


def test_an_empty_answer_is_a_failure_not_an_empty_string(client: TestClient, monkeypatch):
    monkeypatch.setattr(
        study_ask.aiohttp,
        "ClientSession",
        lambda **kwargs: _Session(_Response(200, {"choices": [{"message": {"content": "  "}}]})),
    )
    created = _create(client)
    resp = client.post(f"/sermon-notes/{created['id']}/outline?username=sam")
    assert resp.status_code == 503
    assert "empty answer" in resp.json()["detail"]


def test_the_outline_needs_the_note_owner(client: TestClient, monkeypatch):
    _patch_gateway(monkeypatch)
    created = _create(client, username="sam")
    resp = client.post(f"/sermon-notes/{created['id']}/outline?username=alex")
    assert resp.status_code == 404
