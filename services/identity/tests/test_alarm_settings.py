"""Settings > Alarms: the default snooze length every alarm surface uses, and the default wake music."""
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as main
from services.identity import alarm_settings, user_cleanup
from services.identity.main import app, require_api_key, require_internal
from services.identity.models import User, UserAlarmSetting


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


def test_the_defaults_are_nine_minutes_and_no_music(as_user):
    body = as_user("casey").get("/api/alarm/settings").json()
    assert body["settings"] == {"default_snooze_minutes": 9, "music": {}}
    assert body["bounds"] == {"min_minutes": 1, "max_minutes": 120}
    assert body["can_change"] is True
    assert body["managed_by_parent"] is False


def test_a_grown_member_sets_their_snooze_and_wake_music(as_user, session):
    client = as_user("casey")
    body = client.put(
        "/api/alarm/settings",
        json={"settings": {"default_snooze_minutes": 12, "music": {"playlist": "Morning Coffee"}}},
    ).json()
    assert body["settings"] == {"default_snooze_minutes": 12, "music": {"playlist": "Morning Coffee"}}
    row = session.get(UserAlarmSetting, "casey")
    assert row.updated_by == "casey"
    # Reading back keeps both; changing only one keeps the other.
    assert client.get("/api/alarm/settings").json()["settings"]["default_snooze_minutes"] == 12
    only_snooze = client.put("/api/alarm/settings", json={"settings": {"default_snooze_minutes": 5}}).json()
    assert only_snooze["settings"]["music"] == {"playlist": "Morning Coffee"}
    # Clearing the music is explicit and allowed.
    cleared = client.put("/api/alarm/settings", json={"settings": {"music": {}}}).json()
    assert cleared["settings"]["music"] == {}


@pytest.mark.parametrize("value", [0, -1, 121, "soon", None, True, [9]])
def test_a_snooze_outside_the_bounds_is_refused(as_user, value):
    resp = as_user("casey").put("/api/alarm/settings", json={"settings": {"default_snooze_minutes": value}})
    assert resp.status_code == 422
    assert "default_snooze_minutes" in resp.json()["detail"]


def test_numeric_text_and_floats_are_accepted(as_user):
    client = as_user("casey")
    assert client.put("/api/alarm/settings", json={"settings": {"default_snooze_minutes": "10"}}).json()[
        "settings"
    ]["default_snooze_minutes"] == 10
    assert client.put("/api/alarm/settings", json={"settings": {"default_snooze_minutes": 7.4}}).json()[
        "settings"
    ]["default_snooze_minutes"] == 7


def test_unknown_keys_are_refused(as_user):
    client = as_user("casey")
    assert client.put("/api/alarm/settings", json={"settings": {"ring_volume": 3}}).status_code == 422
    assert client.put("/api/alarm/settings", json={"settings": {"music": {"album": "x"}}}).status_code == 422
    assert client.put("/api/alarm/settings", json={"settings": {"music": "radio"}}).status_code == 422


def test_a_child_reads_but_cannot_change(as_user):
    client = as_user("robin")
    body = client.get("/api/alarm/settings").json()
    assert body["settings"]["default_snooze_minutes"] == 9
    assert body["managed_by_parent"] is True
    assert body["can_change"] is False
    assert client.put("/api/alarm/settings", json={"settings": {"default_snooze_minutes": 15}}).status_code == 403


def test_a_parent_sets_their_childs_snooze(as_user, session):
    mom = as_user("mom")
    body = mom.put("/api/users/robin/alarm-settings", json={"settings": {"default_snooze_minutes": 6}}).json()
    assert body["settings"]["default_snooze_minutes"] == 6
    row = session.get(UserAlarmSetting, "robin")
    session.refresh(row)
    assert row.updated_by == "mom"
    # The child reads the parent's choice, still read-only.
    mine = as_user("robin").get("/api/alarm/settings").json()
    assert mine["settings"]["default_snooze_minutes"] == 6
    assert mine["can_change"] is False


def test_nobody_else_reads_or_sets_it(as_user):
    assert as_user("casey").get("/api/users/robin/alarm-settings").status_code == 403
    assert as_user("casey").put("/api/users/robin/alarm-settings", json={"settings": {"default_snooze_minutes": 4}}).status_code == 403
    assert as_user("mom").get("/api/users/casey/alarm-settings").status_code == 403
    assert as_user("mom").get("/api/users/nobody/alarm-settings").status_code == 404


def test_the_internal_route_answers_execution_with_defaults(as_user):
    as_user("casey").put("/api/alarm/settings", json={"settings": {"default_snooze_minutes": 11}})
    body = as_user("casey").get("/api/internal/alarm/settings", params={"username": "casey"}).json()
    assert body == {
        "username": "casey",
        "known_user": True,
        "settings": {"default_snooze_minutes": 11, "music": {}},
    }
    # Someone who never opened Settings still has the product default.
    fresh = as_user("casey").get("/api/internal/alarm/settings", params={"username": "pat"}).json()
    assert fresh["settings"]["default_snooze_minutes"] == 9
    # An unknown person is not a 404: the alarm still needs a snooze length.
    unknown = as_user("casey").get("/api/internal/alarm/settings", params={"username": "nobody"}).json()
    assert unknown["known_user"] is False
    assert unknown["settings"]["default_snooze_minutes"] == 9


def test_a_stored_value_outside_the_bounds_reads_back_as_the_default(session):
    row = UserAlarmSetting(username="casey", data='{"default_snooze_minutes": 9999}')
    session.add(row)
    session.commit()
    assert alarm_settings.stored(session, "casey")["default_snooze_minutes"] == 9
    # Unreadable JSON is the defaults, not a crash.
    session.add(UserAlarmSetting(username="pat", data="{not json"))
    session.commit()
    assert alarm_settings.stored(session, "pat") == {"default_snooze_minutes": 9, "music": {}}


def test_forget_user_drops_the_row(session):
    alarm_settings.save(session, "casey", {"default_snooze_minutes": 8}, "casey")
    alarm_settings.forget_user(session, "casey")
    assert session.get(UserAlarmSetting, "casey") is None


def test_the_account_cleanup_registry_includes_the_setting():
    assert "useralarmsetting" in {entry.table for entry in user_cleanup.USER_TABLES}
    assert user_cleanup.registry_gaps() == []


@pytest.mark.parametrize("setting", ["alarm-settings", "nearby-settings", "wake-voice"])
def test_me_is_the_caller(as_user, setting):
    """The app asks for ``/api/users/me/...``; alarm settings answered 404, so no one could snooze on a display."""
    resp = as_user("casey").get(f"/api/users/me/{setting}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["username"] == "casey"


def test_me_saves_the_callers_own_and_a_child_still_cannot(as_user, session):
    body = {"default_snooze_minutes": 12, "music": {}}
    assert as_user("casey").put("/api/users/me/alarm-settings", json=body).json()["settings"]["default_snooze_minutes"] == 12
    assert session.get(UserAlarmSetting, "casey").updated_by == "casey"
    assert as_user("robin").put("/api/users/me/alarm-settings", json=body).status_code == 403
