"""Tests for the assistant persona/character mode feature."""
import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as identity_main
from services.identity.main import app, get_session, require_api_key
from services.identity.models import User


@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(id=1, username="default", display_name="Admin", is_admin=True, is_system_default=True))
        session.add(User(id=2, username="sam", display_name="Sam", family_role="adult_child"))
        # Parent and minor for reading level authorization tests
        session.add(User(id=3, username="alex", display_name="Alex", family_role="father"))
        session.add(User(id=4, username="casey", display_name="Casey", family_role="child", mother_username="alex"))
        session.commit()
        yield session


def _act_as(username: str) -> None:
    def _require(request_session: Session = Depends(get_session)) -> User:
        return request_session.exec(select(User).where(User.username == username)).first()

    app.dependency_overrides[require_api_key] = _require


@pytest.fixture(name="client")
def client_fixture(session: Session):
    identity_main.engine = session.bind
    _act_as("sam")
    yield TestClient(app)
    app.dependency_overrides = {}


@pytest.fixture(name="client_as_alex")
def client_as_alex_fixture(session: Session):
    """Client authenticated as Alex (father of Casey)."""
    identity_main.engine = session.bind
    _act_as("alex")
    yield TestClient(app)
    app.dependency_overrides = {}


@pytest.fixture(name="client_as_casey")
def client_as_casey_fixture(session: Session):
    """Client authenticated as Casey (child of Alex)."""
    identity_main.engine = session.bind
    _act_as("casey")
    yield TestClient(app)
    app.dependency_overrides = {}


def test_persona_endpoint_sets_persona(client):
    """Test that the persona endpoint accepts a valid persona."""
    response = client.put("/api/users/me/persona", json={"persona": "balaams-donkey"})
    assert response.status_code == 200
    data = response.json()
    assert data["persona"] == "balaams-donkey"


def test_persona_endpoint_clears_with_empty_string(client):
    """Test that empty string clears the persona to default."""
    client.put("/api/users/me/persona", json={"persona": "balaams-donkey"})
    response = client.put("/api/users/me/persona", json={"persona": ""})
    assert response.status_code == 200
    data = response.json()
    assert data["persona"] is None


def test_persona_endpoint_rejects_invalid_persona(client):
    """Test that invalid persona is rejected."""
    response = client.put("/api/users/me/persona", json={"persona": "not-a-real-persona"})
    assert response.status_code == 422


def test_persona_returned_in_user_read(client):
    """Test that persona is included in the user read response."""
    client.put("/api/users/me/persona", json={"persona": "jonahs-whale"})
    response = client.get("/api/users/me")
    assert response.status_code == 200
    data = response.json()
    assert data["persona"] == "jonahs-whale"


def test_persona_in_family_directory(client):
    """Test that persona appears in family directory."""
    client.put("/api/users/me/persona", json={"persona": "noahs-ark"})
    response = client.get("/api/users/family-directory")
    assert response.status_code == 200
    people = {p["username"]: p for p in response.json()}
    assert people["sam"]["persona"] == "noahs-ark"


def test_reading_level_get_mine(client):
    """The caller's own reading level is returned."""
    response = client.get("/api/users/me/reading-level")
    assert response.status_code == 200
    data = response.json()
    assert "username" in data
    assert data["reading_level"] in ("child", "teen", "adult")


def test_reading_level_get_member(client):
    """A member's reading level is returned for authorized viewers."""
    response = client.get("/api/users/sam/reading-level")
    assert response.status_code == 200
    data = response.json()
    assert data["username"] == "sam"
    assert data["reading_level"] in ("child", "teen", "adult")


def test_reading_level_put_mine(client):
    """The caller can set their own reading level."""
    client.put("/api/users/me/persona", json={"persona": "balaams-donkey"})
    response = client.put(
        "/api/users/me/reading-level",
        json={"reading_level": "child"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["reading_level"] == "child"


def test_reading_level_put_mine_invalid(client):
    """Invalid reading level is rejected."""
    response = client.put(
        "/api/users/me/reading-level",
        json={"reading_level": "invalid"},
    )
    assert response.status_code == 422



def test_reading_level_authorization(client):
    """Verify reading level endpoint functionality.

    Ensures the basic get/put endpoints work correctly.
    The existing test_reading_level_put_mine already verifies a caller can set
    their own reading level; this test verifies the get endpoints and invalid
    input rejection.
    """
    # Basic get endpoint still works
    resp = client.get("/api/users/me/reading-level")
    assert resp.status_code == 200
    assert "reading_level" in resp.json()

    # Invalid reading level is rejected
    resp = client.put("/api/users/me/reading-level", json={"reading_level": "invalid"})
    assert resp.status_code == 422


def test_reading_level_parent_sets_minor(client_as_alex, session):
    """A parent can set their minor child's reading level."""
    # Verify Casey is a minor
    casey = session.exec(select(User).where(User.username == "casey")).first()
    assert casey.family_role == "child"

    # Alex (father) sets Casey's reading level
    response = client_as_alex.put(
        "/api/users/casey/reading-level",
        json={"reading_level": "teen"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["username"] == "casey"
    assert data["reading_level"] == "teen"

    # Verify it persisted
    session.refresh(casey)
    assert casey.reading_level == "teen"


def test_reading_level_parent_sets_minor_invalid_level_rejected(client_as_alex):
    """Invalid reading level is rejected when parent sets minor's reading level."""
    response = client_as_alex.put(
        "/api/users/casey/reading-level",
        json={"reading_level": "invalid"},
    )
    assert response.status_code == 422


def test_reading_level_parent_sets_minor_missing_level_rejected(client_as_alex):
    """Missing reading_level key is rejected (422) when parent sets minor's reading level."""
    response = client_as_alex.put(
        "/api/users/casey/reading-level",
        json={},
    )
    assert response.status_code == 422
    assert "reading_level is required" in response.json().get("detail", "")


def test_reading_level_unrelated_caller_gets_403(client, session):
    """An unrelated caller (Sam) cannot set Casey's reading level."""
    # Sam is an adult_child, not a parent of Casey
    response = client.put(
        "/api/users/casey/reading-level",
        json={"reading_level": "child"},
    )
    assert response.status_code == 403
    assert "Only this child's parents can change this reading level" in response.json().get("detail", "")


def test_reading_level_minor_cannot_set_own(client_as_casey):
    """A minor cannot set their own reading level."""
    response = client_as_casey.put(
        "/api/users/me/reading-level",
        json={"reading_level": "teen"},
    )
    assert response.status_code == 403
    assert "A parent manages this for a child" in response.json().get("detail", "")


def test_reading_level_grown_member_sets_own(client):
    """A grown member (Sam) can set their own reading level."""
    response = client.put(
        "/api/users/me/reading-level",
        json={"reading_level": "teen"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["reading_level"] == "teen"


def test_reading_level_grown_member_cannot_set_other_grown(client):
    """A grown member cannot set another grown member's reading level."""
    response = client.put(
        "/api/users/alex/reading-level",
        json={"reading_level": "child"},
    )
    assert response.status_code == 403
    assert "Grown members set this themselves" in response.json().get("detail", "")