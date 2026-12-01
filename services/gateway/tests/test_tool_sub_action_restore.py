"""Tests for restoring promoted tool sub-actions before dispatch.

The gateway promotes a model-emitted verb (e.g. "read") into sub_action/device_action
and routes on the tool class name. Before HTTP dispatch, the real verb must be
restored into payload["action"] so downstream Pydantic schemas validate.
"""

from __future__ import annotations

import pytest

from services.execution.schemas import (
    BibleRequest,
    CalendarRequest,
    CalibreRequest,
    ClimateRequest,
    GitOperationRequest,
    HAServiceRequest,
    LightControlRequest,
    NoteRequest,
)
from services.gateway.tool_registry import restore_tool_sub_action


def _uc():
    return {"user": "test"}


def test_restore_bible_request_promoted_shape():
    payload = {
        "@type": "BibleRequest",
        "action": "BibleRequest",
        "sub_action": "read",
        "device_action": "read",
        "ref": "Isaiah 9:2-3",
        "version": "nkjv",
        "user_context": _uc(),
    }
    restore_tool_sub_action(payload)
    assert payload["action"] == "read"
    assert "sub_action" not in payload
    assert "device_action" not in payload
    BibleRequest(**payload)


def test_restore_bible_request_batch_shape_no_action():
    payload = {
        "ref": "Isaiah 9:2-3",
        "version": "nkjv",
        "user_context": _uc(),
    }
    call = {"sub_action": "search", "q": "light"}
    payload["q"] = "light"
    restore_tool_sub_action(payload, call)
    assert payload["action"] == "search"
    assert "sub_action" not in payload
    assert "device_action" not in payload
    BibleRequest(**payload)


@pytest.mark.parametrize(
    ("schema", "payload", "call", "expected_action"),
    [
        (
            CalibreRequest,
            {"action": "CalibreRequest", "sub_action": "search", "query": "dune", "user_context": _uc()},
            None,
            "search",
        ),
        (
            CalendarRequest,
            {"action": "CalendarRequest", "sub_action": "list", "user_context": _uc()},
            None,
            "list",
        ),
        (
            NoteRequest,
            {"action": "NoteRequest", "sub_action": "read", "title": "Ideas", "user_context": _uc()},
            None,
            "read",
        ),
        (
            LightControlRequest,
            {
                "action": "LightControlRequest",
                "sub_action": "turn_on",
                "entity_id": "light.kitchen",
                "user_context": _uc(),
            },
            None,
            "turn_on",
        ),
        (
            ClimateRequest,
            {
                "action": "ClimateRequest",
                "sub_action": "set_temperature",
                "entity_id": "climate.office",
                "temperature": 72,
                "user_context": _uc(),
            },
            None,
            "set_temperature",
        ),
        (
            HAServiceRequest,
            {
                "action": "HAServiceRequest",
                "sub_action": "turn_on",
                "domain": "light",
                "service": "turn_on",
                "entity_id": "light.kitchen",
                "user_context": _uc(),
            },
            None,
            "turn_on",
        ),
        (
            GitOperationRequest,
            {
                "action": "GitOperationRequest",
                "sub_action": "diff",
                "workspace_id": "ws1",
                "user_context": _uc(),
            },
            None,
            "diff",
        ),
    ],
)
def test_restore_other_multi_action_tools(schema, payload, call, expected_action):
    restore_tool_sub_action(payload, call)
    assert payload["action"] == expected_action
    assert "sub_action" not in payload
    assert "device_action" not in payload
    schema(**payload)


def test_restore_preserves_existing_real_verb():
    payload = {"action": "votd", "sub_action": "read", "user_context": _uc()}
    restore_tool_sub_action(payload)
    assert payload["action"] == "votd"
    assert "sub_action" not in payload
    assert "device_action" not in payload


async def test_execute_read_only_group_restores_bible_request_action(monkeypatch):

    from services.gateway import agent_loop

    captured = {}

    class FakeResp:
        status = 200

        async def json(self, content_type=None):
            return {"status": "SUCCESS", "message": "ok"}

        async def text(self):
            return '{"status":"SUCCESS","message":"ok"}'

    class FakeClient:
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["json"] = kwargs.get("json")
            captured["headers"] = kwargs.get("headers")
            return FakeResp()

    class FakeCtx:
        async def __aenter__(self):
            return FakeClient()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    monkeypatch.setattr(agent_loop, "shared_http_client", lambda: FakeCtx())

    call = {
        "@type": "BibleRequest",
        "action": "BibleRequest",
        "sub_action": "read",
        "device_action": "read",
        "ref": "Isaiah 9:2-3",
        "version": "NKJV",
    }
    result = await agent_loop._execute_read_only_group(
        [call],
        user_context={"user": "test"},
        workspace_id=None,
    )

    assert captured["url"].endswith("/execute/bible")
    body = captured["json"]
    assert body["action"] == "read"
    assert "sub_action" not in body
    assert "device_action" not in body
    assert body["ref"] == "Isaiah 9:2-3"
    assert isinstance(result, dict)


def test_normalize_then_restore_bible_request_shapes():
    from services.gateway.agent_loop import _normalize_tool

    shapes = [
        {"@type": "BibleRequest", "action": "read", "ref": "Isaiah 9:2-3", "version": "NKJV"},
        {"tool": "BibleRequest", "action": "read", "ref": "Isaiah 9:2-3", "version": "NKJV"},
        {"action": "BibleRequest", "payload": {"action": "read", "ref": "Isaiah 9:2-3", "version": "NKJV"}},
    ]
    for shape in shapes:
        norm = _normalize_tool(shape)
        payload = dict(norm)
        payload.setdefault("user_context", _uc())
        restore_tool_sub_action(payload, norm, tool_names={"biblerequest"})
        assert payload["action"] == "read"
        assert "sub_action" not in payload
        assert "device_action" not in payload
        BibleRequest(**payload)


async def test_single_turn_orchestrator_restores_bible_request_action(monkeypatch):

    from services.gateway import orchestrator
    from services.gateway.main import ResolvedCredentials

    captured = {}

    class FakeResp:
        status = 200

        async def json(self, content_type=None):
            return {"status": "SUCCESS", "message": "ok", "detail": {"text": "In the beginning"}}

        async def text(self):
            return '{"status":"SUCCESS"}'

    class FakeClient:
        async def post(self, url, **kwargs):
            captured["url"] = url
            captured["json"] = kwargs.get("json")
            return FakeResp()

    class FakeCtx:
        async def __aenter__(self):
            return FakeClient()

        async def __aexit__(self, exc_type, exc, tb):
            return False

    async def fake_settings():
        return dict(orchestrator._DEFAULTS)

    monkeypatch.setattr(orchestrator, "get_all_settings", fake_settings)
    monkeypatch.setattr("services.gateway.main.shared_http_client", lambda: FakeCtx())

    creds = ResolvedCredentials(user="test")
    tool_data = {
        "action": "BibleRequest",
        "sub_action": "read",
        "device_action": "read",
        "payload": {
            "ref": "Isaiah 9:2-3",
            "version": "NKJV",
        },
    }
    await orchestrator._run_single_tool(
        "BibleRequest",
        tool_data,
        "read Isaiah 9:2-3",
        creds,
    )

    assert captured["url"].endswith("/execute/bible")
    body = captured["json"]
    assert body["action"] == "read"
    assert "sub_action" not in body
    assert "device_action" not in body
    assert body["ref"] == "Isaiah 9:2-3"
