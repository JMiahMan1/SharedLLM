"""Central delegated per-service permission guard.

Identity resolves a user's role bundle once (``permissions`` / ``service_access``)
and the gateway enforces it here so every service area applies the same rules
without re-deriving them.

Fail closed for a mapped service area when the account has an explicit
service allowlist that does not include that service. Fail open for routes
that are not in any mapped service area (profile/auth/infrastructure) and
for legacy accounts with no service allowlist (``service_access is None``).
"""
from __future__ import annotations

from typing import Any

# Service permission key -> route prefixes that belong to that service area.
# Only clearly-owned service surfaces are listed; unmapped routes are not
# restricted by this guard (they keep their own auth).
SERVICE_ROUTE_PREFIXES: dict[str, tuple[str, ...]] = {
    "services.chat": (
        "/api/chat",
        "/v1/chat/completions",
    ),
    "services.guardian": ("/api/guardian",),
    "services.beloved": ("/api/beloved",),
    "services.mail": ("/api/mail",),
    "services.studio": ("/api/studio", "/api/workspaces", "/api/curator"),
    "services.media": ("/api/music", "/api/media", "/api/books", "/api/audiobooks", "/api/podcasts", "/api/karaoke"),
    "services.arcade": ("/api/arcade", "/api/games"),
    "services.home": (
        "/api/homehub",
        "/api/devices",
        "/api/camera",
        "/api/cameras",
        "/api/lights",
        "/api/vacuum",
        "/api/scenes",
        "/api/automations",
    ),
}


def _norm_service_access(raw: Any) -> list[str] | None:
    """Normalise service_access to a list of keys, or None for unrestricted."""
    if raw is None:
        return None
    if not isinstance(raw, list):
        return None
    out: list[str] = []
    for item in raw:
        name = str(item or "").strip()
        if name.startswith("services.") and name not in out:
            out.append(name)
    return out


def _path_matches(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


def service_for_path(path: str) -> str | None:
    """Return the service permission key that owns ``path``, or None."""
    clean_path = str(path or "")
    for service, prefixes in SERVICE_ROUTE_PREFIXES.items():
        for prefix in prefixes:
            if _path_matches(clean_path, prefix):
                return service
    return None


def service_route_allowed(path: str, service_access: Any) -> bool:
    """Whether ``service_access`` permits ``path``.

    - Unmapped routes are allowed.
    - ``service_access is None`` means unrestricted (legacy compat) and is allowed.
    - Mapped routes require their service key to be present in the allowlist.
    """
    service = service_for_path(path)
    if service is None:
        return True
    allowed = _norm_service_access(service_access)
    if allowed is None:
        # Unrestricted legacy account; also treat an explicit empty/malformed value
        # that arrived as None-equivalent the same way. (Real empty list means deny.)
        return True
    return service in allowed


def service_route_allowed_explicit(path: str, service_access: Any) -> bool:
    """Like ``service_route_allowed`` but treats an empty list as an explicit deny.

    This distinguishes "no allowlist configured" (None -> unrestricted) from an
    explicit empty allowlist ([]) which grants no services.
    """
    service = service_for_path(path)
    if service is None:
        return True
    if service_access is None:
        return True
    if not isinstance(service_access, list):
        return True
    allowed = _norm_service_access(service_access)
    # Empty after normalization means an explicit empty allowlist (or all junk) -> deny mapped services.
    if not allowed and len(service_access) == 0:
        return False
    if not allowed:
        # Non-empty but nothing valid: fail closed for mapped service routes.
        return False
    return service in allowed


def assert_service_route_allowed(creds: Any, path: str) -> None:
    """Raise PermissionError when a service-restricted account is denied ``path``."""
    if creds is None:
        return
    if not isinstance(creds, dict):
        return
    # Admins are never restricted by delegated service permissions.
    if bool(creds.get("is_admin")):
        return
    service_access = creds.get("service_access")
    if not service_route_allowed_explicit(path, service_access):
        service = service_for_path(path) or "services.unknown"
        raise PermissionError(f"Account is not permitted to access {service}")
