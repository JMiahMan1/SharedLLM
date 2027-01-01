# services/identity/oauth.py
"""OAuth2 authorization-code + PKCE and OIDC, so Jarvis is its own identity provider.

The unified login (docs/UNIFIED_LOGIN.md): a household client (HomeHub,
Alpaca, Curator, the Jarvis UI itself, or a confidential OIDC client such as
MailCow) sends the browser to the UI's ``/oauth/authorize`` page. That page
uses the already-signed-in browser's API key to buy a **short-lived, single-use
authorization code** here, bound to a PKCE S256 challenge the client generated
(or, for a confidential client, optionally to PKCE or to client-secret
authentication). The client exchanges code (and verifier/secret) at
``/api/oauth/token`` for a 15-minute access token (a signed JWT); an OIDC
request with ``scope`` including ``openid`` also receives an ``id_token``.
The client reads who the user is at ``/api/oauth/userinfo``.

What this module deliberately never does:

* hand out a long-lived API key. The key stays in the browser; a client gets
  a code it can trade once, then a token that dies in fifteen minutes.
* keep a client secret in source or a log line. Public clients prove the flow
  with PKCE and have no secret; confidential clients come from configuration
  and authenticate over Basic or form-post client auth, compared in constant
  time.
* accept ``plain`` PKCE. PKCE is always S256 when used, and required for
  public clients.

The client registry is configuration, not code: ``OAUTH_CLIENTS_JSON`` (an
environment variable) or the ``oauth_clients`` GlobalSetting replaces the
built-in defaults entirely. The built-in defaults name the household's public
clients and the addresses they are expected to call back to; no secret is in
any of them. The OIDC issuer URL comes from ``OAUTH_ISSUER_URL`` or the
``oauth_issuer_url`` GlobalSetting - never a hardcoded host.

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
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from sqlmodel import Session, select

from services.hub_url import default_hub_url
from services.identity.models import GlobalSetting, OAuthRefreshToken

log = logging.getLogger("identity.oauth")

#: An authorization code lives this long and works exactly once.
CODE_TTL_S = 60
#: An access token (a signed JWT) lives this long. Short on purpose: it is the
#: result of a sign-in exchange, not a session. Nothing here issues anything
#: long-lived.
ACCESS_TOKEN_TTL_S = 900
#: A refresh token lives this long, then the client must sign in again. It is
#: the only credential here that outlives one exchange, so it is stored hashed,
#: single-use and rotated on every use.
REFRESH_TOKEN_TTL_S = 30 * 24 * 60 * 60
#: The access-token ``iss`` claim, kept for existing non-OIDC clients.
ISSUER = "jarvis-identity"
#: OIDC scopes this provider understands; legacy clients send no scope and keep
#: the original access-token/userinfo shape. ``mailcow_template`` is MailCow's
#: default Generic-OIDC scope: it asks userinfo for the mailbox template name.
OIDC_SCOPES = ("openid", "profile", "email", "mailcow_template")
_OIDC_SCOPE_SET = frozenset(OIDC_SCOPES)
#: Where the public OIDC issuer URL is configured (env wins over setting).
ISSUER_ENV = "OAUTH_ISSUER_URL"
ISSUER_SETTING = "oauth_issuer_url"
#: MailCow's Generic-OIDC provider asks for this scope and reads the matching
#: userinfo claim to pick a mailbox template for a newly provisioned mailbox.
MAILCOW_TEMPLATE_SCOPE = "mailcow_template"
MAILCOW_TEMPLATE_ENV = "OAUTH_MAILCOW_TEMPLATE"
MAILCOW_TEMPLATE_SETTING = "oauth_mailcow_template"
#: Documented safe default when neither the client registry nor the household
#: settings name a template. MailCow treats this as its own default template.
DEFAULT_MAILCOW_TEMPLATE = "default"
#: Hosts that mean "this machine" for the RFC 8252 loopback redirect rule.
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class OAuthError(Exception):
    """A refused exchange: ``code`` is the OAuth error, ``status`` the HTTP status."""

    def __init__(
        self,
        code: str,
        description: str | None = None,
        status: int = 400,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(description or code)
        self.code = code
        self.description = description
        self.status = status
        self.headers = headers


# -- the client registry -----------------------------------------------------------------

def default_clients() -> dict[str, dict[str, Any]]:
    """The household's clients, built from configuration - never from a secret.

    These are public PKCE clients: an entry is a name and the exact addresses
    it may be sent back to. ``OAUTH_CLIENTS_JSON`` / the ``oauth_clients``
    setting replace this dict entirely (see :func:`load_clients`).
    """
    # HomeHub resolves its own address through the one shared helper
    # (services/hub_url.py) that the hub itself uses to build its callback, so
    # the redirect registered here is always the one the hub will present - no
    # second derivation to drift out of sync (docs/UNIFIED_LOGIN.md). The
    # docker-internal and loopback addresses stay registered as well, so the
    # flow works however the browser reached the hub.
    port = (os.getenv("HOMEHUB_PORT") or "").strip() or "8123"
    hub_redirects = [
        f"http://homehub:{port}/auth/sso/callback",
        f"http://127.0.0.1:{port}/auth/sso/callback",
    ]
    hub_callback = f"{default_hub_url().rstrip('/')}/auth/sso/callback"
    if hub_callback not in hub_redirects:
        hub_redirects.append(hub_callback)
    clients: dict[str, dict[str, Any]] = {
        "homehub": {
            "name": "HomeHub (Home Assistant companion)",
            "redirect_uris": hub_redirects,
            "confidential": False,
            "pkce_required": True,
        },
        "alpaca": {
            "name": "Alpaca",
            "redirect_uris": ["http://127.0.0.1/oauth/callback"],
            "confidential": False,
            "pkce_required": True,
        },
        "curator": {
            "name": "Curator",
            "redirect_uris": ["http://127.0.0.1/oauth/callback"],
            "confidential": False,
            "pkce_required": True,
        },
        "jarvis_ui": {
            "name": "Jarvis UI",
            "redirect_uris": [],
            "confidential": False,
            "pkce_required": True,
        },
    }
    ui_url = ui_base_url()
    if ui_url:
        clients["jarvis_ui"]["redirect_uris"] = [f"{ui_url}/oauth/callback"]
    return clients


def ui_base_url() -> str:
    """Where a browser reaches the Jarvis UI, for the ``jarvis_ui`` client.

    ``JARVIS_UI_URL`` when set; otherwise ``JARVIS_HOST`` - the household's own
    public address for Jarvis, which serves the UI on the same origin. Both are
    operator configuration; nothing is guessed from a request, which would be
    an open redirect. With neither set, ``jarvis_ui`` stays registered with no
    redirects and its sign-in answers a clear "not registered" instead of
    silently pretending to work (docs/UNIFIED_LOGIN.md).
    """
    return ((os.getenv("JARVIS_UI_URL") or "").strip().rstrip("/")
            or (os.getenv("JARVIS_HOST") or "").strip().rstrip("/"))


def load_clients(session: Session) -> tuple[dict[str, dict[str, Any]], str]:
    """The registry, and where it came from.

    Precedence, logged by the caller: ``OAUTH_CLIENTS_JSON`` first, then the
    ``oauth_clients`` GlobalSetting, then the built-in defaults. A registry
    that is present but malformed is a server error naming the problem - never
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
        for uri in uris:
            if uri.strip().endswith("*") and not _wildcard_origin_ok(uri.strip()):
                raise OAuthError(
                    "server_error",
                    f"OAuth client {client_id!r} in {source} has an unsafe redirect_uri {uri!r}: a trailing "
                    "* may only extend the path of a complete http(s) origin (see docs/UNIFIED_LOGIN.md).",
                    status=500,
                )
        raw_secret = entry.get("client_secret")
        if raw_secret is not None and (not isinstance(raw_secret, str) or not raw_secret.strip()):
            raise OAuthError(
                "server_error",
                f"OAuth client {client_id!r} in {source} has an invalid client_secret: it must be a non-empty string.",
                status=500,
            )
        confidential_raw = entry.get("confidential")
        if confidential_raw is not None and not isinstance(confidential_raw, bool):
            raise OAuthError(
                "server_error",
                f"OAuth client {client_id!r} in {source} has a non-boolean confidential flag.",
                status=500,
            )
        confidential = confidential_raw if confidential_raw is not None else raw_secret is not None
        if confidential and raw_secret is None:
            raise OAuthError(
                "server_error",
                f"OAuth client {client_id!r} in {source} is confidential and needs a non-empty client_secret.",
                status=500,
            )
        if not confidential and raw_secret is not None:
            raise OAuthError(
                "server_error",
                f"OAuth client {client_id!r} in {source} is public but has a client_secret; "
                "mark it confidential or remove the secret.",
                status=500,
            )
        pkce_raw = entry.get("pkce_required")
        if pkce_raw is not None and not isinstance(pkce_raw, bool):
            raise OAuthError(
                "server_error",
                f"OAuth client {client_id!r} in {source} has a non-boolean pkce_required flag.",
                status=500,
            )
        if confidential:
            # Confidential clients may rely on their secret; PKCE is opt-in.
            pkce_required = bool(pkce_raw)
        else:
            if pkce_raw is False:
                raise OAuthError(
                    "server_error",
                    f"OAuth client {client_id!r} in {source} is public, so PKCE S256 is required "
                    "and pkce_required cannot be false.",
                    status=500,
                )
            pkce_required = True
        template_raw = entry.get("mailcow_template")
        if template_raw is not None and (
            not isinstance(template_raw, str)
            or not template_raw.strip()
            or len(template_raw.strip()) > 128
        ):
            raise OAuthError(
                "server_error",
                f"OAuth client {client_id!r} in {source} has an invalid mailcow_template: "
                "it must be a non-empty string of at most 128 characters.",
                status=500,
            )
        normalized: dict[str, Any] = {
            "name": str(entry.get("name") or client_id),
            "redirect_uris": [str(u) for u in uris],
            "confidential": confidential,
            "pkce_required": pkce_required,
        }
        if confidential:
            normalized["client_secret"] = raw_secret
        if template_raw is not None:
            normalized["mailcow_template"] = template_raw.strip()
        clients[str(client_id)] = normalized
    return clients, source


# -- OIDC scopes, issuer and discovery ---------------------------------------------------------

def parse_scope(raw: str | None) -> tuple[str, ...]:
    """Validated, de-duplicated OIDC scope tuple; legacy blank -> ()."""
    if raw is None:
        return ()
    if not isinstance(raw, str):
        raise OAuthError("invalid_scope", "scope must be a space-delimited string", status=400)
    text = raw.strip()
    if not text:
        return ()
    if len(text) > 2048:
        raise OAuthError("invalid_scope", "scope is too long", status=400)
    scopes: list[str] = []
    for item in text.split():
        if item not in _OIDC_SCOPE_SET:
            raise OAuthError(
                "invalid_scope",
                f"Unsupported scope {item!r}. Supported scopes: {' '.join(OIDC_SCOPES)}.",
                status=400,
            )
        if item not in scopes:
            scopes.append(item)
    return tuple(scopes)


def verify_client_secret(expected: str, provided: str) -> bool:
    """Constant-time client-secret comparison (never log either value)."""
    if not isinstance(expected, str) or not isinstance(provided, str) or not expected or not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def issuer_url(session: Session, *, for_discovery: bool = False) -> str:
    """The configured public OIDC issuer base URL (logs source only, never a secret).

    ``OAUTH_ISSUER_URL`` wins; otherwise the ``oauth_issuer_url`` GlobalSetting.
    Missing or malformed configuration is a clear 500, never a guessed host or
    fallback to some other service URL.

    When ``for_discovery=True``, returns a clear non-500 response (e.g. 503)
    for public browser probes, while token exchange and other routes that truly
    require configured OAuth still fail safely and clearly.
    """
    raw = (os.getenv(ISSUER_ENV) or "").strip()
    source = ISSUER_ENV
    if not raw:
        row = session.exec(select(GlobalSetting).where(GlobalSetting.key == ISSUER_SETTING)).first()
        raw = (row.value or "").strip() if row is not None else ""
        source = f"{ISSUER_SETTING} setting"
    if not raw:
        if for_discovery:
            # Public discovery probe: return 503 Service Unavailable with actionable detail
            raise OAuthError(
                "temporarily_unavailable",
                "The OIDC issuer URL is not configured. Jarvis Identity discovery is not available yet; "
                "set OAUTH_ISSUER_URL or the oauth_issuer_url setting to the public base URL of Jarvis Identity "
                "(see docs/UNIFIED_LOGIN.md). Public browsers will see a 503, not a 500.",
                status=503,
            )
        else:
            # Internal OAuth flow requires a configured issuer
            raise OAuthError(
                "server_error",
                "The OIDC issuer URL is not configured. Set OAUTH_ISSUER_URL or the oauth_issuer_url "
                "setting to the public base URL of Jarvis Identity (see docs/UNIFIED_LOGIN.md).",
                status=500,
            )
    try:
        parts = urlparse(raw)
        _ = parts.port
    except ValueError as exc:
        if for_discovery:
            raise OAuthError(
                "temporarily_unavailable",
                f"The OIDC issuer URL ({source}) is not a valid http(s) URL. "
                "Fix OAUTH_ISSUER_URL or the oauth_issuer_url setting (see docs/UNIFIED_LOGIN.md).",
                status=503,
            ) from exc
        raise OAuthError(
            "server_error",
            f"The OIDC issuer URL ({source}) is not a valid http(s) URL. "
            "Fix OAUTH_ISSUER_URL or the oauth_issuer_url setting (see docs/UNIFIED_LOGIN.md).",
            status=500,
        ) from exc
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or any(c.isspace() for c in raw)
    ):
        if for_discovery:
            raise OAuthError(
                "temporarily_unavailable",
                f"The OIDC issuer URL ({source}) must be an http(s) base URL with a host, no credentials, "
                "query or fragment. Fix OAUTH_ISSUER_URL or the oauth_issuer_url setting "
                "(see docs/UNIFIED_LOGIN.md).",
                status=503,
            )
        raise OAuthError(
            "server_error",
            f"The OIDC issuer URL ({source}) must be an http(s) base URL with a host, no credentials, "
            "query or fragment. Fix OAUTH_ISSUER_URL or the oauth_issuer_url setting "
            "(see docs/UNIFIED_LOGIN.md).",
            status=500,
        )
    normalized = raw.rstrip("/")
    log.info("oauth: OIDC issuer resolved from %s", source)
    return normalized


def discovery_document(session: Session, *, for_discovery: bool = False) -> dict[str, Any]:
    """Standard OIDC discovery metadata for the configured public issuer."""
    issuer = issuer_url(session, for_discovery=for_discovery)
    return {
        "issuer": issuer,
        "authorization_endpoint": f"{issuer}/oauth/authorize",
        "token_endpoint": f"{issuer}/api/oauth/token",
        "userinfo_endpoint": f"{issuer}/api/oauth/userinfo",
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "subject_types_supported": ["public"],
        "id_token_signing_alg_values_supported": ["HS256"],
        "scopes_supported": list(OIDC_SCOPES),
        "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post", "none"],
        "code_challenge_methods_supported": ["S256"],
        "claims_supported": [
            "iss", "sub", "aud", "exp", "iat", "nonce", "name",
            "preferred_username", "email", "email_verified",
            "mailcow_template",
        ],
    }


def _wildcard_origin_ok(entry: str) -> bool:
    """Is ``entry`` (a redirect ending in ``*``) a wildcard that stays inside one origin?

    A trailing ``*`` is safe only when what precedes it is a complete http(s)
    origin: ``https://hub.example.test/prefix*`` widens one known origin's
    path, while ``https://host*`` would also match ``https://host.evil`` and
    is refused here at config load (and never matches in
    :func:`match_redirect_uri`, which re-checks the origin on every call).
    """
    prefix = entry[:-1]
    try:
        parts = urlparse(prefix)
        _ = parts.port
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return False
    # A wildcard may only ever extend the path of a complete, boring origin.
    return not (
        parts.fragment
        or parts.query
        or parts.username is not None
        or parts.password is not None
    )


def match_redirect_uri(registered: list[str], redirect_uri: str) -> bool:
    """Is ``redirect_uri`` one this client may be sent back to?

    Exact string match first - that is the rule. Two documented exceptions,
    both narrow:

    * a registered entry ending in ``*`` widens only the PATH of one known
      origin: scheme, host and port must match exactly, so ``https://host*``
      can never reach ``https://host.evil``. Registry entries that would do
      so are refused at config load; this re-checks the origin on every call,
      so the built-in defaults stay safe too;
    * RFC 8252 Section 7.3: a *loopback* registration written without a port accepts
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
        if entry.endswith("*"):
            # A wildcard may only widen the PATH of one known origin - never
            # the host: "https://host*" must not match "https://host.evil".
            if _wildcard_matches(entry[:-1], parts):
                return True
            continue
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


def _effective_port(parts: Any) -> int:
    """The port a parsed URL actually uses, default ports included."""
    return parts.port if parts.port is not None else (443 if parts.scheme == "https" else 80)


def _wildcard_matches(prefix: str, parts: Any) -> bool:
    """Does the candidate ``parts`` fall under a wildcard entry's origin + path?

    ``prefix`` is everything before the registered entry's trailing ``*``. The
    candidate must be the same scheme, host and port (default ports equal),
    and its path must start with the prefix's path - so the star can only ever
    extend the path of the one origin the operator named.
    """
    try:
        reg = urlparse(prefix)
        reg_port = _effective_port(reg)
        cand_port = _effective_port(parts)
    except ValueError:
        return False
    if reg.scheme != parts.scheme or not reg.hostname or not parts.hostname:
        return False
    if reg.hostname.lower() != parts.hostname.lower():
        return False
    if reg_port != cand_port:
        return False
    return (parts.path or "/").startswith(reg.path or "")


# -- PKCE (RFC 7636, S256 only) ------------------------------------------------------------

def verify_challenge_shape(challenge: str) -> bool:
    """A base64url S256 challenge: 43-128 characters, no padding.

    Strictly ASCII: ``str.isalnum()`` is True for letters and digits of every
    alphabet, and a Unicode challenge could never have come from the base64url
    encoding RFC 7636 specifies.
    """
    return bool(challenge) and 43 <= len(challenge) <= 128 and all(
        c.isascii() and (c.isalnum() or c in "-_") for c in challenge
    )


def verify_pkce_s256(verifier: str, challenge: str) -> bool:
    """Does ``verifier`` hash (S256) to ``challenge``? Timing-safe.

    The verifier must be ASCII before hashing: dropping non-ASCII characters
    the way an error-tolerant encoding would lets a different verifier pass,
    so anything outside ASCII is refused outright.
    """
    if not verifier or not (43 <= len(verifier) <= 128) or not verifier.isascii():
        return False
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    computed = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return hmac.compare_digest(computed, challenge)


# -- authorization codes -------------------------------------------------------------------

@dataclass(frozen=True)
class AuthorizationCode:
    client_id: str
    user_id: str
    challenge: str
    redirect_uri: str
    created: float
    scopes: tuple[str, ...] = ()
    nonce: str | None = None


class CodeStore:
    """In-memory single-use codes.

    One household, one server: a restart forgetting an unexchanged code costs
    a retried sign-in, which is the correct failure. Codes are 256-bit random;
    a code presented to the wrong client - or presented without the exact
    redirect URI it was issued with - is burned, not returned.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._codes: dict[str, AuthorizationCode] = {}

    def issue(
        self,
        client_id: str,
        user_id: str,
        challenge: str,
        redirect_uri: str,
        *,
        scopes: tuple[str, ...] = (),
        nonce: str | None = None,
        require_challenge: bool = True,
    ) -> str:
        if require_challenge and not challenge:
            # Public clients (and confidential clients with pkce_required) must
            # never receive a code without a PKCE challenge.
            raise OAuthError(
                "server_error",
                "Internal error: refusing to issue a code without a PKCE challenge",
                status=500,
            )
        if challenge and not isinstance(challenge, str):
            raise OAuthError("server_error", "Internal error: invalid PKCE challenge", status=500)
        code = secrets.token_urlsafe(32)
        with self._lock:
            self._prune()
            self._codes[code] = AuthorizationCode(
                client_id=client_id,
                user_id=user_id,
                challenge=challenge or "",
                redirect_uri=redirect_uri,
                created=time.monotonic(),
                scopes=tuple(scopes),
                nonce=nonce,
            )
        return code

    def redeem_full(self, code: str, client_id: str, redirect_uri: str) -> AuthorizationCode:
        """The issued record for a valid code, or :class:`OAuthError`.

        The code is removed whatever the outcome - single use, even when the
        client_id or the redirect_uri does not match, so a code cannot be
        probed across clients or redirect targets (RFC 6749 4.1.3: the
        redirect URI the code was issued with must be presented again).
        """
        with self._lock:
            self._prune()
            entry = self._codes.pop(code, None)
        if entry is None:
            raise OAuthError("invalid_grant", "Invalid or already used authorization code")
        if entry.client_id != client_id or entry.redirect_uri != redirect_uri:
            raise OAuthError("invalid_grant", "Invalid or already used authorization code")
        return entry

    def redeem(self, code: str, client_id: str, redirect_uri: str) -> tuple[str, str]:
        """Backward-compatible ``(user_id, challenge)`` view of :meth:`redeem_full`."""
        entry = self.redeem_full(code, client_id, redirect_uri)
        return entry.user_id, entry.challenge

    def _prune(self) -> None:
        now = time.monotonic()
        for code in [c for c, v in self._codes.items() if now - v.created > CODE_TTL_S]:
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


def verify_jwt(token: str, secret: str, audience: str | None = None, issuer: str | None = None) -> dict[str, Any]:
    """Claims of a token signed by ``secret``, or :class:`OAuthError` (401).

    HS256 only: ``alg: none``, a different algorithm, a bad signature, an
    expired token, a foreign issuer and a missing audience are all refused the
    same way. When ``audience`` is given, a token issued for another client is
    refused too - the audience claim is what ties a token to the client that
    exchanged the code.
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
        if float(claims.get("exp") or 0) <= time.time():
            raise OAuthError("invalid_token", "Token has expired", status=401)
        if issuer is not None:
            allowed_issuers = {issuer}
        else:
            allowed_issuers = {ISSUER}
            configured_issuer = (os.getenv(ISSUER_ENV) or "").strip().rstrip("/")
            if configured_issuer:
                allowed_issuers.add(configured_issuer)
        if claims.get("iss") not in allowed_issuers:
            raise OAuthError("invalid_token", "Token was not issued by this server", status=401)
        aud = claims.get("aud")
        if not isinstance(aud, str) or not aud:
            raise OAuthError("invalid_token", "Token has no audience", status=401)
        if audience is not None and aud != audience:
            raise OAuthError("invalid_token", "Token was not issued for this client", status=401)
        return claims
    except OAuthError:
        raise
    except (ValueError, TypeError, UnicodeDecodeError):
        raise OAuthError("invalid_token", "Malformed token", status=401) from None


# -- the signing secret -------------------------------------------------------------------------

_SECRET_SETTING = "oauth_token_secret"

#: Guards the generate-and-persist step so two concurrent first requests cannot
#: race two different secrets into the settings table: the loser re-reads the
#: setting under the lock and finds the winner's value.
_SECRET_LOCK = threading.Lock()


def token_secret(session: Session, persist: bool = True) -> str:
    """The HS256 signing secret, and where it came from (logged).

    ``OAUTH_TOKEN_SECRET`` when set (at least 32 characters - a short one is
    an error, not something to paper over), else a secret generated once and
    persisted in the ``oauth_token_secret`` setting so tokens survive a
    restart. Never a value from source.

    ``persist=False`` is for read-only callers (userinfo on a GET): they must
    not write the settings table, so when no secret exists yet that is a
    server error naming the fix, not a silent generation.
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
    if not persist:
        raise OAuthError(
            "server_error",
            "The access-token signing secret has not been generated yet. "
            "Complete a token exchange first, or set OAUTH_TOKEN_SECRET.",
            status=500,
        )
    with _SECRET_LOCK:
        # Re-check under the lock: another request may have generated and
        # committed one while this caller waited.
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


def mailcow_template_value(session: Session, client: dict[str, Any] | None = None) -> str:
    """The mailbox template name sent as the ``mailcow_template`` claim.

    Resolution order, most specific first: the OAuth client's own
    ``mailcow_template`` entry in the client registry, then
    ``OAUTH_MAILCOW_TEMPLATE``, then the ``oauth_mailcow_template`` setting,
    then the documented safe default ``default`` (MailCow's own default
    template). Every non-default source is validated: a blank or oversized
    value is a configuration error naming the fix, never silently replaced.
    """
    if client and client.get("mailcow_template"):
        value = str(client["mailcow_template"]).strip()
        log.info("oauth: mailcow_template resolved from the %r client registry entry", client.get("name", "?"))
        return value
    env = (os.getenv(MAILCOW_TEMPLATE_ENV) or "").strip()
    if env:
        if len(env) > 128:
            raise OAuthError(
                "server_error",
                f"{MAILCOW_TEMPLATE_ENV} is longer than 128 characters. "
                "Set a MailCow mailbox template name of at most 128 characters.",
                status=500,
            )
        log.info("oauth: mailcow_template resolved from %s", MAILCOW_TEMPLATE_ENV)
        return env
    row = session.exec(
        select(GlobalSetting).where(GlobalSetting.key == MAILCOW_TEMPLATE_SETTING)
    ).first()
    if row is not None and (row.value or "").strip():
        value = row.value.strip()
        if len(value) > 128:
            raise OAuthError(
                "server_error",
                f"The {MAILCOW_TEMPLATE_SETTING} setting is longer than 128 characters. "
                "Set a MailCow mailbox template name of at most 128 characters.",
                status=500,
            )
        log.info("oauth: mailcow_template resolved from the %s setting", MAILCOW_TEMPLATE_SETTING)
        return value
    return DEFAULT_MAILCOW_TEMPLATE


def hash_refresh_token(raw: str) -> str:
    """SHA-256 hex of a refresh token; only the hash is ever stored."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def issue_refresh_token(
    session: Session,
    *,
    client_id: str,
    user_id: int,
    scopes: tuple[str, ...],
    family: str | None = None,
) -> str:
    """Mint a refresh token, store its hash, and return the raw value once."""
    now = int(time.time())
    raw = secrets.token_urlsafe(48)
    session.add(OAuthRefreshToken(
        token_hash=hash_refresh_token(raw),
        family=family or secrets.token_hex(16),
        client_id=client_id,
        user_id=user_id,
        scopes=" ".join(scopes),
        created_at=now,
        expires_at=now + REFRESH_TOKEN_TTL_S,
    ))
    return raw


def revoke_refresh_family(session: Session, family: str) -> None:
    """Revoke every token in ``family`` (reuse or expiry means sign in again)."""
    rows = session.exec(
        select(OAuthRefreshToken).where(OAuthRefreshToken.family == family)
    ).all()
    for row in rows:
        row.revoked = True
        session.add(row)


def redeem_refresh_token(
    session: Session,
    raw: str,
    client_id: str,
    *,
    requested_scopes: tuple[str, ...] | None = None,
) -> OAuthRefreshToken:
    """Burn a refresh token and return its record, or raise an OAuth error.

    Single use: a successful redemption marks the row rotated. Presenting a
    rotated, revoked or expired token revokes the whole family, so a stolen
    token cannot be replayed and a leaked one cannot outlive its first reuse.
    A token presented by a different client is refused without revoking
    anything, because that is a misconfiguration rather than a replay. A
    requested scope that exceeds the granted scope is refused with
    ``invalid_scope`` before the token is burned.
    """
    row = session.exec(
        select(OAuthRefreshToken).where(OAuthRefreshToken.token_hash == hash_refresh_token(raw))
    ).first()
    if row is None:
        raise OAuthError("invalid_grant", "Unknown refresh token.", status=400)
    if row.client_id != client_id:
        raise OAuthError("invalid_grant", "Refresh token was not issued to this client.", status=400)
    now = int(time.time())
    if row.revoked or row.rotated_at is not None:
        revoke_refresh_family(session, row.family)
        session.commit()
        log.warning("oauth: refresh token reuse detected for client %s; revoked the token family", client_id)
        raise OAuthError("invalid_grant", "Refresh token has already been used.", status=400)
    if row.expires_at <= now:
        row.revoked = True
        session.add(row)
        session.commit()
        raise OAuthError("invalid_grant", "Refresh token has expired.", status=400)
    granted = tuple((row.scopes or "").split())
    if requested_scopes is not None and not set(requested_scopes).issubset(set(granted)):
        raise OAuthError(
            "invalid_scope",
            "Requested scope exceeds the scope granted to this refresh token.",
            status=400,
        )
    row.rotated_at = now
    session.add(row)
    return row
