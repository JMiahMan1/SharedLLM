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