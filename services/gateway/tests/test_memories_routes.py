"""The photos of the Memories page: always the caller's own accounts, and only pictures come back."""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from services.gateway import agent_loop, main, memories_routes


class Answer:
    def __init__(self, status=200, kind="application/json", body=b"", data=None):
        self.status, self.headers, self._body, self._data = status, {"Content-Type": kind}, body, data

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return None

    def __await__(self):
        async def me():
            return self

        return me().__await__()

    async def read(self):
        return self._body

    async def json(self):
        return self._data


@pytest.fixture
def web(monkeypatch):
    sent: list[tuple[str, dict]] = []
    state = {"answer": Answer(data={"photos": []}), "who": {"user": "sam", "nextcloud_user": "sam"}}

    class Client:
        def post(self, url, *, json, headers, timeout):
            assert headers["X-Internal-Secret"] == memories_routes.INTERNAL_SECRET
            sent.append((url.rsplit("/", 1)[-1], json))
            return state["answer"]

    @asynccontextmanager
    async def client():
        yield Client()

    async def who(_request, _body=None):
        if state["who"] is None:
            raise HTTPException(status_code=401)
        return state["who"]

    monkeypatch.setattr(main, "shared_http_client", client)
    monkeypatch.setattr(main, "_resolve_identity_from_request", who)
    app = FastAPI()
    app.include_router(memories_routes.router)
    return TestClient(app), sent, state


def test_the_account_is_the_callers_whatever_is_asked(web):
    client, sent, _ = web
    assert client.get("/api/memories/photos?source=mine&as_user=kim&user=kim&month=2014-07").status_code == 200
    assert sent == [("list", {"user_context": {"user": "sam", "nextcloud_user": "sam"}, "source": "mine", "month": "2014-07",
                              "offset": 0, "limit": 120, "face": ""})]


def test_nobody_signed_in_gets_nothing(web):
    client, sent, state = web
    state["who"] = None
    assert client.get("/api/memories/photos").status_code == 401
    assert client.get("/api/memories/photos/family/1").status_code == 401
    assert sent == []


@pytest.mark.parametrize(("answer", "status"), [
    (Answer(kind="image/jpeg", body=b"x"), 200),
    (Answer(kind="image/svg+xml", body=b"<svg/>"), 404),
    (Answer(kind="text/html", body=b"<p>"), 502),
    (Answer(status=404, kind="text/plain"), 404),
    (Answer(status=500, kind="text/plain"), 502),
])
def test_only_pictures_come_back(web, answer, status):
    client, _, state = web
    state["answer"] = answer
    got = client.get("/api/memories/photos/family/7?size=512")
    assert got.status_code == status
    if status == 200:
        assert got.headers["cache-control"].startswith("private")


@pytest.mark.parametrize("path", ["everyone/1", "family/x", "family/1?size=9000"])
def test_bad_questions_never_reach_nextcloud(web, path):
    client, sent, _ = web
    assert client.get(f"/api/memories/photos/{path}").status_code == 422
    assert sent == []


@pytest.mark.parametrize("name", ["household", "anonymous", ""])
def test_nobody_in_particular_gets_no_family_pictures(web, name):
    client, sent, state = web
    state["who"] = {"user": name, "nextcloud_user": "shared"}
    assert client.get("/api/memories/photos").status_code == 401
    assert client.get("/api/memories/photos/family/7").status_code == 401
    assert sent == []


def test_stories_and_marks_are_always_the_callers_and_show_names_not_logins(web, monkeypatch):
    client, sent, state = web

    async def household(_where):
        return [{"username": "mo", "display_name": "Molly"}, {"username": "sam", "display_name": "Sam"}]

    monkeypatch.setattr(main, "_household_users", household)
    state["answer"] = Answer(data={"stories": []})
    assert client.get("/api/memories/stories?user=dad").json() == {"stories": []}
    assert sent[-1] == ("stories", {"user_context": state["who"]})

    state["answer"] = Answer(data={"hearts": ["mo"], "words": [
        {"id": 1, "person": "mo", "text": "Look", "at": 5}, {"id": 2, "person": "sam", "text": "Yes", "at": 6}]})
    shown = client.post("/api/memories/photos/family/7/words", json={"text": " Yes "}).json()
    assert sent[-1][1]["text"] == "Yes" and sent[-1][1]["user_context"] == state["who"]
    assert shown["hearts"] == ["Molly"] and shown["hearted"] is False
    assert [(w["name"], w["may_erase"]) for w in shown["words"]] == [("Molly", False), ("Sam", True)]
    state["who"] = {"user": "dad", "family_role": "father"}
    assert all(w["may_erase"] for w in client.get("/api/memories/photos/family/7/marks").json()["words"])
    client.request("DELETE", "/api/memories/photos/family/7/heart")
    assert (sent[-1][1]["action"], sent[-1][1]["on"]) == ("heart", False)
    client.post("/api/memories/photos/family/7/hide", json={"what": "day", "everyone": True})
    assert (sent[-1][1]["action"], sent[-1][1]["everyone"]) == ("hide_day", True)

    assert client.post("/api/memories/photos/family/7/words", json={"text": "  "}).status_code == 400
    assert client.post("/api/memories/photos/beloved/7/words", json={"text": "x"}).status_code == 422
    state["answer"] = Answer(status=404)
    assert client.put("/api/memories/photos/family/9/heart").status_code == 404
    state["who"] = None
    assert client.get("/api/memories/stories").status_code == 401


def test_an_upload_goes_on_under_the_callers_own_name(web, monkeypatch):
    client, _, state = web
    got: list[dict] = []

    class Client:
        def post(self, url, *, data, headers, timeout):
            async def send():
                got.append({"url": url, "fields": {f[0]["name"]: f[2] for f in data._fields}})
                body = got[-1]["fields"]["file"]
                got[-1]["bytes"] = b"".join([chunk async for chunk in body])
                return state["answer"]

            return send()

    @asynccontextmanager
    async def one():
        yield Client()

    monkeypatch.setattr(main, "shared_http_client", one)
    state["answer"] = Answer(data={"new": True})
    path = "/api/memories/photos/mine?name=a.jpg&taken=5"
    sent = client.post(path, content=b"picture", headers={"Content-Type": "image/jpeg"})
    assert (sent.status_code, sent.json(), got[0]["bytes"]) == (200, {"new": True}, b"picture")
    assert got[0]["url"].endswith("/execute/photos/upload") and '"user": "sam"' in got[0]["fields"]["user_context"]

    assert client.post(path, content=b"<html>", headers={"Content-Type": "text/html"}).status_code == 415
    monkeypatch.setenv("PHOTO_UPLOAD_MAX_MB", "1")
    assert client.post(path, content=b"x" * 1_100_000, headers={"Content-Type": "image/jpeg"}).status_code == 413
    # Without a length it is counted on the way through.
    assert client.post(path, content=(b"x" * 400_000 for _ in range(3)), headers={"Content-Type": "image/jpeg"}).status_code == 413
    state["answer"] = Answer(status=409, data={"detail": "Connect your own Nextcloud account first."})
    refused = client.post(path, content=b"x", headers={"Content-Type": "image/jpeg"})
    assert (refused.status_code, refused.json()["detail"]) == (409, "Connect your own Nextcloud account first.")
    state["who"] = None
    assert client.post(path, content=b"x", headers={"Content-Type": "image/jpeg"}).status_code == 401


def test_no_picture_can_be_sent_straight_to_the_family(web):
    client, sent, _ = web
    assert client.post("/api/memories/photos/family?name=a.jpg&taken=5", content=b"x", headers={"Content-Type": "image/jpeg"}).status_code in (404, 405)
    assert client.post("/api/memories/photos/family/5/share").status_code in (404, 405)
    client.post("/api/memories/photos/mine/5/share")
    assert sent[-1][0] == "share" and sent[-1][1]["user_context"]["user"] == "sam"


def test_a_phone_hears_what_is_there_already_and_how_large_a_file_may_be(web, monkeypatch):
    client, sent, state = web
    monkeypatch.setenv("PHOTO_UPLOAD_MAX_MB", "3")
    state["answer"] = Answer(data={"known": ["a" * 64]})
    answer = client.post("/api/memories/photos/known", json={"pictures": [{"sha256": "a" * 64, "name": "x.jpg", "size": 5}]})
    assert answer.json() == {"known": ["a" * 64], "largest": 3 * 1024 * 1024}
    assert sent[0][1]["user_context"]["user"] == "sam"


def test_albums_carry_the_callers_account_and_peoples_names(web, monkeypatch):
    client, sent, state = web

    async def household(_why):
        return [{"username": "Kim", "display_name": "Kimmy"}]

    monkeypatch.setattr(main, "_household_users", household)
    state["answer"] = Answer(data={"albums": [{"id": 4, "maker": "kim"}, {"id": 3, "maker": "alex"}, {"id": 2, "maker": ""}]})
    assert [a["made_by"] for a in client.get("/api/memories/albums").json()["albums"]] == ["Kimmy", "Alex", ""]
    state["answer"] = Answer(data={"new": True})
    assert client.post("/api/memories/albums/4/photos", json={"source": "mine", "id": 9, "user": "kim"}).json() == {"new": True}
    assert sent[-1] == ("albums", {"user_context": state["who"], "action": "add", "album": 4, "source": "mine", "file_id": 9})
    assert client.post("/api/memories/albums", json={"title": ""}).status_code == 422
    state["answer"] = Answer(status=403, data={"detail": "Only a parent can do that."})
    refused = client.delete("/api/memories/albums/4")
    assert (refused.status_code, refused.json()["detail"]) == (403, "Only a parent can do that.")
    state["who"] = None
    assert client.get("/api/memories/albums").status_code == 401


def test_a_video_address_opens_one_video_for_one_person(web, monkeypatch):
    client, sent, state = web
    path = client.post("/api/memories/videos/mine/9/address").json()["path"]
    asked = []

    class Pieces:
        async def iter_chunked(self, _size):
            yield b"abc"

    class Film(Answer):
        content = Pieces()

        def close(self):
            pass

    async def resolve(who):
        asked.append(who)
        return {"user": who["rag_user"]}

    monkeypatch.setattr(main, "resolve_identity", resolve)
    monkeypatch.setattr(main, "_identity_cred_dict", lambda who: who)
    state["who"] = None  # a <video> sends no login
    state["answer"] = Film(status=206, kind="video/mp4")
    state["answer"].headers["Content-Range"] = "bytes 0-2/9"
    got = client.get(path, headers={"Range": "bytes=0-2"})
    assert (got.status_code, got.content, got.headers["content-range"]) == (206, b"abc", "bytes 0-2/9")
    assert asked == [{"rag_user": "sam"}]
    assert sent[-1] == ("video", {"user_context": {"user": "sam"}, "source": "mine", "file_id": 9})
    for other in (path.replace("/mine/9", "/mine/8"), path.replace("/mine/", "/family/"), path.replace("user=sam", "user=kim")):
        assert client.get(other).status_code == 403
    assert client.get("/api/memories/videos/mine/9").status_code == 401
    state["answer"] = Film(status=200, kind="text/html")
    assert client.get(path).status_code == 502


def test_people_can_be_searched_and_listed_for_memories(web):
    client, sent, state = web
    state["answer"] = Answer(data={"photos": [], "months": [], "sources": {}, "total": 0, "offset": 0, "next_offset": None,
                                   "on_this_day": []})
    assert client.get("/api/memories/photos?face=Molly").status_code == 200
    assert sent[-1] == ("list", {"user_context": {"user": "sam", "nextcloud_user": "sam"}, "source": "", "month": "",
                                   "face": "Molly", "offset": 0, "limit": 120})
    state["answer"] = Answer(data={"names": [{"name": "Molly", "photos": 2, "faces": 3}]})
    answer = client.get("/api/memories/faces?source=family")
    assert answer.status_code == 200
    assert answer.json() == {"names": [{"name": "Molly", "photos": 2, "faces": 3}]}
    assert sent[-1] == ("faces", {"user_context": {"user": "sam", "nextcloud_user": "sam"}, "source": "family"})


def test_a_face_can_be_named_renamed_and_removed(web, monkeypatch):
    client, sent, state = web
    who = {"user": "sam", "nextcloud_user": "sam"}

    async def household(_where):
        return [{"username": "mo", "display_name": "Molly"}, {"username": "sam", "display_name": "Sam"}]

    monkeypatch.setattr(main, "_household_users", household)
    state["answer"] = Answer(data={"hearts": [], "words": [], "faces": [
        {"id": 7, "name": "Molly", "x": 0.5, "y": 0.5, "w": 0.25, "h": 0.25, "by": "mo", "at": 123},
    ]})
    added = client.post("/api/memories/photos/family/9/faces", json={"name": " Molly "})
    assert added.status_code == 200
    assert added.json()["faces"] == [{"id": 7, "name": "Molly", "at": 123, "added_by": "Molly"}]
    assert sent[-1] == ("mark", {"user_context": who, "source": "family", "file_id": 9, "action": "face_add", "text": "Molly"})

    renamed = client.patch("/api/memories/photos/family/9/faces/7", json={"name": "Mollie"})
    assert renamed.status_code == 200
    assert sent[-1] == ("mark", {"user_context": who, "source": "family", "file_id": 9, "action": "face_rename",
                                  "number": 7, "text": "Mollie"})

    state["answer"] = Answer(data={"hearts": [], "words": [], "faces": []})
    removed = client.delete("/api/memories/photos/family/9/faces/7")
    assert removed.status_code == 200
    assert removed.json()["faces"] == []
    assert sent[-1] == ("mark", {"user_context": who, "source": "family", "file_id": 9, "action": "face_remove", "number": 7})

    blank = client.post("/api/memories/photos/family/9/faces", json={"name": "   "})
    assert blank.status_code == 400
    assert len(sent) == 3


@pytest.fixture
def recognizer(monkeypatch):
    """A two-leg client: the photo store serves bytes, the portrait helper names faces."""
    sent: list[tuple[str, dict]] = []
    state = {
        "who": {"user": "sam", "nextcloud_user": "sam"},
        "photo": Answer(status=200, kind="image/jpeg", body=b"jpeg-bytes"),
        "faces": Answer(data={"faces": [{"box": [4, 5, 6, 7], "score": 0.9, "name": "Michele", "match": 0.88}]}),
        "proxy": "http://portrait-helper",
    }

    class Client:
        def post(self, url, *, json, headers=None, timeout=None):
            sent.append((url, json))
            if state["proxy"] and url.startswith(state["proxy"]):
                return state["faces"]
            assert (headers or {}).get("X-Internal-Secret") == memories_routes.INTERNAL_SECRET
            return state["photo"]

    @asynccontextmanager
    async def client():
        yield Client()

    async def who(_request):
        if state["who"] is None:
            raise HTTPException(status_code=401)
        return state["who"]

    async def proxy():
        if state["proxy"] is None:
            raise RuntimeError("llm_local_url not configured")
        return state["proxy"]

    monkeypatch.setattr(main, "shared_http_client", client)
    monkeypatch.setattr(main, "_resolve_identity_from_request", who)
    monkeypatch.setattr(agent_loop, "sd_proxy_base_url", proxy)
    app = FastAPI()
    app.include_router(memories_routes.router)
    return TestClient(app), sent, state


def test_recognize_sends_photo_and_passes_names(recognizer):
    client, sent, _state = recognizer
    refs = [{"name": "Michele", "images": ["data:image/jpeg;base64,AAAA"]}]
    out = client.post("/api/memories/photos/family/12/recognize", json={"references": refs, "max_faces": 4})
    assert out.status_code == 200
    assert out.json() == {"faces": [{"box": [4, 5, 6, 7], "score": 0.9, "name": "Michele", "match": 0.88}]}
    photo_url, photo_body = sent[0]
    assert photo_url.endswith("/execute/photos/file")
    assert photo_body["file_id"] == 12 and photo_body["size"] == 768
    vision_url, vision_body = sent[1]
    assert vision_url == "http://portrait-helper/vision/faces"
    assert vision_body["image"].startswith("data:image/jpeg;base64,")
    assert vision_body["references"] == refs and vision_body["max_faces"] == 4


def test_recognize_requires_sign_in(recognizer):
    client, _, state = recognizer
    state["who"] = None
    assert client.post("/api/memories/photos/family/12/recognize",
                       json={"references": [{"name": "Michele", "images": ["x"]}]}).status_code == 401


def test_recognize_reports_missing_photo(recognizer):
    client, _, state = recognizer
    state["photo"] = Answer(status=404, kind="application/json", body=b"")
    assert client.post("/api/memories/photos/family/12/recognize",
                       json={"references": [{"name": "Michele", "images": ["x"]}]}).status_code == 404


def test_recognize_survives_an_unreachable_helper(recognizer):
    client, _, state = recognizer
    state["proxy"] = None
    assert client.post("/api/memories/photos/family/12/recognize",
                       json={"references": [{"name": "Michele", "images": ["x"]}]}).status_code == 503


def test_recognize_survives_an_unavailable_helper(recognizer):
    client, _, state = recognizer
    state["faces"] = Answer(status=503, kind="application/json", body=b"")
    assert client.post("/api/memories/photos/family/12/recognize",
                       json={"references": [{"name": "Michele", "images": ["x"]}]}).status_code == 503


def test_recognize_rejects_referenceless_body(recognizer):
    client, _, _ = recognizer
    assert client.post("/api/memories/photos/family/12/recognize", json={"references": []}).status_code == 422
