"""Settings > Voice > Help Jarvis hear me: off by default, and a child's set by a parent."""
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity import user_cleanup, wake_voice
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import User, UserWakeVoiceSetting


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(username="pat", display_name="Pat", family_role="father"))
        session.add(User(username="mom", display_name="Mom", family_role="mother"))
        session.add(User(username="robin", display_name="Robin", family_role="child", mother_username="mom"))
        session.add(User(username="casey", display_name="Casey", family_role="adult_child"))
        session.commit()
        yield session


@pytest.fixture(name="as_user")
def as_user_fixture(session: Session):
    main.engine = session.bind
    app.dependency_overrides[require_internal] = lambda: True

    def _as(username: str) -> TestClient:
        user = session.exec(select(User).where(User.username == username)).first()
        app.dependency_overrides[require_api_key] = lambda: user
        return TestClient(app)

    yield _as
    app.dependency_overrides = {}


def test_off_by_default(as_user):
    body = as_user("casey").get("/api/users/me/wake-voice").json()
    assert body["settings"] == {"enabled": False}
    assert body["can_change"] is True
    assert body["managed_by_parent"] is False
    assert body["chosen"] is False


def test_a_grown_member_switches_their_own(as_user, session):
    client = as_user("casey")
    body = client.put("/api/users/me/wake-voice", json={"settings": {"enabled": True}}).json()
    assert body["settings"]["enabled"] is True
    assert body["chosen"] is True
    assert session.get(UserWakeVoiceSetting, "casey").updated_by == "casey"
    assert client.put("/api/users/me/wake-voice", json={"settings": {"enabled": False}}).json()["settings"]["enabled"] is False


def test_unknown_keys_and_non_bools_are_refused(as_user):
    client = as_user("casey")
    assert client.put("/api/users/me/wake-voice", json={"settings": {"transcript": True}}).status_code == 422
    assert client.put("/api/users/me/wake-voice", json={"settings": {"enabled": "yes"}}).status_code == 422


def test_a_child_reads_but_cannot_change(as_user):
    client = as_user("robin")
    body = client.get("/api/users/me/wake-voice").json()
    assert body["settings"]["enabled"] is False
    assert body["managed_by_parent"] is True
    assert body["can_change"] is False
    assert client.put("/api/users/me/wake-voice", json={"settings": {"enabled": True}}).status_code == 403
    assert client.put("/api/users/robin/wake-voice", json={"settings": {"enabled": True}}).status_code == 403


def test_a_parent_turns_it_on_for_their_child(as_user, session):
    client = as_user("mom")
    assert client.get("/api/users/robin/wake-voice").json()["can_change"] is True
    body = client.put("/api/users/robin/wake-voice", json={"settings": {"enabled": True}}).json()
    assert body["settings"]["enabled"] is True
    row = session.get(UserWakeVoiceSetting, "robin")
    session.refresh(row)
    assert row.updated_by == "mom"
    # The child reads the parent's choice, still read-only.
    mine = as_user("robin").get("/api/users/me/wake-voice").json()
    assert mine["settings"]["enabled"] is True
    assert mine["can_change"] is False


def test_nobody_else_reads_or_sets_it(as_user):
    assert as_user("casey").get("/api/users/robin/wake-voice").status_code == 403
    assert as_user("casey").put("/api/users/robin/wake-voice", json={"settings": {"enabled": True}}).status_code == 403
    # A grown member's switch is their own, even to a parent.
    assert as_user("mom").get("/api/users/casey/wake-voice").status_code == 403
    assert as_user("mom").put("/api/users/casey/wake-voice", json={"settings": {"enabled": True}}).status_code == 403
    assert as_user("mom").get("/api/users/nobody/wake-voice").status_code == 404


def test_the_internal_route_answers_the_gateway(as_user):
    as_user("mom").put("/api/users/robin/wake-voice", json={"settings": {"enabled": True}})
    body = as_user("mom").get("/api/internal/wake-voice/robin").json()
    assert body == {"username": "robin", "enabled": True, "is_minor": True}
    off = as_user("mom").get("/api/internal/wake-voice/casey").json()
    assert off == {"username": "casey", "enabled": False, "is_minor": False}


def test_forget_user_drops_the_row(session):
    wake_voice.save(session, "casey", {"enabled": True}, "casey")
    wake_voice.forget_user(session, "casey")
    assert session.get(UserWakeVoiceSetting, "casey") is None


def test_the_account_cleanup_registry_includes_the_setting():
    assert "userwakevoicesetting" in {entry.table for entry in user_cleanup.USER_TABLES}
    assert user_cleanup.registry_gaps() == []
