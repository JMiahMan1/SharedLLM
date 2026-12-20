"""Deleting a person reaches every service, and orphans are found and cleaned."""
from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import Column, MetaData, String, Table
from sqlmodel import Field, Session, SQLModel, StaticPool, create_engine, select

import services.identity.main as identity_main
from services.identity import user_cleanup, user_purge
from services.identity.main import app, get_session, require_admin_or_internal, require_api_key
from services.identity.models import (
    AuditEvent,
    OAuthRefreshToken,
    PendingUserPurge,
    User,
    UserWidget,
)


class OtherServiceUserRowRegression(SQLModel, table=True):
    """A table another service owns, registered in the shared process-wide registry.

    Its module is this test module, not ``services.identity``, so the orphan
    registry must not judge it. It is never created in an engine.
    """

    __tablename__ = "otherserviceuserrow_regression"

    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)


# Defining the class registers its mapper (which is the point of the test), but
# keep it out of the shared metadata so no fixture's create_all() builds it.
SQLModel.metadata.remove(OtherServiceUserRowRegression.__table__)


@pytest.fixture(name="engine")
def engine_fixture():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(User(id=1, username="alex", display_name="Alex", is_admin=True))
        session.add(User(id=2, username="kid1", display_name="Kid"))
        session.add(UserWidget(username="kid1", widget_key="notes"))
        session.commit()
    return engine


@pytest.fixture(name="client")
def client_fixture(engine, monkeypatch):
    identity_main.engine = engine
    deleted_keys: list[str] = []

    class _Redis:
        def smembers(self, _key):
            return set()

        def delete(self, *keys):
            deleted_keys.extend(keys)

        def scan_iter(self, match, count=None):
            return iter([])

        def close(self):
            pass

    import redis

    monkeypatch.setattr(redis, "from_url", lambda *a, **k: _Redis())

    def _admin(request_session: Session = Depends(get_session)) -> User:
        return request_session.exec(select(User).where(User.username == "alex")).first()

    app.dependency_overrides[require_api_key] = _admin
    app.dependency_overrides[require_admin_or_internal] = lambda: True
    client = TestClient(app)
    client.deleted_keys = deleted_keys
    yield client
    app.dependency_overrides = {}


def test_every_person_table_is_cleaned_or_kept_with_a_reason():
    assert user_cleanup.registry_gaps() == []
    # A table declared outside services.identity (another service's, registered
    # in the same process metadata) is that service's to purge, not identity's.
    assert "otherserviceuserrow_regression" not in " ".join(user_cleanup.registry_gaps())
    # A future table with a username column must not slip through.
    future = Table("future_user_data", MetaData(), Column("username", String, primary_key=True))
    assert user_cleanup.registry_gaps([future]) == ["future_user_data (username)"]
    # Explicit KEEP tables stay out of the report on purpose.
    assert user_cleanup.registry_gaps([AuditEvent.__table__]) == []


def test_deleting_a_person_removes_their_refresh_tokens(engine):
    """A deleted person's OIDC refresh tokens must not stay redeemable."""
    with Session(engine) as session:
        user = session.exec(select(User).where(User.username == "kid1")).one()
        session.add(OAuthRefreshToken(token_hash="hash-of-a-token", family="family-1",
                                      client_id="mailcow-oidc", user_id=user.id or 0,
                                      scopes="openid profile", expires_at=0))
        session.commit()
        counts = user_cleanup.cleanup_user(session, user)
        session.commit()
    assert counts.get(OAuthRefreshToken.__tablename__) == 1
    with Session(engine) as session:
        assert session.exec(select(OAuthRefreshToken)).all() == []


def test_deleting_a_user_calls_every_service(client, engine, monkeypatch):
    calls: list[str] = []

    async def _purge(username: str, **_kwargs):
        calls.append(username)
        return {name: {"ok": True, "result": {}} for name in user_purge.SERVICE_CONFIG}

    monkeypatch.setattr(user_purge, "purge_services", _purge)
    response = client.delete("/api/users/kid1")
    assert response.status_code == 200, response.text
    assert calls == ["kid1"]
    assert set(response.json()["services"]) == set(user_purge.SERVICE_CONFIG)
    assert response.json()["pending"] == []
    with Session(engine) as session:
        assert session.exec(select(PendingUserPurge)).all() == []


def test_a_down_service_is_recorded_and_retried(client, engine, monkeypatch):
    async def _purge(username: str, **_kwargs):
        results = {name: {"ok": True, "result": {}} for name in user_purge.SERVICE_CONFIG}
        results["geo"] = {"ok": False, "error": "connection refused"}
        return results

    monkeypatch.setattr(user_purge, "purge_services", _purge)
    assert client.delete("/api/users/kid1").status_code == 200

    with Session(engine) as session:
        pending = session.exec(select(PendingUserPurge)).all()
        assert [row.service for row in pending] == ["geo"]
        pending[0].next_attempt_at = (datetime.now(UTC) - timedelta(minutes=1)).isoformat()
        session.commit()

    async def _ok(service: str, username: str, timeout: float):
        assert (service, username) == ("geo", "kid1")
        return {"removed": 1}

    monkeypatch.setattr(user_purge, "_purge_one", _ok)
    result = asyncio.run(user_purge.retry_pending(engine))
    assert result == {"attempted": 1, "succeeded": 1}
    with Session(engine) as session:
        assert session.exec(select(PendingUserPurge)).all() == []


def test_orphan_dry_run_finds_identity_and_service_rows_then_cleans(client, engine, monkeypatch):
    with Session(engine) as session:
        session.add(UserWidget(username="ghost", widget_key="notes"))
        session.add(AuditEvent(at="2026-11-28T00:00:00+00:00", actor="alex", actor_kind="user",
                               action="user.delete", target="ghost", changes="[]"))
        session.commit()

    calls: list[bool] = []

    async def _service_orphans(usernames: list[str], *, clean: bool = False, timeout: float = 10.0):
        calls.append(clean)
        return {"geo": {"ok": True, "orphans": {"geo:history": ["ghost"]}, "cleaned": 0}}

    monkeypatch.setattr(user_purge, "service_orphans", _service_orphans)

    report = client.get("/api/internal/orphans")
    assert report.status_code == 200, report.text
    body = report.json()
    assert body["services"]["identity"]["orphans"]["userwidget.username"] == ["ghost"]
    assert body["services"]["geo"]["orphans"]["geo:history"] == ["ghost"]
    assert "auditevent" not in str(body["services"]["identity"]["orphans"])
    assert calls == [False]

    cleaned = client.post("/api/internal/orphans/clean")
    assert cleaned.status_code == 200, cleaned.text
    assert calls == [False, True]
    with Session(engine) as session:
        assert session.exec(select(UserWidget).where(UserWidget.username == "ghost")).all() == []
        # The account history that explains the deletion is kept.
        assert session.exec(select(AuditEvent).where(AuditEvent.target == "ghost")).all() != []
