"""Workspace Nextcloud/notes transfer proxies."""

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main

WORKSPACE_CALLER = {"user": "alice", "is_admin": False}


class MockResponse:
    def __init__(self, status=200, json_data=None):
        self.status = status
        self._json_data = json_data if json_data is not None else {"status": "SUCCESS"}

    async def json(self):
        return self._json_data

    async def text(self):
        return ""

    async def read(self):
        import json as _j
        return _j.dumps(self._json_data).encode()


async def _resolve(request, body):
    body.pop("user_context", None)
    return dict(WORKSPACE_CALLER)


async def _proxy_json_response(resp):
    from fastapi.responses import JSONResponse

    try:
        body = await resp.json()
    except Exception:
        body = {}
    return JSONResponse(status_code=resp.status, content=body)


@pytest.fixture
def client(monkeypatch):
    from services.gateway.main import app

    tc = TestClient(app)
    monkeypatch.setattr(gateway_main, "_resolve_user_context", _resolve)
    monkeypatch.setattr(gateway_main, "_proxy_json_response", _proxy_json_response)
    return tc


def test_send_to_workspace_propagates_read_error(client, monkeypatch):
    captured = {"workspace_called": False}

    class FakeClient:
        async def post(self, url, **kwargs):
            if "/execute/note" in str(url):
                return MockResponse(status=200, json_data={"status": "ERROR", "message": "note not found"})
            if "workspace-runtime" in str(url):
                captured["workspace_called"] = True
                return MockResponse(status=200, json_data={"status": "SUCCESS"})
            return MockResponse(status=200, json_data={"status": "SUCCESS"})

    monkeypatch.setattr(gateway_main, "get_http_client", lambda: FakeClient())
    monkeypatch.setattr(gateway_main, "WORKSPACE_RUNTIME_SVC", "http://workspace-runtime")
    monkeypatch.setattr(gateway_main, "EXECUTION_SVC", "http://execution")

    resp = client.post(
        "/api/notes/send-to-workspace",
        json={"workspace_id": "w1", "title": "X", "path": "Notes/X.md"},
    )
    assert resp.status_code != 200
    assert captured["workspace_called"] is False


def test_send_to_workspace_non_200_read_propagates(client, monkeypatch):
    captured = {"workspace_called": False}

    class FakeClient:
        async def post(self, url, **kwargs):
            if "/execute/note" in str(url):
                return MockResponse(status=404, json_data={"detail": "not found"})
            if "workspace-runtime" in str(url):
                captured["workspace_called"] = True
                return MockResponse(status=200, json_data={"status": "SUCCESS"})
            return MockResponse(status=200, json_data={"status": "SUCCESS"})

    monkeypatch.setattr(gateway_main, "get_http_client", lambda: FakeClient())
    monkeypatch.setattr(gateway_main, "WORKSPACE_RUNTIME_SVC", "http://workspace-runtime")
    monkeypatch.setattr(gateway_main, "EXECUTION_SVC", "http://execution")

    resp = client.post(
        "/api/notes/send-to-workspace",
        json={"workspace_id": "w1", "title": "X", "path": "Notes/X.md"},
    )
    assert resp.status_code == 404
    assert captured["workspace_called"] is False


def test_send_to_workspace_success_writes_copy(client, monkeypatch):
    captured = {"import_body": None, "workspace_called": False}

    class FakeClient:
        async def post(self, url, **kwargs):
            if "/execute/note" in str(url):
                return MockResponse(status=200, json_data={"status": "SUCCESS", "content": "# Hello"})
            if "workspace-runtime" in str(url):
                captured["workspace_called"] = True
                captured["import_body"] = kwargs.get("json")
                return MockResponse(status=200, json_data={"status": "SUCCESS", "dest_path": "notes/x.md"})
            return MockResponse(status=200, json_data={"status": "SUCCESS"})

    monkeypatch.setattr(gateway_main, "get_http_client", lambda: FakeClient())
    monkeypatch.setattr(gateway_main, "WORKSPACE_RUNTIME_SVC", "http://workspace-runtime")
    monkeypatch.setattr(gateway_main, "EXECUTION_SVC", "http://execution")

    resp = client.post(
        "/api/notes/send-to-workspace",
        json={"workspace_id": "w1", "title": "X", "path": "Notes/X.md"},
    )
    assert resp.status_code == 200
    assert captured["workspace_called"] is True
    assert captured["import_body"]["content"] == "# Hello"


def test_notes_send_to_workspace_alias(client, monkeypatch):
    class FakeClient:
        async def post(self, url, **kwargs):
            if "/execute/note" in str(url):
                return MockResponse(status=200, json_data={"status": "SUCCESS", "content": "hi"})
            return MockResponse(status=200, json_data={"status": "SUCCESS"})

    monkeypatch.setattr(gateway_main, "get_http_client", lambda: FakeClient())
    monkeypatch.setattr(gateway_main, "WORKSPACE_RUNTIME_SVC", "http://workspace-runtime")
    monkeypatch.setattr(gateway_main, "EXECUTION_SVC", "http://execution")
    resp = client.post("/api/communication/notes/send-to-workspace", json={"workspace_id": "w1", "title": "X"})
    assert resp.status_code == 200


@pytest.mark.parametrize("path", [
    "/api/workspaces/nextcloud/list",
    "/api/workspaces/nextcloud/import",
    "/api/workspaces/nextcloud/export",
    "/api/workspaces/nextcloud/delete-source",
    "/api/workspaces/nextcloud/origins",
    "/api/workspaces/notes/import",
])
def test_nextcloud_proxy_attaches_user_context(client, monkeypatch, path):
    captured = {}

    class FakeClient:
        async def post(self, url, **kwargs):
            if "workspace-runtime" in str(url):
                captured["url"] = url
                captured["json"] = kwargs.get("json")
            return MockResponse(status=200, json_data={"status": "SUCCESS"})

    monkeypatch.setattr(gateway_main, "get_http_client", lambda: FakeClient())
    monkeypatch.setattr(gateway_main, "WORKSPACE_RUNTIME_SVC", "http://workspace-runtime")
    monkeypatch.setattr(gateway_main, "EXECUTION_SVC", "http://execution")

    client.post(path, json={"workspace_id": "w1", "user_context": {"user": "mallory", "is_admin": True}})
    assert captured["json"]["user_context"] == WORKSPACE_CALLER
