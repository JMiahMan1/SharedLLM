"""A client that drops its connection ends quietly: no fault in the log, no answer to nobody."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import WebSocketDisconnect

from services.homehub.api import WSConnection


class Phone:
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


def connect(phone: Phone) -> WSConnection:
    auth = SimpleNamespace(authenticate=lambda _t: SimpleNamespace(restricted=False, may_view=lambda _e: True))
    return WSConnection(phone, SimpleNamespace(hub=SimpleNamespace()), auth)


@pytest.mark.parametrize("fault", [WebSocketDisconnect(code=1006), RuntimeError('Cannot call "send" once closed.')])
def test_a_lost_connection_is_not_a_fault(fault, caplog):
    phone = Phone(fault)

    async def run() -> None:
        connection = connect(phone)
        await connection.run()
        await asyncio.gather(*connection._tasks)
        await connection.send({"type": "event"})  # nothing is tried again

    asyncio.run(run())
    assert phone.sent == ["auth_required", "auth_ok"]
    assert phone.tries == 1
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_another_runtime_error_is_still_told():
    phone = Phone(RuntimeError("unused"))
    phone.inbox, phone.tries = phone.inbox[:1], 1

    with pytest.raises(RuntimeError):
        asyncio.run(connect(phone).run())
