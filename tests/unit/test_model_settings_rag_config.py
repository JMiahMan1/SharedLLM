"""RAG reads both local model names from settings; no code-side default."""
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

import services.rag.main as rag
from services import config as cfg


class _Conn:
    def execute(self, _sql):
        class _Result:
            def fetchone(self):
                return (0,)

        return _Result()

    def commit(self):
        return None

    def close(self):
        return None


@pytest.mark.asyncio
async def test_lifespan_uses_embedding_and_rerank_settings(monkeypatch):
    async def resolve():
        return True

    monkeypatch.setattr(cfg, "resolve_runtime_config", resolve)
    monkeypatch.setattr(cfg, "EMBEDDING_MODEL", "embedding-from-settings")
    monkeypatch.setattr(cfg, "RERANK_MODEL", "rerank-from-settings")

    loaded = []
    fake_embedder = SimpleNamespace(embed=lambda *args, **kwargs: [[0.0] * 768])
    monkeypatch.setattr(rag, "_init_embedder", lambda name: loaded.append(name) or fake_embedder)
    monkeypatch.setattr(rag.os, "makedirs", lambda *a, **k: None)
    monkeypatch.setattr(rag.db, "get_db_connection", lambda: _Conn())
    monkeypatch.setattr(rag.db, "detect_dimension", lambda _embed, fallback: 768)
    monkeypatch.setattr(rag.db, "init_schema", lambda *_a: None)
    monkeypatch.setattr(rag.db, "get_stored_model", lambda _conn: None)
    monkeypatch.setattr(rag.db, "set_stored_model", lambda *_a: None)
    monkeypatch.setattr(rag, "_ensure_dimension_consistent", lambda *_a: None)
    monkeypatch.setattr(rag, "build_adapter", lambda _conn: None)
    monkeypatch.setattr(rag, "_migrate_legacy_device_rows", lambda: None)
    monkeypatch.setattr(rag, "_rename_legacy_collection_in_text", lambda: None)
    monkeypatch.setattr(rag, "reindex_all", lambda: None)
    monkeypatch.setattr(rag, "_warm_reranker", lambda: None)
    monkeypatch.setattr(rag, "_seed_protocol_lessons", lambda: None)
    monkeypatch.setattr(rag, "_conn", lambda: _Conn())
    monkeypatch.setattr(rag, "_flush_device_references", lambda: None)

    async def noop():
        return None

    monkeypatch.setattr(rag, "_device_index_loop", noop)

    async with rag.lifespan(FastAPI()):
        assert rag.EMBEDDING_MODEL == "embedding-from-settings"
        assert rag.RERANK_MODEL == "rerank-from-settings"
        assert loaded == ["embedding-from-settings"]

    assert rag.health()["embedding_model"] == "embedding-from-settings"
    assert rag.health()["rerank_model"] == "rerank-from-settings"
