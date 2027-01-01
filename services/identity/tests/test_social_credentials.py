"""Per-user social media credentials (Instagram + adapter-ready Facebook/Threads).

Covers the brief's identity deliverables:
- Fernet-encrypted tokens stored per user (never plaintext in DB).
- /api/resolve returns decrypted credentials to internal callers only.
- Household/anonymous identity never receives personal social credentials.
- clear_fields purges stored credentials (and purge leaves no secret behind).
- Test-connection endpoint validates Instagram via a mocked Graph API call
  (no live external network).
"""
import json

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as identity_main
from services.identity.crypto import decrypt, encrypt
from services.identity.main import app, get_session, require_api_key, require_internal
from services.identity.models import User

IG_TOKEN = "ig-long-lived-token-SECRET-123"
FB_TOKEN = "fb-page-token-SECRET-456"
TH_TOKEN = "threads-token-SECRET-789"
SECRETS = (IG_TOKEN, FB_TOKEN, TH_TOKEN)


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(username="default", display_name="User 1", is_admin=True, is_system_default=True))
        session.add(User(
            username="alex", display_name="Alex",
            instagram_account_id="178414000001",
            instagram_access_token_enc=encrypt(IG_TOKEN),
            facebook_page_id="pg-1",
            facebook_access_token_enc=encrypt(FB_TOKEN),
            threads_user_id="th-1",
            threads_access_token_enc=encrypt(TH_TOKEN),
        ))
        session.add(User(username="kim", display_name="Kim", family_role="child"))
        session.commit()
        yield session


@pytest.fixture(name="client")
def client_fixture(session: Session):
    identity_main.engine = session.bind
    app.dependency_overrides[require_internal] = lambda: True
    _act_as("default")
    yield TestClient(app)
    app.dependency_overrides = {}


def _act_as(username: str) -> None:
    def _as(request_session: Session = Depends(get_session)) -> User:
        return request_session.exec(select(User).where(User.username == username)).first()

    app.dependency_overrides[require_api_key] = _as


def _user(session: Session, username: str) -> User:
    session.expire_all()
    return session.exec(select(User).where(User.username == username)).first()


def _resolve(client, **body) -> dict:
    resp = client.post("/api/resolve", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _no_secret(text: str) -> None:
    for secret in SECRETS:
        assert secret not in text


def test_tokens_are_fernet_encrypted_at_rest(session: Session):
    alex = _user(session, "alex")
    # Stored value is ciphertext, not the plaintext token.
    assert alex.instagram_access_token_enc
    assert alex.instagram_access_token_enc != IG_TOKEN
    assert decrypt(alex.instagram_access_token_enc) == IG_TOKEN
    assert decrypt(alex.facebook_access_token_enc) == FB_TOKEN
    assert decrypt(alex.threads_access_token_enc) == TH_TOKEN


def test_resolve_returns_decrypted_social_credentials_for_own_user(client):
    data = _resolve(client, rag_user="alex")
    assert data["instagram_account_id"] == "178414000001"
    assert data["instagram_access_token"] == IG_TOKEN
    assert data["facebook_page_id"] == "pg-1"
    assert data["facebook_access_token"] == FB_TOKEN
    assert data["threads_user_id"] == "th-1"
    assert data["threads_access_token"] == TH_TOKEN


def test_resolve_omits_social_credentials_for_user_without_them(client):
    data = _resolve(client, rag_user="kim")
    assert data["instagram_account_id"] is None
    assert data["instagram_access_token"] is None
    assert data["facebook_page_id"] is None
    assert data["threads_access_token"] is None


def test_resolve_never_returns_social_credentials_for_household(client):
    # household/anonymous identity must not carry a personal social token
    data = _resolve(client, household=True)
    assert data["user"] != "alex"
    assert data["instagram_access_token"] is None
    assert data["facebook_access_token"] is None
    assert data["threads_access_token"] is None
    assert data["instagram_account_id"] is None


def test_clear_fields_purges_social_credentials(client, session: Session):
    _act_as("alex")
    resp = client.patch("/api/users/me", json={
        "clear_fields": [
            "instagram_access_token", "instagram_account_id",
            "facebook_access_token", "facebook_page_id",
            "threads_access_token", "threads_user_id",
        ]
    })
    assert resp.status_code == 200, resp.text

    alex = _user(session, "alex")
    assert alex.instagram_access_token_enc is None
    assert alex.instagram_account_id is None
    assert alex.facebook_access_token_enc is None
    assert alex.facebook_page_id is None
    assert alex.threads_access_token_enc is None
    assert alex.threads_user_id is None

    # Resolve confirms purge is effective.
    app.dependency_overrides[require_internal] = lambda: True
    data = _resolve(client, rag_user="alex")
    assert data["instagram_access_token"] is None
    assert data["instagram_account_id"] is None


def test_user_read_reports_ids_but_never_tokens(client, session: Session):
    _act_as("alex")
    resp = client.get("/api/users/me")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    # IDs are readable config; tokens are secrets and must never be returned.
    assert body["instagram_account_id"] == "178414000001"
    assert body["facebook_page_id"] == "pg-1"
    assert body["threads_user_id"] == "th-1"
    dumped = json.dumps(body)
    _no_secret(dumped)
    assert "instagram_access_token" not in body
    assert "facebook_access_token" not in body
    assert "threads_access_token" not in body


def test_update_stores_social_credentials_encrypted(client, session: Session):
    _act_as("kim")
    resp = client.patch("/api/users/me", json={
        "instagram_account_id": "17841400999",
        "instagram_access_token": IG_TOKEN,
    })
    assert resp.status_code == 200, resp.text
    kim = _user(session, "kim")
    assert kim.instagram_account_id == "17841400999"
    assert kim.instagram_access_token_enc is not None
    assert kim.instagram_access_token_enc != IG_TOKEN
    assert decrypt(kim.instagram_access_token_enc) == IG_TOKEN


def test_test_connection_instagram_success(client, monkeypatch):
    """Test-connection calls Graph API and reports the account; no live network."""

    class FakeResp:
        status = 200
        async def json(self):
            return {"id": "178414000001", "username": "alpaca"}
        async def text(self):
            return '{"id":"178414000001","username":"alpaca"}'

    class FakeClient:
        async def get(self, url, **kw):
            self.url = url
            self.kw = kw
            return FakeResp()
        async def __aenter__(self):
            return self
        async def __aexit__(self, *a):
            return False

    fake = FakeClient()
    monkeypatch.setattr(identity_main, "get_client", lambda: fake)

    _act_as("default")
    resp = client.post("/api/auth/test-connection", json={
        "service": "Instagram",
        "config": {"instagram_account_id": "178414000001", "instagram_access_token": IG_TOKEN},
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert "alpaca" in body["message"]
    assert "graph.facebook.com" in fake.url
    # Token was sent as a param (Graph API pattern) - request was made, not logged.
    assert fake.kw["params"]["access_token"] == IG_TOKEN


def test_test_connection_instagram_missing_token(client):
    _act_as("default")
    resp = client.post("/api/auth/test-connection", json={
        "service": "Instagram",
        "config": {"instagram_account_id": "178414000001"},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ERROR"
    assert "required" in body["message"].lower()
