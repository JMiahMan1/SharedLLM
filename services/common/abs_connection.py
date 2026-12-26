"""Shared Audiobookshelf connection helpers.

Audiobookshelf's /api/me returns the user object itself (not wrapped), and
/api/authorize returns {"user": {...}, "serverSettings": {"version": ...}}.
"""

from __future__ import annotations

from typing import Any


def abs_user_from_me(data: Any) -> dict[str, Any]:
    """Return the ABS user object from a /api/me or /api/authorize response."""
    if not isinstance(data, dict):
        return {}
    # Real ABS /api/me returns the user object directly.
    if "type" in data or "username" in data:
        return data
    # Some shapes wrap the user.
    user = data.get("user")
    return user if isinstance(user, dict) else {}


def abs_is_admin(user: dict[str, Any]) -> bool:
    user_type = str(user.get("type") or "").strip().lower()
    return user_type in ("admin", "root") or user.get("isAdmin") is True


def abs_version_from_authorize(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    settings = data.get("serverSettings")
    if isinstance(settings, dict):
        version = settings.get("version")
        if version:
            return str(version)
    version = data.get("version")
    return str(version) if version else None
