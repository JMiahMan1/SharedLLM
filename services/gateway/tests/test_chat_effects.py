"""A family chat message sent with an effect shows it to everyone who opens the chat."""
import asyncio
import json
from pathlib import Path

import pytest
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from services.gateway import chat_effects
from services.gateway import main as gateway

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def talk(tmp_path, monkeypatch):
    """The execution service's side of Talk: what was sent is what is listed."""
    monkeypatch.setattr(chat_effects, "CHAT_EFFECTS_DIR", tmp_path / "effects")
    room: list[dict] = []
    state = {"status": 200, "room": room, "payloads": []}

    async def execution(_request, _path, payload, **_kw):
        state["payloads"].append(payload)
        if payload["action"] == "send":
            if state["status"] != 200:
                return JSONResponse(status_code=state["status"], content={"detail": "down"})
            room.append({"id": 100 + len(room), "message": payload["message"]})
            return JSONResponse(content={"status": "SUCCESS", "detail": {"message_record": dict(room[-1])}})
        return JSONResponse(content={"status": "SUCCESS", "detail": {"messages": [dict(m) for m in room], "last_common_read": 7}})

    monkeypatch.setattr(gateway, "_proxy_execution_with_identity", execution)
    state["client"] = TestClient(gateway.app)
    return state


def send(talk, **body):
    return talk["client"].post("/api/communication/talk/messages", json={"token": "room1", "message": "hi", **body})


def listed(talk, token="room1"):
    return talk["client"].get("/api/communication/talk/messages", params={"token": token}).json()["detail"]


def test_the_effect_comes_back_with_the_message_and_only_with_that_one(talk):
    send(talk, message="plain")
    assert send(talk, message="party", effect="confetti").status_code == 200
    detail = listed(talk)
    assert [m.get("effect") for m in detail["messages"]] == [None, "confetti"]
    assert detail["last_common_read"] == 7
    # Message ids are only unique within a conversation.
    assert [m.get("effect") for m in listed(talk, "room2")["messages"]] == [None, None]
    # Talk itself is never told: other apps show the plain words.
    assert talk["payloads"][1] == {"action": "send", "token": "room1", "message": "party", "reply_to": None}


@pytest.mark.parametrize("effect", ["explosion", "", None, 5, ["hearts"], {"kind": "hearts"}])
def test_an_unknown_effect_is_left_out_and_the_message_still_goes(talk, effect):
    assert send(talk, effect=effect).status_code == 200
    assert "effect" not in listed(talk)["messages"][0]


def test_a_message_that_was_not_sent_keeps_no_effect(talk):
    talk["status"] = 502
    assert send(talk, effect="hearts").status_code == 502
    assert not (chat_effects.CHAT_EFFECTS_DIR / "chat_effects.db").exists()


def test_a_full_or_locked_disk_does_not_lose_the_message(talk, monkeypatch, tmp_path):
    blocked = tmp_path / "file"
    blocked.write_text("not a folder")
    monkeypatch.setattr(chat_effects, "CHAT_EFFECTS_DIR", blocked)
    assert send(talk, effect="hearts").status_code == 200
    assert listed(talk)["messages"][0]["message"] == "hi"


def test_someone_reading_while_it_is_sent_still_gets_the_effect(tmp_path, monkeypatch):
    """Talk wakes the others before the effect is stored; they wait for it."""
    monkeypatch.setattr(chat_effects, "CHAT_EFFECTS_DIR", tmp_path)

    async def scene():
        async def reader():
            answer = JSONResponse(content={"detail": {"messages": [{"id": 1}]}})
            return json.loads((await chat_effects.with_effects("room", answer)).body)

        async with chat_effects.sending("room"):
            reading = asyncio.create_task(reader())
            await asyncio.sleep(0.05)
            assert not reading.done()
            await chat_effects.remember("room", "glow", JSONResponse(content={"detail": {"message_record": {"id": 1}}}))
        return await asyncio.wait_for(reading, 2)

    assert asyncio.run(scene())["detail"]["messages"] == [{"id": 1, "effect": "glow"}]


def test_the_folder_is_kept_across_releases():
    """Without the mount every release would forget the effects; without the mkdir Docker makes the folder root's."""
    assert "- ./data/chat_effects:/app/data/chat_effects" in (ROOT / "docker-compose.yml").read_text()
    deploy = (ROOT / "scripts" / "deploy_remote.sh").read_text()
    assert deploy.index("mkdir -p data/chat_effects") < deploy.rindex("docker compose up")


def test_the_app_and_the_server_know_the_same_effects():
    listing = (ROOT / "services/ui/src/lib/messageEffects.ts").read_text().split("export const EFFECTS")[1].split("] as const")[0]
    assert {part.split("'")[1] for part in listing.split("kind: ")[1:]} == chat_effects.EFFECTS
