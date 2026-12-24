"""Code-enforced capability boundaries and dynamic context awareness for Jarvis.

Every Jarvis turn (Family Talk group chat, web/mobile/tablet/desktop chat,
voice satellite, kiosk, or workspace) runs through this policy so:
  1. Admins can run tasks, inspect container logs/status, restart services,
     read any member's Guardian status (read-only), and explain issues
     conversationally straight from chat.
  2. Non-admin members are restricted in code to read-only lookups on their
     own account plus everyday personal actions (creating notes, checking off
     chores, adding calendar entries, to-dos, timers, household media/lights),
     while STILL being able to hear about Jarvis service outages that pertain
     to their question.
  3. Jarvis always receives a compact, accurate capability block describing
     who is asking, which device/surface they are on, and what Jarvis truly
     can and cannot do in that context.
"""
from __future__ import annotations

import re
from typing import Any

from services.common import task_permissions

#: Tools strictly restricted to admin users on every surface (enforced in code).
ADMIN_ONLY_ACTIONS: frozenset[str] = frozenset({
    "controlplanerequest",
    "logbookrequest",
    "homeeventsqueryrequest",
    "delegatecuratorrequest",
    "storageindexrequest",
    "documentbroadcastrequest",
    "announcementrequest",
    "nightmoderequest",
    "securityrequest",
    "llmruntimestatusquery",
})

#: Engineering/workspace tools allowed for admins anywhere, or for a member only
#: inside their own active Workspace IDE (blocked for non-admins in Family chat/kiosk/general chat).
WORKSPACE_SCOPED_ACTIONS: frozenset[str] = frozenset({
    "ravenmissionrequest",
    "delegateravenrequest",
    "delegateworkspacerequest",
    "workspacecreaterequest",
    "workspacefilereadrequest",
    "workspacefilewriterequest",
    "workspacefilepatchrequest",
    "workspacesearchrequest",
    "workspacelistrequest",
    "workspacelintrequest",
    "workspaceportexposerequest",
    "gitoperationrequest",
})

_SURFACE_NOTES: dict[str, str] = {
    "family_group_chat": (
        "Shared Family Group Chat: multiple household members can read replies. "
        "Keep answers conversational, concise, and avoid sharing private account details in the group."
    ),
    "voice_satellite": (
        "Voice Satellite: reply will be spoken aloud. Keep it short, plain spoken sentences without markdown or code."
    ),
    "kiosk": (
        "Household Kiosk Display: shared wall/countertop screen. Keep answers concise and family-appropriate."
    ),
    "mobile": "Mobile App: phone screen; keep responses scannable and direct.",
    "tablet": "Tablet App: medium touch screen.",
    "desktop": "Desktop Web App: full screen; detailed explanations and structured output are fine.",
    "workspace": "Workspace IDE: engineering/document workspace with file and tool context.",
    "chat": "Jarvis Chat: direct conversation with the signed-in user.",
}


def normalize_action(action: str) -> str:
    return re.sub(r"[\s_]+", "", str(action or "")).lower()


def infer_surface(
    job_payload: dict[str, Any] | None = None,
    creds: Any = None,
    *,
    is_voice: bool = False,
    workspace_id: str | None = None,
    harness: str = "satellite",
) -> str:
    """Resolve a clean surface identifier from turn metadata and device hints."""
    payload = job_payload or {}
    explicit = str(payload.get("surface") or "").strip().lower()
    if explicit in _SURFACE_NOTES:
        return explicit
    if payload.get("_talk_source") or payload.get("_talk_token"):
        return "family_group_chat"
    if workspace_id or harness == "workspace":
        return "workspace"
    identified_by = str(getattr(creds, "identified_by", "") or "").strip().lower()
    if is_voice or identified_by == "voice":
        return "voice_satellite"
    # Callers that identify themselves only through the body fields the chat
    # endpoint already forwards ("client" / "source"): a kiosk display asks as
    # client="kiosk" (or source="kiosk"), and a voice satellite sends
    # client="voice". The gateway also forwards a resolved "surface" and a
    # "device_hint" when it can infer one.
    client = str(payload.get("client") or "").strip().lower()
    source = str(payload.get("source") or "").strip().lower()
    if client == "kiosk" or source == "kiosk":
        return "kiosk"
    if client == "voice" or source == "voice":
        return "voice_satellite"
    hint = str(payload.get("device_hint") or "").strip().lower()
    if "kiosk" in hint:
        return "kiosk"
    if "phone" in hint or "mobile" in hint or "touch-phone" in hint:
        return "mobile"
    if "tablet" in hint:
        return "tablet"
    if "no-touch" in hint or "desktop" in hint:
        return "desktop"
    return "chat"


def check_tool_permission(
    action: str,
    *,
    is_admin: bool,
    surface: str = "chat",
    speaker: str = "",
    workspace_id: str | None = None,
) -> str | None:
    """Return None when ``action`` is permitted, or a plain refusal string when blocked."""
    if is_admin:
        return None
    norm = normalize_action(action)
    who = f" for {speaker}" if speaker else ""
    if norm in ADMIN_ONLY_ACTIONS:
        return (
            f"Admin-only action refused ({action}{who}): only an admin can inspect system/container logs, "
            "restart services, or use admin controls. "
            "I can still check whether a Jarvis service issue affects your question (JarvisHealthRequest), "
            "check your own read-only Guardian status (GuardianStatusRequest), or help with your own notes, "
            "chores, calendar, to-dos, timers, and searches."
        )
    if norm in WORKSPACE_SCOPED_ACTIONS and not workspace_id:
        return (
            f"Admin-only action refused ({action}{who}): running autonomous missions or workspace tasks "
            "from general or family chat is limited to admins. "
            "I can still check your own read-only Guardian status, report Jarvis service outages affecting you, "
            "or help with your own notes, chores, calendar, to-dos, timers, and searches."
        )
    return None


def build_capability_context(
    *,
    speaker: str,
    is_admin: bool,
    family_role: str = "",
    surface: str = "chat",
    workspace_id: str | None = None,
    permissions: list[str] | None = None,
) -> str:
    """Build the per-turn Capability & Context block injected into context_parts.

    Placed in ``context_parts`` (not the static system prompt) so Alpaca's warm
    KV prefix cache stays intact while Jarvis always knows its exact capabilities
    for this user, role, device, and surface.
    """
    who = speaker or "unknown"
    role_label = "Admin" if is_admin else (family_role.replace("_", " ").title() if family_role else "Member")
    surface_note = _SURFACE_NOTES.get(surface, _SURFACE_NOTES["chat"])

    lines = [
        "Active User, Device & True Capability Profile:",
        f"- User: {who} (Role: {role_label}; admin={str(bool(is_admin)).lower()})",
        f"- Surface/Device: {surface} ({surface_note})",
    ]
    if workspace_id:
        lines.append(f"- Active Workspace: {workspace_id}")

    if is_admin:
        lines.append(
            "- Permitted capabilities (Admin): full read and task access from chat. "
            "You can check Jarvis service health (JarvisHealthRequest), inspect container statuses and live "
            "container logs or restart services (ControlPlaneRequest), inspect system logs (LogbookRequest), "
            "check any member's read-only Guardian status (GuardianStatusRequest), run tasks/missions "
            "(DelegateRavenRequest, RavenMissionRequest, DelegateWorkspaceRequest), explain technical issues "
            "conversationally to family members, and use all personal and household tools."
        )
        lines.append(
            "- Hard boundary even for admins: Guardian access from chat is strictly read-only "
            "(never claim you unlocked a phone or changed Guardian rules; unlocks happen in the Guardian UI)."
        )
    else:
        lines.append(
            "- Permitted capabilities (Non-Admin Member, own account only): "
            "read-only lookups of your OWN Guardian downtime/bedtime/screen-time status (GuardianStatusRequest), "
            "Jarvis service outage checks relevant to your question (JarvisHealthRequest), web/Bible/library/"
            "knowledge search, plus personal actions on your OWN account (creating/reading notes, checking off "
            "chores, adding/checking calendar entries, to-dos, timers, and normal household media/lights)."
        )
        lines.append(
            "- Strictly NOT allowed for non-admins: checking another person's Guardian or personal info, "
            "viewing admin/container logs, restarting services, running Raven/workspace/system tasks, or "
            "unlocking Guardian devices. Be upfront and helpful about what you can check vs what needs an admin or parent."
        )
        allowed = task_permissions.allowed_tasks(speaker, is_admin, permissions)
        if allowed is not None:
            missing = [text for task, text in task_permissions.TASKS.items() if task not in allowed]
            if missing:
                who_can = ("someone I recognise can" if task_permissions.is_household(speaker)
                           else "an admin can allow it under Admin > Roles")
                lines.append("- Not among the tasks of this account, so do not offer or attempt it (say that "
                             f"{who_can}): " + "; ".join(missing) + ".")

    return "\n".join(lines)
