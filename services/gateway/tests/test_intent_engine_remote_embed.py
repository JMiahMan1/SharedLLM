"""IntentEngine gets its vectors from RAG's one ONNX embedder, not a second copy.

The phrasebook and the queries are fictional on purpose: these tests only care
that the gateway embeds through ``/rag/embed`` and degrades cleanly when RAG is
restarting.
"""
import json
import sys
import urllib.error

import pytest

from services.gateway import intent_engine as ie_module
from services.gateway.intent_engine import MAX_SEMANTIC_QUERY_CHARS, IntentEngine


def _phrasebook(tmp_path):
    path = tmp_path / "phrasebook.json"
    path.write_text(json.dumps({
        "widget_on": ["activate the widget"],
        "widget_off": ["deactivate the widget"],
    }))
    return path


def _vector(text: str) -> list[float]:
    if "deactivate" in text:
        return [0.0, 1.0, 0.0]
    return [1.0, 0.0, 0.0]


def _engine(tmp_path):
    engine = IntentEngine()
    engine.phrasebook_path = str(_phrasebook(tmp_path))
    return engine


def test_load_embeds_the_phrasebook_through_rag_and_classifies(tmp_path, monkeypatch):
    # If anything tried ``from fastembed import TextEmbedding`` this would raise.
    monkeypatch.setitem(sys.modules, "fastembed", None)
    engine = _engine(tmp_path)
    calls: list[tuple[list[str], str, float]] = []

    def _post_embed(texts, kind, timeout):
        calls.append((list(texts), kind, timeout))
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _post_embed)

    engine.load()

    assert engine.is_active is True
    assert calls == [
        (["activate the widget", "deactivate the widget"], "document", ie_module.STARTUP_EMBED_TIMEOUT_S)
    ]

    calls.clear()
    intent, confidence = engine.classify("engage the gadget")

    assert intent == "widget_on"
    assert confidence == pytest.approx(1.0)
    assert calls == [(["engage the gadget"], "query", ie_module.QUERY_EMBED_TIMEOUT_S)]


def test_load_survives_a_rag_outage_and_retries_after_the_cooldown(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    attempts = {"count": 0}

    def _post_embed(texts, kind, timeout):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise urllib.error.URLError("rag is restarting")
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _post_embed)

    engine.load()  # must not raise

    assert engine.is_active is False
    assert engine._phrases == ["activate the widget", "deactivate the widget"]

    # The cooldown has not passed: no second attempt, just the safe answer.
    assert engine.classify("engage the gadget") == ("unknown", 0.0)
    assert attempts["count"] == 1

    # Once the cooldown passes, the lazy retry indexes the stored phrasebook.
    engine._retry_at = 0.0
    intent, confidence = engine.classify("engage the gadget")

    assert intent == "widget_on"
    assert confidence == pytest.approx(1.0)
    assert engine.is_active is True
    assert attempts["count"] == 3  # failed startup, successful document retry, successful query


def test_a_long_chat_prompt_never_reaches_the_embedder(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    calls: list[str] = []

    def _post_embed(texts, kind, timeout):
        calls.append(kind)
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _post_embed)
    engine.load()
    calls.clear()

    intent, confidence = engine.classify("x" * (MAX_SEMANTIC_QUERY_CHARS + 1))

    assert (intent, confidence) == ("unknown", 0.0)
    assert calls == []


def test_a_failed_query_embedding_degrades_without_raising(tmp_path, monkeypatch):
    engine = _engine(tmp_path)

    def _works(texts, kind, timeout):
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _works)
    engine.load()
    assert engine.is_active is True

    def _rag_down(texts, kind, timeout):
        raise urllib.error.URLError("rag is restarting")

    monkeypatch.setattr(engine, "_post_embed", _rag_down)

    assert engine.classify("engage the gadget") == ("unknown", 0.0)


def test_phrasebooks_larger_than_rags_batch_limit_are_chunked(tmp_path, monkeypatch):
    path = tmp_path / "phrasebook.json"
    path.write_text(json.dumps({"widget_on": [f"activate widget {i}" for i in range(130)]}))
    engine = IntentEngine()
    engine.phrasebook_path = str(path)
    sizes: list[int] = []

    def _post_embed(texts, kind, timeout):
        sizes.append(len(texts))
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _post_embed)

    engine.load()

    assert sizes == [128, 2]
    assert engine.is_active is True


def test_retry_vectorize_uses_the_longer_retry_timeout(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    timeouts: list[float] = []

    def _post_embed(texts, kind, timeout):
        timeouts.append(timeout)
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _post_embed)
    engine._phrases = ["activate the widget"]
    engine._phrase_labels = ["widget_on"]
    engine._retry_at = 0.0

    engine._retry_vectorize()

    assert timeouts == [ie_module.RETRY_EMBED_TIMEOUT_S]
    assert engine.is_active is True


def test_overlapping_retries_are_skipped_while_the_lock_is_held(tmp_path, monkeypatch):
    engine = _engine(tmp_path)
    calls: list[float] = []

    def _post_embed(texts, kind, timeout):
        calls.append(timeout)
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _post_embed)
    engine._phrases = ["activate the widget"]
    engine._phrase_labels = ["widget_on"]
    engine._retry_at = 0.0

    # Another worker thread is already retrying: this call must skip, not stampede.
    assert engine._retry_lock.acquire(blocking=False)
    try:
        engine._retry_vectorize()
        assert calls == []
        assert engine.is_active is False
    finally:
        engine._retry_lock.release()

    # Once the lock is free, the retry proceeds with the retry timeout.
    engine._retry_vectorize()
    assert calls == [ie_module.RETRY_EMBED_TIMEOUT_S]
    assert engine.is_active is True


def test_an_empty_phrasebook_leaves_the_router_inactive(tmp_path, monkeypatch):
    path = tmp_path / "phrasebook.json"
    path.write_text(json.dumps({"fallbacks": ["hello there"]}))
    engine = IntentEngine()
    engine.phrasebook_path = str(path)

    def _post_embed(texts, kind, timeout):
        raise AssertionError("an empty phrasebook must never reach the embedder")

    monkeypatch.setattr(engine, "_post_embed", _post_embed)

    engine.load()

    assert engine.is_active is False


def test_startup_and_retry_timeouts_are_raised():
    """STARTUP_EMBED_TIMEOUT_S and RETRY_EMBED_TIMEOUT_S are >= 30.0; QUERY_EMBED_TIMEOUT_S == 2.0."""
    assert ie_module.STARTUP_EMBED_TIMEOUT_S >= 30.0
    assert ie_module.RETRY_EMBED_TIMEOUT_S >= 30.0
    assert ie_module.QUERY_EMBED_TIMEOUT_S == 2.0


def test_load_uses_retry_lock_to_prevent_race_with_retry_vectorize(tmp_path, monkeypatch):
    """load() acquires _retry_lock so a concurrent _retry_vectorize() cannot race."""
    engine = _engine(tmp_path)
    calls: list[str] = []

    def _post_embed(texts, kind, timeout):
        calls.append(kind)
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _post_embed)

    # Simulate another thread holding the lock (as _retry_vectorize would).
    assert engine._retry_lock.acquire(blocking=False)
    try:
        engine.load()
        # load() should return early without embedding when lock is held.
        assert calls == []
        assert engine.is_active is False
    finally:
        engine._retry_lock.release()

    # With lock free, load() proceeds normally.
    engine.load()
    assert calls == ["document"]
    assert engine.is_active is True


def test_retry_vectorize_skips_when_load_holds_lock(tmp_path, monkeypatch):
    """_retry_vectorize() skips cleanly if load() is currently holding _retry_lock."""
    engine = _engine(tmp_path)
    calls: list[float] = []

    def _post_embed(texts, kind, timeout):
        calls.append(timeout)
        return {"vectors": [_vector(text) for text in texts]}

    monkeypatch.setattr(engine, "_post_embed", _post_embed)
    engine._phrases = ["activate the widget"]
    engine._phrase_labels = ["widget_on"]
    engine._retry_at = 0.0

    # Simulate load() holding the lock.
    assert engine._retry_lock.acquire(blocking=False)
    try:
        engine._retry_vectorize()
        # _retry_vectorize() should skip without calling _post_embed.
        assert calls == []
        assert engine.is_active is False
    finally:
        engine._retry_lock.release()

    # Once lock is free, _retry_vectorize() proceeds with retry timeout.
    engine._retry_vectorize()
    assert calls == [ie_module.RETRY_EMBED_TIMEOUT_S]
    assert engine.is_active is True
