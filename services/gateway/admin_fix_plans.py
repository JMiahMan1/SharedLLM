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

from redis.exceptions import WatchError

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

#: A ``dispatching`` claim older than this means the process that claimed it
#: died mid-dispatch; the plan becomes retryable again instead of wedged.
DISPATCH_STALE_SECONDS = 120.0

#: Progression rank used to keep lifecycle sync from moving a plan backwards
#: (e.g. a late mission ``queued`` read must not undo a ``running`` plan).
_STATUS_RANK = {"approved": 0, "queued": 1, "running": 2, "done": 3, "failed": 3, "cancelled": 3}

#: Raven mission status -> the plan status it implies. ``pending`` is absent on
#: purpose: a pending mission is not dispatched yet, and the plan's own claim
#: flow owns that transition. ``dismissed`` (mission deleted from Raven Ops)
#: ends the plan as failed so it cannot wait on a mission that no longer exists.
MISSION_STATUS_TO_PLAN_STATUS = {
    "scheduled": "queued",
    "queued": "queued",
    "executing": "running",
    "running": "running",
    "paused": "running",
    "completed": "done",
    "failed": "failed",
    "killed": "failed",
    "cancelled": "cancelled",
    "dismissed": "failed",
}

#: Raven mission statuses that are final. A plan cancel must never overwrite a
#: mission in one of these with "failed" - that would destroy the mission's
#: result. These are exactly the mission statuses that map to a terminal plan.
MISSION_TERMINAL_STATUSES = {"completed", "failed", "killed", "cancelled", "dismissed"}


class PlanBusy(Exception):
    """The plan is mid-dispatch (or the CAS kept losing); retry later."""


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


async def list_plans(*, limit: int = 50, status: str = "", offset: int = 0) -> list[dict[str, Any]]:
    """List plans newest-first, filtering over the WHOLE index.

    The status filter must not be applied to only a newest-N window of the
    sorted set: with enough newer plans of other statuses, an older matching
    plan would never surface. So the index is scanned in pages until ``limit``
    matches are collected (or the index is exhausted), and ``offset`` skips
    matches in the filtered order.
    """
    r = _redis()
    limit = max(1, min(int(limit or 50), 200))
    offset = max(0, int(offset or 0))
    wanted = _normalize_status(status) if str(status or "").strip() else ""
    out: list[dict[str, Any]] = []
    skipped = 0
    batch = 200
    start = 0
    while True:
        ids = await _to_thread(r.zrevrange, PLAN_INDEX_KEY, start, start + batch - 1)
        if not ids:
            break
        start += len(ids)
        raws = await _to_thread(r.mget, [_plan_key(str(plan_id)) for plan_id in ids])
        for raw in raws:
            if not raw:
                continue
            try:
                plan = json.loads(raw)
            except Exception:
                continue
            if not isinstance(plan, dict):
                continue
            if wanted and str(plan.get("status") or "") != wanted:
                continue
            if skipped < offset:
                skipped += 1
                continue
            out.append(plan)
            if len(out) >= limit:
                return out
        if len(ids) < batch:
            break
    return out


async def all_plan_ids() -> list[str]:
    """Every plan id in the index, newest-first (full scan, no limit window)."""
    r = _redis()
    return [str(plan_id) for plan_id in await _to_thread(r.zrevrange, PLAN_INDEX_KEY, 0, -1)]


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


async def mark_cancelled(*, plan_id: str, actor: str, reason: str = "", stopped_mission_id: int | None = None) -> dict[str, Any]:
    """Mark a plan cancelled.

    Callers are responsible for stopping any dispatched mission BEFORE calling
    this (see the cancel route): a cancelled plan must never coexist with a
    still-running mission. ``stopped_mission_id`` records which mission the
    caller stopped so the audit trail shows the work was actually halted.
    """
    plan = _require_plan(await get_plan(plan_id), plan_id)
    if str(plan.get("status") or "") in TERMINAL:
        raise PlanError(f"Plan {plan_id} is already {plan['status']}")
    now = _now()
    plan["status"] = "cancelled"
    plan["cancelled_by"] = actor
    plan["cancelled_at"] = now
    execution = plan.setdefault("execution", {})
    if reason:
        execution["cancel_reason"] = _coerce_text(reason, field="reason", max_len=1000)
    if stopped_mission_id is not None:
        execution["stopped_mission_id"] = int(stopped_mission_id)
    plan.setdefault("audit", []).append({"event": "cancelled", "actor": actor, "at": now, "stopped_mission_id": stopped_mission_id})
    await _save(plan)
    _audit("admin_fix_plan.cancelled", user=actor, plan_id=plan_id, stopped_mission_id=stopped_mission_id)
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
    if str(plan.get("status") or "") in TERMINAL:
        # A cancelled/done/failed plan is final: a late dispatch callback (or a
        # lifecycle sync for an already-cancelled plan) must not resurrect it.
        raise PlanError(f"Plan {plan_id} is already {plan['status']}; execution state cannot change")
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


# ------------------------------------------------------------ dispatch claim


def _exec_state(plan: dict[str, Any]) -> str:
    return str((plan.get("execution") or {}).get("state") or "not_started")


def _claim_mutate(plan: dict[str, Any], *, actor: str, mission_id: int | None, now: float) -> tuple[dict[str, Any] | None, bool]:
    """Pure state machine for the atomic dispatch claim.

    Returns ``(plan_to_store, newly_claimed)``. ``None`` as the first element
    means "no write": either the plan is missing (caller handles) or the claim
    is a no-op because dispatch already happened (idempotent re-confirm).
    Raises :class:`PlanError` for states that can never be dispatched and
    :class:`PlanBusy` while a fresh dispatch is in flight.
    """
    status = str(plan.get("status") or "")
    execution = plan.setdefault("execution", {})
    exec_state = str(execution.get("state") or "not_started")

    if status in TERMINAL:
        raise PlanError(f"Plan {plan.get('id')} is {status} and cannot be started")

    # Already dispatched (or finished): idempotent, never a second dispatch.
    if exec_state in {"queued", "running", "done"} or status in {"queued", "running", "done"}:
        return None, False

    if status == "approved" and exec_state == "dispatching":
        claimed_at = float(execution.get("claimed_at") or 0)
        if now - claimed_at < DISPATCH_STALE_SECONDS:
            raise PlanBusy(f"Plan {plan.get('id')} is already being dispatched")
        # Stale claim: the claiming process died mid-dispatch. Recovery -
        # allow a retry rather than leaving the plan wedged in approved.

    if status in {"draft", "discussing", "awaiting_confirmation"}:
        # Confirm and claim in one atomic write: confirmation can no longer
        # succeed while dispatch fails to start (the two used to be separate
        # writes, which is how plans got stuck in approved/not_started).
        plan["status"] = "approved"
        plan["confirmed_by"] = actor
        plan["confirmed_at"] = now
        confirm_event = "confirmed"
    elif status != "approved":
        raise PlanError(f"Plan {plan.get('id')} is {status} and cannot be started")
    else:
        # approved + not_started (stuck confirmation or a failed mark_execution)
        # or a stale dispatching claim: retrying is the recovery path. The
        # retrying admin is the one authorizing the start, so they own the
        # confirmation record (the earlier confirm stays in the audit trail).
        confirm_event = "reconfirmed"
        plan["confirmed_by"] = actor
        plan["confirmed_at"] = now

    execution["state"] = "dispatching"
    execution["claimed_at"] = now
    execution["claimed_by"] = actor
    if mission_id is not None:
        # Persist the mission id atomically WITH the claim where it is already
        # known (proposed_fix plans), so a crash mid-dispatch is recoverable.
        execution["mission_id"] = mission_id
    plan["updated_at"] = now
    plan.setdefault("audit", []).append({"event": confirm_event, "actor": actor, "at": now})
    plan.setdefault("audit", []).append({"event": "claimed_for_dispatch", "actor": actor, "at": now})
    return plan, True


def _claim_sync(plan_id: str, actor: str, mission_id: int | None) -> tuple[dict[str, Any] | None, bool]:
    """WATCH/MULTI compare-and-swap around :func:`_claim_mutate` (sync side).

    Only one caller can win the not_started -> dispatching transition; every
    other concurrent confirm reloads and sees either the fresh claim
    (``PlanBusy``) or the already-dispatched plan (idempotent no-write).
    """
    r = _redis()
    key = _plan_key(plan_id)
    now = _now()
    for _attempt in range(5):
        try:
            with r.pipeline() as pipe:
                pipe.watch(key)
                raw = pipe.get(key)
                if not raw:
                    return None, False
                try:
                    plan = json.loads(raw)
                except Exception:
                    return None, False
                if not isinstance(plan, dict):
                    return None, False
                new_plan, claimed = _claim_mutate(plan, actor=actor, mission_id=mission_id, now=now)
                if not claimed or new_plan is None:
                    return new_plan if new_plan is not None else plan, claimed
                pipe.multi()
                pipe.set(key, _json_dumps(new_plan))
                pipe.zadd(PLAN_INDEX_KEY, {plan_id: float(new_plan["updated_at"])})
                pipe.execute()
                return new_plan, True
        except WatchError:
            continue  # someone else wrote the plan; reload and retry
    raise PlanBusy(f"Plan {plan_id} is busy with concurrent modifications; retry")


async def claim_for_dispatch(*, plan_id: str, actor: str, mission_id: int | None = None) -> tuple[dict[str, Any], bool]:
    """Atomically claim a plan for execution dispatch.

    Returns ``(plan, newly_claimed)``. ``newly_claimed`` is False when the
    plan was already dispatched/finished (the caller must NOT dispatch again)
    or when the plan simply does not exist yet. Raises :class:`PlanError` for
    terminal/unstartable plans and :class:`PlanBusy` while a dispatch is in
    flight, so concurrent confirm requests (or a confirm plus a phone
    approve) can never dispatch the same plan twice.
    """
    plan, claimed = await _to_thread(_claim_sync, plan_id, actor, mission_id)
    if plan is None:
        raise PlanError(f"Plan {plan_id} not found")
    return plan, claimed


# ---------------------------------------------------------- lifecycle sync


def plan_status_for_mission(mission_status: str) -> str | None:
    """The plan status a Raven mission status implies, or None for no change."""
    return MISSION_STATUS_TO_PLAN_STATUS.get(str(mission_status or "").strip().lower())


async def sync_plan_from_mission(plan: dict[str, Any], mission_status: str, *, actor: str = "mission-sync") -> dict[str, Any]:
    """Move a plan to the status its mission's status implies (done/failed/...).

    Never moves a plan backwards (a late ``queued`` read cannot undo a
    ``running`` plan) and never touches terminal plans.
    """
    target = plan_status_for_mission(mission_status)
    if target is None:
        return plan
    current = str(plan.get("status") or "")
    if current in TERMINAL:
        return plan
    if _STATUS_RANK.get(target, 0) < _STATUS_RANK.get(current, 0) and target not in {"failed", "cancelled"}:
        return plan
    now = _now()
    plan["status"] = target
    execution = plan.setdefault("execution", {})
    execution["state"] = target
    execution["mission_status"] = str(mission_status or "")
    execution["synced_at"] = now
    plan.setdefault("audit", []).append({"event": "synced_from_mission", "actor": actor, "at": now, "mission_status": str(mission_status or ""), "status": target})
    await _save(plan)
    _audit("admin_fix_plan.synced_from_mission", user=actor, plan_id=str(plan.get("id") or ""), mission_status=str(mission_status or ""), status=target)
    return plan


async def on_mission_finished(mission_id: int, mission_status: str) -> None:
    """Completion hook: sync every plan dispatched for this mission.

    Called by the background worker when a mission reaches a final status so
    ``running``/``done``/``failed`` are reachable without waiting for a poll.
    Best-effort by contract: it never raises into the caller (mission
    completion must not depend on the plan queue).
    """
    try:
        target = plan_status_for_mission(mission_status)
        if target is None:
            return
        for plan_id in await all_plan_ids():
            plan = await get_plan(plan_id)
            if not plan or str(plan.get("status") or "") in TERMINAL:
                continue
            if int((plan.get("execution") or {}).get("mission_id") or 0) != int(mission_id):
                continue
            await sync_plan_from_mission(plan, mission_status, actor="mission-finish")
    except Exception:
        return
