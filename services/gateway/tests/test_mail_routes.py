"""The /api/mail gateway proxy: every route is the caller's own mailbox.

The mail service is faked at ``mail_routes._call`` for the routing tests, and
``_call`` itself is tested against a fake HTTP client. Nothing here reaches a
real mail server, and every address in it is synthetic.
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from services.gateway import local_ai, mail_routes, writing_help
from services.gateway import main as gateway_main
from services.gateway.config import MAIL_SVC


@pytest.fixture()
def forwarded(monkeypatch):
    """Records what the routes ask the mail service for; answers are injected."""
    seen: list[dict] = []
    answers: dict[str, object] = {}

    async def call(method, path, *, user, params=None, json=None):
        seen.append({"method": method, "path": path, "user": user, "params": params, "json": json})
        return answers.get(path, {"ok": True})

    monkeypatch.setattr(mail_routes, "_call", call)
    return seen, answers


def test_anonymous_is_refused(monkeypatch):
    """No Bearer token: 401 before anything is asked of the mail service."""
    async def nobody(_key: str):
        return None

    monkeypatch.setattr(gateway_main, "_resolve_strict_identity", nobody)
    anon = TestClient(gateway_main.app)
    resp = anon.get("/api/mail/account")
    assert resp.status_code == 401


def test_forwards_only_the_callers_own_username(client, forwarded):
    """A spoofed X-User-Id or admin header is ignored: the token's owner wins."""
    seen, _answers = forwarded
    resp = client.get(
        "/api/mail/account",
        headers={"X-User-Id": "someone-else", "X-Is-Admin": "true", "X-User-Role": "father"},
    )
    assert resp.status_code == 200
    assert [row["user"] for row in seen] == ["testuser"]


def test_admin_cannot_address_another_mailbox(client, forwarded):
    """An admin's query parameter cannot redirect the route to another person."""
    seen, _answers = forwarded
    resp = client.get("/api/mail/folders", params={"user_id": "someone-else", "username": "someone-else"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/folders"
    assert seen[0]["user"] == "testuser"
    assert seen[0]["params"] is None


def test_messages_forwards_a_clamped_page(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/messages", params={"folder": "Archive", "page": -3, "page_size": 9999})
    assert resp.status_code == 200
    row = seen[0]
    assert row["method"] == "GET" and row["path"] == "/messages"
    assert row["params"] == {"folder": "Archive", "page": 1, "page_size": 50}


def test_message_detail_names_the_folder(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/messages/42", params={"folder": "Sent"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/messages/42"
    assert seen[0]["params"] == {"folder": "Sent"}


def test_search_needs_a_query(client, forwarded):
    assert client.get("/api/mail/search").status_code == 422


def test_search_forwards_query_and_folder(client, forwarded):
    seen, _answers = forwarded
    resp = client.get("/api/mail/search", params={"q": "dinner", "folder": "INBOX"})
    assert resp.status_code == 200
    assert seen[0]["path"] == "/search"
    assert seen[0]["params"] == {"q": "dinner", "folder": "INBOX"}


def test_connection_check_is_a_post(client, forwarded):
    seen, _answers = forwarded
    assert client.post("/api/mail/connection/test").status_code == 200
    assert seen[0]["method"] == "POST" and seen[0]["path"] == "/connection/test"


# --- _call itself, against a fake HTTP client -------------------------------


class _Response:
    def __init__(self, status: int, body):
        self.status = status
        self._body = body

    async def json(self, content_type=None):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class _Request:
    def __init__(self, response, seen, url):
        self._response = response
        self._seen = seen
        self._url = url

    async def __aenter__(self):
        return self._response

    async def __aexit__(self, *exc_info):
        return False


class _FakeClient:
    def __init__(self, response, seen):
        self._response = response
        self._seen = seen

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return False

    def request(self, method, url, **kwargs):
        self._seen.append({"method": method, "url": url, **kwargs})
        if isinstance(self._response, Exception):
            raise self._response
        return _Request(self._response, self._seen, url)


@pytest.fixture()
def http(monkeypatch):
    """Serve one canned upstream answer (or raise one) for mail_routes._call."""
    seen: list[dict] = []
    state: dict = {"response": _Response(200, {})}

    def shared_http_client():
        return _FakeClient(state["response"], seen)

    monkeypatch.setattr(gateway_main, "shared_http_client", shared_http_client)
    return state, seen


async def test_successful_body_drops_secret_keys(http):
    state, _seen = http
    state["response"] = _Response(
        200,
        {
            "linked": True,
            "provider": "mailcow",
            "password": "never",
            "nested": {"token": "never", "api_key": "never", "address": "casey@mail.invalid"},
            "rows": [{"refresh_token": "never", "uid": 4}],
        },
    )
    body = await mail_routes._call("GET", "/account", user="casey")
    assert body == {
        "linked": True,
        "provider": "mailcow",
        "nested": {"address": "casey@mail.invalid"},
        "rows": [{"uid": 4}],
    }


async def test_owner_header_is_the_only_identity_sent(http):
    _state, seen = http
    await mail_routes._call("GET", "/folders", user="casey")
    headers = seen[0]["headers"]
    assert headers["X-User-Id"] == "casey"
    assert seen[0]["url"].endswith("/folders")


async def test_error_detail_with_an_address_is_not_forwarded(http):
    state, _seen = http
    state["response"] = _Response(502, {"detail": "could not reach http://upstream.invalid:993"})
    resp = await mail_routes._call("GET", "/folders", user="casey")
    assert resp.status_code == 502
    assert b"upstream.invalid" not in resp.body
    assert b"The mail service did not answer" in resp.body


async def test_settings_gap_keeps_the_setting_name(http):
    state, _seen = http
    state["response"] = _Response(
        503,
        {"detail": "The mail setting mail_imap_port is not set.", "setting": "mail_imap_port"},
    )
    resp = await mail_routes._call("GET", "/folders", user="casey")
    assert resp.status_code == 503
    assert b"mail_imap_port" in resp.body


async def test_unlinked_mailbox_status_passes_through(http):
    state, _seen = http
    state["response"] = _Response(409, {"detail": "No mailbox is linked to this account yet"})
    resp = await mail_routes._call("GET", "/folders", user="casey")
    assert resp.status_code == 409
    assert b"No mailbox is linked" in resp.body


async def test_unreachable_service_is_a_503_that_names_no_host(http):
    state, _seen = http
    state["response"] = OSError(f"connection refused: {MAIL_SVC}")
    with pytest.raises(Exception) as raised:
        await mail_routes._call("GET", "/folders", user="casey")
    assert getattr(raised.value, "status_code", None) == 503
    assert MAIL_SVC not in str(raised.value.detail)


# --- /api/mail/improve -------------------------------------------------------

class _FakeProvider:
    """A stand-in LLM provider whose generate() the tests control."""

    def __init__(self, text: str | None = None, exc: Exception | None = None):
        self.text = text
        self.exc = exc

    async def generate(self, model, messages, options=None, chunk_callback=None):
        if self.exc is not None:
            raise self.exc
        return self.text or ""


def _improve_settings():
    return {"active_llm_provider": "ollama", "llm_local_url": "http://127.0.0.1:11434"}


async def _fake_settings():
    return _improve_settings()


async def _fake_provider(settings: dict, provider: _FakeProvider):
    return provider


async def _fake_model() -> str:
    return "ollama-llm3"


def test_improve_requires_auth(monkeypatch):
    """No Bearer token: 401 before the model is ever asked."""
    async def nobody(_key: str):
        return None

    monkeypatch.setattr(gateway_main, "_resolve_strict_identity", nobody)
    anon = TestClient(gateway_main.app)
    resp = anon.post("/api/mail/improve", json={"text": "Please meet at noon."})
    assert resp.status_code == 401


def test_improve_altered_number_is_refused(client, monkeypatch, caplog):
    """The model changed a number: 422, and the text never reaches the log."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)

    # The model returns the same sentence but with the number changed.
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(settings, _FakeProvider(text="Please meet at 5 o'clock.")),
    )

    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post(
        "/api/mail/improve",
        json={"text": "Please meet at 3 o'clock."},
    )
    assert resp.status_code == 422
    body = resp.json()
    assert "number" in body["detail"].lower() or "3" in body["detail"]

    # The text being improved must never appear in any log record.
    for record in caplog.records:
        assert "3 o'clock" not in record.getMessage()
        assert "Please meet" not in record.getMessage()


def test_improve_missing_name_is_refused(client, monkeypatch):
    """The model dropped a name: 422 naming what changed."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(settings, _FakeProvider(text="See you soon.")),
    )

    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post(
        "/api/mail/improve",
        json={"text": "See you soon, Robin."},
    )
    assert resp.status_code == 422
    assert "Robin" in resp.json()["detail"]


def test_improve_link_preserved_is_ok(client, monkeypatch):
    """A link kept intact: 200 with marked changes."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(
            settings, _FakeProvider(text="Please read https://example.com/page for details.")
        ),
    )

    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post(
        "/api/mail/improve",
        json={"text": "Please read https://example.com/page for details."},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["ok"] is True
    assert body["improved"] == "Please read https://example.com/page for details."
    assert isinstance(body["marked"], list)


def test_improve_model_busy_returns_503(client, monkeypatch):
    """SlotBusyError from the provider: 503 with a plain \"Try again\"."""
    from services.gateway.llm_providers import SlotBusyError

    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(settings, _FakeProvider(exc=SlotBusyError("no slots available"))),
    )

    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post("/api/mail/improve", json={"text": "Hello world."})
    assert resp.status_code == 503
    assert "try again" in resp.json()["detail"].lower()


def test_improve_model_down_returns_503(client, monkeypatch):
    """Provider cannot connect (model down): 503 with \"Try again\"."""
    import aiohttp

    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(settings, _FakeProvider(exc=aiohttp.ClientError("connection refused"))),
    )

    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post("/api/mail/improve", json={"text": "Hello world."})
    assert resp.status_code == 503
    assert "try again" in resp.json()["detail"].lower()


def test_improve_empty_text_refused(client, monkeypatch):
    """No text to improve: 422."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)

    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post("/api/mail/improve", json={"text": "   "})
    assert resp.status_code == 422


def test_improve_cloud_model_refused(client, monkeypatch):
    """Active provider is a cloud model: 503, text never leaves the household."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: False)

    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post("/api/mail/improve", json={"text": "Hello world."})
    assert resp.status_code == 503
    assert "local model" in resp.json()["detail"].lower()


def test_improve_realistic_mail_sentence_beginnings_pass(client, monkeypatch):
    """A four-sentence mail whose sentence beginnings change should pass:
    sentence-start words are not treated as names."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(
            settings,
            _FakeProvider(
                text="Thank you! We will be there at 5 o'clock. Please confirm."
            ),
        ),
    )
    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post(
        "/api/mail/improve",
        json={
            "text": "Thanks. We will come at 5 o'clock. Please confirm."
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["ok"] is True


def test_improve_changed_name_in_middle_refused(client, monkeypatch):
    """A changed name mid-sentence is refused."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(settings, _FakeProvider(text="See John tomorrow.")),
    )
    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post(
        "/api/mail/improve",
        json={"text": "See Robin tomorrow."},
    )
    assert resp.status_code == 422
    assert "Robin" in resp.json()["detail"]


def test_improve_changed_date_refused(client, monkeypatch):
    """A changed date is refused."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(
            settings, _FakeProvider(text="Meet on 2026-12-26.")
        ),
    )
    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post(
        "/api/mail/improve",
        json={"text": "Meet on 2026-12-25."},
    )
    assert resp.status_code == 422


def test_improve_dropped_link_refused(client, monkeypatch):
    """A dropped link is refused."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(
            settings, _FakeProvider(text="See the details.")
        ),
    )
    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post(
        "/api/mail/improve",
        json={"text": "See https://example.com/page for details."},
    )
    assert resp.status_code == 422


def test_improve_long_text_not_cut(client, monkeypatch):
    """A long text gets enough token budget and is not cut."""
    long_text = "word " * 500
    improved = long_text.replace("word", "phrase")
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    monkeypatch.setattr(
        writing_help,
        "get_provider",
        lambda settings: _fake_provider(settings, _FakeProvider(text=improved.strip())),
    )
    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post("/api/mail/improve", json={"text": long_text})
    assert resp.status_code == 200, resp.text
    assert resp.json()["improved"] == improved.strip()


def test_improve_output_hit_limit_returns_503(client, monkeypatch):
    """When the model's answer stops at the output limit, refuse 503, never the piece."""
    monkeypatch.setattr(gateway_main, "get_llm_settings", _fake_settings)
    monkeypatch.setattr(local_ai, "uses_local_llm", lambda settings: True)
    monkeypatch.setattr(gateway_main, "get_assistant_model", _fake_model)
    provider = _FakeProvider(text="some improved text")
    provider.last_done_reason = "length"
    monkeypatch.setattr(
        writing_help, "get_provider", lambda settings: _fake_provider(settings, provider)
    )
    c = TestClient(gateway_main.app, headers=client.headers)
    resp = c.post("/api/mail/improve", json={"text": "Hello world."})
    assert resp.status_code == 503
    assert "limit" in resp.json()["detail"].lower()


@pytest.mark.parametrize(("before", "after"), [
    ("see you", "I will see you there tomorrow."),
    ("i come on monday", "I come on Monday."),
    ("One two three", "One three"),
    ("Hello\n\nit are good", "Hello,\n\nit is good indeed"),
])
def test_marked_changes_lead_from_one_text_to_the_other(before, after):
    text = before
    for change in reversed(writing_help._marked_changes(before, after)):
        assert before[change["start"]:change["end"]] == change["original"]
        text = text[:change["start"]] + change["improved"] + text[change["end"]:]
    assert " ".join(text.split()) == " ".join(after.split())


@pytest.mark.parametrize(("before", "after", "changed"), [
    ("lets meet monday with robin", "Let's meet Monday with Robin.", ""),
    ("Robin comes. We eat with Kim", "Kim eats with us when Robin comes.", ""),
    ("See www.example.com/a", "Look at www.example.com/a.", ""),
    ("We ask Robin", "We ask Kim", "Robin"),
    ("We ask them", "We ask Kim", "Kim"),
    ("It costs 30", "It costs 40", "30"),
    ("Write to a@example.com", "Write to b@example.com", "a@example.com"),
])
def test_a_correction_is_fine_and_a_changed_fact_is_not(before, after, changed):
    assert writing_help._changed_fact(before, after) == changed


# --- /api/mail/mailcow/history (admin overview history proxy) ----------------


def test_mailcow_history_requires_auth(monkeypatch):
    """No Bearer token: 401 before telemetry is asked anything."""

    async def nobody(_key: str):
        return None

    monkeypatch.setattr(gateway_main, "_resolve_strict_identity", nobody)
    anon = TestClient(gateway_main.app)
    resp = anon.get("/api/mail/mailcow/history")
    assert resp.status_code == 401


def test_mailcow_history_forwards_period_and_user(client, http):
    """The period picker's choice reaches telemetry; the caller is the X-User-Id."""
    state, seen = http
    state["response"] = _Response(200, {"status": "SUCCESS", "period": "week", "points": []})
    resp = client.get("/api/mail/mailcow/history", params={"period": "week"})
    assert resp.status_code == 200
    assert resp.json()["period"] == "week"
    row = seen[0]
    assert row["method"] == "GET"
    assert row["url"].endswith("/api/telemetry/mailcow/history")
    assert row["params"] == {"period": "week"}
    assert row["headers"]["X-User-Id"] == "testuser"
    assert row["headers"]["X-Internal-Secret"]


def test_mailcow_history_defaults_to_day(client, http):
    """No period given means the day window, not a wider one."""
    state, seen = http
    state["response"] = _Response(200, {"status": "SUCCESS", "period": "day", "points": []})
    resp = client.get("/api/mail/mailcow/history")
    assert resp.status_code == 200
    assert seen[0]["params"] == {"period": "day"}


def test_mailcow_history_90day_is_forwarded(client, http):
    state, seen = http
    state["response"] = _Response(200, {"status": "SUCCESS", "period": "90day", "points": []})
    resp = client.get("/api/mail/mailcow/history", params={"period": "90day"})
    assert resp.status_code == 200
    assert seen[0]["params"] == {"period": "90day"}


def test_mailcow_history_upstream_forbidden_passes_through(client, http):
    """Telemetry's 403 (not a may_manage user) reaches the caller unchanged."""
    state, _seen = http
    state["response"] = _Response(403, {"detail": "Only an admin or a parent can view MailCow history"})
    resp = client.get("/api/mail/mailcow/history", params={"period": "day"})
    assert resp.status_code == 403
    assert "admin" in resp.json()["detail"].lower()


def test_mailcow_history_telemetry_down_is_a_503(client, http):
    """Telemetry unreachable: a 503 that names no host, never a stack trace."""
    state, _seen = http
    state["response"] = OSError("connection refused: http://telemetry.invalid:11438")
    resp = client.get("/api/mail/mailcow/history", params={"period": "day"})
    assert resp.status_code == 503
    assert "telemetry.invalid" not in resp.text
