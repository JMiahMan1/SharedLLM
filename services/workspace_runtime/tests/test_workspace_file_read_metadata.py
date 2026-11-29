"""``/files/read`` must describe the whole file even when it returns a slice.

The IDE relies on ``size`` to warn about a cut-off buffer and on ``sha256`` to
guard writes. Both would be wrong if they described the returned bytes.
"""

import hashlib
import os

import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, StaticPool, create_engine

_ROOT = os.path.abspath(".tmp/workspaces-file-read-metadata")
_HEADERS = {"X-Internal-Secret": "test-secret"}
_IDENTITY = {"user": "default", "is_admin": True}


@pytest.fixture
def client(monkeypatch):
    import services.workspace_runtime.database as database
    import services.workspace_runtime.main as main

    os.makedirs(_ROOT, exist_ok=True)
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(main, "engine", engine)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setenv("WORKSPACE_RUNTIME_ROOT", _ROOT)
    monkeypatch.setattr(main, "WORKSPACE_ROOT", main.Path(_ROOT))

    with TestClient(main.app) as test_client:
        created = test_client.post(
            "/workspaces",
            json={
                "id": "readmeta_ws",
                "display_name": "Read Metadata",
                "local_path": "readmeta_ws",
                "scope": "user",
                "capabilities": ["read", "write"],
                "user_context": _IDENTITY,
            },
            headers=_HEADERS,
        )
        assert created.status_code == 200, created.text
        yield test_client


def test_read_reports_full_size_and_hash_of_untruncated_file(client: TestClient):
    content = ("the quick brown fox\n" * 600).encode("utf-8")
    target = os.path.join(_ROOT, "readmeta_ws", "big.txt")
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, "wb") as fh:
        fh.write(content)

    cut = client.post(
        "/files/read",
        json={"workspace_id": "readmeta_ws", "relative_path": "big.txt", "max_bytes": 100, "user_context": _IDENTITY},
        headers=_HEADERS,
    )
    assert cut.status_code == 200, cut.text
    data = cut.json()
    assert data["truncated"] is True
    assert len(data["content"]) <= 100
    assert data["size"] == len(content)
    assert data["sha256"] is None

    whole = client.post(
        "/files/read",
        json={"workspace_id": "readmeta_ws", "relative_path": "big.txt", "max_bytes": 200000, "user_context": _IDENTITY},
        headers=_HEADERS,
    )
    assert whole.status_code == 200, whole.text
    data = whole.json()
    assert data["truncated"] is False
    assert data["size"] == len(content)
    assert data["sha256"] == hashlib.sha256(content).hexdigest()
