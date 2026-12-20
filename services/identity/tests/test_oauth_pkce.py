"""The unified login's Identity leg: OAuth2 authorization code + PKCE (S256).

Jarvis is its own identity provider (docs/UNIFIED_LOGIN.md): a household
client buys a short-lived single-use code with the signed-in browser's API
key, trades it for a 15-minute access token with its own PKCE verifier, and
reads who the person is at /api/oauth/userinfo. These tests walk that whole
path against the real routes and the real PKCE/JWT code, and pin the parts
that must never happen: no long-lived key in any answer, no plain PKCE, no
unknown client, no unregistered redirect, no code reuse, no code traded
without the exact redirect_uri it was issued with, no token for an account
that no longer exists, no userinfo answer from stale claims.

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
from services.identity.models import GlobalSetting, User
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


def _exchange(client: TestClient, code, verifier, *, client_id=CLIENT_ID,
              grant="authorization_code", redirect_uri=REDIRECT_URI, headers=None):
    return client.post("/api/oauth/token", data={
        "grant_type": grant, "code": code, "code_verifier": verifier,
        "client_id": client_id, "redirect_uri": redirect_uri,
    }, headers=headers)


# -- the whole happy path ------------------------------------------------------------------

def test_the_whole_sign_in_exchange(test_client: TestClient, session: Session):
    verifier, challenge = _pkce_pair()
    authorized = _authorize(test_client, challenge=challenge, state="st-abc")
    assert authorized.status_code == 200, authorized.text
    body = authorized.json()
    # The answer is a code and an echo - never a key, never a secret.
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
    # The uid is the stable account handle: userinfo answers with it, and it
    # is what later lookups use (a rename must not orphan the token).
    account = session.exec(select(User).where(User.username == "default")).first()
    assert who["uid"] == str(account.id)
    assert who["sub"] == "default"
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


def test_a_code_cannot_be_traded_by_an_unknown_client(test_client: TestClient):
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    refused = _exchange(test_client, code, verifier, client_id="somebody-else")
    assert refused.status_code == 400
    assert refused.json()["error"] in ("invalid_client", "invalid_grant")


def test_a_registered_but_wrong_client_cannot_trade_the_code(test_client: TestClient):
    # "alpaca" is a real client of this server - just not the one the code
    # was issued to. Being registered does not make a client eligible.
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    refused = _exchange(test_client, code, verifier, client_id="alpaca")
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_grant"


def test_the_code_is_bound_to_its_redirect_uri(test_client: TestClient):
    # RFC 6749 4.1.3: the token request must present the exact redirect_uri
    # the code was issued with. A stolen code + verifier pair is useless
    # without it, and the mismatch burns the code either way.
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    refused = _exchange(test_client, code, verifier,
                        redirect_uri="http://127.0.0.1:9/elsewhere")
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_grant"
    assert _exchange(test_client, code, verifier).json()["error"] == "invalid_grant"


def test_the_token_endpoint_requires_the_redirect_uri(test_client: TestClient):
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    refused = _exchange(test_client, code, verifier, redirect_uri="")
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_request"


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
    wrong_grant = _exchange(test_client, code, verifier, grant="client_credentials")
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


def test_userinfo_answers_with_today_s_account_not_fifteen_minutes_ago(test_client: TestClient, session: Session):
    verifier, challenge = _pkce_pair()
    code = _authorize(test_client, challenge=challenge).json()["code"]
    token = _exchange(test_client, code, verifier).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    before = test_client.get("/api/oauth/userinfo", headers=headers)
    assert before.status_code == 200, before.text
    before_who = before.json()
    assert before_who["username"] == "default"
    assert before_who["uid"].isdigit()

    user = session.exec(select(User).where(User.username == "default")).first()
    user.username = "renamed-default"
    user.is_admin = False
    session.add(user)
    session.commit()
    try:
        after = test_client.get("/api/oauth/userinfo", headers=headers)
        assert after.status_code == 200, after.text
        who = after.json()
        # The uid is stable: a rename does not orphan the token.
        assert who["uid"] == before_who["uid"]
        # Today's values, not the ones from when the token was signed.
        assert who["username"] == "renamed-default"
        assert who["is_admin"] is False
        # The token still says what it said when it was signed.
        assert who["sub"] == "default"
    finally:
        user.username = "default"
        user.is_admin = True
        session.add(user)
        session.commit()


def test_a_deleted_account_loses_its_token_and_its_unexchanged_code(test_client: TestClient, session: Session):
    verifier, challenge = _pkce_pair()
    token_code = _authorize(test_client, challenge=challenge).json()["code"]
    token = _exchange(test_client, token_code, verifier).json()["access_token"]
    verifier2, challenge2 = _pkce_pair()
    pending_code = _authorize(test_client, challenge=challenge2).json()["code"]

    user = session.exec(select(User).where(User.username == "default")).first()
    session.delete(user)
    session.commit()

    refused = test_client.get("/api/oauth/userinfo",
                              headers={"Authorization": f"Bearer {token}"})
    assert refused.status_code == 401
    assert 'error="invalid_grant"' in refused.headers.get("WWW-Authenticate", "")
    # The unexchanged code dies with the account: the token endpoint never
    # signs a token for an account that no longer exists.
    exchange = _exchange(test_client, pending_code, verifier2)
    assert exchange.status_code == 400
    assert exchange.json()["error"] == "invalid_grant"


# -- the PKCE and JWT building blocks ---------------------------------------------------------

def test_pkce_s256_matches_the_rfc_example_shape():
    verifier, challenge = _pkce_pair()
    assert 43 <= len(verifier) <= 128
    assert oauth.verify_challenge_shape(challenge)
    assert oauth.verify_pkce_s256(verifier, challenge)
    assert not oauth.verify_pkce_s256(verifier + "x", challenge)
    assert not oauth.verify_pkce_s256("short", challenge)
    assert not oauth.verify_challenge_shape("has spaces in it obviously too long to be valid!!")


def test_pkce_is_strictly_ascii():
    # str.isalnum() is True for letters of every alphabet; a Unicode
    # "challenge" could never have come from the base64url encoding RFC 7636
    # specifies, so it is refused by shape.
    assert not oauth.verify_challenge_shape("ä" * 43)
    assert oauth.verify_challenge_shape("A" * 43)
    # An error-tolerant encoding would drop the non-ASCII character and hash
    # what is left, letting a smuggled verifier pass. Strict ASCII refuses it.
    base = "a" * 42
    digest = base64.urlsafe_b64encode(
        hashlib.sha256(base.encode("ascii")).digest()).decode("ascii").rstrip("=")
    smuggled = base + "ä"
    assert len(smuggled) == 43 and not smuggled.isascii()
    assert not oauth.verify_pkce_s256(smuggled, digest)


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
    # A wildcard widens only the PATH of the one origin it names.
    assert oauth.match_redirect_uri(registered, "https://hub.example.test/prefix/more")
    assert not oauth.match_redirect_uri(registered, "https://hub.example.test/elsewhere")
    # Nothing exotic: no fragments, no credentials, no empty.
    assert not oauth.match_redirect_uri(registered, "")
    assert not oauth.match_redirect_uri(registered, "http://127.0.0.1/oauth/callback#frag")
    assert not oauth.match_redirect_uri(registered, "http://user:pass@127.0.0.1/oauth/callback")


def test_a_wildcard_never_escapes_its_origin():
    # "https://host*" used to be a raw prefix match, so a different host
    # sharing the prefix - https://host.evil - matched too. Never again.
    assert not oauth.match_redirect_uri(["https://host*"], "https://host.evil/x")
    assert not oauth.match_redirect_uri(["https://host*"], "https://host.evil:8443/x")
    assert not oauth.match_redirect_uri(["https://host*"], "http://host/x")
    assert not oauth.match_redirect_uri(["https://host*"], "https://host:8443/x")
    # The same origin, widened along the path only, still works.
    assert oauth.match_redirect_uri(["https://hub.example.test/prefix*"],
                                    "https://hub.example.test/prefix/more")
    assert oauth.match_redirect_uri(["https://hub.example.test/prefix*"],
                                    "https://hub.example.test/prefix")
    assert not oauth.match_redirect_uri(["https://hub.example.test/prefix*"],
                                        "https://hub.example.test:8443/prefix/more")
    assert not oauth.match_redirect_uri(["https://hub.example.test/prefix*"],
                                        "https://other.example.test/prefix/more")


def test_an_unsafe_wildcard_is_refused_when_the_registry_loads(session, monkeypatch):
    # A trailing * whose prefix is not a complete http(s) origin - here a
    # wildcard port and a schemeless host - is a configuration error, named
    # at load, not a rule that silently matches too much later.
    monkeypatch.setenv("OAUTH_CLIENTS_JSON", json.dumps({
        "bad": {"name": "Bad", "redirect_uris": ["https://host:8x*", "host.example.test*"]},
    }))
    with pytest.raises(oauth.OAuthError) as excinfo:
        oauth.load_clients(session)
    assert excinfo.value.status == 500
    assert "https://host:8x*" in (excinfo.value.description or "")
    # A safe same-origin path wildcard loads fine.
    monkeypatch.setenv("OAUTH_CLIENTS_JSON", json.dumps({
        "good": {"name": "Good", "redirect_uris": ["https://hub.example.test/prefix*"]},
    }))
    clients, _source = oauth.load_clients(session)
    assert clients["good"]["redirect_uris"] == ["https://hub.example.test/prefix*"]


def test_codes_are_single_use_bound_and_short_lived(monkeypatch):
    store = oauth.CodeStore()
    code = store.issue("c1", "u1", "challenge", "http://cb/one")
    assert store.redeem(code, "c1", "http://cb/one") == ("u1", "challenge")
    with pytest.raises(oauth.OAuthError):
        store.redeem(code, "c1", "http://cb/one")  # burned
    # Every code this server issues is a PKCE code: no challenge, no code.
    with pytest.raises(oauth.OAuthError):
        store.issue("c1", "u2", "", "http://cb/one")
    with pytest.raises(oauth.OAuthError):
        store.issue("c1", "u2", None, "http://cb/one")
    # The redirect_uri is part of the code's identity: a mismatch burns it.
    other = store.issue("c1", "u3", "challenge", "http://cb/one")
    with pytest.raises(oauth.OAuthError):
        store.redeem(other, "c1", "http://cb/two")
    with pytest.raises(oauth.OAuthError):
        store.redeem(other, "c1", "http://cb/one")
    expired = store.issue("c1", "u4", "challenge", "http://cb/one")
    monkeypatch.setattr(oauth, "CODE_TTL_S", -1)  # everything is already expired
    with pytest.raises(oauth.OAuthError):
        store.redeem(expired, "c1", "http://cb/one")


def test_jwt_refuses_alg_none_expiry_and_foreign_issuers():
    secret = "unit-test-secret-that-is-long-enough-32"
    good = oauth.sign_jwt({"iss": oauth.ISSUER, "sub": "u", "aud": "homehub",
                           "exp": int(time.time()) + 60}, secret)
    assert oauth.verify_jwt(good, secret)["sub"] == "u"
    # An expired token with a VALID signature is still refused: exp <= now.
    expired = oauth.sign_jwt({"iss": oauth.ISSUER, "sub": "u", "aud": "homehub",
                              "exp": int(time.time()) - 5}, secret)
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(expired, secret)
    # A token with no audience is refused: the audience is what ties a token
    # to the client that exchanged the code.
    no_aud = oauth.sign_jwt({"iss": oauth.ISSUER, "sub": "u",
                             "exp": int(time.time()) + 60}, secret)
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(no_aud, secret)
    # ...and a token issued for another client is refused when the audience
    # is known.
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(good, secret, audience="alpaca")
    assert oauth.verify_jwt(good, secret, audience="homehub")["aud"] == "homehub"
    # A forged signature, alg none, a foreign secret and a malformed token.
    header, payload, _sig = good.split(".")
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(f"{header}.{payload}.{'x' * 43}", secret)
    forged_alg = base64.urlsafe_b64encode(json.dumps(
        {"alg": "none", "typ": "JWT"}, separators=(",", ":")).encode()).decode().rstrip("=")
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(f"{forged_alg}.{payload}.", secret)
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt(good, "another-secret-that-is-long-enough-32")
    with pytest.raises(oauth.OAuthError):
        oauth.verify_jwt("not-a-jwt", secret)


# -- the endpoint as a gateway-facing service --------------------------------------------------

def test_the_token_rate_limit_keys_the_real_client_ip(test_client: TestClient, monkeypatch):
    # Behind the gateway every browser shares one socket address; the stack's
    # internal secret is what makes the gateway's X-Real-IP trustworthy
    # (_client_ip). Without it the header is ignored, so a prober cannot lock
    # out the household by poisoning a forwarded address.
    monkeypatch.setenv("INTERNAL_SECRET", "test-internal-secret-value")
    now = time.monotonic()
    identity_main._OAUTH_TOKEN_FAILURES["oauth_token:203.0.113.9"] = [now] * 30
    locked = _exchange(test_client, "any-code", "v" * 48, headers={
        "x-internal-secret": "test-internal-secret-value", "X-Real-IP": "203.0.113.9"})
    assert locked.status_code == 429

    identity_main._OAUTH_TOKEN_FAILURES.clear()
    identity_main._OAUTH_TOKEN_FAILURES["oauth_token:203.0.113.9"] = [now] * 30
    not_locked = _exchange(test_client, "any-code", "v" * 48,
                           headers={"X-Real-IP": "203.0.113.9"})
    # No secret: the header is ignored, the socket address gets the counter,
    # and this request is refused as an invalid grant instead of a 429.
    assert not_locked.status_code == 400
    assert not_locked.json()["error"] == "invalid_grant"


def test_a_duplicated_form_parameter_is_a_counted_refusal(test_client: TestClient):
    # An ambiguous form (the same parameter twice) is a refusal like any
    # other: counted against the caller and audited, not an uncounted 400 a
    # prober can spam for free.
    key = "oauth_token:testclient"
    before = len(identity_main._OAUTH_TOKEN_FAILURES.get(key, []))
    refused = test_client.post("/api/oauth/token", data={
        "grant_type": "authorization_code", "client_id": CLIENT_ID,
        "code": ["code-a", "code-b"],  # the same parameter, twice
        "code_verifier": "v" * 48, "redirect_uri": REDIRECT_URI,
    })
    assert refused.status_code == 400
    assert refused.json()["error"] == "invalid_request"
    assert len(identity_main._OAUTH_TOKEN_FAILURES.get(key, [])) == before + 1


def test_an_oversized_token_request_is_refused(test_client: TestClient):
    refused = test_client.post("/api/oauth/token", data={
        "grant_type": "authorization_code", "client_id": CLIENT_ID,
        "code": "x" * (17 * 1024), "code_verifier": "v" * 48,
        "redirect_uri": REDIRECT_URI,
    })
    assert refused.status_code == 400
    assert "too large" in refused.json()["detail"].lower()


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


def test_the_setting_registry_is_used_when_the_env_is_absent(session: Session, monkeypatch):
    monkeypatch.delenv("OAUTH_CLIENTS_JSON", raising=False)
    row = GlobalSetting(
        key="oauth_clients",
        value=json.dumps({"setting-cli": {"name": "Setting CLI",
                                          "redirect_uris": ["http://127.0.0.1:9000/cb"]}}),
        description="test registry",
    )
    session.add(row)
    session.commit()
    clients, source = oauth.load_clients(session)
    assert source == "oauth_clients setting"
    assert set(clients) == {"setting-cli"}
    # The env still wins when both are present.
    monkeypatch.setenv("OAUTH_CLIENTS_JSON", json.dumps(
        {"env-cli": {"redirect_uris": ["http://127.0.0.1:9001/cb"]}}))
    clients, source = oauth.load_clients(session)
    assert source == "OAUTH_CLIENTS_JSON"
    assert set(clients) == {"env-cli"}
    # Clean up so the row cannot leak into other tests (the engine is shared).
    session.delete(row)
    session.commit()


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
    # Persisted, so tokens survive a restart - the same value comes back.
    assert oauth.token_secret(session) == generated


def test_a_read_only_caller_never_generates_the_signing_secret(session, monkeypatch):
    # /api/oauth/userinfo is a GET: it must not write the settings table as a
    # side effect. When no secret exists yet that is a server error naming the
    # fix, not a silent generation.
    monkeypatch.delenv("OAUTH_TOKEN_SECRET", raising=False)
    row = session.exec(
        select(GlobalSetting).where(GlobalSetting.key == "oauth_token_secret")).first()
    if row is not None:
        session.delete(row)
        session.commit()
    with pytest.raises(oauth.OAuthError) as excinfo:
        oauth.token_secret(session, persist=False)
    assert excinfo.value.status == 500
    assert "OAUTH_TOKEN_SECRET" in (excinfo.value.description or "")
    # A real exchange may persist one; afterwards the read-only caller sees it.
    generated = oauth.token_secret(session)
    assert oauth.token_secret(session, persist=False) == generated


# -- the built-in registry never drifts from what the hub will present --------------------------

def test_the_registered_hub_callback_is_the_one_the_hub_will_send(monkeypatch):
    # The hub builds its callback with services/hub_url.default_hub_url(); the
    # registry must register exactly that address under every environment
    # combination, or the flow dies at the last step with a redirect error.
    from services.hub_url import default_hub_url

    keys = ("HOMEHUB_EXTERNAL_URL", "EXECUTION_EXTERNAL_HOST", "HOMEHUB_LOCAL_URL",
            "HOMEHUB_PORT")
    combos = [
        {},
        {"HOMEHUB_EXTERNAL_URL": "http://hub.example.lan:8123/"},
        {"EXECUTION_EXTERNAL_HOST": "192.0.2.10"},
        {"HOMEHUB_LOCAL_URL": "http://127.0.0.1:9999"},
        {"HOMEHUB_EXTERNAL_URL": "https://hub.example.lan", "HOMEHUB_PORT": "9443"},
    ]
    for combo in combos:
        for key in keys:
            monkeypatch.delenv(key, raising=False)
        for key, value in combo.items():
            monkeypatch.setenv(key, value)
        clients = oauth.default_clients()
        expected = f"{default_hub_url().rstrip('/')}/auth/sso/callback"
        assert expected in clients["homehub"]["redirect_uris"], combo
        # The docker-internal and loopback addresses stay registered too.
        port = (combo.get("HOMEHUB_PORT") or "8123")
        assert f"http://homehub:{port}/auth/sso/callback" in clients["homehub"]["redirect_uris"]
        assert f"http://127.0.0.1:{port}/auth/sso/callback" in clients["homehub"]["redirect_uris"]


def test_the_ui_client_redirect_follows_configuration(monkeypatch):
    # JARVIS_UI_URL when set; otherwise JARVIS_HOST (the household's own
    # public address for Jarvis, which serves the UI on the same origin).
    # With neither set the client stays registered with nowhere to send -
    # a clear "not registered", never a silent guess (docs/UNIFIED_LOGIN.md).
    monkeypatch.delenv("JARVIS_UI_URL", raising=False)
    monkeypatch.delenv("JARVIS_HOST", raising=False)
    assert oauth.default_clients()["jarvis_ui"]["redirect_uris"] == []
    monkeypatch.setenv("JARVIS_HOST", "https://jarvis.example.lan/")
    assert oauth.default_clients()["jarvis_ui"]["redirect_uris"] == [
        "https://jarvis.example.lan/oauth/callback"]
    monkeypatch.setenv("JARVIS_UI_URL", "http://localhost:11435")
    assert oauth.default_clients()["jarvis_ui"]["redirect_uris"] == [
        "http://localhost:11435/oauth/callback"]
