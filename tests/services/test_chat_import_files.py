"""The chat service keeps the old Talk files: pending list, storing, member access, friendly sentence.

The chat service runs as a real server with a pretend Nextcloud; the import endpoints are the
ones the gateway's second step talks to (X-Internal-Secret, numbers and ids only).
"""
from __future__ import annotations

import contextlib
import importlib
import socket
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from urllib.parse import quote

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import Response
from sqlmodel import Session, select

from services.chat import main as chat
from services.chat.importer import message_key
from services.chat.models import Message, RoomMember

SECRET = "test-secret"


class Cloud:
    """A pretend Nextcloud that stores files per household member, with Basic auth."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.folders: set[str] = {""}
        self.app = FastAPI()
        self.app.add_api_route("/remote.php/dav/files/{user}/{path:path}", self.dav, methods=["PUT", "GET", "MKCOL"])

    async def dav(self, user: str, path: str, request: Request) -> Response:
        if not request.headers.get("authorization", "").startswith("Basic "):
            return Response(status_code=401)
        parent = path.rpartition("/")[0]
        if request.method == "MKCOL":
            code = 201 if parent in self.folders else 409
            if code == 201:
                self.folders.add(path)
            return Response(status_code=code)
        if request.method == "PUT":
            if parent not in self.folders:
                return Response(status_code=409)
            self.files[path] = await request.body()
            return Response(status_code=201)
        if path not in self.files:
            return Response(status_code=404)
        return Response(self.files[path], media_type="application/octet-stream")


@contextlib.contextmanager
def serve(app):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)


@pytest.fixture()
def house(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATABASE_URL", f"sqlite:///{tmp_path}/chat.db")
    monkeypatch.setenv("INTERNAL_SECRET", SECRET)
    monkeypatch.setenv("CHAT_FILES_MAX_MB", "3")
    monkeypatch.delenv("CHAT_FILES_FOLDER", raising=False)
    chat_mod = importlib.reload(chat)

    async def identity(request: Request):
        return {"user": request.headers["x-test-user"], "family_role": "mother"}

    import services.gateway.chat_routes as chat_routes

    monkeypatch.setattr(chat_routes, "_identity", identity)
    monkeypatch.setattr(chat_routes, "INTERNAL_SECRET", SECRET)
    monkeypatch.setattr(chat_routes, "CHAT_SVC", "http://unused")

    cloud = Cloud()
    with serve(cloud.app) as cloud_url, serve(chat_mod.app) as chat_url:
        monkeypatch.setenv("NEXTCLOUD_URL", cloud_url + "/")
        monkeypatch.setenv("NEXTCLOUD_USER", "household")
        monkeypatch.setenv("NEXTCLOUD_PASS", "made-up")
        headers = {"X-Internal-Secret": SECRET, "X-User-Id": "mom", "X-Family-Role": "mother"}
        room_id = httpx.post(
            f"{chat_url}/rooms",
            json={"kind": "group", "name": "Family", "members": [
                {"username": "mom", "family_role": "mother"},
                {"username": "sam", "family_role": "child"},
            ]},
            headers=headers,
        ).json()["id"]
        yield SimpleNamespace(cloud=cloud, chat=chat_mod, chat_url=chat_url, room=room_id, headers=headers)


def insert_talk_message(house, talk_file, room_id=None, sender="sam", body="", kind="file"):
    """Import one old Talk message into the room, with a ``talk_file`` note but no file yet."""
    room_id = room_id or house.room
    with Session(house.chat.engine) as session:
        for who, role in (("mom", "mother"), ("sam", "child")):
            if not session.exec(select(RoomMember).where(RoomMember.room_id == room_id, RoomMember.username == who)).first():
                session.add(RoomMember(room_id=room_id, username=who, role="member", family_role=role, added_by="test"))
        mid = message_key("grp", 1)
        session.add(Message(
            id=mid, room_id=room_id, sender=sender, kind=kind, body=body,
            created_at=datetime.now(UTC),
            meta={"source": "talk", "talk_id": 1, "talk_file": talk_file},
        ))
        session.commit()
        return mid


def pending(house):
    return httpx.get(f"{house.chat_url}/import/files/pending", headers=house.headers).json()["files"]


def store_file(house, message_id, data, name="a.wav", content_type="audio/wav", room=None):
    return httpx.post(
        f"{house.chat_url}/import/files",
        params={"room_id": room or house.room, "message_id": message_id},
        content=data,
        headers={"X-Internal-Secret": SECRET, "X-File-Name": quote(name), "Content-Type": content_type},
    )


def get_file(house, file_id, user="mom", room=None, headers=None, **params):
    return httpx.get(
        f"{house.chat_url}/rooms/{room or house.room}/files/{file_id}",
        params=params, headers={**house.headers, "X-User-Id": user, **(headers or {})},
    )


def messages(house, user="mom", room=None):
    return httpx.get(f"{house.chat_url}/rooms/{room or house.room}/messages",
                     headers={**house.headers, "X-User-Id": user}).json()["messages"]


def test_pending_lists_talk_file_messages_without_stored_file(house):
    talk_file = {"id": "7", "name": "a.wav", "mimetype": "audio/wav", "size": 5, "path": "sam/a.wav"}
    mid = insert_talk_message(house, talk_file)
    assert [f["message_id"] for f in pending(house)] == [mid]
    assert pending(house)[0]["talk_file"] == {"id": "7", "name": "a.wav", "mimetype": "audio/wav", "size": 5, "path": "sam/a.wav"}
    stored = store_file(house, mid, b"hello", name="a.wav")
    assert stored.status_code == 200, stored.text
    assert [f["message_id"] for f in pending(house)] == []


def test_storing_links_the_file_to_its_message_and_a_member_can_get_it(house):
    talk_file = {"id": "7", "name": "Tree.jpg", "mimetype": "image/jpeg", "size": 4, "path": "sam/Tree.jpg"}
    mid = insert_talk_message(house, talk_file, kind="image")
    answer = store_file(house, mid, photo_bytes(), name="Tree.jpg", content_type="image/jpeg")
    assert answer.status_code == 200, answer.text
    attachment = answer.json()
    assert attachment["name"] == "Tree.jpg" and attachment["type"] == "image/jpeg" and attachment["size"] == len(photo_bytes())
    assert attachment["preview"] is True
    listed = messages(house)
    msg = next(m for m in listed if m["id"] == mid)
    assert msg["meta"]["attachments"][0]["file_id"] == attachment["file_id"]
    got = get_file(house, attachment["file_id"])
    assert got.status_code == 200 and got.content == photo_bytes()
    assert got.headers["content-type"] == "image/jpeg"


def test_non_member_and_missing_file_get_uniform_404(house):
    talk_file = {"id": "8", "name": "note.txt", "mimetype": "text/plain", "size": 3, "path": "sam/note.txt"}
    mid = insert_talk_message(house, talk_file)
    stored = store_file(house, mid, b"xyz", name="note.txt")
    assert stored.status_code == 200
    file_id = stored.json()["file_id"]
    answers = [
        get_file(house, file_id, user="noah"),            # not a member
        get_file(house, file_id, user="noah", room="no-such-room"),
        get_file(house, "no-such-file", user="mom"),
    ]
    assert [a.status_code for a in answers] == [404] * 3
    assert len({a.text for a in answers}) == 1


def test_storing_the_same_file_twice_is_a_conflict_not_a_duplicate(house):
    talk_file = {"id": "9", "name": "note.txt", "mimetype": "text/plain", "size": 3, "path": "sam/note.txt"}
    mid = insert_talk_message(house, talk_file)
    assert store_file(house, mid, b"xyz", name="note.txt").status_code == 200
    again = store_file(house, mid, b"xyz", name="note.txt")
    assert again.status_code == 409 and "already in the chat" in again.json()["detail"]
    assert len(house.cloud.files) == 1


def test_too_large_is_refused_and_nothing_is_kept(house):
    talk_file = {"id": "10", "name": "big.bin", "mimetype": "application/octet-stream", "size": 9999, "path": "sam/big.bin"}
    mid = insert_talk_message(house, talk_file)
    assert store_file(house, mid, b"x" * (3 * 1024 * 1024 + 1), name="big.bin").status_code == 413
    assert house.cloud.files == {}
    assert [f["message_id"] for f in pending(house)] == [mid]


def test_friendly_sentence_while_the_file_is_not_there_yet(house):
    talk_file = {"id": "11", "name": "Song.mp3", "mimetype": "audio/mpeg", "size": 6, "path": "sam/Song.mp3"}
    mid = insert_talk_message(house, talk_file, kind="voice", body="")
    listed = messages(house)
    msg = next(m for m in listed if m["id"] == mid)
    assert msg["body"] == "This picture, recording or file is not in the family chat yet."
    assert msg["meta"]["talk_file"]["id"] == "11" and "attachments" not in msg["meta"]

    store_file(house, mid, b"notes", name="Song.mp3", content_type="audio/mpeg")
    listed = messages(house)
    msg = next(m for m in listed if m["id"] == mid)
    assert "attachments" in msg["meta"] and msg["meta"]["attachments"][0]["name"] == "Song.mp3"


def photo_bytes() -> bytes:
    import io

    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), "orange").save(out, format="JPEG")
    return out.getvalue()
