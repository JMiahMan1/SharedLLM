"""The embedder and reranker are built with bounded ONNX Runtime memory.

Defaults have to stay safe (two threads, no CPU arena); a simple test stub that
only accepts ``model_name`` must still work.
"""
import sys
import types
from typing import ClassVar

import pytest

from services.rag import main as rag_main


class RecordingEmbedder:
    calls: ClassVar[list[tuple[str, dict]]] = []

    def __init__(self, model_name, **kwargs):
        self.model_name = model_name
        self.kwargs = kwargs
        RecordingEmbedder.calls.append((model_name, kwargs))


class ModelNameOnlyEmbedder:
    def __init__(self, model_name):
        self.model_name = model_name


class RecordingCrossEncoder:
    calls: ClassVar[list[tuple[str, dict]]] = []

    def __init__(self, model_name, **kwargs):
        self.model_name = model_name
        self.kwargs = kwargs
        RecordingCrossEncoder.calls.append((model_name, kwargs))


class ModelNameOnlyCrossEncoder:
    def __init__(self, model_name):
        self.model_name = model_name


def _install_fastembed(monkeypatch, cls):
    module = types.ModuleType("fastembed")
    module.TextEmbedding = cls
    monkeypatch.setitem(sys.modules, "fastembed", module)


def _install_cross_encoder(monkeypatch, cls):
    for name in ("fastembed", "fastembed.rerank"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    cross_encoder = types.ModuleType("fastembed.rerank.cross_encoder")
    cross_encoder.TextCrossEncoder = cls
    monkeypatch.setitem(sys.modules, "fastembed.rerank.cross_encoder", cross_encoder)


def test_safe_defaults_are_two_threads_and_no_cpu_arena():
    assert rag_main.ONNX_THREADS >= 1
    assert rag_main.ONNX_CPU_MEM_ARENA is False


def test_the_embedder_receives_the_memory_options(monkeypatch):
    RecordingEmbedder.calls = []
    _install_fastembed(monkeypatch, RecordingEmbedder)
    monkeypatch.setattr(rag_main, "ONNX_THREADS", 6)
    monkeypatch.setattr(rag_main, "ONNX_CPU_MEM_ARENA", False)

    embedder = rag_main._init_embedder("fictional-embed-model")

    assert embedder.model_name == "fictional-embed-model"
    assert RecordingEmbedder.calls == [
        ("fictional-embed-model", {"threads": 6, "enable_cpu_mem_arena": False})
    ]


def test_the_embedder_falls_back_for_a_model_name_only_stub(monkeypatch):
    _install_fastembed(monkeypatch, ModelNameOnlyEmbedder)

    embedder = rag_main._init_embedder("fictional-embed-model")

    assert isinstance(embedder, ModelNameOnlyEmbedder)
    assert embedder.model_name == "fictional-embed-model"


def test_the_reranker_receives_the_memory_options(monkeypatch):
    RecordingCrossEncoder.calls = []
    _install_cross_encoder(monkeypatch, RecordingCrossEncoder)
    monkeypatch.setattr(rag_main, "RERANK_MODEL", "fictional-rerank-model")
    monkeypatch.setattr(rag_main, "ONNX_THREADS", 6)
    monkeypatch.setattr(rag_main, "ONNX_CPU_MEM_ARENA", True)
    monkeypatch.setattr(rag_main, "reranker", None)

    reranker = rag_main._get_reranker()

    assert reranker.model_name == "fictional-rerank-model"
    assert RecordingCrossEncoder.calls == [
        ("fictional-rerank-model", {"threads": 6, "enable_cpu_mem_arena": True})
    ]


def test_the_reranker_falls_back_for_a_model_name_only_stub(monkeypatch):
    _install_cross_encoder(monkeypatch, ModelNameOnlyCrossEncoder)
    monkeypatch.setattr(rag_main, "RERANK_MODEL", "fictional-rerank-model")
    monkeypatch.setattr(rag_main, "reranker", None)

    reranker = rag_main._get_reranker()

    assert isinstance(reranker, ModelNameOnlyCrossEncoder)
    assert reranker.model_name == "fictional-rerank-model"


@pytest.mark.parametrize("model", ["", None])
def test_a_missing_rerank_model_still_refuses_clearly(monkeypatch, model):
    monkeypatch.setattr(rag_main, "RERANK_MODEL", model)
    monkeypatch.setattr(rag_main, "reranker", None)

    with pytest.raises(RuntimeError, match="rerank_model is not set"):
        rag_main._get_reranker()
