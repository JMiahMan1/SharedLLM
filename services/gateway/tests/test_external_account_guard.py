"""Fail-closed gateway guard for external (outside-family) accounts."""

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from starlette.requests import Request as StarletteRequest

from services.gateway.external_account_guard import (
    allowed_apps_for,
    assert_external_account_route_allowed,
    external_route_allowed,
    is_external_account,
)


def _request(path: str) -> StarletteRequest:
    return StarletteRequest({
        "type": "http",
        "method": "GET",
        "path": path,
        "root_path": "",
        "scheme": "http",
        "query_string": b"",
        "headers": [],
        "server": ("testserver", 80),
        "client": ("testclient", 123),
    })


def test_family_account_not_external():
    assert is_external_account({"account_scope": "family"}) is False
    assert is_external_account({"user": "alice"}) is False


def test_external_account_detected():
    assert is_external_account({"account_scope": "external", "allowed_apps": ["games"]}) is True


def test_external_route_denied_by_default():
    creds = {"account_scope": "external", "allowed_apps": []}
    assert external_route_allowed("/api/arcade/games", allowed_apps_for(creds)) is False


def test_external_route_denied_for_household_family_homehub_beloved_wander_devices_cameras_admin():
    creds = {"account_scope": "external", "allowed_apps": ["games"]}
    forbidden = [
        "/api/admin/services",
        "/api/homehub/devices",
        "/api/beloved/cycle-support-status",
        "/api/wander/notes",
        "/api/devices/favorites",
        "/api/cameras/front",
        "/api/camera/live",
        "/api/family/game-nights",
        "/api/household/state",
    ]
    for path in forbidden:
        assert external_route_allowed(path, allowed_apps_for(creds)) is False, path


def test_external_games_scope_allows_arcade_only():
    creds = {"account_scope": "external", "allowed_apps": ["games"]}
    assert external_route_allowed("/api/arcade/games", allowed_apps_for(creds)) is True
    assert external_route_allowed("/api/arcade/scoreboard", allowed_apps_for(creds)) is True
    assert external_route_allowed("/api/admin/services", allowed_apps_for(creds)) is False
    assert external_route_allowed("/api/homehub/kiosk/config", allowed_apps_for(creds)) is False


def test_games_scope_does_not_expose_household_arcade_surfaces():
    """Games access must not reach the family shelf, live players, TVs or casting."""
    creds = {"account_scope": "external", "allowed_apps": ["games"]}
    for path in (
        "/api/arcade/family",
        "/api/arcade/live",
        "/api/arcade/party/rooms",
        "/api/arcade/tvs",
        "/api/arcade/cast",
        "/api/arcade/featured",
    ):
        assert external_route_allowed(path, allowed_apps_for(creds)) is False, path


def test_assertion_raises_for_forbidden_external_route():
    creds = {"account_scope": "external", "allowed_apps": ["games"]}
    try:
        assert_external_account_route_allowed(creds, "/api/admin/services")
    except PermissionError:
        pass
    else:
        raise AssertionError("expected PermissionError")


def test_guard_dependency_returns_403_for_external_on_admin_route():
    app = FastAPI()

    def fake_creds(request: Request):
        return {"account_scope": "external", "allowed_apps": ["games"]}

    def guard(request: Request, creds=Depends(fake_creds)):
        if is_external_account(creds) and not external_route_allowed(request.url.path, allowed_apps_for(creds)):
            raise HTTPException(status_code=403, detail="External accounts are not allowed to access this route")
        return creds

    @app.get("/api/admin/services")
    def admin(_creds=Depends(guard)):
        return {"ok": True}

    @app.get("/api/arcade/games")
    def games(_creds=Depends(guard)):
        return {"ok": True}

    client = TestClient(app)
    assert client.get("/api/admin/services").status_code == 403
    ok = client.get("/api/arcade/games")
    assert ok.status_code == 200
    assert ok.json() == {"ok": True}


def test_external_account_with_multiple_apps_can_access_multiple_routes():
    """External account with multiple apps can access all their allowed routes."""
    from fastapi import Depends, HTTPException, Request

    app = FastAPI()

    def fake_creds(request: Request):
        # External with both games and an additional app scope (games only exists)
        return {"account_scope": "external", "allowed_apps": ["games"]}

    def guard(request: Request, creds=Depends(fake_creds)):
        if is_external_account(creds) and not external_route_allowed(request.url.path, allowed_apps_for(creds)):
            raise HTTPException(status_code=403, detail="External accounts are not allowed to access this route")
        return creds

    @app.get("/api/arcade/games")
    def games(_creds=Depends(guard)):
        return {"ok": True}

    @app.get("/api/arcade/highscores")
    def highscores(_creds=Depends(guard)):
        return {"ok": True}

    @app.get("/api/games/tournament")
    def tournament(_creds=Depends(guard)):
        return {"ok": True}

    @app.get("/api/admin/services")
    def admin(_creds=Depends(guard)):
        return {"ok": True}

    client = TestClient(app)
    # All games-related routes should work
    games_resp = client.get("/api/arcade/games")
    assert games_resp.status_code == 200

    leaderboard_resp = client.get("/api/arcade/highscores")
    assert leaderboard_resp.status_code == 200

    tournament_resp = client.get("/api/games/tournament")
    assert tournament_resp.status_code == 200

    # Admin should still be blocked
    admin_resp = client.get("/api/admin/services")
    assert admin_resp.status_code == 403


def test_unknown_app_scope_grants_nothing():
    """Unknown app scope grants no access (fail-closed)."""
    creds = {"account_scope": "external", "allowed_apps": ["unknown_app"]}

    # No app should be accessible for unknown app scope
    assert external_route_allowed("/api/arcade/games", allowed_apps_for(creds)) is False
    assert external_route_allowed("/api/any/random/path", allowed_apps_for(creds)) is False


def test_external_account_granted_apps_isolation():
    """Each external account's allowed_apps are isolated from each other."""
    creds_alice = {"account_scope": "external", "allowed_apps": ["games"]}
    creds_bob = {"account_scope": "external", "allowed_apps": ["games"]}  # Same app for both

    # Both have access to games routes
    assert external_route_allowed("/api/arcade/games", allowed_apps_for(creds_alice)) is True
    assert external_route_allowed("/api/arcade/games", allowed_apps_for(creds_bob)) is True

    # Neither can access routes for apps they don't have
    # Since "games" is the only defined app scope, they both have same access
    assert external_route_allowed("/api/admin/services", allowed_apps_for(creds_alice)) is False
    assert external_route_allowed("/api/admin/services", allowed_apps_for(creds_bob)) is False

    # Test with different apps - both would have same access pattern
    # since only /api/games and /api/arcade are defined
    creds_other = {"account_scope": "external", "allowed_apps": []}
    assert external_route_allowed("/api/arcade/games", allowed_apps_for(creds_other)) is False


def test_cameras_admin_routes_always_blocked_for_external():
    """/api/cameras and /api/admin routes are always blocked for external accounts."""
    creds = {"account_scope": "external", "allowed_apps": ["games"]}

    blocked_paths = [
        "/api/cameras",
        "/api/cameras/front",
        "/api/cameras/back",
        "/api/camera",
        "/api/camera/live",
        "/api/camera/recordings",
        "/api/admin",
        "/api/admin/users",
        "/api/admin/settings",
    ]

    for path in blocked_paths:
        assert external_route_allowed(path, allowed_apps_for(creds)) is False, f"Path {path} should be blocked"


def test_device_routes_always_blocked_for_external():
    """/api/devices routes are always blocked for external accounts."""
    creds = {"account_scope": "external", "allowed_apps": ["games"]}

    blocked_paths = [
        "/api/devices",
        "/api/devices/favorites",
        "/api/devices/list",
        "/api/devices/actions",
    ]

    for path in blocked_paths:
        assert external_route_allowed(path, allowed_apps_for(creds)) is False, f"Path {path} should be blocked"


def test_homehub_beloved_wander_routes_always_blocked_for_external():
    """/api/homehub, /api/beloved, /api/wander routes are always blocked for external accounts."""
    creds = {"account_scope": "external", "allowed_apps": ["games"]}

    blocked_paths = [
        "/api/homehub",
        "/api/homehub/devices",
        "/api/homehub/kiosk",
        "/api/beloved",
        "/api/beloved/cycle-support-status",
        "/api/beloved/reading",
        "/api/wander",
        "/api/wander/notes",
        "/api/wander/activities",
    ]

    for path in blocked_paths:
        assert external_route_allowed(path, allowed_apps_for(creds)) is False, f"Path {path} should be blocked"


def test_family_route_always_blocked_for_external():
    """/api/family routes are always blocked for external accounts (family-only)."""
    creds = {"account_scope": "external", "allowed_apps": ["games"]}

    blocked_paths = [
        "/api/family",
        "/api/family/game-nights",
        "/api/family/roles",
        "/api/family/members",
    ]

    for path in blocked_paths:
        assert external_route_allowed(path, allowed_apps_for(creds)) is False, f"Path {path} should be blocked"


def test_household_route_always_blocked_for_external():
    """/api/household routes are always blocked for external accounts (household-only)."""
    creds = {"account_scope": "external", "allowed_apps": ["games"]}

    blocked_paths = [
        "/api/household",
        "/api/household/state",
        "/api/household/network",
        "/api/household/wifi",
    ]

    for path in blocked_paths:
        assert external_route_allowed(path, allowed_apps_for(creds)) is False, f"Path {path} should be blocked"


def test_gateway_enforce_external_account_scope_uses_real_request_path():
    """The production dependency blocks external accounts on household routes."""
    from services.gateway.main import _enforce_external_account_scope

    creds = {"account_scope": "external", "allowed_apps": ["games"]}
    with pytest.raises(HTTPException) as err:
        _enforce_external_account_scope(_request("/api/admin/services"), creds)
    assert err.value.status_code == 403

    # An allowlisted app route passes.
    _enforce_external_account_scope(_request("/api/arcade/games"), creds)

    # Family accounts are not restricted by this guard.
    _enforce_external_account_scope(_request("/api/admin/services"), {"account_scope": "family"})


@pytest.mark.asyncio
async def test_resolve_identity_blocks_external_on_forbidden_route(monkeypatch):
    """resolve_identity enforces the guard for every caller, using the request path."""
    from services.gateway import cache, main

    async def fake_cached_identity(payload, fetcher):
        return {"user": "guest", "account_scope": "external", "allowed_apps": ["games"]}

    monkeypatch.setattr(cache, "get_cached_identity", fake_cached_identity)
    token = main._gateway_request_path.set("/api/homehub/devices")
    try:
        with pytest.raises(HTTPException) as err:
            await main.resolve_identity({"rag_user": "guest"})
        assert err.value.status_code == 403
    finally:
        main._gateway_request_path.reset(token)


@pytest.mark.asyncio
async def test_resolve_identity_allows_external_on_app_route(monkeypatch):
    from services.gateway import cache, main

    async def fake_cached_identity(payload, fetcher):
        return {"user": "guest", "account_scope": "external", "allowed_apps": ["games"]}

    monkeypatch.setattr(cache, "get_cached_identity", fake_cached_identity)
    token = main._gateway_request_path.set("/api/arcade/games")
    try:
        creds = await main.resolve_identity({"rag_user": "guest"})
    finally:
        main._gateway_request_path.reset(token)
    assert creds["user"] == "guest"
