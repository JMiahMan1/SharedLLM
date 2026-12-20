"""Durable Admin Fix plans: plan-first workflow before any fix/work starts.

A plan captures analysis/discussion and gates execution behind explicit admin
confirmation. Plans are stored in Redis (durable in this deployment) so the
queue survives restarts. No side effects (no mission dispatch, no Curator job
submission) happen until ``mark_confirmed_and_start`` is called by an
admin-gated route.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

from services.common import audit as audit_mod

PLAN_KEY_PREFIX = "admin_fix_plan:"
PLAN_INDEX_KEY = "admin_fix_plan:index"  # sorted set, score=updated_at

STATUSES = {
    "draft",
    "discussing",
    "awaiting_confirmation",
    "approved",
    "queued",
    "running",
    "done",
    "cancelled",
    "failed",
}
TERMINAL = {"done", "cancelled", "failed"}


class PlanError(Exception):
    """Caller-fixable plan error (mapped to 4xx by routes)."""


def _now() -> float:
    return time.time()


def _new_id() -> str:
    return f"afp_{uuid.uuid4().hex[:16]}"


def _redis():
    from services.gateway import cache as gateway_cache

    return gateway_cache.get_redis()


def _to_thread(fn, *args, **kwargs):
    import asyncio
    return asyncio.to_thread(fn, *args, **kwargs)


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def _audit(event: str, *, user: str | None, plan_id: str, **fields: Any) -> None:
    try:
        audit_mod.audit(
            event,
            user=user or "system",
            origin="gateway",
            service="admin_fix_plan",
            plan_id=plan_id,
            **fields,
        )
    except Exception:
        # Audit must never block the plan workflow, but the failure is still
        # visible in logs via the audit module itself.
        return


def _plan_key(plan_id: str) -> str:
    return f"{PLAN_KEY_PREFIX}{plan_id}"


def _normalize_status(status: str) -> str:
    value = str(status or "").strip().lower()
    if value not in STATUSES:
        raise PlanError(f"Unknown plan status {status!r}")
    return value


def _coerce_text(value: Any, *, field: str, required: bool = False, max_len: int = 20000) -> str:
    text = str(value or "").strip()
    if required and not text:
        raise PlanError(f"{field} is required")
    if len(text) > max_len:
        raise PlanError(f"{field} is too long (max {max_len} chars)")
    return text


def build_structured_plan(*, brief: str, source: dict[str, Any]) -> dict[str, Any]:
    """Build a deterministic, side-effect-free plan skeleton.

    The plan is analysis-only: it captures what to do and how to verify it, but
    it does NOT execute anything and does NOT submit any job.
    """
    source_type = str(source.get("type") or "manual")
    target = str(source.get("target_container") or "").strip()
    error_summary = str(source.get("error_summary") or "").strip()
    proposed = str(source.get("proposed_mission") or "").strip()
    problem = brief.strip()
    if source_type == "proposed_fix":
        lines = ["Auto-detected service issue (proposed fix)."]
        if target:
            lines.append(f"Target container/service: {target}.")
        if error_summary:
            lines.append(f"Observed error summary: {error_summary}")
        if proposed:
            lines.append(f"Proposed mission: {proposed}")
        problem = "\n".join(lines)

    return {
        "problem_goals": problem,
        "proposed_approach": [
            "Review the reported symptom and gather the relevant logs/code context.",
            "Identify the root cause from evidence (not guesses).",
            "Apply the smallest safe fix that resolves the root cause.",
            "Verify with focused tests/checks before declaring done.",
        ],
        "likely_files_services": [target] if target else [],
        "risks": [
            "Fixing the wrong layer could mask the real failure.",
            "A rushed change could regress an otherwise working path.",
        ],
        "test_plan": [
            "Run the focused tests that cover the affected behavior.",
            "Confirm the original symptom is no longer reproducible.",
        ],
        "rollback_plan": [
            "Revert the change/commit if verification fails.",
            "Restore the previous known-good configuration/state.",
        ],
        "open_questions": [
            "Is there a concrete failing case that reproduces the issue now?",
            "Which exact files/services own the failing behavior?",
        ],
    }


def _normalize_plan_content(plan: Any, *, brief: str, source: dict[str, Any]) -> dict[str, Any]:
    if isinstance(plan, dict):
        # Keep only known keys but preserve admin-provided content.
        base = build_structured_plan(brief=brief, source=source)
        for key in base:
            if key in plan and plan[key] not in (None, ""):
                base[key] = plan[key]
        # Preserve any extra structured fields the admin added.
        for key, value in plan.items():
            if key not in base:
                base[key] = value
        return base
    if isinstance(plan, str) and plan.strip():
        base = build_structured_plan(brief=brief, source=source)
        base["problem_goals"] = plan.strip()
        return base
    return build_structured_plan(brief=brief, source=source)


async def _save(plan: dict[str, Any]) -> dict[str, Any]:
    r = _redis()
    plan["updated_at"] = _now()
    await _to_thread(r.set, _plan_key(plan["id"]), _json_dumps(plan))
    await _to_thread(r.zadd, PLAN_INDEX_KEY, {plan["id"]: float(plan["updated_at"])})
    return plan


async def get_plan(plan_id: str) -> dict[str, Any] | None:
    r = _redis()
    raw = await _to_thread(r.get, _plan_key(plan_id))
    if not raw:
        return None
    try:
        plan = json.loads(raw)
    except Exception:
        return None
    return plan if isinstance(plan, dict) else None


async def list_plans(*, limit: int = 50, status: str = "") -> list[dict[str, Any]]:
    r = _redis()
    limit = max(1, min(int(limit or 50), 200))
    ids = await _to_thread(r.zrevrange, PLAN_INDEX_KEY, 0, max(limit * 3, limit) - 1)
    out: list[dict[str, Any]] = []
    wanted = _normalize_status(status) if str(status or "").strip() else ""
    for plan_id in ids:
        plan = await get_plan(str(plan_id))
        if not plan:
            continue
        if wanted and str(plan.get("status") or "") != wanted:
            continue
        out.append(plan)
        if len(out) >= limit:
            break
    return out


def _require_plan(plan: dict[str, Any] | None, plan_id: str) -> dict[str, Any]:
    if not plan:
        raise PlanError(f"Plan {plan_id!r} not found")
    return plan


def _assert_not_terminal(plan: dict[str, Any]) -> None:
    if str(plan.get("status") or "") in TERMINAL:
        raise PlanError(f"Plan {plan.get('id')} is {plan.get('status')} and cannot be modified")


async def create_plan(
    *,
    brief: str,
    actor: str,
    title: str = "",
    source: dict[str, Any] | None = None,
    plan: Any = None,
) -> dict[str, Any]:
    """Create a plan record. ANALYSIS ONLY - no execution, no jobs."""
    brief_text = _coerce_text(brief, field="brief", required=True)
    src = source if isinstance(source, dict) else {"type": "manual"}
    src_type = str(src.get("type") or "manual").strip().lower() or "manual"
    if src_type not in {"manual", "proposed_fix"}:
        raise PlanError("source.type must be 'manual' or 'proposed_fix'")
    src["type"] = src_type
    now = _now()
    plan_id = _new_id()
    title_text = _coerce_text(title, field="title", max_len=200) or brief_text[:80]
    record: dict[str, Any] = {
        "id": plan_id,
        "status": "awaiting_confirmation",
        "title": title_text,
        "brief": brief_text,
        "plan": _normalize_plan_content(plan, brief=brief_text, source=src),
        "discussion": [],
        "versions": [],
        "source": src,
        "created_by": actor,
        "created_at": now,
        "updated_at": now,
        "confirmed_by": None,
        "confirmed_at": None,
        "cancelled_by": None,
        "cancelled_at": None,
        "execution": {"state": "not_started"},
        "audit": [
            {"event": "created", "actor": actor, "at": now, "status": "awaiting_confirmation"},
        ],
    }
    await _save(record)
    _audit("admin_fix_plan.created", user=actor, plan_id=plan_id, source_type=src_type)
    return record


async def add_discussion_message(
    *,
    plan_id: str,
    actor: str,
    content: str,
    kind: str = "comment",
) -> dict[str, Any]:
    plan = _require_plan(await get_plan(plan_id), plan_id)
    _assert_not_terminal(plan)
    if str(plan.get("status") or "") in {"approved", "queued", "running"}:
        raise PlanError(f"Plan {plan_id} is already {plan['status']}; discussion is closed")
    text = _coerce_text(content, field="content", required=True, max_len=8000)
    msg_kind = str(kind or "comment").strip().lower() or "comment"
    if msg_kind not in {"comment", "question", "answer", "note"}:
        raise PlanError("kind must be comment, question, answer, or note")
    message = {
        "id": f"msg_{uuid.uuid4().hex[:12]}",
        "author": actor,
        "kind": msg_kind,
        "content": text,
        "created_at": _now(),
    }
    plan.setdefault("discussion", []).append(message)
    if plan.get("status") == "draft" or plan.get("status") == "awaiting_confirmation":
        plan["status"] = "discussing"
    plan.setdefault("audit", []).append(
        {"event": "discussed", "actor": actor, "at": message["created_at"], "kind": msg_kind}
    )
    await _save(plan)
    _audit("admin_fix_plan.discussed", user=actor, plan_id=plan_id, kind=msg_kind)
    return plan


async def revise_plan(
    *,
    plan_id: str,
    actor: str,
    brief: str | None = None,
    title: str | None = None,
    plan_content: Any = None,
    status: str | None = None,
) -> dict[str, Any]:
    plan = _require_plan(await get_plan(plan_id), plan_id)
    _assert_not_terminal(plan)
    if str(plan.get("status") or "") in {"approved", "queued", "running"}:
        raise PlanError(f"Plan {plan_id} is already {plan['status']} and cannot be revised")
    now = _now()
    # snapshot previous version
    plan.setdefault("versions", []).append(
        {
            "version": len(plan.get("versions") or []) + 1,
            "snapshot": {
                "title": plan.get("title"),
                "brief": plan.get("brief"),
                "plan": plan.get("plan"),
                "status": plan.get("status"),
            },
            "revised_by": actor,
            "revised_at": now,
        }
    )
    if brief is not None:
        plan["brief"] = _coerce_text(brief, field="brief", required=True)
    if title is not None:
        plan["title"] = _coerce_text(title, field="title", max_len=200) or plan["title"]
    if plan_content is not None:
        plan["plan"] = _normalize_plan_content(plan_content, brief=plan["brief"], source=plan.get("source") or {})
    if status is not None:
        new_status = _normalize_status(status)
        if new_status not in {"draft", "discussing", "awaiting_confirmation"}:
            raise PlanError("Revision may only set status to draft, discussing, or awaiting_confirmation")
        plan["status"] = new_status
    else:
        # A content revision means the plan is back in discussion/review, never
        # silently treated as already confirmed.
        plan["status"] = "awaiting_confirmation"
    plan.setdefault("audit", []).append({"event": "revised", "actor": actor, "at": now, "status": plan["status"]})
    await _save(plan)
    _audit("admin_fix_plan.revised", user=actor, plan_id=plan_id, status=plan["status"])
    return plan


async def mark_cancelled(*, plan_id: str, actor: str, reason: str = "") -> dict[str, Any]:
    plan = _require_plan(await get_plan(plan_id), plan_id)
    if str(plan.get("status") or "") in TERMINAL:
        raise PlanError(f"Plan {plan_id} is already {plan['status']}")
    if str(plan.get("status") or "") in {"queued", "running"}:
        # Cancellation of an already-started mission is handled elsewhere; the
        # plan can still be marked cancelled as an operator record.
        pass
    now = _now()
    plan["status"] = "cancelled"
    plan["cancelled_by"] = actor
    plan["cancelled_at"] = now
    if reason:
        plan.setdefault("execution", {})["cancel_reason"] = _coerce_text(reason, field="reason", max_len=1000)
    plan.setdefault("audit", []).append({"event": "cancelled", "actor": actor, "at": now})
    await _save(plan)
    _audit("admin_fix_plan.cancelled", user=actor, plan_id=plan_id)
    return plan


async def mark_confirmed(*, plan_id: str, actor: str) -> dict[str, Any]:
    """Mark plan as approved by an admin. DOES NOT start work by itself."""
    plan = _require_plan(await get_plan(plan_id), plan_id)
    _assert_not_terminal(plan)
    if str(plan.get("status") or "") in {"approved", "queued", "running"}:
        raise PlanError(f"Plan {plan_id} is already {plan['status']}")
    now = _now()
    plan["status"] = "approved"
    plan["confirmed_by"] = actor
    plan["confirmed_at"] = now
    plan.setdefault("audit", []).append({"event": "confirmed", "actor": actor, "at": now})
    await _save(plan)
    _audit("admin_fix_plan.confirmed", user=actor, plan_id=plan_id)
    return plan


async def mark_execution(*, plan_id: str, actor: str, state: str, **fields: Any) -> dict[str, Any]:
    plan = _require_plan(await get_plan(plan_id), plan_id)
    now = _now()
    plan.setdefault("execution", {}).update({"state": state, **fields})
    # Map execution state to plan status where appropriate.
    status_map = {
        "queued": "queued",
        "running": "running",
        "done": "done",
        "failed": "failed",
    }
    if state in status_map:
        plan["status"] = status_map[state]
    plan.setdefault("audit", []).append({"event": f"execution_{state}", "actor": actor, "at": now, **fields})
    await _save(plan)
    _audit(f"admin_fix_plan.execution_{state}", user=actor, plan_id=plan_id, **{k: v for k, v in fields.items() if isinstance(v, (str, int, float, bool))})
    return plan
