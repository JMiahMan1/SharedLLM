# services/homehub/ha_auth_sso.py
"""Single sign-on to the hub through Jarvis - the unified login's hub leg.

When Jarvis's identity provider is configured and the Jarvis UI address is
known, ``GET /auth/authorize`` sends the browser to the Jarvis UI's
``/oauth/authorize`` page instead of showing the hub's own password form
(:mod:`services.homehub.ha_auth_api`). The person signs in to Jarvis once;
Jarvis hands the hub a short-lived authorization code (PKCE S256, the verifier
kept here in memory, never in the browser); the hub exchanges it at Identity's
token endpoint, reads the username from ``/api/oauth/userinfo``, maps it to a
hub user, and completes the Home Assistant flow the app started - so the
companion app gets its code with no second password prompt.

Guarantees this module keeps:

* No open redirect: the callback's answer goes to the redirect URI stored when
  the flow started, never to anything the callback query carries.
* No tokens in URLs or logs: the access token is used once, in memory, for the
  userinfo call; the hub's own auth code travels only in the one redirect the
  Home Assistant flow expects. Nothing secret is logged.
* No cookies and no sessions: the whole exchange lives in the browser's
  redirects and this process's memory.
* No adoption of local accounts: a first sign-in provisions a NEW hub user
  carrying an explicit provider link keyed by Identity's stable user id. A
  local person account that merely shares the username is never adopted -
  that would hand the sign-in person the local user's id, tokens, admin
  rights and devices.
* A local fallback: when Jarvis is not configured (or not the active provider),
  :meth:`SSOManager.available` is False and the hub serves its own login page,
  and local Music Assistant passwords keep working as always.
  :meth:`SSOManager.unavailable_reason` names the missing setting, so status
  reporting never leaves a disabled sign-in leg silent.

The two HTTP helpers (:func:`_post_form`, :func:`_get_json`) are module
attributes so tests replace them; nothing here reaches the network on import.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import secrets
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

import aiohttp

from services.homehub.ha_auth import HAAuth, normalize_username

log = logging.getLogger("homehub.ha_auth_sso")

#: The client_id HomeHub is registered as in Identity's OAuth registry.
CLIENT_ID = "homehub"
#: The path Identity sends the browser back to on this hub.
CALLBACK_PATH = "/auth/sso/callback"
#: The login provider kind this leg delegates to (auth_providers.manager).
PROVIDER_KIND = "jarvis_identity"
#: A pending sign-in lives this long (HA's own flow lifetime) and is single use.
PENDING_TTL_S = 600
#: Shown when the linked hub account for this Identity user is disabled: the
#: hub honours the disable instead of provisioning a second account around it.
_DISABLED_MESSAGE = "Your Jarvis account is disabled for this hub. Ask a hub administrator."


class SSOError(Exception):
    """A refused sign-in: ``description`` is safe to show the person."""

    def __init__(self, description: str, status: int = 400) -> None:
        super().__init__(description)
        self.status = status


@dataclass
class _Pending:
    """One in-flight SSO sign-in: the app's flow plus this hub's PKCE verifier."""

    client_id: str
    redirect_uri: str
    state: str | None
    flow: Any  # services.homehub.ha_auth._Flow
    verifier: str
    created: float = field(default_factory=time.monotonic)


async def _post_form(url: str, data: dict[str, str]) -> tuple[int, Any]:
    """POST a form to Identity; ``(status, parsed JSON or None)``. Replaced in tests."""
    timeout = aiohttp.ClientTimeout(total=10, connect=5)
    async with aiohttp.ClientSession(timeout=timeout) as session, session.post(url, data=data) as resp:
        try:
            body = await resp.json(content_type=None)
        except Exception:
            body = None
        return resp.status, body


async def _get_json(url: str, headers: dict[str, str]) -> tuple[int, Any]:
    """GET JSON from Identity; ``(status, parsed JSON or None)``. Replaced in tests."""
    timeout = aiohttp.ClientTimeout(total=10, connect=5)
    async with aiohttp.ClientSession(timeout=timeout) as session, session.get(url, headers=headers) as resp:
        try:
            body = await resp.json(content_type=None)
        except Exception:
            body = None
        return resp.status, body


class SSOManager:
    """The hub's side of the Jarvis sign-in, for one router's lifetime."""

    def __init__(self, ha: HAAuth, providers: Any, identity_url: str, ui_url: str, hub_url: str) -> None:
        self.ha = ha
        self.providers = providers
        self.identity_url = (identity_url or "").strip().rstrip("/")
        self.ui_url = (ui_url or "").strip().rstrip("/")
        self.hub_url = (hub_url or "").strip().rstrip("/")
        self._lock = threading.RLock()
        self._pending: dict[str, _Pending] = {}

    def available(self) -> bool:
        """May the browser be sent to Jarvis for this sign-in?

        True only when all three hold: Identity's address and the Jarvis UI's
        address are configured, and the Jarvis identity provider is configured
        and active on this hub. Otherwise the hub serves its own page.
        :meth:`unavailable_reason` names which leg is missing.
        """
        return self.unavailable_reason() is None

    def unavailable_reason(self) -> str | None:
        """Why the sign-in leg is off (``None`` when it is available).

        For status reporting only: the reason names the setting an operator
        would have to set, and never invents an address - an unset Jarvis UI
        URL means the browser would be sent somewhere unknown, so the hub
        serves its own login page instead (docs/UNIFIED_LOGIN.md).
        """
        if not self.identity_url:
            return "Identity's address is not configured on the hub (IDENTITY_SVC_URL)."
        if not self.ui_url:
            return ("The Jarvis UI address is not configured (JARVIS_UI_URL, or JARVIS_HOST as its "
                    "public address); see docs/UNIFIED_LOGIN.md.")
        if not self.hub_url:
            return ("The hub's own address could not be determined, so the sign-in callback has "
                    "nowhere to land.")
        providers = self.providers
        if providers is None:
            return "The hub's login providers are not available."
        try:
            if not providers.is_active(PROVIDER_KIND):
                return "The Jarvis identity provider is not configured or not active on this hub."
        except Exception:
            return "The hub's login providers could not be read."
        return None

    def authorize_url(self, client_id: str, redirect_uri: str, state: str | None,
                      code_challenge: str | None) -> str:
        """Start the SSO leg; returns the Jarvis UI URL to open.

        Starts the app's Home Assistant flow here (so the code the SSO leg
        produces completes the flow the app actually started), generates the
        PKCE pair for the Jarvis leg and keeps the verifier in memory, and
        stores everything under a fresh random state.
        """
        self._prune()
        verifier = secrets.token_urlsafe(48)  # 64 characters, inside RFC 7636's 43-128
        challenge = base64.urlsafe_b64encode(
            hashlib.sha256(verifier.encode("utf-8")).digest()
        ).decode("ascii").rstrip("=")
        inner_state = secrets.token_urlsafe(24)
        flow = self.ha.start_flow(client_id, redirect_uri, code_challenge)
        with self._lock:
            self._pending[inner_state] = _Pending(client_id, redirect_uri, state, flow, verifier)
        query = urlencode({
            "client_id": CLIENT_ID,
            "redirect_uri": self.hub_url + CALLBACK_PATH,
            "state": inner_state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "response_type": "code",
        })
        return f"{self.ui_url}/oauth/authorize?{query}"

    async def complete(self, state: str, code: str) -> tuple[str, str, str | None]:
        """Finish the SSO leg; returns ``(redirect_uri, hub auth code, app state)``.

        The state is popped whatever the outcome - one sign-in, one attempt.
        The redirect URI comes from what was stored at start, never from the
        callback, so a tampered query cannot turn the hub into an open redirect.
        """
        self._prune()
        with self._lock:
            pending = self._pending.pop(state, None)
        if pending is None:
            raise SSOError(
                "This sign-in link expired or was already used. Close it and start the Music Assistant "
                "sign-in again.",
                400,
            )
        if not self.identity_url:
            raise SSOError("Identity's address is not configured on the hub (IDENTITY_SVC_URL).", 500)
        status, body = await _post_form(f"{self.identity_url}/api/oauth/token", {
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": pending.verifier,
            "client_id": CLIENT_ID,
            # RFC 6749 4.1.3: the code was issued for this exact callback, so
            # the exchange must present it again - Identity refuses any other.
            "redirect_uri": self.hub_url + CALLBACK_PATH,
        })
        if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
            # The reason stays a log line; the person gets the retry advice.
            log.warning("identity refused the SSO code exchange (HTTP %s)", status)
            raise SSOError(
                "Jarvis could not complete the sign-in. Try again, or use a local Music Assistant password.",
                502,
            )
        status, who = await _get_json(
            f"{self.identity_url}/api/oauth/userinfo",
            {"Authorization": f"Bearer {body['access_token']}"},
        )
        if status != 200 or not isinstance(who, dict) or not who.get("username"):
            log.warning("identity refused the userinfo call (HTTP %s)", status)
            raise SSOError("Jarvis could not confirm who you are. Try again.", 502)
        username = normalize_username(str(who["username"]))
        uid = str(who.get("uid") or "")
        if not uid:
            # Without Identity's stable user id the hub cannot link this person
            # to a provider account, so it refuses rather than guessing.
            log.warning("identity userinfo carried no uid (HTTP %s)", status)
            raise SSOError("Jarvis could not confirm who you are. Try again.", 502)
        credential = self._map_user(username, str(who.get("name") or ""), uid)
        hub_code = self.ha.create_code(pending.flow, credential)
        log.info("SSO sign-in completed for %s (client %s)", username, pending.client_id)
        return pending.redirect_uri, hub_code, pending.state

    def _map_user(self, username: str, display_name: str, uid: str) -> dict[str, str]:
        """The hub credential for an Identity user.

        The user linked to the Jarvis identity provider when there is one (so
        an existing hub user keeps their id, tokens and settings); otherwise a
        NEW hub user provisioned with an explicit provider link keyed by
        Identity's stable user id (:meth:`_provision_user`). A local person
        account that merely shares the username is never adopted. Identity's
        admin flag is deliberately not carried over on first sign-in: the next
        provider sync matches the link by key and applies Identity's admin
        policy to the user's groups, which is where hub admins are decided.
        """
        providers = self.providers
        linked = None
        if providers is not None:
            try:
                linked = providers._linked_user(PROVIDER_KIND, username)
            except Exception:
                linked = None
        if linked:
            key = str((linked.get("provider") or {}).get("key") or "")
            if key and linked.get("id"):
                if not linked.get("is_active", True):
                    # Disabled on purpose (by Identity or by the hub): honour
                    # it instead of provisioning a second account around it.
                    raise SSOError(_DISABLED_MESSAGE, 403)
                return {"id": f"{PROVIDER_KIND}:{key}", "user_id": str(linked["id"])}
        return self._provision_user(username, display_name, uid)

    def _provision_user(self, username: str, display_name: str, uid: str) -> dict[str, str]:
        """Create (or find) the provider-linked hub user for one Identity uid.

        The user carries an explicit ``provider`` link so the next
        :mod:`services.homehub.auth_providers` sync matches it by key instead
        of hunting for a username, and so its groups follow Identity's admin
        policy from then on. No password credential is created: Jarvis is this
        account's sign-in, and a duplicate local credential under the same
        username would shadow the local account's own password login.
        Idempotent by key - a second sign-in finds the same user.
        """
        store = self.ha.store
        with self.ha._lock:
            users = store.get_kv("users", []) or []
            for user in users:
                link = user.get("provider")
                if not (isinstance(link, dict) and link.get("type") == PROVIDER_KIND):
                    continue
                if str(link.get("key") or "") != uid:
                    continue
                if user.get("is_active", True) and not link.get("removed"):
                    return {"id": f"{PROVIDER_KIND}:{uid}", "user_id": str(user["id"])}
                raise SSOError(_DISABLED_MESSAGE, 403)
            user_id = uuid.uuid4().hex
            users.append({
                "id": user_id,
                "name": str(display_name or username).strip() or username,
                "is_owner": False,
                "is_active": True,
                "system_generated": False,
                "group_ids": ["system-users"],
                "service": False,
                "provider": {
                    "type": PROVIDER_KIND,
                    "key": uid,
                    "username": username,
                    "linked": "created",
                    "is_admin": False,
                    "removed": False,
                },
            })
            store.set_kv("users", users)
        log.info("provisioned hub user %s for Jarvis identity %s", username, uid)
        return {"id": f"{PROVIDER_KIND}:{uid}", "user_id": user_id}

    def _prune(self) -> None:
        now = time.monotonic()
        with self._lock:
            for state in [s for s, p in self._pending.items() if now - p.created > PENDING_TTL_S]:
                entry = self._pending.pop(state, None)
                if entry is not None:
                    # The app's half of the flow dies with the SSO leg.
                    self.ha.drop_flow(entry.flow.flow_id)
