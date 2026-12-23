"""Calendar settings persist private CalDAV connectors and dedupe/feed keys.

The execution calendar service reads ``calendar_settings.private_calendars``
(entries need a plaintext ``password`` at runtime), ``priority_wins`` and
``ical_feed_visibility``. Identity is the credential store: passwords are
encrypted at rest, never returned by the settings API, and decrypted only on
the runtime path that feeds the execution service.
"""
import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import User, UserCalendarSetting


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


@pytest.fixture(name="client")
def client_fixture(session: Session):
    main.engine = session.bind
    from services.identity.seed import seed_from_env
    seed_from_env(session, force=True)
    user = session.exec(select(User).where(User.username == "default")).first()
    app.dependency_overrides[require_api_key] = lambda: user
    app.dependency_overrides[require_internal] = lambda: True
    yield TestClient(app)
    app.dependency_overrides = {}


def _stored(session: Session) -> dict:
    row = session.exec(
        select(UserCalendarSetting).where(UserCalendarSetting.username == "default")
    ).first()
    return json.loads(row.data) if row and row.data else {}


def test_private_calendars_are_stored_encrypted(client, session):
    resp = client.put("/api/calendar/settings", json={"private_calendars": [
        {"kind": "mailcow", "base_url": "https://mail.example.test", "username": "someone@example.test",
         "password": "app-password-1", "read_only": False},
    ]})
    assert resp.status_code == 200
    stored = _stored(session)
    entry = stored["private_calendars"][0]
    # The plaintext never touches storage; the secret lives in password_enc.
    assert "password" not in entry
    assert entry["password_enc"] != "app-password-1"
    assert entry["kind"] == "mailcow"
    assert entry["base_url"] == "https://mail.example.test"
    assert entry["read_only"] is False
    # The API response never carries the secret either.
    body = resp.json()["settings"]["private_calendars"][0]
    assert "password" not in body and "password_enc" not in body
    assert body["has_password"] is True


def test_get_never_returns_a_password(client):
    client.put("/api/calendar/settings", json={"private_calendars": [
        {"kind": "nextcloud", "base_url": "https://nc.example.test", "username": "owner", "password": "pw"},
    ]})
    entry = client.get("/api/calendar/settings").json()["settings"]["private_calendars"][0]
    assert "password" not in entry and "password_enc" not in entry
    assert entry["has_password"] is True


def test_runtime_load_decrypts_for_execution(client, session):
    client.put("/api/calendar/settings", json={"private_calendars": [
        {"kind": "sogo", "base_url": "https://sogo.example.test", "username": "owner", "password": "hunter2"},
    ]})
    settings = main._load_calendar_settings(session, "default")
    entry = settings["private_calendars"][0]
    assert entry["password"] == "hunter2"
    assert "password_enc" not in entry


def test_round_trip_without_password_keeps_the_stored_secret(client, session):
    client.put("/api/calendar/settings", json={"private_calendars": [
        {"kind": "caldav", "base_url": "https://cal.example.test/", "username": "Owner", "password": "pw-1"},
    ]})
    # The settings page round-trips what GET returned (has_password, no password).
    entry = client.get("/api/calendar/settings").json()["settings"]["private_calendars"][0]
    entry.pop("has_password")
    resp = client.put("/api/calendar/settings", json={"private_calendars": [entry]})
    assert resp.status_code == 200
    stored = _stored(session)["private_calendars"][0]
    assert main.decrypt(stored["password_enc"]) == "pw-1"
    # Kind/username matching is case- and trailing-slash-insensitive.
    assert stored["base_url"] == "https://cal.example.test/"


def test_new_entry_without_password_is_refused(client, session):
    resp = client.put("/api/calendar/settings", json={"private_calendars": [
        {"kind": "mailcow", "base_url": "https://mail.example.test", "username": "someone@example.test"},
    ]})
    assert resp.status_code == 422
    assert _stored(session) == {}


@pytest.mark.parametrize("body", [
    {"private_calendars": "nope"},
    {"private_calendars": ["nope"]},
    {"private_calendars": [{"kind": "owncloud", "base_url": "https://x", "username": "u", "password": "p"}]},
    {"private_calendars": [{"kind": "mailcow", "username": "u", "password": "p"}]},
    {"private_calendars": [{"kind": "mailcow", "base_url": "https://x", "password": "p"}]},
    {"private_calendars": [{"kind": "mailcow", "base_url": "https://x", "username": "u", "password": "p", "read_only": "yes"}]},
    {"priority_wins": "yes"},
    {"ical_feed_visibility": ["https://x/feed.ics"]},
    {"ical_feed_visibility": {"https://x/feed.ics": "no"}},
])
def test_nonsense_is_refused_and_nothing_is_stored(client, session, body):
    assert client.put("/api/calendar/settings", json=body).status_code == 422
    assert _stored(session) == {}


def test_priority_wins_and_feed_visibility_are_kept(client, session):
    resp = client.put("/api/calendar/settings", json={
        "priority": {"skylight": 0, "nextcloud": 1},
        "priority_wins": True,
        "ical_feed_visibility": {"https://x/feed.ics": False, "0": True},
    })
    assert resp.status_code == 200
    settings = resp.json()["settings"]
    assert settings["priority_wins"] is True
    assert settings["ical_feed_visibility"] == {"https://x/feed.ics": False, "0": True}
    stored = _stored(session)
    assert stored["priority_wins"] is True
    assert stored["ical_feed_visibility"]["https://x/feed.ics"] is False
