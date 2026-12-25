"""Pictures into a person's own Nextcloud and on to the family, against a small pretend Nextcloud over real HTTP."""

from __future__ import annotations

import base64
import calendar
import hashlib
import tempfile
from types import SimpleNamespace
from urllib.parse import unquote

import pytest
from aiohttp import web

from services.execution import http_client, photo_uploads, photos
from services.execution.photo_uploads import Refused

PICTURE = b"\xff\xd8" + bytes(range(256)) * 9000
TAKEN = calendar.timegm((2024, 7, 4, 15, 0, 0))


class Nextcloud:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.folders = {"sam/Photos", "house/Photos", "kim/Photos"}
        self.sent: list[dict] = []
        self.full = False

    async def handle(self, request: web.Request) -> web.Response:
        path = unquote(request.path).split("/files/", 1)[1].strip("/")
        user = base64.b64decode(request.headers["Authorization"].split()[1]).decode().split(":")[0]
        assert path.startswith(f"{user}/"), "never with somebody else's login"
        above = path.rpartition("/")[0]
        if request.method == "PROPFIND":
            return web.Response(status=207 if path in self.folders else 404, text="<d:getetag>x</d:getetag>")
        if request.method == "MKCOL":
            if above not in self.folders:
                return web.Response(status=409)
            self.folders.add(path)
            return web.Response(status=201)
        if request.method == "GET":
            body, wanted = self.files[path], request.http_range
            start, end = wanted.start or 0, min(wanted.stop or len(body), len(body))
            if start >= len(body):
                return web.Response(status=416)
            return web.Response(body=body[start:end], status=206 if "Range" in request.headers else 200,
                                content_type="video/mp4" if path.endswith(".mp4") else "image/jpeg",
                                headers={"Content-Range": f"bytes {start}-{end - 1}/{len(body)}"} if "Range" in request.headers else {})
        assert request.method == "PUT" and above in self.folders
        body = await request.read()
        if self.full:
            return web.Response(status=507)
        if path in self.files and request.headers.get("If-None-Match") == "*":
            return web.Response(status=412)
        self.files[path] = body
        self.sent.append(dict(request.headers))
        return web.Response(status=201, headers={"OC-FileId": "00001234ocabc123"})


@pytest.fixture
async def cloud(monkeypatch, tmp_path):
    made = Nextcloud()
    app = web.Application(client_max_size=50_000_000)
    app.router.add_route("*", "/{path:.*}", made.handle)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    made.url = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    monkeypatch.setattr(photo_uploads, "DB", tmp_path / "new" / "uploads.db")
    for name, value in (("NEXTCLOUD_URL", made.url), ("NEXTCLOUD_USER", "house"), ("NEXTCLOUD_PASS", "x"), ("MEMORIES_PHOTO_FOLDERS", "")):
        monkeypatch.setattr(photos.config, name, value)
    made.listed = {}

    async def index_for(account, _wait):
        index = photos._Index()
        index.put(made.listed.get(account.username, []), "x")
        return index

    monkeypatch.setattr(photos, "_index_for", index_for)
    http_client._SESSION_CACHE.clear()
    yield made
    for session, _ in http_client._SESSION_CACHE.values():
        await session.close()
    http_client._SESSION_CACHE.clear()
    await runner.cleanup()


def person(cloud, name="sam", login=None):
    return SimpleNamespace(user=name, nextcloud_url=cloud.url, nextcloud_user=login or name, nextcloud_pass="x")


def spool(data=PICTURE):
    body = tempfile.SpooledTemporaryFile(max_size=1024)  # noqa: SIM115
    body.write(data)
    return body


async def send(cloud, who="sam", data=PICTURE, name="IMG_1.jpg", sha="", kind="image/jpeg", login=None):
    return await photo_uploads.keep(person(cloud, who, login), name=name, taken=TAKEN, sha256=sha, kind=kind, body=spool(data))


async def test_goes_to_the_own_account_whole_with_its_date_and_only_once(cloud):
    assert await send(cloud, sha=hashlib.sha256(PICTURE).hexdigest()) is True
    assert cloud.files == {"sam/Photos/Jarvis/2024/07/IMG_1.jpg": PICTURE}
    assert cloud.sent[0]["X-OC-Mtime"] == str(TAKEN)
    assert await send(cloud, name="again.jpg") is False
    assert len(cloud.files) == 1
    # Somebody else may have the same picture in their own account.
    assert await send(cloud, "kim") is True
    assert not [path for path in cloud.files if path.startswith("house/")]


async def test_another_picture_of_the_same_name_replaces_nothing(cloud):
    await send(cloud)
    await send(cloud, data=PICTURE + b"other")
    assert sorted(map(len, cloud.files.values())) == [len(PICTURE), len(PICTURE) + 5]


async def test_what_is_refused_and_why(cloud):
    for status, ask in (
        (409, {"login": "house"}),  # uses the family's login: a phone's pictures must not land there
        (415, {"kind": "text/html"}),
        (400, {"sha": "0" * 64}),
    ):
        with pytest.raises(Refused) as no:
            await send(cloud, **ask)
        assert no.value.status == status
    cloud.full = True
    with pytest.raises(Refused, match="full"):
        await send(cloud)
    assert cloud.files == {}
    cloud.full = False
    assert await send(cloud) is True  # a failed try is not remembered as done


async def test_a_name_cannot_leave_its_folder(cloud):
    await send(cloud, name="../../../secret/x.jpg")
    assert all(path.startswith("sam/Photos/Jarvis/2024/07/") and ".." not in path.split("/") for path in cloud.files)


async def test_a_phone_learns_what_is_there_already(cloud):
    cloud.listed["sam"] = [{"id": 1, "name": "old.jpg", "size": 10, "path": "Photos/old.jpg", "taken": 1, "version": "v"}]
    await send(cloud)
    sha = hashlib.sha256(PICTURE).hexdigest()
    ask = [{"sha256": sha, "name": "x", "size": 1}, {"sha256": "a" * 64, "name": "old.jpg", "size": 10}, {"sha256": "b" * 64, "name": "old.jpg", "size": 11}]
    assert await photo_uploads.known(person(cloud), ask) == [sha, "a" * 64]


async def test_the_family_gets_a_copy_only_when_its_owner_shares_it(cloud):
    cloud.files["sam/Photos/own.jpg"] = PICTURE
    cloud.listed["sam"] = [{"id": 5, "name": "own.jpg", "size": 1, "path": "Photos/own.jpg", "taken": TAKEN, "version": "v"}]
    with pytest.raises(Refused) as no:
        await photo_uploads.share(person(cloud, "kim"), 5)
    assert no.value.status == 404
    assert await photo_uploads.share(person(cloud), 5) == (True, 1234)
    assert cloud.files["house/Photos/From the family/2024/07/own.jpg"] == cloud.files["sam/Photos/own.jpg"] == PICTURE
    assert await photo_uploads.share(person(cloud), 5) == (False, 1234)
    assert photo_uploads.forget("sam") == 1


async def test_a_shared_picture_is_shown_once_as_the_familys(cloud, monkeypatch, tmp_path):
    monkeypatch.setattr(photos.photo_marks, "DB", tmp_path / "marks.db")
    monkeypatch.setattr(photos, "_start_warming", lambda *_: None)
    item = {"name": "own.jpg", "path": "p", "taken": TAKEN, "version": "v"}
    cloud.listed = {"house": [{**item, "id": 9}], "sam": [{**item, "id": 5}, {**item, "id": 6, "name": "b.jpg"}]}
    page = await photos.list_photos(person(cloud))
    assert sorted((p["id"], p["source"]) for p in page["photos"]) == [(6, "mine"), (9, "family")]


async def test_the_upload_route_takes_the_file_and_answers_in_words(cloud):
    from httpx import ASGITransport, AsyncClient

    from services.execution import main

    who = {"user": "sam", "nextcloud_url": cloud.url, "nextcloud_user": "sam", "nextcloud_pass": "x"}
    async with AsyncClient(transport=ASGITransport(app=main.app), base_url="http://x", headers={"X-Internal-Secret": main.INTERNAL_SECRET}) as client:
        async def post(user=who, **headers):
            import json
            return await client.post("/execute/photos/upload", data={"user_context": json.dumps(user), "name": "a.jpg", "taken": str(TAKEN)},
                                     files={"file": ("picture", PICTURE, "image/jpeg")}, headers=headers)

        assert (await post()).json() == {"new": True}
        assert cloud.files["sam/Photos/Jarvis/2024/07/a.jpg"] == PICTURE
        refused = await post({**who, "nextcloud_user": "house"})
        assert refused.status_code == 409 and "own Nextcloud" in refused.json()["detail"]
        # A role that only looks things up adds nothing, also not through a form.
        limited = await post({**who, "permissions": ["tasks.look_up"]})
        assert limited.status_code == 403 and "role" in limited.json()["detail"]
        assert (await post(**{"X-Internal-Secret": "wrong"})).status_code in (401, 403)


async def test_a_list_of_sent_pictures_from_before_the_numbers_still_works(cloud):
    import sqlite3

    photo_uploads.DB.parent.mkdir(parents=True)
    with sqlite3.connect(photo_uploads.DB) as db:
        db.execute("CREATE TABLE sent (account TEXT, sha256 TEXT, person TEXT, at INTEGER, PRIMARY KEY (account, sha256))")
    item = {"name": "own.jpg", "size": 1, "path": "Photos/own.jpg", "taken": TAKEN, "version": "v"}
    cloud.files["sam/Photos/own.jpg"] = PICTURE
    cloud.listed = {"sam": [{**item, "id": 5}], "house": [{**item, "id": 9}]}
    # Shared before the numbers were kept: the family's copy is found by its name and time.
    photo_uploads._note(photos.sources(person(cloud))[photos.SHARED], hashlib.sha256(PICTURE).hexdigest(), "sam")
    assert await photo_uploads.share(person(cloud), 5) == (False, 9)
