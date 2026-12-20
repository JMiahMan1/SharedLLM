"""OIDC and confidential-client support for Jarvis Identity.

Covers confidential client authentication (Basic and form post), OIDC
authorize parameters, id_token claims/nonce, stable sub, unique email claims,
discovery metadata, public-client PKCE regression, and safe failures for
missing/shared emails. Everything is hermetic and uses synthetic values.
"""
import base64
import hashlib
import json
import logging
import secrets

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

from services.identity import main as identity_main
from services.identity import oauth
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import GlobalSetting, User
from services.identity.seed import seed_from_env

CLIENT_ID = "homehub"
REDIRECT_URI = "http://homehub:8123/auth/sso/callback"
MAIL_CLIENT_ID = "mailcow"
MAIL_REDIRECT_URI = "https://mail.example.test/oidc/callback"
MAIL_SECRET = "mail-test-secret-0123456789abcdef"
ISSUER = "https://identity.example.test"

_test_engine = None


def _get_test_engine():
    global _test_engine
    if _test_engine is None:
        _test_engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        SQLModel.metadata.create_all(_test_engine)
    return _test_engine


@pytest.fixture(name="session")
def session_fixture():
    test_engine = _get_test_engine()
    identity_main.engine = test_engine
    with Session(test_engine) as session:
        session.exec(delete(User).where(User.username != "default"))
        for key in ("oauth_issuer_url", "oauth_clients"):
            row = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first()
            if row is not None:
                session.delete(row)
        session.commit()
        seed_from_env(session, force=True)
        admin_user = session.exec(select(User).where(User.username == "default")).first()
        admin_user.username = "default"
        admin_user.display_name = ""
        admin_user.email = None
        admin_user.is_admin = True
        session.add(admin_user)
        session.commit()
        session.refresh(admin_user)
        yield session


@pytest.fixture(name="test_client")
def test_client_fixture(session: Session):
    app.dependency_overrides[require_api_key] = lambda: session.exec(
        select(User).where(User.username == "default")
    ).first()
    app.dependency_overrides[require_internal] = lambda: True
    identity_main._OAUTH_TOKEN_FAILURES.clear()
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.pop(require_api_key, None)
    app.dependency_overrides.pop(require_internal, None)


def _pkce_pair():
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("utf-8")).digest()
    ).decode("ascii").rstrip("=")
    return verifier, challenge


def _configure_clients(monkeypatch, *, pkce_required=None, confidential=True):
    entry = {
        "name": "MailCow test client",
        "redirect_uris": [MAIL_REDIRECT_URI],
    }
    if confidential:
        entry["client_secret"] = MAIL_SECRET
    if pkce_required is not None:
        entry["pkce_required"] = pkce_required
    monkeypatch.setenv("OAUTH_CLIENTS_JSON", json.dumps({MAIL_CLIENT_ID: entry}))
    monkeypatch.setenv("OAUTH_ISSUER_URL", ISSUER)


def _authorize(client, *, client_id=MAIL_CLIENT_ID, redirect_uri=MAIL_REDIRECT_URI,
               state="st-oidc", scope=None, nonce=None, response_type="code",
               challenge=None, method="S256"):
    body = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "response_type": response_type,
    }
    if challenge is not None:
        body["code_challenge"] = challenge
        body["code_challenge_method"] = method
    if scope is not None:
        body["scope"] = scope
    if nonce is not None:
        body["nonce"] = nonce
    return client.post("/api/oauth/authorize", json=body)


def _basic_header(client_id, secret):
    raw = base64.b64encode(f"{client_id}:{secret}".encode()).decode("ascii")
    return {"Authorization": f"Basic {raw}"}


def _exchange(client, code, *, client_id=MAIL_CLIENT_ID, redirect_uri=MAIL_REDIRECT_URI,
              secret=None, headers=None, verifier=None, form_secret=True):
    data = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri,
    }
    if client_id is not None:
        data["client_id"] = client_id
    if secret is not None and form_secret:
        data["client_secret"] = secret
    if verifier is not None:
        data["code_verifier"] = verifier
    return client.post("/api/oauth/token", data=data, headers=headers or {})


def _decode(token, secret, audience, issuer=None):
    return oauth.verify_jwt(token, secret, audience=audience, issuer=issuer)


def test_confidential_oidc_basic_flow_with_optional_pkce(test_client: TestClient, session: Session, monkeypatch):
    _configure_clients(monkeypatch, pkce_required=False)
    user = session.exec(select(User).where(User.username == "default")).first()
    user.email = "alice@example.test"
    user.display_name = "Alice Example"
    session.add(user)
    session.commit()

    authorized = _authorize(test_client, scope="openid profile email", nonce="n-abc-123")
    assert authorized.status_code == 200, authorized.text
    code = authorized.json()["code"]

    exchanged = _exchange(
        test_client, code, secret=MAIL_SECRET, headers=_basic_header(MAIL_CLIENT_ID, MAIL_SECRET),
        form_secret=False,
    )
    assert exchanged.status_code == 200, exchanged.text
    body = exchanged.json()
    assert set(body) == {"access_token", "token_type", "expires_in", "id_token"}
    assert body["token_type"] == "Bearer"
    assert body["expires_in"] == oauth.ACCESS_TOKEN_TTL_S

    secret = oauth.token_secret(session)
    access = _decode(body["access_token"], secret, MAIL_CLIENT_ID)
    assert access["iss"] == oauth.ISSUER
    assert access["sub"] == str(user.id)
    assert access["uid"] == str(user.id)
    assert access["scope"] == "openid profile email"

    id_claims = _decode(body["id_token"], secret, MAIL_CLIENT_ID, issuer=ISSUER)
    assert id_claims["iss"] == ISSUER
    assert id_claims["aud"] == MAIL_CLIENT_ID
    assert id_claims["sub"] == str(user.id)
    assert id_claims["nonce"] == "n-abc-123"
    assert id_claims["email"] == "alice@example.test"
    assert id_claims["email_verified"] is True
    assert id_claims["name"] == "Alice Example"
    assert id_claims["preferred_username"] == "default"
    assert id_claims["exp"] > id_claims["iat"]

    info = test_client.get("/api/oauth/userinfo", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert info.status_code == 200, info.text
    who = info.json()
    assert who["sub"] == str(user.id)
    assert who["uid"] == str(user.id)
    assert who["username"] == "default"
    assert who["preferred_username"] == "default"
    assert who["name"] == "Alice Example"
    assert who["email"] == "alice@example.test"
    assert who["email_verified"] is True
    assert who["client_id"] == MAIL_CLIENT_ID
    assert "api_key" not in json.dumps(body) + json.dumps(who)
    assert MAIL_SECRET not in json.dumps(body) + json.dumps(who) + authorized.text


def test_oidc_sub_is_stable_across_rename_and_profile_updates(test_client: TestClient, session: Session, monkeypatch):
    _configure_clients(monkeypatch)
    user = session.exec(select(User).where(User.username == "default")).first()
    user.email = "stable@example.test"
    user.display_name = "Before Name"
    session.add(user)
    session.commit()
    original_sub = str(user.id)

    code = _authorize(test_client, scope="openid profile email").json()["code"]
    body = _exchange(test_client, code, secret=MAIL_SECRET).json()
    token_secret = oauth.token_secret(session)
    before_id = _decode(body["id_token"], token_secret, MAIL_CLIENT_ID, issuer=ISSUER)
    assert before_id["sub"] == original_sub

    try:
        user.username = "renamed-oidc-user"
        user.display_name = "After Name"
        session.add(user)
        session.commit()
        info = test_client.get("/api/oauth/userinfo", headers={"Authorization": f"Bearer {body['access_token']}"})
        assert info.status_code == 200, info.text
        who = info.json()
        assert who["sub"] == original_sub
        assert who["username"] == "renamed-oidc-user"
        assert who["preferred_username"] == "renamed-oidc-user"
        assert who["name"] == "After Name"
        assert who["email"] == "stable@example.test"

        # A fresh exchange after the rename keeps the same stable subject.
        identity_main.app.dependency_overrides[require_api_key] = lambda: user
        code2 = _authorize(test_client, scope="openid profile email").json()["code"]
        body2 = _exchange(test_client, code2, secret=MAIL_SECRET).json()
        after_id = _decode(body2["id_token"], token_secret, MAIL_CLIENT_ID, issuer=ISSUER)
        assert after_id["sub"] == original_sub
    finally:
        user.username = "default"
        user.display_name = ""
        session.add(user)
        session.commit()
        identity_main.app.dependency_overrides[require_api_key] = lambda: session.exec(
            select(User).where(User.username == "default")
        ).first()


def test_confidential_form_post_client_secret_and_refusals(test_client: TestClient, session: Session, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    _configure_clients(monkeypatch)
    code = _authorize(test_client, scope="openid profile").json()["code"]
    ok = _exchange(test_client, code, secret=MAIL_SECRET, form_secret=True)
    assert ok.status_code == 200, ok.text

    code2 = _authorize(test_client, scope="openid profile").json()["code"]
    missing = _exchange(test_client, code2, secret=None)
    assert missing.status_code == 401, missing.text
    assert missing.json()["error"] == "invalid_client"
    assert "secret" in missing.json()["error_description"].lower()

    code3 = _authorize(test_client, scope="openid profile").json()["code"]
    wrong = _exchange(test_client, code3, secret="wrong-secret-value")
    assert wrong.status_code == 401, wrong.text
    assert wrong.json()["error"] == "invalid_client"
    assert "wrong-secret-value" not in wrong.text

    code4 = _authorize(test_client, scope="openid profile").json()["code"]
    both = _exchange(
        test_client, code4, secret=MAIL_SECRET,
        headers=_basic_header(MAIL_CLIENT_ID, MAIL_SECRET), form_secret=True,
    )
    assert both.status_code == 400, both.text
    assert both.json()["error"] == "invalid_request"

    malformed = _exchange(
        test_client, code4, client_id=None, secret=None,
        headers={"Authorization": "Basic not-valid-base64!!"},
    )
    assert malformed.status_code == 401, malformed.text
    assert malformed.json()["error"] == "invalid_client"

    assert MAIL_SECRET not in caplog.text
    assert MAIL_SECRET not in ok.text


def test_public_clients_keep_pkce_and_reject_secrets(test_client: TestClient, session: Session, monkeypatch):
    monkeypatch.delenv("OAUTH_CLIENTS_JSON", raising=False)
    monkeypatch.setenv("OAUTH_ISSUER_URL", ISSUER)
    no_challenge = _authorize(
        test_client, client_id=CLIENT_ID, redirect_uri=REDIRECT_URI,
        scope="openid profile",
    )
    assert no_challenge.status_code == 400
    assert "code_challenge" in no_challenge.json()["detail"]

    verifier, challenge = _pkce_pair()
    code = _authorize(
        test_client, client_id=CLIENT_ID, redirect_uri=REDIRECT_URI,
        scope="openid profile", challenge=challenge,
    ).json()["code"]
    with_secret = _exchange(
        test_client, code, client_id=CLIENT_ID, redirect_uri=REDIRECT_URI,
        secret="not-allowed", verifier=verifier,
    )
    assert with_secret.status_code == 401
    assert with_secret.json()["error"] == "invalid_client"

    code2 = _authorize(
        test_client, client_id=CLIENT_ID, redirect_uri=REDIRECT_URI,
        challenge=challenge,
    ).json()["code"]
    legacy = _exchange(
        test_client, code2, client_id=CLIENT_ID, redirect_uri=REDIRECT_URI,
        verifier=verifier,
    )
    assert legacy.status_code == 200, legacy.text
    assert set(legacy.json()) == {"access_token", "token_type", "expires_in"}
    claims = _decode(legacy.json()["access_token"], oauth.token_secret(session), CLIENT_ID)
    assert claims["iss"] == oauth.ISSUER
    assert claims["sub"] == "default"


def test_confidential_pkce_required_rejects_missing_challenge(test_client: TestClient, session: Session, monkeypatch):
    _configure_clients(monkeypatch, pkce_required=True)
    refused = _authorize(test_client, scope="openid profile")
    assert refused.status_code == 400
    assert "code_challenge" in refused.json()["detail"]

    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, scope="openid profile", challenge=challenge).json()["code"]
    missing_verifier = _exchange(test_client, code, secret=MAIL_SECRET)
    assert missing_verifier.status_code == 400
    assert missing_verifier.json()["error"] == "invalid_request"

    code2 = _authorize(test_client, scope="openid profile", challenge=challenge).json()["code"]
    wrong = _exchange(test_client, code2, secret=MAIL_SECRET, verifier="x" * 64)
    assert wrong.status_code == 400
    assert wrong.json()["error"] == "invalid_grant"
    code3 = _authorize(test_client, scope="openid profile", challenge=challenge).json()["code"]
    ok = _exchange(test_client, code3, secret=MAIL_SECRET, verifier=verifier)
    assert ok.status_code == 200, ok.text


def test_confidential_optional_pkce_validates_a_supplied_challenge(test_client: TestClient, session: Session, monkeypatch):
    _configure_clients(monkeypatch, pkce_required=False)
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, scope="openid profile", challenge=challenge).json()["code"]
    bad = _exchange(test_client, code, secret=MAIL_SECRET, verifier="bad" * 20)
    assert bad.status_code == 400
    assert bad.json()["error"] == "invalid_grant"
    code2 = _authorize(test_client, scope="openid profile", challenge=challenge).json()["code"]
    good = _exchange(test_client, code2, secret=MAIL_SECRET, verifier=verifier)
    assert good.status_code == 200, good.text


def test_oidc_authorize_validates_response_type_scope_and_nonce(test_client: TestClient, monkeypatch):
    _configure_clients(monkeypatch)
    bad_type = _authorize(test_client, response_type="token", scope="openid")
    assert bad_type.status_code == 400
    assert "response_type" in bad_type.json()["detail"]
    bad_scope = _authorize(test_client, scope="openid admin")
    assert bad_scope.status_code == 400
    assert "scope" in bad_scope.json()["detail"].lower()
    bad_nonce = _authorize(test_client, scope="openid", nonce="line\nbreak")
    assert bad_nonce.status_code == 400
    assert "nonce" in bad_nonce.json()["detail"]


def test_missing_and_duplicate_email_fail_safely_for_tokens_and_userinfo(test_client: TestClient, session: Session, monkeypatch):
    _configure_clients(monkeypatch)
    user = session.exec(select(User).where(User.username == "default")).first()

    code = _authorize(test_client, scope="openid profile email").json()["code"]
    missing_token = _exchange(test_client, code, secret=MAIL_SECRET)
    assert missing_token.status_code == 400, missing_token.text
    assert missing_token.json()["error"] == "invalid_request"
    assert "email" in missing_token.json()["error_description"].lower()
    assert "access_token" not in missing_token.json()
    assert "id_token" not in missing_token.json()

    # A token issued while the email was valid must fail closed if email is
    # later removed or becomes shared, rather than returning a wrong address.
    user.email = "shared@example.test"
    session.add(user)
    session.commit()
    ok_code = _authorize(test_client, scope="openid profile email").json()["code"]
    ok = _exchange(test_client, ok_code, secret=MAIL_SECRET)
    assert ok.status_code == 200, ok.text
    token = ok.json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}

    user.email = None
    session.add(user)
    session.commit()
    missing_info = test_client.get("/api/oauth/userinfo", headers=auth)
    assert missing_info.status_code == 400
    assert "email" in missing_info.json()["detail"].lower()
    assert "email" not in missing_info.json()

    user.email = "shared@example.test"
    other = User(username="other-oidc-user", email="SHARED@example.test", is_admin=False)
    session.add(user)
    session.add(other)
    session.commit()
    try:
        duplicate_code = _authorize(test_client, scope="openid profile email").json()["code"]
        duplicate = _exchange(test_client, duplicate_code, secret=MAIL_SECRET)
        assert duplicate.status_code == 400, duplicate.text
        assert duplicate.json()["error"] == "invalid_request"
        assert "unique" in duplicate.json()["error_description"].lower()
        duplicate_info = test_client.get("/api/oauth/userinfo", headers=auth)
        assert duplicate_info.status_code == 400
        assert "email" in duplicate_info.json()["detail"].lower()
    finally:
        session.delete(other)
        user.email = None
        session.add(user)
        session.commit()


def test_openid_requires_configured_issuer_and_discovery_is_standard(test_client: TestClient, session: Session, monkeypatch):
    _configure_clients(monkeypatch)
    user = session.exec(select(User).where(User.username == "default")).first()
    user.email = "discovery@example.test"
    session.add(user)
    session.commit()
    # Trailing slash is normalized; endpoints are derived from the configured issuer.
    monkeypatch.setenv("OAUTH_ISSUER_URL", ISSUER + "/")
    for path in ("/.well-known/openid-configuration", "/api/oauth/.well-known/openid-configuration"):
        doc = test_client.get(path)
        assert doc.status_code == 200, doc.text
        body = doc.json()
        assert body["issuer"] == ISSUER
        assert body["authorization_endpoint"] == f"{ISSUER}/oauth/authorize"
        assert body["token_endpoint"] == f"{ISSUER}/api/oauth/token"
        assert body["userinfo_endpoint"] == f"{ISSUER}/api/oauth/userinfo"
        assert body["response_types_supported"] == ["code"]
        assert body["grant_types_supported"] == ["authorization_code"]
        assert body["id_token_signing_alg_values_supported"] == ["HS256"]
        assert body["code_challenge_methods_supported"] == ["S256"]
        assert set(body["scopes_supported"]) == {"openid", "profile", "email"}
        assert set(body["token_endpoint_auth_methods_supported"]) == {
            "client_secret_basic", "client_secret_post", "none",
        }
        assert "jwks_uri" not in body

    # Settings fallback works when the env var is absent, and a missing issuer
    # fails fast with a clear server error on discovery and OIDC token exchange.
    monkeypatch.delenv("OAUTH_ISSUER_URL", raising=False)
    from_setting = test_client.get("/.well-known/openid-configuration")
    assert from_setting.status_code == 500
    assert "OAUTH_ISSUER_URL" in from_setting.json()["detail"]

    session.add(GlobalSetting(key="oauth_issuer_url", value=ISSUER + "/base/",
                              description="test issuer"))
    session.commit()
    configured = test_client.get("/.well-known/openid-configuration")
    assert configured.status_code == 200, configured.text
    assert configured.json()["issuer"] == f"{ISSUER}/base"
    assert configured.json()["token_endpoint"] == f"{ISSUER}/base/api/oauth/token"

    session.exec(delete(GlobalSetting).where(GlobalSetting.key == "oauth_issuer_url"))
    session.commit()
    code = _authorize(test_client, scope="openid profile").json()["code"]
    failed = _exchange(test_client, code, secret=MAIL_SECRET)
    assert failed.status_code == 500, failed.text
    assert failed.json()["error"] == "server_error"
    assert "OAUTH_ISSUER_URL" in failed.json()["error_description"]
    assert "access_token" not in failed.json()


def test_client_registry_validates_confidential_flags_without_leaking_secrets(session: Session, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    secret_value = "do-not-log-this-secret-value"
    cases = [
        {MAIL_CLIENT_ID: {"name": "x", "redirect_uris": [MAIL_REDIRECT_URI], "confidential": True}},
        {MAIL_CLIENT_ID: {"name": "x", "redirect_uris": [MAIL_REDIRECT_URI], "pkce_required": False}},
        {MAIL_CLIENT_ID: {"name": "x", "redirect_uris": [MAIL_REDIRECT_URI],
                          "confidential": False, "client_secret": secret_value}},
        {MAIL_CLIENT_ID: {"name": "x", "redirect_uris": [MAIL_REDIRECT_URI], "client_secret": "   "}},
        {MAIL_CLIENT_ID: {"name": "x", "redirect_uris": [MAIL_REDIRECT_URI],
                          "confidential": True, "client_secret": secret_value, "pkce_required": "yes"}},
    ]
    for payload in cases:
        monkeypatch.setenv("OAUTH_CLIENTS_JSON", json.dumps(payload))
        with pytest.raises(oauth.OAuthError) as excinfo:
            oauth.load_clients(session)
        assert excinfo.value.status == 500
        assert secret_value not in (excinfo.value.description or "")
    assert secret_value not in caplog.text

    monkeypatch.setenv("OAUTH_CLIENTS_JSON", json.dumps({
        MAIL_CLIENT_ID: {
            "name": "x", "redirect_uris": [MAIL_REDIRECT_URI],
            "client_secret": secret_value, "pkce_required": True,
        },
    }))
    clients, source = oauth.load_clients(session)
    assert source == "OAUTH_CLIENTS_JSON"
    assert clients[MAIL_CLIENT_ID]["confidential"] is True
    assert clients[MAIL_CLIENT_ID]["pkce_required"] is True
    assert clients[MAIL_CLIENT_ID]["client_secret"] == secret_value
    assert secret_value not in json.dumps({k: v for k, v in clients[MAIL_CLIENT_ID].items()
                                           if k != "client_secret"})


def test_user_email_can_be_created_and_updated_through_the_api(test_client: TestClient, session: Session):
    created = test_client.post("/api/users", json={
        "username": "oidc-email-user",
        "email": "  new.user@example.test  ",
    })
    assert created.status_code == 200, created.text
    assert created.json()["email"] == "new.user@example.test"
    user = session.exec(select(User).where(User.username == "oidc-email-user")).first()
    assert user is not None and user.email == "new.user@example.test"

    updated = test_client.patch("/api/users/oidc-email-user", json={
        "email": "updated.user@example.test",
    })
    assert updated.status_code == 200, updated.text
    assert updated.json()["email"] == "updated.user@example.test"
    session.refresh(user)
    assert user.email == "updated.user@example.test"
    session.delete(user)
    session.commit()
