"""Deleting a person, through the route as identity calls it (it answered 500 every time)."""

import pytest
from fastapi.testclient import TestClient

from services.rag import db
from services.rag import main as rag_main


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(rag_main.app.router, "lifespan_context", _lifespan(tmp_path, monkeypatch))
    rag_main.app.dependency_overrides[rag_main.require_internal] = lambda: True
    with TestClient(rag_main.app) as c:
        yield c
    rag_main.app.dependency_overrides.clear()


def _lifespan(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(_app):
        # As in the service: the connection belongs to the event loop's thread.
        conn = db.get_db_connection(str(tmp_path / "rag.db"))
        for table in rag_main._RAG_USER_TABLES:
            extra = ", metadata TEXT, collection_name TEXT" if table == "rag_items" else ", problem_id TEXT"
            conn.execute(f"CREATE TABLE {table} (id TEXT, user_id TEXT{extra})")
        conn.execute("CREATE TABLE sim_attempts (problem_id TEXT)")
        conn.execute("INSERT INTO mission_history (id, user_id) VALUES ('1', 'alice'), ('2', 'bob')")
        conn.commit()
        monkeypatch.setattr(rag_main, "conn", conn)
        yield
        conn.close()

    return lifespan


def test_purge_removes_only_that_person(client):
    r = client.post("/internal/users/alice/purge")
    assert r.status_code == 200, r.text
    assert r.json()["removed"] == {"mission_history": 1}
    assert client.post("/internal/users/alice/purge").json()["removed"] == {}


def test_orphans_can_be_listed(client):
    r = client.post("/internal/orphans", json={"usernames": ["alice"]})
    assert r.status_code == 200, r.text
    assert "bob" in str(r.json())
