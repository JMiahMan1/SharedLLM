"""The old Talk chats are copied, never touched, and private ones never leave their store."""
from __future__ import annotations

import pytest

from services.gateway import talk_import

LOGINS = {"sam.cloud": "sam", "alex.cloud": "alex"}
SEALED = 'Encrypted message\n```jarvis-envelope\n{"kind": "sealed", "d": "x"}\n```'


def record(number, text="Hello", **more):
    return {"id": number, "actorType": "users", "actorId": "Sam.Cloud", "actorDisplayName": "Sam", "timestamp": 1_700_000_000 + number,
            "messageType": "comment", "message": text, "messageParameters": [], **more}


@pytest.fixture
def family(monkeypatch):
    rooms = {
        "group": {"type": 2, "display_name": "Family", "last_read": 2},
        "pair": {"type": 1, "display_name": "Alex", "last_read": 1},
        "beloved": {"type": 2, "display_name": "Us", "last_read": 1},
        "older-beloved": {"type": 2, "display_name": "Us", "last_read": 1},
        "notes": {"type": 6, "display_name": "Notes", "last_read": 1},
    }
    records = {
        "group": [record(1), record(2, "{file}", messageParameters={"file": {"type": "file", "id": "7", "name": "a.wav",
                                                                             "mimetype": "audio/wav", "size": 5}}),
                  record(3, "", messageType="system", systemMessage="reaction"),
                  record(4, "Thanks", actorId="alex.cloud", parent={"id": 1}, reactions={"+": 1})],
        "pair": [record(1)],
        "older-beloved": [record(1, SEALED), record(2, "a plain line in a private chat")],
    }
    seen = {"asked": [], "read": [], "stored": []}

    async def ask(user, payload):
        seen["asked"].append(payload["action"])
        if payload["action"] == "list":
            return {"conversations": [{"token": t, **r} for t, r in rooms.items()]}
        assert payload["action"] == "reactions"
        return {"reactors": {"+": [{"actor_type": "users", "actor_id": "sam.cloud"}]}}

    async def read(token, reader):
        seen["read"].append(token)
        return records[token]

    async def store(room):
        seen["stored"].append(room)
        return {"rooms": 1, "messages": len(room["messages"])}

    async def roles():
        return {"sam": "father", "alex": "child"}

    async def logins(names):
        return LOGINS

    monkeypatch.setattr(talk_import, "_ask", ask)
    monkeypatch.setattr(talk_import, "read_talk_room", read)
    monkeypatch.setattr(talk_import, "_store", store)
    monkeypatch.setattr(talk_import, "_household_role_map", roles)
    monkeypatch.setattr(talk_import, "_logins", logins)
    monkeypatch.setattr(talk_import, "RETRY_WAITS_S", ())
    monkeypatch.setattr(talk_import, "PAUSE_S", 0)
    monkeypatch.setattr(talk_import.private_chat, "private_tokens", lambda: {"beloved"})
    seen["records"] = records
    return seen


async def finished(dry_run):
    talk_import.start(dry_run=dry_run)
    await talk_import._task
    return talk_import.status()


async def test_every_room_is_copied_once_and_private_ones_not_at_all(family):
    done = await finished(dry_run=False)
    assert (done["rooms"], done["messages"], done["files"], done["error"], done["running"]) == (2, 4, 1, "", False)
    assert done["skipped"] == {"private chat": 2, "not a conversation (notes to self, Talk's own news)": 1}
    assert "beloved" not in family["read"] and [r["token"] for r in family["stored"]] == ["group", "pair"]
    group, pair = family["stored"]
    assert [m["username"] for m in group["members"]] == ["alex", "sam"] and group["name"] == "Family"
    assert (pair["kind"], pair["name"]) == ("dm", "")
    assert group["messages"][2]["reactions"] == {"+": ["sam"]} and group["messages"][2]["reply_to"] == 1
    assert set(family["asked"]) == {"list", "reactions"}


@pytest.mark.parametrize(("login", "members", "name"), [
    ("alex.cloud", ["alex", "sam"], ""),  # in the household, but in nobody's list: back in the chat
    ("visitor", ["sam"], "Robin"),  # not in the household: the chat keeps the name
])
async def test_a_one_to_one_chat_keeps_who_it_is_with(family, monkeypatch, login, members, name):
    async def ask(user, payload):
        return {"conversations": [{"token": "pair", "type": 1, "name": login, "display_name": "Robin", "last_read": 1}]
                if user == "sam" else []}

    async def read(token, reader):
        assert reader == "sam", "whoever is in the chat reads it"
        return family["records"][token]

    monkeypatch.setattr(talk_import, "_ask", ask)
    monkeypatch.setattr(talk_import, "read_talk_room", read)
    await finished(dry_run=False)
    [pair] = family["stored"]
    assert [m["username"] for m in pair["members"]] == members and pair["name"] == name


async def test_a_dry_run_counts_the_same_and_stores_nothing(family):
    done = await finished(dry_run=True)
    assert (done["rooms"], done["messages"], done["files"]) == (2, 4, 1) and family["stored"] == []


async def test_a_room_that_cannot_be_read_is_named_as_a_reason_and_the_rest_goes_on(family, monkeypatch):
    async def read(token, reader):
        if token == "group":
            raise RuntimeError("no")
        return family["records"][token]

    monkeypatch.setattr(talk_import, "read_talk_room", read)
    done = await finished(dry_run=False)
    assert done["rooms"] == 1 and done["skipped"]["could not be read or stored; start again to retry"] == 1


def test_a_record_keeps_who_when_and_which_file():
    file = {"type": "file", "id": "7", "name": "a.wav", "mimetype": "audio/wav", "size": 5, "link": "https://cloud.example/f/7"}
    said = talk_import.to_message(record(5, "{file}", messageType="voice-message", messageParameters={"file": file}), LOGINS)
    assert (said["sender"], said["kind"], said["body"]) == ("sam", "voice", "")
    assert said["meta"]["talk_file"] == {"id": "7", "name": "a.wav", "mimetype": "audio/wav", "size": 5}
    mention = talk_import.to_message(record(6, "Hi {mention-user1}", messageParameters={"mention-user1": {"id": "alex.cloud", "name": "Alex"}}), LOGINS)
    assert mention["body"] == "Hi @Alex"
    guest = talk_import.to_message(record(7, actorType="bots", actorId="jarvis", actorDisplayName="Jarvis"), LOGINS)
    assert (guest["sender"], guest["meta"]["sender_name"]) == ("talk:jarvis", "Jarvis")
    assert talk_import.to_message(record(8, messageType="comment_deleted"), LOGINS)["deleted"] is True


@pytest.mark.parametrize(("admin", "code"), [(True, 200), (False, 403)])
async def test_only_an_admin_starts_it_and_counting_is_the_default(monkeypatch, admin, code):
    from fastapi import FastAPI, HTTPException
    from fastapi.testclient import TestClient

    from services.gateway import chat_routes, main

    async def require(request):
        if not admin:
            raise HTTPException(status_code=403, detail="Admin only")
        return "sam"

    asked = []
    monkeypatch.setattr(main, "_require_admin", require)
    monkeypatch.setattr(talk_import, "start", lambda *, dry_run: asked.append(dry_run) or {})
    app = FastAPI()
    app.include_router(chat_routes.router)
    client = TestClient(app)
    assert client.post("/api/chat/import/talk", json={}).status_code == code
    assert client.get("/api/chat/import/talk").status_code == code
    assert client.post("/api/chat/import/talk", json={"dry_run": False}).status_code == code
    assert asked == ([True, False] if admin else [])
