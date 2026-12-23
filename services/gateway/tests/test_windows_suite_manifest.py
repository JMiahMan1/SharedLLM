"""The Windows suite manifest is a parent's and updater's view of both halves.

docs/WINDOWS_CLIENT_PLAN.md R11: one release pipeline publishes the Guard exe
and the desktop client installer, each under its own name so neither update
overwrites the other's bytes, with the channel in ``windows-suite.json``.
"""
import json

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app


@pytest.fixture
def app_updates_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(gateway_main, "APP_UPDATES_DIR", tmp_path)
    return tmp_path


def _manager(monkeypatch, status=200, can_manage=True):
    asked = []

    async def _as_caller(request, method, path, **kw):
        asked.append((method, path, request.headers.get("Authorization")))
        return status, {"can_manage": can_manage}

    monkeypatch.setattr(gateway_main, "_identity_as_caller", _as_caller)
    return asked


def _pe(name: str) -> bytes:
    return b"MZ" + name.encode() + b"\0" * 1024


def _publish(client: TestClient, **fields) -> dict:
    data = {"version": "0.3.0", "git_sha": "abc123", "secret": "x"}
    for name in ("version", "channel", "desktop_version"):
        if name in fields:
            data[name] = fields.pop(name)
    r = client.post(
        "/api/app-updates/windows",
        data=data,
        files=fields,
        headers={"X-Internal-Secret": "internal-secret"},
    )
    assert r.status_code == 200, r.text
    return r.json()


@pytest.fixture
def publisher(monkeypatch):
    monkeypatch.setattr(gateway_main, "INTERNAL_SECRET", "internal-secret")
    monkeypatch.setattr(gateway_main, "secret_matches", lambda s, want: s == want)
    # The publish call authenticates with the internal secret; the manifest
    # and info reads authenticate as the managing parent.
    return TestClient(app, headers={"Authorization": "Bearer parent-key"})


def test_publishing_both_artifacts_writes_the_suite_manifest(app_updates_dir, publisher, monkeypatch):
    _manager(monkeypatch)
    _publish(
        publisher,
        exe=("jarvis-guard.exe", _pe("guard"), "application/octet-stream"),
        desktop_exe=("jarvis-desktop.exe", _pe("desktop"), "application/octet-stream"),
    )
    suite = json.loads((app_updates_dir / "windows-suite.json").read_text())
    assert suite["channel"] == "stable"
    assert suite["guard"]["exe_name"] == "jarvis-guard.exe"
    assert suite["desktop_client"]["exe_name"] == "jarvis-desktop.exe"
    assert suite["guard"]["exe_sha256"] != suite["desktop_client"]["exe_sha256"]
    # The old Guard-only metadata keeps its shape for existing readers.
    assert json.loads((app_updates_dir / "windows-version.json").read_text())["exe_sha256"] == suite["guard"]["exe_sha256"]

    body = publisher.get("/api/app-updates/windows/suite").json()
    assert body["guard"]["url"] == "/api/app-updates/windows/files/jarvis-guard.exe"
    assert body["desktop_client"]["url"] == "/api/app-updates/windows/files/jarvis-desktop.exe"
    assert body["desktop_client"]["version"] == "0.3.0"


def test_a_desktop_only_publish_keeps_the_guard_half(app_updates_dir, publisher, monkeypatch):
    _manager(monkeypatch)
    _publish(publisher, exe=("jarvis-guard.exe", _pe("guard"), "application/octet-stream"))
    _publish(publisher, desktop_exe=("jarvis-desktop.exe", _pe("desktop"), "application/octet-stream"))
    body = publisher.get("/api/app-updates/windows/suite").json()
    assert body["guard"]["exe_sha256"], "the Guard entry must survive a client-only update"
    assert body["desktop_client"]["version"] == "0.3.0"
    # ...and the other way round.
    _publish(publisher, exe=("jarvis-guard.exe", _pe("guard2"), "application/octet-stream"), version="0.4.0")
    body = publisher.get("/api/app-updates/windows/suite").json()
    assert body["desktop_client"]["exe_sha256"], "the client entry must survive a Guard-only update"
    assert body["guard"]["version"] == "0.4.0"


def test_an_old_server_that_only_published_the_guard_exe_still_answers(app_updates_dir, publisher, monkeypatch):
    _manager(monkeypatch)
    _publish(publisher, exe=("jarvis-guard.exe", _pe("guard"), "application/octet-stream"))
    (app_updates_dir / "windows-suite.json").unlink()  # the suite file predates this feature
    body = publisher.get("/api/app-updates/windows/suite").json()
    assert body["guard"]["exe_name"] == "jarvis-guard.exe"
    assert body["desktop_client"] is None


def test_a_desktop_installer_must_be_a_real_pe(app_updates_dir, publisher, monkeypatch):
    r = publisher.post(
        "/api/app-updates/windows",
        data={"version": "0.3.0", "secret": "x"},
        files={"desktop_exe": ("jarvis-desktop.exe", b"not-a-pe" * 300, "application/octet-stream")},
        headers={"X-Internal-Secret": "internal-secret"},
    )
    assert r.status_code == 400 and "MZ" in r.json()["detail"]
    assert not (app_updates_dir / "jarvis-desktop.exe").exists()


def test_publishing_neither_artifact_is_refused(app_updates_dir, publisher):
    r = publisher.post(
        "/api/app-updates/windows",
        data={"version": "0.3.0", "secret": "x"},
        headers={"X-Internal-Secret": "internal-secret"},
    )
    assert r.status_code == 400


def test_the_manifest_is_a_device_managers_view_only(app_updates_dir, publisher, monkeypatch):
    _manager(monkeypatch, can_manage=False)
    assert publisher.get("/api/app-updates/windows/suite").status_code == 403
    _manager(monkeypatch)
    assert TestClient(app).get("/api/app-updates/windows/suite").status_code == 401


def test_a_parent_downloads_the_desktop_installer_by_name(app_updates_dir, monkeypatch):
    from pathlib import Path

    installer_dir = Path(app_updates_dir) / "windows"
    installer_dir.mkdir(parents=True, exist_ok=True)
    (installer_dir / "jarvis-desktop.exe").write_bytes(_pe("desktop"))
    monkeypatch.setattr(gateway_main, "WINDOWS_INSTALLER_DIR", installer_dir)
    _manager(monkeypatch)
    r = TestClient(app, headers={"Authorization": "Bearer parent-key"}).get(
        "/api/app-updates/windows/files/jarvis-desktop.exe"
    )
    assert r.status_code == 200 and r.content.startswith(b"MZ")


def test_the_recorded_channel_comes_from_the_publisher(app_updates_dir, publisher, monkeypatch):
    _manager(monkeypatch)
    r = publisher.post(
        "/api/app-updates/windows",
        data={"version": "0.3.0", "git_sha": "abc123", "channel": "Beta", "secret": "x"},
        files={"exe": ("jarvis-guard.exe", _pe("guard-beta"), "application/octet-stream")},
        headers={"X-Internal-Secret": "internal-secret"},
    )
    assert r.status_code == 200
    assert json.loads((app_updates_dir / "windows-suite.json").read_text())["channel"] == "beta"
    assert TestClient(app, headers={"Authorization": "Bearer parent-key"}).get(
        "/api/app-updates/windows/suite"
    ).json()["channel"] == "beta"
