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


class FailingResp:
    status = 503

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class FailingClient:
    def __init__(self):
        self.calls = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(json)
        return FailingResp()


def test_send_result_distinguishes_held_from_failed_without_mutating_payload():
    qh.clear_cache()
    qh._store_cache({qh.SETTING_WINDOW: '{"start": 0, "end": 23}'})
    held_payload = {"user": "alex", "category": "home", "title": "t", "body": "b"}
    failed_payload = {"user": "alex", "category": "home", "title": "t", "body": "b",
                      "respect_quiet_hours": False}
    held_before = dict(held_payload)
    failed_before = dict(failed_payload)
    try:
        held = asyncio.run(notify.send_result(held_payload, client=FailingClient(),
                                              telemetry="http://t", secret="s"))
        failed = asyncio.run(notify.send_result(failed_payload, client=FailingClient(),
                                                telemetry="http://t", secret="s"))
    finally:
        qh.clear_cache()

    assert held.status == "held_quiet_hours"
    assert held.held is True
    assert held.sent is False
    assert held.failed is False
    assert bool(held) is False

    assert failed.status == "failed"
    assert failed.failed is True
    assert failed.sent is False
    assert failed.held is False
    assert bool(failed) is False

    # Caller payloads must not be mutated.
    assert held_payload == held_before
    assert failed_payload == failed_before
    assert "_delivery" not in held_payload
    assert "_delivery" not in failed_payload


def test_send_result_sent_and_send_backward_compat():
    qh.clear_cache()
    qh._store_cache({qh.SETTING_WINDOW: '{"start": 0, "end": 23}'})
    client = DummyClient()
    payload = {"user": "alex", "category": "home", "title": "t", "body": "b",
               "emergency_bypass": True}
    before = dict(payload)
    try:
        result = asyncio.run(notify.send_result(payload, client=client,
                                                telemetry="http://t", secret="s"))
        ok = asyncio.run(notify.send(dict(payload), client=DummyClient(),
                                     telemetry="http://t", secret="s"))
    finally:
        qh.clear_cache()

    assert result.status == "sent"
    assert result.sent is True
    assert bool(result) is True
    assert payload == before
    assert ok is True
