# services/hub_url.py
"""The one place that decides how HomeHub's own address is written.

Both sides of the unified login (docs/UNIFIED_LOGIN.md) must agree on it:
Identity registers HomeHub's OAuth callback redirects
(services/identity/oauth.py), and HomeHub tells the browser where to come back
to (services/homehub/service_logins_api.py, services/homehub/ha_auth_sso.py).
Deriving the address twice is how a redirect URI that was never registered
gets handed out, and sign-in silently breaks — so both sides import this
module instead.
"""
from __future__ import annotations

import os


def runtime_str(name: str) -> str:
    """A setting from Identity-loaded runtime config, falling back to the environment."""
    import sys

    cfg = sys.modules.get("services.config")
    runtime_fn = getattr(cfg, "runtime_value", None) if cfg is not None else None
    if callable(runtime_fn):
        return runtime_fn(name, name, "")
    return (os.getenv(name) or "").strip()


def default_hub_url() -> str:
    """Where the household reaches HomeHub, in one canonical address.

    Prefers an address other machines can reach, so the address handed to
    Music Assistant also works as the origin of its browser sign-in: the
    configured external hub URL first, then the execution host's LAN address.
    Only when neither is set does it fall back to ``HOMEHUB_LOCAL_URL``, and
    last of all to the loopback address, which only a service on this very
    host can use.
    """
    port = (os.getenv("HOMEHUB_PORT") or "").strip() or "8123"
    explicit = runtime_str("HOMEHUB_EXTERNAL_URL")
    if explicit:
        return explicit.rstrip("/")
    host = runtime_str("EXECUTION_EXTERNAL_HOST")
    if host:
        return f"http://{host}:{port}"
    local = runtime_str("HOMEHUB_LOCAL_URL")
    if local:
        return local.rstrip("/")
    return f"http://127.0.0.1:{port}"
