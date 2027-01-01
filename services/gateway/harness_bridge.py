"""Safe delegation between Jarvis's four harnesses.

Voice Assistant, Generic Chat, Workspace and Raven Mission each answer in a
different shape (a spoken sentence, a chat reply, a workspace turn, a running
mission), so one harness cannot simply call another's endpoint and hope. This
module is the single, guarded crossing:

* every call carries the caller's ``ResolvedCredentials`` unchanged -- a
  delegation never acquires a privilege its caller did not have;
* ``HARNESS_CALL_DEPTH`` and ``HARNESS_CALL_CHAIN`` (ContextVars) make runaway
  recursion and cycles deterministic refusals rather than stack overflows;
* each operation returns one compact JSON string with the field names the UI
  already renders (``mission_id``, ``workspace_id``, ``summary``, ``status``).

The operations are deliberately thin: they reuse the existing mission enqueue,
workspace-turn, single-turn and notification paths instead of growing a second
implementation of any of them. Imports of those paths are local so this module
stays a leaf (tests import it without constructing the gateway app).
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from urllib.parse import quote

from services.gateway import reasoning_effort as reff
from services.gateway.schemas import ResolvedCredentials

log = logging.getLogger(__name__)

#: How many harness hops a single request may take. Two is enough for
#: "Raven -> Workspace -> Lookup" and leaves no room for a chain that cannot be
#: explained to the person waiting for the answer.
MAX_HARNESS_DEPTH = 2

HARNESS_CALL_DEPTH: ContextVar[int] = ContextVar("harness_call_depth", default=0)
HARNESS_CALL_CHAIN: ContextVar[tuple[str, ...]] = ContextVar("harness_call_chain", default=())

DEPTH_LIMIT_MESSAGE = "Delegation depth limit (2) reached; answer directly instead."

HARNESSES = ("raven", "workspace", "voice", "chat")

#: The UI's handoff cards are keyed by these names.
DELEGATION_TOOL_NAMES = (
    "DelegateRavenRequest",
    "DelegateWorkspaceRequest",
    "DelegateLookupRequest",
    "DelegateSubagentRequest",
    "DelegateNotifyRequest",
    "DelegateCuratorRequest",
)

#: Normalized tool name -> bridge operation.
DELEGATION_TOOLS: dict[str, str] = {
    "delegateravenrequest": "delegate_to_raven",
    "delegateworkspacerequest": "delegate_to_workspace",
    "delegatelookuprequest": "delegate_lookup",
    "delegatesubagentrequest": "delegate_explorer_subagent",
    "delegatenotifyrequest": "delegate_notify",
    "delegatecuratorrequest": "delegate_to_curator",
}

# ---------------------------------------------------------------------------
# Read-only firewall (the Explorer subagent)
# ---------------------------------------------------------------------------

#: Tools that only observe. Everything else -- writes, patches, shell, commits,
#: pushes, delegations -- is refused during a read-only turn.
READ_ONLY_ACTIONS: frozenset[str] = frozenset({
    "workspacefilereadrequest",
    "workspacesearchrequest",
    "workspacelistrequest",
    "workspacelintrequest",
    "storagefilereadrequest",
    "storagelistrequest",
    "contextsearchrequest",
    "websearchrequest",
    "webreadrequest",
    "codesearchrequest",
    "entitysearchrequest",
    "haconfigrequest",
    "logbookrequest",
    "mediastatusrequest",
    "llminforequest",
    "capabilityindexrequest",
    # Unconditionally read-only household/knowledge lookups.
    "locationrequest",
    "gardensummary",
    "garden_summary",
    "calibrerequest",
    "aicapabilitiesrequest",
    "guardianstatusrequest",
    "jarvishealthrequest",
    # Bare git read verbs are accepted by the dispatcher too.
    "gitstatus",
    "gitdiff",
    "gitlog",
    "gitshow",
    "gitblame",
    "git_status",
    "git_diff",
    "git_log",
    "git_show",
    "git_blame",
})

#: GitOperationRequest is read-only only for these verbs.
READ_ONLY_GIT_ACTIONS: frozenset[str] = frozenset({
    "status", "diff", "log", "show", "blame", "branch", "remote",
})

#: Multi-action tools that are read-only only when their verb (``sub_action`` /
#: ``device_action`` / ``operation`` / ``action``) is in the allowed set. Anything
#: not listed here is refused: writes, creates, adds, deletes, sets, completes,
#: cancels and updates all fall outside these verb sets.
READ_ONLY_VERB_GATED_ACTIONS: dict[str, frozenset[str]] = {
    "gitoperationrequest": READ_ONLY_GIT_ACTIONS,
    "biblerequest": frozenset({
        "", "votd", "read", "search", "lookup", "passage", "chapter", "verse",
        "compare", "list", "get",
    }),
    "calendarrequest": frozenset({
        "read", "list", "get", "search", "today", "upcoming", "events",
    }),
    "chorerequest": frozenset({"list", "read", "get", "status", "today"}),
    "timerrequest": frozenset({"list", "read", "get", "status"}),
    "delegatecuratorrequest": frozenset({"list", "status", "events", "health", "review", "sessions"}),
    "todolistrequest": frozenset({"list", "lists", "read", "get"}),
    "noterequest": frozenset({"list", "read", "get", "search"}),
    "mealplanrequest": frozenset({"list", "read", "get", "today", "week"}),
}

READ_ONLY_REFUSAL = (
    "That tool is not available in a read-only Explorer turn. Only read-only "
    "file reads, searches, listings, git status/diff/log/show/blame and "
    "household/knowledge lookups are allowed; nothing was changed."
)


def _normalize_tool_name(value: Any) -> str:
    return re.sub(r"[\s_]+", "", str(value or "")).lower()


def _action_verb(body: dict, tool_name: str) -> str:
    """Extract the operative verb, skipping the tool's own name.

    Tool extraction often shapes a payload as
    ``{"action": "CalendarRequest", "sub_action": "read"}``, so ``action`` may
    echo the tool name instead of naming the verb. Fall through to the explicit
    verb fields in that case.
    """
    for key in ("sub_action", "device_action", "operation", "git_action", "action"):
        verb = _normalize_tool_name(body.get(key))
        if verb and verb != tool_name:
            return verb.replace("-", "_")
    return ""


def is_read_only_action(action: str, payload: Any = None) -> bool:
    """Whether ``action`` may run inside the Explorer's read-only firewall."""
    norm = _normalize_tool_name(action)
    if norm in READ_ONLY_VERB_GATED_ACTIONS:
        body = payload if isinstance(payload, dict) else {}
        return _action_verb(body, norm) in READ_ONLY_VERB_GATED_ACTIONS[norm]
    return norm in READ_ONLY_ACTIONS


# ---------------------------------------------------------------------------
# Identity, chains and refusal
# ---------------------------------------------------------------------------


def normalize_source_harness(raw: str | None, creds: Any = None) -> str:
    """Map the internal turn name (``satellite``) to the harness a person knows."""
    name = str(raw or "").strip().lower()
    if name in ("", "satellite", "single_turn", "single-turn", "assistant"):
        identified = str(_get(creds, "identified_by") or "").strip().lower()
        return "voice" if identified == "voice" else "chat"
    if name in ("mission", "raven"):
        return "raven"
    if name in ("workspace", "voice", "chat"):
        return name
    return name


def _chain_text(chain: tuple[str, ...], *extra: str) -> str:
    return " -> ".join(part for part in (*chain, *extra) if part)


def delegation_refusal(
    source_harness: str,
    target_harness: str,
    *,
    allow_same_harness: bool = False,
) -> str | None:
    """Why this delegation may not run, or None when it may.

    Deterministic on purpose: the same call in the same place always gets the
    same sentence, so a model cannot retry its way past a guardrail.
    """
    depth = HARNESS_CALL_DEPTH.get()
    chain = HARNESS_CALL_CHAIN.get()
    source = normalize_source_harness(source_harness)
    target = normalize_source_harness(target_harness)
    if depth >= MAX_HARNESS_DEPTH:
        return DEPTH_LIMIT_MESSAGE
    if target in chain:
        return (
            "Delegation cycle refused: "
            f"{_chain_text(chain, source, target)} would revisit {target}. "
            "Answer directly instead."
        )
    if target == source and not allow_same_harness:
        return (
            "Delegation cycle refused: "
            f"{_chain_text(chain, source, target)} calls the same harness twice. "
            "Answer directly instead."
        )
    return None


def can_delegate(source_harness: str, target_harness: str) -> bool:
    """Whether the current call stack permits this hop."""
    return delegation_refusal(source_harness, target_harness) is None


@contextmanager
def delegation_context(source_harness: str) -> Iterator[None]:
    """Run one delegation with the depth and chain incremented.

    Both ContextVars are reset in ``finally``: an exception inside a delegated
    turn must not leak a higher depth into the next turn on the same task.
    """
    depth_token = HARNESS_CALL_DEPTH.set(HARNESS_CALL_DEPTH.get() + 1)
    chain_token = HARNESS_CALL_CHAIN.set(
        (*HARNESS_CALL_CHAIN.get(), normalize_source_harness(source_harness))
    )
    try:
        yield
    finally:
        HARNESS_CALL_CHAIN.reset(chain_token)
        HARNESS_CALL_DEPTH.reset(depth_token)


# ---------------------------------------------------------------------------
# Credentials: copied, never escalated
# ---------------------------------------------------------------------------


def _get(creds: Any, name: str, default: Any = None) -> Any:
    if isinstance(creds, dict):
        return creds.get(name, default)
    return getattr(creds, name, default)


def _as_dict(creds: Any) -> dict[str, Any]:
    if creds is None:
        return {}
    if isinstance(creds, dict):
        return dict(creds)
    if hasattr(creds, "model_dump"):
        return creds.model_dump()
    return {k: v for k, v in vars(creds).items() if not k.startswith("_")}


def _as_credentials(creds: Any) -> ResolvedCredentials:
    if isinstance(creds, ResolvedCredentials):
        return creds
    body = _as_dict(creds)
    allowed = set(ResolvedCredentials.model_fields)
    return ResolvedCredentials(**{k: v for k, v in body.items() if k in allowed and k != "user"} | {"user": str(body.get("user") or "")})


def _user(creds: Any) -> str:
    return str(_get(creds, "user") or "").strip()


def _is_admin(creds: Any) -> bool:
    return bool(_get(creds, "is_admin", False))


# ---------------------------------------------------------------------------
# Result packets
# ---------------------------------------------------------------------------


def _json(payload: dict[str, Any]) -> str:
    return json.dumps(payload, ensure_ascii=False, default=str)


def _ok(**fields: Any) -> str:
    return _json({"status": "SUCCESS", **fields})


def _queued(**fields: Any) -> str:
    return _json({"status": "QUEUED", **fields})


def _refused(reason: str, **fields: Any) -> str:
    return _json({
        "status": "REFUSED",
        "message": reason,
        "summary": reason,
        "error": reason,
        **fields,
    })


def _failed(reason: str, **fields: Any) -> str:
    return _json({
        "status": "ERROR",
        "message": reason,
        "summary": reason,
        "error": reason,
        **fields,
    })


def _cap(text: Any, limit: int) -> str:
    """A compact answer, never a file dump: the caller's context stays clean."""
    value = str(text or "").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 3)].rstrip() + "..."


def _short(text: Any, limit: int = 90) -> str:
    value = " ".join(str(text or "").split())
    return value if len(value) <= limit else value[: max(0, limit - 3)].rstrip() + "..."


def _handoff_packet(
    *,
    goal: str,
    source_harness: str,
    workspace_id: str | None,
    context_summary: str,
    notify_on_complete: bool,
) -> str:
    """The compact structured brief a receiving harness starts from."""
    chain = (*HARNESS_CALL_CHAIN.get(), normalize_source_harness(source_harness))
    return json.dumps(
        {
            "@type": "HarnessHandoff",
            "goal": _cap(goal, 500),
            "workspace_id": workspace_id,
            "context_summary": _cap(context_summary, 1500),
            "delegated_from": normalize_source_harness(source_harness),
            "harness_call_chain": list(chain),
            "notify_on_complete": bool(notify_on_complete),
        },
        ensure_ascii=False,
    )


def _looks_long(prompt: str) -> bool:
    """Whether a spoken request is really a long-running workspace job."""
    text = str(prompt or "").lower()
    if len(text) > 240:
        return True
    return any(
        signal in text
        for signal in (
            "transcribe", "refactor", "implement", "build", "migrate", "convert",
            "render", "generate", "deploy", "test suite", "run the tests", "audit",
            "review the", "fix the", "install",
        )
    )


# ---------------------------------------------------------------------------
# 1. Raven mission
# ---------------------------------------------------------------------------


async def delegate_to_raven(
    goal: str,
    creds: Any,
    *,
    source_harness: str,
    workspace_id: str | None = None,
    context_summary: str = "",
    notify_on_complete: bool = True,
    model: str | None = None,
) -> str:
    """Queue a Raven mission and return immediately (voice must not wait)."""
    source = normalize_source_harness(source_harness, creds)
    refusal = delegation_refusal(source, "raven")
    if refusal:
        return _refused(refusal, mission_id=None, workspace_id=workspace_id, delegated_from=source)
    text = str(goal or "").strip()
    if not text:
        return _failed("DelegateRavenRequest needs a 'goal'.", delegated_from=source)
    if not _user(creds):
        return _failed("A mission needs a signed-in caller.", delegated_from=source)

    body = _as_dict(creds)
    packet = _handoff_packet(
        goal=text,
        source_harness=source,
        workspace_id=workspace_id,
        context_summary=context_summary,
        notify_on_complete=notify_on_complete,
    )
    try:
        from services.gateway import main as gateway_main

        system = await gateway_main._build_raven_system_prompt(text)
        system = f"{system}\n\n## Inter-harness handoff\n{packet}"
        with delegation_context(source):
            mission = await gateway_main._enqueue_user_mission(
                query=text,
                system=system,
                creds=body,
                coding_model=model,
                workspace_id=workspace_id,
            )
    except Exception as exc:  # a refusal is a sentence, never a stack trace
        log.warning("[harness_bridge] Raven delegation failed: %s", exc)
        return _failed(f"I couldn't start the Raven mission: {exc}", delegated_from=source)

    mission_id = mission.get("id") if isinstance(mission, dict) else None
    if mission_id is None:
        return _failed("Raven did not return a mission id.", delegated_from=source)
    summary = (
        f"Started Raven mission #{mission_id} for {_short(text)}. "
        "I'll notify you when it finishes."
    )
    return _ok(
        mission_id=mission_id,
        workspace_id=workspace_id or (mission.get("workspace_id") if isinstance(mission, dict) else None),
        summary=summary,
        notify_on_complete=bool(notify_on_complete),
        delegated_from=source,
    )


# ---------------------------------------------------------------------------
# 2. Workspace
# ---------------------------------------------------------------------------


async def _workspace_allowed(workspace_id: str, creds: dict[str, Any]) -> tuple[bool, str]:
    """Validate access through workspace_runtime's own list (no new policy).

    The runtime already filters the list to what this caller may open: their
    own, shared default, and (for admins) admin-only workspaces. Reusing it
    means the bridge cannot invent a broader rule than the service enforces.
    """
    user = _user(creds)
    if not user:
        return False, "A workspace delegation needs a signed-in caller."
    try:
        from services.gateway import workspace_api

        status, body = await workspace_api.request(
            f"/workspaces?rag_user={quote(user, safe='')}", {}, method="GET"
        )
    except Exception as exc:
        return False, f"I couldn't check access to that workspace: {exc}"
    if status != 200:
        return False, f"I couldn't check access to that workspace (HTTP {status})."
    items = body.get("workspaces") if isinstance(body, dict) else body
    for item in items or []:
        if isinstance(item, dict) and str(item.get("id")) == str(workspace_id):
            return True, ""
    return False, f"You do not have access to workspace '{workspace_id}'."


async def _workspace_async_turn(
    workspace_id: str,
    prompt: str,
    mode: str,
    creds: dict[str, Any],
    source: str,
    notify_message: str | None = None,
) -> None:
    """Run a long workspace task after the caller already got its acknowledgement."""
    try:
        from services.gateway import main as gateway_main

        result = await gateway_main._run_workspace_turn(workspace_id, creds, prompt, mode)
        answer = _cap(
            (result or {}).get("answer") or (result or {}).get("message") or "The workspace task finished.",
            1500,
        )
        message = notify_message or f"Workspace task finished in '{workspace_id}':\n\n{answer}"
    except Exception as exc:
        message = f"Workspace task failed in '{workspace_id}': {exc}"
    try:
        await delegate_notify(
            message,
            creds,
            source_harness="workspace",
            title="Workspace task finished",
            link=_workspace_link(workspace_id),
        )
    except Exception as exc:  # the task result is already in the mission log
        log.warning("[harness_bridge] workspace completion notice failed: %s", exc)


async def delegate_to_workspace(
    workspace_id: str,
    prompt: str,
    creds: Any,
    *,
    source_harness: str,
    mode: str = "single_task",
    async_mode: bool = False,
) -> str:
    """Answer inside a workspace, bounded and workspace-scoped."""
    source = normalize_source_harness(source_harness, creds)
    # A workspace handing work to a *different* workspace is not a harness cycle;
    # the access check below still decides whether it may touch that workspace.
    refusal = delegation_refusal(source, "workspace", allow_same_harness=(source == "workspace"))
    if refusal:
        return _refused(refusal, workspace_id=workspace_id, delegated_from=source)
    wid = str(workspace_id or "").strip()
    text = str(prompt or "").strip()
    if not wid:
        return _failed("DelegateWorkspaceRequest needs a 'workspace_id'.", delegated_from=source)
    if not text:
        return _failed("DelegateWorkspaceRequest needs a 'prompt'.", workspace_id=wid, delegated_from=source)
    body = _as_dict(creds)
    allowed, reason = await _workspace_allowed(wid, body)
    if not allowed:
        return _refused(reason, workspace_id=wid, delegated_from=source)

    run_async = bool(async_mode) or (source == "voice" and _looks_long(text))
    if run_async:
        with delegation_context(source):
            task = asyncio.create_task(
                _workspace_async_turn(wid, text, mode, body, source)
            )
            _BACKGROUND_TASKS.add(task)
            task.add_done_callback(_BACKGROUND_TASKS.discard)
        return _queued(
            workspace_id=wid,
            summary=(
                f"Started that in workspace '{wid}'. "
                "I'll notify you when it finishes."
            ),
            delegated_from=source,
            async_mode=True,
        )

    try:
        from services.gateway import main as gateway_main

        with delegation_context(source):
            result = await gateway_main._run_workspace_turn(wid, body, text, mode)
    except Exception as exc:
        log.warning("[harness_bridge] Workspace delegation failed: %s", exc)
        return _failed(f"Workspace delegation failed: {exc}", workspace_id=wid, delegated_from=source)

    answer = _cap(
        (result or {}).get("answer") or (result or {}).get("message") or "",
        2000,
    )
    mission_id = (result or {}).get("mission_id")
    if mission_id is not None:
        return _ok(
            mission_id=mission_id,
            workspace_id=wid,
            summary=answer or f"Started Raven mission #{mission_id} from workspace '{wid}'.",
            resolved_mode=(result or {}).get("resolved_mode"),
            delegated_from=source,
        )
    return _ok(
        workspace_id=wid,
        summary=answer or "The workspace turn finished with no answer.",
        resolved_mode=(result or {}).get("resolved_mode"),
        delegated_from=source,
    )


# ---------------------------------------------------------------------------
# 3. Read-only lookup
# ---------------------------------------------------------------------------


async def delegate_lookup(
    query: str,
    creds: Any,
    *,
    source_harness: str,
    domain: str = "",
) -> str:
    """A bounded, read-only household/RAG answer for a coding harness."""
    source = normalize_source_harness(source_harness, creds)
    refusal = delegation_refusal(source, "lookup")
    if refusal:
        return _refused(refusal, delegated_from=source)
    text = str(query or "").strip()
    if not text:
        return _failed("DelegateLookupRequest needs a 'query'.", delegated_from=source)
    domain_text = str(domain or "").strip()
    search = f"{text} ({domain_text})" if domain_text else text
    credentials = _as_credentials(creds)

    try:
        from services.gateway import main as gateway_main
        from services.gateway import orchestrator

        rag_context = await orchestrator._fetch_rag_context(
            search,
            _user(creds) or "default",
            credentials,
            include_curriculum=False,
            include_library=True,
        )
        model = await gateway_main.get_assistant_model()
        with delegation_context(source):
            answer = await orchestrator._single_turn_inference(
                query=search,
                model=model,
                system_prompt=gateway_main.select_system_instruction_for_query(search, model),
                rag_context=rag_context or "",
                history=[],
                creds=credentials,
                harness="satellite",
                budget_path="chat",
                max_turns=1,
                read_only=True,
                # A household lookup is a quick factual answer, not reasoning.
                reasoning_effort=reff.EFFORT_LOW,
            )
    except Exception as exc:
        log.warning("[harness_bridge] Lookup delegation failed: %s", exc)
        return _failed(f"Lookup failed: {exc}", delegated_from=source)

    summary = _cap(answer or "No matching household context was found.", 1500)
    return _ok(
        summary=summary,
        domain=domain_text,
        delegated_from=source,
        read_only=True,
    )


# ---------------------------------------------------------------------------
# 4. Explorer / Verifier subagent
# ---------------------------------------------------------------------------

_EXPLORER_PROMPT = """You are the Explorer subagent: a read-only investigator working for another harness.

You may read files, search and grep, list directories, run git status/diff/log/show/blame, and query knowledge. You cannot write or patch files, run a shell command, commit, push, change configuration, or delegate to another harness. If a step would change anything, stop and report what you would need instead.

Return ONE concise findings summary, at most 2,000 characters. Cite exact file paths and line numbers (for example `services/gateway/main.py:14578`) for every claim. Quote only the lines that matter; never dump whole files. State plainly what you could not determine."""


async def delegate_explorer_subagent(
    question: str,
    creds: Any,
    *,
    source_harness: str = "raven",
    workspace_id: str | None = None,
    paths: list[str] | None = None,
    max_turns: int = 6,
    event_callback: Callable[[dict], Any] | None = None,
) -> str:
    """Run an isolated read-only mini-loop and return only its findings.

    Intermediate file reads never reach the caller's context: the subagent's
    own turn is where they live, and the caller receives the condensed answer.
    """
    source = normalize_source_harness(source_harness, creds)
    refusal = delegation_refusal(source, "subagent")
    if refusal:
        return _refused(refusal, workspace_id=workspace_id, delegated_from=source)
    text = str(question or "").strip()
    if not text:
        return _failed("DelegateSubagentRequest needs a 'question'.", delegated_from=source)
    turns = max(1, min(int(max_turns or 6), 6))
    body = _as_dict(creds)
    credentials = _as_credentials(creds)
    path_list = [str(p).strip() for p in (paths or []) if str(p).strip()][:20]

    try:
        from services.gateway import main as gateway_main
        from services.gateway import orchestrator

        workspace_context = ""
        if workspace_id:
            allowed, reason = await _workspace_allowed(str(workspace_id), body)
            if not allowed:
                return _refused(reason, workspace_id=workspace_id, delegated_from=source)
            try:
                workspace_context = await gateway_main._workspace_context(
                    str(workspace_id), body, "single_task"
                )
            except Exception as exc:
                log.debug("[harness_bridge] explorer workspace context unavailable: %s", exc)

        prompt = _EXPLORER_PROMPT
        if path_list:
            prompt += "\n\nStart with these paths:\n" + "\n".join(f"- {p}" for p in path_list)
        if workspace_context:
            prompt += f"\n\nWorkspace context:\n{workspace_context}"

        async def _forward(event: dict) -> None:
            if event_callback is None:
                return
            # A trace listener must never fail the work.
            with contextlib.suppress(Exception):
                await event_callback({
                    "type": "subagent",
                    "phase": event.get("type"),
                    "name": event.get("name"),
                    "question": text,
                    "workspace_id": workspace_id,
                    "detail": event.get("output") or event.get("input") or event.get("text") or "",
                })

        model = await gateway_main.get_assistant_model()
        with delegation_context(source):
            answer = await orchestrator._single_turn_inference(
                query=text,
                model=model,
                system_prompt=prompt,
                rag_context="",
                history=[],
                creds=credentials,
                harness="raven",
                workspace_id=str(workspace_id) if workspace_id else None,
                workspace_context=workspace_context,
                event_callback=_forward if event_callback is not None else None,
                budget_path="chat",
                max_turns=turns,
                read_only=True,
            )
    except Exception as exc:
        log.warning("[harness_bridge] Explorer subagent failed: %s", exc)
        return _failed(f"The Explorer subagent failed: {exc}", delegated_from=source)

    summary = _cap(answer or "The Explorer subagent found nothing to report.", 2000)
    return _ok(
        summary=summary,
        workspace_id=workspace_id,
        max_turns=turns,
        read_only=True,
        delegated_from=source,
    )


# ---------------------------------------------------------------------------
# 5. Notification
# ---------------------------------------------------------------------------


def _workspace_link(workspace_id: str | None) -> dict[str, Any]:
    from services.common import notice_links

    if workspace_id:
        return notice_links.link("workspaces", select=workspace_id)
    return notice_links.link("home")


def _notification_target(
    link: Any,
    *,
    mission_id: int | str | None,
    workspace_id: str | None,
    is_admin: bool,
) -> tuple[dict[str, Any] | None, str | None]:
    """A validated in-app link (or an https page), never a bare string."""
    from services.common import notice_links

    if isinstance(link, dict):
        return notice_links.check(link), None
    if link:
        text = str(link).strip()
        if text.startswith("https://"):
            return None, text
        return notice_links.link_from_href(text), None
    if mission_id is not None:
        if workspace_id:
            return notice_links.link("workspaces", select=workspace_id), None
        if is_admin:
            return notice_links.link("lab", tab="missions"), None
    return notice_links.link("home"), None


async def delegate_notify(
    message: str,
    creds: Any,
    *,
    source_harness: str,
    title: str = "Jarvis",
    target_user: str | None = None,
    link: Any = None,
    mission_id: int | str | None = None,
    workspace_id: str | None = None,
) -> str:
    """Send a completion/update notice to the caller (another user: admin only)."""
    source = normalize_source_harness(source_harness, creds)
    refusal = delegation_refusal(source, "notify")
    if refusal:
        return _refused(refusal, delegated_from=source)
    text = str(message or "").strip()
    if not text:
        return _failed("DelegateNotifyRequest needs a 'message'.", delegated_from=source)
    caller = _user(creds)
    if not caller:
        return _failed("A notification needs a signed-in caller.", delegated_from=source)
    recipient = str(target_user or "").strip() or caller
    admin = _is_admin(creds)
    if recipient != caller and not admin:
        return _refused(
            "Only an admin may notify another user; the notice was not sent.",
            delegated_from=source,
        )

    try:
        from services.common import notify

        target, url = _notification_target(
            link, mission_id=mission_id, workspace_id=workspace_id, is_admin=admin
        )
        payload = notify.notice(
            recipient,
            "raven" if mission_id is not None else "chat",
            str(title or "Jarvis"),
            _cap(text, 1000),
            link=target,
            url=url,
            tag=f"mission:{mission_id}" if mission_id is not None else None,
            data={
                "mission_id": mission_id,
                "workspace_id": workspace_id,
                "delegated_from": source,
            },
            actions=[notify.view_action(target or url, "Open")],
        )
        with delegation_context(source):
            delivered = await notify.send(payload)
    except Exception as exc:
        log.warning("[harness_bridge] Notify delegation failed: %s", exc)
        return _failed(f"The notification could not be sent: {exc}", delegated_from=source)

    href = ""
    if isinstance(payload.get("data"), dict):
        href = str(payload["data"].get("url") or "")
    return _ok(
        summary=f"Notification sent to {recipient}." if delivered else f"Notification for {recipient} was not delivered.",
        user=recipient,
        link=href,
        mission_id=mission_id,
        delivered=bool(delivered),
        delegated_from=source,
    )


# ---------------------------------------------------------------------------
# 6. Alpaca Curator (strictly non-private dev/ops offload)
# ---------------------------------------------------------------------------

CURATOR_WORKTREE_PREFIX = "/app/data/curator/worktrees"
_CURATOR_KINDS = frozenset({"backend_agentic", "frontend_ui", "review", "research"})
_CURATOR_OPERATIONS = frozenset({
    "submit", "status", "list", "events", "health", "review", "message", "continue", "cancel",
    "sessions",
})
_CURATOR_HARNESSES = frozenset({"opencode", "pi", "claude-code", "codex", "antigravity"})

#: Harnesses that use free/local models and are always available.
#: Listed first so free models stay first as the brief requires.
_CURATOR_FREE_HARNESSES = frozenset({"opencode", "pi"})

#: Harnesses that use subscription models and require an explicit opt-in.
_CURATOR_SUBSCRIPTION_HARNESSES = frozenset({"claude-code", "codex", "antigravity"})

#: Environment variable enabling subscription harnesses.
#: Comma-separated list of harness names to switch on; free harnesses never
#: require this flag. Unset/empty means no subscription harness is enabled.
_CURATOR_SUBSCRIPTION_HARNESSES_ENV = "CURATOR_SUBSCRIPTION_HARNESSES_ENABLED"

#: A session record may state the harness that wrote it on a leading line,
#: e.g. ``Harness: codex`` or ``- coding harness: pi``. Plain transcripts
#: usually carry no marker; those count as shared history for every harness
#: so a job moving between harnesses keeps its history either way.
_SESSION_HARNESS_RE = re.compile(
    r"(?im)^\s*(?:[-*#]\s*)?(?:coding[_ ])?harness\s*[:=]\s*([A-Za-z0-9_-]+)"
)


def _session_harness(filename: str, content_head: str) -> str | None:
    """Best-effort attribution of a session record to a harness, or None.

    Checks an explicit ``harness: <name>`` marker in the first part of the
    record, then a ``ses_<harness>_...`` filename convention. ``None`` means
    the harness is not recorded and the session is shared history.
    """
    match = _SESSION_HARNESS_RE.search(content_head[:2000])
    if match:
        return match.group(1).strip().lower()
    lowered = str(filename or "").lower()
    for name in _CURATOR_HARNESSES:
        if lowered.startswith(f"ses_{name}_") or lowered.startswith(f"ses_{name}-"):
            return name
    return None


def _subscription_harnesses_enabled() -> frozenset[str]:
    """Return the subscription harnesses explicitly switched on.

    Reads ``CURATOR_SUBSCRIPTION_HARNESSES_ENABLED`` as a comma-separated list
    of harness names. Free harnesses (opencode, pi) are always available and
    never require this flag. Unset/empty means no subscription harness is
    enabled.
    """
    raw = os.environ.get(_CURATOR_SUBSCRIPTION_HARNESSES_ENV, "").strip()
    if not raw:
        return frozenset()
    enabled = {name.strip().lower() for name in raw.split(",") if name.strip()}
    return frozenset(name for name in enabled if name in _CURATOR_SUBSCRIPTION_HARNESSES)


def _curator_sessions_dirs() -> list[Path]:
    """Every per-worktree ``.curator-reports/sessions`` directory under the prefix.

    Session records live at ``CURATOR_WORKTREE_PREFIX/<worktree>/.curator-reports/sessions/``
    (not at a single global folder). Returns an empty list when the prefix or no
    such directory exists, so callers can degrade to "no history" clearly.
    """
    base = Path(CURATOR_WORKTREE_PREFIX)
    if not base.is_dir():
        return []
    return sorted(d for d in base.glob("*/.curator-reports/sessions") if d.is_dir())


def _read_session_file(harness: str, session_filename: str) -> str | None:
    """Read one session file by its full filename (e.g. ``ses_d406....md``).

    ``session_filename`` is the whole filename as it appears in a sessions
    directory -- the ``ses_`` prefix and ``.md`` suffix included. The file is
    searched for across every per-worktree sessions directory. A record that
    names a different harness (``Harness: <name>`` marker or ``ses_<harness>_``
    filename) is skipped for ``harness``; records with no harness recorded are
    shared history and always returned. ``None`` when the file does not exist,
    cannot be read, or belongs to another harness.
    """
    wanted = str(harness or "").strip().lower()
    for base in _curator_sessions_dirs():
        session_file: Path = base / session_filename
        if session_file.is_file():
            try:
                content = session_file.read_text()
            except Exception:
                return None
            owner = _session_harness(session_filename, content)
            if owner is not None and wanted and owner != wanted:
                return None
            return content
    return None


def read_harness_sessions(harness: str) -> dict[str, str]:
    """Read all earlier session records so a job can move between harnesses and keep its history.

    Returns a dict keyed by ``INDEX`` (the overview file) and by each session
    filename (``ses_*.md``) mapped to its content. Sessions are collected from
    every per-worktree ``.curator-reports/sessions`` directory under
    ``CURATOR_WORKTREE_PREFIX``; records attributed to a different harness are
    filtered out and unattributed records count as shared history for every
    harness. When no sessions directory exists an empty dict is returned
    (logged at debug level), which is the honest "no history" answer.
    """
    sessions: dict[str, str] = {}
    reports_dirs = _curator_sessions_dirs()
    if not reports_dirs:
        log.debug(
            "[harness_bridge] no .curator-reports/sessions directories under %s",
            CURATOR_WORKTREE_PREFIX,
        )
        return {}

    for base in reports_dirs:
        # Read the INDEX.md for overview
        index_file = base / "INDEX.md"
        if index_file.is_file() and "INDEX" not in sessions:
            with contextlib.suppress(Exception):
                sessions["INDEX"] = index_file.read_text()
        # Read all ses_*.md files, passing the full filename so the reader
        # never re-adds a ses_ prefix.
        for f in sorted(base.glob("ses_*.md")):
            if not f.is_file():
                continue
            content = _read_session_file(harness, f.name)
            if content is not None:
                sessions[f.name] = content
    return sessions


#: Deterministic privacy/secret patterns that MUST stay 100% local and may NEVER
#: be sent to hosted models via Curator (privacy="dev").
_CURATOR_PRIVATE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "secrets or credentials",
        re.compile(
            r"(?i)(?:\.env\b|api[_-]?key|secret[_-]?key|private[_-]?key|ssh[_-]?key|"
            r"fernet|password\s*[:=]|passphrase|bearer\s+[A-Za-z0-9._-]{12,}|"
            r"ghp_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9]{16,}|BEGIN [A-Z ]+ PRIVATE KEY|"
            r"wifi\.conf|update\.key|authorized_keys|id_ed25519|id_rsa|keychain)",
        ),
    ),
    (
        "medical or health records",
        re.compile(
            r"(?i)\b(?:medical records?|health records?|prescriptions?|diagnos(?:is|es)|"
            r"lab results?|doctor(?:'s)? notes?|blood pressure|medication lists?|"
            r"patients?|hipaa|clinic visits?)\b",
        ),
    ),
    (
        "financial or identity records",
        re.compile(
            r"(?i)\b(?:bank accounts?|routing numbers?|credit cards?|tax returns?|"
            r"social security|ssn\b|payroll|w-2|1099|mortgage statements?|"
            r"checking accounts?|savings accounts?)\b",
        ),
    ),
    (
        "private personal or household content",
        re.compile(
            r"(?i)\b(?:private chats?|personal emails?|family messages?|private journals?|"
            r"pastoral notes?|counseling notes?|sermon drafts?|bible study notes?|"
            r"family calendars?|kids?'? locations?|child(?:'s)? schools?|home address|"
            r"confidential|do not share externally|keep (?:this )?private)\b",
        ),
    ),
)


def curator_privacy_refusal(brief: str, worktree: str = "") -> str | None:
    """Return a deterministic refusal when a Curator submission looks private/secret."""
    combined = f"{worktree}\n{brief}"
    for label, pattern in _CURATOR_PRIVATE_PATTERNS:
        if pattern.search(combined):
            return (
                f"Curator refused: brief references {label}. "
                "Keep private, personal, household, or credential work 100% local "
                "(use Raven/Workspace locally instead of DelegateCuratorRequest)."
            )
    return None


def _normalize_curator_worktree(raw: str) -> str | None:
    """Normalize a worktree name or absolute Curator path under CURATOR_WORKTREE_PREFIX."""
    val = str(raw or "").strip()
    if not val or ".." in val.split("/") or "\x00" in val:
        return None
    if val.startswith(CURATOR_WORKTREE_PREFIX + "/"):
        rel = val[len(CURATOR_WORKTREE_PREFIX) + 1:].strip("/")
    elif val.startswith("/"):
        return None
    else:
        rel = val.strip("/")
    if not rel or "/" in rel or rel in (".", ".."):
        return None
    return f"{CURATOR_WORKTREE_PREFIX}/{rel}"


async def _curator_http(
    method: str,
    path: str,
    *,
    payload: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> tuple[int, Any]:
    """Send an authenticated request to Alpaca Curator."""
    import os

    import aiohttp

    base = os.environ.get("CURATOR_URL", "").strip().rstrip("/")
    if not base:
        raise RuntimeError("CURATOR_URL is not configured in gateway.")
    token = os.environ.get("CURATOR_TOKEN", "").strip()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    url = f"{base}{path}"
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session,
        session.request(method, url, json=payload, headers=headers) as resp,
    ):
        try:
            body = await resp.json()
        except Exception:
            body = {"detail": await resp.text()}
        return resp.status, body


async def _workspace_curator_check(
    workspace_id: str,
    creds: Any,
) -> tuple[bool, str, dict[str, Any]]:
    """Verify a workspace is explicitly opted into privacy='dev' and mint an Auth-Broker lease."""
    caller = _user(creds)
    try:
        from services.gateway import workspace_api

        status, body = await workspace_api.request(
            f"/workspaces?rag_user={quote(caller, safe='')}", {}, method="GET"
        )
    except Exception as exc:
        return False, f"Could not verify workspace privacy: {exc}", {}
    if status >= 400 or not isinstance(body, dict):
        return False, "Could not verify workspace privacy from workspace_runtime.", {}
    items = body.get("workspaces") or []
    target = next(
        (
            item
            for item in items
            if isinstance(item, dict)
            and (item.get("id") == workspace_id or item.get("display_name") == workspace_id)
        ),
        None,
    )
    if target is None:
        return False, f"Workspace '{workspace_id}' was not found or is not accessible.", {}
    if str(target.get("privacy") or "private").lower() != "dev":
        return (
            False,
            f"Workspace '{target.get('id', workspace_id)}' is private (local-only). "
            "An admin must set workspace privacy to 'dev' in Workspace settings before "
            "offloading work to Alpaca Curator.",
            {},
        )
    if str(target.get("sync_mode") or "").lower() == "nextcloud":
        return False, "Nextcloud-synced workspaces must stay private and cannot use Alpaca Curator.", {}

    # Best-effort zero-secret Auth-Broker lease so Curator can run tests/git-push
    # through workspace_runtime without ever receiving env_enc or .env secrets.
    lease_info: dict[str, Any] = {}
    try:
        from services.gateway import workspace_api

        l_status, l_body = await workspace_api.request(
            "/internal/curator-broker/leases",
            {"workspace_id": target.get("id", workspace_id), "issued_by": f"jarvis:{caller}"},
            method="POST",
        )
        if l_status < 400 and isinstance(l_body, dict) and l_body.get("token"):
            lease_info = l_body
    except Exception as exc:
        log.debug("[harness_bridge] Curator broker lease skipped: %s", exc)
    return True, "", {"workspace": target, "lease": lease_info}


async def delegate_to_curator(
    operation: str,
    creds: Any,
    *,
    source_harness: str,
    worktree: str = "",
    brief: str = "",
    title: str = "",
    kind: str = "backend_agentic",
    priority: int = 2,
    job_id: str = "",
    text: str = "",
    reason: str = "",
    delivery: str = "queue",
    session_id: str = "",
    harness: str = "",
    state: str = "",
    limit: int | None = None,
    after: int = 0,
    is_non_private_confirmed: bool = False,
    workspace_id: str | None = None,
) -> str:
    """Submit, inspect, steer, or manage strictly non-private jobs on Alpaca Curator (privacy='dev')."""
    source = normalize_source_harness(source_harness, creds)
    refusal = delegation_refusal(source, "curator")
    if refusal:
        return _refused(refusal, delegated_from=source)
    caller = _user(creds)
    if not caller:
        return _failed("DelegateCuratorRequest needs a signed-in caller.", delegated_from=source)

    op = str(operation or "").strip().lower()
    if op not in _CURATOR_OPERATIONS:
        return _failed(
            f"DelegateCuratorRequest operation must be one of {sorted(_CURATOR_OPERATIONS)}.",
            delegated_from=source,
        )

    def _valid_job_id() -> str | None:
        jid = str(job_id or "").strip()
        if not jid or not re.fullmatch(r"[A-Za-z0-9_-]{3,80}", jid):
            return None
        return jid

    if op == "health":
        try:
            h_status, h_body = await _curator_http("GET", "/health")
            o_status, o_body = await _curator_http("GET", "/api/jobs/overview")
            p_status, p_body = await _curator_http("GET", "/api/provider-status")
        except Exception as exc:
            return _failed(f"Curator health request failed: {exc}", delegated_from=source)
        if h_status >= 400:
            return _failed(f"Curator /health returned HTTP {h_status}: {h_body}", delegated_from=source)
        overview = o_body if (o_status < 400 and isinstance(o_body, dict)) else {}
        providers = p_body if (p_status < 400 and isinstance(p_body, (dict, list))) else {}
        return _ok(
            summary="Curator is healthy.",
            health=h_body if isinstance(h_body, dict) else {"raw": h_body},
            overview=overview,
            providers=providers,
            delegated_from=source,
        )

    if op == "list":
        capped_limit = max(1, min(int(limit or 15), 50))
        state_filter = str(state or "").strip().lower()
        try:
            status, body = await _curator_http("GET", "/api/jobs")
        except Exception as exc:
            return _failed(f"Curator request failed: {exc}", delegated_from=source)
        if status >= 400:
            return _failed(f"Curator returned HTTP {status}: {body}", delegated_from=source)
        jobs = body.get("jobs", []) if isinstance(body, dict) else []
        filtered = [
            j for j in jobs
            if isinstance(j, dict) and (not state_filter or str(j.get("state") or "").lower() == state_filter)
        ]
        compact = [
            {
                "id": j.get("id"),
                "title": j.get("title"),
                "state": j.get("state"),
                "kind": j.get("kind"),
                "model": j.get("model"),
                "worktree": j.get("worktree"),
                "queued_reason": j.get("queued_reason"),
                "landing": j.get("landing"),
                "updated_at": j.get("updated_at"),
            }
            for j in filtered[:capped_limit]
        ]
        return _ok(
            summary=f"Curator lists {len(filtered)} jobs (showing {len(compact)} most recent).",
            jobs=compact,
            count=len(filtered),
            delegated_from=source,
        )

    if op == "sessions":
        # Local read of earlier session records so a job can move between
        # harnesses and keep its history (no Curator HTTP call involved).
        target = str(harness or "").strip().lower()
        if target not in _CURATOR_HARNESSES:
            return _failed(
                "DelegateCuratorRequest sessions needs a 'harness' from "
                f"{sorted(_CURATOR_HARNESSES)}.",
                delegated_from=source,
            )
        sessions = read_harness_sessions(target)
        wanted_session = str(session_id or "").strip()
        if wanted_session:
            if not re.fullmatch(r"ses_[A-Za-z0-9._-]{1,120}\.md", wanted_session):
                return _failed(
                    "DelegateCuratorRequest sessions 'session_id' must be a "
                    "ses_*.md filename.",
                    delegated_from=source,
                )
            content = sessions.get(wanted_session)
            if content is None:
                return _failed(
                    f"No earlier '{target}' session named {wanted_session} was found.",
                    delegated_from=source,
                )
            return _ok(
                summary=f"Earlier '{target}' session {wanted_session} ({len(content)} characters).",
                harness=target,
                session_id=wanted_session,
                content=_cap(content, 4000),
                delegated_from=source,
            )
        listing = [
            {"name": name, "chars": len(text)}
            for name, text in sessions.items()
            if name != "INDEX"
        ]
        return _ok(
            summary=(
                f"Found {len(listing)} earlier '{target}' session(s) across "
                "curator worktrees."
            ),
            harness=target,
            sessions=listing[:50],
            index_preview=_cap(sessions.get("INDEX", ""), 240),
            delegated_from=source,
        )

    if op == "status":
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest status needs a valid 'job_id'.", delegated_from=source)
        try:
            status, job = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}")
            if status >= 400:
                return _failed(f"Curator returned HTTP {status}: {job}", delegated_from=source)
            ev_status, ev_body = await _curator_http(
                "GET", f"/api/jobs/{quote(jid, safe='')}/events?after=0&hide_heartbeats=true"
            )
        except Exception as exc:
            return _failed(f"Curator request failed: {exc}", delegated_from=source)
        events = []
        if ev_status < 400 and isinstance(ev_body, dict):
            raw_events = ev_body.get("events", [])
            if isinstance(raw_events, list):
                events = [
                    {
                        "sequence": e.get("sequence"),
                        "type": e.get("event_type") or e.get("type"),
                        "summary": _cap(str(e.get("payload") or e.get("data") or ""), 240),
                    }
                    for e in raw_events[-8:]
                    if isinstance(e, dict)
                ]
        job_dict = job if isinstance(job, dict) else {}
        job_state = job_dict.get("state") or "unknown"
        model = job_dict.get("model")
        return _ok(
            summary=f"Curator job {jid} is {job_state} (model={model}).",
            job_id=jid,
            title=job_dict.get("title"),
            state=job_state,
            model=model,
            worktree=job_dict.get("worktree"),
            session_id=job_dict.get("session_id"),
            attempts=job_dict.get("attempts"),
            queued_reason=job_dict.get("queued_reason"),
            wait_reason=job_dict.get("wait_reason"),
            rejection_reason=job_dict.get("rejection_reason"),
            landing=job_dict.get("landing"),
            review=job_dict.get("review"),
            ai_issues=job_dict.get("ai_issues"),
            recent_events=events,
            delegated_from=source,
        )

    if op == "events":
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest events needs a valid 'job_id'.", delegated_from=source)
        capped_limit = max(1, min(int(limit or 25), 100))
        seq_after = max(0, int(after or 0))
        try:
            ev_status, ev_body = await _curator_http(
                "GET", f"/api/jobs/{quote(jid, safe='')}/events?after={seq_after}&hide_heartbeats=true"
            )
        except Exception as exc:
            return _failed(f"Curator events request failed: {exc}", delegated_from=source)
        if ev_status >= 400:
            return _failed(f"Curator returned HTTP {ev_status}: {ev_body}", delegated_from=source)
        raw_events = ev_body.get("events", []) if isinstance(ev_body, dict) else []
        compact_events = [
            {
                "sequence": e.get("sequence"),
                "type": e.get("event_type") or e.get("type"),
                "created_at": e.get("created_at"),
                "summary": _cap(str(e.get("payload") or e.get("data") or ""), 320),
            }
            for e in raw_events[-capped_limit:]
            if isinstance(e, dict)
        ]
        return _ok(
            summary=f"Fetched {len(compact_events)} non-heartbeat events for Curator job {jid}.",
            job_id=jid,
            events=compact_events,
            count=len(compact_events),
            delegated_from=source,
        )

    if op == "review":
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest review needs a valid 'job_id'.", delegated_from=source)
        try:
            j_status, job = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}")
            if j_status >= 400:
                return _failed(f"Curator returned HTTP {j_status}: {job}", delegated_from=source)
            c_status, c_body = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}/comments")
            d_status, d_body = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}/diff")
        except Exception as exc:
            return _failed(f"Curator review request failed: {exc}", delegated_from=source)
        job_dict = job if isinstance(job, dict) else {}
        comments = c_body.get("comments", []) if (c_status < 400 and isinstance(c_body, dict)) else []
        diff_files = d_body.get("files", []) if (d_status < 400 and isinstance(d_body, dict)) else []
        return _ok(
            summary=f"Review snapshot for Curator job {jid} (state={job_dict.get('state')}, {len(diff_files)} files, {len(comments)} comments).",
            job_id=jid,
            title=job_dict.get("title"),
            state=job_dict.get("state"),
            review=job_dict.get("review"),
            ai_issues=job_dict.get("ai_issues"),
            landing=job_dict.get("landing"),
            rejection_reason=job_dict.get("rejection_reason"),
            comments=comments[:20],
            diff_files=diff_files[:40],
            delegated_from=source,
        )

    if op == "message":
        if not _is_admin(creds):
            return _refused("Only an admin may send steering messages to a Curator job.", delegated_from=source)
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest message needs a valid 'job_id'.", delegated_from=source)
        msg_text = str(text or brief or "").strip()
        if not msg_text:
            return _failed("DelegateCuratorRequest message needs 'text'.", delegated_from=source)
        privacy_block = curator_privacy_refusal(msg_text)
        if privacy_block:
            return _refused(privacy_block, delegated_from=source)
        mode_delivery = str(delivery or "queue").strip().lower()
        if mode_delivery not in ("queue", "steer"):
            mode_delivery = "queue"
        target_session = str(session_id or "").strip()
        target_cwd = _normalize_curator_worktree(worktree) if worktree else None
        if not target_session or not target_cwd:
            try:
                j_status, job = await _curator_http("GET", f"/api/jobs/{quote(jid, safe='')}")
                if j_status < 400 and isinstance(job, dict):
                    target_session = target_session or str(job.get("session_id") or "")
                    target_cwd = target_cwd or str(job.get("worktree") or "")
            except Exception as exc:
                return _failed(f"Could not inspect Curator job {jid}: {exc}", delegated_from=source)
        reminder_payload: dict[str, Any] = {
            "text": msg_text,
            "delivery": mode_delivery,
            "description": f"Jarvis {source} guidance from {caller}"[:120],
        }
        if target_session:
            reminder_payload["session_id"] = target_session
        if target_cwd:
            reminder_payload["cwd"] = target_cwd
        try:
            r_status, r_body = await _curator_http(
                "POST", f"/api/jobs/{quote(jid, safe='')}/reminders", payload=reminder_payload
            )
        except Exception as exc:
            return _failed(f"Could not send message to Curator job {jid}: {exc}", delegated_from=source)
        if r_status >= 400:
            return _failed(f"Curator rejected message (HTTP {r_status}): {r_body}", delegated_from=source)
        return _ok(
            summary=f"Sent {mode_delivery} message to Curator job {jid}.",
            job_id=jid,
            delivery=mode_delivery,
            reminder=r_body if isinstance(r_body, dict) else {},
            delegated_from=source,
        )

    if op == "cancel":
        if not _is_admin(creds):
            return _refused("Only an admin may cancel a Curator job.", delegated_from=source)
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest cancel needs a valid 'job_id'.", delegated_from=source)
        cancel_reason = str(reason or text or f"Cancelled via Jarvis {source} by {caller}").strip()[:300]
        try:
            c_status, c_body = await _curator_http(
                "POST", f"/api/jobs/{quote(jid, safe='')}/cancel", payload={"reason": cancel_reason}
            )
        except Exception as exc:
            return _failed(f"Could not cancel Curator job {jid}: {exc}", delegated_from=source)
        if c_status >= 400:
            return _failed(f"Curator rejected cancel (HTTP {c_status}): {c_body}", delegated_from=source)
        return _ok(
            summary=f"Cancelled Curator job {jid}.",
            job_id=jid,
            result=c_body if isinstance(c_body, dict) else {},
            delegated_from=source,
        )

    if op == "continue":
        if not _is_admin(creds):
            return _refused("Only an admin may continue a Curator job.", delegated_from=source)
        if not is_non_private_confirmed:
            return _refused(
                "Curator refused: set is_non_private_confirmed=true only after confirming "
                "the follow-up brief contains zero private, personal, household, or secret data.",
                delegated_from=source,
            )
        jid = _valid_job_id()
        if not jid:
            return _failed("DelegateCuratorRequest continue needs a valid 'job_id'.", delegated_from=source)
        follow_brief = str(brief or text or "").strip()
        if not follow_brief:
            return _failed("DelegateCuratorRequest continue needs a 'brief'.", delegated_from=source)
        privacy_block = curator_privacy_refusal(follow_brief)
        if privacy_block:
            return _refused(privacy_block, delegated_from=source)
        try:
            c_status, c_body = await _curator_http(
                "POST",
                f"/api/jobs/{quote(jid, safe='')}/continue",
                payload={"brief": follow_brief, "requested_by": f"jarvis:{caller}"[:64]},
            )
        except Exception as exc:
            return _failed(f"Could not continue Curator job {jid}: {exc}", delegated_from=source)
        if c_status >= 400:
            return _failed(f"Curator rejected continue (HTTP {c_status}): {c_body}", delegated_from=source)
        new_id = c_body.get("job_id") or c_body.get("id") if isinstance(c_body, dict) else None
        return _ok(
            summary=f"Continued Curator job {jid} as {new_id or jid}.",
            job_id=new_id or jid,
            continues_job_id=jid,
            state=c_body.get("state") if isinstance(c_body, dict) else "queued",
            delegated_from=source,
        )

    # op == "submit": strict admin + privacy + worktree gates.
    if not _is_admin(creds):
        return _refused(
            "Only an admin may submit jobs to Alpaca Curator.",
            delegated_from=source,
        )
    if not is_non_private_confirmed:
        return _refused(
            "Curator refused: set is_non_private_confirmed=true only after confirming "
            "the brief contains zero private, personal, household, or secret data.",
            delegated_from=source,
        )
    brief_text = str(brief or "").strip()
    if not brief_text:
        return _failed("DelegateCuratorRequest submit needs a 'brief'.", delegated_from=source)

    broker_lease: dict[str, Any] = {}
    resolved_worktree_raw = worktree
    if workspace_id:
        allowed, ws_reason, ws_meta = await _workspace_curator_check(str(workspace_id), creds)
        if not allowed:
            return _refused(ws_reason, workspace_id=workspace_id, delegated_from=source)
        ws_obj = ws_meta.get("workspace") or {}
        broker_lease = ws_meta.get("lease") or {}
        if not str(resolved_worktree_raw or "").strip():
            resolved_worktree_raw = str(ws_obj.get("curator_worktree") or ws_obj.get("id") or "")

    norm_wt = _normalize_curator_worktree(resolved_worktree_raw)
    if norm_wt is None:
        return _refused(
            f"Curator refused: worktree must be a single name under {CURATOR_WORKTREE_PREFIX}.",
            delegated_from=source,
        )
    privacy_block = curator_privacy_refusal(brief_text, norm_wt)
    if privacy_block:
        return _refused(privacy_block, delegated_from=source)

    final_brief = brief_text
    if broker_lease.get("token") and workspace_id:
        import os

        broker_base = (
            os.environ.get("CURATOR_BROKER_PUBLIC_URL")
            or os.environ.get("GATEWAY_EXTERNAL_URL")
            or "http://192.168.2.205:11435"
        ).rstrip("/")
        ws_slug = quote(str(broker_lease.get("workspace_id") or workspace_id), safe="")
        final_brief = (
            f"{brief_text}\n\n"
            "## Workspace Zero-Secret Auth-Broker\n"
            f"- Base URL: `{broker_base}/api/curator-broker/{ws_slug}`\n"
            f"- Lease ID: `{broker_lease.get('lease_id')}` (expires `{broker_lease.get('expires_at')}`)\n"
            f"- Header: `Authorization: Bearer {broker_lease.get('token')}`\n"
            "- Endpoints: `GET /status`, `POST /tests` (`{\"runner\":\"pytest|ruff|vitest\",\"targets\":[]}`), "
            "`POST /git/push` (`{\"branch\":\"feature/...\"}`). Workspace secrets stay server-side and are never exposed.\n"
        )

    job_kind = str(kind or "backend_agentic").strip()
    if job_kind not in _CURATOR_KINDS:
        job_kind = "backend_agentic"
    try:
        prio = max(1, min(int(priority), 9))
    except (TypeError, ValueError):
        prio = 2

    req_body: dict[str, Any] = {
        "worktree": norm_wt,
        "brief": final_brief,
        "kind": job_kind,
        "lane": 2,
        "priority": prio,
        "privacy": "dev",
        "requested_by": f"jarvis:{caller}"[:64],
    }
    clean_title = str(title or "").strip()[:120]
    if clean_title:
        req_body["title"] = clean_title
    clean_harness = str(harness or "").strip().lower()
    if not clean_harness:
        # No harness requested: default to a free model so free models stay first
        # as the brief requires. opencode is the first free harness.
        clean_harness = "opencode"
    if clean_harness not in _CURATOR_HARNESSES:
        return _refused(
            f"Unknown harness '{harness}'. Expected one of {sorted(_CURATOR_HARNESSES)}.",
            delegated_from=source,
        )
    # Free models stay first: opencode and pi are always available. Subscription
    # harnesses (claude-code, codex, antigravity) only work when explicitly
    # switched on via CURATOR_SUBSCRIPTION_HARNESSES_ENABLED.
    if clean_harness in _CURATOR_SUBSCRIPTION_HARNESSES:
        enabled = _subscription_harnesses_enabled()
        if clean_harness not in enabled:
            return _refused(
                f"Curator refused: harness '{harness}' uses a subscription and is not "
                f"switched on. Set {_CURATOR_SUBSCRIPTION_HARNESSES_ENV} to enable it "
                f"(free harnesses {sorted(_CURATOR_FREE_HARNESSES)} need no flag).",
                delegated_from=source,
            )
    req_body["harness"] = clean_harness

    # Prior session history for the submitting harness, so the job can move
    # between harnesses and keep its history. Never added to the submit payload:
    # Curator's API contract is not widened here.
    prior_names: list[str] = []
    if clean_harness in _CURATOR_HARNESSES:
        try:
            prior_names = sorted(
                name
                for name in read_harness_sessions(clean_harness)
                if name != "INDEX"
            )[:10]
        except Exception:  # history is a convenience, never a hard gate
            log.debug("[harness_bridge] prior session history unavailable", exc_info=True)
            prior_names = []
    try:
        with delegation_context(source):
            status, body = await _curator_http("POST", "/api/jobs", payload=req_body)
    except Exception as exc:
        log.warning("[harness_bridge] Curator delegation failed: %s", exc)
        return _failed(f"Could not submit job to Curator: {exc}", delegated_from=source)
    if status >= 400:
        return _failed(f"Curator rejected job (HTTP {status}): {body}", delegated_from=source)

    submitted_id = body.get("job_id") or body.get("id") if isinstance(body, dict) else None
    return _ok(
        summary=(
            f"Submitted non-private Curator job {submitted_id} ({job_kind}) in {norm_wt}."
            + (f" {len(prior_names)} prior session(s) for {clean_harness} kept in view." if prior_names else "")
        ),
        job_id=submitted_id,
        state=body.get("state") if isinstance(body, dict) else "requested",
        jobs_ahead=body.get("jobs_ahead") if isinstance(body, dict) else None,
        worktree=norm_wt,
        workspace_id=workspace_id,
        broker_lease_id=broker_lease.get("lease_id"),
        privacy="dev",
        harness=clean_harness or None,
        prior_session_count=len(prior_names),
        prior_sessions=prior_names,
        delegated_from=source,
    )


#: Keep fire-and-forget workspace turns alive until they finish.
_BACKGROUND_TASKS: set[asyncio.Task] = set()
