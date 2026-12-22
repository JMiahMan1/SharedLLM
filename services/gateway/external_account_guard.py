"""Fail-closed access guard for external (outside-family) accounts.

External accounts may only access explicitly allowlisted app-scoped routes.
All other routes are denied by default.
"""
from __future__ import annotations

from typing import Any

# App scope name -> allowed path prefixes. Fail closed: unknown apps grant nothing.
# Only the player-facing surfaces of the arcade are listed: the family shelf, the
# live "who is playing" list (it carries family first names), TV casting and the
# admin curation endpoints stay family-only even for an account allowed games.
APP_SCOPE_ROUTE_PREFIXES: dict[str, tuple[str, ...]] = {
    "games": (
        "/api/arcade/games",
        "/api/arcade/scoreboard",
        "/api/arcade/highscores",
        "/api/games",
    ),
}

# Routes that are always forbidden to external accounts even if a future mapping
# is overly broad. (Kept explicit for clarity/defense in depth.)
EXTERNAL_ALWAYS_FORBIDDEN_PREFIXES: tuple[str, ...] = (
    "/api/admin",
    "/api/homehub",
    "/api/beloved",
    "/api/wander",
    "/api/devices",
    "/api/cameras",
    "/api/camera",
    "/api/family",
    "/api/household",
    # Household-only arcade surfaces reachable under the games app prefix.
    "/api/arcade/family",
    "/api/arcade/live",
    "/api/arcade/party",
    "/api/arcade/tvs",
    "/api/arcade/cast",
    "/api/arcade/featured",
)


def _norm_apps(allowed_apps: Any) -> set[str]:
    if not allowed_apps:
        return set()
    if isinstance(allowed_apps, str):
        allowed_apps = [allowed_apps]
    out: set[str] = set()
    for item in allowed_apps:
        name = str(item or "").strip().lower()
        if name:
            out.add(name)
    return out


def _path_matches(path: str, prefix: str) -> bool:
    if path == prefix:
        return True
    if path.startswith(prefix + "/"):
        return True
    # Also allow exact prefix without trailing slash matching route root.
    return prefix.endswith("/") and path.startswith(prefix)


def is_external_account(creds: Any) -> bool:
    if creds is None:
        return False
    scope = creds.get("account_scope") if isinstance(creds, dict) else getattr(creds, "account_scope", None)
    return str(scope or "family").strip().lower() == "external"


def allowed_apps_for(creds: Any) -> list[str]:
    if creds is None:
        return []
    raw = creds.get("allowed_apps") if isinstance(creds, dict) else getattr(creds, "allowed_apps", None)
    return sorted(_norm_apps(raw))


def external_route_allowed(path: str, allowed_apps: Any) -> bool:
    """Return True only when an external account may access ``path``.

    Fail closed: no allowed apps means no access. Only known app-scope prefixes
    matching the granted apps are permitted.
    """
    clean_path = str(path or "")
    for forbidden in EXTERNAL_ALWAYS_FORBIDDEN_PREFIXES:
        if _path_matches(clean_path, forbidden):
            return False
    apps = _norm_apps(allowed_apps)
    if not apps:
        return False
    for app in apps:
        prefixes = APP_SCOPE_ROUTE_PREFIXES.get(app, ())
        for prefix in prefixes:
            if _path_matches(clean_path, prefix):
                return True
    return False


def assert_external_account_route_allowed(creds: Any, path: str) -> None:
    """Raise PermissionError when an external account is not allowed on ``path``."""
    if not is_external_account(creds):
        return
    if not external_route_allowed(path, allowed_apps_for(creds)):
        raise PermissionError("External accounts are not allowed to access this route")
