"""Gateway enforcement for delegated per-service permission bundles."""

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient

from services.gateway.service_access_guard import (
    assert_service_route_allowed,
    service_for_path,
    service_route_allowed_explicit,
)


def test_service_for_path_maps_known_service_areas():
    assert service_for_path("/api/chat") == "services.chat"
    assert service_for_path("/v1/chat/completions") == "services.chat"
    assert service_for_path("/api/guardian/recap/alice") == "services.guardian"
    assert service_for_path("/api/beloved/cycle") == "services.beloved"
    assert service_for_path("/api/mail/inbox") == "services.mail"
    assert service_for_path("/api/studio/jobs") == "services.studio"
    assert service_for_path("/api/arcade/games") == "services.arcade"
    assert service_for_path("/api/homehub/devices") == "services.home"


def test_unmapped_routes_are_not_restricted():
    assert service_route_allowed_explicit("/api/users/me", ["services.chat"]) is True
    assert service_route_allowed_explicit("/api/oauth/authorize", ["services.chat"]) is True
    assert service_route_allowed_explicit("/health", []) is True


def test_legacy_unrestricted_account_is_allowed_everywhere():
    # service_access None = legacy/unrestricted
    assert service_route_allowed_explicit("/api/chat", None) is True
    assert service_route_allowed_explicit("/api/guardian/recap/a", None) is True
    assert service_route_allowed_explicit("/api/homehub/devices", None) is True


def test_chat_only_guest_is_limited_to_chat():
    allowed = ["services.chat"]
    assert service_route_allowed_explicit("/api/chat", allowed) is True
    assert service_route_allowed_explicit("/v1/chat/completions", allowed) is True
    assert service_route_allowed_explicit("/api/guardian/recap/a", allowed) is False
    assert service_route_allowed_explicit("/api/beloved/cycle", allowed) is False
    assert service_route_allowed_explicit("/api/mail/inbox", allowed) is False
    assert service_route_allowed_explicit("/api/homehub/devices", allowed) is False
    assert service_route_allowed_explicit("/api/studio/jobs", allowed) is False
    # non-service routes remain available (profile/settings/auth plumbing)
    assert service_route_allowed_explicit("/api/users/me", allowed) is True


def test_guardian_limited_kid_can_use_guardian_only():
    allowed = ["services.guardian"]
    assert service_route_allowed_explicit("/api/guardian/recap/a", allowed) is True
    assert service_route_allowed_explicit("/api/chat", allowed) is False
    assert service_route_allowed_explicit("/api/mail/inbox", allowed) is False
    assert service_route_allowed_explicit("/api/homehub/devices", allowed) is False


def test_explicit_empty_allowlist_denies_mapped_services():
    assert service_route_allowed_explicit("/api/chat", []) is False
    assert service_route_allowed_explicit("/api/guardian/recap/a", []) is False
    # unmapped still allowed
    assert service_route_allowed_explicit("/api/users/me", []) is True


def test_admin_bypass_in_assert_helper():
    # admins are passed through even if service_access is empty
    assert_service_route_allowed({"is_admin": True, "service_access": []}, "/api/chat")
    assert_service_route_allowed({"is_admin": True, "service_access": ["services.chat"]}, "/api/homehub/devices")


def test_assert_raises_for_denied_service():
    try:
        assert_service_route_allowed({"is_admin": False, "service_access": ["services.chat"]}, "/api/guardian/recap/a")
    except PermissionError as e:
        assert "services.guardian" in str(e)
    else:
        raise AssertionError("expected PermissionError")


def test_guard_dependency_blocks_chat_only_guest_from_guardian():
    app = FastAPI()

    def fake_creds(request: Request):
        return {"user": "guest1", "is_admin": False, "service_access": ["services.chat"]}

    def guard(request: Request, creds=Depends(fake_creds)):
        try:
            assert_service_route_allowed(creds, request.url.path)
        except PermissionError as e:
            raise HTTPException(status_code=403, detail=str(e)) from e
        return creds

    @app.get("/api/chat")
    def chat(_creds=Depends(guard)):
        return {"ok": True}

    @app.get("/api/guardian/recap/a")
    def guardian(_creds=Depends(guard)):
        return {"ok": True}

    @app.get("/api/users/me")
    def me(_creds=Depends(guard)):
        return {"ok": True}

    client = TestClient(app)
    assert client.get("/api/chat").status_code == 200
    assert client.get("/api/users/me").status_code == 200
    denied = client.get("/api/guardian/recap/a")
    assert denied.status_code == 403
    assert "services.guardian" in denied.json()["detail"]
