"""Curator operator model discovery, selection and fallback (synthetic fixtures).

No network: ``curator_operator._http_json`` is monkeypatched with canned
responses, and model names come from the fixtures only - the module itself
must never contain a model name (see test_curator_operator_no_hardcoded_models).
"""

from __future__ import annotations

import pytest

from services.gateway import cache as gateway_cache
from services.gateway import curator_operator as op


@pytest.fixture()
def redis_store(monkeypatch: pytest.MonkeyPatch):
    import fakeredis

    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: store)
    return store


def _local_candidate(name: str, **kw) -> op.ModelCandidate:
    defaults = dict(provider="local", privacy="local", context_window=8192, tool_calling=True, health="ready", latency_ms=5.0, source="local_catalog")
    defaults.update(kw)
    return op.ModelCandidate(name=name, **defaults)


class TestDiscovery:
    async def test_local_catalog_discovery_with_show_details(self, monkeypatch: pytest.MonkeyPatch):
        async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, {"models": [{"name": "model-a"}, {"name": "model-b"}, {"name": ""}, {"other": 1}]}, 3.0
            if url.endswith("/api/show"):
                body = (
                    {"model_info": {"general.context_length": 8192, "nested.context_length": 32768}, "capabilities": {"tools": True}}
                    if payload.get("name") == "model-b"
                    else {"model_info": {"general.context_length": 4096}, "capabilities": ["tools", "vision"]}
                )
                return 200, body, 4.0
            raise AssertionError(f"unexpected url {url}")

        monkeypatch.setattr(op, "_http_json", fake_http)
        candidates = await op.discover_models({"llm_local_url": "http://local-runtime.internal"})
        names = {c.name for c in candidates}
        assert names == {"model-a", "model-b"}
        by_name = {c.name: c for c in candidates}
        assert by_name["model-a"].tool_calling is True
        assert by_name["model-a"].context_window == 4096
        assert by_name["model-b"].context_window == 32768
        assert all(c.provider == "local" and c.privacy == "local" and c.health == "ready" for c in candidates)

    async def test_remote_only_when_policy_and_key_allow(self, monkeypatch: pytest.MonkeyPatch):
        seen_urls: list[str] = []

        async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            seen_urls.append(url)
            if "/api/tags" in url:
                raise RuntimeError("no local runtime")
            if url.endswith("/models"):
                if "openrouter" in url:
                    return 401, {"error": "no key"}, 2.0
                return 200, {"data": [{"id": "remote-model-x"}, {"id": ""}]}, 2.0
            raise AssertionError(f"unexpected url {url}")

        monkeypatch.setattr(op, "_http_json", fake_http)
        settings = {
            "llm_local_url": "http://local-runtime.internal",
            "llm_cloud_api_key_openai": "test-key-openai",
        }
        # Remote blocked by policy: no cloud catalogs are even contacted.
        candidates = await op.discover_models(settings, allow_remote=False)
        assert candidates == []
        # Remote allowed: only providers with a configured key are queried.
        candidates = await op.discover_models(settings, allow_remote=True)
        remote = [c for c in candidates if c.privacy == "remote"]
        assert [c.name for c in remote] == ["remote-model-x"]
        assert all(c.provider == "openai" and c.tool_calling and c.health == "ready" for c in remote)
        assert not any("openrouter" in u for u in seen_urls if u.endswith("/models"))

    async def test_no_local_url_yields_nothing(self):
        assert await op.discover_models({}) == []


class TestFilterAndRank:
    def test_filter_eligible_capabilities(self):
        candidates = [
            _local_candidate("no-tools", tool_calling=False),
            _local_candidate("small", context_window=2048),
            _local_candidate("good"),
            _local_candidate("remote", provider="openai", privacy="remote", context_window=131072),
        ]
        eligible = op.filter_eligible(candidates, min_context=4096, require_tool_calling=True, allow_remote=False)
        assert [c.name for c in eligible] == ["good"]

    def test_filter_unknown_context_kept_but_zero_rejected_by_min(self):
        unknown = [_local_candidate("unknown-ctx", context_window=0)]
        assert [c.name for c in op.filter_eligible(unknown, min_context=4096)] == ["unknown-ctx"]
        assert op.filter_eligible(unknown, min_context=4096)  # 0 = unknown is not filtered by min_context

    def test_filter_unreachable_health(self):
        assert not op.filter_eligible([_local_candidate("dead", health="unreachable")])

    def test_rank_local_first_then_order_context_latency(self):
        candidates = [
            _local_candidate("remote-1", provider="openai", privacy="remote", context_window=131072),
            _local_candidate("local-small", context_window=2048),
            _local_candidate("local-big", context_window=32768, latency_ms=99.0),
            _local_candidate("remote-2", provider="openai", privacy="remote", context_window=131072, latency_ms=1.0),
        ]
        ranked = op.rank_candidates(candidates, order=["remote-2"])
        assert [c.name for c in ranked] == ["local-big", "local-small", "remote-2", "remote-1"]

    def test_rank_admin_order_within_local_tier(self):
        candidates = [_local_candidate("a"), _local_candidate("b"), _local_candidate("c")]
        ranked = op.rank_candidates(candidates, order=["c", "a"])
        assert [c.name for c in ranked] == ["c", "a", "b"]


class TestChain:
    def test_session_override_wins_and_builds_fallback_chain(self):
        candidates = [_local_candidate("a"), _local_candidate("b", context_window=4096)]
        primary, chain, reason = op.resolve_model_chain(candidates, session_override="b")
        assert reason == "session_override"
        assert primary.name == "b"
        assert [c.name for c in chain] == ["b", "a"]

    def test_admin_default_when_no_override(self):
        candidates = [_local_candidate("a"), _local_candidate("b")]
        primary, _, reason = op.resolve_model_chain(candidates, admin_default="b")
        assert reason == "admin_default" and primary.name == "b"

    def test_invalid_override_falls_through_to_auto_rank(self):
        candidates = [_local_candidate("a"), _local_candidate("b")]
        primary, _, reason = op.resolve_model_chain(candidates, session_override="not-in-list")
        assert reason == "auto_rank" and primary.name == "a"

    def test_remote_blocked_removes_remote_candidates(self):
        candidates = [
            _local_candidate("remote-only", provider="openai", privacy="remote", context_window=131072),
            _local_candidate("local-tools", tool_calling=False),
        ]
        primary, chain, reason = op.resolve_model_chain(candidates, allow_remote=False)
        assert reason == "no_eligible_models" and primary is None and chain == []

    def test_no_eligible_models(self):
        primary, _chain, reason = op.resolve_model_chain([_local_candidate("x", tool_calling=False)])
        assert reason == "no_eligible_models" and primary is None


class TestPolicyMerge:
    def test_effective_policy_admin_settings(self):
        policy = op.effective_policy(
            {
                "curator_operator_default_model": "admin-choice",
                "curator_operator_model_order": "one, two",
                "curator_operator_allow_remote": "true",
                "curator_operator_min_context": "8192",
            }
        )
        assert policy["default_model"] == "admin-choice"
        assert policy["model_order"] == ["one", "two"]
        assert policy["allow_remote"] is True
        assert policy["min_context"] == 8192

    def test_runtime_overrides_win(self, redis_store):
        policy = op.effective_policy(
            {"curator_operator_allow_remote": "false"},
            {"allow_remote": "true", "min_context": "16384"},
        )
        assert policy["allow_remote"] is True
        assert policy["min_context"] == 16384

    async def test_runtime_policy_roundtrip(self, redis_store):
        await op.update_runtime_policy(default_model="runtime-choice", max_parallel_jobs=3)
        loaded = await op.load_runtime_policy()
        assert loaded["default_model"] == "runtime-choice"
        assert loaded["max_parallel_jobs"] == "3"


class TestResolveModelsLive:
    async def test_resolve_models_with_override_and_remote(self, monkeypatch: pytest.MonkeyPatch, redis_store):
        async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, {"models": [{"name": "local-model"}]}, 1.0
            if url.endswith("/api/show"):
                return 200, {"model_info": {"general.context_length": 8192}, "capabilities": {"tools": True}}, 1.0
            if url.endswith("/models"):
                return 200, {"data": [{"id": "remote-model"}]}, 1.0
            raise AssertionError(url)

        monkeypatch.setattr(op, "_http_json", fake_http)
        settings = {"llm_local_url": "http://local-runtime.internal", "llm_cloud_api_key_openai": "test-key"}
        await op.update_runtime_policy(allow_remote="true")
        primary, chain, reason = await op.resolve_models(settings, "")
        assert primary is not None and primary.name == "local-model" and reason == "auto_rank"
        assert [c.name for c in chain] == ["local-model", "remote-model"]
        # Per-session override promotes the remote model to primary.
        session = await op.create_session(user="tester")
        await op.set_session_model_override(session["id"], "remote-model", "openai")
        primary, chain, reason = await op.resolve_models(settings, session["id"])
        assert reason == "session_override" and primary.name == "remote-model"


class TestPromptFit:
    def test_estimate_prompt_tokens_positive_and_conservative(self):
        messages = [{"role": "user", "content": "hello world"}]
        estimate = op.estimate_prompt_tokens(messages)
        assert estimate >= 1
        total_chars = sum(len(m["role"]) + len(m["content"]) for m in messages)
        assert estimate >= max(1, total_chars // 4)

    def test_prompt_fits_unknown_context(self):
        messages = [{"role": "user", "content": "x" * 10000}]
        assert op.prompt_fits_model(messages, 0) is True
        assert op.prompt_fits_model(messages, -1) is True

    def test_prompt_does_not_fit_small_known_context(self):
        messages = [{"role": "user", "content": "x" * 20000}]
        assert op.prompt_fits_model(messages, 1024) is False

    def test_prompt_fits_large_known_context(self):
        messages = [{"role": "user", "content": "hello"}]
        assert op.prompt_fits_model(messages, 8192) is True


class TestRunTurnPromptFit:
    async def test_does_not_send_to_model_that_does_not_fit_and_uses_fallback(self, redis_store, monkeypatch: pytest.MonkeyPatch):
        calls: list[str] = []

        async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, {"models": [{"name": "small-model"}, {"name": "big-model"}]}, 1.0
            if url.endswith("/api/show"):
                name = (payload or {}).get("name")
                ctx = 64 if name == "small-model" else 32768
                return 200, {"capabilities": ["completion", "tools"], "model_info": {"llama.context_length": ctx}}, 1.0
            raise AssertionError(url)

        class FakeProvider:
            async def generate(self, model: str, messages: list[dict[str, str]]) -> str:
                calls.append(model)
                return f"answer from {model}"

        async def fake_provider(settings, provider_name: str):
            return FakeProvider()

        monkeypatch.setattr(op, "_http_json", fake_http)
        monkeypatch.setattr(op.llm_providers, "get_mission_provider", fake_provider)

        session = await op.create_session(user="tester")
        big_prompt = "word " * 200
        await op.append_message(session["id"], "user", big_prompt)
        # Force the unfitting model to be first in the chain so we prove it is
        # skipped (never sent to) and the fallback is used instead.
        await op.set_session_model_override(session["id"], "small-model", "local")
        settings = {"llm_local_url": "http://localhost:11434", "llm_providers": ""}
        outcome = await op.run_turn(session["id"], user="tester", settings=settings)

        assert outcome["resolved_model"] == "big-model"
        assert calls == ["big-model"]
        assert outcome["fallbacks"][0]["model"] == "small-model"
        assert outcome["fallbacks"][0]["reason"] == "prompt_does_not_fit"

    async def test_does_not_send_to_unfitting_fallback_model(self, redis_store, monkeypatch: pytest.MonkeyPatch):
        calls: list[str] = []

        async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, {"models": [{"name": "big-model"}, {"name": "tiny-model"}]}, 1.0
            if url.endswith("/api/show"):
                name = (payload or {}).get("name")
                ctx = 32768 if name == "big-model" else 64
                return 200, {"capabilities": ["completion", "tools"], "model_info": {"llama.context_length": ctx}}, 1.0
            raise AssertionError(url)

        class FakeProvider:
            async def generate(self, model: str, messages: list[dict[str, str]]) -> str:
                calls.append(model)
                if model == "big-model":
                    raise RuntimeError("big-model unavailable")
                return f"answer from {model}"

        async def fake_provider(settings, provider_name: str):
            return FakeProvider()

        monkeypatch.setattr(op, "_http_json", fake_http)
        monkeypatch.setattr(op.llm_providers, "get_mission_provider", fake_provider)

        session = await op.create_session(user="tester")
        await op.append_message(session["id"], "user", "word " * 200)
        # big-model is first (larger context) but fails; tiny-model is the
        # fallback and must NOT be sent the prompt because it does not fit.
        settings = {"llm_local_url": "http://localhost:11434", "llm_providers": ""}
        with pytest.raises(op.AllModelsFailedError) as exc:
            await op.run_turn(session["id"], user="tester", settings=settings)

        assert calls == ["big-model"]
        assert "does not fit" in str(exc.value)

    async def test_all_models_do_not_fit_raises_clear_error(self, redis_store, monkeypatch: pytest.MonkeyPatch):
        calls: list[str] = []

        async def fake_http(method: str, url: str, *, payload=None, headers=None, timeout=10.0):
            if url.endswith("/api/tags"):
                return 200, {"models": [{"name": "tiny-model"}]}, 1.0
            if url.endswith("/api/show"):
                return 200, {"capabilities": ["completion", "tools"], "model_info": {"llama.context_length": 32}}, 1.0
            raise AssertionError(url)

        class FakeProvider:
            async def generate(self, model: str, messages: list[dict[str, str]]) -> str:
                calls.append(model)
                return "should not happen"

        async def fake_provider(settings, provider_name: str):
            return FakeProvider()

        monkeypatch.setattr(op, "_http_json", fake_http)
        monkeypatch.setattr(op.llm_providers, "get_mission_provider", fake_provider)

        session = await op.create_session(user="tester")
        await op.append_message(session["id"], "user", "word " * 200)
        settings = {"llm_local_url": "http://localhost:11434", "llm_providers": ""}
        with pytest.raises(op.AllModelsFailedError) as exc:
            await op.run_turn(session["id"], user="tester", settings=settings)

        assert calls == []
        assert "does not fit" in str(exc.value)
