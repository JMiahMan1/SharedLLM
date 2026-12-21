import asyncio

from services.common import notify
from services.common import quiet_hours as qh


class DummyResp:
    status = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class DummyClient:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(json)
        return DummyResp()


def test_notify_send_respects_quiet_hours_when_opted_in(monkeypatch):
    qh.clear_cache()
    qh._store_cache({qh.SETTING_WINDOW: '{"start": 0, "end": 23}'})
    client = DummyClient()
    payload = {"user": "alex", "category": "home", "title": "t", "body": "b", "respect_quiet_hours": True}
    try:
        ok = asyncio.run(notify.send(payload, client=client, telemetry="http://t", secret="s"))
        assert ok is False
        assert client.calls == []
    finally:
        qh.clear_cache()


def test_notify_send_emergency_bypass_passes_quiet_hours(monkeypatch):
    qh.clear_cache()
    qh._store_cache({qh.SETTING_WINDOW: '{"start": 0, "end": 23}'})
    client = DummyClient()
    payload = {
        "user": "alex",
        "category": "home",
        "title": "t",
        "body": "b",
        "respect_quiet_hours": True,
        "emergency_bypass": True,
    }
    try:
        ok = asyncio.run(notify.send(payload, client=client, telemetry="http://t", secret="s"))
        assert ok is True
        assert len(client.calls) == 1
    finally:
        qh.clear_cache()
