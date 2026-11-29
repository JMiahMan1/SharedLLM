"""Tests for the get_mission_logs endpoint — full event files, Redis fallback, output_log fallback."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app

client = TestClient(app)


def _aio_resp(status=200, json_data=None, text=""):
    m = MagicMock()
    m.status = status
    m.json = AsyncMock(return_value=json_data if json_data is not None else {"status": "SUCCESS"})
    m.text = AsyncMock(return_value=text)
    return m


def _make_session(
    mission_data=None,
    workspace_id=None,
    event_files=None,
    event_contents=None,
    redis_logs=None,
    output_log=None,
):
    """Build a mock aiohttp session for the gateway's HTTP calls."""
    if mission_data is None:
        mission_data = {"id": 42, "workspace_id": workspace_id or "ws-1"}
    if event_files is None:
        event_files = []
    if event_contents is None:
        event_contents = []
    if redis_logs is None:
        redis_logs = []
    if output_log is None:
        output_log = None

    _raw_call_count = [0]

    async def post_side_effect(url, **kwargs):
        if "resolve" in url or "validate-api-key" in url:
            return _aio_resp(200, {"user": "testuser", "user_id": 1, "is_admin": True})
        if "/api/raven/missions/" in url and url.endswith("/missions/42"):
            return _aio_resp(200, mission_data)
        if "/files/list" in url:
            return _aio_resp(200, {"entries": event_files})
        if "/files/raw" in url:
            idx = _raw_call_count[0]
            _raw_call_count[0] += 1
            return _aio_resp(200, text=event_contents[idx] if idx < len(event_contents) else "")
        return _aio_resp(200, {})

    async def get_side_effect(url, **kwargs):
        if "resolve" in url or "validate-api-key" in url:
            return _aio_resp(200, {"user": "testuser", "user_id": 1, "is_admin": True})
        if "/api/raven/missions/" in url and url.endswith("/missions/42"):
            return _aio_resp(200, mission_data)
        return _aio_resp(200, {})

    sess = AsyncMock()
    sess.post.side_effect = post_side_effect
    sess.get.side_effect = get_side_effect
    sess.__aenter__.return_value = sess
    sess.__aexit__.return_value = False
    return sess, {
        "mission_data": mission_data,
        "event_files": event_files,
        "event_contents": event_contents,
        "redis_logs": redis_logs,
        "output_log": output_log,
    }


@pytest.fixture
def auth_headers():
    return {"Authorization": "Bearer test-token"}


@pytest.fixture
def patched_session(monkeypatch):
    """Helper fixture factory isn't used directly; see individual tests."""
    return None


def test_get_mission_logs_returns_full_source_when_event_files_exist(auth_headers, monkeypatch):
    """When .raven/events/mission-{id}-*.jsonl exist, the gateway reads them and returns source='full'."""
    event_lines = [
        json.dumps({"type": "action", "data": "do stuff"}),
        json.dumps({"type": "tool_result", "data": {"output": "result"}}),
    ]
    event_files = [{"name": "mission-42-00000.jsonl", "size": 100}]
    sess, _ = _make_session(
        mission_data={"id": 42, "workspace_id": "ws-1"},
        event_files=event_files,
        event_contents=["\n".join(event_lines)],
    )
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)
    resp = client.get("/api/raven/missions/42/logs", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "full"
    assert len(data["logs"]) == 2
    assert data["logs"][0] == event_lines[0]
    assert data["logs"][1] == event_lines[1]


def test_get_mission_logs_falls_back_to_redis_when_no_event_files(auth_headers, monkeypatch):
    """Without event files the gateway falls back to Redis and returns source='live'."""
    redis_logs = [json.dumps({"type": "action", "data": "redis step"})]
    sess, _ = _make_session(
        mission_data={"id": 42, "workspace_id": "ws-1"},
        event_files=[],
        redis_logs=redis_logs,
    )
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)

    import redis.asyncio as redis
    fake_redis = MagicMock()
    fake_redis.lrange = AsyncMock(return_value=redis_logs)
    fake_redis.close = AsyncMock()

    fake_redis_conn = MagicMock()
    fake_redis_conn.lrange = AsyncMock(return_value=redis_logs)
    fake_redis_conn.close = AsyncMock()

    monkeypatch.setattr("redis.asyncio.from_url", lambda *a, **kw: fake_redis_conn)
    resp = client.get("/api/raven/missions/42/logs", headers=auth_headers)

    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "live"
    assert len(data["logs"]) == 1
    assert data["logs"][0] == redis_logs[0]


def test_get_mission_logs_falls_back_to_output_log_when_redis_is_empty(auth_headers, monkeypatch):
    """When Redis is empty and output_log is set, source='summary'."""
    output_log = json.dumps([{"type": "action", "data": "from db"}])
    sess, _ = _make_session(
        mission_data={"id": 42, "workspace_id": "ws-1", "output_log": output_log},
        event_files=[],
        redis_logs=[],
        output_log=output_log,
    )
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)

    import redis.asyncio as redis
    fake_redis = MagicMock()
    fake_redis.lrange = AsyncMock(return_value=[])
    fake_redis.close = AsyncMock()

    fake_redis_conn = MagicMock()
    fake_redis_conn.lrange = AsyncMock(return_value=[])
    fake_redis_conn.close = AsyncMock()

    monkeypatch.setattr("redis.asyncio.from_url", lambda *a, **kw: fake_redis_conn)
    resp = client.get("/api/raven/missions/42/logs", headers=auth_headers)

    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "summary"
    assert len(data["logs"]) == 1
    assert json.loads(data["logs"][0])["data"] == "from db"


def test_get_mission_logs_empty_when_no_data_sources(auth_headers, monkeypatch):
    """With no event files, no Redis entries, and no output_log: empty logs, source='summary'."""
    sess, _ = _make_session(
        mission_data={"id": 42, "workspace_id": "ws-1"},
        event_files=[],
        redis_logs=[],
        output_log=None,
    )
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)

    fake_redis_conn = MagicMock()
    fake_redis_conn.lrange = AsyncMock(return_value=[])
    fake_redis_conn.close = AsyncMock()

    monkeypatch.setattr("redis.asyncio.from_url", lambda *a, **kw: fake_redis_conn)
    resp = client.get("/api/raven/missions/42/logs", headers=auth_headers)

    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "summary"
    assert data["logs"] == []


def test_get_mission_logs_401_without_auth(auth_headers, monkeypatch):
    """Without credentials the endpoint returns 401."""
    async def _strict(api_key: str):
        return None

    monkeypatch.setattr(gateway_main, "_resolve_strict_identity", _strict)
    resp = client.get("/api/raven/missions/42/logs")
    assert resp.status_code == 401


def test_get_mission_logs_404_when_mission_not_found(auth_headers, monkeypatch):
    """When the identity service returns 404 for the mission, the endpoint returns 404."""
    sess, _ = _make_session(mission_data=None)

    async def post_side_effect(url, **kwargs):
        if "resolve" in url or "validate-api-key" in url:
            return _aio_resp(200, {"user": "testuser", "user_id": 1, "is_admin": True})
        if "/api/raven/missions/" in url:
            return _aio_resp(404, {})
        return _aio_resp(200, {})

    async def get_side_effect(url, **kwargs):
        if "resolve" in url or "validate-api-key" in url:
            return _aio_resp(200, {"user": "testuser", "user_id": 1, "is_admin": True})
        if "/api/raven/missions/" in url:
            return _aio_resp(404, {})
        return _aio_resp(200, {})

    sess = AsyncMock()
    sess.post.side_effect = post_side_effect
    sess.get.side_effect = get_side_effect
    sess.__aenter__.return_value = sess
    sess.__aexit__.return_value = False
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)

    resp = client.get("/api/raven/missions/42/logs", headers=auth_headers)
    assert resp.status_code == 404


def test_get_mission_logs_no_workspace_id_uses_redis_fallback(auth_headers, monkeypatch):
    """Without workspace_id the gateway skips the event-file path entirely."""
    redis_logs = [json.dumps({"type": "action", "data": "from redis"})]
    sess, _ = _make_session(
        mission_data={"id": 42, "workspace_id": None},
        event_files=[],
        redis_logs=redis_logs,
    )
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)

    fake_redis_conn = MagicMock()
    fake_redis_conn.lrange = AsyncMock(return_value=redis_logs)
    fake_redis_conn.close = AsyncMock()

    monkeypatch.setattr("redis.asyncio.from_url", lambda *a, **kw: fake_redis_conn)
    resp = client.get("/api/raven/missions/42/logs", headers=auth_headers)

    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "live"
    assert len(data["logs"]) == 1


def test_get_mission_logs_multiple_event_files_merged(auth_headers, monkeypatch):
    """Multiple mission-*.jsonl files are merged in name order."""
    file1 = json.dumps({"type": "action", "data": "first"})
    file2 = json.dumps({"type": "tool_result", "data": {"output": "second"}})
    event_files = [
        {"name": "mission-42-00000.jsonl", "size": 50},
        {"name": "mission-42-00001.jsonl", "size": 50},
    ]
    sess, _ = _make_session(
        mission_data={"id": 42, "workspace_id": "ws-1"},
        event_files=event_files,
        event_contents=[file1, file2],
    )
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)
    resp = client.get("/api/raven/missions/42/logs", headers=auth_headers)
    assert resp.status_code == 200
    data = resp.json()
    assert data["source"] == "full"
    assert len(data["logs"]) == 2
    assert data["logs"][0] == file1
    assert data["logs"][1] == file2
