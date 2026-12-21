"""Wake word calibration routes for Hassmic Echos: admins only, proxied to HomeHub with the internal secret.

The hub is faked at ``automation_routes._hub`` (it records the method, path and body of every call); identity
is faked as in the automation tests. Entry ids and calibration values are made up.
"""
import pytest
from conftest_media import DEFAULT_IDENTITY
from fastapi import HTTPException
from fastapi.testclient import TestClient

from services.gateway import automation_routes
from services.gateway import main as gateway_main

ENTRY = "entry-echo-kitchen"
BASE = f"/api/homehub/wake-calibration/{ENTRY}"
CALIBRATION = {"calibration": {"name": "echo-kitchen", "sensitivity": {"level": "more", "managed": True}}}
SESSION = {"session": {"status": "running", "seconds": 30, "count": 0}}
STOPPED = {"session": {"status": "stopped", "seconds": 30, "count": 0}}
APPLIED = {"applied": {"sensitivity": "more", "models": None, "added": []},
           "readback": CALIBRATION["calibration"]}


@pytest.fixture
def hub(monkeypatch):
    """The fake hub: ``seen`` records (method, path, via, params, json); ``answers`` overrides by path."""
    seen = []
    answers = {}
    defaults = {
        f"/hub/echoes/{ENTRY}/wake_calibration": CALIBRATION,
        f"/hub/echoes/{ENTRY}/wake_calibration/test": SESSION,
        f"/hub/echoes/{ENTRY}/wake_calibration/apply": APPLIED,
    }

    async def call(method, path, *, creds=None, params=None, json=None, timeout=None, request=None):
        via = "secret" if creds is None else f"{creds.get('ha_url')}|{creds.get('ha_token')}"
        seen.append((method, path, via, params, json))
        if path in answers:
            return answers[path]
        return 200, defaults.get(path, {"result": "ok"})

    monkeypatch.setattr(automation_routes, "_hub", call)
    return seen, answers


@pytest.fixture
def member(monkeypatch):
    """The caller is a family member: the admin check refuses them."""
    async def resolve(body):
        return {**DEFAULT_IDENTITY, "is_admin": False}

    async def not_admin(request):
        raise HTTPException(status_code=403, detail="Admin only")

    monkeypatch.setattr(gateway_main, "resolve_identity", resolve)
    monkeypatch.setattr(gateway_main, "_require_admin", not_admin)


ROUTES = [
    ("get", BASE, None),
    ("post", f"{BASE}/test", {"seconds": 30}),
    ("get", f"{BASE}/test", None),
    ("post", f"{BASE}/test/stop", None),
    ("post", f"{BASE}/apply", {"sensitivity": "More sensitive"}),
]


@pytest.mark.parametrize("verb,path,body", ROUTES)
def test_anonymous_callers_get_nothing(hub, verb, path, body):
    seen, _ = hub
    anon = TestClient(gateway_main.app)
    assert (anon.get(path) if verb == "get" else anon.post(path, json=body)).status_code == 401
    assert seen == []


@pytest.mark.parametrize("verb,path,body", ROUTES)
def test_members_get_nothing(client, hub, member, verb, path, body):
    seen, _ = hub
    assert (client.get(path) if verb == "get" else client.post(path, json=body)).status_code == 403
    assert seen == []


def test_admin_reads_the_calibration(client, hub):
    seen, _ = hub
    resp = client.get(BASE)
    assert resp.status_code == 200
    assert resp.json() == {"status": "SUCCESS", **CALIBRATION}
    assert seen == [("GET", f"/hub/echoes/{ENTRY}/wake_calibration", "secret", None, None)]


def test_admin_runs_a_bounded_test_and_stops_it(client, hub):
    seen, _ = hub
    resp = client.post(f"{BASE}/test", json={"seconds": 30})
    assert resp.status_code == 200 and resp.json()["session"]["status"] == "running"
    assert seen[-1] == ("POST", f"/hub/echoes/{ENTRY}/wake_calibration/test", "secret", None, {"seconds": 30})
    resp = client.get(f"{BASE}/test")
    assert resp.status_code == 200 and resp.json()["session"] == SESSION["session"]
    resp = client.post(f"{BASE}/test/stop")
    assert resp.status_code == 200
    assert seen[-1][1] == f"/hub/echoes/{ENTRY}/wake_calibration/test/stop"


def test_admin_applies_a_choice_and_gets_the_readback(client, hub):
    seen, _ = hub
    resp = client.post(f"{BASE}/apply", json={"sensitivity": "More sensitive", "models": ["hey_jarvis"]})
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "SUCCESS" and body["applied"] == APPLIED["applied"]
    assert body["readback"] == CALIBRATION["calibration"]
    assert seen[-1] == ("POST", f"/hub/echoes/{ENTRY}/wake_calibration/apply", "secret", None,
                        {"sensitivity": "More sensitive", "models": ["hey_jarvis"]})


@pytest.mark.parametrize("body", [{"models": "hey_jarvis"}, {"sensitivity": 5}, {}])
def test_a_bad_apply_body_is_refused_before_the_hub_is_asked(client, hub, body):
    seen, _ = hub
    assert client.post(f"{BASE}/apply", json=body).status_code == 400
    assert seen == []


def test_a_non_object_body_is_refused(client, hub):
    seen, _ = hub
    assert client.post(f"{BASE}/test", json=[1, 2]).status_code == 400
    assert client.post(f"{BASE}/apply", json=[1, 2]).status_code == 400
    assert seen == []


def test_hubs_refusals_pass_through_with_their_words(client, hub):
    _seen, answers = hub
    # HomeHub answers refusals as {"message": ...} (api.py's HTTPException handler).
    answers[f"/hub/echoes/{ENTRY}/wake_calibration"] = (404, {"message": "No config entry entry-echo-kitchen"})
    answers[f"/hub/echoes/{ENTRY}/wake_calibration/test"] = (409, {"message": "a calibration test is already running"})
    answers[f"/hub/echoes/{ENTRY}/wake_calibration/apply"] = (400, {"message": "'Loudest' is not a wake word sensitivity"})
    assert client.get(BASE).status_code == 404
    assert "No config entry" in client.get(BASE).json()["message"]
    assert client.post(f"{BASE}/test", json={}).status_code == 409
    assert "already running" in client.post(f"{BASE}/test", json={}).json()["message"]
    assert client.post(f"{BASE}/apply", json={"sensitivity": "Loudest"}).status_code == 400
    assert "not a wake word sensitivity" in client.post(f"{BASE}/apply", json={"sensitivity": "Loudest"}).json()["message"]


def test_an_unreachable_or_unwilling_hub_is_a_bad_gateway(client, hub, monkeypatch):
    _seen, answers = hub
    answers[f"/hub/echoes/{ENTRY}/wake_calibration"] = (503, {"message": "HomeHub is not logged in to this Echo"})
    resp = client.get(BASE)
    assert resp.status_code == 502 and "not logged in" in resp.json()["message"]

    async def refused(method, path, **kwargs):
        raise OSError("connection reset")

    monkeypatch.setattr(automation_routes, "_hub", refused)
    resp = client.get(BASE)
    assert resp.status_code == 502 and resp.json()["message"] == "HomeHub unreachable: OSError"
