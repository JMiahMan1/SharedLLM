"""Gateway contract for the ``/api/bible/*`` proxy block.

The bible service answers for whichever ``username`` it is handed, so the
gateway is the only place that decides *whose* reading state a request may
touch. Two failure modes matter and both are pinned here:

* an anonymous caller reaching a personal route (positions, marks, badges);
* a caller smuggling someone else's username in the query string or the JSON
  body of a write and having it honoured.

Family sharing is deliberately **not** decided here. The bible service gates
cross-user reads on the ``bible`` scope in ``UserActivitySharing`` and answers
404 when consent is absent; the gateway's job is to forward a trustworthy
viewer, exactly as the geo block does.
"""
import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app

# Reads and writes a signed-in family member will make in normal use.
ROUTES = [
    ("get", "/api/bible/versions"),
    ("get", "/api/bible/books"),
    ("get", "/api/bible/imported-books?kind=study"),
    ("get", "/api/bible/passages?ref=John+3:16"),
    ("get", "/api/bible/search?q=faith"),
    ("get", "/api/bible/verse-of-day"),
    ("get", "/api/bible/devotional"),
    ("get", "/api/bible/devotional/sources"),
    ("get", "/api/bible/season?day=2025-03-01"),
    ("get", "/api/bible/season/plan?day=2025-03-05"),
    ("get", "/api/bible/lords-day?day=2025-06-15"),
    ("get", "/api/bible/calendar?day=2025-03-01&days=30&limit=5"),
    ("get", "/api/bible/referrals?q=pastor&category=pastoral_care"),
    ("get", "/api/bible/referrals/local-pastor"),
    ("get", "/api/bible/daily"),
    ("get", "/api/bible/study/notes?ref=John+3:16"),
    ("get", "/api/bible/editions"),
    ("get", "/api/bible/marks"),
    ("get", "/api/bible/state"),
    ("get", "/api/bible/stats"),
    ("get", "/api/bible/streaks"),
    ("post", "/api/bible/streak/freeze"),
    ("get", "/api/bible/encouragement/welcome-back"),
    ("get", "/api/bible/encouragement/streak-milestone/7"),
    ("get", "/api/bible/encouragement/daily"),
    ("get", "/api/bible/achievements"),
    ("get", "/api/bible/activity/feed"),
    ("get", "/api/bible/blb/link?ref=John+3:16"),
    ("get", "/api/bible/interlinear?ref=John+3:16"),
    ("get", "/api/bible/voices"),
    ("get", "/api/bible/narration?ref=John+3:16"),
    ("get", "/api/bible/narration/plan?ref=John+3:16"),
    ("get", "/api/bible/narration/chunk?ref=John+3:16&index=0"),
    ("get", "/api/bible/imported-books/7/sections/s-lesson-1"),
    ("get", "/api/bible/imported-books/7/resolve?ordinal=3"),
    ("get", "/api/bible/imported-books/7/assets/epub-vine.png"),
    ("get", "/api/bible/imported-books/7/chapters/1/narration/plan"),
    ("get", "/api/bible/imported-books/7/chapters/1/narration/chunk?index=0"),
    ("post", "/api/bible/admin/books/7/reformat/preview"),
    ("post", "/api/bible/admin/books/7/reformat/apply"),
    ("post", "/api/bible/study/ask"),
    ("post", "/api/bible/study/ask/stream"),
    ("get", "/api/bible/doctrine/docs"),
    ("post", "/api/bible/doctrine/ask"),
    ("post", "/api/bible/admin/doctrine/import"),
    ("get", "/api/bible/sermon-notes"),
    ("post", "/api/bible/sermon-notes"),
    ("get", "/api/bible/sermon-notes/3"),
    ("put", "/api/bible/sermon-notes/3"),
    ("delete", "/api/bible/sermon-notes/3"),
    ("post", "/api/bible/sermon-notes/3/outline"),
    ("post", "/api/bible/verse-of-day/context"),
    ("get", "/api/bible/admin/imports"),
    ("get", "/api/bible/admin/providers/api.bible/estimate?translation_id=niv"),
    ("post", "/api/bible/admin/imports"),
    ("post", "/api/bible/admin/library"),
    ("post", "/api/bible/admin/imports/upload"),
    ("get", "/api/bible/admin/interlinear"),
    ("post", "/api/bible/admin/interlinear/upload"),
    ("put", "/api/bible/marks"),
    ("delete", "/api/bible/marks/3"),
    ("put", "/api/bible/state"),
    ("post", "/api/bible/events"),
    ("get", "/api/bible/games"),
    ("get", "/api/bible/games/daily"),
    ("get", "/api/bible/games/leaderboard"),
    ("get", "/api/bible/games/attempts/7"),
    ("post", "/api/bible/games/daily/attempt"),
    ("get", "/api/bible/memorize"),
    ("post", "/api/bible/memorize"),
    ("get", "/api/bible/memorize/due"),
    ("delete", "/api/bible/memorize/4"),
    ("post", "/api/bible/memorize/4/recall"),
    ("get", "/api/bible/plans"),
    ("get", "/api/bible/plans/john-21"),
    ("get", "/api/bible/plans/john-21/family"),
    ("post", "/api/bible/plans/john-21/start"),
    ("post", "/api/bible/plans/john-21/days/3/complete"),
    ("delete", "/api/bible/plans/john-21/days/3"),
    ("post", "/api/bible/plans/john-21/catch-up"),
    ("delete", "/api/bible/plans/john-21"),
]


def _patch_bible(monkeypatch, status=200, payload=None, captured=None, raw=None):
    """Capture whatever the gateway forwards to the bible service.

    ``shared_http_client`` is also how the gateway ships request logs, and that
    POST lands after the bible call, so only bible-bound calls are recorded.
    ``raw`` makes the upstream answer with bytes instead of JSON, which is what
    an unhandled crash in the bible service actually looks like on the wire.
    """
    captured = captured if captured is not None else {}
    captured["calls"] = []
    bible_svc = str(gateway_main.BIBLE_SVC)

    class _Resp:
        def __init__(self):
            self.status = status
            self.text = raw.decode("utf-8", errors="replace") if raw else json.dumps(payload or {})
            self.headers = {"Content-Type": "image/png" if raw is not None else "application/json"}

        async def json(self, **kwargs):
            if raw is not None:
                raise json.JSONDecodeError("Expecting value", self.text, 0)
            return payload if payload is not None else {}

        async def read(self):
            return raw if raw is not None else json.dumps(payload or {}).encode()

        @property
        def content(self):
            """A streamed body, line by line, as aiohttp's StreamReader yields it."""
            body = raw if raw is not None else json.dumps(payload or {}).encode()

            async def lines():
                for line in body.splitlines(keepends=True):
                    yield line

            return lines()

    class _Client:
        async def _record(self, verb, url, **kwargs):
            if url.startswith(bible_svc):
                captured["calls"].append(
                    {
                        "verb": verb,
                        "url": url,
                        "params": kwargs.get("params"),
                        "json": kwargs.get("json"),
                        "data": kwargs.get("data"),
                        "files": kwargs.get("files"),
                        "headers": kwargs.get("headers") or {},
                    }
                )
            return _Resp()

        async def request(self, method, url, **kw):
            return await self._record(method.lower(), url, **kw)

        async def get(self, url, **kw):
            return await self._record("get", url, **kw)

        async def post(self, url, **kw):
            return await self._record("post", url, **kw)

        async def put(self, url, **kw):
            return await self._record("put", url, **kw)

        async def delete(self, url, **kw):
            return await self._record("delete", url, **kw)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(gateway_main, "shared_http_client", fake)
    return captured


def _form_fields(call):
    """Read a forwarded aiohttp FormData back as (name, value, filename) triples.

    ``FormData._fields`` holds (headers, options, value) tuples, where the part
    name and filename live in the headers MultiDict. The upload routes build a
    FormData because aiohttp has no ``files=`` argument, so the assertion has to
    read the same structure the wire would carry.
    """
    form = call["data"]
    return [(f[0].get("name"), f[2], f[0].get("filename")) for f in form._fields]


@pytest.fixture
def anon_client():
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def make_client(monkeypatch):
    def _make(user="sam", is_admin=False, key="test-token"):
        async def _resolve(api_key):
            if api_key != key:
                return None
            return {"user": user, "user_id": 7, "is_admin": is_admin}

        monkeypatch.setattr(gateway_main, "_resolve_strict_identity", _resolve)
        return TestClient(app, headers={"Authorization": f"Bearer {key}"})

    return _make


# authentication
@pytest.mark.parametrize("verb,path", ROUTES)
def test_anonymous_callers_are_rejected(anon_client, monkeypatch, verb, path):
    captured = _patch_bible(monkeypatch)
    resp = getattr(anon_client, verb)(path)
    assert resp.status_code == 401, f"{verb.upper()} {path} served an anonymous caller"
    assert captured["calls"] == [], f"{path} reached the bible service unauthenticated"


def test_a_junk_key_never_becomes_the_default_admin(make_client, monkeypatch):
    """The dangerous failure is not 'no user' -- it is 'the admin'."""
    _patch_bible(monkeypatch)
    client = make_client(user="nobody", key="valid-key")
    assert client.get("/api/bible/state").status_code in (200, 502)
    anon = TestClient(app, raise_server_exceptions=False, headers={"Authorization": "Bearer wrong"})
    assert anon.get("/api/bible/state").status_code == 401


def test_health_needs_no_credentials(monkeypatch):
    _patch_bible(monkeypatch, payload={"status": "ok"})
    assert TestClient(app).get("/api/bible/health").status_code == 200


def test_imported_books_are_proxied_to_their_own_path(make_client, monkeypatch):
    """The imported shelf must not be sent to the Scripture catalogue route."""
    captured = _patch_bible(monkeypatch, payload={"books": [], "count": 0})

    async def _allow(*_args, **_kwargs):
        return {"user": "sam", "is_admin": False}

    monkeypatch.setattr(gateway_main, "_require_identity_from_request", _allow)
    resp = make_client().get("/api/bible/imported-books", params={"kind": "study"})
    assert resp.status_code == 200
    sent = captured["calls"][-1]
    assert sent["url"].endswith("/imported-books")
    assert sent["params"]["kind"] == "study"


# identity is taken from the token, never from the request
@pytest.mark.parametrize(
    "path",
    ["/api/bible/state", "/api/bible/marks", "/api/bible/streaks", "/api/bible/daily"],
)
def test_reads_are_scoped_to_the_caller(make_client, monkeypatch, path):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").get(path)
    assert captured["calls"][-1]["params"]["username"] == "sam"


@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/bible/sermon-notes"),
        ("post", "/api/bible/sermon-notes"),
        ("get", "/api/bible/sermon-notes/3"),
        ("put", "/api/bible/sermon-notes/3"),
        ("delete", "/api/bible/sermon-notes/3"),
        ("post", "/api/bible/sermon-notes/3/outline"),
    ],
)
def test_sermon_note_routes_are_scoped_to_the_caller(make_client, monkeypatch, method, path):
    """The note owner is the token's user, never a username from the request."""
    captured = _patch_bible(monkeypatch, payload={})
    client = make_client(user="sam")
    if method == "get":
        resp = client.get(path)
    elif method in ("put", "post"):
        resp = getattr(client, method)(path, json={})
    else:
        resp = getattr(client, method)(path)
    assert resp.status_code == 200
    assert captured["calls"][-1]["params"]["username"] == "sam"


def test_the_doctrine_answer_goes_out_with_the_caller_not_a_body_username(
    make_client, monkeypatch
):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").post(
        "/api/bible/doctrine/ask", json={"question": "What is the Trinity?", "username": "someone-else"}
    )
    call = captured["calls"][-1]
    assert call["params"]["username"] == "sam"
    assert call["url"].endswith("/doctrine/ask")
    assert "username" not in call["json"]
    assert call["json"]["depth"] == "adult"


def test_a_query_supplied_user_id_cannot_reach_another_readers_totals(make_client, monkeypatch):
    """/stats has no user_id parameter on purpose -- see the route docstring."""
    captured = _patch_bible(monkeypatch, payload={})
    resp = make_client(user="sam").get("/api/bible/stats", params={"user_id": "alex"})
    assert resp.status_code == 200
    assert captured["calls"][-1]["params"]["username"] == "sam"


def test_achievements_cannot_be_read_for_another_reader(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").get("/api/bible/achievements", params={"user_id": "alex"})
    assert captured["calls"][-1]["params"]["username"] == "sam"


def test_state_write_ignores_a_username_in_the_body(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").put(
        "/api/bible/state", json={"username": "alex", "book": "John", "chapter": 3, "verse": 16}
    )
    sent = captured["calls"][-1]
    assert sent["params"]["username"] == "sam"
    assert "username" not in sent["json"], "the body's username must never reach the bible service"


def test_mark_write_ignores_a_username_in_the_body(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").put(
        "/api/bible/marks", json={"username": "alex", "ref": "John 3:16", "kind": "highlight"}
    )
    sent = captured["calls"][-1]
    assert sent["params"]["username"] == "sam"
    assert sent["json"]["ref"] == "John 3:16"


def test_deleting_someone_elses_mark_uses_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").delete("/api/bible/marks/3", params={"username": "alex"})
    assert captured["calls"][-1]["params"]["username"] == "sam"


def test_events_forward_only_the_three_metadata_fields(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").post(
        "/api/bible/events",
        json={"kind": "chapter_read", "ref": "John 3", "value": 3, "note": "my private note"},
    )
    sent = captured["calls"][-1]["json"]
    assert sent == {"kind": "chapter_read", "ref": "John 3", "value": 3}
    assert "note" not in sent, "free text must not ride along on a reading event"


# family sharing: viewer is forwarded, consent is the bible service's job
def test_activity_summary_sends_the_viewer_so_consent_can_be_checked(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").get("/api/bible/activity/summary", params={"user_id": "alex"})
    sent = captured["calls"][-1]["params"]
    assert sent["username"] == "alex", "the requested reader must survive"
    assert sent["target"] == "sam", "the bible service needs the viewer to apply consent"


def test_a_refused_cross_user_read_stays_404(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=404, payload={"detail": "Not found"})
    resp = make_client(user="sam").get(
        "/api/bible/activity/summary", params={"user_id": "alex"}
    )
    assert resp.status_code == 404, "an unshared reader must not look like an outage"


def test_activity_feed_is_scoped_to_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").get("/api/bible/activity/feed")
    assert captured["calls"][-1]["params"]["viewer"] == "sam"


# encouragement verses and the grace day
def test_the_grace_day_is_a_post_for_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"ok": True, "grace_day_date": "2026-12-18"})
    resp = make_client(user="sam").post("/api/bible/streak/freeze")
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["verb"] == "post"
    assert call["url"] == f"{gateway_main.BIBLE_SVC}/streak/freeze"
    assert call["params"] == {"username": "sam"}
    assert call["json"] is None


def test_the_grace_day_ignores_a_username_in_the_query(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"ok": True})
    make_client(user="sam").post("/api/bible/streak/freeze", params={"username": "alex"})
    assert captured["calls"][-1]["params"] == {"username": "sam"}


def test_an_unneeded_grace_day_keeps_its_own_message(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=400, payload={"detail": "Your streak is still intact; no grace day needed."})
    resp = make_client(user="sam").post("/api/bible/streak/freeze")
    assert resp.status_code == 400
    assert "still intact" in resp.json()["detail"]


def test_a_reader_with_no_state_gets_the_upstream_404(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=404, payload={"detail": "No reading state found for this user."})
    resp = make_client(user="sam").post("/api/bible/streak/freeze")
    assert resp.status_code == 404
    assert "No reading state" in resp.json()["detail"]


def test_welcome_back_is_a_single_get_for_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"reference": "John 3:16", "text": "For God so loved"})
    resp = make_client(user="sam").get("/api/bible/encouragement/welcome-back")
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["verb"] == "get"
    assert call["url"] == f"{gateway_main.BIBLE_SVC}/encouragement/welcome-back"
    assert call["params"] == {"username": "sam"}


def test_welcome_back_does_not_forward_a_client_username(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"reference": "Psalm 34:18"})
    make_client(user="sam").get("/api/bible/encouragement/welcome-back", params={"username": "alex"})
    assert captured["calls"][-1]["params"] == {"username": "sam"}


def test_the_streak_milestone_keeps_the_days_path_segment(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"reference": "Psalm 23:1"})
    resp = make_client(user="sam").get("/api/bible/encouragement/streak-milestone/30")
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["verb"] == "get"
    assert call["url"] == f"{gateway_main.BIBLE_SVC}/encouragement/streak-milestone/30"
    assert call["params"] == {"username": "sam"}


def test_an_undefined_milestone_stays_a_404_with_its_detail(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=404, payload={"detail": "No milestone verse defined for 6 days."})
    resp = make_client(user="sam").get("/api/bible/encouragement/streak-milestone/6")
    assert resp.status_code == 404
    assert "6 days" in resp.json()["detail"]


def test_a_non_numeric_milestone_never_reaches_the_service(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    resp = make_client(user="sam").get("/api/bible/encouragement/streak-milestone/seven")
    assert resp.status_code == 422
    assert captured["calls"] == []


def test_daily_encouragement_is_scoped_to_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"reference": "Isaiah 41:10"})
    resp = make_client(user="sam").get("/api/bible/encouragement/daily")
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["verb"] == "get"
    assert call["url"] == f"{gateway_main.BIBLE_SVC}/encouragement/daily"
    assert call["params"] == {"username": "sam"}


def test_an_encouragement_fault_is_still_a_502(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=500, payload={})
    assert make_client(user="sam").get("/api/bible/encouragement/daily").status_code == 502


# translation of upstream failures
def test_verse_context_forwards_only_the_four_choices(make_client, monkeypatch):
    """A client may choose the day, translation, scope and refresh -- nothing else."""
    captured = _patch_bible(monkeypatch, payload={"verse": {}, "context": {}})
    resp = make_client(user="sam").post(
        "/api/bible/verse-of-day/context",
        json={
            "day": "2026-10-17",
            "version": "kjv",
            "scope": "nt",
            "refresh": True,
            "username": "alex",
            "question": "my private question",
        },
    )
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["verb"] == "post"
    assert call["json"] == {
        "day": "2026-10-17",
        "version": "kjv",
        "scope": "nt",
        "refresh": True,
    }
    assert "username" not in call["json"]


def test_verse_context_defaults_to_every_verse_without_a_refresh(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"verse": {}, "context": {}})
    make_client(user="sam").post("/api/bible/verse-of-day/context", json={})
    assert captured["calls"][-1]["json"] == {
        "day": None,
        "version": None,
        "scope": "all",
        "refresh": False,
    }


def test_study_notes_forward_only_what_the_caller_asked_for(make_client, monkeypatch):
    """Study notes are reference material, so no username travels with them."""
    captured = _patch_bible(
        monkeypatch,
        payload={"version": "nkjv", "notes": [], "count": 0, "available_kinds": {}},
    )
    resp = make_client(user="sam").get(
        "/api/bible/study/notes", params={"ref": "John 3:16", "kind": "commentary"}
    )
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["verb"] == "get"
    assert call["params"] == {"ref": "John 3:16", "kind": "commentary"}
    assert "username" not in call["params"]


def test_study_notes_keep_the_upstream_explanation_of_there_being_none(make_client, monkeypatch):
    """A translation with no study material must say so, not look broken."""
    detail = {"version": "kjv", "notes": [], "count": 0, "note": "kjv carries no study notes"}
    _patch_bible(monkeypatch, payload=detail)
    resp = make_client(user="sam").get("/api/bible/study/notes", params={"ref": "John 3:16"})
    assert resp.status_code == 200
    assert resp.json()["note"] == "kjv carries no study notes"


def test_an_unknown_study_note_kind_stays_a_400(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=400, payload={"detail": "unknown study note kind 'sermon'"})
    resp = make_client(user="sam").get("/api/bible/study/notes", params={"ref": "John 3:16"})
    assert resp.status_code == 400
    assert "sermon" in resp.json()["detail"]


def test_the_study_editions_catalogue_carries_no_username(make_client, monkeypatch):
    """Which study Bibles exist is server state, not anything a user owns."""
    captured = _patch_bible(
        monkeypatch, payload={"version": "nkjv", "default": "kjv", "editions": [], "other_translations": []}
    )
    resp = make_client(user="sam").get("/api/bible/editions", params={"version": "nkjv"})
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"] == f"{gateway_main.BIBLE_SVC}/editions"
    assert call["params"] == {"version": "nkjv"}
    assert "username" not in call["params"]


def test_the_cross_version_switch_is_passed_as_a_flag_and_only_when_asked(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"version": "nkjv", "notes": [], "count": 0})

    off = make_client(user="sam").get("/api/bible/study/notes", params={"ref": "John 3:16"})
    assert off.status_code == 200
    assert "cross_version" not in captured["calls"][-1]["params"]

    on = make_client(user="sam").get(
        "/api/bible/study/notes", params={"ref": "John 3:16", "cross_version": "true"}
    )
    assert on.status_code == 200
    assert captured["calls"][-1]["params"]["cross_version"] == "true"


def test_a_chosen_study_bible_is_passed_through(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"version": "nkjv", "notes": [], "count": 0})
    resp = make_client(user="sam").get(
        "/api/bible/study/notes", params={"ref": "John 3:16", "edition": "nkjv-macarthur"}
    )
    assert resp.status_code == 200
    assert captured["calls"][-1]["params"]["edition"] == "nkjv-macarthur"


def test_an_unimported_corpus_stays_503_with_its_message(make_client, monkeypatch):
    """No corpus is an operator problem, and the message names the import."""
    _patch_bible(
        monkeypatch,
        status=503,
        payload={"detail": "No Bible text is imported. Run: python -m services.bible.import_corpus"},
    )
    resp = make_client(user="sam").get("/api/bible/passages", params={"ref": "John 3:16"})
    assert resp.status_code == 503
    assert "import_corpus" in resp.json()["detail"]


def test_an_unconfigured_blb_url_is_not_flattened_to_502(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=503, payload={"detail": "blb_base_url is not configured."})
    resp = make_client(user="sam").get("/api/bible/blb/link", params={"ref": "John 3:16"})
    assert resp.status_code == 503
    assert "blb_base_url" in resp.json()["detail"]


def test_a_genuine_upstream_fault_is_502(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=502, payload={})
    assert make_client(user="sam").get("/api/bible/stats").status_code == 502


# transport
def test_unset_optional_params_are_dropped_not_forwarded_as_none(make_client, monkeypatch):
    """yarl raises on a None query value, so this would be a 500 without the drop."""
    captured = _patch_bible(monkeypatch, payload={})
    resp = make_client(user="sam").get("/api/bible/passages", params={"ref": "John 3:16"})
    assert resp.status_code == 200
    assert captured["calls"][-1]["params"] == {"ref": "John 3:16"}


def test_every_upstream_call_carries_the_internal_secret(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").get("/api/bible/passages", params={"ref": "John 3:16"})
    headers = captured["calls"][-1]["headers"]
    assert headers.get("X-Internal-Secret") == gateway_main.INTERNAL_SECRET


def test_the_daily_route_is_a_single_get_for_the_android_widget(make_client, monkeypatch):
    """The home-screen widget can only issue a bearer-authenticated GET."""
    captured = _patch_bible(monkeypatch, payload={"day": "2026-01-01"})
    resp = make_client(user="sam").get("/api/bible/daily")
    assert resp.status_code == 200
    assert captured["calls"][-1]["verb"] == "get"

# read-aloud
def test_the_voice_list_never_carries_a_username(make_client, monkeypatch):
    """These are engine voices, not reading state; nothing personal travels."""
    captured = _patch_bible(monkeypatch, payload={"voices": ["af_heart"], "count": 1})
    resp = make_client(user="sam").get("/api/bible/voices")
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/voices")
    assert not call["params"]


def test_narration_forwards_only_the_passage_and_the_voice(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"audio_base64": "AAA="})
    resp = make_client(user="sam").get(
        "/api/bible/narration", params={"ref": "John 3:16", "version": "nkjv", "voice": "af_heart"}
    )
    assert resp.status_code == 200
    assert captured["calls"][-1]["params"] == {
        "ref": "John 3:16",
        "version": "nkjv",
        "voice": "af_heart",
    }


def test_an_unset_voice_is_dropped_rather_than_forwarded_empty(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"audio_base64": "AAA="})
    make_client(user="sam").get("/api/bible/narration", params={"ref": "John 3:16"})
    assert "version" not in captured["calls"][-1]["params"]


def test_a_missing_kokoro_voice_keeps_the_install_hint(make_client, monkeypatch):
    """A missing voice file is an operator problem with a known fix."""
    _patch_bible(
        monkeypatch,
        status=503,
        payload={"detail": "Kokoro voices missing. Install them with POST /execute/tts/download"},
    )
    resp = make_client(user="sam").get("/api/bible/narration", params={"ref": "John 3:16"})
    assert resp.status_code == 503
    assert "/execute/tts/download" in resp.json()["detail"]


def test_a_passage_that_is_too_long_to_narrate_is_a_400(make_client, monkeypatch):
    captured = _patch_bible(
        monkeypatch, status=400, payload={"detail": "That passage is 200 verses. Select a shorter passage."}
    )
    resp = make_client(user="sam").get("/api/bible/narration", params={"ref": "Psalms 119"})
    assert resp.status_code == 400
    assert "shorter passage" in resp.json()["detail"]
    assert captured["calls"]


def test_the_narration_plan_is_asked_without_a_voice_when_none_is_chosen(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"count": 12, "chunks": []})
    resp = make_client(user="sam").get("/api/bible/narration/plan", params={"ref": "Romans 8"})
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/narration/plan")
    assert call["params"] == {"ref": "Romans 8"}


def test_one_piece_is_asked_for_by_its_index(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"audio_base64": "AAA=", "index": 3})
    resp = make_client(user="sam").get(
        "/api/bible/narration/chunk",
        params={"ref": "Romans 8", "index": 3, "version": "nkjv", "voice": "af_heart"},
    )
    assert resp.status_code == 200
    assert captured["calls"][-1]["params"] == {
        "ref": "Romans 8",
        "index": 3,
        "version": "nkjv",
        "voice": "af_heart",
    }


def test_a_piece_past_the_end_is_the_readers_problem_not_the_operators(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=400, payload={"detail": "There are 12 pieces. Ask for 0 to 11."})
    resp = make_client(user="sam").get(
        "/api/bible/narration/chunk", params={"ref": "Romans 8", "index": 99}
    )
    assert resp.status_code == 400
    assert "12 pieces" in resp.json()["detail"]


def test_a_missing_voice_file_still_names_its_fix_on_the_piece_route(make_client, monkeypatch):
    _patch_bible(
        monkeypatch,
        status=503,
        payload={"detail": "Kokoro voices missing. Install them with POST /execute/tts/download"},
    )
    resp = make_client(user="sam").get(
        "/api/bible/narration/chunk", params={"ref": "Romans 8", "index": 0}
    )
    assert resp.status_code == 503
    assert "/execute/tts/download" in resp.json()["detail"]


# imports are an administrator's job
def test_a_family_member_cannot_import_a_translation(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    resp = make_client(user="sam", is_admin=False).post(
        "/api/bible/admin/imports", json={"code": "esv", "kind": "json"}
    )
    assert resp.status_code == 403
    assert captured["calls"] == [], "a non-admin reached the importer"


def test_an_anonymous_upload_never_reaches_the_service(anon_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    resp = anon_client.post("/api/bible/admin/imports/upload", data={"code": "esv"})
    assert resp.status_code == 401
    assert captured["calls"] == []


def test_an_import_forwards_only_the_declared_fields(make_client, monkeypatch):
    """An unexpected key is dropped here rather than reaching the filesystem."""
    captured = _patch_bible(monkeypatch, payload={"status": "succeeded"})
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/imports",
        json={
            "code": "esv",
            "kind": "pdf",
            "source_path": "/data/bible/esv.pdf",
            "import_notes": True,
            "edition": "",
            "license_class": "public_domain",
        },
    )
    assert resp.status_code == 200
    assert captured["calls"][-1]["json"] == {
        "code": "esv",
        "kind": "pdf",
        "source_path": "/data/bible/esv.pdf",
        "import_notes": True,
    }


def test_a_refusal_is_reported_as_a_readable_report_not_a_bare_422(make_client, monkeypatch):
    _patch_bible(
        monkeypatch,
        payload={
            "status": "failed",
            "code": "esv",
            "message": "Exodus is missing from that PDF",
            "log": ["Refused: Exodus is missing from that PDF"],
        },
    )
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/imports", json={"code": "esv", "kind": "pdf"}
    )
    assert resp.status_code == 422
    assert "Exodus" in resp.json()["message"]


def test_the_import_catalogue_is_admin_only(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"versions": [], "runs": []})
    assert make_client(user="sam", is_admin=False).get("/api/bible/admin/imports").status_code == 403
    assert make_client(user="alex", is_admin=True).get("/api/bible/admin/imports").status_code == 200
    assert captured["calls"][-1]["url"].endswith("/admin/imports")


def test_an_unset_import_directory_reaches_the_operator(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=503, payload={"detail": "BIBLE_IMPORT_DIR is not configured."})
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/imports", json={"code": "esv", "provider": "api.bible", "provider_id": "ESV"}
    )
    assert resp.status_code == 503
    assert "BIBLE_IMPORT_DIR" in resp.json()["detail"]


def test_the_upload_is_remultiparted_with_its_file(make_client, monkeypatch):
    """The bible service decides what the file is, so it must receive the bytes."""
    captured = _patch_bible(monkeypatch, payload={"status": "succeeded", "verse_count": 31102})
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/imports/upload",
        files={"file": ("nkjv.epub", b"PK\x03\x04fake", "application/epub+zip")},
        data={"code": "nkjv", "kind": "epub", "import_notes": "true", "edition": "nkjv-macarthur"},
    )
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/admin/imports/upload")
    fields = {name: value for name, value, _filename in _form_fields(call)}
    files = {name: (filename, value) for name, value, filename in _form_fields(call) if filename}
    assert files["file"][0] == "nkjv.epub"
    assert fields["import_notes"] == "true"
    assert fields["edition"] == "nkjv-macarthur"


def test_an_upload_without_a_file_is_refused_before_the_service(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/imports/upload", data={"code": "esv"}
    )
    assert resp.status_code == 400
    assert captured["calls"] == []


def test_a_bible_crash_is_reported_with_its_status_and_text(make_client, monkeypatch):
    """An unhandled importer crash answers plain text, and the operator sees it.

    Decoding that body as JSON used to raise a JSONDecodeError inside this
    middleware, so a 500 from the bible service reached the admin page as an
    opaque failure with no hint that the importer had crashed at all.
    """
    _patch_bible(monkeypatch, status=500, raw=b"Internal Server Error")
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/imports/upload",
        files={"file": ("nkjv.epub", b"PK\x03\x04fake", "application/epub+zip")},
        data={"code": "nkjv", "kind": "epub"},
    )
    assert resp.status_code == 500
    detail = resp.json()["detail"]
    assert "non-JSON response" in detail
    assert "Internal Server Error" in detail


def test_the_cost_estimate_reports_what_would_still_be_requested(make_client, monkeypatch):
    """The number that stops a month's allowance being spent by accident."""
    captured = _patch_bible(
        monkeypatch,
        payload={
            "translation_id": "niv",
            "chapters": 1189,
            "cached": 1189,
            "remaining": 0,
            "calls": 0,
            "budget": 1200,
            "within_budget": True,
        },
    )
    resp = make_client(user="alex", is_admin=True).get(
        "/api/bible/admin/providers/api.bible/estimate", params={"translation_id": "niv"}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["remaining"] == 0 and body["within_budget"] is True
    call = captured["calls"][-1]
    assert call["url"] == f"{gateway_main.BIBLE_SVC}/admin/providers/api.bible/estimate"
    assert call["params"] == {"translation_id": "niv"}


def test_an_estimate_over_the_budget_is_passed_through_so_the_ui_can_warn(make_client, monkeypatch):
    _patch_bible(
        monkeypatch,
        payload={"chapters": 1189, "cached": 0, "remaining": 1189, "budget": 500, "within_budget": False},
    )
    resp = make_client(user="alex", is_admin=True).get(
        "/api/bible/admin/providers/api.bible/estimate", params={"translation_id": "nlt"}
    )
    assert resp.status_code == 200
    assert resp.json()["within_budget"] is False


def test_estimating_a_cost_is_admin_only(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"remaining": 0})
    resp = make_client(user="sam").get(
        "/api/bible/admin/providers/api.bible/estimate", params={"translation_id": "niv"}
    )
    assert resp.status_code == 403
    assert captured["calls"] == []


def test_a_dry_run_is_forwarded_as_a_flag_and_not_as_a_string(make_client, monkeypatch):
    payload = gateway_main._bible_import_payload(
        {"code": "nlt", "provider": "api.bible", "provider_id": "d6e14a625393b4da-01", "dry_run": True}
    )
    assert payload["dry_run"] is True
    assert payload["code"] == "nlt"


def test_the_call_budget_is_forwarded_as_a_number(make_client, monkeypatch):
    payload = gateway_main._bible_import_payload({"code": "nlt", "budget": 1200})
    assert payload["budget"] == 1200
    assert gateway_main._bible_import_payload({"code": "nlt"}) == {"code": "nlt"}


def test_the_library_folder_is_forwarded_as_a_path_not_a_query_string(make_client, monkeypatch):
    """A folder name is operator input, so it travels in the body.

    WebDAV folder names carry slashes and can carry semicolons, so putting one
    in a query string is a quoting problem waiting to happen.
    """
    captured = _patch_bible(monkeypatch, payload={"root": "/Books/Text", "entries": [], "count": 0})
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/library", json={"path": "/Books/Text/Thomas Nelson; NKJV (3198)"}
    )
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"] == f"{gateway_main.BIBLE_SVC}/admin/library"
    assert call["json"] == {"path": "/Books/Text/Thomas Nelson; NKJV (3198)"}


def test_browsing_the_library_with_no_path_asks_for_the_shelf_root(make_client, monkeypatch):
    """The admin page lists the shelf first, so an absent path means the root."""
    captured = _patch_bible(monkeypatch, payload={"root": "/Books/Text", "entries": []})
    resp = make_client(user="alex", is_admin=True).post("/api/bible/admin/library", json={})
    assert resp.status_code == 200
    assert captured["calls"][-1]["json"] == {"path": ""}


def test_browsing_the_library_keeps_the_reason_the_shelf_is_unreachable(make_client, monkeypatch):
    """An unset shelf is the operator's to fix, so the sentence has to survive."""
    _patch_bible(monkeypatch, status=503, payload={"detail": "calibre_library_path is not set."})
    resp = make_client(user="alex", is_admin=True).post("/api/bible/admin/library", json={})
    assert resp.status_code == 503
    assert "calibre_library_path" in resp.json()["detail"]


def test_browsing_the_library_is_admin_only(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"entries": []})
    resp = make_client(user="sam").post("/api/bible/admin/library", json={})
    assert resp.status_code == 403
    assert captured["calls"] == []


def test_a_library_import_is_forwarded_whole(make_client, monkeypatch):
    """The gateway never fetches the file; it names the shelf and stands back."""
    captured = _patch_bible(monkeypatch, payload={"status": "succeeded", "code": "kjv"})
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/imports",
        json={"code": "kjv", "kind": "epub", "library_path": "/Books/Text/Thomas Nelson/Bible.epub"},
    )
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["json"]["library_path"] == "/Books/Text/Thomas Nelson/Bible.epub"
    assert "source_path" not in call["json"]


def test_a_shelf_import_refusal_reaches_the_operator_as_422(make_client, monkeypatch):
    _patch_bible(
        monkeypatch,
        payload={"status": "failed", "message": "Exodus is missing from that book."},
    )
    resp = make_client(user="alex", is_admin=True).post(
        "/api/bible/admin/imports",
        json={"code": "kjv", "library_path": "/Books/Text/x.epub"},
    )
    assert resp.status_code == 422
    assert "Exodus" in resp.json()["message"]


# asking about the passage being read
def test_asking_about_a_passage_is_scoped_to_its_reader(make_client, monkeypatch):
    """The caller names the question; the username never comes from the body."""
    captured = _patch_bible(monkeypatch, payload={"answer": "It is about love.", "reference": "John 3:16"})
    resp = make_client(user="alex").post(
        "/api/bible/study/ask",
        json={"ref": "John 3:16", "question": "What does this mean?", "username": "sam"},
    )
    assert resp.status_code == 200
    assert resp.json()["answer"] == "It is about love."
    call = captured["calls"][-1]
    assert call["params"]["username"] == "alex"
    assert "username" not in call["json"]
    assert call["json"]["ref"] == "John 3:16"
    assert call["json"]["question"] == "What does this mean?"


def test_the_passage_choice_travels_with_the_question(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"answer": "ok"})
    make_client(user="alex").post(
        "/api/bible/study/ask",
        json={
            "ref": "John 3",
            "question": "Why?",
            "version": "nkjv",
            "edition": "nkjv-tmn",
            "cross_version": True,
        },
    )
    body = captured["calls"][-1]["json"]
    assert body["version"] == "nkjv"
    assert body["edition"] == "nkjv-tmn"
    assert body["cross_version"] is True


def test_a_default_ask_does_not_opt_into_other_translations(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"answer": "ok"})
    make_client(user="alex").post("/api/bible/study/ask", json={"ref": "John 3", "question": "Why?"})
    assert captured["calls"][-1]["json"]["cross_version"] is False


def test_a_model_that_cannot_answer_keeps_its_own_sentence(make_client, monkeypatch):
    _patch_bible(
        monkeypatch,
        status=503,
        payload={"detail": "Study help could not reach the language model: gateway down"},
    )
    resp = make_client(user="alex").post(
        "/api/bible/study/ask", json={"ref": "John 3", "question": "Why?"}
    )
    assert resp.status_code == 503
    assert "gateway down" in resp.json()["detail"]


def test_an_anonymous_question_is_refused_before_the_model_is_asked(anon_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"answer": "ok"})
    resp = anon_client.post("/api/bible/study/ask", json={"ref": "John 3", "question": "Why?"})
    assert resp.status_code == 401
    assert captured["calls"] == []


def test_the_ask_waits_longer_than_a_reading_route(
    make_client, monkeypatch
):
    """A cold model load takes minutes; a 10s ceiling would abort a good answer."""
    assert gateway_main._BIBLE_STUDY_TIMEOUT.total >= 300.0


# games: the caller plays and is scored as themselves
def test_a_game_attempt_is_scored_as_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").post(
        "/api/bible/games/daily/attempt",
        params={"username": "alex"},
        json={"username": "alex", "seed": "2026-10-13", "answers": ["John"], "duration_ms": 900, "correct": 10},
    )
    sent = captured["calls"][-1]
    assert sent["params"]["username"] == "sam"
    assert sent["json"] == {"seed": "2026-10-13", "answers": ["John"], "duration_ms": 900}


def test_the_leaderboard_is_read_as_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").get("/api/bible/games/leaderboard", params={"viewer": "alex"})
    assert captured["calls"][-1]["params"]["viewer"] == "sam"


def test_a_game_is_fetched_as_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").get("/api/bible/games/which_book", params={"seed": "abc"})
    sent = captured["calls"][-1]
    assert sent["params"] == {"username": "sam", "seed": "abc"}


def test_a_recall_is_graded_for_the_caller_and_sends_only_the_attempt(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").post(
        "/api/bible/memorize/4/recall", json={"typed": "Jesus wept", "username": "alex", "passed": True}
    )
    sent = captured["calls"][-1]
    assert sent["params"]["username"] == "sam"
    assert sent["json"] == {"typed": "Jesus wept"}


def test_plan_progress_is_the_callers_own(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").post("/api/bible/plans/john-21/days/3/complete", params={"username": "alex"})
    assert captured["calls"][-1]["params"]["username"] == "sam"


def test_a_streamed_study_answer_is_relayed_line_by_line(make_client, monkeypatch):
    stream = b'{"type": "start", "reference": "John 3:16"}\n{"type": "text", "text": "Love"}\n{"type": "done", "answer": "Love"}\n'
    captured = _patch_bible(monkeypatch, raw=stream)
    resp = make_client(user="sam").post(
        "/api/bible/study/ask/stream", json={"ref": "John 3:16", "question": "Why?", "username": "alex", "depth": "teen"}
    )
    events = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert [e["type"] for e in events] == ["start", "text", "done"]
    sent = captured["calls"][-1]
    assert sent["params"] == {"username": "sam"}
    assert "username" not in sent["json"] and sent["json"]["depth"] == "teen"


def test_a_refused_stream_becomes_one_error_event(make_client, monkeypatch):
    _patch_bible(monkeypatch, status=400, payload={"detail": "Ask a question about this passage."})
    resp = make_client(user="sam").post("/api/bible/study/ask/stream", json={"ref": "John 3:16", "question": ""})
    events = [json.loads(line) for line in resp.text.splitlines() if line.strip()]
    assert events == [{"type": "error", "detail": "Ask a question about this passage.", "status": 400}]


def test_a_game_review_is_read_as_the_caller(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={})
    make_client(user="sam").get("/api/bible/games/attempts/7", params={"viewer": "alex"})
    assert captured["calls"][-1]["params"] == {"viewer": "sam"}


def test_search_forwards_its_options_and_searches_as_the_caller(make_client, monkeypatch):
    """has:note searches the caller's own marks, so the name comes from the token."""
    captured = _patch_bible(monkeypatch, payload={"results": []})
    resp = make_client(user="sam").get(
        "/api/bible/search",
        params={"q": "grace in:Rom", "match": "any", "sort": "canon", "offset": 50, "username": "alex"},
    )
    assert resp.status_code == 200
    sent = captured["calls"][-1]["params"]
    assert sent["username"] == "sam"
    assert (sent["q"], sent["match"], sent["sort"], sent["offset"]) == ("grace in:Rom", "any", "canon", 50)


def test_search_ask_is_asked_as_the_caller_with_only_its_own_fields(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"answer": "x"})
    resp = make_client(user="sam").post(
        "/api/bible/search/ask",
        json={"question": "What about worry?", "scope": "nt", "username": "alex", "extra": 1},
    )
    assert resp.status_code == 200
    sent = captured["calls"][-1]
    assert sent["params"]["username"] == "sam"
    assert sent["json"] == {"question": "What about worry?", "version": None, "scope": "nt", "depth": "adult"}


# imported study books: structure, places, images, reading aloud, reformat


def test_a_study_section_is_read_aloud_through_its_own_route(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"audio_base64": "AAA=", "index": 2, "blocks": []})
    resp = make_client(user="sam").get(
        "/api/bible/imported-books/7/chapters/3/narration/chunk", params={"index": 2, "voice": "af_heart"}
    )
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/imported-books/7/chapters/3/narration/chunk")
    assert call["params"] == {"index": 2, "voice": "af_heart"}


def _allow_reader(monkeypatch):
    async def _allow(*_args, **_kwargs):
        return {"user": "sam", "is_admin": False}

    monkeypatch.setattr(gateway_main, "_require_identity_from_request", _allow)


def test_a_book_image_passes_through_as_bytes(make_client, monkeypatch):
    png = b"\x89PNG fake image bytes"
    captured = _patch_bible(monkeypatch, raw=png)
    _allow_reader(monkeypatch)
    resp = make_client(user="sam").get("/api/bible/imported-books/7/assets/epub-vine.png")
    assert resp.status_code == 200
    assert resp.content == png
    assert resp.headers["content-type"] == "image/png"
    assert captured["calls"][-1]["url"].endswith("/imported-books/7/assets/epub-vine.png")


def test_a_legacy_place_is_resolved_with_its_flag(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"ordinal": 2, "section_id": "s-lesson-2"})
    _allow_reader(monkeypatch)
    resp = make_client(user="sam").get("/api/bible/imported-books/7/resolve", params={"ordinal": 5, "legacy": "true"})
    assert resp.status_code == 200
    assert captured["calls"][-1]["params"] == {"ordinal": 5, "legacy": "true"}


def test_reformatting_a_book_is_for_admins_only(make_client, monkeypatch):
    captured = _patch_bible(monkeypatch, payload={"token": "abc"})
    member = make_client(user="sam", is_admin=False)
    assert member.post("/api/bible/admin/books/7/reformat/preview", json={}).status_code == 403
    assert captured["calls"] == []
    admin = make_client(user="parent", is_admin=True)
    resp = admin.post("/api/bible/admin/books/7/reformat/preview", json={"assist": True, "extra": "dropped"})
    assert resp.status_code == 200
    assert captured["calls"][-1]["json"] == {"assist": True}
    admin.post("/api/bible/admin/books/7/reformat/apply", json={"token": "tok12345"})
    assert captured["calls"][-1]["json"] == {"token": "tok12345"}
