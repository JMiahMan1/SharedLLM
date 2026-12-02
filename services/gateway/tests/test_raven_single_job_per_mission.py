"""Exactly one job runs a mission, even across a restart.

Mission #10 (2026-12-01 22:48) ran twice: a deploy restarted the gateway,
orphan recovery enqueued a second job for the mission the first one was still
running, ~80 s later the lease sweeper re-queued the first job (its worker had
died with the old process), and both jobs reached the TIER3 lock. The post-lock
code patched the mission back to ``executing`` and cleared the kill flag without
checking anything, so the second run redid a finished mission.

Three guards make that impossible for any mission: an ownership claim taken
under the TIER3 lock before any mission state is touched, a refusal to re-run a
mission that is already terminal (unless the payload is a deliberate retry), and
an orphan recovery that will not enqueue a job when one already exists - the
existing job keeps the checkpoint and lease recovery resumes it.
"""

import asyncio
import time
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock

import pytest
import redis.asyncio as redis_asyncio

import services.gateway.background_worker as bw
from services.gateway import agent_loop, local_ai, messaging
from services.gateway.messaging import (
    _CLAIM_JOB,
    _TAKE_OWNERSHIP,
    InferenceJobQueue,
)
from services.gateway.tests.test_mission_preemption import (
    FakeHttp,
    FakeRedis,
    FakeResponse,
    _mission_payload,
    _run_loop,
    _stop,
    _wait_until,
)

OWNER_PREFIX = "raven:mission:owner:"


# --- Identity and Redis, as the mission tests build them ----------------------


class MissionHttp(FakeHttp):
    """FakeHttp that also keeps the mission records Identity would hold."""

    def __init__(self, missions=None):
        super().__init__()
        self.missions: dict[int, dict] = {int(k): dict(v) for k, v in (missions or {}).items()}

    @staticmethod
    def _mission_id(url: str) -> int | None:
        tail = url.rstrip("/").rsplit("/", 1)[-1]
        return int(tail) if tail.isdigit() else None

    async def get(self, url, headers=None, **kw):
        if url.rstrip("/").endswith("/api/raven/missions"):
            return FakeResponse(200, [dict(m) for m in self.missions.values()])
        record = self.missions.get(self._mission_id(url))
        if record is None:
            return FakeResponse(404, {"detail": "Mission not found"})
        return FakeResponse(200, dict(record))

    async def patch(self, url, json=None, headers=None, **kw):
        resp = await super().patch(url, json=json, headers=headers, **kw)
        mid = self._mission_id(url)
        if mid is not None and "/missions/" in url:
            self.missions.setdefault(mid, {"id": mid}).update(json or {})
        return resp

    def mission_statuses(self, mission_id):
        return [body.get("status") for url, body in self.patches if url.endswith(f"/missions/{mission_id}")]


class OwnerRedis(FakeRedis):
    """FakeRedis that also runs the mission-ownership script (a Python twin)."""

    async def eval(self, script, numkeys, *args):
        if script == _TAKE_OWNERSHIP:
            key, holder, new_job, ttl = args
            if self.strings.get(key) == holder:
                self.strings[key] = new_job
                self.ttls[key] = int(ttl)
                return 1
            return 0
        assert script == _CLAIM_JOB or "redis.call('del'" in script
        return await super().eval(script, numkeys, *args)


@pytest.fixture
def world(monkeypatch):
    fake_redis = OwnerRedis()
    http = MissionHttp()

    @asynccontextmanager
    async def shared_client():
        yield http

    async def nothing(*a, **k):
        return None

    monkeypatch.setattr(redis_asyncio, "from_url", lambda *a, **k: fake_redis)
    monkeypatch.setattr(agent_loop, "_redis_cmd", None)
    monkeypatch.setattr(bw, "_shared_http_client", shared_client)
    monkeypatch.setattr(bw, "_mission_deadline", nothing)
    monkeypatch.setattr(bw, "_capture_mission_artifacts", nothing)
    monkeypatch.setattr(bw.notices, "mission_finished", nothing)
    monkeypatch.setattr(bw, "push_mission", nothing)
    monkeypatch.setattr(bw.RavenWorker, "_dispatch_chained_missions", nothing)
    monkeypatch.setattr(agent_loop, "PAUSE_POLL_SECONDS", 0.01)
    # Module-global asyncio primitives; every test has a fresh event loop.
    monkeypatch.setattr(bw, "TIER2_SEMAPHORE", asyncio.Semaphore(3))
    monkeypatch.setattr(bw, "TIER3_LOCK", asyncio.Lock())
    monkeypatch.setattr(messaging, "_raven_missions", {})
    monkeypatch.setattr(messaging, "_preemptors", {})
    # An earlier outage test can leave the local AI marked down; a paused queue
    # would stall every assertion below and is not what these tests are about.
    monkeypatch.setattr(local_ai.LLM, "is_down", lambda: False)

    queue = InferenceJobQueue("redis://fake")
    queue._redis = fake_redis
    worker = bw.RavenWorker()
    worker.job_queue = queue
    worker.is_running = True
    worker._last_reap = time.time()
    return worker, queue, fake_redis, http


async def _job_status(queue, job_id):
    job = await queue.get_job_status(job_id)
    return job["status"] if job else None


async def _wait_for_job_status(queue, job_id, want, timeout=3.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        if await _job_status(queue, job_id) == want:
            return
        if loop.time() > deadline:
            raise AssertionError(
                f"job {job_id} never became {want!r} (it is {await _job_status(queue, job_id)!r})"
            )
        await asyncio.sleep(0.01)


async def _runs_mission(monkeypatch, runs, release=None, result=None, started=None):
    """Point orchestration at a recorder instead of the real agent loop."""

    async def orchestration(payload, chunk_callback=None):
        runs.append(payload["_mission_id"])
        if started is not None:
            started.set()
        if release is not None:
            await release.wait()
        if result is not None:
            return result
        return "Mission complete. Built game.py and a README; both run cleanly."

    monkeypatch.setattr(bw, "process_full_orchestration", orchestration)


async def _live_holder(fake_redis, mission_id, holder="job-A"):
    """A foreign job that owns the mission and whose lease is still alive."""
    await fake_redis.set(f"{OWNER_PREFIX}{mission_id}", holder, ex=120)
    await fake_redis.set(f"raven:lease:{holder}", str(time.time()), ex=120)
    return holder


# --- The restart race ---------------------------------------------------------


async def test_a_restart_during_a_mission_enqueues_no_second_job(world, monkeypatch):
    worker, queue, fake_redis, http = world
    from services.gateway import main as gateway_main

    monkeypatch.setattr(gateway_main, "_build_raven_system_prompt", AsyncMock(return_value="SYSTEM"))
    http.missions[9] = {
        "id": 9,
        "status": "executing",
        "proposed_mission": "Build a small game",
        "coding_model": "m",
    }
    runs: list[int] = []
    await _runs_mission(monkeypatch, runs)

    job_a = await queue.enqueue_job("alice", _mission_payload(9))
    assert (await queue.claim_job())["job_id"] == job_a
    # The deploy killed the worker that held job A: only its lease lapses, the
    # record and the processing entry survive in Redis.
    fake_redis.strings.pop(f"{queue.LEASE_PREFIX}{job_a}", None)
    fake_redis.ttls.pop(f"{queue.LEASE_PREFIX}{job_a}", None)

    await worker._recover_orphaned_missions()

    # The mission already has a job, so nothing new was enqueued (and the
    # mission was not demoted to "queued" under the job that is still in it).
    assert await queue.find_jobs_for_mission(9) == [job_a]
    assert "queued" not in http.mission_statuses(9)

    supervisor = await _run_loop(worker)
    try:
        await _wait_until(lambda: "completed" in http.mission_statuses(9))
        await asyncio.sleep(0.3)  # a second job would have run by now
    finally:
        await _stop(worker, supervisor)

    assert runs == [9]
    assert http.mission_statuses(9) == ["executing", "completed"]
    records = [k for k in fake_redis.strings if k.startswith(queue.JOB_PREFIX)]
    assert len(records) == 1


async def test_orphan_recovery_still_enqueues_a_mission_with_no_job(world, monkeypatch):
    """Control: recovery works here, so the skip above is the fix, not a broken fixture."""
    worker, queue, _fake_redis, http = world
    from services.gateway import main as gateway_main

    monkeypatch.setattr(gateway_main, "_build_raven_system_prompt", AsyncMock(return_value="SYSTEM"))
    http.missions[31] = {
        "id": 31,
        "status": "executing",
        "proposed_mission": "Build a small game",
        "coding_model": "m",
    }

    await worker._recover_orphaned_missions()

    assert len(await queue.find_jobs_for_mission(31)) == 1
    assert http.mission_statuses(31) == ["queued"]


# --- Two jobs, one mission ----------------------------------------------------


async def test_a_second_job_for_a_mission_another_job_owns_is_cancelled(world, monkeypatch):
    worker, queue, fake_redis, http = world
    runs: list[int] = []
    await _runs_mission(monkeypatch, runs)
    holder = await _live_holder(fake_redis, 7)

    job_b = await queue.enqueue_job("alice", _mission_payload(7))
    claimed = await queue.claim_job()
    await worker._process_inference_job(claimed)

    job = await queue.get_job_status(job_b)
    assert job["status"] == "cancelled"
    assert job["error"] == f"duplicate job for mission 7 (owned by {holder})"
    assert runs == []
    assert http.mission_statuses(7) == []  # mission state untouched
    assert fake_redis.strings[f"{OWNER_PREFIX}7"] == holder  # A still owns it
    assert await queue.find_jobs_for_mission(7) == []  # nothing left to re-run


async def test_two_jobs_for_one_mission_end_with_exactly_one_run(world, monkeypatch):
    worker, queue, fake_redis, http = world
    started = asyncio.Event()
    release = asyncio.Event()
    runs: list[int] = []
    await _runs_mission(monkeypatch, runs, release=release, started=started)

    await queue.enqueue_job("alice", _mission_payload(7))
    supervisor = await _run_loop(worker)
    try:
        await asyncio.wait_for(started.wait(), timeout=3)
        second = await queue.enqueue_job("alice", _mission_payload(7))
        # The second job is claimed and parks behind the TIER3 lock.
        await _wait_until(lambda: second in fake_redis.lists.get(queue.PROCESSING_KEY, []))
        release.set()
        # Whichever way it meets the first job (the claim, or the terminal
        # status the first job wrote), the second one ends as a duplicate.
        await _wait_for_job_status(queue, second, "cancelled")
        await _wait_until(lambda: "completed" in http.mission_statuses(7))
    finally:
        release.set()
        await _stop(worker, supervisor)

    assert runs == [7]
    assert http.mission_statuses(7) == ["executing", "completed"]
    job = await queue.get_job_status(second)
    assert job["error"].startswith("duplicate job for mission 7") or job["error"] == "mission already completed"


# --- A finished mission is not re-run ----------------------------------------


async def test_a_job_for_a_finished_mission_is_cancelled_without_running_it(world, monkeypatch):
    worker, queue, fake_redis, http = world
    http.missions[11] = {
        "id": 11,
        "status": "completed",
        "proposed_mission": "Build a small game",
        "coding_model": "m",
    }
    runs: list[int] = []
    await _runs_mission(monkeypatch, runs)

    job_id = await queue.enqueue_job("alice", _mission_payload(11))
    supervisor = await _run_loop(worker)
    try:
        await _wait_for_job_status(queue, job_id, "cancelled")
    finally:
        await _stop(worker, supervisor)

    job = await queue.get_job_status(job_id)
    assert job["error"] == "mission already completed"
    assert runs == []
    assert http.mission_statuses(11) == []  # not even an "executing" patch
    assert f"{OWNER_PREFIX}11" not in fake_redis.strings


async def test_a_retry_job_runs_even_when_the_mission_looks_finished(world, monkeypatch):
    """``_retry_count`` is a deliberate new job: it is never skipped."""
    worker, queue, _fake_redis, http = world
    http.missions[13] = {
        "id": 13,
        "status": "completed",
        "proposed_mission": "Build a small game",
        "coding_model": "m",
    }
    runs: list[int] = []
    await _runs_mission(monkeypatch, runs)

    payload = _mission_payload(13)
    payload["_retry_count"] = 1
    await queue.enqueue_job("alice", payload)
    supervisor = await _run_loop(worker)
    try:
        await _wait_until(lambda: "completed" in http.mission_statuses(13))
    finally:
        await _stop(worker, supervisor)

    assert runs == [13]
    assert http.mission_statuses(13) == ["executing", "completed"]


# --- The claim is released when the job ends ---------------------------------


async def test_the_claim_is_released_when_a_mission_succeeds(world, monkeypatch):
    worker, queue, fake_redis, http = world
    runs: list[int] = []
    await _runs_mission(monkeypatch, runs)

    await queue.enqueue_job("alice", _mission_payload(14))
    supervisor = await _run_loop(worker)
    try:
        await _wait_until(lambda: "completed" in http.mission_statuses(14))
        await _wait_until(lambda: f"{OWNER_PREFIX}14" not in fake_redis.strings)
    finally:
        await _stop(worker, supervisor)

    assert runs == [14]


async def test_the_claim_is_released_when_a_mission_fails(world, monkeypatch):
    worker, queue, fake_redis, http = world
    await _runs_mission(
        monkeypatch,
        [],
        result=(
            "SYSTEM ERROR: Inference failed after multiple retries. Detail: Ollama stream "
            "HTTP 500: Internal Server Error. Please check the LLM provider status."
        ),
    )

    await queue.enqueue_job("alice", _mission_payload(15))
    supervisor = await _run_loop(worker)
    try:
        await _wait_until(lambda: "failed" in http.mission_statuses(15))
        await _wait_until(lambda: f"{OWNER_PREFIX}15" not in fake_redis.strings)
    finally:
        await _stop(worker, supervisor)


async def test_the_claim_is_released_when_a_job_raises(world, monkeypatch):
    worker, queue, fake_redis, _http = world

    async def boom(payload, chunk_callback=None):
        raise RuntimeError("orchestration exploded")

    monkeypatch.setattr(bw, "process_full_orchestration", boom)

    job_id = await queue.enqueue_job("alice", _mission_payload(16))
    claimed = await queue.claim_job()
    await worker._process_inference_job(claimed)

    job = await queue.get_job_status(job_id)
    assert job["status"] == "failed"
    assert f"{OWNER_PREFIX}16" not in fake_redis.strings
    assert await queue.find_jobs_for_mission(16) == []


async def test_a_stale_claim_from_a_dead_job_does_not_block_the_next_one(world, monkeypatch):
    worker, queue, fake_redis, http = world
    runs: list[int] = []
    await _runs_mission(monkeypatch, runs)
    # The holder's lease is gone (its worker died), so the key it left behind
    # is stale: the new job takes the mission over instead of waiting for it.
    await fake_redis.set(f"{OWNER_PREFIX}17", "dead-job")

    await queue.enqueue_job("alice", _mission_payload(17))
    supervisor = await _run_loop(worker)
    try:
        await _wait_until(lambda: "completed" in http.mission_statuses(17))
    finally:
        await _stop(worker, supervisor)

    assert runs == [17]
    assert f"{OWNER_PREFIX}17" not in fake_redis.strings


async def test_a_retry_hands_the_mission_over_so_the_new_job_can_claim(world, monkeypatch):
    """Item 4: a deliberate retry must still be able to claim after its job."""
    worker, queue, fake_redis, _http = world
    monkeypatch.setattr(bw.RavenWorker, "_get_upgrade_model", AsyncMock(return_value="bigger"))
    await _live_holder(fake_redis, 18, holder="job-A")

    payload = _mission_payload(18)
    payload["_job_id"] = "job-A"
    await worker._retry_with_bigger_model(18, payload, "schema error")

    assert f"{OWNER_PREFIX}18" not in fake_redis.strings
    retry_job = await queue.claim_job()
    assert retry_job is not None
    assert retry_job["payload"]["_retry_count"] == 1
    assert retry_job["payload"]["model"] == "bigger"
    assert await queue.claim_mission(18, retry_job["job_id"]) is None


# --- Missions do not block each other ----------------------------------------


async def test_a_claimed_mission_does_not_block_another_one(world, monkeypatch):
    worker, queue, fake_redis, http = world
    holder = await _live_holder(fake_redis, 21)
    runs: list[int] = []
    await _runs_mission(monkeypatch, runs)

    await queue.enqueue_job("alice", _mission_payload(22))
    supervisor = await _run_loop(worker)
    try:
        await _wait_until(lambda: "completed" in http.mission_statuses(22))
    finally:
        await _stop(worker, supervisor)

    assert runs == [22]
    assert fake_redis.strings[f"{OWNER_PREFIX}21"] == holder  # untouched
