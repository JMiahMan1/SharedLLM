"""Unit tests for code-enforced Jarvis capability boundaries and context awareness."""
from __future__ import annotations

import pytest

from services.gateway.capability_policy import (
    build_capability_context,
    check_tool_permission,
    infer_surface,
)


def test_non_admin_blocked_from_admin_tools_but_allowed_own_actions_and_health():
    # Admin-only tools hard-refused for non-admins.
    for blocked in (
        "ControlPlaneRequest",
        "LogbookRequest",
        "DelegateRavenRequest",
        "RavenMissionRequest",
        "DelegateCuratorRequest",
        "WorkspaceFileWriteRequest",
        "AnnouncementRequest",
    ):
        refusal = check_tool_permission(blocked, is_admin=False, surface="family_group_chat", speaker="zachary")
        assert refusal is not None, f"expected {blocked} to be refused for non-admin"
        assert "Admin-only action refused" in refusal

    # Allowed personal actions & read-only Guardian/health lookups for non-admins.
    for allowed in (
        "GuardianStatusRequest",
        "JarvisHealthRequest",
        "NoteRequest",
        "ChoreRequest",
        "CalendarRequest",
        "TodoListRequest",
        "TimerRequest",
        "WebSearchRequest",
        "BibleRequest",
        "LightControlRequest",
    ):
        assert check_tool_permission(allowed, is_admin=False, surface="family_group_chat", speaker="zachary") is None


def test_admin_allowed_logs_tasks_and_control_plane_from_chat():
    for tool in (
        "ControlPlaneRequest",
        "LogbookRequest",
        "DelegateRavenRequest",
        "RavenMissionRequest",
        "GuardianStatusRequest",
        "JarvisHealthRequest",
        "NoteRequest",
    ):
        assert check_tool_permission(tool, is_admin=True, surface="family_group_chat", speaker="jeremiah") is None


def test_capability_context_reflects_user_role_and_surface():
    kid_ctx = build_capability_context(
        speaker="zachary",
        is_admin=False,
        family_role="teen",
        surface="family_group_chat",
    )
    assert "zachary" in kid_ctx
    assert "admin=false" in kid_ctx
    assert "family_group_chat" in kid_ctx
    assert "JarvisHealthRequest" in kid_ctx
    assert "checking off chores" in kid_ctx
    assert "Strictly NOT allowed" in kid_ctx

    admin_ctx = build_capability_context(
        speaker="jeremiah",
        is_admin=True,
        family_role="father",
        surface="family_group_chat",
    )
    assert "jeremiah" in admin_ctx
    assert "admin=true" in admin_ctx
    assert "ControlPlaneRequest" in admin_ctx
    assert "live container logs" in admin_ctx


def test_infer_surface_detects_talk_voice_workspace_and_devices():
    assert infer_surface({"_talk_source": "nextcloud"}) == "family_group_chat"
    assert infer_surface({}, is_voice=True) == "voice_satellite"
    assert infer_surface({}, workspace_id="SharedLLM") == "workspace"
    assert infer_surface({"device_hint": "touch-phone"}) == "mobile"
    assert infer_surface({"device_hint": "no-touch"}) == "desktop"
    assert infer_surface({"surface": "kiosk"}) == "kiosk"


def test_infer_surface_reads_client_and_source_fields():
    # The gateway forwards "client"/"source" from the chat body; a kiosk
    # display and a voice satellite identify themselves that way.
    assert infer_surface({"client": "kiosk"}) == "kiosk"
    assert infer_surface({"source": "kiosk"}) == "kiosk"
    assert infer_surface({"client": "kiosk", "device_hint": "touch-phone"}) == "kiosk"
    assert infer_surface({"client": "voice"}) == "voice_satellite"
    assert infer_surface({"source": "voice"}) == "voice_satellite"
    # An explicit surface still wins over the client/source fields.
    assert infer_surface({"surface": "mobile", "client": "kiosk"}) == "mobile"


def test_infer_surface_covers_every_supported_surface():
    assert infer_surface({"_talk_token": "abc"}) == "family_group_chat"
    assert infer_surface({"client": "kiosk"}) == "kiosk"
    assert infer_surface({"client": "voice"}) == "voice_satellite"
    assert infer_surface({"device_hint": "touch-phone"}) == "mobile"
    assert infer_surface({"device_hint": "tablet"}) == "tablet"
    assert infer_surface({"device_hint": "desktop"}) == "desktop"
    assert infer_surface({}, workspace_id="ws-1") == "workspace"
    # No identifying field at all falls back to plain chat.
    assert infer_surface({}) == "chat"


def test_wrap_streaming_sanitizer_flushes_str_and_dict_chunks():
    import asyncio

    from services.gateway.orchestrator import _wrap_streaming_sanitizer

    em = "\u2014"
    en = "\u2013"

    async def _run():
        # String-chunk stream with a held trailing en dash
        str_out: list[str] = []

        async def str_cb(chunk):
            str_out.append(chunk)

        wrapped, flush = _wrap_streaming_sanitizer(str_cb)
        await wrapped("Schedule is 22:30")
        await wrapped(en)
        await wrapped("06:30")
        await wrapped('{"type": "thinking", "text": "raw"}')
        await wrapped(" done" + em)
        await flush()
        joined = "".join(x for x in str_out if not x.startswith('{"type":'))
        assert em not in joined and en not in joined
        assert "22:30-06:30" in joined
        assert joined.endswith(" done,") or joined.endswith(" done-") or "done" in joined
        assert '{"type": "thinking", "text": "raw"}' in str_out

        # Dict-chunk stream with a held numeric tail
        dict_out: list[dict] = []

        async def dict_cb(chunk):
            dict_out.append(chunk)

        wrapped2, flush2 = _wrap_streaming_sanitizer(dict_cb)
        await wrapped2({"type": "content", "text": "Range 5" + en})
        await wrapped2({"type": "content", "text": "10"})
        await flush2()
        assert all(isinstance(c, dict) and c.get("type") == "content" for c in dict_out)
        assert "".join(c["text"] for c in dict_out) == "Range 5-10"

    asyncio.run(_run())


def test_the_household_is_told_what_it_may_not_do_and_others_only_when_their_role_limits_them():
    context = build_capability_context(speaker="household", is_admin=False, surface="voice_satellite")
    assert "Delete or rewrite lists" in context and "someone I recognise" in context
    assert "Set, pause and stop timers" not in context
    for permissions in (None, [], ["devices.use_all"]):
        assert "Not among the tasks" not in build_capability_context(speaker="sam", is_admin=False, permissions=permissions)
    limited = build_capability_context(speaker="sam", is_admin=False, permissions=["tasks.look_up"])
    assert "Set, pause and stop timers" in limited and "Admin > Roles" in limited


async def test_tools_outside_execution_ask_the_role_too(monkeypatch):
    from services.gateway import orchestrator
    from services.gateway.schemas import ResolvedCredentials

    async def no_settings():
        raise AssertionError("the tool was about to run")

    monkeypatch.setattr(orchestrator, "get_all_settings", no_settings)
    for tool in ("StudioGameRequest", "WorkspaceBootstrapRequest", "DelegateSubagentRequest"):
        answer = await orchestrator._run_single_tool(tool, {}, "", ResolvedCredentials(user="household"), workspace_id="w")
        assert "without knowing who is asking" in answer, tool
        limited = ResolvedCredentials(user="sam", permissions=["tasks.look_up"])
        assert "Your role does not include that" in await orchestrator._run_single_tool(tool, {}, "", limited, workspace_id="w")
        for person in (ResolvedCredentials(user="sam", permissions=["devices.use_all"]), ResolvedCredentials(user="sam")):
            with pytest.raises(AssertionError, match="about to run"):
                await orchestrator._run_single_tool(tool, {}, "", person, workspace_id="w")
