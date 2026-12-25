"""Files in the family chat, the whole way: gateway, chat service and a pretend Nextcloud.

All three run as real servers on this machine, so streaming, byte ranges and headers are
what a phone gets. The pretend Nextcloud refuses a file whose folder is missing, as WebDAV does.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib
import io
import os
import socket
import threading
import time
from types import SimpleNamespace
from urllib.parse import quote, unquote

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import Response
from PIL import Image
from sqlmodel import Session, select

SECRET = "test-secret"
SCRIPT = b"<html><script>alert(1)</script></html>"


class Nextcloud:
    """Folders and files in a dictionary, with the answers of a WebDAV server."""

    def __init__(self) -> None:
        self.folders: set[str] = {""}
        self.files: dict[str, bytes] = {}
        self.down = False
        self.app = FastAPI()
        self.app.add_api_route("/remote.php/dav/files/{user}/{path:path}", self.dav, methods=["PUT", "GET", "DELETE", "MKCOL"])

    async def dav(self, user: str, path: str, request: Request) -> Response:
        if self.down:
            return Response(status_code=503)
        if user != "household" or not request.headers.get("authorization", "").startswith("Basic "):
            return Response(status_code=401)
        parent = path.rpartition("/")[0]
        if request.method == "MKCOL":
            code = 405 if path in self.folders else 201 if parent in self.folders else 409
            self.folders.add(path) if code == 201 else None
            return Response(status_code=code)
        if request.method == "PUT":
            data = await request.body()
            if parent not in self.folders:
                return Response(status_code=409)
            assert path not in self.files, "a file was written over"
            self.files[path] = data
            return Response(status_code=201)
        if path not in self.files:
            return Response(status_code=404)
        if request.method == "DELETE":
            del self.files[path]
            return Response(status_code=204)
        data, wanted = self.files[path], request.headers.get("range")
        if wanted:
            first, last = wanted.removeprefix("bytes=").split("-")
            part = data[int(first) : int(last or len(data) - 1) + 1]
            return Response(part, status_code=206, headers={"Content-Range": f"bytes {first}-{int(first) + len(part) - 1}/{len(data)}"})
        return Response(data, media_type="text/html")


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
    from services.chat import main as chat
    from services.gateway import chat_routes, guest_routes

    chat = importlib.reload(chat)

    async def identity(request: Request):
        return {"user": request.headers["x-test-user"], "family_role": "mother" if request.headers["x-test-user"] == "mom" else "child"}

    monkeypatch.setattr(chat_routes, "_identity", identity)
    monkeypatch.setattr(chat_routes, "INTERNAL_SECRET", SECRET)
    gateway = FastAPI()
    for router in (guest_routes.parents, guest_routes.guest_side, chat_routes.router):
        gateway.include_router(router)
    cloud = Nextcloud()
    with serve(cloud.app) as cloud_url, serve(chat.app) as chat_url, serve(gateway) as gateway_url:
        monkeypatch.setenv("NEXTCLOUD_URL", cloud_url + "/")
        monkeypatch.setenv("NEXTCLOUD_USER", "household")
        monkeypatch.setenv("NEXTCLOUD_PASS", "made-up")
        monkeypatch.setattr(chat_routes, "CHAT_SVC", chat_url)
        mom, dad, noah = ({"username": who, "family_role": role} for who, role in (("mom", "mother"), ("dad", "father"), ("noah", "child")))
        rooms = [
            httpx.post(f"{chat_url}/rooms", json={"kind": "group", "name": name, "members": members},
                       headers={"X-Internal-Secret": SECRET, "X-User-Id": "mom", "X-Family-Role": "mother"}).json()["id"]
            for name, members in (("Family", [mom, noah]), ("Parents", [mom, dad]))
        ]
        yield SimpleNamespace(cloud=cloud, chat=chat, chat_url=chat_url, url=f"{gateway_url}/api/chat/rooms", family=rooms[0], parents=rooms[1])


def send(house, data, name="note.txt", kind="text/plain", user="noah", room=None, caption=""):
    return httpx.post(
        f"{house.url}/{room or house.family}/files", content=data, timeout=30,
        headers={"x-test-user": user, "Content-Type": kind, "X-File-Name": quote(name), "X-Caption": quote(caption)},
    )


def get(house, file_id, user="mom", room=None, headers=None, **params):
    return httpx.get(f"{house.url}/{room or house.family}/files/{file_id}", params=params, headers={"x-test-user": user, **(headers or {})})


def attachment(answer):
    assert answer.status_code == 200, answer.text
    return answer.json()["meta"]["attachments"][0]


def photo(size=(1600, 1200), rotation=None) -> bytes:
    out, exif = io.BytesIO(), Image.Exif()
    if rotation:
        exif[0x0112] = rotation
    Image.new("RGB", size, "orange").save(out, format="JPEG", exif=exif)
    return out.getvalue()


def test_a_large_file_arrives_whole_and_in_parts(house):
    data = os.urandom(2_900_000)
    sent = attachment(send(house, data, "Christmas morning.mp4", "video/mp4"))
    assert sent["size"] == len(data)
    whole = get(house, sent["file_id"])
    assert whole.status_code == 200 and hashlib.sha256(whole.content).digest() == hashlib.sha256(data).digest()
    assert whole.headers["content-type"] == "video/mp4" and whole.headers["accept-ranges"] == "bytes"
    part = get(house, sent["file_id"], headers={"Range": "bytes=2000000-2000999"})
    assert part.status_code == 206 and part.content == data[2_000_000:2_001_000]
    assert part.headers["content-range"] == f"bytes 2000000-2000999/{len(data)}"


def test_a_photo_gets_a_small_upright_preview(house):
    answer = send(house, photo(rotation=6), "Tree.jpg", "image/jpeg", caption="Our tree 🎄")
    sent = attachment(answer)
    assert answer.json()["kind"] == "image" and answer.json()["body"] == "Our tree 🎄" and sent["preview"] is True
    small = get(house, sent["file_id"], preview="true")
    with Image.open(io.BytesIO(small.content)) as picture:
        assert picture.size == (480, 640)
    listed = httpx.get(f"{house.url}/{house.family}/messages", headers={"x-test-user": "mom"}).json()
    assert sent["file_id"] in str(listed)


def test_a_damaged_picture_is_still_sent(house):
    sent = attachment(send(house, b"not a picture", "broken.png", "image/png"))
    assert sent["preview"] is False
    assert get(house, sent["file_id"], preview="true").content == b"not a picture"


def test_the_same_name_twice_stays_two_files_and_the_names_survive(house):
    name = "Größe & \"Plan\" für Oma 🎁.txt"
    first, second = (attachment(send(house, text, name)) for text in (b"one", b"two"))
    assert first["name"] == second["name"] == name
    assert get(house, first["file_id"]).content == b"one"
    answer = get(house, second["file_id"])
    assert answer.content == b"two"
    assert unquote(answer.headers["content-disposition"].split("filename*=UTF-8''")[1]) == name


@pytest.mark.parametrize(("name", "kind"), [("page.html", "text/html"), ("drawing.svg", "image/svg+xml"), ("page.html", "")])
def test_a_page_someone_sends_never_runs(house, name, kind):
    answer = get(house, attachment(send(house, SCRIPT, name, kind))["file_id"])
    assert answer.content == SCRIPT
    assert answer.headers["content-disposition"].startswith("attachment;")
    assert answer.headers["content-type"] == "application/octet-stream"
    assert answer.headers["x-content-type-options"] == "nosniff" and "sandbox" in answer.headers["content-security-policy"]


@pytest.mark.parametrize("name", ["../../../etc/passwd", "..\\..\\boot.ini", "a\r\nX-Evil: 1.txt", "..", ""])
def test_a_name_cannot_leave_its_folder(house, name):
    sent = attachment(send(house, b"x", name))
    assert "/" not in sent["name"] and "\\" not in sent["name"] and "\n" not in sent["name"]
    [path] = house.cloud.files
    folder, stored = path.rsplit("/", 1)
    assert folder == f"Jarvis/Family chat/{house.family}" and stored.startswith(sent["file_id"])
    assert "x-evil" not in get(house, sent["file_id"]).headers


def test_only_the_people_in_the_room_get_its_files(house):
    assert send(house, b"x", user="noah", room=house.parents).status_code == 403
    secret = attachment(send(house, b"surprise", "present.txt", user="mom", room=house.parents))
    answers = [
        get(house, secret["file_id"], user="noah", room=house.parents),
        get(house, secret["file_id"], user="noah"),  # through a room of their own
        get(house, "no-such-file", user="noah", room=house.parents),
    ]
    assert [answer.status_code for answer in answers] == [404] * 3
    assert len({answer.text for answer in answers}) == 1
    assert httpx.get(f"{house.chat_url}/rooms/{house.parents}/files/{secret['file_id']}", headers={"X-User-Id": "mom"}).status_code == 401


def test_too_large_is_said_plainly_and_nothing_is_kept(house):
    assert send(house, b"x" * (3 * 1024 * 1024 + 1)).status_code == 413

    def pieces():  # no length given beforehand
        for _ in range(40):
            yield b"x" * 100_000

    answer = send(house, pieces())
    assert answer.status_code == 413 and "The limit is 3 MB" in answer.json()["detail"]
    assert send(house, b"").status_code == 400
    assert house.cloud.files == {}


def test_a_deleted_message_takes_its_file_along(house):
    answer = send(house, photo(), "Tree.jpg", "image/jpeg")
    sent = attachment(answer)
    assert len(house.cloud.files) == 2
    gone = httpx.delete(f"{house.url}/{house.family}/messages/{answer.json()['id']}", headers={"x-test-user": "noah"})
    assert gone.status_code == 200 and "attachments" not in gone.json()["message"]["meta"]
    assert get(house, sent["file_id"]).status_code == 404
    for _ in range(100):
        if not house.cloud.files:
            break
        time.sleep(0.02)
    assert house.cloud.files == {}


def test_without_nextcloud_there_is_no_message_and_chat_goes_on(house, monkeypatch):
    house.cloud.down = True
    answer = send(house, b"x")
    assert answer.status_code == 502 and "try again" in answer.json()["detail"]
    monkeypatch.delenv("NEXTCLOUD_PASS")
    assert send(house, b"x").status_code == 503
    with Session(house.chat.engine) as session:
        assert session.exec(select(house.chat.ChatFile)).all() == [] and session.exec(select(house.chat.Message)).all() == []
    said = httpx.post(f"{house.url}/{house.family}/messages", json={"body": "hello"}, headers={"x-test-user": "noah"})
    assert said.status_code == 200
