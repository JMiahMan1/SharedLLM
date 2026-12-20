import fakeredis
import pytest

from services.gateway import admin_fix_plans as plans


@pytest.fixture
def fake_redis(monkeypatch):
    store = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(plans, "_redis", lambda: store)
    return store


@pytest.mark.asyncio
async def test_create_plan_is_analysis_only_no_execution(fake_redis):
    plan = await plans.create_plan(brief="Investigate geo restart loop", actor="admin1", source={"type": "manual"})

    assert plan["status"] == "awaiting_confirmation"
    assert plan["brief"] == "Investigate geo restart loop"
    assert plan["created_by"] == "admin1"
    assert plan["execution"]["state"] == "not_started"
    assert plan["discussion"] == []
    # structured plan skeleton present
    assert "problem_goals" in plan["plan"]
    assert plan["plan"]["proposed_approach"]
    assert plan["plan"]["test_plan"]


@pytest.mark.asyncio
async def test_discuss_and_revise_creates_new_version_and_keeps_unconfirmed(fake_redis):
    plan = await plans.create_plan(brief="Fix backup failure", actor="admin1")
    plan_id = plan["id"]

    discussed = await plans.add_discussion_message(plan_id=plan_id, actor="admin1", content="What logs show the failure?", kind="question")
    assert discussed["status"] == "discussing"
    assert len(discussed["discussion"]) == 1
    assert discussed["discussion"][0]["content"] == "What logs show the failure?"

    revised = await plans.revise_plan(
        plan_id=plan_id,
        actor="admin1",
        brief="Fix backup failure after checking logs",
        plan_content={"problem_goals": "Backup fails on schedule.", "open_questions": ["Which container owns the cron?"]},
    )
    assert revised["status"] == "awaiting_confirmation"
    assert revised["brief"] == "Fix backup failure after checking logs"
    assert revised["plan"]["problem_goals"] == "Backup fails on schedule."
    assert len(revised["versions"]) == 1
    assert revised["versions"][0]["snapshot"]["brief"] == "Fix backup failure"
    # still no execution
    assert revised["execution"]["state"] == "not_started"


@pytest.mark.asyncio
async def test_confirm_marks_approved_without_starting_work(fake_redis):
    plan = await plans.create_plan(brief="Fix map crash", actor="admin1")
    confirmed = await plans.mark_confirmed(plan_id=plan["id"], actor="admin2")

    assert confirmed["status"] == "approved"
    assert confirmed["confirmed_by"] == "admin2"
    assert confirmed["confirmed_at"] is not None
    # confirm alone does not execute work
    assert confirmed["execution"]["state"] == "not_started"


@pytest.mark.asyncio
async def test_cancel_blocks_later_confirm(fake_redis):
    plan = await plans.create_plan(brief="Fix X", actor="admin1")
    cancelled = await plans.mark_cancelled(plan_id=plan["id"], actor="admin1", reason="not needed")
    assert cancelled["status"] == "cancelled"

    with pytest.raises(plans.PlanError):
        await plans.mark_confirmed(plan_id=plan["id"], actor="admin1")


@pytest.mark.asyncio
async def test_queue_lists_newest_first_and_filters_status(fake_redis):
    p1 = await plans.create_plan(brief="first", actor="admin1")
    p2 = await plans.create_plan(brief="second", actor="admin1")
    await plans.mark_cancelled(plan_id=p1["id"], actor="admin1")

    all_plans = await plans.list_plans()
    # p1 was updated most recently (cancelled), so it sorts first.
    assert [p["id"] for p in all_plans][:2] == [p1["id"], p2["id"]]

    cancelled = await plans.list_plans(status="cancelled")
    assert [p["id"] for p in cancelled] == [p1["id"]]

    awaiting = await plans.list_plans(status="awaiting_confirmation")
    assert [p["id"] for p in awaiting] == [p2["id"]]


@pytest.mark.asyncio
async def test_mark_execution_records_handoff_and_failure(fake_redis):
    plan = await plans.create_plan(brief="Fix Y", actor="admin1")
    await plans.mark_confirmed(plan_id=plan["id"], actor="admin1")
    queued = await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="queued", mission_id=77)
    assert queued["status"] == "queued"
    assert queued["execution"]["mission_id"] == 77

    failed = await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="failed", error="dispatch exploded")
    assert failed["status"] == "failed"
    assert failed["execution"]["error"] == "dispatch exploded"


@pytest.mark.asyncio
async def test_route_create_plan_requires_admin(fake_redis, monkeypatch):
    from fastapi import HTTPException

    from services.gateway import admin_fix_plan_routes as routes

    async def _not_admin(request):
        raise HTTPException(status_code=403, detail="Admin only")

    monkeypatch.setattr(routes, "_admin", _not_admin)

    class Req:
        async def json(self):
            return {"brief": "x"}

    with pytest.raises(HTTPException) as exc:
        await routes.create_fix_plan(Req())
    assert exc.value.status_code == 403


@pytest.mark.asyncio
async def test_route_confirm_starts_only_after_explicit_confirm(fake_redis, monkeypatch):
    """No dispatch on create; dispatch happens only on confirm (admin-gated)."""
    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    dispatch_calls = []

    async def fake_dispatch_admin_mission(mission_id, creds):
        dispatch_calls.append((mission_id, creds))
        return {"status": "SUCCESS", "message": "Mission dispatched."}

    # Create a proposed_fix plan (no dispatch)
    plan = await plans.create_plan(
        brief="Fix geo",
        actor="admin1",
        source={"type": "proposed_fix", "mission_id": 55, "target_container": "geo"},
    )
    assert dispatch_calls == []
    assert plan["status"] == "awaiting_confirmation"

    # Monkeypatch the lazy imports used inside confirm handler
    import services.gateway.main as gateway_main

    monkeypatch.setattr(gateway_main, "dispatch_admin_mission", fake_dispatch_admin_mission)

    class Req:
        async def json(self):
            return {}

    result = await routes.confirm_fix_plan(plan["id"], Req())
    assert dispatch_calls == [(55, {"user": "admin1", "is_admin": True})]
    assert result["status"] == "started"
    assert result["plan"]["status"] == "queued"
    assert result["plan"]["confirmed_by"] == "admin1"


@pytest.mark.asyncio
async def test_route_confirm_rejects_non_admin(fake_redis, monkeypatch):
    from fastapi import HTTPException

    from services.gateway import admin_fix_plan_routes as routes

    plan = await plans.create_plan(brief="Fix geo", actor="admin1")

    async def _not_admin(request):
        raise HTTPException(status_code=403, detail="Admin only")

    monkeypatch.setattr(routes, "_admin", _not_admin)

    class Req:
        async def json(self):
            return {}

    with pytest.raises(HTTPException) as exc:
        await routes.confirm_fix_plan(plan["id"], Req())
    assert exc.value.status_code == 403

    # plan remains unconfirmed
    stored = await plans.get_plan(plan["id"])
    assert stored["status"] == "awaiting_confirmation"
    assert stored["confirmed_by"] is None


@pytest.mark.asyncio
async def test_route_confirm_reports_failure_without_losing_plan(fake_redis, monkeypatch):
    from fastapi import HTTPException

    import services.gateway.main as gateway_main
    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    async def boom(mission_id, creds):
        raise RuntimeError("dispatch exploded")

    monkeypatch.setattr(gateway_main, "dispatch_admin_mission", boom)

    plan = await plans.create_plan(
        brief="Fix geo",
        actor="admin1",
        source={"type": "proposed_fix", "mission_id": 55},
    )

    class Req:
        async def json(self):
            return {}

    with pytest.raises(HTTPException) as exc:
        await routes.confirm_fix_plan(plan["id"], Req())
    assert exc.value.status_code == 500
    assert "dispatch exploded" in str(exc.value.detail)

    stored = await plans.get_plan(plan["id"])
    assert stored["status"] == "failed"
    assert stored["confirmed_by"] == "admin1"
    assert stored["execution"]["state"] == "failed"


@pytest.mark.asyncio
async def test_execute_raven_mission_creates_plan_without_dispatch(fake_redis, monkeypatch):
    """The legacy execute endpoint is now plan-first: no work starts."""
    from unittest.mock import MagicMock

    import services.gateway.main as gateway_main

    async def fake_resolve_identity(request):
        return {"user": "admin1", "is_admin": True}

    dispatch_calls = []

    async def fake_dispatch(id, creds):
        dispatch_calls.append((id, creds))
        return {"status": "SUCCESS"}

    # fake mission lookup
    class _Resp:
        status = 200

        async def json(self):
            return [{"id": 55, "mission_type": "admin_fix", "target_container": "geo", "error_summary": "boom", "proposed_mission": "fix geo"}]

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class _Client:
        async def get(self, *a, **k):
            return _Resp()

    class _Ctx:
        async def __aenter__(self):
            return _Client()

        async def __aexit__(self, *a):
            return False

    monkeypatch.setattr(gateway_main, "_resolve_identity_from_request", fake_resolve_identity)
    monkeypatch.setattr(gateway_main, "borrow_http_client", lambda: _Ctx())
    monkeypatch.setattr(gateway_main, "dispatch_admin_mission", fake_dispatch)

    request = MagicMock()
    result = await gateway_main.execute_raven_mission(55, request)

    assert result["status"] == "planned"
    assert "plan" in result
    assert result["plan"]["status"] == "awaiting_confirmation"
    assert result["plan"]["source"]["mission_id"] == 55
    assert dispatch_calls == []  # NO dispatch before confirmation
