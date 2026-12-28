"""Provider routing.

Covers the cloud-slot generalization: OpenRouter and OpenAI both speak /v1/chat/completions
and share llm_cloud_url + llm_cloud_api_key, so selecting a provider in the UI must
resolve to that provider's canonical endpoint without a second setting, while
a custom typed URL is still honored.
"""
from __future__ import annotations

import pytest

from services.gateway.config_validator import validate_config
from services.gateway.llm_providers import (
    OllamaProvider,
    OpenAICompatibleProvider,
    OpenRouterProvider,
    get_provider,
)


def test_openrouter_alias_points_at_generic_provider():
    assert OpenRouterProvider is OpenAICompatibleProvider


@pytest.mark.asyncio
async def test_get_provider_openrouter_uses_canonical_url():
    from services.gateway.llm_providers import CLOUD_PROVIDER_DEFAULT_URLS
    provider = await get_provider({"active_llm_provider": "openrouter"})
    assert isinstance(provider, OpenAICompatibleProvider)
    assert provider.provider_name == "openrouter"
    assert provider.base_url == CLOUD_PROVIDER_DEFAULT_URLS["openrouter"]


@pytest.mark.asyncio
async def test_get_provider_ollama_requires_local_url():
    with pytest.raises(RuntimeError):
        await get_provider({"active_llm_provider": "ollama", "llm_local_url": ""})


@pytest.mark.asyncio
async def test_get_provider_ollama_returns_local_provider():
    provider = await get_provider({
        "active_llm_provider": "ollama",
        "llm_local_url": "http://localhost:11434",
    })
    assert isinstance(provider, OllamaProvider)


@pytest.mark.asyncio
async def test_get_provider_unknown_falls_back_to_ollama():
    # A provider name that is neither local nor a known cloud slot must not be
    # silently treated as cloud: it degrades to the local provider path.
    provider = await get_provider({
        "active_llm_provider": "mystery",
        "llm_local_url": "http://localhost:11434",
    })
    assert isinstance(provider, OllamaProvider)


def test_config_validator_rejects_unknown_provider():
    result = validate_config({
        "active_llm_provider": "mystery",
        "identity_svc_url": "http://identity:8000",
        "redis_url": "redis://redis:6379",
        "llm_local_url": "http://localhost:11434",
    })
    assert any("active_llm_provider" in f for f in result.critical_failures)
