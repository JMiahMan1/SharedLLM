"""Kiosk satellite routes: authenticated device proxy and WebSocket relay."""
import asyncio
import json
from contextlib import asynccontextmanager

import pytest
import websockets
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from services.gateway import kiosk_routes
from services.gateway import main as gateway_main


@pytest.fixture
def hub(monkeypatch):
    """Fake the hub's HTTP client and drop the auth requirement."""
    seen = []
    answers = {}

    async def get(url, headers=None, **kw):
        seen.append(("GET", url, dict(headers or {})))
        path = url.split("/hub/")[-1] if "/hub/" in url else url
        status, body = answers.get(path, (200, {"ok": True}))

        class _Resp:
            def __init__(self, status, body):
                self.status = status
                self._body = body

            async def json(self, content_type=None):
                return self._body

        return _Resp(status, body)

    class _Client:
        async def get(self, url, headers=None, **kw):
            return await get(url, headers=headers, **kw)

    @asynccontextmanager
    async def http():
        yield _Client()

    monkeypatch.setattr(gateway_main, "shared_http_client", http)

    async def _no_auth(request):
        return None

    monkeypatch.setattr(gateway_main, "_require_authenticated", _no_auth)
    import services.common.hub_login as _hl
    monkeypatch.setattr(_hl, "homehub_url", lambda: "http://hub.local")
    monkeypatch.setattr(kiosk_routes, "homehub_url", lambda: "http://hub.local")
    return seen, answers


class _Upstream:
    def __init__(self, replies=None, close_code=None):
        self.sent = []
        self._replies = list(replies or [])
        self._close = close_code
        self.closed = False
        self.url = None

    async def send(self, data):
        self.sent.append(data)

    async def recv(self):
        if self._replies:
            return self._replies.pop(0)
        await asyncio.sleep(0.05)
        if self._close is not None:
            raise websockets.ConnectionClosed(
                websockets.frames.Close(self._close, ""), None
            )
        await asyncio.Event().wait()

    async def close(self):
        self.closed = True


def _patch_ws(monkeypatch, upstream=None, identity_status=200, homehub="http://hub.local",
              connect_exc=None):
    @asynccontextmanager
    async def http():
        class _Resp:
            def __init__(self):
                self.status = identity_status
                self._body = ({"user": "testuser", "is_admin": True}
                              if identity_status == 200 else None)

            async def json(self, content_type=None):
                return self._body

        class _Client:
            async def get(self, url, headers=None, **kw):
                return _Resp()

        yield _Client()

    if connect_exc is not None:
        def connect(url, **kw):
            raise connect_exc
    else:
        if upstream is None:
            upstream = _Upstream()

        @asynccontextmanager
        async def connect(url, **kw):
            if hasattr(upstream, "url"):
                upstream.url = url
            yield upstream

    monkeypatch.setattr(gateway_main, "borrow_http_client", http)
    monkeypatch.setattr(websockets, "connect", connect)
    monkeypatch.setattr(kiosk_routes, "homehub_url", lambda: homehub)
    import services.common.hub_login as hl
    monkeypatch.setattr(hl, "homehub_url", lambda: homehub)
    monkeypatch.setattr(gateway_main, "IDENTITY_SVC", "http://identity.test")
    return upstream


# ---------- devices ----------

def test_devices_forwards_to_hub(client, hub):
    seen, _ = hub
    resp = client.get("/api/homehub/kiosk/devices")
    assert resp.status_code == 200
    assert seen == [("GET", "http://hub.local/hub/kiosk/devices", {"X-Internal-Secret": "test-secret"})]


def test_devices_empty_homehub(monkeypatch, client):
    import services.common.hub_login as hl

    async def _no_auth(request):
        return None

    monkeypatch.setattr(gateway_main, "_require_authenticated", _no_auth)
    monkeypatch.setattr(hl, "homehub_url", lambda: "")
    monkeypatch.setattr(kiosk_routes, "homehub_url", lambda: "")
    resp = client.get("/api/homehub/kiosk/devices")
    assert resp.status_code == 503


# ---------- WebSocket ----------

def test_ws_missing_token(monkeypatch):
    _patch_ws(monkeypatch)
    client = TestClient(gateway_main.app)
    with client.websocket_connect("/api/homehub/kiosk/ws") as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_text()
    assert closed.value.code == 1008


def test_ws_invalid_token(monkeypatch):
    _patch_ws(monkeypatch, identity_status=401)
    client = TestClient(gateway_main.app)
    with client.websocket_connect("/api/homehub/kiosk/ws?token=bad") as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_text()
    assert closed.value.code == 1008


def test_ws_unreachable_identity(monkeypatch):
    @asynccontextmanager
    async def http():
        raise RuntimeError("down")
        yield

    class _CM:
        async def __aenter__(self):
            raise RuntimeError("down")

        async def __aexit__(self, *a):
            return False

    def http_factory():
        return _CM()

    monkeypatch.setattr(gateway_main, "borrow_http_client", http_factory)
    import services.common.hub_login as hl
    monkeypatch.setattr(hl, "homehub_url", lambda: "http://hub.local")
    monkeypatch.setattr(kiosk_routes, "homehub_url", lambda: "http://hub.local")
    monkeypatch.setattr(gateway_main, "IDENTITY_SVC", "http://identity.test")
    import websockets as _ws

    @asynccontextmanager
    async def connect(url, **kw):
        yield _Upstream()

    monkeypatch.setattr(_ws, "connect", connect)

    client = TestClient(gateway_main.app)
    with client.websocket_connect("/api/homehub/kiosk/ws?token=good") as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_text()
    assert closed.value.code == 1011


def test_ws_empty_homehub(monkeypatch):
    _patch_ws(monkeypatch, homehub="")
    client = TestClient(gateway_main.app)
    with client.websocket_connect("/api/homehub/kiosk/ws?token=good-token") as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_text()
    assert closed.value.code == 1011


def test_ws_relays_text_and_binary(monkeypatch):
    upstream = _Upstream(replies=[json.dumps({"type": "connected"})])
    upstream._replies.append(b"\x01\x02\x03")
    _patch_ws(monkeypatch, upstream=upstream)
    client = TestClient(gateway_main.app)
    with client.websocket_connect("/api/homehub/kiosk/ws?token=good-token") as ws:
        assert json.loads(ws.receive_text()) == {"type": "connected"}
        assert ws.receive_bytes() == b"\x01\x02\x03"
        ws.send_text(json.dumps({"type": "ping"}))
        ws.send_bytes(b"\x04\x05")
        for _ in range(50):
            if len(upstream.sent) == 2:
                break
            import time
            time.sleep(0.02)
    assert upstream.sent[0] == json.dumps({"type": "ping"})
    assert upstream.sent[1] == b"\x04\x05"
    assert "/hub/kiosk/ws" in getattr(upstream, "url", "")


def test_ws_header_token(monkeypatch):
    upstream = _Upstream(replies=[])
    _patch_ws(monkeypatch, upstream=upstream)
    client = TestClient(gateway_main.app)
    with client.websocket_connect("/api/homehub/kiosk/ws", headers={"Authorization": "Bearer good-token"}) as ws:
        ws.close()


def test_ws_upstream_connect_failed(monkeypatch):
    _patch_ws(monkeypatch, connect_exc=OSError("no route"))
    client = TestClient(gateway_main.app)
    with client.websocket_connect("/api/homehub/kiosk/ws?token=good") as ws, pytest.raises(WebSocketDisconnect) as closed:
        ws.receive_text()
    assert closed.value.code == 1011
