"""The gateway brings the files of the old Talk chats over, one message at a time, with a member's login.

The chat service and a pretend Nextcloud run as real servers; the gateway's helpers are
pretended so no Talk or identity service is needed. Talk itself is only read.
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib
import socket
import threading
import time
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import Response
from sqlmodel import Session

from services.chat import main as chat
from services.chat.importer import message_key
from services.chat.models import Message
from services.gateway import private_chat, talk_import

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


@pytest.fixture
def gw(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATABASE_URL", f"sqlite:///{tmp_path}/chat.db")
    monkeypatch.setenv("INTERNAL_SECRET", SECRET)
    monkeypatch.setenv("CHAT_FILES_MAX_MB", "3")
    monkeypatch.delenv("CHAT_FILES_FOLDER", raising=False)
    chat_mod = importlib.reload(chat)
    import services.gateway.chat_routes as chat_routes

    async def identity(request: Request):
        return {"user": request.headers["x-test-user"], "family_role": "mother"}

    monkeypatch.setattr(chat_routes, "_identity", identity)
    monkeypatch.setattr(chat_routes, "INTERNAL_SECRET", SECRET)
    monkeypatch.setattr(chat_routes, "CHAT_SVC", "http://unused")

    cloud = Cloud()
    with serve(cloud.app) as cloud_url, serve(chat_mod.app) as chat_url:
        monkeypatch.setenv('NEXTCLOUD_URL', cloud_url + '/')
        monkeypatch.setenv('NEXTCLOUD_USER', 'household')
        monkeypatch.setenv('NEXTCLOUD_PASS', 'made-up')
        monkeypatch.setattr(talk_import, 'CHAT_SVC', chat_url)
        headers = {'X-Internal-Secret': SECRET, 'X-User-Id': 'mom', 'X-Family-Role': 'mother'}
        room_id = httpx.post(
            f'{chat_url}/rooms',
            json={'kind': 'group', 'name': 'Family', 'members': [
                {'username': 'mom', 'family_role': 'mother'},
                {'username': 'sam', 'family_role': 'child'},
            ]},
            headers=headers,
        ).json()['id']
        with Session(chat_mod.engine) as session:
            room = session.get(chat_mod.Room, room_id)
            room.meta = {'source': 'talk', 'talk_token': 'grp'}
            session.commit()

        counter = [0]

        def make_member(talk_file, sender='sam'):
            counter[0] += 1
            mid = message_key('grp', counter[0])
            with Session(chat_mod.engine) as session:
                session.add(Message(
                    id=mid, room_id=room_id, sender=sender, kind='file', body='',
                    created_at=datetime.now(UTC),
                    meta={'source': 'talk', 'talk_id': counter[0], 'talk_file': talk_file},
                ))
                session.commit()
            return mid

        creds = {
            'sam': {'nextcloud_url': cloud_url + '/', 'nextcloud_user': 'sam', 'nextcloud_pass': 'made-up'},
            'mom': {'nextcloud_url': cloud_url + '/', 'nextcloud_user': 'mom', 'nextcloud_pass': 'made-up'},
        }

        async def role_map():
            return {'sam': 'child', 'mom': 'mother'}

        async def member_creds(persons):
            return {p: creds[p] for p in persons if p in creds}

        conversations = {'grp': {'token': 'grp', 'type': 2, 'display_name': 'Family', 'last_read': 1}}

        async def ask(user, payload):
            if payload['action'] == 'list':
                return {'conversations': list(conversations.values())}
            return {'reactors': {}}

        monkeypatch.setattr(talk_import, '_household_role_map', role_map)
        monkeypatch.setattr(talk_import, '_member_credentials', member_creds)
        monkeypatch.setattr(talk_import, '_ask', ask)
        monkeypatch.setattr(private_chat, 'private_tokens', lambda: set())
        monkeypatch.setattr(talk_import, 'RETRY_WAITS_S', ())
        monkeypatch.setattr(talk_import, 'PAUSE_S', 0)

        def finished(dry_run):
            async def go():
                talk_import.start_files(dry_run=dry_run)
                await talk_import._task
            asyncio.run(go())
            return talk_import.status()

        yield SimpleNamespace(cloud=cloud, chat=chat_mod, chat_url=chat_url, room=room_id, headers=headers,
                               talk_import=talk_import, cloud_url=cloud_url, make_member=make_member, finished=finished)


def put_member_file(gw, path, data):
    gw.cloud.files[path] = data


def household_stored(gw):
    return {p: b for p, b in gw.cloud.files.items() if p.startswith("Jarvis/Family chat/")}


def test_file_is_brought_over_with_a_members_login_and_shown_on_its_message(gw):
    talk_file = {"id": "7", "name": "a.wav", "mimetype": "audio/wav", "size": 5, "path": "sam/a.wav"}
    mid = gw.make_member(talk_file)
    put_member_file(gw, "sam/a.wav", b"sound")
    before = gw.finished(dry_run=False)
    assert before["messages"] == 1 and before["files"] == 1 and before["skipped"] == {} and not before["running"]
    stored = household_stored(gw)
    assert any(p.endswith(".wav") and gw.room in p for p in stored)
    with Session(gw.chat.engine) as session:
        msg = session.get(gw.chat.Message, mid)
        assert msg.meta["attachments"][0]["name"] == "a.wav"
    answer = httpx.get(f"{gw.chat_url}/rooms/{gw.room}/messages", headers=gw.headers)
    msg = next(m for m in answer.json()["messages"] if m["id"] == mid)
    assert msg["meta"]["attachments"][0]["name"] == "a.wav"


def test_a_dry_run_counts_and_writes_nothing(gw):
    talk_file = {"id": "8", "name": "note.txt", "mimetype": "text/plain", "size": 3, "path": "sam/note.txt"}
    gw.make_member(talk_file)
    put_member_file(gw, "sam/note.txt", b"xyz")
    before = gw.finished(dry_run=True)
    assert before["messages"] == 1 and before["files"] == 1 and before["skipped"] == {}
    assert household_stored(gw) == {}


def test_a_file_that_is_too_large_is_counted_with_its_reason_and_stays(gw):
    talk_file = {"id": "9", "name": "big.bin", "mimetype": "application/octet-stream", "size": 9, "path": "sam/big.bin"}
    gw.make_member(talk_file)
    put_member_file(gw, "sam/big.bin", b"x" * (4 * 1024 * 1024))
    done = gw.finished(dry_run=False)
    assert done["messages"] == 1 and done["files"] == 0
    assert done["skipped"]["file is too large"] == 1
    assert household_stored(gw) == {}


def test_a_gone_file_is_counted_as_gone_and_stays_as_it_is(gw):
    talk_file = {"id": "10", "name": "gone.txt", "mimetype": "text/plain", "size": 3, "path": "sam/gone.txt"}
    gw.make_member(talk_file)
    done = gw.finished(dry_run=False)
    assert done["messages"] == 1 and done["files"] == 0
    assert done["skipped"]["file is gone"] == 1


def test_a_private_chat_is_never_imported(gw, monkeypatch):
    talk_file = {"id": "11", "name": "secret.txt", "mimetype": "text/plain", "size": 3, "path": "sam/secret.txt"}
    gw.make_member(talk_file)
    put_member_file(gw, "sam/secret.txt", b"s")
    import services.gateway.private_chat as pc
    monkeypatch.setattr(pc, "private_tokens", lambda: {"grp"})
    done = gw.finished(dry_run=False)
    assert done["messages"] == 1 and done["files"] == 0
    assert done["skipped"]["private chat"] == 1


def test_started_again_goes_on_where_it_stopped_and_never_stores_twice(gw, monkeypatch):
    talk_file_a = {"id": "a", "name": "a.wav", "mimetype": "audio/wav", "size": 5, "path": "sam/a.wav"}
    talk_file_b = {"id": "b", "name": "b.wav", "mimetype": "audio/wav", "size": 5, "path": "sam/b.wav"}
    gw.make_member(talk_file_a)
    gw.make_member(talk_file_b, sender="sam")
    put_member_file(gw, "sam/a.wav", b"aaa")
    put_member_file(gw, "sam/b.wav", b"bbb")
    # First run fails half way: b cannot be stored.
    original = talk_import._transfer
    state = {"fail_b": True}

    async def failing_transfer(room_id, message_id, talk_file, cred):
        if state["fail_b"] and talk_file.get("id") == "b":
            return "could not be stored; start again to retry"
        return await original(room_id, message_id, talk_file, cred)

    monkeypatch.setattr(talk_import, "_transfer", failing_transfer)
    first = gw.finished(dry_run=False)
    assert first["files"] == 1 and first["skipped"]["could not be stored; start again to retry"] == 1
    # Started again: b goes on, a is not stored twice.
    state["fail_b"] = False
    second = gw.finished(dry_run=False)
    assert second["files"] == 1 and second["skipped"] == {}
    assert len(household_stored(gw)) == 2
