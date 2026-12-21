"""Per-user service credentials: own creds first, household fallback where documented.

Policy under test (services/identity/main.py):

* A user's own HA / Music Assistant / Audiobookshelf / Nextcloud credentials are
  always used when they are configured.
* The system default user (``is_system_default``, or id 1, or username
  "default", i.e. "User 1" even after a rename) owns the shared credentials.
* Audiobookshelf and Music Assistant always fall back to the household default
  login when a person has no usable login of their own, with no admin grant.
* Home Assistant and Nextcloud may be borrowed only when an admin explicitly
  granted that service to the user; without a grant the service is absent.
"""
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as identity_main
from services.identity.crypto import encrypt
from services.identity.main import app, get_session, require_api_key, require_internal
from services.identity.models import User, UserCredentialShare

SHARED = "default"


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            User(
                username=SHARED,
                display_name="User 1",
                is_admin=True,
                is_system_default=True,
                ha_url="http://ha.shared",
                ha_token_enc=encrypt("shared-ha-token"),
                mass_url="http://ma.shared:8095",
                mass_token_enc=encrypt("shared-ma-token"),
                audiobookshelf_url="http://abs.shared",
                audiobookshelf_user="shared-abs-user",
                audiobookshelf_api_key_enc=encrypt("shared-abs-key"),
                nextcloud_url="http://nc.shared",
                nextcloud_user="shared-nc-user",
                nextcloud_pass_enc=encrypt("shared-nc-pass"),
                skylight_url="http://skylight.shared",
                skylight_email="shared@skylight",
                skylight_pass_enc=encrypt("shared-skylight-pass"),
            )
        )
        # Bob configured his own HA + Audiobookshelf, but no Music Assistant.
        session.add(
            User(
                username="bob",
                is_admin=False,
                ha_url="http://ha.bob",
                ha_token_enc=encrypt("bob-ha-token"),
                audiobookshelf_url="http://abs.bob",
                audiobookshelf_user="bob-abs-user",
                audiobookshelf_api_key_enc=encrypt("bob-abs-key"),
            )
        )
        # Casey configured nothing at all.
        session.add(User(username="casey", is_admin=False))
        session.commit()
        yield session


@pytest.fixture(name="client")
def client_fixture(session: Session):
    identity_main.engine = session.bind
    SQLModel.metadata.create_all(identity_main.engine)
    app.dependency_overrides[require_internal] = lambda: True
    _act_as(session, SHARED)
    client = TestClient(app)
    yield client
    app.dependency_overrides = {}


def _user(session: Session, username: str) -> User:
    return session.exec(select(User).where(User.username == username)).first()


def _act_as(username_from_fixture: Session, username: str) -> None:
    """Authenticate as ``username`` using the request-scoped session.

    ``require_api_key`` and the endpoint handler share one ``get_session``
    dependency per request, so the override must take the request's session too
    -- returning an object bound to the test's own session makes the handler's
    ``session.add(user)`` fail.
    """

    def _require_as_user(request_session: Session = Depends(get_session)) -> User:
        return request_session.exec(select(User).where(User.username == username)).first()

    app.dependency_overrides[require_api_key] = _require_as_user


def _resolve(client: TestClient, username: str) -> dict:
    resp = client.post("/api/resolve", json={"rag_user": username})
    assert resp.status_code == 200, resp.text
    return resp.json()


# Resolution policy


def test_own_credentials_are_used(client: TestClient, session: Session):
    data = _resolve(client, "bob")
    assert data["ha_url"] == "http://ha.bob"
    assert data["ha_token"] == "bob-ha-token"
    assert data["audiobookshelf_url"] == "http://abs.bob"
    assert data["audiobookshelf_api_key"] == "bob-abs-key"
    assert data["credential_sources"]["home_assistant"] == "own"
    assert data["credential_sources"]["audiobookshelf"] == "own"
    assert data.get("shared_credential_owner") is None


def test_unconfigured_music_assistant_uses_household_default_without_a_grant(client: TestClient):
    """Bob has no Music Assistant credentials; the household default login is
    always the documented fallback for Music Assistant, with no grant needed."""
    data = _resolve(client, "bob")
    assert data["mass_url"] == "http://ma.shared:8095"
    assert data["mass_token"] == "shared-ma-token"
    assert data["credential_sources"]["music_assistant"] == "household"
    assert data.get("shared_credential_owner") is None
    # Other shared-able services still need a grant.
    assert data["nextcloud_url"] is None


def test_user_with_nothing_configured_gets_household_abs_and_ma_fallbacks(client: TestClient):
    data = _resolve(client, "casey")
    # Audiobookshelf and Music Assistant always fall back to the household login.
    assert data["audiobookshelf_url"] == "http://abs.shared"
    assert data["audiobookshelf_user"] == "shared-abs-user"
    assert data["audiobookshelf_api_key"] == "shared-abs-key"
    assert data["mass_url"] == "http://ma.shared:8095"
    assert data["mass_token"] == "shared-ma-token"
    # Home Assistant and Nextcloud still require an admin grant.
    for key in ("ha_url", "ha_token", "nextcloud_url", "nextcloud_pass"):
        assert data[key] is None, f"{key} must not be borrowed: {data}"
    assert (
        {k: v for k, v in data["credential_sources"].items() if k != "skylight"}
    ) == {
        "home_assistant": "absent",
        "music_assistant": "household",
        "audiobookshelf": "household",
        "nextcloud": "absent",
        # The household abuse.ch key needs no grant, but this household has none.
        "abuse_ch": "absent",
        # Nor the household Google Books key.
        "google_books": "absent",
    }, data["credential_sources"]
    # Skylight is one shared system account, so it is the documented exception.
    assert data["credential_sources"]["skylight"] == "shared"
    assert data.get("shared_credential_owner") is None


def test_partial_abs_login_keeps_own_key_and_fills_household_url(client: TestClient, session: Session):
    """Madelyn's live case: an API key without a saved URL uses the household URL."""
    session.add(User(
        username="partial",
        is_admin=False,
        audiobookshelf_user="partial-user",
        audiobookshelf_api_key_enc=encrypt("partial-abs-key"),
    ))
    session.commit()
    data = _resolve(client, "partial")
    assert data["audiobookshelf_url"] == "http://abs.shared"
    assert data["audiobookshelf_user"] == "partial-user"
    assert data["audiobookshelf_api_key"] == "partial-abs-key"
    assert data["credential_sources"]["audiobookshelf"] == "own"


def test_granted_user_borrows_only_the_granted_service(client: TestClient, session: Session):
    _act_as(session, SHARED)
    resp = client.put(
        "/api/users/bob/credential-shares", json={"services": ["music_assistant"]}
    )
    assert resp.status_code == 200, resp.text

    data = _resolve(client, "bob")
    # Granted: the shared Music Assistant credentials.
    assert data["mass_url"] == "http://ma.shared:8095"
    assert data["mass_token"] == "shared-ma-token"
    assert data["credential_sources"]["music_assistant"] == "granted"
    assert data["shared_credential_owner"] == SHARED
    # Not granted: still absent, even though the shared account has credentials.
    assert data["nextcloud_url"] is None
    assert data["credential_sources"]["nextcloud"] == "absent"
    # And the user's own credentials still win over the shared ones.
    assert data["ha_url"] == "http://ha.bob"
    assert data["credential_sources"]["home_assistant"] == "own"


def test_system_default_user_owns_the_shared_credentials(client: TestClient):
    data = _resolve(client, SHARED)
    assert data["mass_token"] == "shared-ma-token"
    assert data["audiobookshelf_api_key"] == "shared-abs-key"
    assert data["credential_sources"]["music_assistant"] == "own"
    assert data["credential_sources"]["audiobookshelf"] == "own"
    assert data.get("shared_credential_owner") is None


def test_renamed_default_user_is_still_the_shared_owner(client: TestClient, session: Session):
    """"User 1" may be renamed: is_system_default, not the username, decides."""
    shared = _user(session, SHARED)
    shared.username = "alex"
    shared.display_name = "Alex"
    session.add(shared)
    session.commit()

    _act_as(session, "alex")
    assert client.put(
        "/api/users/bob/credential-shares", json={"services": ["music_assistant"]}
    ).status_code == 200

    data = _resolve(client, "bob")
    assert data["mass_token"] == "shared-ma-token"
    assert data["shared_credential_owner"] == "alex"


def test_grant_to_a_user_with_no_shared_credentials_fails_loudly(
    client: TestClient, session: Session
):
    """A grant with nothing to borrow must not silently invent credentials."""
    shared = _user(session, SHARED)
    shared.mass_url = None
    shared.mass_token_enc = None
    session.add(shared)
    session.commit()
    _act_as(session, SHARED)
    client.put("/api/users/casey/credential-shares", json={"services": ["music_assistant"]})

    data = _resolve(client, "casey")
    assert data["mass_url"] is None
    assert data["mass_token"] is None
    assert data["credential_sources"]["music_assistant"] == "absent"
    assert data.get("shared_credential_owner") is None


def test_skylight_prefers_the_users_own_account(client: TestClient, session: Session):
    casey = _user(session, "casey")
    casey.skylight_url = "http://skylight.casey"
    casey.skylight_email = "casey@skylight"
    casey.skylight_pass_enc = encrypt("casey-skylight-pass")
    session.add(casey)
    session.commit()

    data = _resolve(client, "casey")
    assert data["skylight_email"] == "casey@skylight"
    assert data["skylight_pass"] == "casey-skylight-pass"
    assert data["credential_sources"]["skylight"] == "own"

    # Somebody without their own Skylight account uses the shared system one.
    other = _resolve(client, "bob")
    assert other["skylight_email"] == "shared@skylight"
    assert other["credential_sources"]["skylight"] == "shared"


# Grant endpoints


def test_admin_can_opt_in_for_itself(client: TestClient, session: Session):
    _act_as(session, SHARED)
    resp = client.put(
        "/api/users/default/credential-shares", json={"services": ["audiobookshelf"]}
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["services"] == ["audiobookshelf"]
    assert body["granted_by"] == SHARED
    assert body["shared_owner"] == SHARED


def test_admin_can_grant_another_user(client: TestClient, session: Session):
    _act_as(session, SHARED)
    resp = client.put(
        "/api/users/casey/credential-shares",
        json={"services": ["music_assistant", "audiobookshelf"], "note": "family plan"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["services"] == ["audiobookshelf", "music_assistant"]

    read = client.get("/api/users/casey/credential-shares")
    assert read.status_code == 200
    assert read.json()["granted_by"] == SHARED
    assert read.json()["note"] == "family plan"


def test_non_admin_cannot_grant_anything(client: TestClient, session: Session):
    _act_as(session, "bob")
    for target in ("bob", "casey"):
        resp = client.put(f"/api/users/{target}/credential-shares", json={"services": ["music_assistant"]})
        assert resp.status_code == 403, f"{target}: {resp.text}"
    assert _resolve(client, "casey")["nextcloud_url"] is None


def test_grant_list_is_validated(client: TestClient, session: Session):
    _act_as(session, SHARED)
    resp = client.put(
        "/api/users/casey/credential-shares", json={"services": ["music_assistant", "dropbox"]}
    )
    assert resp.status_code == 400
    assert "dropbox" in resp.text
    assert client.get("/api/users/casey/credential-shares").json()["services"] == []


def test_empty_list_revokes_the_grant(client: TestClient, session: Session):
    _act_as(session, SHARED)
    client.put("/api/users/casey/credential-shares", json={"services": ["nextcloud"]})
    assert _resolve(client, "casey")["nextcloud_url"] == "http://nc.shared"

    resp = client.put("/api/users/casey/credential-shares", json={"services": []})
    assert resp.status_code == 200
    assert resp.json()["services"] == []
    data = _resolve(client, "casey")
    assert data["nextcloud_url"] is None
    assert data["credential_sources"]["nextcloud"] == "absent"
    # Music Assistant keeps the always-available household default.
    assert data["mass_token"] == "shared-ma-token"
    assert data["credential_sources"]["music_assistant"] == "household"


def test_unknown_user_is_404(client: TestClient, session: Session):
    _act_as(session, SHARED)
    # A known user works, so the 404 below is about the user, not a missing route.
    assert client.get("/api/users/bob/credential-shares").status_code == 200
    assert client.get("/api/users/nobody/credential-shares").status_code == 404
    assert client.put("/api/users/nobody/credential-shares", json={"services": []}).status_code == 404


def test_user_can_read_own_shares_but_not_another_users(client: TestClient, session: Session):
    _act_as(session, SHARED)
    client.put("/api/users/bob/credential-shares", json={"services": ["nextcloud"]})

    _act_as(session, "bob")
    own = client.get("/api/users/bob/credential-shares")
    assert own.status_code == 200
    assert own.json()["services"] == ["nextcloud"]
    assert client.get("/api/users/default/credential-shares").status_code == 403


# The grant audit trail: creation, update and revocation, each one an event


def _share_events(client: TestClient, username: str) -> list[dict]:
    resp = client.get("/api/admin/audit", params={"target": username, "action": "credential.share"})
    assert resp.status_code == 200, resp.text
    return resp.json()["events"]


def test_grant_creation_is_audited(client: TestClient, session: Session):
    _act_as(session, SHARED)
    assert client.put("/api/users/casey/credential-shares", json={"services": ["nextcloud"]}).status_code == 200
    events = _share_events(client, "casey")
    assert len(events) == 1
    event = events[0]
    assert event["actor"] == SHARED
    assert event["target"] == "casey"
    changes = {c["field"]: c for c in event["changes"]}
    assert changes["shared_services"] == {"field": "shared_services", "change": "created", "to": ["nextcloud"]}


def test_grant_update_is_audited_with_before_and_after(client: TestClient, session: Session):
    _act_as(session, SHARED)
    assert client.put("/api/users/casey/credential-shares", json={"services": ["nextcloud"]}).status_code == 200
    assert client.put("/api/users/casey/credential-shares", json={"services": ["home_assistant", "nextcloud"]}).status_code == 200
    events = _share_events(client, "casey")
    assert len(events) == 2
    # Newest first: the update is the first event.
    changes = {c["field"]: c for c in events[0]["changes"]}
    assert changes["shared_services"] == {
        "field": "shared_services",
        "change": "updated",
        "from": ["nextcloud"],
        "to": ["home_assistant", "nextcloud"],
    }


def test_grant_revocation_is_audited(client: TestClient, session: Session):
    _act_as(session, SHARED)
    assert client.put("/api/users/casey/credential-shares", json={"services": ["nextcloud"]}).status_code == 200
    assert client.put("/api/users/casey/credential-shares", json={"services": []}).status_code == 200
    events = _share_events(client, "casey")
    # Newest first: the revocation is the first event.
    changes = {c["field"]: c for c in events[0]["changes"]}
    assert changes["shared_services"] == {
        "field": "shared_services",
        "change": "revoked",
        "from": ["nextcloud"],
        "to": [],
    }


def test_regranting_the_same_services_is_not_audited_again(client: TestClient, session: Session):
    """No change, no event: a no-op save must not manufacture a grant trail."""
    _act_as(session, SHARED)
    assert client.put("/api/users/casey/credential-shares", json={"services": ["nextcloud"]}).status_code == 200
    assert client.put("/api/users/casey/credential-shares", json={"services": ["nextcloud"]}).status_code == 200
    assert len(_share_events(client, "casey")) == 1


def test_a_revoked_grant_is_audited_even_when_the_row_is_unreadable(client: TestClient, session: Session):
    """A grant row whose stored JSON is corrupt still counts: revoking it is a
    change, and the audit trail must say so rather than stay silent."""
    session.add(UserCredentialShare(username="casey", services="not-json", granted_by=SHARED))
    session.commit()
    _act_as(session, SHARED)
    assert client.put("/api/users/casey/credential-shares", json={"services": []}).status_code == 200
    changes = {c["field"]: c for c in _share_events(client, "casey")[0]["changes"]}
    assert changes["shared_services"]["change"] == "revoked"


def test_grant_audit_names_services_and_never_secret_values(client: TestClient, session: Session):
    _act_as(session, SHARED)
    client.put("/api/users/casey/credential-shares", json={"services": ["nextcloud", "home_assistant"]})
    events = _share_events(client, "casey")
    raw = client.get("/api/admin/audit", params={"target": "casey"}).text
    assert events[0]["changes"] == [{"field": "shared_services", "change": "created", "to": ["home_assistant", "nextcloud"]}]
    assert "secret" not in raw and "nextcloud_pass" not in raw and "ha_token" not in raw


def test_deleting_a_user_drops_their_grant(client: TestClient, session: Session):
    _act_as(session, SHARED)
    client.put("/api/users/casey/credential-shares", json={"services": ["nextcloud"]})
    assert client.delete("/api/users/casey").status_code == 200

    # Re-create the user: the stale grant must not come back with them.
    session.add(User(username="casey", is_admin=False))
    session.commit()
    data = _resolve(client, "casey")
    assert data["nextcloud_url"] is None
    assert data["credential_sources"]["nextcloud"] == "absent"


def test_deleting_a_user_drops_their_weather_place(client: TestClient, session: Session):
    from services.identity.models import UserWeatherSetting

    _act_as(session, SHARED)
    session.add(UserWeatherSetting(username="casey", data='{"location": {"latitude": 35, "longitude": -85}}'))
    session.commit()
    assert client.delete("/api/users/casey").status_code == 200
    session.expire_all()
    assert session.get(UserWeatherSetting, "casey") is None


# Self-service credential writes


def test_self_service_can_set_the_audiobookshelf_api_key(client: TestClient, session: Session):
    """PATCH /api/users/me used to ignore audiobookshelf_api_key, so a user
    could never set their own ABS key (only an admin could)."""
    _act_as(session, "casey")
    resp = client.patch(
        "/api/users/me",
        json={"audiobookshelf_url": "http://abs.casey", "audiobookshelf_api_key": "casey-abs-key"},
    )
    assert resp.status_code == 200, resp.text

    data = _resolve(client, "casey")
    assert data["audiobookshelf_url"] == "http://abs.casey"
    assert data["audiobookshelf_api_key"] == "casey-abs-key"
    assert _user(session, "casey").audiobookshelf_api_key_enc != "casey-abs-key"
