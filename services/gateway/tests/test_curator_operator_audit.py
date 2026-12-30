"""Curator operator audit trail, model resolution logging and evaluation hooks."""

from __future__ import annotations

from typing import Any

import pytest

from services.gateway import cache as gateway_cache
from services.gateway import curator_operator as op


@pytest.fixture()
def redis_store(monkeypatch: pytest.MonkeyPatch):
    import fakeredis

    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: store)
    return store


@pytest.fixture(autouse=True)
def isolated_eval_hooks():
    """Eval hooks are module-global; never let one test leak hooks into another."""
    saved = {kind: list(fns) for kind, fns in op.EVAL_HOOKS.items()}
    op.EVAL_HOOKS.clear()
    yield
    op.EVAL_HOOKS.clear()
    op.EVAL_HOOKS.update(saved)


@pytest.fixture()
def audit_log(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    from services.common import audit as audit_mod

    events: list[tuple[str, dict[str, Any]]] = []

    def fake_audit(event: str, *, user=None, origin=None, service=None, **fields):
        events.append((event, {"user": user, "origin": origin, "service": service, **fields}))

    monkeypatch.setattr(audit_mod, "audit", fake_audit)
    return events


class TestModelResolutionAudit:
    async def test_resolution_and_fallback_logged(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        settings = await _chain_settings_monkeypatched(monkeypatch, {"primary-model"})
        session = await op.create_session(user="tester")
        await op.append_message(session["id"], "user", "do the thing")
        outcome = await op.run_turn(session["id"], user="tester", settings=settings)
        assert outcome["resolved_model"] == "backup-model"
        assert outcome["fallbacks"] == [{"model": "primary-model", "provider": "local", "error": "primary-model overloaded"}]

        events = {name: fields for name, fields in audit_log}
        resolution = next(f for n, f in audit_log if n == "curator_operator.model_resolution")
        assert resolution["resolved_model"] == "backup-model"
        assert resolution["selection_reason"] == "auto_rank"
        assert resolution["chain"] == ["primary-model", "backup-model"]
        assert next(f for n, f in audit_log if n == "curator_operator.model_fallback")["failed_model"] == "primary-model"

        # The assistant message records the resolution for the UI.
        messages = await op.list_messages(session["id"])
        meta = messages[-1]["meta"]
        assert meta["resolved_model"] == "backup-model" and meta["selection_reason"] == "auto_rank"
        assert meta["fallbacks"][0]["model"] == "primary-model"
        assert events  # sanity: audit called at all

    async def test_no_eligible_models_audited(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        settings = await _chain_settings_monkeypatched(monkeypatch, set())

        async def tags_only(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, {"models": [{"name": "no-tools"}]}, 1.0
            if url.endswith("/api/show"):
                return 200, {"capabilities": []}, 1.0
            raise AssertionError(url)

        monkeypatch.setattr(op, "_http_json", tags_only)
        session = await op.create_session(user="tester")
        await op.append_message(session["id"], "user", "hello")
        with pytest.raises(op.AllModelsFailedError):
            await op.run_turn(session["id"], user="tester", settings=settings)
        resolution = [f for n, f in audit_log if n == "curator_operator.model_resolution"]
        assert resolution and resolution[0]["outcome"] == "no_eligible_models"

    async def test_all_models_failed_during_generation_audited(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        """When candidates exist but all fail during generation, model_resolution with outcome='all_models_failed' must be emitted."""
        settings = await _chain_settings_monkeypatched(monkeypatch, {"primary-model", "backup-model"})

        async def tags_only(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, {"models": [{"name": "primary-model"}, {"name": "backup-model"}]}, 1.0
            if url.endswith("/api/show"):
                name = payload["name"]
                return (
                    200,
                    {"model_info": {"general.context_length": 8192}, "capabilities": {"tools": True}},
                    1.0 + (0.0 if name == "primary-model" else 1.0),
                )
            raise AssertionError(url)

        monkeypatch.setattr(op, "_http_json", tags_only)
        session = await op.create_session(user="tester")
        await op.append_message(session["id"], "user", "hello")
        with pytest.raises(op.AllModelsFailedError) as exc_info:
            await op.run_turn(session["id"], user="tester", settings=settings)
        resolution = [f for n, f in audit_log if n == "curator_operator.model_resolution"]
        assert resolution and resolution[0]["outcome"] == "all_models_failed"
        # Verify chain and fallbacks are carried in the event
        assert resolution[0]["chain"] == ["primary-model", "backup-model"]
        assert len(resolution[0]["fallbacks"]) == 2

    async def test_evaluation_hooks_receive_events(self, redis_store, monkeypatch: pytest.MonkeyPatch):
        settings = await _chain_settings_monkeypatched(monkeypatch, {"primary-model"})
        seen: list[tuple[str, dict[str, Any]]] = []
        op.register_eval_hook("model_routing", lambda payload: seen.append(("model_routing", payload)))
        op.register_eval_hook("model_fallback", lambda payload: seen.append(("model_fallback", payload)))

        session = await op.create_session(user="tester")
        await op.append_message(session["id"], "user", "hello")
        await op.run_turn(session["id"], user="tester", settings=settings)
        kinds = {kind for kind, _ in seen}
        assert {"model_routing", "model_fallback"} <= kinds
        routing = next(p for kind, p in seen if kind == "model_routing")
        assert routing["resolved_model"] == "backup-model" and routing["chain"] == ["primary-model", "backup-model"]

    async def test_broken_hook_never_breaks_the_turn(self, redis_store, monkeypatch: pytest.MonkeyPatch):
        settings = await _chain_settings_monkeypatched(monkeypatch, set())

        def broken(payload):
            raise RuntimeError("hook bug")

        op.register_eval_hook("model_routing", broken)
        session = await op.create_session(user="tester")
        await op.append_message(session["id"], "user", "hello")
        outcome = await op.run_turn(session["id"], user="tester", settings=settings)
        assert outcome["resolved_model"] == "primary-model"


class TestToolAudit:
    async def test_tool_call_audited_with_model_and_confirmation_state(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        async def fake_curator_http(method: str, path: str, *, payload=None, timeout=15.0):
            return 200, {"jobs": []}

        monkeypatch.setattr(op._bridge, "_curator_http", fake_curator_http)
        await op.execute_tool(
            "curator.list_jobs", {}, user="alice", session_id="cops_x", model="m1", provider="local", settings={"llm_local_url": "http://x"}
        )
        fields = next(f for n, f in audit_log if n == "curator_operator.tool_call")
        assert fields["user"] == "alice"
        assert fields["tool"] == "curator.list_jobs"
        assert fields["model"] == "m1" and fields["provider"] == "local"
        assert fields["outcome"] == "ok" and fields["confirmation_state"] == "not_required"
        assert len(fields["args_sha256"]) == 64

    async def test_confirmation_required_audited_and_hooked(self, redis_store, audit_log, monkeypatch: pytest.MonkeyPatch):
        seen: list[dict[str, Any]] = []
        op.register_eval_hook("tool_result", lambda payload: seen.append(payload))
        with pytest.raises(op.ConfirmationRequired):
            await op.execute_tool("curator.cancel_job", {"job_id": "job-1"}, user="alice", settings={"llm_local_url": "http://x"})
        gate = next(f for n, f in audit_log if n == "curator_operator.tool_call")
        assert gate["outcome"] == "confirmation_required"
        created = next(f for n, f in audit_log if n == "curator_operator.confirmation_created")
        assert created["tool"] == "curator.cancel_job"
        decision = [f for n, f in audit_log if n == "curator_operator.confirmation_decided"]
        assert decision == []  # not decided yet

        # A decided confirmation emits the hook.
        op.register_eval_hook("confirmation_decision", lambda payload: seen.append(payload))
        pending = await op.get_confirmation(created["confirmation_id"])
        await op.decide_confirmation(str(pending["id"]), "rejected", decided_by="human")
        assert any(p.get("decision") == "rejected" for p in seen)


async def _chain_settings_monkeypatched(monkeypatch: pytest.MonkeyPatch, fail_names: set[str]) -> dict[str, Any]:
    """Shared fixture logic: two local models, generate fails for chosen names."""
    from services.gateway import llm_providers

    async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
        if url.endswith("/api/tags"):
            return 200, {"models": [{"name": "primary-model"}, {"name": "backup-model"}]}, 1.0
        if url.endswith("/api/show"):
            name = payload["name"]
            return (
                200,
                {"model_info": {"general.context_length": 8192}, "capabilities": {"tools": True}},
                1.0 + (0.0 if name == "primary-model" else 1.0),
            )
        raise AssertionError(url)

    async def fake_generate(self, model: str, messages, options=None, chunk_callback=None):
        if model in fail_names:
            raise RuntimeError(f"{model} overloaded")
        return f"answer from {model}"

    monkeypatch.setattr(op, "_http_json", fake_http)
    monkeypatch.setattr(llm_providers.OllamaProvider, "generate", fake_generate)
    return {"llm_local_url": "http://local-runtime.internal"}
