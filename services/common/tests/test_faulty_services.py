"""The three faults seen in the microservice logs since deploy 457e42b35, reproduced here.

Each fault had a cause in the code; each cause is repaired, and these tests pin the
repair so a regression cannot bring the fault back into the log at ERROR level:

* ``execution: ERROR ClientConnectorError`` — the GPU voice box is down. The cause
  was every reply paying the full connect timeout and logging an ERROR. The repair
  (services/execution/tts.py, the SPEECH_HEALTH breaker) fails fast and says it once —
  the breaker's single diagnostic line, never one per reply. Reproduced by
  ``test_a_down_voice_box_is_not_an_error``.
* ``homehub: ERROR`` and ``homehub: RuntimeError`` — a phone drops its websocket. The
  cause was the send/receive loop treating the closed socket as a fault and logging
  an ERROR (and re-raising the RuntimeError). The repair (services/homehub/api.py,
  WSConnection.gone) ends the connection quietly. Reproduced by
  ``test_a_dropped_phone_is_not_an_error`` and ``test_only_an_unexpected_runtime_error_is_told``.

The per-service suites carry the same repairs in their own words
(services/execution/tests/test_tts_gpu_offline.py,
services/homehub/tests/test_ws_client_left.py); this file is the single place that
names all three faults together.
"""

from __future__ import annotations

import asyncio
import errno
import json
from types import SimpleNamespace

import pytest


# --------------------------------------------------------------------------- execution


async def test_a_down_voice_box_is_not_an_error(monkeypatch, caplog):
    """execution: ERROR ClientConnectorError — a refused connect opens the breaker once."""
    import aiohttp

    from services.execution import tts

    monkeypatch.setattr(tts, "speech_server", lambda: "http://gpu-box.test:8082")
    tts.SPEECH_HEALTH.reset()
    key = aiohttp.client_reqrep.ConnectionKey("gpu-box.test", 8082, False, True, None, None, None)

    class _RefusingSession:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def post(self, *a, **kw):
            raise aiohttp.ClientConnectorError(key, OSError(errno.EHOSTUNREACH, "No route to host"))

    monkeypatch.setattr(aiohttp, "ClientSession", _RefusingSession)
    caplog.set_level("WARNING")
    try:
        # The first reply pays the connect failure and opens the breaker...
        assert await tts._speak_on_alpaca("Hello there.", "af_heart") is None
        assert tts.SPEECH_HEALTH.is_down()
        # ...and the next replies are refused without a call at all.
        assert await tts._speak_on_alpaca("Hello again.", "af_heart") is None
    finally:
        tts.SPEECH_HEALTH.reset()
    # The whole fault is the breaker's one diagnostic line; no ERROR per reply.
    loud = [r for r in caplog.records if r.levelno >= 30]
    assert len(loud) == 1
    assert "unreachable" in loud[0].getMessage()


# --------------------------------------------------------------------------- homehub


class _DroppedPhone:
    """A websocket whose network is lost at the first answer after signing in."""

    def __init__(self, fault: Exception) -> None:
        self.fault, self.sent, self.tries = fault, [], 0
        self.inbox = [{"type": "auth", "access_token": "t"}, {"id": 1, "type": "unsubscribe_events", "subscription": 9}]

    async def accept(self) -> None: ...

    async def receive_text(self) -> str:
        if self.inbox:
            return json.dumps(self.inbox.pop(0))
        while not self.tries:
            await asyncio.sleep(0)
        raise RuntimeError('WebSocket is not connected. Need to call "accept" first.')

    async def send_text(self, text: str) -> None:
        if len(self.sent) == 2:
            self.tries += 1
            raise self.fault
        self.sent.append(json.loads(text)["type"])


def _connect(phone: _DroppedPhone):
    from services.homehub.api import WSConnection

    auth = SimpleNamespace(authenticate=lambda _t: SimpleNamespace(restricted=False, may_view=lambda _e: True))
    return WSConnection(phone, SimpleNamespace(hub=SimpleNamespace()), auth)


@pytest.mark.parametrize("fault", [__import__("fastapi").WebSocketDisconnect(code=1006), RuntimeError('Cannot call "send" once closed.')])
def test_a_dropped_phone_is_not_an_error(fault, caplog):
    """homehub: ERROR — a phone that leaves mid-conversation ends the connection quietly."""
    phone = _DroppedPhone(fault)

    async def run() -> None:
        connection = _connect(phone)
        await connection.run()
        await asyncio.gather(*connection._tasks)
        await connection.send({"type": "event"})  # nothing is tried again

    asyncio.run(run())
    assert phone.sent == ["auth_required", "auth_ok"]
    assert phone.tries == 1
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_only_an_unexpected_runtime_error_is_told():
    """homehub: RuntimeError — a genuine bug still propagates; a closed socket does not."""
    phone = _DroppedPhone(RuntimeError("unused"))
    phone.inbox, phone.tries = phone.inbox[:1], 1

    with pytest.raises(RuntimeError):
        asyncio.run(_connect(phone).run())
