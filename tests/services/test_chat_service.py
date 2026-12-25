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

    # Guest cannot create a room (any kind).
    r = client.post("/rooms", json={"kind": "dm", "members": [{"username": "mom", "family_role": "mother"}]}, headers=_auth("grandma", "guest"))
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


def test_guest_can_join_group_and_send_messages(chat_client):
    """Guest flow: a parent can add a guest to a group, they can send/read messages."""
    _mod, client = chat_client

    # Parent creates a group with a guest.
    room = client.post(
        "/rooms",
        json={
            "kind": "group",
            "name": "Family & Guest",
            "members": [
                {"username": "mom", "family_role": "mother"},
                {"username": "grandma", "family_role": "guest"},
            ],
        },
        headers=_auth("mom", "mother"),
    ).json()
    room_id = room["id"]
    assert room_id is not None

    # Verify guest is a member with "guest" role.
    members = {m["username"]: m for m in room["members"]}
    assert members["mom"]["role"] == "admin"
    assert members["grandma"]["role"] == "guest"
    assert members["grandma"]["family_role"] == "guest"

    # Guest can send a message.
    r = client.post(f"/rooms/{room_id}/messages", json={"body": "Hello from grandma!"}, headers=_auth("grandma", "guest"))
    assert r.status_code == 200, r.text
    msg = r.json()
    assert msg["sender"] == "grandma"
    assert msg["body"] == "Hello from grandma!"

    # Guest can see messages in the room.
    r = client.get(f"/rooms/{room_id}/messages", headers=_auth("grandma", "guest"))
    assert r.status_code == 200
    msgs = r.json()["messages"]
    assert len(msgs) == 1
    assert msgs[0]["sender"] == "grandma"

    # Guest cannot add more members.
    r = client.post(f"/rooms/{room_id}/members", json={"username": "dad", "family_role": "father"}, headers=_auth("grandma", "guest"))
    assert r.status_code == 403


def test_guest_cannot_create_room(chat_client):
    """Guests cannot create any kind of room (DM or group)."""
    _mod, client = chat_client

    # Guest cannot create a DM (would be anonymous otherwise).
    r = client.post("/rooms", json={"kind": "dm", "members": [{"username": "mom", "family_role": "mother"}]}, headers=_auth("grandma", "guest"))
    assert r.status_code == 403

    # Guest cannot create a group.
    r = client.post("/rooms", json={"kind": "group", "name": "Guest's Group", "members": [{"username": "mom", "family_role": "mother"}]}, headers=_auth("grandma", "guest"))
    assert r.status_code == 403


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


def test_chat_search_scope_permissions_and_filtering(chat_client):
    _mod, client = chat_client

    assert "search" in client.get("/info").json()["features"]

    group = client.post(
        "/rooms",
        json={"kind": "group", "name": "Family", "members": [
            {"username": "mom", "family_role": "mother"},
            {"username": "dad", "family_role": "father"},
            {"username": "noah", "family_role": "child"},
        ]},
        headers=_auth("mom", "mother"),
    ).json()
    gid = group["id"]

    dm = client.post(
        "/rooms",
        json={"kind": "dm", "members": [
            {"username": "mom", "family_role": "mother"},
            {"username": "dad", "family_role": "father"},
        ]},
        headers=_auth("mom", "mother"),
    ).json()
    dm_id = dm["id"]

    client.post(f"/rooms/{gid}/messages", json={"body": "Dinner is ready"}, headers=_auth("mom", "mother"))
    client.post(f"/rooms/{gid}/messages", json={"body": "secret picnic plans"}, headers=_auth("dad", "father"))
    client.post(f"/rooms/{gid}/messages", json={"body": "todo: fix fence"}, headers=_auth("mom", "mother"))
    client.post(f"/rooms/{dm_id}/messages", json={"body": "todo: groceries"}, headers=_auth("dad", "father"))

    # Basic hit, scoped to the room, with room name and serialized message.
    r = client.get(f"/rooms/{gid}/search", params={"q": "dinner"}, headers=_auth("noah", "child"))
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["query"] == "dinner"
    assert body["count"] == 1
    hit = body["results"][0]
    assert hit["room_id"] == gid
    assert hit["room_name"] == "Family"
    assert hit["message"]["body"] == "Dinner is ready"
    assert hit["message"]["sender"] == "mom"

    # Non-members are blocked from room-scoped search.
    r = client.get(f"/rooms/{dm_id}/search", params={"q": "groceries"}, headers=_auth("noah", "child"))
    assert r.status_code == 403

    # Cross-room search never crosses membership: noah cannot see DM messages.
    r = client.get("/search", params={"q": "todo"}, headers=_auth("noah", "child"))
    assert r.status_code == 200
    assert [x["room_id"] for x in r.json()["results"]] == [gid]

    # Mom is a member of both rooms, so cross-room search spans them.
    r = client.get("/search", params={"q": "todo"}, headers=_auth("mom", "mother"))
    assert r.status_code == 200
    assert {x["room_id"] for x in r.json()["results"]} == {gid, dm_id}

    # Deleted messages are excluded from results.
    tmp_msg = client.post(f"/rooms/{gid}/messages", json={"body": "temporary note"}, headers=_auth("noah", "child")).json()
    r = client.delete(f"/rooms/{gid}/messages/{tmp_msg['id']}", headers=_auth("noah", "child"))
    assert r.status_code == 200
    r = client.get(f"/rooms/{gid}/search", params={"q": "temporary"}, headers=_auth("noah", "child"))
    assert r.json()["count"] == 0

    # LIKE wildcards in the query are matched literally, not as SQL wildcards.
    client.post(f"/rooms/{gid}/messages", json={"body": "discount 100% off"}, headers=_auth("dad", "father"))
    client.post(f"/rooms/{gid}/messages", json={"body": "discount 100x off"}, headers=_auth("dad", "father"))
    r = client.get(f"/rooms/{gid}/search", params={"q": "100%"}, headers=_auth("noah", "child"))
    assert {x["message"]["body"] for x in r.json()["results"]} == {"discount 100% off"}

    client.post(f"/rooms/{gid}/messages", json={"body": "code a_b here"}, headers=_auth("dad", "father"))
    client.post(f"/rooms/{gid}/messages", json={"body": "code axb here"}, headers=_auth("dad", "father"))
    r = client.get(f"/rooms/{gid}/search", params={"q": "a_b"}, headers=_auth("noah", "child"))
    assert {x["message"]["body"] for x in r.json()["results"]} == {"code a_b here"}

    # Empty or whitespace-only queries are rejected.
    assert client.get(f"/rooms/{gid}/search", params={"q": "   "}, headers=_auth("noah", "child")).status_code == 400
    assert client.get("/search", headers=_auth("noah", "child")).status_code == 400

    # Limit is honored.
    for i in range(3):
        client.post(f"/rooms/{gid}/messages", json={"body": f"standup {i}"}, headers=_auth("mom", "mother"))
    r = client.get("/search", params={"q": "standup", "limit": 2}, headers=_auth("mom", "mother"))
    assert r.json()["count"] == 2

    # A user with no rooms gets an empty result set, not an error.
    r = client.get("/search", params={"q": "dinner"}, headers=_auth("sister", "child"))
    assert r.status_code == 200
    assert r.json() == {"query": "dinner", "results": [], "count": 0}

    # Search requires the internal secret like every other route.
    assert client.get("/search", params={"q": "dinner"}).status_code == 401

    # Archived rooms are excluded from both room-scoped and cross-room search.
    arch = client.post(
        "/rooms",
        json={"kind": "group", "name": "Old Project", "members": [
            {"username": "mom", "family_role": "mother"},
            {"username": "dad", "family_role": "father"},
        ]},
        headers=_auth("mom", "mother"),
    ).json()
    arch_id = arch["id"]
    client.post(f"/rooms/{arch_id}/messages", json={"body": "archived unique keyword"}, headers=_auth("mom", "mother"))
    assert client.get("/search", params={"q": "archived unique"}, headers=_auth("mom", "mother")).json()["count"] == 1
    from sqlmodel import Session
    with Session(_mod.engine) as session:
        room = session.get(_mod.Room, arch_id)
        room.archived_at = _mod.utcnow()
        session.add(room)
        session.commit()
    assert client.get(f"/rooms/{arch_id}/search", params={"q": "archived unique"}, headers=_auth("mom", "mother")).status_code == 404
    assert client.get("/search", params={"q": "archived unique"}, headers=_auth("mom", "mother")).json()["count"] == 0


@pytest.mark.asyncio
async def test_gateway_search_routes_forward_identity_and_params(monkeypatch):
    from services.gateway import chat_routes

    captured: list[dict] = []

    async def fake_identity(_request):
        return {"user": "noah", "family_role": "child"}

    async def fake_call(method, path, *, ident, params=None, json=None):
        captured.append({"method": method, "path": path, "ident": ident, "params": params})
        return {"query": (params or {}).get("q"), "results": [], "count": 0}

    monkeypatch.setattr(chat_routes, "_identity", fake_identity)
    monkeypatch.setattr(chat_routes, "_call", fake_call)

    class _FakeReq:
        pass

    await chat_routes.search_room_messages("room 1", _FakeReq(), q="dinner", limit=10)
    await chat_routes.search_messages(_FakeReq(), q="todo")

    assert captured[0] == {
        "method": "GET",
        "path": "/rooms/room%201/search",
        "ident": {"user": "noah", "family_role": "child"},
        "params": {"q": "dinner", "limit": 10},
    }
    assert captured[1]["method"] == "GET"
    assert captured[1]["path"] == "/search"
    assert captured[1]["ident"] == {"user": "noah", "family_role": "child"}
    assert captured[1]["params"] == {"q": "todo", "limit": 25}


def _old_room(**changes):
    room = {
        "token": "abc", "kind": "group", "name": "Family",
        "members": [{"username": "mom", "family_role": "mother", "last_read": 9}, {"username": "kid", "family_role": "child"}],
        "messages": [
            {"talk_id": 10, "sender": "kid", "body": "Reply", "created_at": "2026-01-02T10:00:00+00:00", "reply_to": 9},
            {"talk_id": 9, "sender": "mom", "body": "Dinner?", "created_at": "2026-01-02T10:00:00+00:00",
             "reactions": {"\U0001f44d": ["kid", "kid"]}},
            {"talk_id": 8, "sender": "mom", "body": "gone", "created_at": "2026-01-01T10:00:00+00:00", "deleted": True},
        ],
    }
    return {**room, **changes}


def test_an_old_talk_room_is_copied_once_with_everything(chat_client):
    _mod, client = chat_client
    secret = {"X-Internal-Secret": "test-secret"}
    assert client.post("/import/room", json=_old_room()).status_code == 401
    assert client.post("/import/room", json=_old_room(), headers=secret).json() == {"rooms": 1, "messages": 3}
    assert client.post("/import/room", json=_old_room(), headers=secret).json() == {"rooms": 0, "messages": 0}

    room = client.get("/rooms", headers=_auth("mom", "mother")).json()["rooms"][0]
    assert (room["name"], room["unread_count"], {m["username"]: m["role"] for m in room["members"]}) == (
        "Family", 1, {"mom": "admin", "kid": "member"})
    shown = client.get(f"/rooms/{room['id']}/messages", headers=_auth("mom", "mother")).json()["messages"]
    by_body = {m["body"]: m for m in shown}
    assert by_body["Reply"]["reply_to_id"] == by_body["Dinner?"]["id"]
    assert by_body["Dinner?"]["reactions"] == [{"emoji": "\U0001f44d", "count": 1, "users": ["kid"]}]
    assert "gone" not in by_body
    assert client.get(f"/rooms/{room['id']}", headers=_auth("dad", "father")).status_code == 403


def test_copying_again_adds_new_messages_and_keeps_what_the_family_changed(chat_client):
    _mod, client = chat_client
    secret = {"X-Internal-Secret": "test-secret"}
    client.post("/import/room", json=_old_room(), headers=secret)
    room = client.get("/rooms", headers=_auth("mom", "mother")).json()["rooms"][0]["id"]
    first = f"{room}-{9:012d}"
    assert client.delete(f"/rooms/{room}/messages/{first}", headers=_auth("mom", "mother")).status_code == 200
    more = _old_room()
    more["messages"].append({"talk_id": 11, "sender": "mom", "body": "New", "created_at": "2026-01-03T10:00:00+00:00"})
    more["messages"][0] |= {"body": "Reply, corrected", "edited_at": "2026-01-02T10:05:00+00:00"}
    assert client.post("/import/room", json=more, headers=secret).json() == {"rooms": 0, "messages": 1}
    bodies = [m["body"] for m in client.get(f"/rooms/{room}/messages", headers=_auth("mom", "mother")).json()["messages"]]
    assert "New" in bodies and "Reply, corrected" in bodies and "Dinner?" not in bodies


def test_copying_again_brings_back_who_a_one_to_one_chat_is_with(chat_client):
    _mod, client = chat_client
    secret = {"X-Internal-Secret": "test-secret"}
    alone = _old_room(kind="dm", name="", members=[{"username": "mom", "family_role": "mother", "last_read": 9}])
    client.post("/import/room", json=alone, headers=secret)
    assert client.post("/import/room", json={**alone, "name": "Robin"}, headers=secret).json() == {"rooms": 0, "messages": 0}
    [room] = client.get("/rooms", headers=_auth("mom", "mother")).json()["rooms"]
    assert room["name"] == "Robin"
