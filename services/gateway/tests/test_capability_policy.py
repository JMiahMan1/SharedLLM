"""Unit tests for code-enforced Jarvis capability boundaries and context awareness."""
from __future__ import annotations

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
