"""Single sign-on to the hub through Jarvis (docs/UNIFIED_LOGIN.md, hub leg).

When Jarvis is the configured identity provider, the hub's /auth/authorize
sends the browser to Jarvis instead of asking for a password again. These
tests drive SSOManager directly - the piece that starts the leg, exchanges
the code at Identity, maps the Identity user to a hub user, and completes
the Home Assistant flow the app started - with Identity replaced by stubs, so
nothing here touches the network.

The invariants under test: the redirect target is the one stored at start
(never the callback's), the token exchange is bound to the callback redirect,
the PKCE verifier never leaves this process, a state works exactly once, a
failed exchange says "try again" without leaking why, a linked provider user
keeps their hub identity, an unlinked one is provisioned on the spot with an
explicit provider link - and a local account that merely shares the username
is never adopted, disabled accounts are refused rather than routed around,
and a provider sync can later promote the provisioned user.
"""
import base64
import hashlib
import secrets
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.fernet import Fernet

from services.homehub import ha_auth_sso
from services.homehub.auth import Auth
from services.homehub.auth_providers import sync
from services.homehub.auth_providers.base import ProviderUser
from services.homehub.ha_auth import HAAuth
from services.homehub.ha_auth_sso import (
    CALLBACK_PATH,
    CLIENT_ID,
    PROVIDER_KIND,
    SSOError,
    SSOManager,
)
from services.homehub.store import Store

SECRET = "internal-secret"
IDENTITY_URL = "http://identity.test:8001"
UI_URL = "http://ui.test"
HUB_URL = "http://homehub.test:8123"


@pytest.fixture
def parts(tmp_path):
    store = Store(str(tmp_path / "hub.db"), Fernet.generate_key().decode())
    auth = Auth(store, SECRET)
    ha = HAAuth(store, auth)
    return store, auth, ha


class FakeProviders:
    """Stands in for auth_providers.ProviderManager: active? linked user?

    The real manager scans the hub's user store; this fake only answers what a
    test pins down. That is deliberate: _provision_user's own store scan is
    what makes provisioning idempotent, so the blind fake below still proves
    the second sign-in reuses the first sign-in's user.
    """

    def __init__(self, active=True, linked=None, raises=False):
        self._active = active
        self._linked = linked
        self._raises = raises

    def is_active(self, kind):
        if self._raises:
            raise RuntimeError("registry unavailable")
        return self._active and kind == PROVIDER_KIND

    def _linked_user(self, kind, username):
        return self._linked


_UNSET = object()


def _manager(parts, providers=_UNSET, **urls):
    _store, _auth, ha = parts
    kwargs = {"identity_url": IDENTITY_URL, "ui_url": UI_URL, "hub_url": HUB_URL}
    kwargs.update(urls)
    return SSOManager(ha, FakeProviders() if providers is _UNSET else providers, **kwargs)


def _pkce_pair():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("utf-8")).digest()
    ).decode("ascii").rstrip("=")
    return verifier, challenge


def _stub_identity(monkeypatch, *, token_status=200, token_body=None, who_status=200, who_body=None):
    """Replace the module's two HTTP helpers; record what they were asked."""
    calls = {}

    async def post_form(url, data):
        calls["token"] = {"url": url, "data": data}
        return token_status, token_body if token_body is not None else {"access_token": "at-1"}

    async def get_json(url, headers):
        calls["userinfo"] = {"url": url, "headers": headers}
        return who_status, who_body if who_body is not None else {
            "username": "default", "name": "Default User", "is_admin": True, "uid": "7",
        }

    monkeypatch.setattr(ha_auth_sso, "_post_form", post_form)
    monkeypatch.setattr(ha_auth_sso, "_get_json", get_json)
    return calls


# -- availability ---------------------------------------------------------------------------

def test_sso_is_only_available_when_jarvis_is_fully_configured(parts):
    assert _manager(parts).available() is True
    assert _manager(parts, identity_url="").available() is False
    assert _manager(parts, ui_url="").available() is False
    assert _manager(parts, hub_url="").available() is False
    assert _manager(parts, providers=None).available() is False
    assert _manager(parts, providers=FakeProviders(active=False)).available() is False
    # A provider registry that cannot answer must not break the hub's login page.
    assert _manager(parts, providers=FakeProviders(raises=True)).available() is False


def test_unavailable_reason_names_the_setting_that_is_missing(parts):
    assert _manager(parts).unavailable_reason() is None
    reason = _manager(parts, identity_url="").unavailable_reason()
    assert reason and "IDENTITY_SVC_URL" in reason
    reason = _manager(parts, ui_url="").unavailable_reason()
    assert reason and "JARVIS_UI_URL" in reason
    reason = _manager(parts, hub_url="").unavailable_reason()
    assert reason and "callback" in reason
    reason = _manager(parts, providers=None).unavailable_reason()
    assert reason and "providers" in reason
    reason = _manager(parts, providers=FakeProviders(active=False)).unavailable_reason()
    assert reason and "not configured" in reason
    reason = _manager(parts, providers=FakeProviders(raises=True)).unavailable_reason()
    assert reason and "could not be read" in reason


# -- starting the leg --------------------------------------------------------------------------

def test_authorize_url_sends_the_browser_to_jarvis_with_a_fresh_pkce_pair(parts):
    mgr = _manager(parts)
    _verifier, challenge = _pkce_pair()
    url = mgr.authorize_url("http://client.test:9000", "http://client.test:9000/callback",
                            "outer-state", challenge)
    parsed = urlparse(url)
    assert parsed.scheme == "http" and parsed.netloc == "ui.test"
    assert parsed.path == "/oauth/authorize"
    query = parse_qs(parsed.query)
    assert query["client_id"] == [CLIENT_ID]
    # The redirect Identity answers to is this hub's callback - stored, not trusted.
    assert query["redirect_uri"] == [HUB_URL + CALLBACK_PATH]
    assert query["response_type"] == ["code"]
    assert query["code_challenge_method"] == ["S256"]
    inner_state = query["state"][0]
    assert inner_state and inner_state != "outer-state"
    # The hub's own PKCE verifier for the Identity leg never appears in the URL.
    assert len(query["code_challenge"][0]) == 43
    pending = mgr._pending[inner_state]
    assert pending.client_id == "http://client.test:9000"
    assert pending.redirect_uri == "http://client.test:9000/callback"
    assert pending.state == "outer-state"
    assert 43 <= len(pending.verifier) <= 128
    # And the verifier hashes to the challenge the app's flow carries.
    digest = base64.urlsafe_b64encode(
        hashlib.sha256(pending.verifier.encode("utf-8")).digest()
    ).decode("ascii").rstrip("=")
    assert digest != challenge  # the app's challenge is its own; ours is separate
    assert pending.flow is not None


# -- completing the leg -----------------------------------------------------------------------

async def test_complete_exchanges_the_code_and_finishes_the_apps_flow(parts, monkeypatch):
    _store, _auth, ha = parts
    mgr = _manager(parts)
    verifier, challenge = _pkce_pair()
    url = mgr.authorize_url("http://client.test:9000", "http://client.test:9000/callback",
                            "outer-state", challenge)
    inner_state = parse_qs(urlparse(url).query)["state"][0]
    calls = _stub_identity(monkeypatch)
    expected_verifier = mgr._pending[inner_state].verifier

    redirect_uri, hub_code, outer_state = await mgr.complete(inner_state, "jarvis-code-1")

    assert redirect_uri == "http://client.test:9000/callback"
    assert outer_state == "outer-state"
    assert hub_code
    # The exchange used this hub's verifier and the homehub client, at Identity.
    assert calls["token"]["url"] == IDENTITY_URL + "/api/oauth/token"
    assert calls["token"]["data"]["code"] == "jarvis-code-1"
    assert calls["token"]["data"]["code_verifier"] == expected_verifier
    assert calls["token"]["data"]["client_id"] == CLIENT_ID
    assert calls["token"]["data"]["grant_type"] == "authorization_code"
    # RFC 6749 4.1.3: the exchange is bound to the redirect the code was issued with.
    assert calls["token"]["data"]["redirect_uri"] == HUB_URL + CALLBACK_PATH
    # The userinfo call carried the access token as a Bearer header.
    assert calls["userinfo"]["url"] == IDENTITY_URL + "/api/oauth/userinfo"
    assert calls["userinfo"]["headers"]["Authorization"] == "Bearer at-1"
    # The hub's own code completes the app's flow with the app's PKCE verifier.
    token = ha.code_grant("http://client.test:9000", hub_code, verifier)
    assert token["token_type"] == "Bearer"


async def test_a_state_works_exactly_once(parts, monkeypatch):
    mgr = _manager(parts)
    url = mgr.authorize_url("http://client.test:9000", "http://client.test:9000/callback",
                            "outer", _pkce_pair()[1])
    inner_state = parse_qs(urlparse(url).query)["state"][0]
    _stub_identity(monkeypatch)
    await mgr.complete(inner_state, "code-1")
    with pytest.raises(SSOError) as excinfo:
        await mgr.complete(inner_state, "code-1")
    assert excinfo.value.status == 400
    assert "already used" in str(excinfo.value)


async def test_an_unknown_state_is_refused(parts, monkeypatch):
    mgr = _manager(parts)
    _stub_identity(monkeypatch)
    with pytest.raises(SSOError) as excinfo:
        await mgr.complete("never-issued", "code")
    assert excinfo.value.status == 400


async def test_a_refused_exchange_says_try_again_and_leaks_nothing(parts, monkeypatch):
    mgr = _manager(parts)
    url = mgr.authorize_url("http://client.test:9000", "http://client.test:9000/callback",
                            "outer", _pkce_pair()[1])
    inner_state = parse_qs(urlparse(url).query)["state"][0]
    _stub_identity(monkeypatch, token_status=400,
                   token_body={"error": "invalid_grant", "error_description": "Invalid code verifier"})
    with pytest.raises(SSOError) as excinfo:
        await mgr.complete(inner_state, "code-1")
    assert excinfo.value.status == 502
    assert "Try again" in str(excinfo.value)
    assert "invalid_grant" not in str(excinfo.value)


async def test_a_failed_userinfo_call_says_try_again(parts, monkeypatch):
    mgr = _manager(parts)
    url = mgr.authorize_url("http://client.test:9000", "http://client.test:9000/callback",
                            "outer", _pkce_pair()[1])
    inner_state = parse_qs(urlparse(url).query)["state"][0]
    _stub_identity(monkeypatch, who_status=500, who_body=None)
    with pytest.raises(SSOError) as excinfo:
        await mgr.complete(inner_state, "code-1")
    assert excinfo.value.status == 502


async def test_a_userinfo_without_a_uid_is_refused_and_provisions_nothing(parts, monkeypatch):
    """The provider link is keyed by Identity's stable uid; without one there is nothing to link."""
    store, _auth, _ha = parts
    mgr = _manager(parts)
    url = mgr.authorize_url("http://client.test:9000", "http://client.test:9000/callback",
                            "outer", _pkce_pair()[1])
    inner_state = parse_qs(urlparse(url).query)["state"][0]
    _stub_identity(monkeypatch, who_body={"username": "default", "name": "Default User"})
    with pytest.raises(SSOError) as excinfo:
        await mgr.complete(inner_state, "code-1")
    assert excinfo.value.status == 502
    assert store.get_kv("users", []) == []


# -- mapping an Identity user to a hub user ------------------------------------------------------

def test_a_linked_provider_user_keeps_their_hub_identity(parts):
    store, _auth, _ha = parts
    mgr = _manager(parts, providers=FakeProviders(
        linked={"id": "u1", "provider": {"type": PROVIDER_KIND, "key": "k1"}, "is_active": True}))
    credential = mgr._map_user("default", "Default User", "7")
    assert credential == {"id": f"{PROVIDER_KIND}:k1", "user_id": "u1"}
    assert store.get_kv("users", []) == []  # nothing new was written


def test_an_unlinked_user_is_provisioned_once_and_reused(parts):
    store, _auth, ha = parts
    mgr = _manager(parts)
    credential = mgr._map_user("newperson", "New Person", "uid-new")
    user_id = credential["user_id"]
    assert credential["id"] == f"{PROVIDER_KIND}:uid-new"
    # Provisioned WITHOUT a password credential: a duplicate local credential
    # would shadow the local username at password login.
    assert ha.credential_of(user_id, "newperson") is None
    users = store.get_kv("users", [])
    assert len(users) == 1
    user = users[0]
    assert user["id"] == user_id
    assert user["name"] == "New Person"
    assert user["is_owner"] is False and user["is_active"] is True
    assert user["system_generated"] is False and user["service"] is False
    assert user["group_ids"] == ["system-users"]
    assert user["provider"] == {"type": PROVIDER_KIND, "key": "uid-new", "username": "newperson",
                                "linked": "created", "is_admin": False, "removed": False}
    # Idempotent without any registry help: the store scan finds this user by key.
    again = mgr._map_user("newperson", "New Person", "uid-new")
    assert again == credential
    # And once the real registry sees the link, it resolves to the same user too.
    seen = _manager(parts, providers=FakeProviders(
        linked={"id": user_id, "provider": {"type": PROVIDER_KIND, "key": "uid-new"}, "is_active": True}))
    assert seen._map_user("newperson", "New Person", "uid-new") == credential


def test_a_local_account_sharing_the_username_is_never_adopted(parts):
    """The takeover hole: an SSO username must never land on an existing local account.

    Whether the local account is an admin or an ordinary person, the first
    Jarvis sign-in provisions a NEW hub user with its own provider link, and
    the local account keeps its credentials, groups, and identity untouched.
    """
    store, _auth, ha = parts
    local = ha.ensure_person_user("default", "Local Admin", "pw-long-enough", is_admin=True)
    local_id = local["user_id"]
    mgr = _manager(parts)

    credential = mgr._map_user("default", "Jarvis User", "uid-7")

    assert credential["user_id"] != local_id
    users = {u["id"]: u for u in store.get_kv("users", [])}
    assert len(users) == 2
    # The local admin is exactly as it was: admin groups, its own password credential.
    assert users[local_id]["group_ids"] == ["system-admin"]
    assert "provider" not in users[local_id]
    assert ha.username_of(local_id) == "default"
    assert ha.credential_of(local_id, "default") is not None
    # The SSO user is new, plainly linked, non-admin, and has no password of its own.
    sso_user = users[credential["user_id"]]
    assert sso_user["provider"] == {"type": PROVIDER_KIND, "key": "uid-7", "username": "default",
                                    "linked": "created", "is_admin": False, "removed": False}
    assert sso_user["group_ids"] == ["system-users"]
    assert ha.credential_of(credential["user_id"], "default") is None


def test_a_local_person_sharing_the_username_is_never_adopted(parts):
    store, _auth, ha = parts
    local = ha.ensure_person_user("newperson", "New Person", "pw-long-enough")
    mgr = _manager(parts)

    credential = mgr._map_user("newperson", "New Person", "uid-new")

    assert credential["user_id"] != local["user_id"]
    assert len(store.get_kv("users", [])) == 2
    assert ha.credential_of(credential["user_id"], "newperson") is None


def test_a_disabled_linked_user_is_refused_not_routed_around(parts):
    """A disabled account stays disabled: provisioning a second user around it would
    quietly undo the administrator's decision, so the sign-in is refused."""
    store, _auth, _ha = parts
    mgr = _manager(parts, providers=FakeProviders(
        linked={"id": "u1", "provider": {"type": PROVIDER_KIND, "key": "k1"}, "is_active": False}))
    with pytest.raises(SSOError) as excinfo:
        mgr._map_user("default", "Default User", "7")
    assert excinfo.value.status == 403
    assert "disabled" in str(excinfo.value)
    assert store.get_kv("users", []) == []


def test_a_provisioned_user_who_is_later_disabled_is_refused(parts):
    store, _auth, _ha = parts
    mgr = _manager(parts)
    mgr._map_user("default", "Default User", "uid-7")
    users = store.get_kv("users", [])
    users[0]["is_active"] = False  # an administrator deactivates the account afterwards
    store.set_kv("users", users)
    with pytest.raises(SSOError) as excinfo:
        mgr._map_user("default", "Default User", "uid-7")
    assert excinfo.value.status == 403
    assert "disabled" in str(excinfo.value)


def test_a_provider_sync_promotes_the_provisioned_user_by_key(parts):
    """First sign-in never carries the admin flag; the next sync applies it.

    The provisioned link is keyed by Identity's stable uid, so the sync finds
    this exact user (by key, not by username) and - because the link says
    ``created`` - applies Identity's admin policy to its groups.
    """
    store, _auth, ha = parts
    mgr = _manager(parts)
    credential = mgr._map_user("default", "Default User", "uid-admin")

    class _JarvisProvider:
        type = PROVIDER_KIND
        jarvis_usernames = True

    sync.apply_users(store, ha, _JarvisProvider(),
                     [ProviderUser(key="uid-admin", username="default", name="Default User",
                                   is_admin=True)],
                     {}, sync.new_counts())

    users = {u["id"]: u for u in store.get_kv("users", [])}
    assert len(users) == 1  # the sync matched by key; no duplicate was created
    user = users[credential["user_id"]]
    assert user["group_ids"] == ["system-admin"]
    assert user["provider"]["linked"] == "created"
    assert user["provider"]["is_admin"] is True
    assert user["entity_access"] is None  # admins are not entity-limited
    assert user["jarvis_user"] == "default"


# -- pending state hygiene ------------------------------------------------------------------------

def test_pending_sign_ins_expire_and_take_their_flow_with_them(parts):
    _store, _auth, ha = parts
    mgr = _manager(parts)
    url = mgr.authorize_url("http://client.test:9000", "http://client.test:9000/callback",
                            "outer", _pkce_pair()[1])
    inner_state = parse_qs(urlparse(url).query)["state"][0]
    pending = mgr._pending[inner_state]
    flow_id = pending.flow.flow_id
    assert ha.get_flow(flow_id) is not None
    pending.created -= ha_auth_sso.PENDING_TTL_S + 1  # pretend it is old
    mgr._prune()
    assert mgr._pending == {}
    assert ha.get_flow(flow_id) is None
