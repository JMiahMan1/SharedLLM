"""The unified login's Identity leg: OAuth2 authorization code + PKCE (S256).

Jarvis is its own identity provider (docs/UNIFIED_LOGIN.md): a household
client buys a short-lived single-use code with the signed-in browser's API
key, trades it for a 15-minute access token with its own PKCE verifier, and
reads who the person is at /api/oauth/userinfo. These tests walk that whole
path against the real routes and the real PKCE/JWT code, and pin the parts
that must never happen: no long-lived key in any answer, no plain PKCE, no
unknown client, no unregistered redirect, no code reuse.

Everything here is hermetic: an in-memory database, no network, invented
clients and users only.
"""
import base64
import hashlib
import json
import secrets
import time

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

from services.identity import main as identity_main
from services.identity import oauth
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import User
from services.identity.seed import seed_from_env

# The default registry's HomeHub entry, used as-is so no environment is needed.
CLIENT_ID = "homehub"
REDIRECT_URI = "http://homehub:8123/auth/sso/callback"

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
        seed_from_env(session, force=True)
        admin_user = session.exec(select(User).where(User.username == "default")).first()
        admin_user.is_admin = True
        session.add(admin_user)
        session.commit()
        yield session


@pytest.fixture(name="test_client")
def test_client_fixture(session: Session):
    app.dependency_overrides[require_api_key] = lambda: session.exec(
        select(User).where(User.username == "default")
    ).first()
    app.dependency_overrides[require_internal] = lambda: True
    # The token endpoint counts failures per IP; a stale count from another
    # test in this module must not turn a legitimate exchange into a 429.
    identity_main._OAUTH_TOKEN_FAILURES.clear()
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.pop(require_api_key, None)
    app.dependency_overrides.pop(require_internal, None)


def _pkce_pair():
    """A valid RFC 7636 S256 pair: verifier (64 chars) and its challenge."""
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("utf-8")).digest()
    ).decode("ascii").rstrip("=")
    return verifier, challenge


def _authorize(client: TestClient, *, client_id=CLIENT_ID, redirect_uri=REDIRECT_URI,
               state="state-1", challenge=None, method="S256"):
    challenge = challenge or _pkce_pair()[1]
    return client.post("/api/oauth/authorize", json={
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": method,
    })


def _exchange(client: TestClient, code, verifier, *, client_id=CLIENT_ID, grant="authorization_code"):
    return client.post("/api/oauth/token", data={
        "grant_type": grant, "code": code, "code_verifier": verifier, "client_id": client_id,
    })


# -- the whole happy path ------------------------------------------------------------------

def test_the_whole_sign_in_exchange(test_client: TestClient):
    verifier, challenge = _pkce_pair()
    authorized = _authorize(test_client, challenge=challenge, state="st-abc")
    assert authorized.status_code == 200, authorized.text
    body = authorized.json()
    # The answer is a code and an echo — never a key, never a secret.
    assert set(body) == {"code", "state", "redirect_uri", "expires_in", "token_type"}
    assert body["state"] == "st-abc"
    assert body["redirect_uri"] == REDIRECT_URI
    assert body["token_type"] == "authorization_code"
    assert body["expires_in"] == oauth.CODE_TTL_S

    exchanged = _exchange(test_client, body["code"], verifier)
    assert exchanged.status_code == 200, exchanged.text
    token_body = exchanged.json()
    assert token_body["token_type"] == "Bearer"
    assert token_body["expires_in"] == oauth.ACCESS_TOKEN_TTL_S
    assert "api_key" not in json.dumps(token_body)
    claims = oauth.verify_jwt(token_body["access_token"], oauth.token_secret(
        Session(_get_test_engine())))
    assert claims["iss"] == oauth.ISSUER
    assert claims["sub"] == "default"
    assert claims["aud"] == CLIENT_ID
    assert claims["is_admin"] is True

    userinfo = test_client.get("/api/oauth/userinfo", headers={
        "Authorization": f"Bearer {token_body['access_token']}"})
    assert userinfo.status_code == 200, userinfo.text
    who = userinfo.json()
    assert who["username"] == "default"
    assert who["is_admin"] is True
    assert who["client_id"] == CLIENT_ID
    assert "api_key" not in json.dumps(who)


def test_a_code_works_exactly_once(test_client: TestClient):
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    assert _exchange(test_client, code, verifier).status_code == 200
    again = _exchange(test_client, code, verifier)
    assert again.status_code == 400
    assert again.json()["error"] == "invalid_grant"


def test_the_wrong_verifier_cannot_trade_a_code(test_client: TestClient):
    _verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    refused = _exchange(test_client, code, secrets.token_urlsafe(48))
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_grant"
    # The code was burned by the attempt, not left for a second guess.
    assert _exchange(test_client, code, _verifier).json()["error"] == "invalid_grant"


def test_a_code_cannot_be_traded_by_another_client(test_client: TestClient):
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    refused = _exchange(test_client, code, verifier, client_id="somebody-else")
    assert refused.status_code == 400
    assert refused.json()["error"] in ("invalid_client", "invalid_grant")


# -- what must be refused ------------------------------------------------------------------

def test_an_unknown_client_is_refused_with_a_useful_error(test_client: TestClient):
    _verifier, challenge = _pkce_pair()
    refused = _authorize(test_client, client_id="no-such-client", challenge=challenge)
    assert refused.status_code == 404
    assert "OAUTH_CLIENTS_JSON" in refused.json()["detail"]


def test_an_unregistered_redirect_is_refused(test_client: TestClient):
    _verifier, challenge = _pkce_pair()
    refused = _authorize(test_client, redirect_uri="http://evil.example.test/steal", challenge=challenge)
    assert refused.status_code == 400
    assert "not registered" in refused.json()["detail"]


@pytest.mark.parametrize("mutation", [
    {"state": ""},                      # state is required
    {"state": "has space"},             # and cannot carry whitespace
    {"code_challenge_method": "plain"},  # plain PKCE is not accepted
    {"code_challenge": "too-short"},    # and the challenge must be a real S256 digest
    {"client_id": ""},
])
def test_a_malformed_request_is_refused(test_client: TestClient, mutation):
    _verifier, challenge = _pkce_pair()
    payload = {
        "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "state": "st-1",
        "code_challenge": challenge, "code_challenge_method": "S256",
    }
    payload.update(mutation)
    refused = test_client.post("/api/oauth/authorize", json=payload)
    assert refused.status_code == 400, payload


def test_the_token_endpoint_refuses_other_grants_and_missing_fields(test_client: TestClient):
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    wrong_grant = _exchange(test_client, code, verifier, grant="refresh_token")
    assert wrong_grant.json()["error"] == "unsupported_grant_type"
    missing = test_client.post("/api/oauth/token", data={
        "grant_type": "authorization_code", "code": code, "client_id": CLIENT_ID})
    assert missing.json()["error"] == "invalid_request"


def test_userinfo_needs_a_bearer_token(test_client: TestClient):
    assert test_client.get("/api/oauth/userinfo").status_code == 401
    assert test_client.get("/api/oauth/userinfo", headers={
        "Authorization": "Bearer not-a-jwt"}).status_code == 401


def test_a_forged_token_is_refused(test_client: TestClient, session: Session):
    secret = oauth.token_secret(session)
    forged = oauth.sign_jwt(
        {"iss": oauth.ISSUER, "sub": "default", "aud": CLIENT_ID, "uid": "1",
         "is_admin": True, "iat": int(time.time()), "exp": int(time.time()) + 900, "jti": "x"},
        "a-completely-different-secret-that-is-long-enough",
    )
    assert forged != oauth.sign_jwt(
        {"iss": oauth.ISSUER, "sub": "default", "aud": CLIENT_ID, "uid": "1",
         "is_admin": True, "iat": int(time.time()), "exp": int(time.time()) + 900, "jti": "x"},
        secret,
    )
    refused = test_client.get("/api/oauth/userinfo", headers={"Authorization": f"Bearer {forged}"})
    assert refused.status_code == 401


# -- the PKCE and JWT building blocks ---------------------------------------------------------

def test_pkce_s256_matches_the_rfc_example_shape():
    verifier, challenge = _pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert oauth.verify_challenge_shape(challenge)
    assert oauth.verify_pkce_s256(verifier, challenge)
    assert not oauth.verify_pkce_s256(verifier + "x", challenge)
    assert not oauth.verify_pkce_s256("short", challenge)
    assert not oauth.verify_challenge_shape("has spaces in it obviously too long to be valid!!")


def test_redirect_matching_is_exact_except_for_documented_exceptions():
    registered = ["http://127.0.0.1/oauth/callback", "https://hub.example.test/cb",
                  "https://hub.example.test/prefix*"]
    assert oauth.match_redirect_uri(registered, "http://127.0.0.1/oauth/callback")
    # RFC 8252: a loopback registration without a port accepts any port.
    assert oauth.match_redirect_uri(registered, "http://127.0.0.1:54321/oauth/callback")
    # ...but not a different host, path or scheme.
    assert not oauth.match_redirect_uri(registered, "http://localhost/oauth/callback")
    assert not oauth.match_redirect_uri(registered, "http://127.0.0.1/other")
    assert not oauth.match_redirect_uri(registered, "https://127.0.0.1/oauth/callback")
    # A wildcard entry is a prefix the operator wrote themselves.
    assert oauth.match_redirect_uri(registered, "https://hub.example.test/prefix/more")
    assert not oauth.match_redirect_uri(registered, "https://hub.example.test/elsewhere")
    # Nothing exotic: no fragments, no credentials, no empty.
    assert not oauth.match_redirect_uri(registered, "")
    assert not oauth.match_redirect_uri(registered, "http://127.0.0.1/oauth/callback#frag")
    assert not oauth.match_redirect_uri(registered, "http://user:pass@127.0.0.1/oauth/callback")


def test_codes_are_single_use_and_expire(monkeypatch):
    store = oauth.CodeStore()
    code = store.issue("c1", "u1", "challenge")
    assert store.redeem(code, "c1") == ("u1", "challenge")
    with pytest.raises(oauth.OAuthError):
        store.redeem(code, "c1")  # burned
    short_lived = store.issue("c1", "u2", None)
    monkeypatch.setattr(oauth, "CODE_TTL_S", -1)  # everything is already expired
    with pytest.raises(oauth.OAuthError):
        store.redeem(short_lived, "c1")


def test_jwt_refuses_alg_none_expiry_and_foreign_issuers():
    secret = "unit-test-secret-that-is-long-enough-32"
    good = oauth.sign_jwt({"iss": oauth.ISSUER, "sub": "u", "exp": int(time.time()) + 60}, secret)
    assert oauth.verify_jwt(good, secret)["sub"] == "u"
    header, payload, _sig = good.split(".")
    expired_payload = base64.urlsafe_b64encode(json.dumps(
        {"iss": oauth.ISSUER, "sub": "u", "exp": 1}).encode()).decode().rstrip("=")
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(f"{header}.{expired_payload}.{'x' * 43}", secret)
    forged_alg = base64.urlsafe_b64encode(json.dumps(
        {"alg": "none", "typ": "JWT"}, separators=(",", ":")).encode()).decode().rstrip("=")
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(f"{forged_alg}.{payload}.", secret)
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(good, "another-secret-that-is-long-enough-32")
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt("not-a-jwt", secret)


# -- the registry and the signing secret are configuration, not code ---------------------------

def test_the_registry_comes_from_configuration_when_set(session: Session, monkeypatch):
    monkeypatch.setenv("OAUTH_CLIENTS_JSON", json.dumps({
        "my-cli": {"name": "My CLI", "redirect_uris": ["http://127.0.0.1:8999/cb"]},
    }))
    clients, source = oauth.load_clients(session)
    assert source == "OAUTH_CLIENTS_JSON"
    assert set(clients) == {"my-cli"}
    # The defaults are gone entirely: an unknown client stays unknown.
    assert "homehub" not in clients

    monkeypatch.setenv("OAUTH_CLIENTS_JSON", "{not json")
    with pytest.raises(oauth.OAuthError) as excinfo:
        oauth.load_clients(session)
    assert excinfo.value.status == 500
    assert "docs/UNIFIED_LOGIN.md" in (excinfo.value.description or "")


def test_the_signing_secret_comes_from_configuration_or_is_generated_once(session, monkeypatch):
    monkeypatch.setenv("OAUTH_TOKEN_SECRET", "x" * 40)
    assert oauth.token_secret(session) == "x" * 40
    monkeypatch.setenv("OAUTH_TOKEN_SECRET", "too-short")
    with pytest.raises(oauth.OAuthError) as excinfo:
        oauth.token_secret(session)
    assert excinfo.value.status == 500
    monkeypatch.delenv("OAUTH_TOKEN_SECRET")
    generated = oauth.token_secret(session)
    assert len(generated) >= 32
    # Persisted, so tokens survive a restart — the same value comes back.
    assert oauth.token_secret(session) == generated
