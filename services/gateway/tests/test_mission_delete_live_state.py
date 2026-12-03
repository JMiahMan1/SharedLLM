"""A deleted mission leaves no live state behind for a reused id.

SQLite reuses mission ids (INTEGER PRIMARY KEY without AUTOINCREMENT), so a new
mission can inherit the id of a deleted one.  The delete path and the create /
start paths must drop every per-mission Redis key so the new mission never
shows the old mission's logs, section progress or control flags.
"""

from unittest.mock import AsyncMock

import pytest
from fastapi.testclient import TestClient

import services.gateway.background_worker as bw
from services.gateway import main as gateway_main
from services.gateway.cache import invalidate_identity
from services.gateway.main import app
from services.gateway.mission_live_state import clear_mission_live_state

client = TestClient(app)
AUTH = {"Authorization": "Bearer test-token"}
MISSION_ID = 42


def _mission_keys(mission_id=MISSION_ID):
    return [
        f"raven:mission:owner:{mission_id}",
        f"raven:mission:kill:{mission_id}",
        f"raven:mission:pause:{mission_id}",
        f"raven:mission:steer:{mission_id}",
        f"raven:mission:history:{mission_id}",
        f"raven:mission:loopstate:{mission_id}",
        f"raven:mission:sections:{mission_id}",
        f"raven:mission:preempted_s:{mission_id}",
        f"raven:checkpoint:{mission_id}",
    ]


class FakeRedis:
    """Just enough of redis.asyncio for the delete, create and logs routes."""

    def __init__(self):
        self.strings: dict[str, str] = {}
        self.lists: dict[str, list] = {}
        self.published: list[tuple[str, str]] = []

    async def get(self, key):
        return self.strings.get(key)

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.strings:
            return None
        self.strings[key] = str(value)
        return True

    async def delete(self, *keys):
        removed = 0
        for key in keys:
            if self.strings.pop(key, None) is not None:
                removed += 1
            if self.lists.pop(key, None) is not None:
                removed += 1
        return removed

    async def lrange(self, key, start, end):
        items = self.lists.get(key, [])
        return list(items[start:] if end == -1 else items[start:end + 1])

    async def rpush(self, key, *values):
        self.lists.setdefault(key, []).extend(values)
        return len(self.lists[key])

    async def publish(self, channel, message):
        self.published.append((channel, message))
        return 1

    async def close(self):
        return None


class FakeResponse:
    def __init__(self, status=200, data=None, text=""):
        self.status = status
        self._data = data if data is not None else {"status": "SUCCESS"}
        self._text = text

    async def json(self):
        return self._data

    async def text(self):
        return self._text


class FakeHttp:
    """Fake Identity service that holds one mission record."""

    def __init__(self, mission=None):
        self.mission = dict(mission) if mission else None
        self.deleted = False

    async def get(self, url, headers=None, **kwargs):
        if "validate-api-key" in url or "/api/users/me" in url or "resolve" in url:
            return FakeResponse(200, {"user": "tester", "id": 1, "user_id": 1, "is_admin": False})
        if "/api/raven/missions/" in url:
            if self.mission is None or self.deleted:
                return FakeResponse(404, {"detail": "Mission not found"})
            return FakeResponse(200, dict(self.mission))
        return FakeResponse(200, {})

    async def post(self, url, json=None, headers=None, **kwargs):
        if "/api/resolve" in url:
            return FakeResponse(200, {"user": "tester", "id": 1, "user_id": 1, "is_admin": False})
        if url.rstrip("/").endswith("/api/raven/missions"):
            self.mission = {"id": MISSION_ID, "status": "queued", "user_id": 1}
            self.deleted = False
            return FakeResponse(200, dict(self.mission))
        return FakeResponse(200, {})

    async def patch(self, url, json=None, headers=None, **kwargs):
        if self.mission is not None:
            self.mission.update(json or {})
        return FakeResponse(200, dict(self.mission or {}))

    async def delete(self, url, headers=None, **kwargs):
        self.deleted = True
        return FakeResponse(200, {"status": "SUCCESS"})


class FakeQueue:
    def __init__(self):
        self.enqueued: list[tuple[str, dict]] = []

    async def enqueue_job(self, kind, payload):
        self.enqueued.append((kind, payload))
        return "job-1"


@pytest.fixture
def world(monkeypatch):
    fake_redis = FakeRedis()
    monkeypatch.setattr("redis.asyncio.from_url", lambda *a, **k: fake_redis)
    yield fake_redis
    # The identity resolver is process-cached; leave no tester identity for the
    # next test file to pick up under the shared test token.
    invalidate_identity()


def _wire(monkeypatch, fake_redis, mission=None):
    http = FakeHttp(mission)
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: http)
    monkeypatch.setattr(gateway_main, "get_llm_settings", AsyncMock(return_value={"coding_model": "test-model"}))
    monkeypatch.setattr(gateway_main, "_build_raven_system_prompt", AsyncMock(return_value="system"))
    queue = FakeQueue()
    monkeypatch.setattr(gateway_main, "job_queue", queue)
    return http, queue


def _seed_old_state(fake_redis, event='{"type": "action", "data": "old mission"}', mission_id=MISSION_ID):
    fake_redis.strings[f"raven:mission:owner:{mission_id}"] = "old-job"
    fake_redis.strings[f"raven:mission:kill:{mission_id}"] = "KILL"
    fake_redis.strings[f"raven:mission:pause:{mission_id}"] = "PAUSED"
    fake_redis.strings[f"raven:mission:steer:{mission_id}"] = "keep going"
    fake_redis.strings[f"raven:mission:loopstate:{mission_id}"] = "{}"
    fake_redis.strings[f"raven:mission:sections:{mission_id}"] = '{"total": 3, "answered": 3}'
    fake_redis.strings[f"raven:mission:preempted_s:{mission_id}"] = "42.5"
    fake_redis.strings[f"raven:checkpoint:{mission_id}"] = '{"iteration": 9}'
    fake_redis.lists[f"raven:mission:history:{mission_id}"] = [event]


def test_delete_of_a_finished_mission_clears_every_per_mission_key(world, monkeypatch):
    _seed_old_state(world)
    _wire(monkeypatch, world, {"id": MISSION_ID, "status": "completed", "user_id": 1})

    resp = client.delete(f"/api/raven/missions/{MISSION_ID}", headers=AUTH)

    assert resp.status_code == 200
    assert all(key not in world.strings and key not in world.lists for key in _mission_keys())


def test_delete_of_a_running_mission_keeps_its_live_state(world, monkeypatch):
    _seed_old_state(world)
    _wire(monkeypatch, world, {"id": MISSION_ID, "status": "executing", "user_id": 1})

    resp = client.delete(f"/api/raven/missions/{MISSION_ID}", headers=AUTH)

    assert resp.status_code == 200
    # The kill signal a running mission reads must survive the delete.
    assert world.strings[f"raven:mission:kill:{MISSION_ID}"] == "KILL"
    assert world.lists[f"raven:mission:history:{MISSION_ID}"]


def test_delete_then_create_with_the_same_id_returns_no_old_logs(world, monkeypatch):
    _seed_old_state(world)
    _wire(monkeypatch, world, {"id": MISSION_ID, "status": "completed", "user_id": 1})

    assert client.delete(f"/api/raven/missions/{MISSION_ID}", headers=AUTH).status_code == 200
    assert client.post("/api/raven/missions", json={"query": "A fresh mission"}, headers=AUTH).status_code == 200

    logs = client.get(f"/api/raven/missions/{MISSION_ID}/logs", headers=AUTH)
    assert logs.status_code == 200
    assert logs.json()["logs"] == []


def test_create_resets_leftover_live_state_for_a_reused_id(world, monkeypatch):
    _seed_old_state(world)
    _wire(monkeypatch, world, {"id": MISSION_ID, "status": "completed", "user_id": 1})

    resp = client.post("/api/raven/missions", json={"query": "A fresh mission"}, headers=AUTH)

    assert resp.status_code == 200
    assert all(key not in world.strings and key not in world.lists for key in _mission_keys())
    mission = client.get(f"/api/raven/missions/{MISSION_ID}", headers=AUTH)
    assert mission.json().get("sections_answered", 0) == 0
    assert mission.json().get("sections_total", 0) == 0


@pytest.mark.asyncio
async def test_clearing_state_can_preserve_the_live_control_keys(world):
    _seed_old_state(world)

    removed = await clear_mission_live_state(
        MISSION_ID, preserve=("owner", "pause", "steer")
    )

    assert removed == 6
    assert world.strings[f"raven:mission:owner:{MISSION_ID}"] == "old-job"
    assert world.strings[f"raven:mission:pause:{MISSION_ID}"] == "PAUSED"
    assert world.strings[f"raven:mission:steer:{MISSION_ID}"] == "keep going"
    for key in (
        f"raven:mission:kill:{MISSION_ID}",
        f"raven:mission:history:{MISSION_ID}",
        f"raven:mission:loopstate:{MISSION_ID}",
        f"raven:mission:sections:{MISSION_ID}",
        f"raven:mission:preempted_s:{MISSION_ID}",
        f"raven:checkpoint:{MISSION_ID}",
    ):
        assert key not in world.strings and key not in world.lists


@pytest.mark.asyncio
async def test_a_fresh_start_resets_stale_state_but_a_resume_keeps_it(world):
    _seed_old_state(world)

    await bw.reset_stale_mission_state(MISSION_ID, "executing")
    assert world.lists[f"raven:mission:history:{MISSION_ID}"]

    await bw.reset_stale_mission_state(MISSION_ID, "queued")
    assert f"raven:mission:history:{MISSION_ID}" not in world.lists
    assert world.strings[f"raven:mission:owner:{MISSION_ID}"] == "old-job"
    assert world.strings[f"raven:mission:pause:{MISSION_ID}"] == "PAUSED"
    assert world.strings[f"raven:mission:steer:{MISSION_ID}"] == "keep going"
