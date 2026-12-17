"""Unit tests for strictly read-only /api/internal/screen-time/readonly in identity."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from services.identity import main as identity_main
from services.identity.models import ScreenRules, User


def _setup_client(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    SQLModel.metadata.create_all(engine)

    def _override_session():
        with Session(engine) as session:
            yield session

    monkeypatch.setattr(identity_main, "INTERNAL_SECRET", "test-internal-secret")
    identity_main.app.dependency_overrides[identity_main.get_session] = _override_session

    with Session(engine) as session:
        session.add(User(username="jeremiah", display_name="Jeremiah", is_admin=True, family_role="father"))
        session.add(User(username="michele", display_name="Michele", is_admin=False, family_role="mother"))
        session.add(User(username="zachary", display_name="Zachary Summers", is_admin=False, family_role="teen"))
        session.add(User(username="madelyn", display_name="Madelyn Summers", is_admin=False, family_role="child"))
        session.add(
            ScreenRules(
                username="zachary",
                data=json.dumps({"bedtime_start": "22:30", "bedtime_end": "06:30"}),
            )
        )
        session.add(
            ScreenRules(
                username="madelyn",
                data=json.dumps({"bedtime_start": "21:00", "bedtime_end": "07:00"}),
            )
        )
        session.commit()

    return TestClient(identity_main.app)


def test_readonly_guardian_endpoint_enforces_permissions_and_redacts_secrets(monkeypatch):
    client = _setup_client(monkeypatch)
    try:
        hdrs = {"X-Internal-Secret": "test-internal-secret"}

        # Missing internal secret rejected.
        unauth = client.get("/api/internal/screen-time/readonly", params={"requester": "zachary"})
        assert unauth.status_code in (401, 403)

        # Child may read their own rules (and offline_codes are NEVER included).
        own = client.get("/api/internal/screen-time/readonly", params={"requester": "zachary"}, headers=hdrs)
        assert own.status_code == 200
        body = own.json()
        assert body["username"] == "zachary"
        assert body["rules"]["bedtime_start"] == "22:30"
        assert "offline_codes" not in body
        assert "comms" not in body

        # Child may NOT read a sibling's rules.
        sib = client.get(
            "/api/internal/screen-time/readonly",
            params={"requester": "zachary", "subject": "madelyn"},
            headers=hdrs,
        )
        assert sib.status_code == 403

        # Non-admin adult may NOT read another member's rules either.
        non_admin = client.get(
            "/api/internal/screen-time/readonly",
            params={"requester": "michele", "subject": "zachary"},
            headers=hdrs,
        )
        assert non_admin.status_code == 403

        # Admin may read another member's rules by first name.
        parent = client.get(
            "/api/internal/screen-time/readonly",
            params={"requester": "jeremiah", "subject": "Zachary"},
            headers=hdrs,
        )
        assert parent.status_code == 200
        assert parent.json()["username"] == "zachary"
        assert parent.json()["rules"]["bedtime_end"] == "06:30"
    finally:
        identity_main.app.dependency_overrides.clear()
