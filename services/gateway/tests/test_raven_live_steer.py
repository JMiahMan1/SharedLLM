import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from services.gateway.main import app

client = TestClient(app)


def _aio_resp(status=200, json_data=None, text=""):
    m = MagicMock()
    m.status = status
    m.json = AsyncMock(return_value=json_data if json_data is not None else {"status": "SUCCESS"})
    m.text = AsyncMock(return_value=text)
    return m


class TestSteerMission:
    def test_steer_unauthorized(self):
        response = client.post("/api/raven/missions/42/steer", json={"message": "hi"})
        assert response.status_code in [401, 403, 503]

    @pytest.mark.asyncio
    async def test_steer_success_running(self, monkeypatch):
        mock_mission_resp = _aio_resp(200, {"id": 42, "status": "executing", "user_id": 1})

        mock_redis = AsyncMock()
        mock_redis.rpush = AsyncMock()
        mock_redis.expire = AsyncMock()
        mock_redis.publish = AsyncMock()
        mock_redis.ltrim = AsyncMock()
        mock_redis.close = AsyncMock()

        mock_redis_module = MagicMock()
        mock_redis_module.from_url = MagicMock(return_value=mock_redis)

        monkeypatch.setattr("redis.asyncio", mock_redis_module)

        with patch("aiohttp.ClientSession.get", new=AsyncMock(return_value=mock_mission_resp)), patch(
            "aiohttp.ClientSession.patch", new=AsyncMock(return_value=_aio_resp(200, {"status": "SUCCESS"}))
        ), patch("services.gateway.main._mission_creds_from_request", new=AsyncMock(return_value={"user": "admin", "id": 1, "is_admin": True})):
            response = client.post("/api/raven/missions/42/steer", json={"message": "do X"})
            assert response.status_code == 200
            data = response.json()
            assert data["status"] == "SUCCESS"
            assert mock_redis.rpush.await_count >= 1

    @pytest.mark.asyncio
    async def test_steer_success_paused(self, monkeypatch):
        mock_mission_resp = _aio_resp(200, {"id": 42, "status": "paused", "user_id": 1})

        mock_redis = AsyncMock()
        mock_redis.rpush = AsyncMock()
        mock_redis.expire = AsyncMock()
        mock_redis.publish = AsyncMock()
        mock_redis.ltrim = AsyncMock()
        mock_redis.close = AsyncMock()

        mock_redis_module = MagicMock()
        mock_redis_module.from_url = MagicMock(return_value=mock_redis)

        monkeypatch.setattr("redis.asyncio", mock_redis_module)

        with patch("aiohttp.ClientSession.get", new=AsyncMock(return_value=mock_mission_resp)), patch(
            "services.gateway.main._mission_creds_from_request", new=AsyncMock(return_value={"user": "admin", "id": 1, "is_admin": True})
        ):
            response = client.post("/api/raven/missions/42/steer", json={"message": "do X"})
            assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_steer_non_owner_forbidden(self, monkeypatch):
        mock_mission_resp = _aio_resp(200, {"id": 42, "status": "executing", "user_id": 999})

        with patch("aiohttp.ClientSession.get", new=AsyncMock(return_value=mock_mission_resp)), patch(
            "services.gateway.main._mission_creds_from_request", new=AsyncMock(return_value={"user": "bob", "id": 1, "is_admin": False})
        ):
            response = client.post("/api/raven/missions/42/steer", json={"message": "do X"})
            assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_steer_empty_message_400(self, monkeypatch):
        with patch("services.gateway.main._mission_creds_from_request", new=AsyncMock(return_value={"user": "admin", "id": 1, "is_admin": True})):
            response = client.post("/api/raven/missions/42/steer", json={"message": "   "})
            assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_steer_finished_409(self, monkeypatch):
        for status in ["completed", "failed", "cancelled", "killed"]:
            mock_mission_resp = _aio_resp(200, {"id": 42, "status": status, "user_id": 1})
            with patch("aiohttp.ClientSession.get", new=AsyncMock(return_value=mock_mission_resp)), patch(
                "services.gateway.main._mission_creds_from_request", new=AsyncMock(return_value={"user": "admin", "id": 1, "is_admin": True})
            ):
                response = client.post("/api/raven/missions/42/steer", json={"message": "do X"})
                assert response.status_code == 409, status


class TestAgentLoopSteerDrain:
    @pytest.mark.asyncio
    async def test_drain_returns_entries(self, monkeypatch):
        import services.gateway.agent_loop as al

        entries = [{"user": "alice", "message": "focus tests", "ts": "t"}]
        mock_redis = AsyncMock()
        mock_redis.lpop = AsyncMock(side_effect=[json.dumps(entries[0]), None])
        mock_redis.close = AsyncMock()

        mock_redis_module = MagicMock()
        mock_redis_module.from_url = MagicMock(return_value=mock_redis)

        monkeypatch.setattr("services.gateway.agent_loop.redis", mock_redis_module)
        al._stream_redis = None

        drained = await al._drain_mission_steer(42)
        assert drained == entries

    def test_format_guidance(self):
        import services.gateway.agent_loop as al

        out = al._format_user_guidance([{"user": "alice", "message": "focus tests"}])
        assert 'Guidance from alice: focus tests' in out
        assert 'HIGH PRIORITY' in out

    @pytest.mark.asyncio
    async def test_paused_resumed_delivery(self, monkeypatch):
        import services.gateway.agent_loop as al

        entry = {"user": "alice", "message": "queued while paused", "ts": "t"}
        mock_redis = AsyncMock()
        mock_redis.lpop = AsyncMock(side_effect=[json.dumps(entry), None])
        mock_redis.close = AsyncMock()

        mock_redis_module = MagicMock()
        mock_redis_module.from_url = MagicMock(return_value=mock_redis)

        monkeypatch.setattr("services.gateway.agent_loop.redis", mock_redis_module)
        al._stream_redis = None

        drained = await al._drain_mission_steer(42)
        assert len(drained) == 1
        assert drained[0]["message"] == "queued while paused"
        formatted = al._format_user_guidance(drained)
        assert 'Guidance from alice: queued while paused' in formatted
