"""The shared writing help: /api/mail/improve and /api/documents/improve.

Both routes must behave the same because they call the one function in
``services.gateway.writing_help``. The provider is faked; nothing here
reaches a model, and every text in it is made up.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway import local_ai
from services.gateway import writing_help


class _FakeProvider:
    """A stand-in LLM provider whose generate() the tests control.

    ``text`` is either a fixed string or a callable(messages) -> str so the
    paragraph-by-paragraph tests can answer per paragraph.
    """

    def __init__(self, text: str | None = None, exc: Exception | None = None):
        self.text = text
        self.exc = exc
        self.calls: list[dict] = []

    async def generate(self, model, messages, options=None, chunk_callback=None):
        self.calls.append({"model": model, "messages": messages, "options": options})
        if self.exc is not None:
            raise self.exc
        if callable(self.text):
            return self.text(messages)
        return self.text or ""


def _improve_settings():
    return {"active_llm_provider": "ollama", "llm_local_url": "http://127.0.0.1:11434"}


async def _fake_settings():
    return _improve_settings()


async def _fake_provider(settings: dict, provider: _FakeProvider):
    return provider


async def _fake_model() -> str:
    return "ollama-llm3"


def _patch_local(monkeypatch, provider: _FakeProvider) -> None:
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(writing_help, "get_provider", lambda settings: _fake_provider(settings, provider))


def _long_paragraphs(count: int) -> list[str]:
    """Made-up paragraphs, each far under the segment limit; ``count`` of them
    together cross the 3000-character line so the route splits the work."""
    return [
        f"This is practice paragraph number {n} about the garden project by the old fence."
        for n in range(1, count + 1)
    ]


# --- /api/documents/improve --------------------------------------------------


def test_documents_improve_requires_auth(monkeypatch):
    """No Bearer token: 401 before the model is ever asked."""
    async def nobody(_key: str):
        return None

    monkeypatch.setattr(gateway_main, "_resolve_strict_identity", nobody)
    with TestClient(gateway_main.app) as anon:
        resp = anon.post("/api/documents/improve", json={"text": "Please meet at noon."})
    assert resp.status_code == 401


def test_documents_improve_invalid_payload(client):
    """A body that is not an object: 400."""
    assert client.post("/api/documents/improve", json=["nope"]).status_code == 400


def test_documents_improve_happy_path(client, monkeypatch):
    """The same payload shape as mail: ok, improved, marked, notes."""
    provider = _FakeProvider(text="Robin can come to the picnic on Saturday.")
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post(
            "/api/documents/improve",
            json={"text": "Robin can come too the picnic on Saturday."},
        )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["improved"] == "Robin can come to the picnic on Saturday."
    assert isinstance(body["marked"], list)
    assert body["notes"] == []
    # The improvement is asked of the model with the mail prompt's rules.
    assert provider.calls[0]["options"]["request_source"] == "shared-llm/documents"


def test_documents_improve_word_added_at_start(client, monkeypatch):
    """A word inserted at the very start is marked with a zero-length original span."""
    provider = _FakeProvider(text="Please Hello world.")
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": "Hello world."})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["improved"] == "Please Hello world."
    assert body["notes"] == []
    marked = body["marked"]
    assert len(marked) == 1
    assert marked[0]["start"] == 0
    assert marked[0]["end"] == 0
    assert marked[0]["original"] == ""
    assert marked[0]["improved"] == "Please "


def test_documents_improve_word_added_in_middle(client, monkeypatch):
    """A word inserted in the middle is marked with a zero-length original span."""
    provider = _FakeProvider(text="Hello nice world.")
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": "Hello world."})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["improved"] == "Hello nice world."
    assert body["notes"] == []
    marked = body["marked"]
    assert len(marked) == 1
    assert marked[0]["start"] == 6
    assert marked[0]["end"] == 6
    assert marked[0]["original"] == ""
    assert marked[0]["improved"] == "nice "


def test_documents_improve_word_added_at_end(client, monkeypatch):
    """A word appended at the very end is marked with a zero-length original span."""
    provider = _FakeProvider(text="Hello world. today")
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": "Hello world."})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["improved"] == "Hello world. today"
    assert body["notes"] == []
    marked = body["marked"]
    assert len(marked) == 1
    assert marked[0]["start"] == 12
    assert marked[0]["end"] == 12
    assert marked[0]["original"] == ""
    assert marked[0]["improved"] == " today"


def test_documents_improve_altered_number_refused(client, monkeypatch):
    """A changed number is refused with 422, exactly as in mail."""
    provider = _FakeProvider(text="Please meet at 5 o'clock.")
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": "Please meet at 3 o'clock."})
    assert resp.status_code == 422


def test_documents_improve_empty_text_refused(client, monkeypatch):
    """No text to improve: 422."""
    provider = _FakeProvider(text="unused")
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": "   "})
    assert resp.status_code == 422


def test_documents_improve_cloud_model_refused(client, monkeypatch):
    """Active provider is a cloud model: 503, text never leaves the household."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: False)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": "Hello world."})
    assert resp.status_code == 503
    assert "local model" in resp.json()["detail"].lower()


def test_documents_improve_model_busy_returns_503(client, monkeypatch):
    """SlotBusyError from the provider: 503 with a plain "Try again"."""
    from services.gateway.llm_providers import SlotBusyError

    provider = _FakeProvider(exc=SlotBusyError("no slots available"))
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": "Hello world."})
    assert resp.status_code == 503
    assert "try again" in resp.json()["detail"].lower()


def test_documents_improve_long_text_paragraph_by_paragraph(client, monkeypatch):
    """A long text is improved per paragraph with offsets in whole-text terms."""
    paragraphs = _long_paragraphs(40)
    text = "\n".join(paragraphs)
    assert len(text) > 3000

    def answer(messages):
        # Improve the one paragraph this call was given.
        return messages[-1]["content"].replace("practice", "sample")

    provider = _FakeProvider(answer)
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": text})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # Two paragraphs per model call.
    assert len(provider.calls) == 20
    expected = "\n".join(p.replace("practice", "sample") for p in paragraphs)
    assert body["improved"] == expected
    assert body["notes"] == []
    # Marked changes point into the whole original text.
    first = body["marked"][0]
    assert text[first["start"]:first["end"]] == "practice"
    assert first["improved"] == "sample"


def test_documents_improve_long_text_keeps_bad_paragraph(client, monkeypatch):
    """A paragraph whose answer breaks the rules keeps its words, with one note."""
    paragraphs = _long_paragraphs(40)
    text = "\n".join(paragraphs)

    def answer(messages):
        # Paragraph 3 sneaks in a changed number; the rest improve cleanly.
        content = messages[-1]["content"]
        if "number 3" in content:
            return content.replace("3", "4")
        return content.replace("practice", "sample")

    provider = _FakeProvider(answer)
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": text})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert f"practice paragraph number 3" in body["improved"]
    # One note for all kept paragraphs, not one per paragraph.
    assert len(body["notes"]) == 1 and "kept" in body["notes"][0]


def test_documents_improve_long_text_busy_refuses(client, monkeypatch):
    """The model going busy mid-document still refuses with 503, as in mail."""
    from services.gateway.llm_providers import SlotBusyError

    paragraphs = _long_paragraphs(40)
    text = "\n".join(paragraphs)

    class _BusyProvider(_FakeProvider):
        async def generate(self, model, messages, options=None, chunk_callback=None):
            self.calls.append({"messages": messages})
            if "number 5" in messages[-1]["content"]:
                raise SlotBusyError("no slots available")
            return messages[-1]["content"].replace("practice", "sample")

    provider = _BusyProvider(text="")
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post("/api/documents/improve", json={"text": text})
    assert resp.status_code == 503


def test_documents_improve_single_huge_paragraph_refused(client, monkeypatch):
    """One paragraph over the segment limit: 422, no model call at all."""
    provider = _FakeProvider(text="unused")
    _patch_local(monkeypatch, provider)

    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post(
            "/api/documents/improve",
            json={"text": "word " * 1200},  # 6000 chars, one paragraph
        )
    assert resp.status_code == 422
    assert provider.calls == []


def test_documents_improve_over_total_limit_refused(client, monkeypatch):
    """Beyond the total limit the request is refused without model calls."""
    provider = _FakeProvider(text="unused")
    _patch_local(monkeypatch, provider)

    paragraphs = _long_paragraphs(280)
    assert len("\n".join(paragraphs)) > writing_help.MAX_TOTAL
    with TestClient(gateway_main.app, headers=client.headers) as c:
        resp = c.post(
            "/api/documents/improve",
            json={"text": "\n".join(paragraphs)},
        )
    assert resp.status_code == 422
    assert provider.calls == []


# --- the two routes share one behaviour --------------------------------------


def test_mail_and_documents_answer_alike(client, monkeypatch):
    """The same text through both routes gets the same improved answer."""
    original = "Robin can come too the picnic on Saturday."
    improved = "Robin can come to the picnic on Saturday."

    def answer(messages):
        return improved

    _patch_local(monkeypatch, _FakeProvider(answer))
    with TestClient(gateway_main.app, headers=client.headers) as c:
        by_mail = c.post("/api/mail/improve", json={"text": original})
        by_documents = c.post("/api/documents/improve", json={"text": original})
    assert by_mail.status_code == 200, by_mail.text
    assert by_documents.status_code == 200, by_documents.text
    assert by_mail.json() == by_documents.json()


def test_shared_module_rejects_missing_text():
    """The shared function refuses whitespace-only text with 422."""
    import asyncio

    with pytest.raises(Exception) as raised:
        asyncio.run(writing_help.improve_text("   ", source="shared-llm/test"))
    assert "No text to improve" in str(raised.value)
