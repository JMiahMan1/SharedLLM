"""Family chat messages become phone notifications.

The notifier reads each family member's own conversation list and announces a
conversation's last message once, when it is new, unread and someone else's.
The phone collects those notices through a long poll on the gateway.
"""
import asyncio

import pytest
from fastapi.testclient import TestClient

from services.gateway import chat_notify
from services.gateway import main as gateway_main


class _Redis:
    def __init__(self):
        self.h: dict[str, dict[str, str]] = {}
        self.kv: dict[str, str] = {}

    async def get(self, key):
        return self.kv.get(key)

    async def set(self, key, value):
        self.kv[key] = value

    async def hgetall(self, key):
        return dict(self.h.get(key, {}))

    async def hset(self, key, field, value):
        self.h.setdefault(key, {})[field] = value


class _Resp:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        return self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _Client:
    """Identity, execution and telemetry, as far as the notifier needs them."""

    def __init__(self, conversations):
        self.conversations = conversations  # username -> list of summaries
        self.notified: list[dict] = []

    def get(self, url, **kw):
        assert url.endswith("/api/users")
        return _Resp(200, [
            {"username": "default", "nextcloud_user": "jarvis", "is_system_default": True},
            {"username": "alex", "nextcloud_user": "alex"},
            {"username": "leo", "nextcloud_user": None},
        ])

    def post(self, url, json=None, **kw):
        if url.endswith("/api/resolve"):
            return _Resp(200, {"user": json["rag_user"], "nextcloud_user": json["rag_user"]})
        if url.endswith("/execute/talk"):
            user = json["user_context"]["user"]
            return _Resp(200, {"status": "SUCCESS", "detail": {"conversations": self.conversations.get(user, [])}})
        if url.endswith("/api/telemetry/notify"):
            self.notified.append(json)
            return _Resp(200, {"status": "SUCCESS"})
        raise AssertionError(url)


def _conv(msg_id, *, actor="sam", unread=1, kind=2, text="Dinner at 6", system=False):
    return {
        "token": "fam", "display_name": "Rivera Family", "type": kind,
        "last_message_id": msg_id, "last_message": text, "last_message_actor": actor.capitalize(),
        "last_message_actor_id": actor, "unread_messages": unread, "last_message_system": system,
    }


def _run(r, client):
    return asyncio.run(chat_notify.check_once(
        r, client, identity="http://id", execution="http://ex", telemetry="http://tel", secret="s"))


def test_history_is_remembered_not_replayed_then_new_messages_notify():
    r, client = _Redis(), _Client({"alex": [_conv(10)]})
    assert _run(r, client) == 0 and client.notified == []
    client.conversations["alex"] = [_conv(11)]
    assert _run(r, client) == 1
    n = client.notified[0]
    assert n["user"] == "alex" and n["kind"] == "chat"
    assert n["title"] == "Rivera Family" and n["body"] == "Sam: Dinner at 6"
    # The conversation, at the message (docs/PUSH.md, "Deep links").
    assert n["data"]["token"] == "fam" and n["data"]["url"] == "/family?chat=fam&focus=msg-11"
    assert n["once"] == "chat:fam:11"
    assert _run(r, client) == 0, "the same message is announced once"


def test_a_brand_new_conversation_announces_its_first_message():
    r, client = _Redis(), _Client({"alex": [_conv(10)]})
    _run(r, client)
    dm = {**_conv(3, kind=1, text="Hi Dad"), "token": "newdm"}
    client.conversations["alex"] = [_conv(10), dm]
    assert _run(r, client) == 1
    assert client.notified[0]["data"]["token"] == "newdm" and client.notified[0]["body"] == "Hi Dad"


@pytest.mark.parametrize("conv", [
    _conv(11, actor="alex"),  # my own message
    _conv(11, unread=0),  # already read on another device
    _conv(11, system=True),  # "Sam joined"
])
def test_nothing_to_announce(conv):
    r, client = _Redis(), _Client({"alex": [_conv(10)]})
    _run(r, client)
    client.conversations["alex"] = [conv]
    assert _run(r, client) == 0


def test_a_direct_message_is_titled_with_the_sender():
    notice = chat_notify.notice_for(_conv(5, kind=1, text="Picking up milk"), "alex")
    assert notice["title"] == "Sam" and notice["body"] == "Picking up milk"


def test_previews_drop_envelopes_and_placeholders():
    fenced = "Leo scored 9/10\n\n```jarvis-envelope\n{\"kind\": \"game\"}\n```"
    assert chat_notify.preview(fenced) == "Leo scored 9/10"
    assert chat_notify.preview("{file}") == "Sent an attachment"


def test_one_unreachable_person_does_not_stop_the_rest(monkeypatch):
    r, client = _Redis(), _Client({"alex": [_conv(10)]})
    calls = []

    async def flaky(r_, client_, username, **kw):
        calls.append(username)
        raise ConnectionError("execution restarting")

    monkeypatch.setattr(chat_notify, "_check_user", flaky)
    assert _run(r, client) == 0 and calls == ["alex"]


# ---------------------------------------------------------------- long poll


@pytest.fixture
def waiting(monkeypatch):
    outbox: list[dict] = []

    async def user(_request):
        return "alex"

    async def telemetry(method, path, **kw):
        assert path == "/api/telemetry/notifications/alex"
        return {"notifications": list(outbox)}

    monkeypatch.setattr(gateway_main, "_user_id_from_request", user)
    monkeypatch.setattr(gateway_main, "_telemetry_call", telemetry)
    monkeypatch.setattr(gateway_main, "NOTIFY_WAIT_POLL_S", 0.01)
    return outbox


def test_a_first_wait_only_sets_the_cursor(waiting):
    waiting.append({"id": "a", "created_at": "2026-10-14T10:00:00+00:00"})
    body = TestClient(gateway_main.app).get("/api/telemetry/notifications/wait").json()
    assert body == {"notifications": [], "cursor": "2026-10-14T10:00:00+00:00"}


def test_new_notices_after_the_cursor_are_returned(waiting):
    waiting.extend([
        {"id": "a", "created_at": "2026-10-14T10:00:00+00:00"},
        {"id": "b", "created_at": "2026-10-14T10:05:00+00:00"},
    ])
    body = TestClient(gateway_main.app).get(
        "/api/telemetry/notifications/wait", params={"since": "2026-10-14T10:00:00+00:00"}).json()
    assert [n["id"] for n in body["notifications"]] == ["b"]
    assert body["cursor"] == "2026-10-14T10:05:00+00:00"


def test_nothing_new_returns_empty_when_the_wait_ends(waiting):
    body = TestClient(gateway_main.app).get(
        "/api/telemetry/notifications/wait", params={"since": "2026-10-14T10:00:00+00:00", "timeout": 0.05}).json()
    assert body == {"notifications": [], "cursor": "2026-10-14T10:00:00+00:00"}


def test_the_wait_needs_a_signed_in_user(monkeypatch):
    async def nobody(_request):
        return None

    monkeypatch.setattr(gateway_main, "_user_id_from_request", nobody)
    assert TestClient(gateway_main.app).get("/api/telemetry/notifications/wait").status_code == 401


def test_a_notice_telemetry_refuses_is_retried_next_pass():
    """Marking a message handled before telemetry accepted it lost every
    message that arrived while telemetry was restarting."""
    r, client = _Redis(), _Client({"alex": [_conv(10)]})
    _run(r, client)
    client.conversations["alex"] = [_conv(11)]
    real_post = client.post

    def down(url, json=None, **kw):
        if url.endswith("/api/telemetry/notify"):
            return _Resp(503, {})
        return real_post(url, json=json, **kw)

    client.post = down
    assert _run(r, client) == 0
    client.post = real_post
    assert _run(r, client) == 1
    assert client.notified[0]["once"] == "chat:fam:11"
    assert _run(r, client) == 0


def _two_people_client(conversations):
    """A client whose user list has two *valid* nextcloud people (alex and leo)."""
    client = _Client(conversations)
    client.get = lambda url, **kw: _Resp(200, [
        {"username": "default", "nextcloud_user": "jarvis", "is_system_default": True},
        {"username": "alex", "nextcloud_user": "alex"},
        {"username": "leo", "nextcloud_user": "leo"},
    ])
    return client


def test_one_slow_person_does_not_stop_the_rest(monkeypatch):
    """One person times out: they get one more try, the rest of the pass continues."""
    r, client = _Redis(), _two_people_client({"alex": [_conv(10)], "leo": [_conv(11)]})
    slow_calls: list[str] = []

    async def slow_check(r_, client_, username, **kw):
        slow_calls.append(username)
        if username == "alex":
            raise TimeoutError("execution timeout")
        return 1

    monkeypatch.setattr(chat_notify, "_check_user", slow_check)
    assert _run(r, client) == 1  # leo's notice still went out
    # Alex was asked, timed out, and was asked exactly once more; leo was asked once.
    assert slow_calls.count("alex") == 2 and slow_calls.count("leo") == 1


def test_one_failing_person_does_not_stop_the_rest(monkeypatch):
    """One person's failure never stops the rest: both valid people are asked."""
    r, client = _Redis(), _two_people_client({"alex": [_conv(10)], "leo": [_conv(11)]})
    calls: list[str] = []

    async def flaky(r_, client_, username, **kw):
        calls.append(username)
        if username == "alex":
            raise ConnectionError("execution restarting")
        return 1

    monkeypatch.setattr(chat_notify, "_check_user", flaky)
    assert _run(r, client) == 1  # leo's notice still went out
    assert sorted(calls) == ["alex", "leo"]


def test_a_connection_error_is_retried_once_and_not_after_an_answer(monkeypatch):
    """A connection error gets one more try; an answer, whatever it says, does not."""
    r, client = _Redis(), _two_people_client({"alex": [_conv(10)], "leo": [_conv(11)]})
    import aiohttp

    calls: list[str] = []

    async def conn_error_then_answer(r_, client_, username, **kw):
        calls.append(username)
        if username == "alex" and calls.count("alex") == 1:
            raise aiohttp.ClientConnectionError("connection reset")
        return 1

    monkeypatch.setattr(chat_notify, "_check_user", conn_error_then_answer)
    assert _run(r, client) == 2  # alex on its second try, leo on its first
    assert calls.count("alex") == 2 and calls.count("leo") == 1


def test_first_pass_with_two_people():
    """First pass with two people primes both; the second pass notifies both."""
    r, client = _Redis(), _two_people_client({"alex": [_conv(10)], "leo": [_conv(11)]})
    # First pass: nothing announced yet, but both people are recorded as seen.
    assert _run(r, client) == 0
    # Second pass: a new message from someone else is news for both.
    client.conversations["alex"] = [_conv(10), _conv(12)]
    client.conversations["leo"] = [_conv(11), _conv(13)]
    assert _run(r, client) == 2
    assert {n["user"] for n in client.notified} == {"alex", "leo"}


def test_jarvis_answer_reaches_the_asker_and_is_signed_jarvis():
    """Jarvis posts with the asker's login, so it is "theirs" and already read --
    yet the person who asked is exactly who is waiting for the answer."""
    answer = 'Tacos tonight.\n\n```jarvis-envelope\n{"kind": "assistant", "title": "Jarvis"}\n```'
    notice = chat_notify.notice_for(_conv(12, actor="alex", unread=0, text=answer), "alex")
    assert notice is not None
    assert notice["body"] == "Jarvis: Tacos tonight."
    # An ordinary message of your own still never notifies you.
    assert chat_notify.notice_for(_conv(13, actor="alex", unread=0, text="ok"), "alex") is None
    # A game card someone else posted is not mistaken for Jarvis.
    game = 'Leo 9/10\n\n```jarvis-envelope\n{"kind": "game", "title": "Trivia"}\n```'
    assert chat_notify.notice_for(_conv(14, actor="alex", unread=0, text=game), "alex") is None
