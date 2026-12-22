"""The family PC installer is a parent's download, nobody else's.

scripts/deploy_remote.sh copies the latest green Windows build (exe, its
SHA-256, install.ps1, uninstall.ps1, README and a zip of them) into
data/app_updates/windows/. The gateway serves those names only, and only to
someone identity says may manage the family's devices.
"""
import json

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app


@pytest.fixture
def installer(tmp_path, monkeypatch):
    (tmp_path / "jarvis-guard.exe").write_bytes(b"MZ" + b"\0" * 64)
    (tmp_path / "install.ps1").write_text("# installer\n")
    (tmp_path / "version.json").write_text(json.dumps({
        "version": "0.2.0", "exe_sha256": "ab" * 32, "git_sha": "0123abcd", "built_at": "2026-01-05T10:00:00Z",
    }))
    (tmp_path / "secret.txt").write_text("not served")
    monkeypatch.setattr(gateway_main, "WINDOWS_INSTALLER_DIR", tmp_path)
    return tmp_path


def _manager(monkeypatch, status=200, can_manage=True):
    asked = []

    async def _as_caller(request, method, path, **kw):
        asked.append((method, path, request.headers.get("Authorization")))
        return status, {"can_manage": can_manage}

    monkeypatch.setattr(gateway_main, "_identity_as_caller", _as_caller)
    return asked


def _client():
    return TestClient(app, headers={"Authorization": "Bearer parent-key"})


def test_a_parent_sees_the_version_and_hash(installer, monkeypatch):
    asked = _manager(monkeypatch)
    body = _client().get("/api/app-updates/windows/info").json()
    assert body["available"] is True
    assert (body["version"], body["sha256"]) == ("0.2.0", "ab" * 32)
    assert {f["name"] for f in body["files"]} == {"jarvis-guard.exe", "install.ps1"}
    assert asked == [("GET", "/api/user-panel/device-manager", "Bearer parent-key")]


def test_a_parent_downloads_a_file(installer, monkeypatch):
    _manager(monkeypatch)
    r = _client().get("/api/app-updates/windows/files/jarvis-guard.exe")
    assert r.status_code == 200 and r.content.startswith(b"MZ")
    assert "attachment" in r.headers["content-disposition"]
    assert r.headers["cache-control"] == "no-store"


def test_a_child_gets_nothing(installer, monkeypatch):
    _manager(monkeypatch, can_manage=False)
    assert _client().get("/api/app-updates/windows/info").status_code == 403
    assert _client().get("/api/app-updates/windows/files/jarvis-guard.exe").status_code == 403


def test_nobody_signed_in_gets_nothing(installer, monkeypatch):
    asked = _manager(monkeypatch)
    assert TestClient(app).get("/api/app-updates/windows/files/install.ps1").status_code == 401
    assert asked == []


def test_only_the_installers_own_files_are_served(installer, monkeypatch):
    _manager(monkeypatch)
    assert _client().get("/api/app-updates/windows/files/secret.txt").status_code == 404
    assert _client().get("/api/app-updates/windows/files/version.json").status_code == 404
    assert _client().get("/api/app-updates/windows/files/uninstall.ps1").status_code == 404  # not copied here


def test_nothing_deployed_yet_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway_main, "WINDOWS_INSTALLER_DIR", tmp_path / "missing")
    _manager(monkeypatch)
    body = _client().get("/api/app-updates/windows/info").json()
    assert body == {"available": False, "version": None, "sha256": None, "git_sha": None, "built_at": None, "files": []}


def _enrolled_device(monkeypatch, creds=None):
    async def _device_key(request):
        return creds

    monkeypatch.setattr(gateway_main, "_device_agent_key", _device_key)


def test_enrolled_agent_reads_ci_published_version_and_downloads(tmp_path, monkeypatch):
    payload = b"MZ" + b"guard-binary" * 200
    (tmp_path / "jarvis-guard.exe").write_bytes(payload)
    (tmp_path / "windows-version.json").write_text(json.dumps({
        "version": "0.3.0",
        "exe_sha256": "cd" * 32,
        "git_sha": "deadbeef",
        "release_notes": "Auto-update test",
        "exe_name": "jarvis-guard.exe",
    }))
    monkeypatch.setattr(gateway_main, "APP_UPDATES_DIR", tmp_path)
    monkeypatch.setattr(gateway_main, "WINDOWS_INSTALLER_DIR", tmp_path / "missing")
    _enrolled_device(monkeypatch, {"device_key": "pc-1", "owner_username": "kid"})

    client = TestClient(app, headers={"Authorization": "Bearer agent-key"})
    ver = client.get("/api/app-updates/windows/agent/version")
    assert ver.status_code == 200
    body = ver.json()
    assert body["available"] is True
    assert body["version"] == "0.3.0"
    assert body["sha256"] == "cd" * 32
    assert body["release_notes"] == "Auto-update test"
    assert body["size_bytes"] == len(payload)

    dl = client.get("/api/app-updates/windows/agent/download")
    assert dl.status_code == 200
    assert dl.content == payload
    assert dl.headers["cache-control"] == "no-store"


def test_enrolled_agent_falls_back_to_installer_dir(installer, tmp_path, monkeypatch):
    monkeypatch.setattr(gateway_main, "APP_UPDATES_DIR", tmp_path / "empty-root")
    _enrolled_device(monkeypatch, {"device_key": "pc-1", "owner_username": "kid"})

    client = TestClient(app, headers={"Authorization": "Bearer agent-key"})
    ver = client.get("/api/app-updates/windows/agent/version")
    assert ver.status_code == 200
    body = ver.json()
    assert body["available"] is True
    assert body["version"] == "0.2.0"
    assert body["sha256"] == "ab" * 32

    dl = client.get("/api/app-updates/windows/agent/download")
    assert dl.status_code == 200 and dl.content.startswith(b"MZ")


def test_agent_update_endpoints_reject_unauthenticated_and_non_device_keys(installer, monkeypatch):
    _enrolled_device(monkeypatch, None)
    assert TestClient(app).get("/api/app-updates/windows/agent/version").status_code == 401
    assert TestClient(app).get("/api/app-updates/windows/agent/download").status_code == 401
    non_device = TestClient(app, headers={"Authorization": "Bearer child-user-key"})
    assert non_device.get("/api/app-updates/windows/agent/version").status_code == 403
    assert non_device.get("/api/app-updates/windows/agent/download").status_code == 403


def test_agent_update_reports_unavailable_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway_main, "APP_UPDATES_DIR", tmp_path / "empty-a")
    monkeypatch.setattr(gateway_main, "WINDOWS_INSTALLER_DIR", tmp_path / "empty-b")
    _enrolled_device(monkeypatch, {"device_key": "pc-1", "owner_username": "kid"})

    client = TestClient(app, headers={"Authorization": "Bearer agent-key"})
    body = client.get("/api/app-updates/windows/agent/version").json()
    assert body["available"] is False
    assert body["version"] is None
    assert client.get("/api/app-updates/windows/agent/download").status_code == 404
