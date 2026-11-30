"""Validation must use /v1/models, not /api/tags.

A router can expose a model over the OpenAI-compatible endpoint while the
native tags endpoint knows nothing about it. Using tags here would mark a valid
vision model as uninstalled.
"""
import pytest

from services.common import model_settings


class _Response:
    status = 200

    def __init__(self, payload):
        self._payload = payload

    async def json(self):
        return self._payload


class _Session:
    def __init__(self):
        self.urls = []

    async def get(self, url, **kwargs):
        self.urls.append(url)
        if url.endswith("/v1/models"):
            return _Response({"data": [{"id": "router-vision:7b"}, {"name": "assistant:q4"}]})
        if url.endswith("/api/tags"):
            return _Response({"models": [{"name": "tags-only:latest"}]})
        raise AssertionError(f"unexpected URL: {url}")


@pytest.mark.asyncio
async def test_v1_only_models_count_as_installed():
    model_settings.reset_state()
    session = _Session()

    installed = await model_settings.fetch_installed_models(session, "http://model-host:11434/")

    assert installed == {"router-vision:7b", "assistant:q4"}
    assert all(url.endswith("/v1/models") for url in session.urls), session.urls
    assert "tags-only:latest" not in installed
