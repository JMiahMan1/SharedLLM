"""Per-mission provider selection (admin opt-in) for Raven missions.

A mission can name its own provider ("ollama" or a cloud provider) without
changing the household's ``active_llm_provider``. Creating one on a cloud
provider is admin-only; the agent loop builds that provider from the mission row
and skips every local VRAM/slot probe.
"""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from services.gateway import agent_loop
from services.gateway import main as gateway_main
from services.gateway.llm_providers import (
    CLOUD_PROVIDER_DEFAULT_URLS,
    OllamaProvider,
    OpenAICompatibleProvider,
    get_mission_provider,
    get_provider,
)
from services.gateway.main import app

SECRET = "test-internal-secret"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(gateway_main, "INTERNAL_SECRET", SECRET)
    enqueued: list[dict] = []

    async def _resolve(payload: dict):
        named = payload.get("rag_user") or payload.get("user_id")
        if named in ("admin", 1):
            return {"user": "admin", "id": 1, "is_admin": True}
        if named in ("alex", 7):
            return {"user": "alex", "id": 7, "is_admin": False}
        from fastapi import HTTPException

        raise HTTPException(status_code=401, detail="Invalid credentials")

    async def _settings():
        return {"coding_model": "coder"}

    async def _prompt(query: str) -> str:
        return "system"

    async def _enqueue(**kwargs):
        enqueued.append(kwargs)
        owner = gateway_main._mission_owner_id(kwargs["creds"])
        return {"id": 1, "user_id": owner, "provider": kwargs.get("provider")}

    monkeypatch.setattr(gateway_main, "resolve_identity", _resolve)
    monkeypatch.setattr(gateway_main, "get_llm_settings", _settings)
    monkeypatch.setattr(gateway_main, "_build_raven_system_prompt", _prompt)
    monkeypatch.setattr(gateway_main, "_enqueue_user_mission", _enqueue)
    c = TestClient(app)
    c.enqueued = enqueued
    return c


def _create(client, provider=None, user="admin"):
    body = {"query": "build a thing"}
    if provider is not None:
        body["provider"] = provider
    return client.post(
        "/api/raven/missions",
        json=body,
        headers={"X-Internal-Secret": SECRET, "X-User-Id": user},
    )


def test_admin_can_create_a_mission_on_cline_pass(client):
    resp = _create(client, "cline_pass")
    assert resp.status_code == 200, resp.text
    assert client.enqueued[-1]["provider"] == "cline_pass"
    assert resp.json()["mission"]["provider"] == "cline_pass"


def test_non_admin_cannot_create_a_mission_on_a_cloud_provider(client):
    resp = _create(client, "cline_pass", user="alex")
    assert resp.status_code == 403
    assert "admin" in resp.json()["detail"].lower()
    assert client.enqueued == []


def test_an_unknown_provider_is_a_400(client):
    resp = _create(client, "mystery")
    assert resp.status_code == 400
    assert "mystery" in resp.json()["detail"]
    assert client.enqueued == []


def test_non_admin_may_still_choose_local(client):
    resp = _create(client, "ollama", user="alex")
    assert resp.status_code == 200, resp.text
    assert client.enqueued[-1]["provider"] == "ollama"


def test_omitting_the_provider_keeps_the_household_default(client):
    resp = _create(client)
    assert resp.status_code == 200, resp.text
    assert client.enqueued[-1]["provider"] is None


@pytest.mark.asyncio
async def test_mission_provider_is_local_to_the_mission():
    settings = {
        "active_llm_provider": "ollama",
        "llm_local_url": "http://localhost:11434",
        "llm_cloud_api_key_cline_pass": "per-provider-key",
    }
    # Other callers keep the household provider ...
    assert isinstance(await get_provider(settings), OllamaProvider)
    # ... while this mission runs on its own cloud provider.
    mission_provider = await get_mission_provider(settings, "cline_pass")
    assert isinstance(mission_provider, OpenAICompatibleProvider)
    assert mission_provider.provider_name == "cline_pass"
    assert mission_provider.base_url == CLOUD_PROVIDER_DEFAULT_URLS["cline_pass"]
    assert mission_provider.api_key == "per-provider-key"
    assert settings["active_llm_provider"] == "ollama"


@pytest.mark.asyncio
async def test_per_provider_key_wins_over_the_shared_key():
    provider = await get_mission_provider(
        {
            "active_llm_provider": "cline_pass",
            "llm_cloud_api_key": "shared-key",
            "llm_cloud_api_key_cline_pass": "per-provider-key",
        },
        "cline_pass",
    )
    assert provider.api_key == "per-provider-key"


@pytest.mark.asyncio
async def test_shared_key_is_only_used_when_the_provider_is_active():
    # Active provider matches: the shared key is a legitimate fallback.
    provider = await get_mission_provider(
        {"active_llm_provider": "cline_pass", "llm_cloud_api_key": "shared-key"},
        "cline_pass",
    )
    assert provider.api_key == "shared-key"

    # Active provider differs: the shared key belongs to that other provider.
    with pytest.raises(RuntimeError) as exc:
        await get_mission_provider(
            {"active_llm_provider": "openai", "llm_cloud_api_key": "shared-key"},
            "cline_pass",
        )
    assert "llm_cloud_api_key_cline_pass" in str(exc.value)
    assert "shared-key" not in str(exc.value)


@pytest.mark.asyncio
async def test_a_missing_key_fails_clearly_without_the_key():
    with pytest.raises(RuntimeError) as exc:
        await get_mission_provider(
            {"active_llm_provider": "ollama", "llm_cloud_api_key": "unrelated-secret"},
            "cline_pass",
        )
    message = str(exc.value)
    assert "No API key configured for mission provider 'cline_pass'" in message
    assert "unrelated-secret" not in message


@pytest.mark.asyncio
async def test_a_mission_does_not_inherit_another_providers_custom_url():
    provider = await get_mission_provider(
        {
            "active_llm_provider": "openrouter",
            "llm_cloud_url": "https://custom-openrouter.example/v1/chat/completions",
            "llm_cloud_api_key_cline_pass": "per-provider-key",
        },
        "cline_pass",
    )
    assert provider.base_url == CLOUD_PROVIDER_DEFAULT_URLS["cline_pass"]


@pytest.mark.asyncio
async def test_cloud_missions_skip_local_vram_probing(monkeypatch):
    async def _boom(*args, **kwargs):
        raise AssertionError("cloud missions must not probe the local server")

    monkeypatch.setattr(agent_loop, "_live_local_ctx", _boom)

    params = await agent_loop.get_vram_safe_params(
        "deepseek-chat",
        {"llm_local_url": "http://localhost:11434", "llm_local_max_ctx": "16384"},
        "cline_pass",
    )
    assert params["num_ctx"] == 131072
    assert params["num_predict"] == 3072
    assert params["temperature"] == 0.1


@pytest.mark.asyncio
async def test_cloud_context_can_be_overridden_per_provider(monkeypatch):
    async def _boom(*args, **kwargs):
        raise AssertionError("cloud missions must not probe the local server")

    monkeypatch.setattr(agent_loop, "_live_local_ctx", _boom)

    params = await agent_loop.get_vram_safe_params(
        "deepseek-chat",
        {"llm_cloud_max_ctx_cline_pass": "65536"},
        "cline_pass",
    )
    assert params["num_ctx"] == 65536


class _FakeResponse:
    status = 200

    def raise_for_status(self):
        return None

    async def json(self):
        return {"choices": [{"message": {"content": "hello"}}]}


@pytest.mark.asyncio
async def test_cloud_generation_never_touches_local_slots(monkeypatch):
    calls: list[tuple[str, str]] = []

    class _Client:
        async def post(self, url, json=None, headers=None, timeout=None):
            calls.append(("post", url))
            return _FakeResponse()

        async def get(self, url, **kwargs):
            calls.append(("get", url))
            raise AssertionError("cloud generation must not poll the local server")

    @asynccontextmanager
    async def _fake_shared_client():
        yield _Client()

    monkeypatch.setattr("services.gateway.main.shared_http_client", _fake_shared_client)

    provider = await get_mission_provider(
        {"active_llm_provider": "ollama", "llm_cloud_api_key_cline_pass": "key"},
        "cline_pass",
    )
    result = await provider.generate("deepseek-chat", [{"role": "user", "content": "hi"}])

    assert result == "hello"
    assert calls == [("post", CLOUD_PROVIDER_DEFAULT_URLS["cline_pass"])]
    assert not any("/api/ps" in url for _, url in calls)


@pytest.mark.asyncio
async def test_the_mission_row_is_the_source_of_the_provider(monkeypatch):
    requested: list[str] = []

    class _Client:
        async def get(self, url, headers=None, timeout=None):
            requested.append(url)
            return _FakeJsonResponse({"id": 5, "provider": "cline_pass"})

    @asynccontextmanager
    async def _fake_shared_client():
        yield _Client()

    monkeypatch.setattr("services.gateway.agent_loop.shared_http_client", _fake_shared_client)

    assert await agent_loop._mission_provider_name(5) == "cline_pass"
    assert requested and requested[0].endswith("/api/raven/missions/5")
    assert await agent_loop._mission_provider_name(None) is None


class _FakeJsonResponse:
    status = 200

    def __init__(self, data):
        self._data = data

    async def json(self):
        return self._data
