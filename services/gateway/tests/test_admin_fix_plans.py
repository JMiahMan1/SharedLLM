import json
import time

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

    # The route claims the mission (pending -> queued) before dispatching;
    # that conditional transition is the atomic guard against double dispatch.
    async def fake_claim(mission_id):
        assert mission_id == 55
        return "claimed", ""

    monkeypatch.setattr(routes, "_claim_mission_pending", fake_claim)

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

    async def fake_claim(mission_id):
        return "claimed", ""

    monkeypatch.setattr(routes, "_claim_mission_pending", fake_claim)

    revert_calls = []

    async def fake_revert(mission_id):
        revert_calls.append(mission_id)

    monkeypatch.setattr(routes, "_revert_mission_pending", fake_revert)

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
    # The claimed mission goes back to pending so it is not orphaned in queued.
    assert revert_calls == [55]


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


# ------------------------------------------------- atomic claim / recovery


@pytest.mark.asyncio
async def test_claim_is_atomic_and_persists_mission_id(fake_redis):
    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )
    claimed, newly = await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1", mission_id=55)
    assert newly is True
    # Confirmation happened atomically WITH the claim in one write.
    assert claimed["status"] == "approved"
    assert claimed["confirmed_by"] == "admin1"
    assert claimed["execution"]["state"] == "dispatching"
    # mission_id is persisted atomically with the claim (crash-recoverable).
    assert claimed["execution"]["mission_id"] == 55

    # A concurrent confirm while the claim is fresh must NOT dispatch again.
    with pytest.raises(plans.PlanBusy):
        await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin2", mission_id=55)

    # Once dispatch actually landed (queued), re-confirm is an idempotent
    # no-claim: the caller learns it was already started and must not
    # dispatch a second time.
    await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="queued", mission_id=55)
    again, newly2 = await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1", mission_id=55)
    assert newly2 is False
    assert again["execution"]["state"] == "queued"


@pytest.mark.asyncio
async def test_claim_retries_plan_stuck_in_approved_not_started(fake_redis):
    """Recovery: a plan confirmed but never dispatched (process death between
    the confirm write and the dispatch) can be confirmed again."""
    plan = await plans.create_plan(brief="Fix geo", actor="admin1")
    await plans.mark_confirmed(plan_id=plan["id"], actor="admin1")
    stored = await plans.get_plan(plan["id"])
    assert stored["status"] == "approved"
    assert stored["execution"]["state"] == "not_started"

    claimed, newly = await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin2")
    assert newly is True
    assert claimed["execution"]["state"] == "dispatching"
    assert claimed["confirmed_by"] == "admin2"  # the retrying admin re-confirms
    assert any(e["event"] == "reconfirmed" for e in claimed["audit"])


@pytest.mark.asyncio
async def test_claim_retries_stale_dispatching_claim(fake_redis):
    """Recovery: a claim whose process died mid-dispatch goes stale and the
    plan becomes retryable instead of wedged."""
    plan = await plans.create_plan(brief="Fix geo", actor="admin1")
    await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1")
    key = plans._plan_key(plan["id"])
    raw = json.loads(fake_redis.get(key))
    raw["execution"]["claimed_at"] = time.time() - plans.DISPATCH_STALE_SECONDS - 30
    fake_redis.set(key, json.dumps(raw))

    claimed, newly = await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin2")
    assert newly is True
    assert claimed["execution"]["claimed_by"] == "admin2"


@pytest.mark.asyncio
async def test_claim_refuses_terminal_plans(fake_redis):
    plan = await plans.create_plan(brief="Fix geo", actor="admin1")
    await plans.mark_cancelled(plan_id=plan["id"], actor="admin1")
    with pytest.raises(plans.PlanError):
        await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1")
    # and a late dispatch callback cannot resurrect a cancelled plan
    with pytest.raises(plans.PlanError):
        await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="queued", mission_id=1)


# ------------------------------------------------------- list_plans scan fix


@pytest.mark.asyncio
async def test_list_plans_status_filter_scans_beyond_newest_window(fake_redis):
    """The status filter must find matches buried under newer non-matching
    plans instead of only scanning a newest-limit*3 window of the index."""
    target = await plans.create_plan(brief="the matching one", actor="admin1")
    for i in range(8):
        noise = await plans.create_plan(brief=f"noise {i}", actor="admin1")
        await plans.mark_execution(plan_id=noise["id"], actor="admin1", state="done")

    # limit=2 with the old window scan would only look at the 6 newest entries
    # and never reach the target; a full filtered scan finds it.
    found = await plans.list_plans(status="awaiting_confirmation", limit=2)
    assert [p["id"] for p in found] == [target["id"]]

    # offset applies to the filtered order
    assert await plans.list_plans(status="awaiting_confirmation", limit=2, offset=1) == []
    done_ids = {p["id"] for p in await plans.list_plans(status="done", limit=50)}
    assert len(done_ids) == 8


# ------------------------------------------------------- lifecycle sync (3)


@pytest.mark.asyncio
async def test_on_mission_finished_syncs_plan_status(fake_redis):
    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )
    await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1", mission_id=55)
    await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="queued", mission_id=55)

    await plans.on_mission_finished(55, "completed")
    stored = await plans.get_plan(plan["id"])
    assert stored["status"] == "done"
    assert stored["execution"]["state"] == "done"
    assert stored["execution"]["mission_status"] == "completed"

    # A failed mission marks its plan failed (running/done/failed reachable).
    plan2 = await plans.create_plan(
        brief="Fix map", actor="admin1", source={"type": "proposed_fix", "mission_id": 56}
    )
    await plans.claim_for_dispatch(plan_id=plan2["id"], actor="admin1", mission_id=56)
    await plans.mark_execution(plan_id=plan2["id"], actor="admin1", state="queued", mission_id=56)
    await plans.on_mission_finished(56, "failed")
    assert (await plans.get_plan(plan2["id"]))["status"] == "failed"

    # Terminal plans are never resurrected by a late mission status.
    plan3 = await plans.create_plan(
        brief="Fix backup", actor="admin1", source={"type": "proposed_fix", "mission_id": 57}
    )
    await plans.claim_for_dispatch(plan_id=plan3["id"], actor="admin1", mission_id=57)
    await plans.mark_execution(plan_id=plan3["id"], actor="admin1", state="queued", mission_id=57)
    await plans.mark_cancelled(plan_id=plan3["id"], actor="admin1")
    await plans.on_mission_finished(57, "completed")
    assert (await plans.get_plan(plan3["id"]))["status"] == "cancelled"


@pytest.mark.asyncio
async def test_sync_plan_from_mission_never_moves_backwards(fake_redis):
    plan = await plans.create_plan(brief="Fix geo", actor="admin1")
    await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1")
    running = await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="running", mission_id=9)
    # A late "queued" mission read must not undo a running plan.
    await plans.sync_plan_from_mission(running, "queued")
    assert (await plans.get_plan(plan["id"]))["status"] == "running"
    # But a real completion still lands.
    await plans.sync_plan_from_mission(running, "completed")
    assert (await plans.get_plan(plan["id"]))["status"] == "done"


@pytest.mark.asyncio
async def test_on_mission_finished_never_raises(fake_redis):
    """The completion hook is best-effort: it must never raise into the
    worker even if the plan store is unreachable."""
    def _broken():
        raise RuntimeError("redis gone")

    import services.gateway.admin_fix_plans as mod

    original = mod._redis
    mod._redis = _broken
    try:
        await plans.on_mission_finished(55, "completed")  # must not raise
    finally:
        mod._redis = original


# ------------------------------------------------------ cancel semantics (2)


@pytest.mark.asyncio
async def test_route_cancel_stops_dispatched_mission_first(fake_redis, monkeypatch):
    from fastapi import HTTPException  # noqa: F401  (kept for symmetry)

    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    stop_calls = []

    async def fake_stop(mission_id):
        stop_calls.append(mission_id)
        return 1

    monkeypatch.setattr(routes, "_stop_mission_for_cancel", fake_stop)

    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )
    await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1", mission_id=55)
    await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="queued", mission_id=55)

    class Req:
        async def json(self):
            return {"reason": "changed my mind"}

    result = await routes.cancel_fix_plan(plan["id"], Req())
    # The mission stop path ran BEFORE the plan was marked cancelled.
    assert stop_calls == [55]
    assert result["status"] == "cancelled"
    assert result["stopped_mission_id"] == 55
    stored = await plans.get_plan(plan["id"])
    assert stored["status"] == "cancelled"
    assert stored["execution"]["stopped_mission_id"] == 55


@pytest.mark.asyncio
async def test_route_cancel_fails_closed_when_mission_cannot_be_stopped(fake_redis, monkeypatch):
    from fastapi import HTTPException

    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    async def fail_stop(mission_id):
        raise RuntimeError("mission store unreachable")

    monkeypatch.setattr(routes, "_stop_mission_for_cancel", fail_stop)

    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )
    await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1", mission_id=55)
    await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="queued", mission_id=55)

    class Req:
        async def json(self):
            return {}

    with pytest.raises(HTTPException) as exc:
        await routes.cancel_fix_plan(plan["id"], Req())
    assert exc.value.status_code == 502
    # The plan is NOT cancelled while its mission is still running.
    assert (await plans.get_plan(plan["id"]))["status"] == "queued"


@pytest.mark.asyncio
async def test_route_cancel_unstarted_plan_touches_no_mission(fake_redis, monkeypatch):
    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    stop_calls = []

    async def fake_stop(mission_id):
        stop_calls.append(mission_id)
        return 0

    monkeypatch.setattr(routes, "_stop_mission_for_cancel", fake_stop)

    plan = await plans.create_plan(brief="Fix geo", actor="admin1")

    class Req:
        async def json(self):
            return {}

    result = await routes.cancel_fix_plan(plan["id"], Req())
    assert stop_calls == []
    assert result["stopped_mission_id"] is None
    assert (await plans.get_plan(plan["id"]))["status"] == "cancelled"


# ------------------------------------- terminal-mission guard on cancel stop


@pytest.mark.asyncio
async def test_stop_mission_for_cancel_noops_when_mission_already_terminal(fake_redis, monkeypatch):
    """A plan can still record queued/running while its mission already
    completed (the completion hook has not reconciled yet). Cancelling the
    plan must NOT purge or overwrite the terminal mission - safe no-op."""
    import services.gateway.main as gateway_main
    from services.gateway import admin_fix_plan_routes as routes

    async def completed(_mission_id):
        return "completed"

    monkeypatch.setattr(routes, "_fetch_mission_status", completed)

    purge_calls = []

    async def fake_purge(mission_id):
        purge_calls.append(mission_id)
        return 0

    monkeypatch.setattr(gateway_main, "_purge_mission_attempt", fake_purge)

    assert await routes._stop_mission_for_cancel(55) == 0
    # Nothing purged, nothing written: the completed mission is untouched.
    assert purge_calls == []


@pytest.mark.asyncio
async def test_stop_mission_for_cancel_fails_closed_when_status_unreadable(fake_redis, monkeypatch):
    """Without a readable status we cannot prove the mission is terminal, so
    the cancel fails closed instead of overwriting blindly."""
    import services.gateway.main as gateway_main
    from services.gateway import admin_fix_plan_routes as routes

    async def unreadable(_mission_id):
        return None

    monkeypatch.setattr(routes, "_fetch_mission_status", unreadable)

    purge_calls = []

    async def fake_purge(mission_id):
        purge_calls.append(mission_id)
        return 0

    monkeypatch.setattr(gateway_main, "_purge_mission_attempt", fake_purge)

    with pytest.raises(RuntimeError):
        await routes._stop_mission_for_cancel(55)
    assert purge_calls == []


@pytest.mark.asyncio
async def test_stop_mission_for_cancel_stops_active_mission_conditionally(fake_redis, monkeypatch):
    """An active mission is purged, then finalized through the conditional
    transition endpoint (from the status we read), never an unconditional
    status overwrite."""
    import services.gateway.main as gateway_main
    from services.gateway import admin_fix_plan_routes as routes

    async def running(_mission_id):
        return "running"

    monkeypatch.setattr(routes, "_fetch_mission_status", running)

    writes = []

    class FakeResp:
        def __init__(self, status=200):
            self.status = status

    class FakeClient:
        async def post(self, url, json=None, headers=None):
            writes.append(("POST", url, json))
            return FakeResp(200)

        async def patch(self, url, json=None, headers=None):
            writes.append(("PATCH", url, json))
            return FakeResp(200)

    def fake_get_http_client():
        return FakeClient()

    monkeypatch.setattr(gateway_main, "get_http_client", fake_get_http_client)

    purge_calls = []

    async def fake_purge(mission_id):
        purge_calls.append(mission_id)
        return 2

    monkeypatch.setattr(gateway_main, "_purge_mission_attempt", fake_purge)

    dropped = await routes._stop_mission_for_cancel(55)
    assert dropped == 2
    assert purge_calls == [55]
    # The status write is conditional on the status we read: no clobber race.
    transitions = [w for w in writes if w[0] == "POST" and w[1].endswith("/transition")]
    assert transitions == [("POST", transitions[0][1], {"from_status": "running", "to_status": "failed"})]
    # The operator-facing reason is attached as a partial write (no status).
    patches = [w for w in writes if w[0] == "PATCH"]
    assert len(patches) == 1
    assert "status" not in (patches[0][2] or {})


@pytest.mark.asyncio
async def test_stop_mission_for_cancel_treats_mid_cancel_completion_as_noop(fake_redis, monkeypatch):
    """Race: the mission completes between the status read and the finalize.
    The conditional transition 409s, the re-read shows a terminal mission, and
    the stop is a no-op success instead of an overwrite."""
    import services.gateway.main as gateway_main
    from services.gateway import admin_fix_plan_routes as routes

    statuses = ["running", "completed"]

    async def flaky_status(_mission_id):
        return statuses.pop(0)

    monkeypatch.setattr(routes, "_fetch_mission_status", flaky_status)

    class FakeResp:
        def __init__(self, status):
            self.status = status

    class FakeClient:
        async def post(self, url, json=None, headers=None):
            return FakeResp(409)  # mission moved under us

        async def patch(self, url, json=None, headers=None):
            raise AssertionError("must not PATCH a mission that completed mid-cancel")

    def fake_get_http_client():
        return FakeClient()

    monkeypatch.setattr(gateway_main, "get_http_client", fake_get_http_client)

    async def fake_purge(mission_id):
        return 0

    monkeypatch.setattr(gateway_main, "_purge_mission_attempt", fake_purge)

    # No-op success: the mission reached a terminal state on its own.
    assert await routes._stop_mission_for_cancel(55) == 0


@pytest.mark.asyncio
async def test_route_cancel_does_not_overwrite_completed_mission(fake_redis, monkeypatch):
    """Reviewer scenario end to end: the plan still records queued while the
    mission already completed. Cancelling the plan succeeds and leaves the
    completed mission exactly as it is."""
    import services.gateway.main as gateway_main
    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    async def completed(_mission_id):
        return "completed"

    monkeypatch.setattr(routes, "_fetch_mission_status", completed)

    purge_calls = []

    async def fake_purge(mission_id):
        purge_calls.append(mission_id)
        return 0

    monkeypatch.setattr(gateway_main, "_purge_mission_attempt", fake_purge)

    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )
    await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1", mission_id=55)
    await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="queued", mission_id=55)

    class Req:
        async def json(self):
            return {}

    result = await routes.cancel_fix_plan(plan["id"], Req())
    assert result["status"] == "cancelled"
    # The completed mission was neither purged nor overwritten.
    assert purge_calls == []
    assert (await plans.get_plan(plan["id"]))["status"] == "cancelled"


# ------------------------------------------- double-dispatch guards on confirm


@pytest.mark.asyncio
async def test_route_confirm_concurrent_second_confirm_is_busy(fake_redis, monkeypatch):
    from fastapi import HTTPException

    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )
    # First confirm claimed the plan and is mid-dispatch...
    await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1", mission_id=55)

    class Req:
        async def json(self):
            return {}

    # ...the second concurrent confirm gets 409 instead of a second dispatch.
    with pytest.raises(HTTPException) as exc:
        await routes.confirm_fix_plan(plan["id"], Req())
    assert exc.value.status_code == 409


@pytest.mark.asyncio
async def test_route_confirm_adopts_mission_claimed_by_another_path(fake_redis, monkeypatch):
    """If the phone approve button (or any other path) already claimed the
    mission, confirm adopts its state and never dispatches twice."""
    import services.gateway.main as gateway_main
    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    dispatch_calls = []

    async def fake_dispatch(mission_id, creds):
        dispatch_calls.append(mission_id)
        return {"status": "SUCCESS"}

    monkeypatch.setattr(gateway_main, "dispatch_admin_mission", fake_dispatch)

    async def already(_mission_id):
        return "already", ""

    monkeypatch.setattr(routes, "_claim_mission_pending", already)

    async def completed_status(_mission_id):
        return "completed"

    monkeypatch.setattr(routes, "_fetch_mission_status", completed_status)

    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )

    class Req:
        async def json(self):
            return {}

    result = await routes.confirm_fix_plan(plan["id"], Req())
    assert dispatch_calls == []
    assert result["status"] == "already_started"
    stored = await plans.get_plan(plan["id"])
    assert stored["status"] == "done"
    assert stored["execution"]["mission_id"] == 55


@pytest.mark.asyncio
async def test_route_confirm_rejected_mission_claim_reports_409(fake_redis, monkeypatch):
    from fastapi import HTTPException

    import services.gateway.main as gateway_main
    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    dispatch_calls = []

    async def fake_dispatch(mission_id, creds):
        dispatch_calls.append(mission_id)
        return {"status": "SUCCESS"}

    monkeypatch.setattr(gateway_main, "dispatch_admin_mission", fake_dispatch)

    async def rejected(_mission_id):
        return "rejected", "Mission #55 is completed; only a pending mission can be started from a plan"

    monkeypatch.setattr(routes, "_claim_mission_pending", rejected)

    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )

    class Req:
        async def json(self):
            return {}

    with pytest.raises(HTTPException) as exc:
        await routes.confirm_fix_plan(plan["id"], Req())
    assert exc.value.status_code == 409
    assert dispatch_calls == []
    stored = await plans.get_plan(plan["id"])
    assert stored["status"] == "failed"
    assert "completed" in (stored["execution"].get("error") or "")


# ------------------------------------------------- list route reconciliation


@pytest.mark.asyncio
async def test_route_list_reconciles_queued_plan_from_mission_status(fake_redis, monkeypatch):
    from services.gateway import admin_fix_plan_routes as routes

    async def _admin(request):
        return "admin1", {"user": "admin1", "is_admin": True}

    monkeypatch.setattr(routes, "_admin", _admin)

    async def mission_map(ids):
        return {55: "completed"}

    monkeypatch.setattr(routes, "_mission_status_map", mission_map)

    plan = await plans.create_plan(
        brief="Fix geo", actor="admin1", source={"type": "proposed_fix", "mission_id": 55}
    )
    await plans.claim_for_dispatch(plan_id=plan["id"], actor="admin1", mission_id=55)
    await plans.mark_execution(plan_id=plan["id"], actor="admin1", state="queued", mission_id=55)

    class Req:
        pass

    result = await routes.list_fix_plans(Req(), limit=50)
    assert result["plans"][0]["status"] == "done"
    # The reconciled status is persisted, not just patched in the response.
    assert (await plans.get_plan(plan["id"]))["status"] == "done"
