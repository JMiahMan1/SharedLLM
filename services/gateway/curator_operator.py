"""Curator Operator: model-agnostic orchestration backend for the Curator UI chat.

The operator is a persistent chat backed by a live model (chosen dynamically
from whatever the household's model runtime actually serves) plus a tool
schema over the Curator jobs/workspaces surface (see
``docs/CURATOR_UI_WORKSPACES_PLAN.md``, orchestrator pilot slice). Design rules:

- Model selection is never hardcoded. Eligible models are discovered from the
  live runtime (local model server catalog + cloud providers the household has
  explicitly enabled), filtered by capability/context/health/privacy, ranked
  local-first, and resolved per session with a documented fallback chain.
- Risky actions (review decisions, merge/push, cancel, capacity and model
  policy changes) require an explicit human confirmation record before the
  tool runs; read-only/draft/create actions run automatically once policy is
  verified.
- Every tool call, confirmation decision and model resolution is audited via
  ``services.common.audit`` and emitted to evaluation hooks so routing and
  tool results can be evaluated offline.

No secrets, model IDs or server-specific hostnames appear in this module:
providers, keys and catalogs all come from Identity settings at runtime.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import secrets
import time
import urllib.parse
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from typing import Any

from services.common import audit as audit_mod
from services.gateway import curator_lessons as _lessons
from services.gateway import harness_bridge as _bridge
from services.gateway import llm_providers, workspace_api

log = logging.getLogger(__name__)

# --------------------------------------------------------------------------- #
# Seams (tests monkeypatch these; production uses the shared clients)
# --------------------------------------------------------------------------- #


async def _http_json(
    method: str,
    url: str,
    *,
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, Any], float]:
    """One JSON round-trip. Returns (status, body, latency_ms)."""
    import aiohttp

    from services.gateway.main import shared_http_client

    started = time.monotonic()
    async with (
        shared_http_client() as client,
        client.request(
            method,
            url,
            json=payload,
            headers=headers or {},
            timeout=aiohttp.ClientTimeout(total=timeout),
        ) as resp,
    ):
        try:
            body = await resp.json(content_type=None)
        except Exception:
            body = {"raw": (await resp.text())[:500]}
        latency_ms = (time.monotonic() - started) * 1000.0
        return resp.status, body if isinstance(body, dict) else {"detail": body}, latency_ms


def _redis():
    """Redis connection seam (patchable in tests via gateway_cache.get_redis)."""
    from services.gateway import cache as gateway_cache

    return gateway_cache.get_redis()


def _to_thread(fn, *args, **kwargs):
    return asyncio.to_thread(fn, *args, **kwargs)


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #


class OperatorError(Exception):
    """Operator request the caller can fix (mapped to HTTP 400 by routes)."""


class ConfirmationRequired(Exception):
    """Tool needs an approved human confirmation; carries the pending record."""

    def __init__(self, confirmation: dict[str, Any]):
        super().__init__(f"confirmation required for {confirmation.get('tool_name', '')}")
        self.confirmation = confirmation


class AllModelsFailedError(Exception):
    """Every eligible model candidate failed; message lists what was tried."""


# --------------------------------------------------------------------------- #
# Small value helpers
# --------------------------------------------------------------------------- #


def _truthy(raw: Any) -> bool:
    if isinstance(raw, bool):
        return raw
    return str(raw or "").strip().lower() in {"1", "true", "yes", "on"}


def _int_value(raw: Any, default: int = 0) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _parse_order(raw: Any) -> list[str]:
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return [part.strip() for part in str(raw or "").split(",") if part.strip()]


# --------------------------------------------------------------------------- #
# Evaluation hooks (offline evaluation of routing / tool results)
# --------------------------------------------------------------------------- #

EVAL_HOOKS: dict[str, list[Callable[[dict[str, Any]], Any]]] = {}
_EVAL_TASKS: set[asyncio.Task] = set()


def register_eval_hook(kind: str, fn: Callable[[dict[str, Any]], Any]) -> None:
    """Register ``fn`` for evaluation events of ``kind`` (never raises)."""
    EVAL_HOOKS.setdefault(kind, []).append(fn)


def _emit_evaluation(kind: str, payload: dict[str, Any]) -> None:
    """Fire evaluation hooks; a broken hook must never break the operator."""
    for fn in list(EVAL_HOOKS.get(kind, [])):
        try:
            result = fn(payload)
            if asyncio.iscoroutine(result):
                task = asyncio.ensure_future(result)
                _EVAL_TASKS.add(task)
                task.add_done_callback(_EVAL_TASKS.discard)
        except Exception:  # pragma: no cover - defensive
            log.debug("eval hook for %s failed", kind, exc_info=True)


# --------------------------------------------------------------------------- #
# Model candidates: dynamic discovery, filtering, ranking
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ModelCandidate:
    """One discoverable model as the live runtime reported it."""

    name: str
    provider: str  # "local" or a cloud provider key from llm_providers
    privacy: str  # "local" | "remote"
    context_window: int = 0  # 0 = unknown
    tool_calling: bool = False
    health: str = "unknown"  # "ready" | "unreachable" | "unknown"
    latency_ms: float = 0.0
    source: str = ""


def _local_catalog_url(settings: dict[str, Any]) -> str:
    return str(settings.get("llm_local_url", "") or "").strip().rstrip("/")


def _cloud_models_url(settings: dict[str, Any], provider_name: str) -> str:
    """Chat-completions /models URL for a cloud provider (catalog only)."""
    base = llm_providers._cloud_base_url(settings, provider_name)
    return base.rsplit("/chat/completions", 1)[0].rstrip("/") + "/models"


def _context_from_show(show_body: dict[str, Any]) -> int:
    """Largest *.context_length value in an /api/show body (0 when unknown)."""
    best = 0
    info = show_body.get("model_info")
    if isinstance(info, dict):
        for key, value in info.items():
            if isinstance(key, str) and key.endswith(".context_length"):
                number = _int_value(value, 0)
                best = max(best, number)
    return best


def _tools_from_show(show_body: dict[str, Any]) -> bool:
    capabilities = show_body.get("capabilities")
    if isinstance(capabilities, dict):
        return bool(capabilities.get("tools"))
    if isinstance(capabilities, list):
        return "tools" in capabilities
    return False


async def _discover_local(settings: dict[str, Any]) -> list[ModelCandidate]:
    base = _local_catalog_url(settings)
    if not base:
        return []
    try:
        status, body, latency = await _http_json("GET", f"{base}/api/tags", timeout=8.0)
    except Exception:
        return []
    if status != 200:
        return []
    models = body.get("models") if isinstance(body, dict) else None
    if not isinstance(models, list):
        return []
    candidates: list[ModelCandidate] = []
    for entry in models:
        name = str(entry.get("name") or entry.get("model") or "") if isinstance(entry, dict) else ""
        name = name.strip()
        if not name:
            continue
        context_window = 0
        tool_calling = False
        health = "unknown"
        probe_latency = 0.0
        try:
            show_status, show_body, show_latency = await _http_json("POST", f"{base}/api/show", payload={"name": name}, timeout=8.0)
            probe_latency = show_latency
            if show_status == 200:
                context_window = _context_from_show(show_body)
                tool_calling = _tools_from_show(show_body)
                health = "ready"
        except Exception:
            pass
        candidates.append(
            ModelCandidate(
                name=name,
                provider="local",
                privacy="local",
                context_window=context_window,
                tool_calling=tool_calling,
                health=health,
                latency_ms=round(probe_latency or latency, 1),
                source="local_catalog",
            )
        )
    return candidates


async def _discover_cloud(settings: dict[str, Any], provider_name: str) -> list[ModelCandidate]:
    """Models a cloud provider lists, only when the household enabled it with a key."""
    api_key = llm_providers.api_key_for_provider(settings, provider_name)
    if not api_key:
        return []
    url = _cloud_models_url(settings, provider_name)
    try:
        status, body, latency = await _http_json("GET", url, headers={"Authorization": f"Bearer {api_key}"}, timeout=10.0)
    except Exception:
        return []
    if status != 200:
        return []
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        return []
    ctx = llm_providers.cloud_max_ctx(settings, provider_name)
    candidates: list[ModelCandidate] = []
    for entry in data:
        name = str(entry.get("id") or "") if isinstance(entry, dict) else ""
        name = name.strip()
        if not name:
            continue
        candidates.append(
            ModelCandidate(
                name=name,
                provider=provider_name,
                privacy="remote",
                context_window=ctx,
                tool_calling=True,  # catalog-level assumption: cloud chat endpoints accept tool calls
                health="ready",
                latency_ms=round(latency, 1),
                source=f"cloud_catalog:{provider_name}",
            )
        )
    return candidates


async def discover_models(settings: dict[str, Any], *, allow_remote: bool = False) -> list[ModelCandidate]:
    """Live model discovery: the local runtime catalog plus enabled cloud catalogs.

    Nothing here is hardcoded: the local URL comes from the ``llm_local_url``
    setting and cloud providers from ``llm_providers``' own provider table,
    each gated by the remote policy and a configured API key.
    """
    local = await _discover_local(settings)
    candidates = list(local)
    if allow_remote:
        providers = sorted(llm_providers.CLOUD_PROVIDER_DEFAULT_URLS)
        cloud_results = await asyncio.gather(*(_discover_cloud(settings, name) for name in providers), return_exceptions=True)
        for res in cloud_results:
            if isinstance(res, list):
                candidates.extend(res)
    return candidates


# --------------------------------------------------------------------------- #
# Policy: admin settings + human-confirmed runtime overrides
# --------------------------------------------------------------------------- #

POLICY_REDIS_KEY = "curator_operator:policy"
POLICY_FIELDS = ("default_model", "model_order", "allow_remote", "min_context", "require_confirmation", "max_parallel_jobs")


async def load_runtime_policy() -> dict[str, Any]:
    """Human-confirmed policy overrides stored by the operator's confirmed tools."""
    try:
        raw = await _to_thread(_redis().hgetall, POLICY_REDIS_KEY)
        data = raw if isinstance(raw, dict) else {}
    except Exception:
        return {}
    policy: dict[str, Any] = {}
    for key in POLICY_FIELDS:
        value = data.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, bytes):
            value = value.decode()
        policy[key] = value
    return policy


async def update_runtime_policy(**updates: Any) -> dict[str, Any]:
    """Merge ``updates`` into the runtime policy store (confirmed tools only)."""
    clean = {key: str(value) for key, value in updates.items() if key in POLICY_FIELDS and value is not None}
    if clean:
        try:
            await _to_thread(_redis().hset, POLICY_REDIS_KEY, mapping=clean)
        except Exception:  # pragma: no cover - policy store best effort
            log.warning("curator operator policy store write failed", exc_info=True)
    return await load_runtime_policy()


def effective_policy(settings: dict[str, Any], runtime_policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pure merge: admin settings as base, runtime overrides (human-confirmed) on top."""
    overrides = runtime_policy or {}
    policy: dict[str, Any] = {
        "default_model": str(settings.get("curator_operator_default_model", "") or "").strip(),
        "model_order": _parse_order(settings.get("curator_operator_model_order", "")),
        "allow_remote": _truthy(settings.get("curator_operator_allow_remote", False)),
        "min_context": max(0, _int_value(settings.get("curator_operator_min_context", 0))),
        "require_confirmation": _parse_order(settings.get("curator_operator_require_confirmation", "")),
        "max_parallel_jobs": max(1, _int_value(settings.get("curator_operator_max_parallel_jobs", 2), 2)),
    }
    for key, value in overrides.items():
        if value in (None, ""):
            continue
        if key == "allow_remote":
            policy[key] = _truthy(value)
        elif key in ("min_context", "max_parallel_jobs"):
            policy[key] = max(0, _int_value(value))
        elif key in ("model_order", "require_confirmation"):
            policy[key] = _parse_order(value)
        else:
            policy[key] = str(value).strip()
    return policy


# --------------------------------------------------------------------------- #
# Selection: filter, rank, chain (pure functions, fully unit-testable)
# --------------------------------------------------------------------------- #


def filter_eligible(
    candidates: list[ModelCandidate],
    *,
    min_context: int = 0,
    require_tool_calling: bool = True,
    allow_remote: bool = True,
) -> list[ModelCandidate]:
    """Capability/context/health/privacy filter for operator chat models."""
    eligible: list[ModelCandidate] = []
    for cand in candidates:
        if require_tool_calling and not cand.tool_calling:
            continue
        if not allow_remote and cand.privacy != "local":
            continue
        if min_context > 0 and 0 < cand.context_window < min_context:
            continue
        if cand.health == "unreachable":
            continue
        eligible.append(cand)
    return eligible


def rank_candidates(candidates: list[ModelCandidate], *, order: list[str] | None = None) -> list[ModelCandidate]:
    """Local-first, then admin preference order, context desc, latency asc, name asc."""
    order = order or []

    def order_index(cand: ModelCandidate) -> int:
        try:
            return order.index(cand.name)
        except ValueError:
            return len(order)

    def sort_key(cand: ModelCandidate) -> tuple:
        return (
            0 if cand.privacy == "local" else 1,
            order_index(cand),
            -cand.context_window,
            cand.latency_ms,
            cand.name,
        )

    return sorted(candidates, key=sort_key)


def resolve_model_chain(
    candidates: list[ModelCandidate],
    *,
    session_override: str | None = None,
    admin_default: str | None = None,
    admin_order: list[str] | None = None,
    allow_remote: bool = True,
    min_context: int = 0,
    require_tool_calling: bool = True,
) -> tuple[ModelCandidate | None, list[ModelCandidate], str]:
    """Resolve the primary model plus the full fallback chain.

    Precedence: valid session override > valid admin default > auto rank.
    An override/default that is not in the eligible set is ignored - the chain
    simply falls through to the ranked order and the reason records that.
    """
    eligible = filter_eligible(candidates, min_context=min_context, require_tool_calling=require_tool_calling, allow_remote=allow_remote)
    ranked = rank_candidates(eligible, order=admin_order or [])
    if not ranked:
        return None, [], "no_eligible_models"

    def pick(name: str | None) -> ModelCandidate | None:
        wanted = (name or "").strip()
        if not wanted:
            return None
        for cand in ranked:
            if cand.name == wanted:
                return cand
        return None

    primary = pick(session_override)
    if primary is not None:
        return primary, [primary] + [c for c in ranked if c.name != primary.name], "session_override"
    primary = pick(admin_default)
    if primary is not None:
        return primary, [primary] + [c for c in ranked if c.name != primary.name], "admin_default"
    return ranked[0], ranked, "auto_rank"


# --------------------------------------------------------------------------- #
# Tool schema
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ToolSpec:
    """One operator tool: schema, argument contract and automation policy."""

    name: str
    description: str
    policy: str  # "read_only" | "draft" | "create" | "confirm"
    args: dict[str, str] = field(default_factory=dict)  # arg name -> human description
    required: tuple[str, ...] = ()


TOOL_SCHEMA: dict[str, ToolSpec] = {
    spec.name: spec
    for spec in (
        ToolSpec(
            name="curator.list_jobs",
            description="List Curator jobs (state, kind, model, worktree, priority).",
            policy="read_only",
            args={"limit": "Maximum jobs to return (1-50, default 20)."},
        ),
        ToolSpec(
            name="curator.inspect_job",
            description="Inspect one Curator job in detail, optionally with live status.",
            policy="read_only",
            args={"job_id": "Curator job id.", "include_status": "Also fetch the live status snapshot (default false)."},
            required=("job_id",),
        ),
        ToolSpec(
            name="curator.read_events",
            description="Read a job's event/progress stream.",
            policy="read_only",
            args={"job_id": "Curator job id.", "after": "Only events after this id (default 0).", "limit": "Max events (default 50)."},
            required=("job_id",),
        ),
        ToolSpec(
            name="curator.subscribe_job",
            description="Subscribe the operator session to a job's completion/progress events.",
            policy="create",
            args={"job_id": "Curator job id.", "kind": "Subscription kind (default job_progress)."},
            required=("job_id",),
        ),
        ToolSpec(
            name="curator.create_worktree",
            description="Create a git worktree under the Curator worktree prefix so a job has somewhere to work.",
            policy="create",
            args={"name": "Worktree name (single path segment).", "base_ref": "Optional git ref to branch from (default the default branch)."},
            required=("name",),
        ),
        ToolSpec(
            name="curator.submit_job",
            description="Submit a Curator job (worktree must already exist; brief must be non-private).",
            policy="create",
            args={
                "worktree": "Worktree name (created via curator.create_worktree).",
                "brief": "Full brief text; must be non-private (dev-only content).",
                "kind": "One of backend_agentic, frontend_ui, review, research.",
                "priority": "1 (urgent) .. 9 (background), default 5.",
            },
            required=("worktree", "brief"),
        ),
        ToolSpec(
            name="curator.read_progress",
            description="Read the Workspaces progress artifact for a job (curator/run-<job_id>/progress.md).",
            policy="read_only",
            args={"job_id": "Curator job id."},
            required=("job_id",),
        ),
        ToolSpec(
            name="curator.send_session_message",
            description="Inject a synthetic message into a job's agent session (queue/steer).",
            policy="create",
            args={
                "session_id": "Agent session id in the Curator harness.",
                "worktree": "Worktree name the session runs in (provides the required cwd).",
                "text": "Message text.",
                "delivery": "queue (default) or steer.",
            },
            required=("session_id", "worktree", "text"),
        ),
        ToolSpec(
            name="curator.create_reminder",
            description="Create a reminder tied to the operator session or a job.",
            policy="create",
            args={"text": "Reminder text.", "job_id": "Optional job id to attach it to.", "due_at": "Optional due timestamp (ISO)."},
            required=("text",),
        ),
        ToolSpec(
            name="workspace.update_todo",
            description="Write the TODO.md artifact of a job's workspace (conflict-checked write).",
            policy="draft",
            args={
                "job_id": "Curator job id (workspace curator/run-<job_id>).",
                "content": "Full new TODO.md content.",
                "expected_sha256": "Optional sha256 of the current file for conflict detection.",
            },
            required=("job_id", "content"),
        ),
        ToolSpec(
            name="workspace.write_progress",
            description="Write the progress.md artifact of a job's workspace (conflict-checked write).",
            policy="draft",
            args={
                "job_id": "Curator job id (workspace curator/run-<job_id>).",
                "content": "Full new progress.md content.",
                "expected_sha256": "Optional sha256 of the current file for conflict detection.",
            },
            required=("job_id", "content"),
        ),
        ToolSpec(
            name="curator.draft_review",
            description="Draft a review/summary for a job from its record and events. Never posts anything.",
            policy="draft",
            args={"job_id": "Curator job id.", "summary": "Operator-written summary text to attach to the draft."},
            required=("job_id",),
        ),
        ToolSpec(
            name="curator.review_decision",
            description="Accept or reject a finished job's deliverable. HUMAN CONFIRMATION REQUIRED.",
            policy="confirm",
            args={"job_id": "Curator job id.", "decision": "accept or reject.", "note": "Optional review note."},
            required=("job_id", "decision"),
        ),
        ToolSpec(
            name="curator.merge_push",
            description="Push a workspace's leased branch via the broker. HUMAN CONFIRMATION REQUIRED.",
            policy="confirm",
            args={"workspace_id": "Workspace id (dev privacy).", "branch": "Branch to push.", "remote": "Remote name (default origin)."},
            required=("workspace_id", "branch"),
        ),
        ToolSpec(
            name="curator.cancel_job",
            description="Cancel a running Curator job. HUMAN CONFIRMATION REQUIRED.",
            policy="confirm",
            args={"job_id": "Curator job id."},
            required=("job_id",),
        ),
        ToolSpec(
            name="curator.capacity_change",
            description="Change the operator's job concurrency policy. HUMAN CONFIRMATION REQUIRED.",
            policy="confirm",
            args={"max_parallel_jobs": "New maximum parallel jobs (>= 1)."},
            required=("max_parallel_jobs",),
        ),
        ToolSpec(
            name="curator.model_policy_change",
            description="Change operator model policy (default/order/remote/min context/confirmation list). HUMAN CONFIRMATION REQUIRED.",
            policy="confirm",
            args={
                "default_model": "Model name exactly as listed by the live catalog (optional).",
                "model_order": "Comma-separated preference order (optional).",
                "allow_remote": "true/false - may the operator use remote providers (optional).",
                "min_context": "Minimum context window (optional).",
                "require_confirmation": "Comma-separated extra tools to gate (optional).",
            },
        ),
        ToolSpec(
            name="curator.record_lesson",
            description="Record a review miss as a lesson (idempotent). Lessons feed later briefs and Raven recall.",
            policy="draft",
            args={
                "job_id": "Job id the miss came from.",
                "miss": "What was missed (concrete).",
                "lesson": "Actionable lesson to apply in later briefs.",
                "source": "Origin of the lesson (e.g. review, post-merge, operator).",
                "workspace_id": "Workspace id (optional).",
                "evidence": "Short evidence/proof the miss happened (optional).",
                "severity": "info|warning|error (default error).",
                "merged": "true if the missed work was merged (enables repair tracking).",
            },
            required=("job_id", "miss", "lesson", "source"),
        ),
        ToolSpec(
            name="curator.list_lessons",
            description="List recorded review-miss lessons (open and proven).",
            policy="read_only",
            args={"limit": "Max lessons to return (1-50, default 20)."},
        ),
        ToolSpec(
            name="curator.lessons_for_brief",
            description="Render recorded lessons as a brief section for later jobs.",
            policy="read_only",
            args={"max_items": "Max lessons to include (1-20, default 10)."},
        ),
        ToolSpec(
            name="curator.list_repair_candidates",
            description="List merged review-miss lessons that still need repair (open repair, no proof). Used by the idle look-back to pick what to repair next.",
            policy="read_only",
            args={"max_items": "Max candidates to return (1-50, default 20)."},
        ),
        ToolSpec(
            name="curator.mark_repair_proven",
            description="Mark a review-miss lesson as repaired. Requires proof: a failing-before test, its evidence, and the repair commit. Never marks proven without that proof.",
            policy="draft",
            args={
                "lesson_id": "Lesson id to mark repaired.",
                "failing_test": "Test name/command that failed before the fix.",
                "failing_test_evidence": "Output/log proving it failed before the fix.",
                "repair_commit": "Commit that fixed the miss.",
                "repair_job_id": "Curator job id that performed the repair (optional).",
                "notes": "Short note (optional).",
            },
            required=("lesson_id", "failing_test", "failing_test_evidence", "repair_commit"),
        ),
    )
}

TOOL_NAMES: frozenset[str] = frozenset(TOOL_SCHEMA)

# Human-confirmation gates (plan Decision 4): review accept/reject, merge/push,
# deploy, cancel, capacity changes, model policy changes.
CONFIRM_TOOLS: frozenset[str] = frozenset(spec.name for spec in TOOL_SCHEMA.values() if spec.policy == "confirm")


def tool_policy(tool_name: str, settings: dict[str, Any], runtime_policy: dict[str, Any] | None = None) -> str:
    """Effective policy for a tool: spec class, plus admin/runtime extra gates."""
    spec = TOOL_SCHEMA.get(tool_name)
    if spec is None:
        return "unknown"
    extra = set(effective_policy(settings, runtime_policy).get("require_confirmation") or [])
    if tool_name in CONFIRM_TOOLS or tool_name in extra:
        return "confirm"
    return spec.policy


# --------------------------------------------------------------------------- #
# Audit + hashing helpers
# --------------------------------------------------------------------------- #


def args_hash(args: dict[str, Any]) -> str:
    """Stable sha256 over the canonical JSON of the arguments."""
    canonical = json.dumps(args, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _audit(event: str, **fields: Any) -> None:
    try:
        audit_mod.audit(event, user=fields.pop("user", None) or "system", origin="gateway", service="curator_operator", **fields)
    except Exception:  # pragma: no cover - audit must never raise
        log.debug("audit failed for %s", event, exc_info=True)


def _redact_args(args: dict[str, Any]) -> dict[str, Any]:
    """Audit-safe argument view: long text fields collapse to a length stub."""
    safe: dict[str, Any] = {}
    for key, value in (args or {}).items():
        if isinstance(value, str) and len(value) > 120:
            safe[key] = f"<{len(value)} chars>"
        else:
            safe[key] = value
    return safe


# --------------------------------------------------------------------------- #
# Confirmations (human gate records)
# --------------------------------------------------------------------------- #

CONFIRMATION_TTL_S = 24 * 3600
CONFIRMATION_PREFIX = "curator_operator:confirmation:"


def _confirmation_key(confirmation_id: str) -> str:
    return CONFIRMATION_PREFIX + confirmation_id


def _flat_for_redis(record: dict[str, Any]) -> dict[str, Any]:
    return {key: (json.dumps(value, default=str) if isinstance(value, (dict, list)) else value) for key, value in record.items()}


async def create_confirmation(
    tool_name: str,
    args: dict[str, Any],
    *,
    user: str,
    session_id: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """Create a pending human-confirmation record for a risky tool call."""
    if tool_name not in TOOL_SCHEMA:
        raise OperatorError(f"Unknown tool {tool_name!r}.")
    confirmation_id = "cfrm_" + secrets.token_hex(8)
    record = {
        "id": confirmation_id,
        "tool_name": tool_name,
        "args_json": json.dumps(args or {}, sort_keys=True, separators=(",", ":"), default=str),
        "args_sha256": args_hash(args or {}),
        "user": user,
        "session_id": session_id,
        "reason": reason,
        "status": "pending",
        "created_at": time.time(),
    }
    await _to_thread(_redis().hset, _confirmation_key(confirmation_id), mapping=_flat_for_redis(record))
    await _to_thread(_redis().expire, _confirmation_key(confirmation_id), CONFIRMATION_TTL_S)
    _audit(
        "curator_operator.confirmation_created",
        user=user,
        confirmation_id=confirmation_id,
        tool=tool_name,
        session_id=session_id,
        args_sha256=record["args_sha256"],
        reason=reason,
    )
    _emit_evaluation("confirmation_created", dict(record))
    return record


def _record_from_redis(raw: dict[Any, Any] | None) -> dict[str, Any] | None:
    if not raw:
        return None
    record: dict[str, Any] = {}
    for key, value in raw.items():
        name = key.decode() if isinstance(key, bytes) else key
        text = value.decode() if isinstance(value, bytes) else value
        record[str(name)] = text
    return record


async def get_confirmation(confirmation_id: str) -> dict[str, Any] | None:
    try:
        raw = await _to_thread(_redis().hgetall, _confirmation_key(confirmation_id))
    except Exception:
        return None
    return _record_from_redis(raw)


async def list_confirmations(status: str = "") -> list[dict[str, Any]]:
    try:
        keys = await _to_thread(_redis().keys, CONFIRMATION_PREFIX + "*")
    except Exception:
        return []
    out: list[dict[str, Any]] = []
    for key in keys or []:
        name = key.decode() if isinstance(key, bytes) else key
        record = await get_confirmation(str(name)[len(CONFIRMATION_PREFIX) :])
        if not record:
            continue
        if status and record.get("status") != status:
            continue
        out.append(record)
    out.sort(key=lambda rec: str(rec.get("created_at", "")), reverse=True)
    return out


async def decide_confirmation(confirmation_id: str, decision: str, *, decided_by: str, note: str = "") -> dict[str, Any]:
    """Record a human approve/reject decision on a pending confirmation."""
    if decision not in {"approved", "rejected"}:
        raise OperatorError("decision must be 'approved' or 'rejected'.")
    record = await get_confirmation(confirmation_id)
    if not record:
        raise OperatorError(f"Confirmation {confirmation_id} not found (it may have expired).")
    if record.get("status") != "pending":
        raise OperatorError(f"Confirmation {confirmation_id} already decided ({record.get('status')}).")
    record["status"] = decision
    record["decided_at"] = time.time()
    record["decided_by"] = decided_by
    record["decision_note"] = note
    await _to_thread(
        _redis().hset,
        _confirmation_key(confirmation_id),
        mapping={"status": decision, "decided_at": record["decided_at"], "decided_by": decided_by, "decision_note": note},
    )
    _audit(
        "curator_operator.confirmation_decided",
        user=decided_by,
        confirmation_id=confirmation_id,
        tool=record.get("tool_name", ""),
        decision=decision,
        note=note,
    )
    _emit_evaluation("confirmation_decision", {"confirmation_id": confirmation_id, "decision": decision, "tool": record.get("tool_name", "")})
    return record


async def _check_confirmation(tool_name: str, args: dict[str, Any], *, user: str, policy: str) -> str:
    """Validate the confirmation gate for a confirm-policy tool call."""
    if policy != "confirm":
        return ""
    confirmation_id = str(args.get("confirmation_id", "") or "").strip()
    args_without = {k: v for k, v in args.items() if k != "confirmation_id"}
    if not confirmation_id:
        pending = await create_confirmation(tool_name, args_without, user=user)
        raise ConfirmationRequired(pending)
    record = await get_confirmation(confirmation_id)
    if not record:
        raise OperatorError(f"Confirmation {confirmation_id} not found or expired; create a new one.")
    if record.get("tool_name") != tool_name:
        raise OperatorError("Confirmation does not belong to this tool.")
    if not hmac.compare_digest(str(record.get("args_sha256", "")), args_hash(args_without)):
        raise OperatorError("Confirmation arguments do not match the recorded ones; create a new confirmation.")
    if record.get("status") != "approved":
        pending = dict(record)
        pending["args"] = args_without
        raise ConfirmationRequired(pending)
    return confirmation_id


# --------------------------------------------------------------------------- #
# Chat store (sessions + messages)
# --------------------------------------------------------------------------- #

SESSIONS_KEY = "curator_operator:sessions"
SESSION_PREFIX = "curator_operator:session:"
MESSAGES_PREFIX = "curator_operator:messages:"
STORE_TTL_S = 30 * 24 * 3600
MESSAGES_MAX = 500


def _session_key(session_id: str) -> str:
    return SESSION_PREFIX + session_id


def _messages_key(session_id: str) -> str:
    return MESSAGES_PREFIX + session_id


async def create_session(*, user: str, title: str = "") -> dict[str, Any]:
    session_id = "cops_" + secrets.token_hex(8)
    now = time.time()
    record = {"id": session_id, "title": title or "Curator operator", "created_by": user, "created_at": now}
    await _to_thread(_redis().hset, _session_key(session_id), mapping=_flat_for_redis(record))
    await _to_thread(_redis().zadd, SESSIONS_KEY, {session_id: now})
    await _to_thread(_redis().expire, _session_key(session_id), STORE_TTL_S)
    _audit("curator_operator.session_created", user=user, session_id=session_id)
    return record


async def get_session(session_id: str) -> dict[str, Any] | None:
    try:
        raw = await _to_thread(_redis().hgetall, _session_key(session_id))
    except Exception:
        return None
    return _record_from_redis(raw)


async def list_sessions(limit: int = 50) -> list[dict[str, Any]]:
    try:
        ids = await _to_thread(_redis().zrevrange, SESSIONS_KEY, 0, max(0, limit - 1))
    except Exception:
        return []
    out = []
    for raw_id in ids or []:
        sid = raw_id.decode() if isinstance(raw_id, bytes) else raw_id
        record = await get_session(str(sid))
        if record:
            out.append(record)
    return out


async def latest_session() -> dict[str, Any] | None:
    sessions = await list_sessions(limit=1)
    return sessions[0] if sessions else None


async def set_session_model_override(session_id: str, model: str, provider: str) -> dict[str, Any]:
    """Bind a per-session model override; must exist and be non-empty."""
    model = str(model or "").strip()
    provider = str(provider or "").strip() or "local"
    if not model:
        raise OperatorError("model is required for an override.")
    if not await get_session(session_id):
        raise OperatorError(f"Session {session_id} not found.")
    await _to_thread(_redis().hset, _session_key(session_id), mapping={"model_override": model, "provider_override": provider})
    _audit("curator_operator.session_model_override", session_id=session_id, model=model, provider=provider)
    record = await get_session(session_id)
    return record or {}


async def session_model_override(session_id: str) -> tuple[str, str]:
    record = await get_session(session_id)
    if not record:
        return "", ""
    return str(record.get("model_override") or ""), str(record.get("provider_override") or "")


async def append_message(
    session_id: str,
    role: str,
    content: str,
    *,
    delivery: str = "queue",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Append one chat message (durable, capped, TTL'd)."""
    message = {
        "id": "msg_" + secrets.token_hex(8),
        "session_id": session_id,
        "role": role,
        "content": content,
        "delivery": delivery if delivery in {"queue", "steer", "follow_up"} else "queue",
        "ts": time.time(),
        "meta": meta or {},
    }
    await _to_thread(_redis().rpush, _messages_key(session_id), json.dumps(message, default=str))
    await _to_thread(_redis().ltrim, _messages_key(session_id), -MESSAGES_MAX, -1)
    await _to_thread(_redis().expire, _messages_key(session_id), STORE_TTL_S)
    return message


async def list_messages(session_id: str, *, limit: int = 50, before_ts: float | None = None) -> list[dict[str, Any]]:
    """Newest-last page of messages, optionally only ones before ``before_ts``."""
    try:
        raws = await _to_thread(_redis().lrange, _messages_key(session_id), -MESSAGES_MAX, -1)
    except Exception:
        return []
    messages: list[dict[str, Any]] = []
    for raw in raws or []:
        text = raw.decode() if isinstance(raw, bytes) else raw
        try:
            message = json.loads(text)
        except Exception:
            continue
        if before_ts is not None and float(message.get("ts", 0)) >= before_ts:
            continue
        messages.append(message)
    return messages[-max(1, limit) :]


# --------------------------------------------------------------------------- #
# Model resolution + turn execution
# --------------------------------------------------------------------------- #


PROMPT_FIT_RESPONSE_RESERVE_TOKENS = 256


def estimate_prompt_tokens(messages: list[dict[str, str]]) -> int:
    """Conservative rough token estimate (no tokenizer dependency).

    Overestimates slightly so a prompt that only borderline-fits on this
    estimate is not sent to a model whose real context is smaller.
    """
    chars = 0
    for msg in messages:
        chars += len(str(msg.get("role") or ""))
        chars += len(str(msg.get("content") or ""))
        chars += 8
    return max(1, (chars + 2) // 3)


def prompt_fits_model(messages: list[dict[str, str]], context_window: int) -> bool:
    """Return True when the prompt fits the model context.

    Unknown context (0 or negative) is treated as compatible so discovery gaps
    do not block a model that may work; known-small contexts are refused.
    """
    if context_window <= 0:
        return True
    return estimate_prompt_tokens(messages) + PROMPT_FIT_RESPONSE_RESERVE_TOKENS <= context_window


async def resolve_models(settings: dict[str, Any], session_id: str = "") -> tuple[ModelCandidate | None, list[ModelCandidate], str]:
    """Discover + select for one session: live list, override, policy, chain."""
    runtime_policy = await load_runtime_policy()
    policy = effective_policy(settings, runtime_policy)
    candidates = await discover_models(settings, allow_remote=bool(policy.get("allow_remote")))
    override = (await session_model_override(session_id))[0] if session_id else ""
    return resolve_model_chain(
        candidates,
        session_override=override,
        admin_default=policy.get("default_model") or None,
        admin_order=policy.get("model_order") or [],
        allow_remote=bool(policy.get("allow_remote")),
        min_context=int(policy.get("min_context") or 0),
    )


def _candidate_log(candidate: ModelCandidate) -> dict[str, Any]:
    data = asdict(candidate)
    data.pop("name", None)
    return data


async def _generate_with_candidate(candidate: ModelCandidate, settings: dict[str, Any], messages: list[dict[str, str]]) -> str:
    """One generation attempt through the existing mission-provider seam."""
    provider_name = "ollama" if candidate.provider == "local" else candidate.provider
    provider = await llm_providers.get_mission_provider(settings, provider_name)
    return await provider.generate(candidate.name, messages)


async def run_turn(session_id: str, *, user: str, settings: dict[str, Any], prompt: str | None = None) -> dict[str, Any]:
    """Resolve the model (with fallback), run one operator turn, log everything."""
    session = await get_session(session_id)
    if not session:
        raise OperatorError(f"Session {session_id} not found.")
    history = await list_messages(session_id, limit=20)
    messages: list[dict[str, str]] = [{"role": str(m.get("role") or "user"), "content": str(m.get("content") or "")} for m in history]
    if prompt:
        await append_message(session_id, "user", prompt)
        messages.append({"role": "user", "content": prompt})
    if not messages:
        raise OperatorError("Nothing to send: provide a prompt.")

    primary, chain, reason = await resolve_models(settings, session_id)
    if primary is None:
        # No eligible models - this is not an error if the operator is still
        # starting up or waiting for models to become available. Mark as 'waiting'
        # rather than 'failed' so the UI shows "working is not stuck".
        _audit(
            "curator_operator.model_resolution",
            user=user,
            session_id=session_id,
            outcome="waiting_for_models",
        )
        _emit_evaluation(
            "model_waiting", {"session_id": session_id, "outcome": "waiting_for_models"}
        )
        return {
            "message": {"role": "assistant", "content": "Waiting for models to become available..."},
            "resolved_model": None,
            "resolved_provider": None,
            "selection_reason": "waiting_for_models",
            "fallbacks": [],
            "waiting": True,
        }
    fallbacks: list[dict[str, Any]] = []
    errors: list[str] = []
    refused_for_fit: set[str] = set()
    for candidate in chain:
        if not prompt_fits_model(messages, candidate.context_window):
            if candidate.name in refused_for_fit:
                continue
            refused_for_fit.add(candidate.name)
            detail = (
                f"prompt does not fit model context ({estimate_prompt_tokens(messages)} tokens estimated, "
                f"context_window={candidate.context_window})"
            )
            errors.append(f"{candidate.provider}/{candidate.name}: {detail}")
            fallbacks.append({"model": candidate.name, "provider": candidate.provider, "error": detail, "reason": "prompt_does_not_fit"})
            _audit(
                "curator_operator.model_refused",
                user=user,
                session_id=session_id,
                refused_model=candidate.name,
                refused_provider=candidate.provider,
                reason="prompt_does_not_fit",
                estimated_prompt_tokens=estimate_prompt_tokens(messages),
                context_window=candidate.context_window,
            )
            _emit_evaluation(
                "model_refused",
                {
                    "session_id": session_id,
                    "refused_model": candidate.name,
                    "provider": candidate.provider,
                    "reason": "prompt_does_not_fit",
                    "estimated_prompt_tokens": estimate_prompt_tokens(messages),
                    "context_window": candidate.context_window,
                },
            )
            continue
        try:
            content = await _generate_with_candidate(candidate, settings, messages)
        except Exception as exc:
            detail = str(exc)[:300]
            errors.append(f"{candidate.provider}/{candidate.name}: {detail}")
            fallbacks.append({"model": candidate.name, "provider": candidate.provider, "error": detail})
            _audit(
                "curator_operator.model_fallback",
                user=user,
                session_id=session_id,
                failed_model=candidate.name,
                failed_provider=candidate.provider,
                error=detail,
            )
            _emit_evaluation(
                "model_fallback", {"session_id": session_id, "failed_model": candidate.name, "provider": candidate.provider, "error": detail}
            )
            continue
        from services.gateway.llm_providers import strip_thinking_blocks

        # Audit the resolution AFTER a candidate actually answered, so the log
        # reflects the model that really served the message (including any
        # fallbacks taken), not just the initially resolved primary.
        _audit(
            "curator_operator.model_resolution",
            user=user,
            session_id=session_id,
            resolved_model=candidate.name,
            resolved_provider=candidate.provider,
            selection_reason=reason,
            chain=[c.name for c in chain],
            chain_detail=[_candidate_log(c) for c in chain],
            fallbacks=[f["model"] for f in fallbacks],
        )
        _emit_evaluation(
            "model_routing",
            {
                "session_id": session_id,
                "resolved_model": candidate.name,
                "resolved_provider": candidate.provider,
                "reason": reason,
                "chain": [c.name for c in chain],
                "fallbacks": [f["model"] for f in fallbacks],
            },
        )

        message = await append_message(
            session_id,
            "assistant",
            strip_thinking_blocks(content or "").strip(),
            meta={
                "resolved_model": candidate.name,
                "resolved_provider": candidate.provider,
                "selection_reason": reason,
                "context_window": candidate.context_window,
                "fallbacks": fallbacks,
            },
        )
        return {
            "message": message,
            "resolved_model": candidate.name,
            "resolved_provider": candidate.provider,
            "selection_reason": reason,
            "fallbacks": fallbacks,
        }

    _audit(
        "curator_operator.model_resolution",
        user=user,
        session_id=session_id,
        outcome="all_models_failed",
        chain=[c.name for c in chain],
        chain_detail=[_candidate_log(c) for c in chain],
        fallbacks=[f["model"] for f in fallbacks],
    )
    raise AllModelsFailedError("All eligible models failed: " + ("; ".join(errors) if errors else "no attempts were made"))


# --------------------------------------------------------------------------- #
# Tool execution
# --------------------------------------------------------------------------- #


async def execute_tool(
    tool_name: str,
    args: dict[str, Any],
    *,
    user: str,
    session_id: str = "",
    model: str = "",
    provider: str = "",
    settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate policy/confirmation, run the executor, audit and hook the result."""
    spec = TOOL_SCHEMA.get(tool_name)
    if spec is None:
        raise OperatorError(f"Unknown tool {tool_name!r}.")
    args = dict(args or {})
    settings = settings or {}
    policy = tool_policy(tool_name, settings, await load_runtime_policy())
    confirmation_id = ""
    try:
        confirmation_id = await _check_confirmation(tool_name, args, user=user, policy=policy)
    except ConfirmationRequired:
        _audit(
            "curator_operator.tool_call",
            user=user,
            tool=tool_name,
            session_id=session_id,
            model=model,
            provider=provider,
            args_sha256=args_hash({k: v for k, v in args.items() if k != "confirmation_id"}),
            outcome="confirmation_required",
        )
        raise
    exec_args = {k: v for k, v in args.items() if k != "confirmation_id"}
    missing = [name for name in spec.required if not str(exec_args.get(name, "") or "").strip()]
    if missing:
        raise OperatorError(f"Missing required arguments for {tool_name}: {', '.join(missing)}.")
    try:
        status, data = await _EXECUTORS[tool_name](exec_args, user=user)
        ok = True
    except OperatorError:
        raise
    except Exception as exc:
        status, data, ok = "error", {"error": str(exc)[:500]}, False
        log.warning("curator operator tool %s failed", tool_name, exc_info=True)
    result = {"ok": ok, "status": status, "tool": tool_name, "policy": policy, "data": data, "confirmation_id": confirmation_id}
    _audit(
        "curator_operator.tool_call",
        user=user,
        tool=tool_name,
        session_id=session_id,
        model=model,
        provider=provider,
        args_sha256=args_hash(exec_args),
        args_summary=_redact_args(exec_args),
        outcome="ok" if ok else "error",
        tool_status=status,
        confirmation_state="approved" if confirmation_id else "not_required",
    )
    _emit_evaluation(
        "tool_result",
        {
            "tool": tool_name,
            "ok": ok,
            "status": status,
            "user": user,
            "session_id": session_id,
            "model": model,
            "provider": provider,
            "confirmation_id": confirmation_id,
        },
    )
    return result


# --------------------------------------------------------------------------- #
# Executors (one per tool)
# --------------------------------------------------------------------------- #


async def _curator_call(method: str, path: str, *, payload: dict[str, Any] | None = None, timeout: float = 15.0) -> tuple[int, dict[str, Any]]:
    """Curator HTTP through the harness bridge seam (async, test-patchable)."""
    return await _bridge._curator_http(method, path, payload=payload, timeout=timeout)


def _compact_job(entry: dict[str, Any]) -> dict[str, Any]:
    """Whitelist pass-through of job metadata for the Curator UI jobs list.

    Additive keys feed the information-centric job cards (provider badge,
    harness, lane/priority, attempts, commits, wait reason, review status,
    elapsed timing). Anything not listed here (credentials, briefs, raw
    payloads) is still stripped.
    """
    keys = (
        "id",
        "job_id",
        "state",
        "kind",
        "harness",
        "model",
        "model_provider_id",
        "provider",
        "resolved_model",
        "resolved_provider",
        "worktree",
        "branch",
        "lane",
        "priority",
        "privacy",
        "created_at",
        "started_at",
        "updated_at",
        "finished_at",
        "attempts",
        "attempt_count",
        "commits",
        "commit_count",
        "wait_reason",
        "session_id",
        "review_status",
        "review_verdict",
    )
    return {key: entry.get(key) for key in keys if key in entry}


async def _exec_list_jobs(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    limit = max(1, min(50, _int_value(args.get("limit", 20), 20)))
    status, body = await _curator_call("GET", f"/api/jobs?limit={limit}")
    if status != 200:
        return "error", {"error": f"Curator returned {status}", "body": body}
    jobs = body.get("jobs") if isinstance(body, dict) else None
    if not isinstance(jobs, list):
        jobs = body if isinstance(body, list) else []
    return "ok", {"jobs": [_compact_job(job) for job in jobs[:limit] if isinstance(job, dict)]}


async def _exec_inspect_job(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    job_id = str(args["job_id"]).strip()
    status, body = await _curator_call("GET", f"/api/jobs/{job_id}")
    if status != 200:
        return "error", {"error": f"Curator returned {status}", "body": body}
    data: dict[str, Any] = {"job": body if isinstance(body, dict) else {"detail": body}}
    if _truthy(args.get("include_status")):
        s_status, s_body = await _curator_call("GET", f"/api/jobs/{job_id}/status")
        data["status"] = s_body if s_status == 200 else {"error": f"status returned {s_status}"}
    return "ok", data


async def _exec_read_events(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    job_id = str(args["job_id"]).strip()
    after = max(0, _int_value(args.get("after", 0)))
    limit = max(1, min(200, _int_value(args.get("limit", 50), 50)))
    hide = "true" if _truthy(args.get("hide_heartbeats", True)) else "false"
    path = f"/api/jobs/{job_id}/events?after={after}&limit={limit}&hide_heartbeats={hide}"
    status, body = await _curator_call("GET", path)
    if status != 200:
        return "error", {"error": f"Curator returned {status}", "body": body}
    return "ok", body


async def _exec_subscribe_job(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    job_id = str(args["job_id"]).strip()
    kind = str(args.get("kind", "job_progress")).strip() or "job_progress"
    payload = {"job_id": job_id, "kind": kind, "session_id": str(args.get("session_id", "") or "")}
    status, body = await _curator_call("POST", "/api/subscriptions", payload=payload)
    if status not in (200, 201):
        return "error", {"error": f"Curator returned {status}", "body": body}
    return "ok", body


def _worktree_repo_root() -> str:
    """SharedLLM repo checkout that owns worktree creation."""
    import pathlib

    return str(pathlib.Path(__file__).resolve().parents[2])


async def _exec_create_worktree(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    """Create a git worktree under the Curator prefix (job target directory)."""
    normalized = _bridge._normalize_curator_worktree(str(args.get("name", "") or "").strip())
    if not normalized:
        raise OperatorError("Invalid worktree name; use a single path segment (no '..' or separators).")
    base_ref = str(args.get("base_ref", "") or "").strip()
    command = ["git", "worktree", "add", normalized] + ([base_ref] if base_ref else [])
    try:
        proc = await asyncio.create_subprocess_exec(
            *command,
            cwd=_worktree_repo_root(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
    except FileNotFoundError:
        return "error", {"error": "git is not available in this environment."}
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=120.0)
    except TimeoutError:
        proc.kill()
        return "error", {"error": "git worktree add timed out after 120s."}
    output = (stdout or b"").decode("utf-8", "replace")[:2000]
    if proc.returncode != 0:
        return "error", {"error": f"git worktree add failed (rc={proc.returncode}).", "output": output}
    return "ok", {"worktree": normalized, "base_ref": base_ref or "default"}


async def _exec_submit_job(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    brief = str(args.get("brief", "") or "").strip()
    normalized = _bridge._normalize_curator_worktree(str(args.get("worktree", "") or "").strip())
    refusal = _bridge.curator_privacy_refusal(brief, normalized or "")
    if refusal:
        return "refused", {"reason": refusal}
    if not normalized:
        raise OperatorError("Invalid worktree name; use a single path segment (no '..' or separators).")
    kind = str(args.get("kind", "backend_agentic") or "backend_agentic").strip()
    if kind not in _bridge._CURATOR_KINDS:
        raise OperatorError(f"kind must be one of {sorted(_bridge._CURATOR_KINDS)}.")
    priority = max(1, min(9, _int_value(args.get("priority", 5), 5)))
    payload = {
        "worktree": normalized,
        "brief": brief,
        "kind": kind,
        "lane": 2,
        "priority": priority,
        "privacy": "dev",
        "requested_by": f"curator_operator:{user}"[:64],
    }
    status, body = await _curator_call("POST", "/api/jobs", payload=payload, timeout=30.0)
    if status not in (200, 202):
        return "error", {"error": f"Curator returned {status}", "body": body}
    job_id = str(body.get("job_id") or body.get("id") or "") if isinstance(body, dict) else ""
    return "ok", {"job_id": job_id, "state": body.get("state") if isinstance(body, dict) else None, "worktree": normalized}


async def _exec_send_session_message(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    session_id = str(args["session_id"]).strip()
    worktree = _bridge._normalize_curator_worktree(str(args.get("worktree", "") or "").strip())
    if not worktree:
        raise OperatorError("Invalid worktree name for the session cwd.")
    delivery = str(args.get("delivery", "queue") or "queue").strip()
    body = {
        "id": "synth_" + secrets.token_hex(8),
        "text": str(args["text"]).strip(),
        "description": "Curator operator message",
        "metadata": {"source": "curator_operator", "user": user},
        "delivery": "queue" if delivery == "follow_up" else (delivery if delivery in {"queue", "steer"} else "queue"),
        "resume": True,
    }
    quoted = urllib.parse.quote(session_id, safe="")
    path = f"/api/session/{quoted}/synthetic?cwd={urllib.parse.quote(worktree, safe='')}"
    status, resp = await _curator_call("POST", path, payload=body, timeout=30.0)
    if status not in (200, 202):
        return "error", {"error": f"Curator returned {status}", "body": resp}
    return "ok", resp


async def _exec_create_reminder(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    payload: dict[str, Any] = {"text": str(args["text"]).strip(), "requested_by": f"curator_operator:{user}"[:64]}
    for key in ("job_id", "due_at", "harness", "kind"):
        value = str(args.get(key, "") or "").strip()
        if value:
            payload[key] = value
    status, body = await _curator_call("POST", "/api/reminders", payload=payload)
    if status not in (200, 201):
        return "error", {"error": f"Curator returned {status}", "body": body}
    return "ok", body


async def _workspace_read_text(job_id: str, path: str, *, user: str) -> str:
    return await workspace_api.read_text_exact(f"curator/run-{job_id}", path, user=user)


async def _workspace_write(job_id: str, path: str, content: str, expected: str | None, *, user: str) -> tuple[str, dict[str, Any]]:
    kwargs: dict[str, Any] = {"expected_sha256": expected} if expected else {}
    body = await workspace_api.write_file(f"curator/run-{job_id}", path, content, user=user, **kwargs)
    return "ok", body


async def _exec_read_progress(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    job_id = str(args["job_id"]).strip()
    try:
        content = await _workspace_read_text(job_id, "progress.md", user=user)
    except workspace_api.WorkspaceFileNotFound:
        return "ok", {"content": "", "note": "progress.md does not exist yet for this job."}
    return "ok", {"content": content}


async def _exec_update_todo(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    expected = str(args.get("expected_sha256", "") or "").strip() or None
    return await _workspace_write(str(args["job_id"]).strip(), "TODO.md", str(args.get("content", "") or ""), expected, user=user)


async def _exec_write_progress(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    expected = str(args.get("expected_sha256", "") or "").strip() or None
    return await _workspace_write(str(args["job_id"]).strip(), "progress.md", str(args.get("content", "") or ""), expected, user=user)


async def _exec_draft_review(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    """Build a draft review record. Drafts never post anything anywhere."""
    job_id = str(args["job_id"]).strip()
    status, body = await _curator_call("GET", f"/api/jobs/{job_id}")
    job = body if status == 200 and isinstance(body, dict) else {}
    draft = {
        "job_id": job_id,
        "drafted_by": user,
        "drafted_at": time.time(),
        "summary": str(args.get("summary", "") or "").strip(),
        "job_snapshot": _compact_job(job) if job else {},
        "note": "Draft only: not posted. Submitting a review decision requires human confirmation.",
    }
    return "ok", draft


async def _exec_review_decision(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    decision = str(args["decision"]).strip().lower()
    if decision not in {"accept", "reject"}:
        raise OperatorError("decision must be 'accept' or 'reject'.")
    payload = {"decision": decision, "note": str(args.get("note", "") or "")}
    status, body = await _curator_call("POST", f"/api/jobs/{str(args['job_id']).strip()}/review", payload=payload, timeout=30.0)
    if status != 200:
        return "error", {"error": f"Curator returned {status}", "body": body}
    return "ok", body


async def _exec_cancel_job(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    job_id = str(args["job_id"]).strip()
    status, body = await _curator_call("POST", f"/api/jobs/{job_id}/cancel", timeout=30.0)
    if status not in (200, 202):
        return "error", {"error": f"Curator returned {status}", "body": body}
    return "ok", body


async def _exec_merge_push(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    """Push a workspace branch through the zero-secret broker (leased push)."""
    from services.gateway import config as gw_config

    workspace_id = str(args["workspace_id"]).strip()
    branch = str(args["branch"]).strip()
    remote = str(args.get("remote", "origin") or "origin").strip() or "origin"
    base = gw_config.WORKSPACE_RUNTIME_SVC
    lease_status, lease_body = await _http_json(
        "POST",
        f"{base}/internal/curator-broker/leases",
        payload={"workspace_id": workspace_id, "issued_by": f"curator_operator:{user}"[:64]},
        headers={"X-Internal-Secret": gw_config.INTERNAL_SECRET},
        timeout=15.0,
    )
    token = str(lease_body.get("token") or "") if lease_status in (200, 201) and isinstance(lease_body, dict) else ""
    if not token:
        return "error", {"error": f"broker lease failed ({lease_status})", "body": lease_body}
    lease_id = str(lease_body.get("lease_id") or "")
    try:
        push_status, push_body = await _http_json(
            "POST",
            f"{base}/curator-broker/{workspace_id}/git/push",
            payload={"branch": branch, "remote": remote},
            headers={"Authorization": f"Bearer {token}"},
            timeout=60.0,
        )
    finally:
        if lease_id:
            with suppress(Exception):
                await _http_json(
                    "DELETE",
                    f"{base}/internal/curator-broker/leases/{lease_id}",
                    headers={"X-Internal-Secret": gw_config.INTERNAL_SECRET},
                    timeout=10.0,
                )
    if push_status != 200:
        return "error", {"error": f"broker push returned {push_status}", "body": push_body}
    return "ok", push_body


async def _exec_capacity_change(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    max_parallel = _int_value(args.get("max_parallel_jobs"))
    if max_parallel < 1:
        raise OperatorError("max_parallel_jobs must be an integer >= 1.")
    policy = await update_runtime_policy(max_parallel_jobs=max_parallel)
    return "ok", {"policy": policy}


async def _exec_model_policy_change(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    updates: dict[str, Any] = {}
    if str(args.get("default_model", "") or "").strip():
        updates["default_model"] = str(args["default_model"]).strip()
    if str(args.get("model_order", "") or "").strip():
        updates["model_order"] = str(args["model_order"]).strip()
    if str(args.get("allow_remote", "") or "").strip():
        updates["allow_remote"] = "true" if _truthy(args.get("allow_remote")) else "false"
    if str(args.get("min_context", "") or "").strip():
        updates["min_context"] = max(0, _int_value(args.get("min_context")))
    if str(args.get("require_confirmation", "") or "").strip():
        updates["require_confirmation"] = str(args["require_confirmation"]).strip()
    if not updates:
        raise OperatorError("No policy fields provided (default_model, model_order, allow_remote, min_context, require_confirmation).")
    policy = await update_runtime_policy(**updates)
    return "ok", {"policy": policy}


async def _exec_record_lesson(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    # Required fields are validated by make_lesson (fail fast, no silent defaults).
    lesson = _lessons.make_lesson(
        job_id=str(args.get("job_id") or ""),
        miss=str(args.get("miss") or ""),
        lesson=str(args.get("lesson") or ""),
        source=str(args.get("source") or ""),
        workspace_id=str(args.get("workspace_id") or ""),
        evidence=str(args.get("evidence") or ""),
        severity=str(args.get("severity") or "error"),
        merged=_truthy(args.get("merged")),
    )
    lessons = await _lessons.record_lesson_to_redis(_redis(), lesson)
    return "ok", {
        "lesson": lesson.to_dict(),
        "count": len(lessons),
        "open_count": sum(1 for item in lessons if item.repair.status != "proven"),
    }


async def _exec_list_lessons(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    limit = max(1, min(50, _int_value(args.get("limit", 20), 20)))
    lessons = await _lessons.load_lessons_from_redis(_redis())
    items = [item.to_dict() for item in lessons[:limit]]
    return "ok", {
        "lessons": items,
        "count": len(items),
        "total": len(lessons),
        "open_count": sum(1 for item in lessons if item.repair.status != "proven"),
    }


async def _exec_lessons_for_brief(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    max_items = max(1, min(20, _int_value(args.get("max_items", 10), 10)))
    lessons = await _lessons.load_lessons_from_redis(_redis())
    section = _lessons.render_lessons_for_brief(lessons, max_items=max_items)
    raven = _lessons.lessons_for_raven(lessons, max_items=max_items)
    return "ok", {
        "brief_section": section,
        "lesson_count": len(lessons),
        "open_count": raven["open_count"],
        "raven_summary": raven["summary"],
    }


async def _exec_list_repair_candidates(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    max_items = max(1, min(50, _int_value(args.get("max_items", 20), 20)))
    lessons = await _lessons.load_lessons_from_redis(_redis())
    candidates = _lessons.select_repair_candidates(lessons, merged_only=True)
    items = [item.to_dict() for item in candidates[:max_items]]
    return "ok", {
        "candidates": items,
        "count": len(items),
        "total_open_merged": len(candidates),
    }


async def _exec_mark_repair_proven(args: dict[str, Any], *, user: str) -> tuple[str, dict[str, Any]]:
    lesson_id = str(args.get("lesson_id") or "").strip()
    if not lesson_id:
        raise OperatorError("Missing required arguments: lesson_id")
    lessons = await _lessons.load_lessons_from_redis(_redis())
    by_id = {item.id: item for item in lessons}
    target = by_id.get(lesson_id)
    if target is None:
        raise OperatorError(f"Unknown lesson_id: {lesson_id}")
    proven = _lessons.mark_repair_proven(
        target,
        failing_test=str(args.get("failing_test") or ""),
        failing_test_evidence=str(args.get("failing_test_evidence") or ""),
        repair_commit=str(args.get("repair_commit") or ""),
        repair_job_id=str(args.get("repair_job_id") or ""),
        notes=str(args.get("notes") or ""),
    )
    by_id[proven.id] = proven
    saved = await _lessons.save_lessons_to_redis(_redis(), list(by_id.values()))
    return "ok", {
        "lesson": proven.to_dict(),
        "count": len(saved),
        "open_count": sum(1 for item in saved if item.repair.status != "proven"),
    }


_EXECUTORS: dict[str, Callable[[dict[str, Any], Any], Awaitable[tuple[str, dict[str, Any]]]]] = {
    "curator.list_jobs": _exec_list_jobs,
    "curator.inspect_job": _exec_inspect_job,
    "curator.read_events": _exec_read_events,
    "curator.subscribe_job": _exec_subscribe_job,
    "curator.create_worktree": _exec_create_worktree,
    "curator.submit_job": _exec_submit_job,
    "curator.read_progress": _exec_read_progress,
    "curator.send_session_message": _exec_send_session_message,
    "curator.create_reminder": _exec_create_reminder,
    "workspace.update_todo": _exec_update_todo,
    "workspace.write_progress": _exec_write_progress,
    "curator.draft_review": _exec_draft_review,
    "curator.review_decision": _exec_review_decision,
    "curator.merge_push": _exec_merge_push,
    "curator.cancel_job": _exec_cancel_job,
    "curator.capacity_change": _exec_capacity_change,
    "curator.model_policy_change": _exec_model_policy_change,
    "curator.record_lesson": _exec_record_lesson,
    "curator.list_lessons": _exec_list_lessons,
    "curator.lessons_for_brief": _exec_lessons_for_brief,
    "curator.list_repair_candidates": _exec_list_repair_candidates,
    "curator.mark_repair_proven": _exec_mark_repair_proven,
}

assert set(_EXECUTORS) == TOOL_NAMES, "every tool needs exactly one executor"
