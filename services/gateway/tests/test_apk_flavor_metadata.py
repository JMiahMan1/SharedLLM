"""Flavor-aware APK publish/version behavior.

The gateway serves multiple packaged app flavors (e.g. full, beloved, family,
kiosk) from the same update endpoint. Each flavor has its own APK artifact and
versionCode, while the web bundle metadata remains shared. This keeps split APK
installs from being offered the wrong build.
"""
import io
import sys
import zipfile
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from services.gateway.tests.test_apk_version_manifest import build_manifest


def make_apk_bytes(version_code: int, version_name: str = "1.4.12") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("AndroidManifest.xml", build_manifest(version_code, version_name))
    return buf.getvalue()


@pytest.fixture(name="client")
def client_fixture(monkeypatch, tmp_path):
    sys.modules["fastembed"] = MagicMock()
    mock_engine = MagicMock()
    mock_engine.engine = MagicMock()
    mock_engine.engine.classify.return_value = ("unknown", 0.0)
    mock_engine.engine.should_bypass_llm.return_value = False
    sys.modules["intent_engine"] = mock_engine
    sys.modules["background_worker"] = MagicMock()

    from services.gateway import main
    from services.gateway.apk_manifest import clear_cache

    updates = tmp_path / "app_updates"
    updates.mkdir()
    monkeypatch.setattr(main, "APP_UPDATES_DIR", updates)
    main.background_tasks = None  # pyright: ignore[reportAttributeAccessIssue]
    clear_cache()
    yield TestClient(main.app)
    clear_cache()


def auth():
    from services.gateway.main import INTERNAL_SECRET

    return {"X-Internal-Secret": INTERNAL_SECRET}


def _publish(client, code: int, *, flavor: str = "full", name: str = "1.5.0"):
    r = client.post(
        "/api/app-updates/publish",
        headers=auth(),
        data={"flavor": flavor},
        files={"apk": (f"jarvis-os-{flavor}.apk", make_apk_bytes(code, name), "application/vnd.android.package-archive")},
    )
    assert r.status_code == 200, r.text
    return r.json()


class TestFlavorVersionEndpoint:
    def test_default_flavor_is_full_for_backward_compat(self, client):
        _publish(client, 22, flavor="full")
        data = client.get("/api/app-updates/version").json()
        assert data["apk_flavor"] == "full"
        assert data["apk_version_code"] == 22
        assert data["apk_url"].endswith("/api/app-updates/jarvis-os.apk")

    def test_flavor_specific_version_and_url(self, client):
        _publish(client, 30, flavor="full")
        _publish(client, 31, flavor="beloved", name="1.5.1")

        full = client.get("/api/app-updates/version?flavor=full").json()
        beloved = client.get("/api/app-updates/version?flavor=beloved").json()

        assert full["apk_version_code"] == 30
        assert full["apk_url"].endswith("/api/app-updates/jarvis-os.apk")
        assert beloved["apk_version_code"] == 31
        assert beloved["apk_version_name"] == "1.5.1"
        assert beloved["apk_url"].endswith("/api/app-updates/jarvis-os-beloved.apk")
        assert beloved["apk_flavor"] == "beloved"

    def test_unknown_flavor_slug_is_accepted_as_isolated_channel(self, client):
        # Flavor names are not household-specific; any safe slug is a channel.
        _publish(client, 44, flavor="pilot", name="2.0.0")
        data = client.get("/api/app-updates/version?flavor=pilot").json()
        assert data["apk_available"] is True
        assert data["apk_version_code"] == 44
        assert data["apk_url"].endswith("/api/app-updates/jarvis-os-pilot.apk")

    def test_flavor_metadata_does_not_leak_into_other_flavor(self, client):
        _publish(client, 10, flavor="family")
        data = client.get("/api/app-updates/version?flavor=kiosk").json()
        assert data["apk_available"] is False
        assert data["apk_version_code"] is None
        assert data["apk_flavor"] == "kiosk"


class TestFlavorPublishAndDownload:
    def test_publish_records_flavor_metadata(self, client):
        body = _publish(client, 55, flavor="kiosk", name="3.0.0")
        assert body["apk_flavor"] == "kiosk"
        assert body["metadata"]["flavors"]["kiosk"]["apk_version_code"] == 55
        assert body["metadata"]["flavors"]["kiosk"]["filename"] == "jarvis-os-kiosk.apk"

    def test_flavor_apk_downloads_by_name(self, client):
        _publish(client, 77, flavor="family")
        r = client.get("/api/app-updates/jarvis-os-family.apk")
        assert r.status_code == 200
        assert r.headers["content-disposition"] == "attachment; filename=jarvis-os-family.apk"

    def test_full_apk_still_downloads_at_legacy_name(self, client):
        _publish(client, 12, flavor="full")
        assert client.get("/api/app-updates/jarvis-os.apk").status_code == 200

    def test_non_apk_route_is_not_captured(self, client):
        # The flavor APK route must not swallow the bundle endpoint.
        # bundle is absent in this test env, but it should return the bundle
        # handler's 404/response, not an APK-specific "Unknown APK artifact".
        r = client.get("/api/app-updates/bundle.zip")
        assert r.status_code != 404 or b"Unknown APK artifact" not in r.content
