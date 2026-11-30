"""What /health is allowed to measure.

Production showed `rag: unreachable after 1 attempts` with no message at all --
aiohttp's own timeout -- while RAG was answering in two milliseconds. The RAG
probe shared the pooled client that the worker's bulk traffic goes through, so
it was measuring the queue in front of RAG rather than RAG. The probe now opens
its own connection, and this pins that: the shared client is poisoned, so any
return to it fails the test.
"""

import pytest
from fastapi.testclient import TestClient

import services.execution.main as main

HEADERS = {"X-Internal-Secret": "test-secret"}


class _Response:
    status = 200

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Session:
    """Stands in for aiohttp.ClientSession: enough to answer a health probe."""

    def __init__(self, *args, **kwargs):
        self.answered: list[str] = []

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url: str, **kwargs) -> _Response:
        self.answered.append(url)
        return _Response()


@pytest.fixture(name="client")
def client_fixture(monkeypatch):
    def _poisoned():
        raise AssertionError("the health probe must not use the shared pooled client")

    monkeypatch.setattr(main, "get_client", _poisoned)
    monkeypatch.setattr(
        main,
        "_check_service_health",
        lambda url, name: _answered(name),
    )
    monkeypatch.setattr(main, "_ping_redis", lambda: _answered("redis"))
    monkeypatch.setattr(main.aiohttp, "ClientSession", _Session)
    return TestClient(main.app)


async def _answered(name: str) -> dict:
    return {"healthy": True, "status": "ok"}


def test_the_rag_probe_does_not_wait_on_the_shared_pool(client: TestClient):
    resp = client.get("/health", headers=HEADERS)
    body = resp.json()
    assert body["checks"]["rag"] == "ok", body
    assert resp.status_code == 200, body


def test_every_dependency_still_gets_asked(client: TestClient, monkeypatch):
    # Health reports the local STT setting: pin it so the expected check does
    # not depend on the runner's environment.
    monkeypatch.setattr("services.config.STT_MODEL", "test-stt-model")
    body = client.get("/health", headers=HEADERS).json()
    assert body["checks"] == {
        "redis": "ok",
        "identity": "ok",
        "rag": "ok",
        "storage": "ok",
        "home_assistant": "ok",
        "stt_model": "ok",
    }


def test_a_down_home_assistant_is_reported_but_never_fails_execution(client: TestClient):
    """Execution keeps serving direct routes while HA is down; a 503 here would
    make the gateway mark execution itself unreachable."""
    from services.execution import ha_health

    ha_health.record_unreachable("http://ha.local:8123", "connection refused")
    ha_health.record_unreachable("http://ha.local:8123", "connection refused")
    resp = client.get("/health", headers=HEADERS)
    body = resp.json()
    assert resp.status_code == 200, body
    assert body["status"] == "healthy"
    assert body["checks"]["home_assistant"] == "down"
    assert body["checks"]["home_assistant_hosts"]["http://ha.local"]["last_error"] == "connection refused"


class _DownSession(_Session):
    """Identity away (an update swapping it): its probe times out; the rest answer."""

    async def get(self, url: str, **kwargs):
        if "identity" in url or ":8001" in url:
            raise TimeoutError()
        return await super().get(url, **kwargs)


def test_identity_away_degrades_execution_but_never_fails_its_health(client: TestClient, monkeypatch):
    """2026-11-22: identity was away for three minutes and execution's /health,
    retrying identity through the shared pool, stopped answering in time; the
    gateway then treated execution as down although it was serving."""
    monkeypatch.setattr(main.aiohttp, "ClientSession", _DownSession)
    resp = client.get("/health", headers=HEADERS)
    body = resp.json()
    assert resp.status_code == 200, body
    assert body["status"] == "degraded"
    assert body["checks"]["identity"] != "ok"
