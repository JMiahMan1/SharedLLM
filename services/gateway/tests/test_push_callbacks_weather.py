"""The weather reminder's Acknowledge button acts as the person who tapped it."""
from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from services.gateway import push_callbacks, push_routes, weather_routes


@pytest.fixture()
def weather(monkeypatch):
    seen = []

    async def caller(_request):
        return {"user": "alex"}

    async def call(method, path, *, params=None, json=None):
        seen.append((method, path, params, json))
        return {"acknowledged": True}

    monkeypatch.setattr(push_routes, "_caller", caller)
    monkeypatch.setattr(weather_routes, "_call", call)
    return seen


def test_weather_ack_is_registered():
    assert "weather_ack" in push_callbacks.PUSH_CALLBACKS


def test_acknowledge_sends_the_rule_the_episode_and_the_caller(weather):
    body = asyncio.run(push_callbacks.PUSH_CALLBACKS["weather_ack"](
        object(), {"rule": "hay", "episode": 1_800_000_000}, None))
    assert body == {"acknowledged": True}
    assert weather == [("POST", "/ack", None, {"rule": "hay", "episode": 1_800_000_000, "user": "alex"})]


def test_acknowledge_needs_a_rule(weather):
    with pytest.raises(HTTPException) as refused:
        asyncio.run(push_callbacks.PUSH_CALLBACKS["weather_ack"](object(), {}, None))
    assert refused.value.status_code == 422
    assert weather == []
