"""A request to announce to "all devices" reaches execution as the whole house, not one room.

The report was "I asked Jarvis to announce to ALL devices, it's only announcing
to the loft echo dot". The model often leaves the target out and the words the
person said are the only evidence of what they meant. The old auto-fill read a
trailing place out of the sentence ("announcing to the loft echo dot ...") and
set ``device_name``, which sent the announcement to that one speaker. A
whole-house phrase must set ``everywhere`` instead, in any case and with or
without "the"; anything else keeps the old one-place behaviour.
"""
from __future__ import annotations

import pytest

from services.gateway import orchestrator
from services.gateway.schemas import ResolvedCredentials


class _Resp:
    status = 200

    async def json(self):
        return {"status": "SUCCESS", "message": "ok"}


class _Client:
    def __init__(self, sent: list[dict]):
        self.sent = sent

    async def post(self, url, json=None, headers=None, timeout=None):
        self.sent.append(json or {})
        return _Resp()


class _Ctx:
    def __init__(self, sent: list[dict]):
        self.sent = sent

    async def __aenter__(self):
        return _Client(self.sent)

    async def __aexit__(self, *exc):
        return False


async def _announce_payload(monkeypatch, query: str, *, model_payload: dict | None = None) -> dict:
    """The payload the gateway posts to execution for one announcement tool call."""
    sent: list[dict] = []
    monkeypatch.setattr(orchestrator, "_get", lambda settings, key: "http://execution.invalid")
    monkeypatch.setattr("services.gateway.main.shared_http_client", lambda: _Ctx(sent))
    creds = ResolvedCredentials(user="test", is_admin=True, ha_url="http://ha.invalid", ha_token="t")
    tool_data = {"action": "AnnouncementRequest",
                 "payload": dict(model_payload or {"message": "Dinner is ready"})}
    await orchestrator._run_single_tool("AnnouncementRequest", tool_data, query, creds)
    assert len(sent) == 1, f"one call to execution: {sent}"
    return sent[0]


@pytest.mark.parametrize("query", [
    "announce to all devices that dinner is ready",
    "announce dinner is ready to every device",
    "tell everyone dinner is ready",
    "announce everywhere that dinner is ready",
    "announce to the whole house that dinner is ready",
    "Announce to ALL the speakers: dinner is ready",
    "announce to all of them dinner is ready",
])
async def test_a_whole_house_phrase_sets_everywhere(monkeypatch, query):
    """Lowercase, without the article, or phrased as a place: all mean the whole house."""
    payload = await _announce_payload(monkeypatch, query)
    assert payload.get("everywhere") is True, payload
    assert not payload.get("device_name"), "the whole house is not one device"


async def test_one_named_room_is_still_one_room(monkeypatch):
    """A request that names a room keeps going to that room only."""
    payload = await _announce_payload(monkeypatch, "announce dinner is ready in the loft")
    assert not payload.get("everywhere")
    assert payload.get("device_name") == "loft"


async def test_a_named_room_next_to_the_message_is_not_a_whole_house_request(monkeypatch):
    """"all the laundry is done" is the message, not a target."""
    payload = await _announce_payload(
        monkeypatch, "announce in the loft that all the laundry is done",
        model_payload={"message": "all the laundry is done"})
    assert not payload.get("everywhere")


async def test_a_target_the_model_named_is_never_overridden(monkeypatch):
    """An explicit device from the model stands, even if the sentence says "everywhere"."""
    payload = await _announce_payload(
        monkeypatch, "announce everywhere that dinner is ready",
        model_payload={"message": "Dinner is ready", "device_name": "Kitchen Speaker"})
    assert payload.get("device_name") == "Kitchen Speaker"
    assert not payload.get("everywhere")
