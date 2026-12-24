"""Every notice a timer sends must be one telemetry takes (it refused some with 422)."""

import pytest

from services.common import notify
from services.execution.handlers import timer
from services.telemetry import notices


@pytest.fixture
def sent(monkeypatch):
    out: list[dict] = []

    async def send(payload, **_):
        out.append(payload)
        return True

    monkeypatch.setattr(notify, "send", send)
    return out


@pytest.mark.asyncio
async def test_ring_ended_signal_is_accepted_by_telemetry(sent):
    """Without it the other phones keep ringing after a timer was stopped on one."""
    await timer._send_timer_ring_ended({"id": "t1", "user_id": "alice"}, "1")
    assert [p["user"] for p in sent] == ["alice"]
    fields = notices.parse(sent[0])
    assert fields["signal"] is True


@pytest.mark.asyncio
async def test_a_service_bucket_is_nobodys_phone(sent):
    record = {"id": "tick", "user_id": "__health__", "type": "reminder", "title": "Tick"}
    assert await timer._resolve_timer_audience(record, "__health__") == []
    assert await timer._resolve_timer_audience({**record, "user_id": "alice"}, "alice") == ["alice"]
