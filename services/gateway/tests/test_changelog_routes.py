"""GET /api/changelog: everyone sees what went live, admins also what went wrong."""
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main


def _entry(n, outcome="ok", changes=1):
    return {"id": f"deploy-{n}", "at": "2026-01-02T03:04:05+00:00", "sha": "abc", "outcome": outcome, "services": ["ui"],
            "reason": "" if outcome == "ok" else "disk full",
            "changes": [{"sha": "abc", "pr": 5, "title": f"Change {n}", "details": ["More"], "services": ["ui"], "at": ""}] * changes}


@pytest.fixture
def client(monkeypatch, tmp_path):
    async def signed_in(request):
        if not request.headers.get("Authorization"):
            raise HTTPException(status_code=401, detail="Authentication required")
        return "jordan"

    async def identity(request):
        return {"user": "jordan", "is_admin": request.headers.get("Authorization") == "admin"}

    monkeypatch.setattr(gateway_main, "_require_authenticated", signed_in)
    monkeypatch.setattr(gateway_main, "_acting_identity", identity)
    monkeypatch.setenv("APP_UPDATES_DIR", str(tmp_path))
    deploys = [_entry(4, "failed", 0), _entry(3), _entry(2, changes=0), _entry(1)]
    (tmp_path / "changelog.json").write_text(json.dumps({"deploys": deploys}))
    return TestClient(gateway_main.app)


def test_a_member_sees_what_changed_and_nothing_technical(client):
    body = client.get("/api/changelog", headers={"Authorization": "member"}).json()
    assert [d["id"] for d in body["deploys"]] == ["deploy-3", "deploy-1"]
    assert body["deploys"][0]["changes"][0]["title"] == "Change 3"
    assert "abc" not in json.dumps(body) and "disk full" not in json.dumps(body)


def test_an_admin_sees_every_deploy_a_page_at_a_time(client):
    first = client.get("/api/changelog", params={"limit": 3}, headers={"Authorization": "admin"}).json()
    assert [d["id"] for d in first["deploys"]] == ["deploy-4", "deploy-3", "deploy-2"] and first["more"]
    assert first["deploys"][0]["reason"] == "disk full"
    rest = client.get("/api/changelog", params={"before": "deploy-2"}, headers={"Authorization": "admin"}).json()
    assert [d["id"] for d in rest["deploys"]] == ["deploy-1"] and not rest["more"]


def test_signed_out_no_file_and_a_broken_one(client, tmp_path):
    assert client.get("/api/changelog").status_code == 401
    (tmp_path / "changelog.json").write_text("{")
    assert client.get("/api/changelog", headers={"Authorization": "admin"}).status_code == 503
    (tmp_path / "changelog.json").unlink()
    assert client.get("/api/changelog", headers={"Authorization": "admin"}).json() == {"deploys": [], "more": False}
