"""Targeted coverage for per-user Music Assistant credential resolution in the
Identity resolve flow.

The specific guarantee: when a person has their own Music Assistant credentials,
the resolve flow uses them and must not fall back to the hardcoded/shared
household default login.
"""
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as identity_main
from services.identity import music_assistant
from services.identity.crypto import encrypt
from services.identity.main import app, get_session, require_admin_or_internal, require_api_key, require_internal
from services.identity.models import User

HOUSEHOLD = "http://music.example.test:8095"
MINE = "http://mine.example.test:8095"


def household(url=HOUSEHOLD, error=None):
    return lambda: {"url": url, "error": error}


def never_provision(*_a, **_k):
    raise AssertionError("must not make an account here")


# -- pure resolution rules ----------------------------------------------------

def test_own_token_is_kept_when_household_server_unavailable_but_fallback_exists():
    """A user who saved their own MA token keeps it even if the hub cannot name the
    household server right now. The known server address may be used, but the
    household default token must NOT be substituted."""
    res = music_assistant.resolve(
        username="kim",
        own_url=None,
        own_token="t-kim-own",
        own_user_id="u-kim",
        grant=None,
        fallback=(HOUSEHOLD, "t-household-default"),
        server_fn=household(None, "HomeHub could not say where Music Assistant is"),
        provision_fn=never_provision,
    )
    assert res.url == HOUSEHOLD
    assert res.token == "t-kim-own"
    assert res.login == "own"
    assert res.server == "household"
    assert res.user_id == "u-kim"
    assert res.error is None


def test_own_token_is_kept_when_household_server_unavailable_and_grant_exists():
    """An admin grant must not replace a user's own token."""
    res = music_assistant.resolve(
        username="kim",
        own_url=None,
        own_token="t-kim-own",
        own_user_id="u-kim",
        grant=(HOUSEHOLD, "t-granted-household"),
        fallback=(HOUSEHOLD, "t-household-default"),
        server_fn=household(None, "hub down"),
        provision_fn=never_provision,
    )
    assert res.token == "t-kim-own"
    assert res.login == "own"
    assert res.user_id == "u-kim"
    # no one else's token leaked in
    assert res.token not in {"t-granted-household", "t-household-default"}


def test_own_url_and_token_never_fall_back_to_household_default():
    """A user with their own MA server+token is resolved to that server only."""
    res = music_assistant.resolve(
        username="kim",
        own_url=MINE,
        own_token="t-kim-own",
        grant=(HOUSEHOLD, "t-granted"),
        fallback=(HOUSEHOLD, "t-household-default"),
        server_fn=lambda: pytest.fail("the hub must not be asked"),
        provision_fn=never_provision,
    )
    assert (res.url, res.token, res.server, res.login) == (MINE, "t-kim-own", "own", "own")


def test_own_token_on_known_household_server_is_not_replaced():
    """When the household server is known, a saved own token is used as-is."""
    res = music_assistant.resolve(
        username="kim",
        own_url=None,
        own_token="t-kim-own",
        own_user_id="u-kim",
        grant=(None, "t-granted"),
        fallback=(HOUSEHOLD, "t-household-default"),
        server_fn=household(),
        provision_fn=never_provision,
    )
    assert (res.url, res.token, res.login, res.user_id) == (
        HOUSEHOLD, "t-kim-own", "own", "u-kim"
    )


def test_no_own_credentials_still_falls_back_to_household_default():
    """Sanity: users without their own credentials still get the household default."""
    def refuse(*_a, **_k):
        raise music_assistant.HubUnavailable("no hub")

    res = music_assistant.resolve(
        username="kim",
        own_url=None,
        own_token=None,
        grant=None,
        fallback=(HOUSEHOLD, "t-household-default"),
        server_fn=household(),
        provision_fn=refuse,
    )
    assert (res.url, res.token, res.login) == (HOUSEHOLD, "t-household-default", "household")


# -- through the Identity resolve API ----------------------------------------

def _as(username):
    def _require(request_session: Session = Depends(get_session)) -> User:
        return request_session.exec(select(User).where(User.username == username)).first()

    app.dependency_overrides[require_api_key] = _require


def _resolve(client, username):
    resp = client.post("/api/resolve", json={"rag_user": username})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_resolve_flow_keeps_own_token_when_hub_cannot_name_household_server(monkeypatch):
    """End-to-end: /api/resolve must return the user's own MA token, not the
    household default, when the hub is unavailable but the user has credentials."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(username="default", display_name="Household", is_admin=True, is_system_default=True,
                         mass_url=HOUSEHOLD, mass_token_enc=encrypt("t-household-default")))
        session.add(User(username="kim", display_name="Kim",
                         mass_token_enc=encrypt("t-kim-own"), mass_user_id="u-kim"))
        session.commit()

    identity_main.engine = engine
    identity_main._MA_PROVISION_FAILED.clear()
    app.dependency_overrides[require_internal] = lambda: True
    app.dependency_overrides[require_admin_or_internal] = lambda: True
    # Hub cannot name the household server, but the system default has a URL/token
    # (the fallback path). The user's own token must still win.
    monkeypatch.setattr(music_assistant, "household_server",
                        lambda fresh=False: {"url": None, "error": "HomeHub could not say where Music Assistant is"})
    monkeypatch.setattr(music_assistant, "provision_account", never_provision)
    try:
        client = TestClient(app)
        data = _resolve(client, "kim")
        assert data["mass_token"] == "t-kim-own"
        assert data["mass_user_id"] == "u-kim"
        assert data["mass_url"] == HOUSEHOLD
        assert data["credential_sources"]["music_assistant"] == "own"
        assert data["mass_token"] != "t-household-default"
    finally:
        app.dependency_overrides = {}


def test_resolve_flow_keeps_own_server_credentials_over_household(monkeypatch):
    """End-to-end: /api/resolve returns the user's own server+token, never the
    household default, even when the household server is available."""
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(username="default", display_name="Household", is_admin=True, is_system_default=True,
                         mass_url=HOUSEHOLD, mass_token_enc=encrypt("t-household-default")))
        session.add(User(username="kim", display_name="Kim",
                         mass_url=MINE, mass_token_enc=encrypt("t-kim-own")))
        session.commit()

    identity_main.engine = engine
    identity_main._MA_PROVISION_FAILED.clear()
    app.dependency_overrides[require_internal] = lambda: True
    app.dependency_overrides[require_admin_or_internal] = lambda: True
    monkeypatch.setattr(music_assistant, "household_server", lambda fresh=False: {"url": HOUSEHOLD, "error": None})
    monkeypatch.setattr(music_assistant, "provision_account", never_provision)
    try:
        client = TestClient(app)
        data = _resolve(client, "kim")
        assert data["mass_url"] == MINE
        assert data["mass_token"] == "t-kim-own"
        assert data["mass_server"] == "own"
        assert data["credential_sources"]["music_assistant"] == "own"
    finally:
        app.dependency_overrides = {}
