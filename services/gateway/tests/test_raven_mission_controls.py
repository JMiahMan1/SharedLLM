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


def _mission(status: str) -> dict:
    return {
        "id": 42,
        "status": status,
        "user_id": 1,
        "mission_type": "user_task",
        "priority": 1,
        "proposed_mission": "Do the thing",
    }


class TestRefineMission:
    """Refining a mission that still has a worker would start a second one."""

    @pytest.mark.asyncio
    async def test_refine_mission_conflicts_while_executing(self, monkeypatch):
        mock_mission_resp = _aio_resp(200, _mission("executing"))

        mock_redis = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.delete = AsyncMock()
        mock_redis.close = AsyncMock()
        mock_redis_module = MagicMock()
        mock_redis_module.from_url = MagicMock(return_value=mock_redis)
        monkeypatch.setattr("redis.asyncio", mock_redis_module)

        with patch("aiohttp.ClientSession.get", new=AsyncMock(return_value=mock_mission_resp)), patch(
            "services.gateway.main._resolve_identity_from_request",
            new=AsyncMock(return_value={"user": "admin", "is_admin": True}),
        ):
            response = client.post("/api/raven/missions/42/refine", json={"prompt": "more please"})
            assert response.status_code == 409
            assert "still running" in response.json()["detail"].lower()


class TestDeleteMission:
    """Deleting a queued mission must not leave its job behind."""

    @pytest.mark.asyncio
    async def test_delete_of_a_queued_mission_cancels_its_job(self, monkeypatch):
        mock_mission_resp = _aio_resp(200, _mission("queued"))

        mock_redis = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.delete = AsyncMock()
        mock_redis.close = AsyncMock()
        mock_redis_module = MagicMock()
        mock_redis_module.from_url = MagicMock(return_value=mock_redis)
        monkeypatch.setattr("redis.asyncio", mock_redis_module)

        fake_queue = MagicMock()
        fake_queue.drop_jobs_for_mission = AsyncMock(return_value=1)

        with patch("aiohttp.ClientSession.get", new=AsyncMock(return_value=mock_mission_resp)), patch(
            "aiohttp.ClientSession.delete",
            new=AsyncMock(return_value=_aio_resp(200, {"id": 42, "status": "deleted"})),
        ), patch("services.gateway.main._resolve_identity_from_request", new=AsyncMock(return_value={"user": "admin", "is_admin": True})), patch(
            "services.gateway.main.job_queue",
            new=fake_queue,
        ):
            response = client.delete("/api/raven/missions/42")
            assert response.status_code == 200
            fake_queue.drop_jobs_for_mission.assert_awaited_once_with(42)


class TestMissionPauseResumeControls:
    """The stored status follows the pause/resume signal, so Resume can appear."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(("route", "status"), [("pause", "paused"), ("resume", "executing")])
    async def test_pause_and_resume_update_identity_status(self, monkeypatch, route, status):
        mock_redis = AsyncMock()
        mock_redis.set = AsyncMock()
        mock_redis.delete = AsyncMock()
        mock_redis.close = AsyncMock()
        mock_redis_module = MagicMock()
        mock_redis_module.from_url = MagicMock(return_value=mock_redis)
        monkeypatch.setattr("redis.asyncio", mock_redis_module)

        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=_aio_resp(200, _mission("executing")))
        mock_client.patch = AsyncMock(return_value=_aio_resp(200, {"status": "SUCCESS"}))
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_client)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch("services.gateway.main.borrow_http_client", return_value=mock_ctx), patch(
            "services.gateway.main._resolve_identity_from_request",
            new=AsyncMock(return_value={"user": "admin", "is_admin": True}),
        ):
            response = client.post(f"/api/raven/missions/42/{route}")

        assert response.status_code == 200
        mock_client.patch.assert_awaited_once()
        assert mock_client.patch.await_args.kwargs["json"] == {"status": status}
