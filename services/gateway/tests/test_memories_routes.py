"""The photos of the Memories page: always the caller's own accounts, and only pictures come back."""
from __future__ import annotations

from contextlib import asynccontextmanager

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from services.gateway import main, memories_routes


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
                              "offset": 0, "limit": 120})]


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
