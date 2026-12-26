"""Link previews in the family chat: who may ask, what is fetched, and how often.

The pages themselves (parsing, thumbnails, which addresses are refused) are covered by
test_private_chat_preview.py: both chats use services/common/link_preview.py.
"""
import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services.common import link_preview
from services.gateway import cache as gateway_cache
from services.gateway import chat_routes
from services.gateway import main as gateway_main

PAGE = "https://news.example/story"
CARD = {"url": PAGE, "title": "A story", "description": "", "site_name": "News", "kind": "link", "image": None, "embed": None}


class Redis:
    def __init__(self):
        self.kv, self.ttl = {}, {}

    def incr(self, key):
        self.kv[key] = self.kv.get(key, 0) + 1
        return self.kv[key]

    def expire(self, key, seconds):
        self.ttl[key] = seconds

    def get(self, key):
        return self.kv.get(key)

    def set(self, key, value, ex=None):
        self.kv[key], self.ttl[key] = value, ex


@pytest.fixture
def chat(monkeypatch):
    """A room copied from Talk ("old-token" there, "talk-old-token" in the chat service) with one member."""
    redis, fetched = Redis(), []

    async def service(method, path, *, ident, **_):
        if path == "/internal/talk/rooms/old-token":
            return {"room_id": "talk-old-token"}
        if path == "/rooms/talk-old-token":
            if ident["user"] != "anna":
                raise HTTPException(status_code=403, detail="not a member")
            return {"id": "talk-old-token"}
        raise HTTPException(status_code=404, detail="This conversation does not exist any more.")

    async def build(url):
        fetched.append(url)
        if "away" in url:
            raise link_preview.FetchFailed("away")
        return CARD if url == PAGE else None

    async def who(request):
        user = request.headers.get("x-test-user")
        return {"user": user, "family_role": "teen"} if user else None

    monkeypatch.setattr(chat_routes, "_call", service)
    monkeypatch.setattr(chat_routes, "build_preview", build)
    monkeypatch.setattr(gateway_main, "_acting_identity", who)
    monkeypatch.setattr(gateway_cache, "get_redis", lambda: redis)
    client = TestClient(gateway_main.app)

    def ask(url=PAGE, user="anna", room="old-token"):
        return client.post(f"/api/chat/rooms/{room}/link-preview", json={"url": url}, headers={"X-Test-User": user} if user else {})

    ask.redis, ask.fetched, ask.monkeypatch = redis, fetched, monkeypatch
    return ask


def test_a_member_gets_the_card_and_the_page_is_fetched_once(chat):
    assert [chat().json(), chat().json()] == [{"preview": CARD}] * 2
    assert chat.fetched == [PAGE]
    # The kept card is found by a hash; the address of the page is no key, and nothing is the private chat's.
    assert all(PAGE not in key and key.startswith("family-chat:") for key in chat.redis.kv)


@pytest.mark.parametrize(("who", "room", "status"), [("stranger", "old-token", 403), ("anna", "gone", 404), ("", "old-token", 401), ("guest:g1", "old-token", 403)])
def test_nobody_else_gets_a_page_fetched(chat, who, room, status):
    assert chat(user=who, room=room).status_code == status
    assert chat.fetched == []


def test_a_link_without_a_preview_is_an_ordinary_answer_and_asked_again_sooner(chat):
    for url in ("https://news.example/nothing", "https://away.example/"):
        assert (chat(url).status_code, chat(url).json()) == (200, {"preview": None})
    assert len(chat.fetched) == 2
    assert {ttl for key, ttl in chat.redis.ttl.items() if ":cache:" in key} == {chat_routes.NO_PREVIEW_KEEP_S}


@pytest.mark.parametrize("url", ["http://192.168.1.20/", "http://127.1/", "http://localhost:80/", "ftp://news.example/", "http://news.example:8080/"])
def test_an_address_of_the_house_is_never_asked(chat, url):
    async def never(*_a, **_k):
        raise AssertionError("fetched")

    chat.monkeypatch.setattr(chat_routes, "build_preview", link_preview.build_preview)
    chat.monkeypatch.setattr(link_preview, "fetch", never)
    assert chat(url).json() == {"preview": None}


def test_only_fetching_counts_towards_the_limit(chat):
    chat.monkeypatch.setattr(chat_routes, "_preview_now", lambda: 1_700_000_010.0)
    for i in range(chat_routes.RATE_LIMIT):
        assert chat(f"https://news.example/{i}").status_code == 200
    refused = chat("https://news.example/one-more")
    assert refused.status_code == 429 and refused.headers["Retry-After"]
    assert chat("https://news.example/0").status_code == 200  # already known


@pytest.mark.parametrize("url", ["", "   ", "https://news.example/" + "a" * link_preview.MAX_URL_CHARS, 5, None])
def test_a_question_without_an_address_is_refused(chat, url):
    assert chat(url).status_code == 422


def test_what_is_kept_is_only_the_card(chat):
    chat()
    kept = next(value for key, value in chat.redis.kv.items() if ":cache:" in key)
    assert json.loads(kept) == {"preview": CARD}
    assert "anna" not in kept
