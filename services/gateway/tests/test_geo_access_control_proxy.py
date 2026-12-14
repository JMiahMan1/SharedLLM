"""Gateway access control for the geo proxy block.

Before this rewrite the geo block resolved identity in three different ways,
none of them safe:

* ``GET /api/geo/trips`` and ``GET /api/geo/workouts`` forwarded **no identity
  at all**, so geo served its ``geo:trips:all`` / ``geo:workouts:all`` indexes
  -- every user's history to any authenticated caller.
* ``_user_id_from_request`` trusted an ``X-User-Id`` header **verbatim**, and
  preferred it over the Bearer token, so any caller could assert any identity.
* a caller-supplied ``?user_id=`` always beat the authenticated identity.

These tests pin the corrected behaviour. Consent itself (whose data) is
enforced in geo, which owns ``_viewer_may_see``; the gateway's job is to send a
trustworthy viewer and never invent one.
"""
import json
from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient

from services.gateway import main as gateway_main
from services.gateway.main import app

SECRET = {"X-Internal-Secret": gateway_main.INTERNAL_SECRET}

# A representative read from each shape of route in the block.
READ_ROUTES = [
    "/api/geo/trips",
    "/api/geo/workouts",
    "/api/geo/steps",
    "/api/geo/goals",
    "/api/geo/achievements",
    "/api/geo/points",
    "/api/geo/steps/goal",
    "/api/geo/trends/activity",
]


def _patch_geo(monkeypatch, status=200, payload=None, captured=None):
    """Capture whatever the gateway forwards to geo.

    ``shared_http_client`` is *also* how the gateway ships request logs, and
    that POST lands after the geo call, so a naive capture is overwritten by
    ``http://logging:8006/log``. Only geo-bound calls are recorded.
    """
    captured = captured if captured is not None else {}
    captured["calls"] = []
    geo_svc = str(gateway_main.GEO_SVC)

    class _Resp:
        def __init__(self):
            self.status = status
            self.text = json.dumps(payload or {})

        async def json(self):
            return payload if payload is not None else {}

        async def read(self):
            return json.dumps(payload or {}).encode()

    class _Client:
        async def _record(self, verb, url, **kwargs):
            if url.startswith(geo_svc):
                captured["calls"].append(
                    {
                        "verb": verb,
                        "url": url,
                        "params": kwargs.get("params"),
                        "json": kwargs.get("json"),
                        "headers": kwargs.get("headers") or {},
                    }
                )
            return _Resp()

        async def get(self, url, **kw):
            return await self._record("get", url, **kw)

        async def post(self, url, **kw):
            return await self._record("post", url, **kw)

        async def put(self, url, **kw):
            return await self._record("put", url, **kw)

        async def patch(self, url, **kw):
            return await self._record("patch", url, **kw)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    @asynccontextmanager
    async def fake():
        yield _Client()

    monkeypatch.setattr(gateway_main, "shared_http_client", fake)
    return captured


@pytest.fixture
def anon_client():
    """No credentials at all."""
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture
def make_client(monkeypatch):
    """Build a TestClient whose presented key resolves to a chosen identity.

    Patching ``_resolve_strict_identity`` is deliberate: it is the strict,
    no-fallback identity call the gateway now uses. Using ``resolve_identity``
    here would test the old, unsafe behaviour -- that one resolves *any* junk
    string to the default admin.
    """

    def _make(user="sam", is_admin=False, key="test-token"):
        async def _resolve(api_key):
            if api_key != key:
                return None
            return {"user": user, "user_id": 7, "is_admin": is_admin}

        monkeypatch.setattr(gateway_main, "_resolve_strict_identity", _resolve)
        return TestClient(app, headers={"Authorization": f"Bearer {key}"})

    return _make


# authentication
@pytest.mark.parametrize("path", READ_ROUTES)
def test_anonymous_readers_are_rejected(anon_client, monkeypatch, path):
    _patch_geo(monkeypatch)
    assert anon_client.get(path).status_code == 401, f"{path} served an anonymous caller"


def test_a_junk_key_is_rejected_and_never_becomes_the_default_admin(make_client, monkeypatch):
    """The dangerous failure is not 'no user' -- it is 'the admin'.

    ``POST /api/resolve`` falls back to the default admin for unmatched
    credentials, so a validation built on it would hand every anonymous caller
    an administrator. Strict resolution must simply refuse.
    """
    client = make_client(user="nobody", key="valid-key")
    _patch_geo(monkeypatch)
    # A key that does not match the faked identity resolves to nothing.
    assert TestClient(app, headers={"Authorization": "Bearer wrong"}).get("/api/geo/trips").status_code == 401
    assert client.get("/api/geo/trips").status_code in (200, 502)


def test_trips_forwards_the_authenticated_viewer(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"trips": []})
    make_client(user="sam").get("/api/geo/trips", params={"user_id": "alex"})
    sent = captured["calls"][-1]["params"]
    assert sent["viewer"] == "sam"
    assert sent["user_id"] == "alex", "geo lost the requested target"


def test_trips_defaults_to_the_caller_when_no_user_id(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"trips": []})
    make_client(user="sam").get("/api/geo/trips")
    assert captured["calls"][-1]["params"]["user_id"] == "sam", (
        "omitting user_id must not mean 'everyone'"
    )


def test_the_family_scope_reaches_geo_with_the_viewer(make_client, monkeypatch):
    """Wander asks for the family's trips; geo applies each person's consent."""
    captured = _patch_geo(monkeypatch, payload={"trips": []})
    make_client(user="sam").get("/api/geo/trips", params={"scope": "family"})
    sent = captured["calls"][-1]["params"]
    assert sent["scope"] == "family"
    assert sent["viewer"] == "sam"


def test_admin_status_is_forwarded_to_geo(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"trips": []})
    make_client(user="alex", is_admin=True).get("/api/geo/trips")
    assert str(captured["calls"][-1]["params"].get("is_admin", "")).lower() in {"1", "true", "yes"}


def test_non_admin_is_not_marked_admin(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"trips": []})
    make_client(user="sam", is_admin=False).get("/api/geo/trips")
    assert str(captured["calls"][-1]["params"].get("is_admin", "")).lower() not in {"1", "true", "yes"}


# the impersonation hole
def test_a_client_supplied_user_id_header_cannot_impersonate(anon_client, monkeypatch):
    """``X-User-Id`` is a gateway->geo transport header, not a client credential.

    It used to be trusted verbatim and preferred over the Bearer token, so
    anyone could simply declare themselves. Nothing in the UI ever sends it.
    """
    _patch_geo(monkeypatch, status=200, payload={"trips": []})
    r = anon_client.get("/api/geo/trips", headers={"X-User-Id": "alex"})
    assert r.status_code == 401, "a bare X-User-Id header was trusted as an identity"


def test_internal_secret_may_still_assert_an_identity(anon_client, monkeypatch):
    """Service-to-service callers legitimately set both headers."""
    captured = _patch_geo(monkeypatch, payload={"trips": []})
    r = anon_client.get("/api/geo/trips", headers={"X-User-Id": "alex", **SECRET})
    assert r.status_code == 200
    assert captured["calls"][-1]["params"]["user_id"] == "alex"


# writes
def test_steps_cannot_be_written_for_another_user(make_client, monkeypatch):
    """POST /steps took the body's user_id unchecked -- that is the orphan
    ``geo:steps_meta:me`` writer, and it let anyone inflate anyone's total."""
    captured = _patch_geo(monkeypatch, payload={"status": "ok"})
    r = make_client(user="sam").post("/api/geo/steps", json={"user_id": "alex", "steps": 99999})
    assert r.status_code in (401, 403), f"cross-user step write accepted ({r.status_code})"
    assert not captured["calls"], "a rejected write was still forwarded to geo"


def test_steps_write_for_self_is_allowed(make_client, monkeypatch):
    _patch_geo(monkeypatch, payload={"status": "ok", "user_id": "sam", "steps": 100})
    r = make_client(user="sam").post("/api/geo/steps", json={"user_id": "sam", "steps": 100})
    assert r.status_code == 200


def test_anonymous_step_writes_are_rejected(anon_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"status": "ok"})
    assert anon_client.post("/api/geo/steps", json={"user_id": "sam", "steps": 1}).status_code == 401
    assert not captured["calls"], "an unauthenticated write reached geo"


def test_goals_cannot_be_rewritten_for_another_user(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"status": "ok"})
    r = make_client(user="sam").put("/api/geo/goals", json={"user_id": "alex", "goals": {"daily_steps": 1}})
    assert r.status_code in (401, 403), f"cross-user goal write accepted ({r.status_code})"
    assert not captured["calls"]


def test_step_goal_cannot_be_rewritten_for_another_user(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"status": "ok"})
    r = make_client(user="sam").put("/api/geo/steps/goal", json={"user_id": "alex", "goal": 1})
    assert r.status_code in (401, 403), f"cross-user goal write accepted ({r.status_code})"
    assert not captured["calls"]


def test_granting_stars_requires_admin(make_client, monkeypatch):
    """The route docstring claimed Identity enforced this. Nothing did."""
    captured = _patch_geo(monkeypatch, payload={"status": "ok"})
    r = make_client(user="sam").post("/api/geo/stars", json={"user_id": "sam", "amount": 5})
    assert r.status_code == 403, f"a non-admin granted stars ({r.status_code})"
    assert not captured["calls"]


def test_an_admin_may_grant_stars(make_client, monkeypatch):
    _patch_geo(monkeypatch, payload={"status": "ok"})
    r = make_client(user="alex", is_admin=True).post("/api/geo/stars", json={"user_id": "sam", "amount": 5})
    assert r.status_code == 200


def test_reading_your_own_stars_needs_no_admin_rights(make_client, monkeypatch):
    """Star *balances* are personal; only granting them is privileged."""
    _patch_geo(monkeypatch, payload={"stars": 3})
    assert make_client(user="sam").get("/api/geo/stars").status_code == 200


# activity sharing keeps its explicit viewer contract
def test_activity_feed_requires_a_viewer(anon_client, monkeypatch):
    _patch_geo(monkeypatch, payload={"users": []})
    assert anon_client.get("/api/geo/activity/feed").status_code == 401


def test_activity_feed_forwards_the_viewer(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"users": []})
    make_client(user="sam").get("/api/geo/activity/feed")
    assert captured["calls"][-1]["params"]["viewer"] == "sam"

# the active-workout route
# Added alongside `GET /workouts/active`. An in-progress session is deliberately
# absent from the history index, so this is the only way a client can learn that
# one is running; without it, "Stop & Save" was unreachable after a reload.

def test_active_workout_requires_authentication(anon_client, monkeypatch):
    _patch_geo(monkeypatch)
    assert anon_client.get("/api/geo/workouts/active").status_code == 401


def test_active_workout_forwards_the_viewer_and_admin_flag(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"workout": {"status": "in_progress"}})
    make_client(user="sam", is_admin=True).get("/api/geo/workouts/active")
    call = captured["calls"][-1]
    assert call["url"].endswith("/workouts/active")
    assert call["params"]["viewer"] == "sam"
    assert call["params"]["is_admin"] == "true"
    # X-User-Id is the gateway's own transport header; geo needs it to know
    # whose session to read.
    assert call["headers"].get("X-User-Id") == "sam"


def test_active_workout_passes_the_real_status_through(make_client, monkeypatch):
    """The value the old client-side scan was looking for.

    Geo writes `in_progress`, never `active`, which is exactly why
    ``find(w => w.status === 'active')`` could never match.
    """
    _patch_geo(monkeypatch, payload={"workout": {"status": "in_progress"}})
    resp = make_client(user="sam").get("/api/geo/workouts/active")
    assert resp.status_code == 200
    assert resp.json()["workout"]["status"] == "in_progress"


def test_no_active_workout_is_reported_as_absent_not_an_error(make_client, monkeypatch):
    """Geo answers 404 for 'nothing running'; the client gets null."""
    _patch_geo(monkeypatch, status=404)
    resp = make_client(user="sam").get("/api/geo/workouts/active")
    assert resp.status_code == 200
    assert resp.json() == {"workout": None}


def test_active_workout_refuses_a_cross_user_request_from_a_non_admin(make_client, monkeypatch):
    """A non-admin asking about someone else's live session is refused.

    The gateway still asks geo (it owns consent); the assertion is that the
    request is scoped to the *viewer*, never an `all` bucket.
    """
    captured = _patch_geo(monkeypatch, status=404)
    make_client(user="sam").get(
        "/api/geo/workouts/active", params={"user_id": "alex"}
    )
    call = captured["calls"][-1]
    assert call["headers"].get("X-User-Id") == "alex"
    assert call["params"]["viewer"] == "sam", "consent would be decided against the wrong person"
    assert call["params"]["is_admin"] != "true"


def test_active_workout_does_not_leak_another_users_session_to_a_non_admin(make_client, monkeypatch):
    """End-to-end refusal: geo 404s, so the client is told nothing is running."""
    _patch_geo(monkeypatch, status=404)
    resp = make_client(user="sam").get(
        "/api/geo/workouts/active", params={"user_id": "alex"}
    )
    assert resp.json() == {"workout": None}


# ---------------------------------------------------------------------------
# geo's refusals must reach the client unchanged.
#
# geo answers 404 when a caller may not read another's activity -- deliberately,
# so a probe cannot tell "no such user" from "not shared with you". The gateway
# used to rewrite every non-200 into a blanket 502 "Failed to fetch X", which
# made a *permission refusal look identical to an outage*. Observed live: with
# consent withdrawn, `GET /api/geo/steps?user_id=alex` as Sam returned
# 502 instead of 404.
#
# The distinction matters to the client: 404 means "ask the owner to share",
# 502 means "retry later, something is broken". Only a genuine upstream fault
# deserves the latter.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("route", READ_ROUTES)
def test_a_consent_refusal_is_reported_as_404_not_as_an_outage(monkeypatch, make_client, route):
    _patch_geo(
        monkeypatch,
        status=404,
        payload={"detail": "activity not shared"},
        captured={},
    )
    resp = make_client().get(route)
    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"] == "activity not shared"


@pytest.mark.parametrize(
    "status,expected",
    [(400, 400), (401, 401), (403, 403), (404, 404), (422, 422)],
)
def test_refusal_status_codes_pass_through_untouched(monkeypatch, make_client, status, expected):
    _patch_geo(monkeypatch, status=status, payload={"detail": "nope"}, captured={})
    resp = make_client().get("/api/geo/steps")
    assert resp.status_code == expected


@pytest.mark.parametrize("status", [400, 422])
def test_a_rejected_request_is_not_reported_as_an_outage(monkeypatch, make_client, status):
    """geo answered correctly -- the *caller* was wrong. Reporting 502 says
    "the server is down", which sends the reader to the wrong system entirely.

    Caught live: `GET /api/geo/steps?days=365` returned 502 while geo had
    answered 422 about the 30-day bound. The range route has the same shape,
    so an unknown `range` must read the same way.
    """
    _patch_geo(monkeypatch, status=status, payload={"detail": "Input should be less than or equal to 30"}, captured={})
    resp = make_client().get("/api/geo/steps?days=365")
    assert resp.status_code == status
    assert resp.json()["detail"] == "Input should be less than or equal to 30"


def test_a_genuine_upstream_fault_is_still_a_502(monkeypatch, make_client):
    _patch_geo(monkeypatch, status=500, payload={"detail": "redis down"}, captured={})
    resp = make_client().get("/api/geo/steps")
    assert resp.status_code == 502
    assert resp.json()["detail"] == "Failed to fetch steps"


def test_a_non_json_error_body_still_reports_the_right_status(monkeypatch, make_client):
    # geo behind a proxy can emit HTML; the status must survive regardless.
    _patch_geo(monkeypatch, status=403, payload=None, captured={})
    resp = make_client().get("/api/geo/steps")
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Failed to fetch steps"


def test_a_200_with_data_is_unaffected(monkeypatch, make_client):
    _patch_geo(monkeypatch, status=200, payload={"daily_steps": {"2026-10-01": 5}}, captured={})
    resp = make_client().get("/api/geo/steps")
    assert resp.status_code == 200
    assert resp.json()["daily_steps"] == {"2026-10-01": 5}


def test_activity_trends_with_a_user_id_forwards_the_viewer(make_client, monkeypatch):
    """The Fitness page always passes user_id. The target used to be resolved
    only when it was absent, so every such request failed (UnboundLocalError)."""
    captured = _patch_geo(monkeypatch, payload={"days": []})
    resp = make_client(user="sam").get("/api/geo/trends/activity", params={"days": 7, "user_id": "alex"})
    assert resp.status_code == 200
    sent = captured["calls"][-1]["params"]
    assert sent["viewer"] == "sam" and sent["user_id"] == "alex"


def test_eta_requires_a_viewer_and_forwards_it(anon_client, make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"duration_s": 600})
    assert anon_client.get("/api/geo/eta", params={"user_id": "sam"}).status_code == 401
    resp = make_client(user="alex").get("/api/geo/eta", params={"user_id": "sam", "to": "work"})
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/people/sam/eta")
    assert call["params"]["viewer"] == "alex" and call["params"]["to"] == "work"


def test_closest_and_routes_forward_the_viewer(anon_client, make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"people": []})
    assert anon_client.get("/api/geo/closest", params={"to": "home"}).status_code == 401
    assert make_client(user="kate").get("/api/geo/closest", params={"to": "1 Main St"}).status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/closest")
    assert call["params"]["viewer"] == "kate" and call["params"]["to"] == "1 Main St"
    for path in ("/api/geo/trips/t1", "/api/geo/trips/t1/locations", "/api/geo/trips/t1/route",
                 "/api/geo/workouts/w1/route"):
        assert anon_client.get(path).status_code == 401
        assert make_client(user="kate").get(path).status_code == 200
        assert captured["calls"][-1]["params"]["viewer"] == "kate"


def test_dismissing_an_auto_workout_is_scoped_to_the_caller(make_client, anon_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"status": "dismissed", "id": "w1"})

    denied = make_client(user="sam").post(
        "/api/geo/workouts/w1/dismiss", json={"user_id": "alex"}
    )
    assert denied.status_code == 403

    assert anon_client.post("/api/geo/workouts/w1/dismiss").status_code == 401

    resp = make_client(user="sam").post("/api/geo/workouts/w1/dismiss", json={})
    assert resp.status_code == 200
    assert resp.json()["status"] == "dismissed"
    call = captured["calls"][-1]
    assert call["verb"] == "post"
    assert call["url"].endswith("/workouts/w1/dismiss")
    assert call["headers"]["X-User-Id"] == "sam"
    assert call["headers"]["X-Internal-Secret"]


def test_imported_workouts_always_belong_to_the_caller(make_client, anon_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"imported": 1, "duplicates": 0, "skipped": [], "workouts": []})

    anon = anon_client.post("/api/geo/workouts/import", json={"source": "health_connect", "workouts": []})
    assert anon.status_code == 401

    body = {
        "source": "health_connect",
        "user_id": "alex",
        "workouts": [{"external_id": "hc:exercise:a", "activity_type": "walking", "start_time": 1, "end_time": 2}],
    }
    resp = make_client(user="kate").post("/api/geo/workouts/import", json=body)
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/workouts/import")
    # The body's user_id is never consulted; the header names the caller.
    assert call["headers"]["X-User-Id"] == "kate"
    assert call["headers"]["X-Internal-Secret"]


def test_place_search_needs_a_signed_in_caller(anon_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"results": [], "available": True})
    assert anon_client.get("/api/geo/search", params={"q": "Phoenix"}).status_code == 401
    assert captured["calls"] == []


def test_place_search_sends_a_rounded_position_and_capped_limit(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"results": [], "available": True})
    client = make_client()
    resp = client.get("/api/geo/search", params={"q": "Starbucks", "lat": 33.425512, "lon": -111.940013, "limit": 50})
    assert resp.status_code == 200
    call = captured["calls"][0]
    assert call["url"].endswith("/search")
    assert call["params"] == {"q": "Starbucks", "limit": "8", "lat": "33.4255", "lon": "-111.9400"}


def test_route_needs_a_signed_in_caller(anon_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"mode": "driving", "routes": []})
    assert anon_client.get("/api/geo/route", params={"from": "1,2", "to": "3,4"}).status_code == 401
    assert captured["calls"] == []


def test_route_forwards_the_points_and_only_known_modes(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"mode": "driving", "routes": []})
    resp = make_client().get("/api/geo/route", params={"from": "33.42,-111.94", "to": "33.44,-112.07", "mode": "teleport"})
    assert resp.status_code == 200
    assert captured["calls"][0]["url"].endswith("/route")
    assert captured["calls"][0]["params"] == {"from": "33.42,-111.94", "to": "33.44,-112.07", "mode": "driving"}


# the "on the way" heading proxy (Wander shows it on a moving member's card).
# It must forward the viewer exactly like the driving proxy does, and an
# anonymous caller must be refused before anything is sent.

def test_heading_refuses_an_anonymous_caller(anon_client, monkeypatch):
    _patch_geo(monkeypatch)
    assert anon_client.get("/api/geo/people/gracie/heading").status_code == 401


def test_heading_forwards_the_viewer_to_geo(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"heading_to": None})
    make_client(user="sam").get("/api/geo/people/gracie/heading")
    call = captured["calls"][-1]
    assert call["url"].endswith("/people/gracie/heading")
    assert call["params"]["viewer"] == "sam"
    assert call["headers"]["X-Internal-Secret"]


def test_heading_forwards_the_admin_flag(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"heading_to": None})
    make_client(user="sam", is_admin=True).get("/api/geo/people/gracie/heading")
    assert captured["calls"][-1]["params"]["is_admin"] == "true"


def test_meetup_requires_a_signed_in_caller_and_forwards_the_viewer(anon_client, make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"mode": "driving", "people": [], "skipped": [], "places": []})
    assert anon_client.get("/api/geo/meetup", params={"people": "a,b"}).status_code == 401
    assert captured["calls"] == []
    resp = make_client(user="kate").get(
        "/api/geo/meetup",
        params={"people": "a,b", "mode": "walking", "candidates": "X@1,2|Y@3,4"},
    )
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/meetup")
    assert call["params"]["viewer"] == "kate"
    assert call["params"]["people"] == "a,b"
    assert call["params"]["mode"] == "walking"
    assert call["params"]["candidates"] == "X@1,2|Y@3,4"


def test_meetup_forwards_kinds_and_cuts_them_to_64_characters(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"mode": "driving", "people": [], "skipped": [], "places": []})
    resp = make_client(user="kate").get("/api/geo/meetup", params={"people": "a,b", "kinds": "food,park,fuel,shop"})
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/meetup")
    assert call["params"]["kinds"] == "food,park,fuel,shop"
    # A too-long kinds string is cut to 64 characters before it is sent.
    long_kinds = "food," * 20
    make_client(user="kate").get("/api/geo/meetup", params={"people": "a,b", "kinds": long_kinds})
    assert captured["calls"][-1]["params"]["kinds"] == long_kinds[:64]
    # Not asked -> not sent.
    make_client(user="kate").get("/api/geo/meetup", params={"people": "a,b"})
    assert "kinds" not in captured["calls"][-1]["params"]


# the nearby-places proxy (Wander's map pins): authentication at the edge,
# the params passed through, and `fuel` only when the app asks for diesel.


def test_nearby_places_needs_a_signed_in_caller(anon_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"available": True, "places": []})
    assert anon_client.get("/api/geo/places/nearby", params={"near": "33.42,-111.94"}).status_code == 401
    assert captured["calls"] == []


def test_nearby_places_forwards_the_params_and_caps_the_strings(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"available": True, "places": []})
    resp = make_client().get(
        "/api/geo/places/nearby",
        params={"near": "33.42,-111.94", "kinds": "food,park", "radius_m": 1500, "limit": 10},
    )
    assert resp.status_code == 200
    call = captured["calls"][-1]
    assert call["url"].endswith("/places/nearby")
    assert call["params"] == {
        "near": "33.42,-111.94",
        "kinds": "food,park",
        "radius_m": "1500",
        "limit": "10",
    }


def test_nearby_places_sends_fuel_only_when_diesel(make_client, monkeypatch):
    captured = _patch_geo(monkeypatch, payload={"available": True, "places": []})
    make_client().get("/api/geo/places/nearby", params={"near": "33.42,-111.94", "fuel": "gasoline"})
    assert "fuel" not in captured["calls"][-1]["params"]
    captured["calls"].clear()
    make_client().get("/api/geo/places/nearby", params={"near": "33.42,-111.94", "fuel": "diesel"})
    assert captured["calls"][-1]["params"]["fuel"] == "diesel"
