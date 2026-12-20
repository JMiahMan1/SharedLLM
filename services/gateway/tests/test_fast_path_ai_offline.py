"""Fast-path commands still work while the local AI is down.

"hey Jarvis should still work for fast path even if ai is down": with the
breaker open on the local AI (the same state ``/api/status/local-ai`` reports
as offline), a deterministic command -- timer, alarm, announcement, a light,
the volume -- must execute and answer, while only a general question that
needs the model gets the plain offline reply. Device names, rooms and people
here are made up.
"""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from services.gateway import cache as gateway_cache
from services.gateway import local_ai
from services.gateway import main as gateway_main
from services.gateway.intent_engine import IntentEngine

FAKE_BOX = "http://gpu-box.test:11434"
SECRET = "test-internal-secret"

DEN_LAMP = {"entity_id": "light.den_lamp", "state": "off", "attributes": {"friendly_name": "Den Lamp"}}
DEN_TV = {"entity_id": "media_player.den_tv", "state": "playing", "attributes": {"friendly_name": "Den TV"}}


@pytest.fixture(autouse=True)
def _clean_shared_settings_cache():
    """Do not leak the partial fake settings response into the next test file."""
    gateway_cache.invalidate_settings()
    yield
    gateway_cache.invalidate_settings()


@pytest.fixture
def box_down():
    """The local AI's breaker open, exactly as an outage leaves it."""
    local_ai.LLM.set_url(FAKE_BOX)
    local_ai.LLM.mark_down("ClientConnectorError: Cannot connect to host gpu-box.test:11434")
    yield local_ai.LLM
    local_ai.take_waiting()


def _resp(status, body):
    m = MagicMock()
    m.status = status
    m.json = AsyncMock(return_value=body)
    m.text = MagicMock(return_value=json.dumps(body))
    m.release = AsyncMock()
    m.raise_for_status = MagicMock()
    return m


class _Ctx:
    def __init__(self, value):
        self._value = value

    def __await__(self):
        async def value():
            return self._value

        return value().__await__()

    async def __aenter__(self):
        return self._value

    async def __aexit__(self, *exc):
        return False


class _Either(_Ctx):
    def __await__(self):
        async def value():
            return self._value

        return value().__await__()


def _ask(
    monkeypatch,
    query,
    *,
    intent="general",
    confidence=0.1,
    entities=None,
    path="/api/chat",
    reply="Done.",
    user="sam",
    body_extra=None,
    messages=None,
):
    """Send ``query`` the way a client would while the AI is down.

    Returns (status_code, response JSON, [(execution path, payload)]). Anything
    that is not an execution call fails the test: the fast paths must not reach
    for the model, and the offline gate must answer first for everything else.
    """
    executed: list = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, url, json=None, **kw):
            if "/execute/" not in url:
                return _Either(_resp(200, {}))  # the gateway's own logging, nothing to assert on
            executed.append((url.split("/execute", 1)[1], json))
            return _Either(_resp(200, {"status": "SUCCESS", "message": reply}))

        get = post

    def http_post(url, **kw):
        if url.endswith("/hub/conversation/triggers"):
            return _Ctx(_resp(200, {"matched": False}))
        pytest.fail(f"the model (or anything else) must not be asked while the AI is down: {url}")

    settings = {"llm_local_url": FAKE_BOX, "active_llm_provider": "ollama"}
    settings_list = [{"key": k, "value": v} for k, v in settings.items()]
    sess = MagicMock()
    sess.post = MagicMock(side_effect=http_post)
    sess.get = MagicMock(side_effect=lambda url, **kw: _Ctx(_resp(200, settings_list if "/api/settings" in url else {})))

    eng = IntentEngine()  # not loaded: the keyword rules classify, as with no embedding model
    eng.update_entity_cache([DEN_LAMP, DEN_TV])
    monkeypatch.setattr(eng, "classify", lambda q: (intent, confidence))
    monkeypatch.setattr(gateway_main, "engine", eng)
    monkeypatch.setattr(gateway_main, "INTERNAL_SECRET", SECRET)
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)
    monkeypatch.setattr(gateway_main, "shared_http_client", lambda: _Client())
    monkeypatch.setattr(gateway_main, "fetch_ha_entities", AsyncMock(return_value=entities or [DEN_LAMP, DEN_TV]))

    async def global_setting(key, default=""):
        return settings.get(key, default) or default

    monkeypatch.setattr(gateway_main, "fetch_global_setting", global_setting)
    monkeypatch.setattr(gateway_main, "get_last_used_device", lambda u: None)
    monkeypatch.setattr(gateway_main, "set_last_used_device", lambda *a, **k: None)
    monkeypatch.setattr(gateway_main, "update_history", AsyncMock())
    monkeypatch.setattr(gateway_main, "select_system_instruction_for_query", lambda q, m: "# System")
    monkeypatch.setattr(gateway_main, "_recognised_speaker", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "_voice_for_reply", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "_voice_teaching_reply", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "_fast_drop_in_answer", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "_fast_echo_bluetooth_answer", AsyncMock(return_value=None))
    from services.gateway import sentence_triggers

    monkeypatch.setattr(sentence_triggers, "ask_hub", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "resolve_identity", AsyncMock(return_value={"user": user, "is_admin": True}))

    body = {"query": query, "model": "any-model", "stream": False}
    if messages is not None:
        body["messages"] = messages
    if body_extra:
        body.update(body_extra)
    headers = {"Authorization": "Bearer made-up-key", "X-Internal-Secret": SECRET}
    r = TestClient(gateway_main.app).post(path, json=body, headers=headers)
    try:
        data = r.json()
    except Exception:
        data = {"raw": r.text}
    return r.status_code, data, executed


# ------------------------------------------------------- the commands themselves


def test_a_timer_still_works_while_the_ai_is_down(box_down, monkeypatch):
    status, data, executed = _ask(monkeypatch, "Set a timer for 10 minutes")
    assert status == 200, data
    assert data["message"]["content"] == "Done."
    [(path, payload)] = executed
    assert path == "/timer"
    assert payload["action"] == "add" and payload["type"] == "timer"
    assert payload["duration_str"] == "10 minutes"
    assert payload["user_context"]["user"] == "sam"  # the acting person's own identity


def test_an_alarm_still_works_while_the_ai_is_down(box_down, monkeypatch):
    _, _, executed = _ask(monkeypatch, "Set an alarm for 7 am")
    [(path, payload)] = executed
    assert path == "/timer"
    assert payload["action"] == "add" and payload["type"] == "alarm"
    assert payload["time_str"] == "7 am"


def test_a_reminder_still_works_while_the_ai_is_down(box_down, monkeypatch):
    _, _, executed = _ask(monkeypatch, "Remind me to stretch in 20 minutes")
    [(path, payload)] = executed
    assert path == "/timer"
    assert payload["action"] == "add" and payload["type"] == "reminder"
    assert payload["duration_str"] == "20 minutes"
    assert payload["title"] == "stretch"


def test_an_announcement_still_goes_out_while_the_ai_is_down(box_down, monkeypatch):
    status, data, executed = _ask(monkeypatch, "Announce that dinner is ready")
    assert status == 200, data
    [(path, payload)] = executed
    assert path == "/announce"
    assert payload["message"] == "dinner is ready"
    assert payload["user_context"]["user"] == "sam"


def test_a_whole_house_announcement_keeps_its_wording(box_down, monkeypatch):
    _, _, executed = _ask(monkeypatch, "Tell everyone the garage is closing")
    [(path, payload)] = executed
    assert path == "/announce"
    assert payload["message"] == "the garage is closing"
    assert payload["everywhere"] is True  # execution decides who may address the whole house


def test_a_light_still_switches_while_the_ai_is_down(box_down, monkeypatch):
    status, _, executed = _ask(monkeypatch, "Turn on the den lamp", intent="turn_on", confidence=0.99, entities=[DEN_LAMP])
    assert status == 200
    [(path, payload)] = executed
    assert path == "/light"
    assert payload["action"] == "turn_on" and payload["entity_id"] == "light.den_lamp"


def test_the_volume_still_answers_while_the_ai_is_down(box_down, monkeypatch):
    _, _, executed = _ask(monkeypatch, "Turn the volume up")
    [(path, _payload)] = executed
    assert path == "/media/transport"


def test_a_timer_works_for_an_openai_shaped_client_too(box_down, monkeypatch):
    status, data, executed = _ask(
        monkeypatch, "", path="/v1/chat/completions", intent="general", messages=[{"role": "user", "content": "Set a timer for 3 minutes"}]
    )
    assert status == 200, data
    assert data["choices"][0]["message"]["content"] == "Done."
    [(path, payload)] = executed
    assert path == "/timer" and payload["duration_str"] == "3 minutes"


# ------------------------------------------------ what the offline gate still does


def test_a_general_question_still_gets_the_plain_offline_reply(box_down, monkeypatch):
    status, data, executed = _ask(monkeypatch, "explain the parable of the sower")
    assert status == 503
    assert data["status"] == "ERROR"
    assert data["error_code"] == "local_ai_offline"
    assert data["message"]["content"] == local_ai.CHAT_OFFLINE
    assert executed == []  # nothing queued, nothing claimed


def test_a_question_about_timers_is_not_a_timer_command(box_down, monkeypatch):
    """The fast path must not swallow a sentence asking ABOUT timers."""
    status, data, executed = _ask(monkeypatch, "how do I set a timer on my phone?")
    assert status == 503
    assert data["error_code"] == "local_ai_offline"
    assert executed == []


def test_the_status_endpoint_still_reports_the_outage(box_down, monkeypatch):
    monkeypatch.setattr(gateway_main, "_require_identity_from_request", AsyncMock(return_value={"user": "sam", "is_admin": False}))
    r = TestClient(gateway_main.app).get("/api/status/local-ai", headers={"Authorization": "Bearer made-up-key"})
    assert r.status_code == 200
    data = r.json()
    assert data["local_ai"]["offline"] is True
    assert data["local_ai"]["still_working"]  # the banner says what still works
