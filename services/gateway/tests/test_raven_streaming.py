from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from services.gateway.main import app

client = TestClient(app)


def _aio_resp(status=200, json_data=None, text=""):
    """aiohttp-compatible mock response (code does `await resp.json()`/`resp.status`)."""
    m = MagicMock()
    m.status = status
    m.json = AsyncMock(return_value=json_data if json_data is not None else {"status": "SUCCESS"})
    m.text = AsyncMock(return_value=text)
    return m

def test_raven_mission_stream_rejects_non_websocket():
    response = client.get("/api/raven/missions/123/stream")
    assert response.status_code in [400, 426, 404]

@pytest.mark.asyncio
async def test_raven_mission_stream_websocket(monkeypatch):
    """
    Test the websocket endpoint by mocking redis and identity service.
    """
    import json

    class MockPubSub:
        async def subscribe(self, channel):
            self.channel = channel

        async def listen(self):
            yield {"type": "message", "data": json.dumps({"type": "reasoning", "data": "Thinking..."})}
            yield {"type": "message", "data": json.dumps({"type": "action", "data": "Testing tool"})}

        async def unsubscribe(self, channel):
            pass

    class MockRedis:
        def pubsub(self):
            return MockPubSub()

        async def lrange(self, key, start, end):
            return []

        async def close(self):
            pass

    class MockRedisModule:
        @staticmethod
        def from_url(url, **kwargs):
            return MockRedis()

    import redis.asyncio as redis
    monkeypatch.setattr(redis, "from_url", MockRedisModule.from_url)


    class _MockResp:
        def __init__(self, status, json_data):
            self.status = status
            self._json = json_data
        async def json(self):
            return self._json

    def _side_effect(url, **kwargs):
        if "/api/users/me" in url:
            return _MockResp(200, {"id": 999, "is_admin": False, "username": "test"})
        if "/api/raven/missions/" in url:
            return _MockResp(200, {"id": 999, "status": "executing", "output_log": "[]"})
        return _MockResp(200, {})

    from services.gateway import main as gateway_main

    mock_client = MagicMock()
    mock_client.get = AsyncMock(side_effect=_side_effect)

    with patch.object(gateway_main, "get_http_client", return_value=mock_client), \
            client.websocket_connect("/api/raven/missions/999/stream?token=test-token") as websocket:
        data1 = websocket.receive_text()
        assert "Thinking..." in data1
        data2 = websocket.receive_text()
        assert "Testing tool" in data2


def test_raven_mission_stream_rejects_missing_token():
    """A stream connection without a token must be closed, not silently accepted."""
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect), client.websocket_connect("/api/raven/missions/999/stream"):
        pass


def _make_stream_mocks(mission_user_id=None, caller_is_admin=False, caller_id=1):
    """Build mock responses for the two identity calls in raven_mission_stream.

    Call 1: GET /api/users/me  (validates the token)
    Call 2: GET /api/raven/missions/{id}  (fetches mission data)
    """
    import json

    def _url_matches(url, suffix):
        return isinstance(url, str) and suffix in url

    async def get_side_effect(url, **kwargs):
        if _url_matches(url, "/api/users/me"):
            return _aio_resp(200, {"id": caller_id, "is_admin": caller_is_admin, "username": "caller"})
        if _url_matches(url, "/api/raven/missions/"):
            data = {"id": 42, "status": "executing"}
            if mission_user_id is not None:
                data["user_id"] = mission_user_id
            return _aio_resp(200, data)
        return _aio_resp(200, {})

    class MockPubSub:
        async def subscribe(self, channel):
            self.channel = channel

        async def listen(self):
            yield {"type": "message", "data": json.dumps({"type": "reasoning", "data": "hi"})}

        async def unsubscribe(self, channel):
            pass

    class MockRedis:
        def pubsub(self):
            return MockPubSub()

        async def lrange(self, key, start, end):
            return []

        async def close(self):
            pass

    class MockRedisModule:
        @staticmethod
        def from_url(url, **kwargs):
            return MockRedis()

    return get_side_effect, MockRedisModule


def _mock_http_client(side_effect):
    """Build an aiohttp-like client whose ``.get()`` calls *side_effect*."""
    client = MagicMock()
    client.get = AsyncMock(side_effect=side_effect)
    return client


@pytest.mark.asyncio
async def test_raven_mission_stream_owner_gets_history(monkeypatch):
    """The mission's owner may watch its live stream and receive history."""
    from services.gateway import main as gateway_main

    get_side_effect, MockRedisModule = _make_stream_mocks(mission_user_id=1, caller_id=1, caller_is_admin=False)
    import redis.asyncio as redis
    monkeypatch.setattr(redis, "from_url", MockRedisModule.from_url)
    monkeypatch.setattr(gateway_main, "INTERNAL_SECRET", "test-secret")
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: _mock_http_client(get_side_effect))

    with client.websocket_connect("/api/raven/missions/42/stream?token=good-token") as websocket:
        data = websocket.receive_text()
        assert "hi" in data


@pytest.mark.asyncio
async def test_raven_mission_stream_non_owner_is_closed(monkeypatch):
    """A non-admin user who does not own the mission is closed with 1008 and hears nothing."""
    from starlette.websockets import WebSocketDisconnect

    from services.gateway import main as gateway_main

    get_side_effect, MockRedisModule = _make_stream_mocks(mission_user_id=99, caller_id=1, caller_is_admin=False)
    import redis.asyncio as redis
    monkeypatch.setattr(redis, "from_url", MockRedisModule.from_url)
    monkeypatch.setattr(gateway_main, "INTERNAL_SECRET", "test-secret")
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: _mock_http_client(get_side_effect))

    with client.websocket_connect("/api/raven/missions/42/stream?token=good-token") as websocket:
        msg = websocket.receive_text()
        assert "isn't yours" in msg
    with pytest.raises(WebSocketDisconnect) as exc, client.websocket_connect("/api/raven/missions/42/stream?token=good-token") as websocket:
        websocket.receive_text()
        websocket.receive_text()
    assert exc.value.code == 1008


@pytest.mark.asyncio
async def test_raven_mission_stream_admin_gets_history(monkeypatch):
    """An admin may watch any mission's live stream regardless of ownership."""
    from services.gateway import main as gateway_main

    get_side_effect, MockRedisModule = _make_stream_mocks(mission_user_id=99, caller_id=1, caller_is_admin=True)
    import redis.asyncio as redis
    monkeypatch.setattr(redis, "from_url", MockRedisModule.from_url)
    monkeypatch.setattr(gateway_main, "INTERNAL_SECRET", "test-secret")
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: _mock_http_client(get_side_effect))

    with client.websocket_connect("/api/raven/missions/42/stream?token=good-token") as websocket:
        data = websocket.receive_text()
        assert "hi" in data
