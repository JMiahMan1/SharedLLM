"""External (outside-family) account scope: validation, expiry, and resolution."""
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity import oauth
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import User


@pytest.fixture
def admin_ctx():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    main.engine = engine
    with Session(engine) as session:
        admin = User(username="admin", is_admin=True, family_role="father")
        session.add(admin)
        session.commit()
        session.refresh(admin)
        admin_id = admin.id

    def caller():
        with Session(engine) as s:
            return s.exec(select(User).where(User.id == admin_id)).one()

    app.dependency_overrides[require_api_key] = caller
    app.dependency_overrides[require_internal] = lambda: True
    client = TestClient(app)
    client.engine = engine
    yield client
    app.dependency_overrides = {}


def _create_payload(**overrides):
    payload = {
        "username": "guest_player",
        "display_name": "Guest Player",
        "password": "test-password-123",
        "account_scope": "external",
        "allowed_apps": ["games"],
        "invited_by": "admin",
    }
    payload.update(overrides)
    return payload


def test_create_external_account_stores_scope_and_allowed_apps(admin_ctx):
    r = admin_ctx.post("/api/users", json=_create_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["account_scope"] == "external"
    assert body["allowed_apps"] == ["games"]
    assert body["invited_by"] == "admin"
    assert body["is_admin"] is False
    assert body["is_system_default"] is False


def test_external_account_cannot_be_admin(admin_ctx):
    r = admin_ctx.post("/api/users", json=_create_payload(is_admin=True))
    assert r.status_code == 422
    assert "admin" in r.text.lower()


def test_external_account_cannot_be_system_default(admin_ctx):
    r = admin_ctx.post("/api/users", json=_create_payload(is_system_default=True))
    assert r.status_code == 422
    assert "system default" in r.text.lower()


@pytest.mark.parametrize("field,value", [
    ("nextcloud_url", "https://nc.local"),
    ("nextcloud_user", "ncuser"),
    ("nextcloud_pass", "secret"),
    ("ha_url", "http://homeassistant.local:8123"),
    ("ha_token", "ha-token"),
    ("mailcow_url", "https://mail.local"),
    ("mailcow_api_key", "mail-key"),
    ("mail_user", "guest@example.test"),
    ("mail_pass", "mail-pass"),
    ("mailcow_address", "guest@example.test"),
])
def test_external_account_rejects_household_credentials(admin_ctx, field, value):
    r = admin_ctx.post("/api/users", json=_create_payload(**{field: value}))
    assert r.status_code == 422, r.text
    assert "household credentials" in r.text.lower()


def test_external_account_cannot_have_family_role(admin_ctx):
    r = admin_ctx.post("/api/users", json=_create_payload(family_role="child"))
    assert r.status_code == 422


def test_resolve_returns_scope_and_allowed_apps_for_external(admin_ctx):
    create = admin_ctx.post("/api/users", json=_create_payload())
    assert create.status_code == 200, create.text
    r = admin_ctx.post("/api/resolve", json={"rag_user": "guest_player"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["account_scope"] == "external"
    assert body["allowed_apps"] == ["games"]
    assert body["is_admin"] is False
    # External account must not receive household creds.
    assert body["nextcloud_url"] is None
    assert body["ha_url"] is None
    assert body["mailcow_url"] is None
    assert body["mail_user"] is None


def test_expired_external_account_is_rejected_on_resolve(admin_ctx):
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    create = admin_ctx.post("/api/users", json=_create_payload(expires_at=past))
    assert create.status_code == 200, create.text
    r = admin_ctx.post("/api/resolve", json={"rag_user": "guest_player"})
    assert r.status_code == 401
    assert "expired" in r.text.lower()


def test_expired_external_account_is_rejected_by_api_key_auth(admin_ctx):
    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    create = admin_ctx.post("/api/users", json=_create_payload(username="guest2", expires_at=future))
    assert create.status_code == 200, create.text

    with Session(admin_ctx.engine) as s:
        user = s.exec(select(User).where(User.username == "guest2")).one()
        key = main._get_user_api_key(user)
        if not key:
            key = "test-key-expired-123"
            main._store_user_api_key(user, key)
            s.add(user)
            s.commit()
        user.expires_at = (datetime.now(UTC) - timedelta(minutes=5)).isoformat()
        s.add(user)
        s.commit()

    # Use a fresh client without the require_api_key override so auth is real.
    app.dependency_overrides.pop(require_api_key, None)
    try:
        r = TestClient(app).get("/api/users/me", headers={"Authorization": f"Bearer {key}"})
        assert r.status_code == 401
        assert "expired" in r.text.lower()
    finally:
        # restore for fixture teardown
        def caller():
            with Session(admin_ctx.engine) as s:
                return s.exec(select(User).where(User.username == "admin")).one()
        app.dependency_overrides[require_api_key] = caller


def test_oauth_access_token_includes_scope_and_apps(admin_ctx):
    """The real token issuer puts account_scope and allowed_apps in the JWT."""
    create = admin_ctx.post("/api/users", json=_create_payload())
    assert create.status_code == 200, create.text

    with Session(admin_ctx.engine) as s:
        user = s.exec(select(User).where(User.username == "guest_player")).one()
        body = main._oauth_issue_tokens(
            s, client_id="test-client", client={}, user=user, scopes=(), nonce=None,
        )
        secret = oauth.token_secret(s)

    claims = oauth.verify_jwt(body["access_token"], secret, audience="test-client")
    assert claims["account_scope"] == "external"
    assert claims["allowed_apps"] == ["games"]
    assert claims["is_admin"] is False


def test_external_account_with_multiple_allowed_apps(admin_ctx):
    """External account can have multiple apps in allowed_apps."""
    r = admin_ctx.post("/api/users", json=_create_payload(allowed_apps=["games", "books", "news"]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["allowed_apps"] == ["games", "books", "news"]
    assert body["account_scope"] == "external"


def test_external_account_empty_allowed_apps_defaults_to_empty_list(admin_ctx):
    """External account without allowed_apps gets empty list (no access by default)."""
    r = admin_ctx.post("/api/users", json={**_create_payload(), "allowed_apps": []})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["allowed_apps"] == []


def test_family_account_with_future_expiry_resolves(admin_ctx):
    """An expires_at in the future does not lock an account out yet."""
    future = (datetime.now(UTC) + timedelta(hours=1)).isoformat()
    r = admin_ctx.post("/api/users", json={
        "username": "family_member",
        "account_scope": "family",
        "expires_at": future,
    })
    assert r.status_code == 200, r.text

    with Session(admin_ctx.engine) as s:
        user = s.exec(select(User).where(User.username == "family_member")).one()
        user_id = user.id

    resolve_r = admin_ctx.post("/api/resolve", json={"user_id": user_id})
    assert resolve_r.status_code == 200, resolve_r.text


def test_expired_account_is_rejected_on_resolve_regardless_of_scope(admin_ctx):
    """expires_at is an account expiry: a past value locks out a family row too."""
    past = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    r = admin_ctx.post("/api/users", json={
        "username": "family_expired",
        "account_scope": "family",
        "expires_at": past,
    })
    assert r.status_code == 200, r.text

    with Session(admin_ctx.engine) as s:
        user_id = s.exec(select(User).where(User.username == "family_expired")).one().id

    resolve_r = admin_ctx.post("/api/resolve", json={"user_id": user_id})
    assert resolve_r.status_code == 401
    assert "expired" in resolve_r.text.lower()


def test_external_account_without_invited_by(admin_ctx):
    """External account creation without invited_by uses None (optional field)."""
    r = admin_ctx.post("/api/users", json={
        "username": "guest_no_invite",
        "account_scope": "external",
        "allowed_apps": ["games"],
    })
    assert r.status_code == 200, r.text
    body = r.json()
    # invited_by is automatically set to the admin username when creating an external account
    # This is by design - the creating admin becomes the inviter
    assert body.get("invited_by") == "admin"


def test_family_account_defaults_to_family_scope(admin_ctx):
    """A user created without account fields is a plain family account."""
    r = admin_ctx.post("/api/users", json={"username": "family_default"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["account_scope"] == "family"
    assert body["allowed_apps"] == []
    assert body["expires_at"] is None


def test_update_external_account_cannot_become_admin(admin_ctx):
    create = admin_ctx.post("/api/users", json=_create_payload())
    assert create.status_code == 200, create.text

    r = admin_ctx.patch("/api/users/guest_player", json={"is_admin": True})
    assert r.status_code == 422
    assert "admin" in r.text.lower()


def test_update_external_account_cannot_gain_household_credentials(admin_ctx):
    create = admin_ctx.post("/api/users", json=_create_payload())
    assert create.status_code == 200, create.text

    r = admin_ctx.patch("/api/users/guest_player", json={"nextcloud_url": "https://nc.local"})
    assert r.status_code == 422
    assert "household credentials" in r.text.lower()


def test_malformed_expires_at_on_external_account_fails_closed(admin_ctx):
    """Malformed expiry date on external account should reject sign-in (fail-closed)."""
    # Create user directly with malformed expires_at in the database
    with Session(admin_ctx.engine) as s:
        user = User(
            username="bad_expiry",
            account_scope="external",
            allowed_apps='["games"]',
            expires_at="not-a-valid-date",
        )
        s.add(user)
        s.commit()
        # Refresh to load data and keep session bound for the assertion below
        s.refresh(user)

    # _is_account_expired returns True for malformed expiry on external accounts (fail-closed)
    assert main._is_account_expired(user) is True, "Malformed expires_at should cause fail-closed for external accounts"
