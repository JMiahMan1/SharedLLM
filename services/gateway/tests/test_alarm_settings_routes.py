"""Settings > Alarms through the gateway, and a rich alarm's content reaching
Execution through the timer route.

Two thin routes: identity decides who may read or change a person's default
snooze length (a grown member their own, a minor's parents theirs), and the
timer proxy must pass the alarm's content sequence and its own snooze override
on instead of dropping them.
"""
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app


@pytest.fixture
def wired(monkeypatch):
    calls: list[tuple] = []
    replies: dict = {}

    async def fake_identity(request, method, path, **kwargs):
        calls.append((method, path, kwargs.get("json")))
        return replies.get((method, path), (200, {}))

    monkeypatch.setattr(gateway_main, "_identity_as_caller", fake_identity)
    return calls, replies


def test_a_person_reads_and_changes_their_own_snooze_length(wired):
    calls, replies = wired
    mine = {"default_snooze_minutes": 9, "music": {}, "can_change": True}
    replies[("GET", "/api/users/me/alarm-settings")] = (200, mine)
    replies[("PUT", "/api/users/me/alarm-settings")] = (200, {**mine, "default_snooze_minutes": 12})
    client = TestClient(app)

    assert client.get("/api/users/me/alarm-settings").json() == mine
    changed = client.put("/api/users/me/alarm-settings", json={"default_snooze_minutes": 12, "music": {}})
    assert changed.status_code == 200
    assert changed.json()["default_snooze_minutes"] == 12
    assert calls[-1] == (
        "PUT",
        "/api/users/me/alarm-settings",
        {"default_snooze_minutes": 12, "music": {}},
    )


def test_a_minors_snooze_length_is_read_and_changed_by_their_parents(wired):
    calls, replies = wired
    replies[("PUT", "/api/users/kid/alarm-settings")] = (200, {
        "default_snooze_minutes": 5, "music": {"query": "soft piano"},
        "username": "kid", "managed_by_parent": True, "can_change": True,
    })
    resp = TestClient(app).put(
        "/api/users/kid/alarm-settings", json={"default_snooze_minutes": 5, "music": {"query": "soft piano"}},
    )
    assert resp.status_code == 200
    assert resp.json()["managed_by_parent"] is True
    assert calls[-1][1] == "/api/users/kid/alarm-settings"


def test_a_refusal_is_passed_on_unchanged(wired):
    _calls, replies = wired
    replies[("GET", "/api/users/sibling/alarm-settings")] = (403, {"detail": "Not your settings"})
    resp = TestClient(app).get("/api/users/sibling/alarm-settings")
    assert resp.status_code == 403
    assert resp.json() == {"detail": "Not your settings"}


@pytest.mark.asyncio
async def test_the_timer_route_carries_the_alarm_content_and_snooze(monkeypatch):
    from services.gateway import main

    seen: dict = {}

    async def fake_proxy(request, path, payload, as_user=None):
        seen.update(path=path, payload=payload)
        return JSONResponse(content={"status": "SUCCESS"})

    monkeypatch.setattr(main, "_proxy_execution_with_identity", fake_proxy)

    await main.proxy_add_timer(_request({
        "title": "Wake Up", "type": "alarm", "time_str": "07:00",
        "alarm_content": [
            {"kind": "weather"},
            {"kind": "chime", "sound": "gentle_chime"},
            {"kind": "tts", "text": "Time to get up"},
        ],
        "snooze_minutes": 12,
    }))

    assert seen["path"] == "/execute/timer"
    assert seen["payload"]["alarm_content"] == [
        {"kind": "weather"},
        {"kind": "chime", "sound": "gentle_chime"},
        {"kind": "tts", "text": "Time to get up"},
    ]
    assert seen["payload"]["snooze_minutes"] == 12


@pytest.mark.asyncio
async def test_a_plain_timer_sends_neither_alarm_field(monkeypatch):
    from services.gateway import main

    seen: dict = {}

    async def fake_proxy(request, path, payload, as_user=None):
        seen.update(path=path, payload=payload)
        return JSONResponse(content={"status": "SUCCESS"})

    monkeypatch.setattr(main, "_proxy_execution_with_identity", fake_proxy)

    await main.proxy_add_timer(_request({"title": "Tea", "type": "timer", "duration_str": "5m"}))

    assert "alarm_content" not in seen["payload"]
    assert "snooze_minutes" not in seen["payload"]


def _request(body):
    req = MagicMock()
    req.json = AsyncMock(return_value=body)
    return req
