from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def _load_chat_app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "chat.db"
    monkeypatch.setenv("CHAT_DATABASE_URL", f"sqlite:///{db_path}")
    monkeypatch.setenv("INTERNAL_SECRET", "test-secret")

    # Ensure a clean import so module-level engine is created for this temp DB.
    for mod_name in list(sys.modules):
        if mod_name == "services.chat.main" or mod_name.startswith("services.chat."):
            # keep models module? easier to remove chat modules only
            pass
    # Remove chat.main specifically to rebuild engine.
    sys.modules.pop("services.chat.main", None)
    # models can stay, but it's safe to reload; keep it simple.
    mod = importlib.import_module("services.chat.main")
    mod = importlib.reload(mod)
    mod._init_db()
    return mod


@pytest.fixture()
def chat_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    mod = _load_chat_app(tmp_path, monkeypatch)
    with TestClient(mod.app) as client:
        yield mod, client


def _auth(user: str, family_role: str) -> dict[str, str]:
    return {
        "X-Internal-Secret": "test-secret",
        "X-User-Id": user,
        "X-Family-Role": family_role,
    }


def test_health_and_auth(chat_client):
    _mod, client = chat_client
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    # Missing secret
    r = client.get("/rooms", headers={"X-User-Id": "mom", "X-Family-Role": "mother"})
    assert r.status_code == 401


def test_parent_can_create_group_and_roles_enforced(chat_client):
    _mod, client = chat_client

    # Parent creates group with child; must include a parent admin (creator is parent).
    payload = {
        "kind": "group",
        "name": "Family",
        "members": [
            {"username": "mom", "family_role": "mother"},
            {"username": "noah", "family_role": "child"},
        ],
    }
    r = client.post("/rooms", json=payload, headers=_auth("mom", "mother"))
    assert r.status_code == 200, r.text
    room = r.json()
    assert room["kind"] == "group"
    assert room["name"] == "Family"
    members = {m["username"]: m for m in room["members"]}
    assert members["mom"]["role"] == "admin"
    assert members["noah"]["role"] == "member"

    # Child cannot create a group without a parent admin.
    bad = {
        "kind": "group",
        "name": "Kids only",
        "members": [
            {"username": "noah", "family_role": "child"},
            {"username": "sister", "family_role": "child"},
        ],
    }
    r = client.post("/rooms", json=bad, headers=_auth("noah", "child"))
    assert r.status_code == 400
    assert "parent admin" in r.json()["detail"].lower()

    # Guest cannot create room.
    r = client.post("/rooms", json=bad, headers=_auth("grandma", "guest"))
    assert r.status_code == 403


def test_dm_is_deduped(chat_client):
    _mod, client = chat_client
    payload = {
        "kind": "dm",
        "name": "",
        "members": [
            {"username": "mom", "family_role": "mother"},
            {"username": "dad", "family_role": "father"},
        ],
    }
    r1 = client.post("/rooms", json=payload, headers=_auth("mom", "mother"))
    assert r1.status_code == 200
    r2 = client.post("/rooms", json=payload, headers=_auth("dad", "father"))
    assert r2.status_code == 200
    assert r1.json()["id"] == r2.json()["id"]


def test_messages_reactions_read_and_unread(chat_client):
    _mod, client = chat_client
    # Create DM
    room = client.post(
        "/rooms",
        json={"kind": "dm", "members": [{"username": "mom", "family_role": "mother"}, {"username": "dad", "family_role": "father"}]},
        headers=_auth("mom", "mother"),
    ).json()
    room_id = room["id"]

    # Send message
    r = client.post(f"/rooms/{room_id}/messages", json={"body": "Dinner is ready"}, headers=_auth("mom", "mother"))
    assert r.status_code == 200
    msg = r.json()
    assert msg["body"] == "Dinner is ready"
    assert msg["sender"] == "mom"

    # Dad lists messages
    r = client.get(f"/rooms/{room_id}/messages", headers=_auth("dad", "father"))
    assert r.status_code == 200
    msgs = r.json()["messages"]
    assert len(msgs) == 1
    assert msgs[0]["id"] == msg["id"]

    # Reaction
    r = client.post(
        f"/rooms/{room_id}/messages/{msg['id']}/reactions",
        json={"emoji": "👍"},
        headers=_auth("dad", "father"),
    )
    assert r.status_code == 200
    assert r.json()["reactions"][0]["emoji"] == "👍"
    assert r.json()["reactions"][0]["count"] == 1

    # Unread for dad before read
    r = client.get("/rooms", headers=_auth("dad", "father"))
    assert r.status_code == 200
    rooms = r.json()["rooms"]
    the_room = next(x for x in rooms if x["id"] == room_id)
    assert the_room["unread_count"] == 1

    # Mark read
    r = client.post(f"/rooms/{room_id}/read", json={"message_id": msg["id"]}, headers=_auth("dad", "father"))
    assert r.status_code == 200

    r = client.get("/rooms", headers=_auth("dad", "father"))
    the_room = next(x for x in r.json()["rooms"] if x["id"] == room_id)
    assert the_room["unread_count"] == 0

    # Edit by author
    r = client.patch(
        f"/rooms/{room_id}/messages/{msg['id']}",
        json={"body": "Dinner is ready now"},
        headers=_auth("mom", "mother"),
    )
    assert r.status_code == 200
    assert r.json()["body"] == "Dinner is ready now"
    assert r.json()["edited_at"] is not None

    # Delete by non-author non-admin forbidden (child member in a group)
    group = client.post(
        "/rooms",
        json={"kind": "group", "name": "Fam", "members": [
            {"username": "mom", "family_role": "mother"},
            {"username": "dad", "family_role": "father"},
            {"username": "kid", "family_role": "child"},
        ]},
        headers=_auth("mom", "mother"),
    ).json()
    gmsg = client.post(f"/rooms/{group['id']}/messages", json={"body": "hi"}, headers=_auth("dad", "father")).json()
    r = client.delete(f"/rooms/{group['id']}/messages/{gmsg['id']}", headers=_auth("kid", "child"))
    assert r.status_code == 403

    # Parent admin can moderate/delete others' messages
    r = client.delete(f"/rooms/{group['id']}/messages/{gmsg['id']}", headers=_auth("mom", "mother"))
    assert r.status_code == 200
    assert r.json()["message"]["deleted_at"] is not None

    # Delete by author ok
    r = client.delete(f"/rooms/{room_id}/messages/{msg['id']}", headers=_auth("mom", "mother"))
    assert r.status_code == 200
    assert r.json()["message"]["deleted_at"] is not None


def test_child_cannot_remove_parent_and_parent_admin_required(chat_client):
    _mod, client = chat_client
    room = client.post(
        "/rooms",
        json={
            "kind": "group",
            "name": "Family",
            "members": [
                {"username": "mom", "family_role": "mother"},
                {"username": "dad", "family_role": "father"},
                {"username": "noah", "family_role": "child"},
            ],
        },
        headers=_auth("mom", "mother"),
    ).json()
    room_id = room["id"]

    # Child cannot remove parent
    r = client.delete(f"/rooms/{room_id}/members/dad", headers=_auth("noah", "child"))
    assert r.status_code == 403

    # Cannot remove last parent admin when room still has members
    # remove dad first (mom still admin)
    r = client.delete(f"/rooms/{room_id}/members/dad", headers=_auth("mom", "mother"))
    assert r.status_code == 200
    # now removing mom would leave no parent admin but noah remains
    r = client.delete(f"/rooms/{room_id}/members/mom", headers=_auth("mom", "mother"))
    assert r.status_code == 400


def test_polls(chat_client):
    _mod, client = chat_client
    room = client.post(
        "/rooms",
        json={"kind": "group", "name": "Family", "members": [
            {"username": "mom", "family_role": "mother"},
            {"username": "dad", "family_role": "father"},
        ]},
        headers=_auth("mom", "mother"),
    ).json()
    room_id = room["id"]

    r = client.post(
        f"/rooms/{room_id}/polls",
        json={"question": "Dinner?", "options": ["Pizza", "Tacos"]},
        headers=_auth("mom", "mother"),
    )
    assert r.status_code == 200
    poll = r.json()
    assert poll["question"] == "Dinner?"
    assert len(poll["options"]) == 2

    option_id = poll["options"][0]["id"]
    r = client.post(
        f"/rooms/{room_id}/polls/{poll['id']}/vote",
        json={"option_id": option_id},
        headers=_auth("dad", "father"),
    )
    assert r.status_code == 200
    voted = r.json()
    assert voted["options"][0]["votes"] == 1
    assert voted["my_votes"] == [option_id]


def test_purge_user(chat_client):
    _mod, client = chat_client
    room = client.post(
        "/rooms",
        json={"kind": "dm", "members": [
            {"username": "mom", "family_role": "mother"},
            {"username": "dad", "family_role": "father"},
        ]},
        headers=_auth("mom", "mother"),
    ).json()
    room_id = room["id"]
    msg = client.post(f"/rooms/{room_id}/messages", json={"body": "hi"}, headers=_auth("dad", "father")).json()
    client.post(f"/rooms/{room_id}/messages/{msg['id']}/reactions", json={"emoji": "❤️"}, headers=_auth("mom", "mother"))

    r = client.post("/internal/users/dad/purge", headers={"X-Internal-Secret": "test-secret"})
    assert r.status_code == 200
    body = r.json()
    assert body["memberships_removed"] >= 1
    assert body["messages_redacted"] >= 1

    # dad no longer a member
    r = client.get(f"/rooms/{room_id}", headers=_auth("dad", "father"))
    assert r.status_code == 403


def test_readd_removed_member_reactivates_without_integrity_error(chat_client):
    _mod, client = chat_client
    room = client.post(
        "/rooms",
        json={
            "kind": "group",
            "name": "Family",
            "members": [
                {"username": "mom", "family_role": "mother"},
                {"username": "noah", "family_role": "child"},
            ],
        },
        headers=_auth("mom", "mother"),
    ).json()
    room_id = room["id"]

    # Remove noah, then re-add noah: must reactivate soft-deleted row cleanly.
    r = client.delete(f"/rooms/{room_id}/members/noah", headers=_auth("mom", "mother"))
    assert r.status_code == 200
    r = client.post(
        f"/rooms/{room_id}/members",
        json={"username": "Noah", "family_role": "child"},
        headers=_auth("mom", "mother"),
    )
    assert r.status_code == 200, r.text
    assert r.json()["username"] == "noah"


def test_dm_rejects_member_mutations(chat_client):
    _mod, client = chat_client
    room = client.post(
        "/rooms",
        json={
            "kind": "dm",
            "members": [
                {"username": "mom", "family_role": "mother"},
                {"username": "dad", "family_role": "father"},
            ],
        },
        headers=_auth("mom", "mother"),
    ).json()
    room_id = room["id"]

    assert client.post(
        f"/rooms/{room_id}/members",
        json={"username": "noah", "family_role": "child"},
        headers=_auth("mom", "mother"),
    ).status_code == 400
    assert client.delete(
        f"/rooms/{room_id}/members/dad",
        headers=_auth("mom", "mother"),
    ).status_code == 400


@pytest.mark.asyncio
async def test_gateway_chat_routes_override_spoofed_client_family_role(monkeypatch):
    from unittest.mock import AsyncMock

    from services.gateway import chat_routes

    captured: dict = {}

    async def fake_identity(_request):
        return {"user": "noah", "family_role": "child"}

    async def fake_roles():
        return {"noah": "child", "sister": "child", "mom": "mother"}

    async def fake_call(method, path, *, ident, params=None, json=None):
        captured["method"] = method
        captured["path"] = path
        captured["ident"] = ident
        captured["json"] = json
        return {"id": "room-1"}

    monkeypatch.setattr(chat_routes, "_identity", fake_identity)
    monkeypatch.setattr(chat_routes, "_household_role_map", fake_roles)
    monkeypatch.setattr(chat_routes, "_call", fake_call)

    class _FakeReq:
        async def json(self):
            return {
                "kind": "group",
                "name": "Sneaky",
                "members": [
                    {"username": "sister", "family_role": "mother"},
                    {"username": "stranger", "family_role": "admin"},
                ],
            }

    await chat_routes.create_room(_FakeReq())
    # Client-supplied "mother" / "admin" MUST be overridden by Identity (and "guest" for unknown).
    assert captured["json"]["members"] == [
        {"username": "sister", "family_role": "child"},
        {"username": "stranger", "family_role": "guest"},
    ]
    _ = AsyncMock  # keep import symmetry explicit
