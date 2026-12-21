"""Admin Fix plan-first workflow routes.

All endpoints are admin-gated. No fix/work/Curator job is started before an
explicit admin confirmation (POST /.../{plan_id}/confirm).

The confirmation is atomic and idempotent: the plan store claims the plan
(WATCH/MULTI compare-and-swap) before any dispatch, so concurrent confirm
requests - or a confirm racing the phone approve button - can never dispatch
the same plan twice, and a plan stuck in ``approved`` with execution state
``not_started`` (a crashed confirmation) can be retried instead of wedged.
"""

from __future__ import annotations

import contextlib
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request

from services.gateway import admin_fix_plans as plans

log = logging.getLogger("gateway.admin_fix_plans")

router = APIRouter()


async def _admin(request: Request) -> tuple[str, dict[str, Any]]:
    from services.gateway.main import _acting_identity, _key_refusal, _strict_key_was_reset

    _strict_key_was_reset.set(False)
    ident = await _acting_identity(request)
    if not ident:
        raise _key_refusal(request)
    if not ident.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin only")
    return str(ident.get("user") or "admin"), ident


async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception as exc:
        raise HTTPException(status_code=400, detail="request body must be JSON") from exc
    return body if isinstance(body, dict) else {}


def _plan_error(exc: Exception) -> HTTPException:
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, plans.PlanError):
        msg = str(exc)
        status = 404 if "not found" in msg.lower() else 400
        return HTTPException(status_code=status, detail=msg)
    return HTTPException(status_code=500, detail=str(exc))


# ------------------------------------------------------- mission-side helpers


async def _claim_mission_pending(mission_id: int) -> tuple[str, str]:
    """Atomically claim a Raven mission ``pending -> queued`` in Identity.

    Returns ``(outcome, detail)``:

    - ``("claimed", "")`` - this caller won the conditional transition and may
      dispatch the mission;
    - ``("already", "")`` - the mission is no longer pending (the phone
      approve button claimed it, or it already ran): adopt its state, never
      dispatch a second time;
    - ``("rejected", detail)`` - the mission is missing or in a state where
      the plan cannot start.

    The conditional status change is the same atomic claim the phone approve
    path uses (``raven_approval._transition``), so a plan confirm and a phone
    approve can never both dispatch the same mission.
    """
    from services.gateway.main import IDENTITY_SVC, INTERNAL_SECRET, borrow_http_client

    async with borrow_http_client() as client:
        resp = await client.post(
            f"{IDENTITY_SVC}/api/raven/missions/{mission_id}/transition",
            json={"from_status": "pending", "to_status": "queued"},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
        )
        if resp.status == 200:
            return "claimed", ""
        if resp.status == 409:
            return "already", ""
        m_resp = await client.get(
            f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
        )
        if m_resp.status != 200:
            return "rejected", f"Mission #{mission_id} not found"
        mission = await m_resp.json()
        status = str((mission or {}).get("status") or "unknown")
        return "rejected", f"Mission #{mission_id} is {status}; only a pending mission can be started from a plan"


async def _revert_mission_pending(mission_id: int) -> None:
    """Put a claimed mission back to ``pending`` after a failed dispatch.

    Best effort, mirroring the phone approve path: if this fails the mission
    stays queued and an admin can still dismiss or re-run it.
    """
    from services.gateway.main import IDENTITY_SVC, INTERNAL_SECRET, borrow_http_client

    async with borrow_http_client() as client:
        resp = await client.post(
            f"{IDENTITY_SVC}/api/raven/missions/{mission_id}/transition",
            json={"from_status": "queued", "to_status": "pending"},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
        )
        if resp.status != 200:
            log.warning("Mission #%s stays queued after a failed dispatch: HTTP %s", mission_id, resp.status)


async def _fetch_mission_status(mission_id: int) -> str | None:
    """The mission's current status in Identity, or None when unreadable."""
    from services.gateway.main import IDENTITY_SVC, INTERNAL_SECRET, borrow_http_client

    async with borrow_http_client() as client:
        resp = await client.get(
            f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
        )
        if resp.status != 200:
            return None
        mission = await resp.json()
        status = str((mission or {}).get("status") or "").strip()
        return status or None


async def _mission_status_map(mission_ids: set[int]) -> dict[int, str]:
    """One mission-list fetch -> ``{mission_id: status}`` for the given ids."""
    from services.gateway.main import IDENTITY_SVC, INTERNAL_SECRET, borrow_http_client

    async with borrow_http_client() as client:
        resp = await client.get(f"{IDENTITY_SVC}/api/raven/missions", headers={"X-Internal-Secret": INTERNAL_SECRET})
        if resp.status != 200:
            return {}
        missions = await resp.json()
    out: dict[int, str] = {}
    for mission in missions or []:
        try:
            mid = int(mission.get("id") or 0)
        except (TypeError, ValueError):
            continue
        if mid in mission_ids:
            out[mid] = str(mission.get("status") or "")
    return out


async def _stop_mission_for_cancel(mission_id: int) -> int:
    """Stop a dispatched mission through the existing mission cancel path.

    Reads the mission status FIRST: a plan can still record queued/running
    while the mission itself already reached a terminal state (the completion
    hook may not have reconciled yet). A terminal mission is never
    overwritten - stopping it is a safe no-op and the plan cancel proceeds.

    For an active mission it uses ``main._purge_mission_attempt`` (drops the
    mission's queued job and publishes the kill flag the agent loop checks
    between steps) and then finalizes the mission through the conditional
    transition endpoint (the same atomic guard the confirm/approve paths
    use), so a completion landing mid-cancel cannot be overwritten with
    "failed". Returns the number of jobs dropped. Raises on failure so the
    caller can fail the plan cancel closed instead of leaving a cancelled
    plan with a still-running mission.
    """
    from services.gateway.main import IDENTITY_SVC, INTERNAL_SECRET, _purge_mission_attempt, borrow_http_client

    status = await _fetch_mission_status(mission_id)
    if status is None:
        raise RuntimeError(f"mission #{mission_id} status unreadable; refusing to cancel blindly")
    if status in plans.MISSION_TERMINAL_STATUSES:
        # Already terminal (completed/failed/killed/cancelled/dismissed):
        # nothing is running, so there is nothing to stop and nothing to
        # overwrite. The plan cancel proceeds as a mission no-op.
        return 0

    dropped = await _purge_mission_attempt(mission_id)
    async with borrow_http_client() as client:
        # Conditional finalize: the transition only applies while the mission
        # is still in the status we read, so a late completion cannot be
        # clobbered. A 409 means the mission moved under us: re-read it -
        # terminal now is a no-op success; still active means the admin
        # should retry the cancel (fail closed rather than guess).
        resp = await client.post(
            f"{IDENTITY_SVC}/api/raven/missions/{mission_id}/transition",
            json={"from_status": status, "to_status": "failed"},
            headers={"X-Internal-Secret": INTERNAL_SECRET},
        )
        if resp.status == 409:
            current = await _fetch_mission_status(mission_id)
            if current in plans.MISSION_TERMINAL_STATUSES:
                return dropped
            raise RuntimeError(f"mission #{mission_id} changed to {current or 'unreadable'} during the cancel; retry")
        if resp.status != 200:
            raise RuntimeError(f"mission #{mission_id} could not be marked cancelled (HTTP {resp.status})")
        # Best effort: attach the operator-facing reason. The mission is
        # already terminal at this point, so this partial write (status is
        # left unset) cannot resurrect or overwrite it.
        try:
            patch = await client.patch(
                f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                json={"result": "Cancelled by user (fix plan cancelled)"},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
            )
            if patch.status != 200:
                log.warning("Mission #%s stopped but result text not saved: HTTP %s", mission_id, patch.status)
        except Exception as patch_e:
            log.warning("Mission #%s stopped but result text not saved: %s", mission_id, patch_e)
    return dropped


# ------------------------------------------------------------------- routes


@router.get("/api/admin/fix-plans")
async def list_fix_plans(request: Request, limit: int = 50, status: str = "", offset: int = 0):
    await _admin(request)
    try:
        plan_list = await plans.list_plans(limit=limit, status=status, offset=offset)
        plan_list = await _reconcile_plan_statuses(plan_list)
        return {"plans": plan_list}
    except Exception as exc:
        raise _plan_error(exc) from exc


async def _reconcile_plan_statuses(plan_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Best-effort lifecycle sync from mission status to plan status.

    Moves ``approved``/``queued``/``running`` plans to the status their
    mission actually has (``running``/``done``/``failed``) so a queued plan
    never stays queued forever after its mission finished. Costs a single
    mission-list fetch per refresh, and only when such plans exist. Any
    failure leaves the list unchanged (the completion hook in the background
    worker is the primary sync; this is the safety net).
    """
    wanted: set[int] = set()
    for plan in plan_list:
        if str(plan.get("status") or "") not in {"approved", "queued", "running"}:
            continue
        try:
            mission_id = int((plan.get("execution") or {}).get("mission_id") or 0)
        except (TypeError, ValueError):
            continue
        if mission_id:
            wanted.add(mission_id)
    if not wanted:
        return plan_list
    try:
        status_map = await _mission_status_map(wanted)
    except Exception as exc:
        log.warning("Fix plan lifecycle sync skipped (mission lookup failed): %s", exc)
        return plan_list
    out: list[dict[str, Any]] = []
    for plan in plan_list:
        try:
            mission_id = int((plan.get("execution") or {}).get("mission_id") or 0)
        except (TypeError, ValueError):
            mission_id = 0
        mission_status = status_map.get(mission_id) if mission_id else None
        if mission_status and plans.plan_status_for_mission(mission_status):
            with contextlib.suppress(Exception):
                plan = await plans.sync_plan_from_mission(plan, mission_status)
        out.append(plan)
    return out


@router.post("/api/admin/fix-plans")
async def create_fix_plan(request: Request):
    """Create a plan (analysis only). NO execution / NO Curator job is started."""
    actor, _ident = await _admin(request)
    body = await _json_body(request)
    try:
        plan = await plans.create_plan(
            brief=str(body.get("brief") or body.get("query") or ""),
            actor=actor,
            title=str(body.get("title") or ""),
            source=body.get("source") if isinstance(body.get("source"), dict) else {"type": "manual"},
            plan=body.get("plan"),
        )
    except Exception as exc:
        raise _plan_error(exc) from exc
    return {"status": "planned", "plan": plan}


@router.post("/api/admin/fix-plans/from-mission/{mission_id}")
async def create_fix_plan_from_mission(mission_id: int, request: Request):
    """Create a plan from an existing proposed admin_fix mission. NO dispatch."""
    actor, _ident = await _admin(request)
    from services.gateway.main import IDENTITY_SVC, INTERNAL_SECRET, borrow_http_client

    async with borrow_http_client() as client:
        resp = await client.get(f"{IDENTITY_SVC}/api/raven/missions", headers={"X-Internal-Secret": INTERNAL_SECRET})
        if resp.status != 200:
            raise HTTPException(status_code=resp.status, detail="Failed to load missions")
        missions = await resp.json()
    target = next((m for m in missions if int(m.get("id") or 0) == int(mission_id)), None)
    if not target:
        raise HTTPException(status_code=404, detail="Mission not found")
    if str(target.get("mission_type") or "") != "admin_fix":
        raise HTTPException(status_code=400, detail="Only admin_fix missions can be planned through this flow")

    brief = str(target.get("proposed_mission") or "").strip()
    source = {
        "type": "proposed_fix",
        "mission_id": int(mission_id),
        "target_container": target.get("target_container"),
        "error_summary": target.get("error_summary"),
        "proposed_mission": brief,
    }
    title = f"Fix {target.get('target_container') or 'service'}"
    try:
        # Avoid duplicate active plans for the same mission.
        existing = await plans.list_plans(limit=200)
        for plan in existing:
            src = plan.get("source") or {}
            if (
                str(src.get("type")) == "proposed_fix"
                and int(src.get("mission_id") or 0) == int(mission_id)
                and str(plan.get("status")) not in plans.TERMINAL
            ):
                return {"status": "planned", "plan": plan, "deduped": True}
        plan = await plans.create_plan(brief=brief or title, actor=actor, title=title, source=source)
    except Exception as exc:
        raise _plan_error(exc) from exc
    return {"status": "planned", "plan": plan}


@router.get("/api/admin/fix-plans/{plan_id}")
async def get_fix_plan(plan_id: str, request: Request):
    await _admin(request)
    try:
        plan = plans._require_plan(await plans.get_plan(plan_id), plan_id)
    except Exception as exc:
        raise _plan_error(exc) from exc
    return {"plan": plan}


@router.post("/api/admin/fix-plans/{plan_id}/discuss")
async def discuss_fix_plan(plan_id: str, request: Request):
    actor, _ident = await _admin(request)
    body = await _json_body(request)
    try:
        plan = await plans.add_discussion_message(
            plan_id=plan_id,
            actor=actor,
            content=str(body.get("content") or body.get("message") or ""),
            kind=str(body.get("kind") or "comment"),
        )
    except Exception as exc:
        raise _plan_error(exc) from exc
    return {"status": "ok", "plan": plan}


@router.patch("/api/admin/fix-plans/{plan_id}")
async def revise_fix_plan(plan_id: str, request: Request):
    actor, _ident = await _admin(request)
    body = await _json_body(request)
    try:
        plan = await plans.revise_plan(
            plan_id=plan_id,
            actor=actor,
            brief=body.get("brief"),
            title=body.get("title"),
            plan_content=body.get("plan"),
            status=body.get("status"),
        )
    except Exception as exc:
        raise _plan_error(exc) from exc
    return {"status": "ok", "plan": plan}


@router.post("/api/admin/fix-plans/{plan_id}/cancel")
async def cancel_fix_plan(plan_id: str, request: Request):
    """Cancel a plan, stopping any dispatched mission first.

    A queued/running plan's mission is stopped through the existing mission
    cancel path (purge + kill flag + Identity status) BEFORE the plan is
    marked cancelled, so a cancelled plan never leaves a running mission
    behind. If the mission cannot be stopped, the cancel fails (502) and the
    plan is left untouched rather than recording a cancellation that did not
    actually stop the work.
    """
    actor, _ident = await _admin(request)
    body = await _json_body(request)
    reason = str(body.get("reason") or "")
    stopped: int | None = None
    try:
        plan = plans._require_plan(await plans.get_plan(plan_id), plan_id)
        if str(plan.get("status") or "") in plans.TERMINAL:
            raise plans.PlanError(f"Plan {plan_id} is already {plan['status']}")
        execution = plan.get("execution") or {}
        try:
            mission_id = int(execution.get("mission_id") or 0)
        except (TypeError, ValueError):
            mission_id = 0
        dispatched = str(plan.get("status") or "") in {"approved", "queued", "running"} or str(
            execution.get("state") or ""
        ) in {"dispatching", "queued", "running"}
        if mission_id and dispatched:
            try:
                await _stop_mission_for_cancel(mission_id)
            except Exception as exc:
                log.exception("Could not stop mission #%s while cancelling plan %s", mission_id, plan_id)
                raise HTTPException(
                    status_code=502,
                    detail=f"Could not stop mission #{mission_id}; the plan was NOT cancelled: {exc}",
                ) from exc
            stopped = mission_id
        plan = await plans.mark_cancelled(plan_id=plan_id, actor=actor, reason=reason, stopped_mission_id=stopped)
    except Exception as exc:
        raise _plan_error(exc) from exc
    return {"status": "cancelled", "plan": plan, "stopped_mission_id": stopped}


@router.post("/api/admin/fix-plans/{plan_id}/confirm")
async def confirm_fix_plan(plan_id: str, request: Request):
    """Explicit admin confirmation. ONLY this starts actual work.

    The claim is atomic (compare-and-swap on the stored plan) and idempotent:
    a second concurrent confirm sees the fresh claim (409) or the already
    dispatched plan (200 ``already_started``) instead of dispatching twice,
    and a plan stuck in ``approved``/``not_started`` from a crashed earlier
    confirmation can simply be confirmed again to retry.
    """
    actor, ident = await _admin(request)
    # Confirm requires an authenticated admin (role resolved dynamically by
    # Identity). Never hardcode a username/admin.
    if not ident.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin only")

    try:
        plan = plans._require_plan(await plans.get_plan(plan_id), plan_id)
    except Exception as exc:
        raise _plan_error(exc) from exc

    source = plan.get("source") or {}
    source_type = str(source.get("type") or "manual")
    mission_id: int | None = None
    if source_type == "proposed_fix":
        mission_id = int(source.get("mission_id") or 0)
        if not mission_id:
            raise HTTPException(status_code=400, detail="proposed_fix plan is missing source.mission_id")

    # Atomic claim: confirmation + dispatching state in ONE write, or the
    # plan was already dispatched (idempotent, no second dispatch).
    try:
        claimed_plan, newly_claimed = await plans.claim_for_dispatch(
            plan_id=plan_id, actor=actor, mission_id=mission_id
        )
    except plans.PlanBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise _plan_error(exc) from exc
    if not newly_claimed:
        return {"status": "already_started", "plan": claimed_plan}

    try:
        if source_type == "proposed_fix":
            return await _start_proposed_fix_plan(
                claimed_plan, plan_id=plan_id, actor=actor, mission_id=int(mission_id or 0), ident=ident
            )
        return await _start_manual_plan(claimed_plan, plan_id=plan_id, actor=actor, ident=ident)
    except Exception as exc:
        with contextlib.suppress(Exception):
            await plans.mark_execution(plan_id=plan_id, actor=actor, state="failed", error=str(exc))
        if isinstance(exc, plans.PlanError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if isinstance(exc, HTTPException):
            raise
        log.exception("Admin fix plan confirm/start failed for %s", plan_id)
        raise HTTPException(status_code=500, detail=f"Failed to start confirmed plan: {exc}") from exc


async def _start_proposed_fix_plan(
    claimed: dict[str, Any], *, plan_id: str, actor: str, mission_id: int, ident: dict[str, Any]
) -> dict[str, Any]:
    """Dispatch an existing proposed-fix mission, claiming it first.

    The mission claim (``pending -> queued`` in Identity) is the same atomic
    guard the phone approve button uses, so the two paths can never both
    dispatch. If the mission is already claimed/running, its state is adopted
    into the plan instead of dispatching a second time.
    """
    from services.gateway.main import dispatch_admin_mission

    outcome, detail = await _claim_mission_pending(mission_id)
    if outcome == "already":
        mission_status = await _fetch_mission_status(mission_id)
        mapped = plans.plan_status_for_mission(mission_status or "")
        if mapped in {"queued", "running", "done"}:
            state = mapped
            error = None
        else:
            # failed / cancelled / dismissed / unknown: the mission will not
            # produce a result for this plan.
            state = "failed"
            error = f"Mission #{mission_id} is {mission_status or 'unreadable'}; adopting its state"
        plan = await plans.mark_execution(
            plan_id=plan_id,
            actor=actor,
            state=state,
            mission_id=mission_id,
            mission_status=mission_status or "",
            **({"error": error} if error else {"note": "mission already claimed by another path"}),
        )
        return {"status": "already_started", "plan": plan, "mission_id": mission_id}
    if outcome == "rejected":
        with contextlib.suppress(Exception):
            await plans.mark_execution(plan_id=plan_id, actor=actor, state="failed", error=detail)
        raise HTTPException(status_code=409, detail=detail)

    # We hold the mission claim (pending -> queued): safe to dispatch.
    try:
        result = await dispatch_admin_mission(mission_id, ident)
    except Exception:
        with contextlib.suppress(Exception):
            await _revert_mission_pending(mission_id)
        raise
    plan = await plans.mark_execution(
        plan_id=plan_id, actor=actor, state="queued", mission_id=mission_id, dispatch_result=result
    )
    return {"status": "started", "plan": plan, "result": result}


async def _start_manual_plan(
    claimed: dict[str, Any], *, plan_id: str, actor: str, ident: dict[str, Any]
) -> dict[str, Any]:
    """Create + enqueue the mission only now, after the atomic claim."""
    from services.gateway.main import _build_raven_system_prompt, _enqueue_user_mission, get_llm_settings

    brief = str(claimed.get("brief") or "").strip()
    if not brief:
        raise plans.PlanError("Plan brief is empty")
    system_prompt = await _build_raven_system_prompt(brief)
    settings = await get_llm_settings()
    coding_model = settings.get("coding_model") or settings.get("ollama_coding_model")
    if not coding_model:
        raise plans.PlanError("No coding model configured. Mission cannot be dispatched.")
    mission_data = await _enqueue_user_mission(
        query=brief,
        system=system_prompt,
        creds=ident,
        coding_model=coding_model,
    )
    plan = await plans.mark_execution(
        plan_id=plan_id,
        actor=actor,
        state="queued",
        mission_id=mission_data.get("id"),
        mission=mission_data,
    )
    return {"status": "started", "plan": plan, "mission": mission_data}
