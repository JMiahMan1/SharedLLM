import pytest
from unittest.mock import AsyncMock, patch
from types import SimpleNamespace

from services.execution.handlers import llm_status


class MockResp:
    def __init__(self, status=200, json_data=None, text=""):
        self.status = status
        self._json = json_data if json_data is not None else {}
        self._text = text

    async def json(self):
        return self._json

    async def text(self):
        return self._text


@pytest.mark.asyncio
async def test_happy_path_with_tags():
    identity_settings = [
        {"key": "active_llm_provider", "value": "alpaca"},
        {"key": "assistant_model", "value": "assistant-v1"},
        {"key": "coding_model", "value": "coder-v1"},
        {"key": "librarian_model", "value": "librarian-v1"},
        {"key": "default_model", "value": "default-v1"},
        {"key": "llm_local_url", "value": "http://alpaca:11434"},
    ]

    runtime_resp = {
        "loaded_models": [
            {
                "name": "model-a",
                "engine": "llama.cpp",
                "active_requests": 1,
                "queued_requests": 0,
                "size_gib": 3.5,
                "ctx_size": 4096,
                "parallel": 1,
                "spec_type": None,
                "spec_draft_n_max": None,
                "total_requests_processed": 10,
            }
        ]
    }
    tags_resp = {
        "models": [
            {"name": "model-a", "size": 3758096384},  # ~3.5 GiB
            {"name": "model-b", "size": 2147483648},
        ]
    }

    async def mock_get(url, **kwargs):
        if "/api/settings" in url:
            return MockResp(200, identity_settings)
        if url.endswith("/admin/runtime"):
            return MockResp(200, runtime_resp)
        if url.endswith("/api/tags"):
            return MockResp(200, tags_resp)
        return MockResp(404, {})

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=mock_get)
    mock_client_ctx = AsyncMock()
    mock_client_ctx.__aenter__.return_value = mock_client
    mock_client_ctx.__aexit__.return_value = None

    with patch("services.execution.handlers.llm_status.get_client", return_value=mock_client_ctx):
        req = SimpleNamespace(include_available=True)
        result = await llm_status.handle_llm_runtime_status(req)

    assert result["status"] == "SUCCESS"
    detail = result["detail"]
    assert detail["alpaca_reachable"] is True
    assert detail["assigned_models"]["assistant_model"] == "assistant-v1"
    assert detail["assigned_models"]["coding_model"] == "coder-v1"
    assert detail["assigned_models"]["librarian_model"] == "librarian-v1"
    assert len(detail["loaded_models"]) == 1
    assert detail["loaded_models"][0]["name"] == "model-a"
    assert detail["available_models"] is not None
    assert len(detail["available_models"]) == 2


@pytest.mark.asyncio
async def test_secret_filtering():
    # Identity settings contains secrets that must never be returned
    identity_settings = [
        {"key": "assistant_model", "value": "assistant-v1"},
        {"key": "coding_model", "value": "coder-v1"},
        {"key": "librarian_model", "value": "librarian-v1"},
        {"key": "openai_api_key", "value": "sk-secret-123"},
        {"key": "internal_secret", "value": "supersecret"},
        {"key": "ha_token", "value": "ha-token-abc"},
        {"key": "llm_local_url", "value": "http://alpaca:11434"},
    ]

    async def mock_get(url, **kwargs):
        if "/api/settings" in url:
            return MockResp(200, identity_settings)
        if url.endswith("/admin/runtime"):
            return MockResp(200, {"loaded_models": []})
        return MockResp(404, {})

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=mock_get)
    mock_client_ctx = AsyncMock()
    mock_client_ctx.__aenter__.return_value = mock_client
    mock_client_ctx.__aexit__.return_value = None

    with patch("services.execution.handlers.llm_status.get_client", return_value=mock_client_ctx):
        req = SimpleNamespace(include_available=False)
        result = await llm_status.handle_llm_runtime_status(req)

    assert result["status"] == "SUCCESS"
    detail = result["detail"]
    assigned = detail["assigned_models"]
    # Only allowlisted keys should be present
    assert "assistant_model" in assigned
    assert "coding_model" in assigned
    assert "librarian_model" in assigned
    # Secrets must not appear
    assert "openai_api_key" not in assigned
    assert "internal_secret" not in assigned
    assert "ha_token" not in assigned
    # Also ensure no secret-like keys leaked into the whole detail except assigned_models structure
    for bad_key in ["openai_api_key", "internal_secret", "ha_token", "OPENAI_API_KEY"]:
        assert bad_key not in str(detail)


@pytest.mark.asyncio
async def test_alpaca_unreachable_fallback():
    identity_settings = [
        {"key": "assistant_model", "value": "assistant-v1"},
        {"key": "coding_model", "value": "coder-v1"},
        {"key": "librarian_model", "value": "librarian-v1"},
        {"key": "llm_local_url", "value": "http://alpaca:11434"},
    ]

    async def mock_get(url, **kwargs):
        if "/api/settings" in url:
            return MockResp(200, identity_settings)
        if url.endswith("/admin/runtime"):
            raise Exception("Connection refused")
        return MockResp(404, {})

    mock_client = AsyncMock()
    mock_client.get = AsyncMock(side_effect=mock_get)
    mock_client_ctx = AsyncMock()
    mock_client_ctx.__aenter__.return_value = mock_client
    mock_client_ctx.__aexit__.return_value = None

    with patch("services.execution.handlers.llm_status.get_client", return_value=mock_client_ctx):
        req = SimpleNamespace(include_available=False)
        result = await llm_status.handle_llm_runtime_status(req)

    assert result["status"] == "SUCCESS"
    detail = result["detail"]
    assert detail["alpaca_reachable"] is False
    assert "alpaca_error" in detail
    # Still returns assigned models
    assert detail["assigned_models"]["assistant_model"] == "assistant-v1"
    assert detail["assigned_models"]["coding_model"] == "coder-v1"