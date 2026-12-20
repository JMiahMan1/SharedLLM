

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import User


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


@pytest.fixture(name="client")
def client_fixture(session: Session):
    main.engine = session.bind
    assert main.engine is not None
    SQLModel.metadata.create_all(main.engine)

    from services.identity.seed import seed_from_env

    seed_from_env(session, force=True)

    admin_user = session.exec(select(User).where(User.username == "default")).first()
    assert admin_user is not None
    admin_user.is_admin = True
    session.add(admin_user)
    session.commit()

    app.dependency_overrides[require_api_key] = lambda: admin_user
    app.dependency_overrides[require_internal] = lambda: True

    client = TestClient(app)
    yield client
    app.dependency_overrides = {}


class _FakeResponse:
    def __init__(self, status, payload):
        self.status = status
        self._payload = payload

    async def json(self):
        return self._payload


class _FakeClient:
    """Answers the four onboarding scans by URL shape."""

    def __init__(self, routes):
        self.routes = routes

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def get(self, url, **kwargs):
        for fragment, (status, payload) in self.routes.items():
            if fragment in url:
                return _FakeResponse(status, payload)
        return _FakeResponse(404, {})

    post = get


def _install(monkeypatch, routes):
    monkeypatch.setattr(main, "get_client", lambda: _FakeClient(routes))


def _configure_mailcow(session: Session):
    """Mailcow is configuration, not a built-in default: the test must set it."""
    from services.identity.main import encrypt

    user = session.exec(select(User).where(User.username == "default")).first()
    user.mailcow_url = "https://mail.example.com"
    user.mailcow_api_key_enc = encrypt("mailcow-test-key")
    session.add(user)
    session.commit()


HA_STATES = [
    {
        "entity_id": "person.mom",
        "attributes": {"friendly_name": "Mom"},
    },
    {
        "entity_id": "person.kiddo",
        "attributes": {"friendly_name": "Kiddo"},
    },
]

NC_USERS = {"ocs": {"meta": {"status": "ok"}, "data": {"users": ["mom", "kiddo"]}}}
NC_MOM = {"ocs": {"data": {"display-name": "Mom", "email": "mom@example.com"}}}

ABS_USERS = {
    "users": [
        {"username": "mom", "name": "Mom"},
        {"username": "kiddo", "name": "Kiddo"},
    ]
}

# MailCow's GET /api/v1/get/mailbox/all returns a JSON list; mailbox objects
# carry username/local_part/domain/name/active and no ``email`` key.
MAILBOXES = [
    {"username": "mom@example.com", "local_part": "mom", "domain": "example.com", "name": "Mom", "active": True},
    {"username": "kiddo@example.com", "local_part": "kiddo", "domain": "example.com", "name": "Kiddo", "active": True},
    {"username": "admin@example.com", "local_part": "admin", "domain": "example.com", "name": "Admin", "active": True},
    {"username": "postmaster@example.com", "local_part": "postmaster", "domain": "example.com", "name": "Postmaster", "active": True},
]


def test_discovery_merges_all_four_sources(client, monkeypatch, session: Session):
    _configure_mailcow(session)
    _install(
        monkeypatch,
        {
            "/api/states": (200, HA_STATES),
            "cloud/users?": (200, NC_USERS),
            "cloud/users/mom": (200, NC_MOM),
            "/api/users": (200, ABS_USERS),
            "/api/v1/get/mailbox/all": (200, MAILBOXES),
        },
    )

    resp = client.get("/api/auth/discover")
    assert resp.status_code == 200
    users = {u["username"]: u for u in resp.json()["users"]}

    # The admin account already exists in Jarvis, so it is never offered.
    assert "admin" not in users
    assert set(users) == {"mom", "kiddo"}

    mom = users["mom"]
    assert mom["source"] == "Home Assistant + Nextcloud + Audiobookshelf + Mailcow"
    assert mom["ha_person_id"] == "person.mom"
    assert mom["nc_username"] == "mom"
    assert mom["abs_username"] == "mom"
    assert mom["mail_address"] == "mom@example.com"
    assert mom["mailcow_address"] == "mom@example.com"
    assert mom["mail_active"] is True
    # A real display name beats the login handle, and the email comes from
    # Nextcloud when it is there.
    assert mom["display_name"] == "Mom"
    assert mom["email"] == "mom@example.com"


def test_discovery_uses_mailcow_address_when_nextcloud_has_no_email(client, monkeypatch, session: Session):
    _configure_mailcow(session)
    _install(
        monkeypatch,
        {
            "/api/v1/get/mailbox/all": (200, MAILBOXES),
        },
    )

    resp = client.get("/api/auth/discover")
    users = {u["username"]: u for u in resp.json()["users"]}

    assert users["mom"]["source"] == "Mailcow"
    assert users["mom"]["email"] == "mom@example.com"
    assert users["mom"]["display_name"] == "Mom"


def test_discovery_reports_source_failures_without_failing(client, monkeypatch, session: Session):
    _configure_mailcow(session)
    _install(
        monkeypatch,
        {
            "/api/states": (200, HA_STATES),
            "/api/v1/get/mailbox/all": (500, {}),
        },
    )

    resp = client.get("/api/auth/discover")
    assert resp.status_code == 200
    body = resp.json()
    assert any("Mailcow" in w for w in body["warnings"])
    # Home Assistant still produced results despite Mailcow failing.
    assert {u["username"] for u in body["users"]} == {"mom", "kiddo"}


def test_discovery_backfills_existing_jarvis_users_instead_of_only_skipping(client, monkeypatch, session: Session):
    _configure_mailcow(session)
    session.add(User(username="mom", is_admin=False))
    session.commit()

    _install(
        monkeypatch,
        {
            "/api/states": (200, HA_STATES),
            "/api/v1/get/mailbox/all": (200, MAILBOXES),
        },
    )

    resp = client.get("/api/auth/discover")
    assert {u["username"] for u in resp.json()["users"]} == {"kiddo"}
    mom = session.exec(select(User).where(User.username == "mom")).first()
    assert mom is not None
    assert mom.mailcow_address == "mom@example.com"
    # Canonical email was empty, so discovery links it to the mailbox address.
    assert mom.email == "mom@example.com"
    assert mom.mail_user == "mom@example.com"
    assert mom.mailcow_url == "https://mail.example.com"
    assert not any("example.com" in w or "keeps email" in w for w in resp.json()["warnings"])


def test_discovery_keeps_a_different_existing_email_and_reports_a_conflict(client, monkeypatch, session: Session):
    _configure_mailcow(session)
    session.add(User(username="mom", is_admin=False, email="personal@example.test"))
    session.commit()

    _install(
        monkeypatch,
        {
            "/api/states": (200, HA_STATES),
            "/api/v1/get/mailbox/all": (200, MAILBOXES),
        },
    )

    resp = client.get("/api/auth/discover")
    assert resp.status_code == 200
    body = resp.json()
    assert {u["username"] for u in body["users"]} == {"kiddo"}
    # The member's own non-empty email is never silently overwritten.
    assert any(
        "mom" in w and "personal@example.test" in w and "mom@example.com" in w
        for w in body["warnings"]
    ), body["warnings"]
    mom = session.exec(select(User).where(User.username == "mom")).first()
    assert mom is not None
    assert mom.email == "personal@example.test"
    assert mom.mailcow_address == "mom@example.com"


def test_mailcow_discovery_calls_get_mailbox_all_with_x_api_key_and_parses_list(client, monkeypatch, session: Session):
    _configure_mailcow(session)
    calls = []

    class _RecordingResponse:
        def __init__(self, status, payload):
            self.status = status
            self._payload = payload

        async def json(self):
            return self._payload

    class _RecordingClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def get(self, url, **kwargs):
            calls.append((url, dict(kwargs.get("headers") or {})))
            if url.endswith("/api/v1/get/mailbox/all"):
                return _RecordingResponse(200, [
                    # username present: full address comes from username.
                    {"username": "Mom@Example.com", "local_part": "mom", "domain": "example.com",
                     "name": "Mom", "active": True},
                    # username absent: full address is built from local_part@domain,
                    # and the active flag/name are preserved.
                    {"local_part": "kiddo", "domain": "example.com", "name": "Kiddo Name", "active": False},
                    {"username": "admin@example.com", "local_part": "admin", "domain": "example.com",
                     "name": "Admin", "active": True},
                    {"username": "postmaster@example.com", "local_part": "postmaster",
                     "domain": "example.com", "name": "Postmaster", "active": True},
                ])
            return _RecordingResponse(404, {})

    monkeypatch.setattr(main, "get_client", lambda: _RecordingClient())

    resp = client.get("/api/auth/discover")
    assert resp.status_code == 200, resp.text
    users = {u["username"]: u for u in resp.json()["users"]}
    assert set(users) == {"mom", "kiddo"}
    assert users["mom"]["mailcow_address"] == "Mom@Example.com"
    assert users["kiddo"]["mailcow_address"] == "kiddo@example.com"
    assert users["kiddo"]["display_name"] == "Kiddo Name"
    assert users["kiddo"]["mail_active"] is False
    assert users["mom"]["mail_active"] is True

    mailbox_calls = [(url, headers) for url, headers in calls if "/api/v1/get/mailbox/all" in url]
    assert len(mailbox_calls) == 1
    url, headers = mailbox_calls[0]
    assert url == "https://mail.example.com/api/v1/get/mailbox/all"
    assert headers.get("X-API-Key") == "mailcow-test-key"
    assert "Authorization" not in headers


def test_mailcow_fields_round_trip_through_creation_and_update(client, session: Session):
    resp = client.post(
        "/api/users",
        json={
            "username": "sarah",
            "password": "hunter2hunter2",
            "mailcow_url": "https://mail.example.com",
            "mailcow_api_key": "mc-key-123",
            "mail_user": "sarah@example.com",
            "mailcow_address": "sarah@example.com",
            "email": "  sarah@example.com  ",
        },
    )
    assert resp.status_code in (200, 201), resp.text
    created = resp.json()
    assert created.get("username") == "sarah"
    assert created["mail_user"] == "sarah@example.com"
    assert created["mailcow_address"] == "sarah@example.com"
    assert created["email"] == "sarah@example.com"

    # The API key is stored encrypted and never returned in plaintext.
    assert "mc-key-123" not in resp.text

    patched = client.patch("/api/users/sarah", json={
        "email": "  sarah.new@example.com  ",
        "mailcow_address": "sarah.new@example.com",
    })
    assert patched.status_code == 200, patched.text
    assert patched.json()["email"] == "sarah.new@example.com"
    assert patched.json()["mailcow_address"] == "sarah.new@example.com"
    session.expire_all()
    sarah = session.exec(select(User).where(User.username == "sarah")).first()
    assert sarah is not None
    assert sarah.email == "sarah.new@example.com"
    assert sarah.mailcow_address == "sarah.new@example.com"


def test_discovery_warns_instead_of_guessing_when_mailcow_is_unset(client, monkeypatch):
    """No hardcoded Mailcow host: unconfigured means a visible warning, not a
    silent scan of a guessed address."""
    _install(monkeypatch, {"/api/states": (200, HA_STATES)})

    body = client.get("/api/auth/discover").json()

    assert any("mailcow_url" in w for w in body["warnings"])
    assert {u["username"] for u in body["users"]} == {"mom", "kiddo"}
    assert all("Mailcow" not in u["source"] for u in body["users"])
