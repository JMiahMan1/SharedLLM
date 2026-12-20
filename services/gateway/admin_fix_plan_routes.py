"""Admin Fix plan-first workflow routes.

All endpoints are admin-gated. No fix/work/Curator job is started before an
explicit admin confirmation (POST /.../{plan_id}/confirm).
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
    if isinstance(exc, plans.PlanError):
        msg = str(exc)
        status = 404 if "not found" in msg.lower() else 400
        return HTTPException(status_code=status, detail=msg)
    return HTTPException(status_code=500, detail=str(exc))


@router.get("/api/admin/fix-plans")
async def list_fix_plans(request: Request, limit: int = 50, status: str = ""):
    await _admin(request)
    try:
        return {"plans": await plans.list_plans(limit=limit, status=status)}
    except Exception as exc:
        raise _plan_error(exc) from exc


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
    actor, _ident = await _admin(request)
    body = await _json_body(request)
    try:
        plan = await plans.mark_cancelled(plan_id=plan_id, actor=actor, reason=str(body.get("reason") or ""))
    except Exception as exc:
        raise _plan_error(exc) from exc
    return {"status": "cancelled", "plan": plan}


@router.post("/api/admin/fix-plans/{plan_id}/confirm")
async def confirm_fix_plan(plan_id: str, request: Request):
    """Explicit admin confirmation. ONLY this starts actual work."""
    actor, ident = await _admin(request)
    # Confirm requires an authenticated admin (role resolved dynamically by
    # Identity). Never hardcode a username/admin.
    if not ident.get("is_admin"):
        raise HTTPException(status_code=403, detail="Admin only")

    try:
        plan = plans._require_plan(await plans.get_plan(plan_id), plan_id)
    except Exception as exc:
        raise _plan_error(exc) from exc

    # Mark approved first (audit trail) then start work. If start fails, record
    # failure explicitly.
    try:
        plan = await plans.mark_confirmed(plan_id=plan_id, actor=actor)
    except Exception as exc:
        raise _plan_error(exc) from exc

    source = plan.get("source") or {}
    source_type = str(source.get("type") or "manual")
    try:
        from services.gateway.main import (
            _build_raven_system_prompt,
            _enqueue_user_mission,
            dispatch_admin_mission,
            get_llm_settings,
        )

        if source_type == "proposed_fix":
            mission_id = int(source.get("mission_id") or 0)
            if not mission_id:
                raise plans.PlanError("proposed_fix plan is missing source.mission_id")
            result = await dispatch_admin_mission(mission_id, ident)
            plan = await plans.mark_execution(
                plan_id=plan_id,
                actor=actor,
                state="queued",
                mission_id=mission_id,
                dispatch_result=result,
            )
            return {"status": "started", "plan": plan, "result": result}

        # manual: create+enqueue a new mission only now (after confirmation).
        brief = str(plan.get("brief") or "").strip()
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
    except Exception as exc:
        with contextlib.suppress(Exception):
            await plans.mark_execution(plan_id=plan_id, actor=actor, state="failed", error=str(exc))
        if isinstance(exc, plans.PlanError):
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if isinstance(exc, HTTPException):
            raise
        log.exception("Admin fix plan confirm/start failed for %s", plan_id)
        raise HTTPException(status_code=500, detail=f"Failed to start confirmed plan: {exc}") from exc
