# services/identity/oauth.py
"""OAuth2 authorization-code + PKCE, so Jarvis is its own identity provider.

The unified login (docs/UNIFIED_LOGIN.md): a household client (HomeHub,
Alpaca, Curator, the Jarvis UI itself) sends the browser to the UI's
``/oauth/authorize`` page. That page uses the already-signed-in browser's API
key to buy a **short-lived, single-use authorization code** here, bound to a
PKCE S256 challenge the client generated. The client exchanges code + its own
verifier at ``/api/oauth/token`` for a 15-minute access token (a signed JWT),
and reads who the user is at ``/api/oauth/userinfo``.

What this module deliberately never does:

* hand out a long-lived API key. The key stays in the browser; a client gets
  a code it can trade once, then a token that dies in fifteen minutes.
* keep a client secret. Every client here is public (a browser app, a CLI, a
  companion hub) and proves possession of the flow with PKCE, so the registry
  holds no secret to commit or leak.
* accept ``plain`` PKCE or a missing challenge: every client must use S256.

The client registry is configuration, not code: ``OAUTH_CLIENTS_JSON`` (an
environment variable) or the ``oauth_clients`` GlobalSetting replaces the
built-in defaults entirely. The defaults name the household's clients and the
addresses they are expected to call back to; no secret is in any of them.

The access-token signing secret comes from ``OAUTH_TOKEN_SECRET`` when set,
and is otherwise generated once and persisted in the ``oauth_token_secret``
GlobalSetting so tokens survive a restart. There is no hardcoded key anywhere.

The JWT is HS256, signed and verified here with the standard library: this
service has no JWT dependency and should not grow one for forty lines.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from typing import Any
from urllib.parse import urlparse

from sqlmodel import Session, select

from services.identity.models import GlobalSetting

log = logging.getLogger("identity.oauth")

#: An authorization code lives this long and works exactly once.
CODE_TTL_S = 60
#: An access token (a signed JWT) lives this long. Short on purpose: it is the
#: result of a sign-in exchange, not a session. Nothing here issues anything
#: long-lived.
ACCESS_TOKEN_TTL_S = 900
#: The ``iss`` claim, and what ``/api/oauth/userinfo`` checks it against.
ISSUER = "jarvis-identity"
#: Hosts that mean "this machine" for the RFC 8252 loopback redirect rule.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class OAuthError(Exception):
    """A refused exchange: ``code`` is the OAuth error, ``status`` the HTTP status."""

    def __init__(self, code: str, description: str | None = None, status: int = 400) -> None:
        super().__init__(description or code)
        self.code = code
        self.description = description
        self.status = status


# -- the client registry -----------------------------------------------------------------

def default_clients() -> dict[str, dict[str, Any]]:
    """The household's clients, built from configuration — never from a secret.

    These are public PKCE clients: an entry is a name and the exact addresses
    it may be sent back to. ``OAUTH_CLIENTS_JSON`` / the ``oauth_clients``
    setting replace this dict entirely (see :func:`load_clients`).
    """
    clients: dict[str, dict[str, Any]] = {
        "homehub": {
            "name": "HomeHub (Home Assistant companion)",
            "redirect_uris": [
                "http://homehub:8123/auth/sso/callback",
                "http://127.0.0.1:8123/auth/sso/callback",
            ],
        },
        "alpaca": {"name": "Alpaca", "redirect_uris": ["http://127.0.0.1/oauth/callback"]},
        "curator": {"name": "Curator", "redirect_uris": ["http://127.0.0.1/oauth/callback"]},
        "jarvis_ui": {"name": "Jarvis UI", "redirect_uris": []},
    }
    # HomeHub resolves its own address the same way (HOMEHUB_EXTERNAL_URL, else
    # the execution host's LAN address, else loopback); register the LAN one so
    # the default flow works without editing the registry.
    host = (os.getenv("EXECUTION_EXTERNAL_HOST") or "").strip()
    if host:
        port = (os.getenv("HOMEHUB_PORT") or "8123").strip() or "8123"
        clients["homehub"]["redirect_uris"].append(f"http://{host}:{port}/auth/sso/callback")
    ui_url = (os.getenv("JARVIS_UI_URL") or "").strip().rstrip("/")
    if ui_url:
        clients["jarvis_ui"]["redirect_uris"] = [f"{ui_url}/oauth/callback"]
    return clients


def load_clients(session: Session) -> tuple[dict[str, dict[str, Any]], str]:
    """The registry, and where it came from.

    Precedence, logged by the caller: ``OAUTH_CLIENTS_JSON`` first, then the
    ``oauth_clients`` GlobalSetting, then the built-in defaults. A registry
    that is present but malformed is a server error naming the problem — never
    a silent fall back to defaults, which would hide a misconfiguration.
    """
    raw = (os.getenv("OAUTH_CLIENTS_JSON") or "").strip()
    source = "OAUTH_CLIENTS_JSON"
    if not raw:
        row = session.exec(select(GlobalSetting).where(GlobalSetting.key == "oauth_clients")).first()
        raw = (row.value or "").strip() if row is not None else ""
        source = "oauth_clients setting"
    if not raw:
        return default_clients(), "built-in defaults"
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise OAuthError(
            "server_error",
            f"The OAuth client registry ({source}) is not valid JSON: {exc}. "
            "Fix OAUTH_CLIENTS_JSON or the oauth_clients setting (see docs/UNIFIED_LOGIN.md).",
            status=500,
        ) from exc
    if not isinstance(parsed, dict) or not parsed:
        raise OAuthError(
            "server_error",
            f"The OAuth client registry ({source}) must be a non-empty JSON object "
            '{ "client_id": {"name": ..., "redirect_uris": [...] } } (see docs/UNIFIED_LOGIN.md).',
            status=500,
        )
    clients: dict[str, dict[str, Any]] = {}
    for client_id, entry in parsed.items():
        if not isinstance(entry, dict):
            raise OAuthError("server_error", f"OAuth client {client_id!r} in {source} must be an object.", status=500)
        uris = entry.get("redirect_uris")
        if not isinstance(uris, list) or not uris or not all(isinstance(u, str) and u.strip() for u in uris):
            raise OAuthError(
                "server_error",
                f"OAuth client {client_id!r} in {source} needs a non-empty list of redirect_uris.",
                status=500,
            )
        clients[str(client_id)] = {"name": str(entry.get("name") or client_id), "redirect_uris": [str(u) for u in uris]}
    return clients, source


def match_redirect_uri(registered: list[str], redirect_uri: str) -> bool:
    """Is ``redirect_uri`` one this client may be sent back to?

    Exact string match first — that is the rule. Two documented exceptions,
    both narrow:

    * a registered entry ending in ``*`` is a prefix match (an operator who
      wants to allow a range of addresses writes the prefix themselves);
    * RFC 8252 §7.3: a *loopback* registration written without a port accepts
      any port, because a CLI on the machine cannot know its own ephemeral
      port in advance. Scheme, host and path must still match exactly.
    """
    if not redirect_uri:
        return False
    try:
        parts = urlparse(redirect_uri)
        _ = parts.port  # a malformed port raises here
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    if parts.fragment or parts.username is not None or parts.password is not None:
        return False
    for entry in registered:
        if entry == redirect_uri:
            return True
        if entry.endswith("*") and redirect_uri.startswith(entry[:-1]):
            return True
        try:
            reg = urlparse(entry)
            _ = reg.port
        except ValueError:
            continue
        if (reg.port is None and (reg.hostname or "").lower() in _LOOPBACK_HOSTS
                and reg.scheme == parts.scheme
                and (reg.hostname or "").lower() == (parts.hostname or "").lower()
                and (reg.path or "/") == (parts.path or "/")):
            return True
    return False


# -- PKCE (RFC 7636, S256 only) ------------------------------------------------------------

def verify_challenge_shape(challenge: str) -> bool:
    """A base64url S256 challenge: 43-128 characters, no padding."""
    return bool(challenge) and 43 <= len(challenge) <= 128 and all(
        c.isalnum() or c in "-_" for c in challenge
    )


def verify_pkce_s256(verifier: str, challenge: str) -> bool:
    """Does ``verifier`` hash (S256) to ``challenge``? Timing-safe."""
    if not verifier or not (43 <= len(verifier) <= 128):
        return False
    try:
        digest = hashlib.sha256(verifier.encode("ascii", "ignore")).digest()
    except UnicodeEncodeError:
        return False
    computed = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return hmac.compare_digest(computed, challenge)


# -- authorization codes -------------------------------------------------------------------

class CodeStore:
    """In-memory single-use codes.

    One household, one server: a restart forgetting an unexchanged code costs
    a retried sign-in, which is the correct failure. Codes are 256-bit random;
    a code presented to the wrong client is burned, not returned.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        # code -> (client_id, user_id, challenge, created monotonic)
        self._codes: dict[str, tuple[str, str, str | None, float]] = {}

    def issue(self, client_id: str, user_id: str, challenge: str | None) -> str:
        code = secrets.token_urlsafe(32)
        with self._lock:
            self._prune()
            self._codes[code] = (client_id, user_id, challenge, time.monotonic())
        return code

    def redeem(self, code: str, client_id: str) -> tuple[str, str | None]:
        """(user_id, challenge) for a valid code, or :class:`OAuthError`.

        The code is removed whatever the outcome — single use, even when the
        client_id does not match, so a code cannot be probed across clients.
        """
        with self._lock:
            self._prune()
            entry = self._codes.pop(code, None)
        if entry is None:
            raise OAuthError("invalid_grant", "Invalid or already used authorization code")
        stored_client, user_id, challenge, _created = entry
        if stored_client != client_id:
            raise OAuthError("invalid_grant", "Invalid or already used authorization code")
        return user_id, challenge

    def _prune(self) -> None:
        now = time.monotonic()
        for code in [c for c, v in self._codes.items() if now - v[3] > CODE_TTL_S]:
            self._codes.pop(code, None)


# -- HS256 JWT, hand-rolled ------------------------------------------------------------------

def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_jwt(claims: dict[str, Any], secret: str) -> str:
    header = _b64url(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url(json.dumps(claims, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header}.{payload}".encode("ascii")
    signature = _b64url(hmac.new(secret.encode("utf-8"), signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"


def verify_jwt(token: str, secret: str) -> dict[str, Any]:
    """Claims of a token signed by ``secret``, or :class:`OAuthError` (401).

    HS256 only: ``alg: none``, a different algorithm, a bad signature, an
    expired token and a foreign issuer are all refused the same way.
    """
    try:
        header_b64, payload_b64, signature_b64 = str(token).split(".")
    except (AttributeError, ValueError):
        raise OAuthError("invalid_token", "Malformed token", status=401) from None
    try:
        header = json.loads(_b64url_decode(header_b64))
        if not isinstance(header, dict) or header.get("alg") != "HS256":
            raise OAuthError("invalid_token", "Unsupported token algorithm", status=401)
        expected = _b64url(
            hmac.new(secret.encode("utf-8"), f"{header_b64}.{payload_b64}".encode("ascii"), hashlib.sha256).digest()
        )
        if not hmac.compare_digest(expected, signature_b64):
            raise OAuthError("invalid_token", "Token signature does not match", status=401)
        claims = json.loads(_b64url_decode(payload_b64))
        if not isinstance(claims, dict):
            raise OAuthError("invalid_token", "Malformed token", status=401)
        if float(claims.get("exp") or 0) < time.time():
            raise OAuthError("invalid_token", "Token has expired", status=401)
        if claims.get("iss") != ISSUER:
            raise OAuthError("invalid_token", "Token was not issued by this server", status=401)
        return claims
    except OAuthError:
        raise
    except (ValueError, TypeError, UnicodeDecodeError):
        raise OAuthError("invalid_token", "Malformed token", status=401) from None


# -- the signing secret -------------------------------------------------------------------------

_SECRET_SETTING = "oauth_token_secret"


def token_secret(session: Session) -> str:
    """The HS256 signing secret, and where it came from (logged).

    ``OAUTH_TOKEN_SECRET`` when set (at least 32 characters — a short one is
    an error, not something to paper over), else a secret generated once and
    persisted in the ``oauth_token_secret`` setting so tokens survive a
    restart. Never a value from source.
    """
    env = (os.getenv("OAUTH_TOKEN_SECRET") or "").strip()
    if env:
        if len(env) < 32:
            raise OAuthError(
                "server_error",
                "OAUTH_TOKEN_SECRET is set but shorter than 32 characters. "
                "Set a longer secret, or unset it to let Identity generate and store one.",
                status=500,
            )
        log.info("oauth: access-token signing secret resolved from OAUTH_TOKEN_SECRET")
        return env
    row = session.exec(select(GlobalSetting).where(GlobalSetting.key == _SECRET_SETTING)).first()
    if row is not None and (row.value or "").strip():
        return row.value.strip()
    generated = secrets.token_hex(32)
    session.add(GlobalSetting(
        key=_SECRET_SETTING,
        value=generated,
        description="Generated OAuth2 access-token signing secret (HS256). Replace with OAUTH_TOKEN_SECRET to control it.",
    ))
    session.commit()
    log.info("oauth: generated an access-token signing secret and stored it in the oauth_token_secret setting")
    return generated
