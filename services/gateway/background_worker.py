# services/gateway/background_worker.py
"""
Jarvis Background Worker: the "heartbeat" and "brain" of the autonomous Raven agent.
1. Health Monitoring: Periodically scrapes logs and triggers self-repair.
2. Tiered Inference: Claims the FIFO job queue and runs Tier 2 (Librarian) jobs
   concurrently while Tier 3 (Raven) jobs stay serialized.
"""
import asyncio
import json
import logging
import os
import re
import threading
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import Any

import aiohttp

from services.common.backend_health import BackendUnavailable
from services.config import JARVIS_TALK_CLAIM_KEY
from services.gateway import local_ai, notices, voice_outcomes
from services.gateway.agent_loop import (
    mission_paused,
    mission_preempted_key,
    mission_stopped_early,
    should_persist_learning,
)
from services.gateway.config import (
    EXECUTION_SVC,
    IDENTITY_SVC,
    INTERNAL_SECRET,
    RAG_SVC,
    RAVEN_CHECK_INTERVAL,
    RAVEN_ERROR_THRESHOLD,
    REDIS_URL,
    SYSTEM_IDENTITY,
    WORKSPACE_RUNTIME_SVC,
)
from services.gateway.intent_engine import is_raven_intent
from services.gateway.mission_live_state import clear_mission_live_state
from services.gateway.source_store import is_source_entry
from services.shared.rag_client import push_mission


@asynccontextmanager
async def _shared_http_client():
    """Yield the gateway's shared, pooled HTTP client WITHOUT closing it.

    Reuses one connection pool across the worker's polling loops instead of
    opening a fresh aiohttp session per iteration. Caller must not close it.
    """
    from services.gateway.main import get_http_client

    yield get_http_client()
from services.gateway.history import (  # noqa: E402
    get_history,
    get_room_history,
    update_history,
    update_room_history,
)
from services.gateway.messaging import PRIORITY_NORMAL, TIER2_SEMAPHORE, TIER3_LOCK, InferenceJobQueue  # noqa: E402
from services.gateway.orchestrator import process_full_orchestration  # noqa: E402

log = logging.getLogger("gateway.background_worker")

#: Mission statuses that mean the work is over: a job for one of these is a
#: leftover (a restart raced the finish) and must not run the mission again.
TERMINAL_MISSION_STATUSES = frozenset(
    {"completed", "failed", "killed", "cancelled", "rejected", "dismissed"}
)

#: Statuses that can only belong to a mission dispatched for the first time.
#: A resumed or retried mission shows executing/running instead, so its
#: checkpoint and event history must survive.
FRESH_MISSION_STATUSES = frozenset({"pending", "scheduled", "queued"})


async def _capture_mission_artifacts(
    mission_id: str, workspace_id: str | None, payload: dict[str, Any] | None = None
) -> str | None:
    """Snapshot the mission workspace file listing as a JSON string of artifacts.

    Best-effort: returns None (skipped) when the mission has no workspace or the
    listing fails, so the mission status PATCH is never blocked by this.
    """
    if not workspace_id:
        return None
    owner = _mission_owner(payload or {})
    if owner:
        creds = (payload or {}).get("creds") or {}
        user_context = {"user": owner, "is_admin": bool(creds.get("is_admin"))}
    else:
        user_context = {"user": "default", "is_admin": False}
    try:
        async with _shared_http_client() as client:
            resp = await client.post(
                f"{WORKSPACE_RUNTIME_SVC}/files/list",
                json={
                    "workspace_id": workspace_id,
                    "relative_path": ".",
                    "recursive": True,
                    "include_dirs": False,
                    "max_entries": 500,
                    "user_context": user_context,
                },
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=20,
            )
            if resp.status != 200:
                log.warning(f"[Worker] Artifact capture failed for mission {mission_id}: HTTP {resp.status}")
                return None
            entries = (await resp.json()).get("entries") or []
            entries = [entry for entry in entries if not is_source_entry(entry)]
            return json.dumps(entries, default=str)
    except Exception as e:
        log.warning(f"[Worker] Artifact capture error for mission {mission_id}: {e}")
        return None

def _mission_owner(payload: dict[str, Any]) -> str:
    """The username a mission's notices go to: whoever started or approved it
    ("" for the system account, which has no phone)."""
    user = str((payload.get("creds") or {}).get("user") or "")
    return "" if user in ("default", SYSTEM_IDENTITY) else user


GATEWAY_SVC = "http://localhost:11435"
# Longest the cleanup loop waits for one user's Home Assistant sync into RAG.
HA_SYNC_TIMEOUT_SECONDS = int(os.getenv("HA_SYNC_TIMEOUT_SECONDS", "1800"))

#: Most jobs the worker holds claimed at once. Tier 2 inference itself is
#: capped by TIER2_SEMAPHORE; the extra slots keep a running or queued Raven
#: job from occupying the whole queue and let short chat jobs wait briefly for
#: a free Tier 2 slot without blocking claims.
MAX_INFLIGHT_INFERENCE_JOBS = 8


#: Tasks started and not awaited (notices, follow-ups); the loop holds only a
#: weak reference, so an unreferenced task can be collected mid-run.
_BACKGROUND_TASKS: set[asyncio.Task] = set()


def offline_cause(exc: BaseException | None) -> BackendUnavailable | None:
    """The breaker's ``BackendUnavailable`` behind ``exc``, if a backend being off is why it failed."""
    seen = 0
    while exc is not None and seen < 6:
        if isinstance(exc, BackendUnavailable):
            return exc
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return None


def describe_failure(exc: BaseException, payload: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """What a person is told about a failed chat job, and the fields that go with it.

    Never the exception text: that goes to the log under the error id. The local
    AI being offline is its own case (503, ``local_ai_offline``), spoken in a
    shorter sentence on a voice satellite.
    """
    from services.gateway.orchestrator import InferenceUnavailable

    offline = offline_cause(exc)
    if offline is not None:
        voice = bool(payload.get("voice_context")) or payload.get("client") == "voice"
        body = local_ai.offline_body(offline, voice=voice)
        return body["message"], {"code": body["error_code"], "error_id": offline.error_id,
                                 "http_status": 503, "offline": offline.backend, "retryable": True}
    error_id = uuid.uuid4().hex[:8]
    if isinstance(exc, InferenceUnavailable):
        log.error(f"[Worker] The model could not answer (error id {error_id}): {exc}")
        return local_ai.MODEL_TROUBLE, {"code": "inference_failed", "error_id": error_id, "http_status": 503,
                                        "retryable": True}
    log.error(f"[Worker] Chat job failed (error id {error_id}): {type(exc).__name__}: {exc}")
    return local_ai.ANSWER_FAILED, {"code": "job_failed", "error_id": error_id, "http_status": 500,
                                    "retryable": True}


def _spawn(coro) -> asyncio.Task:
    task = asyncio.ensure_future(coro)
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


async def _report_lesson_outcome(mission_id, payload: dict, status: str) -> None:
    """Tell RAG the mission's final status so injected lessons are scored.

    The evidence gate counts, per lesson, how often it was injected into
    missions that failed versus completed; a lesson repeatedly present in
    failed missions is flagged for review. Best-effort: an outage here only
    leaves the injection rows un-finalized, it never fails the mission.
    """
    try:
        async with _shared_http_client() as client:
            resp = await client.post(
                f"{RAG_SVC}/rag/lessons/outcome",
                json={
                    "mission_id": str(mission_id),
                    "user_id": str(payload.get("user_id") or "default"),
                    "status": status,
                },
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=5.0),
            )
            if resp.status != 200:
                log.warning(f"[Worker] Lesson outcome scoring failed for mission {mission_id}: HTTP {resp.status}")
    except Exception as e:
        log.debug(f"[Worker] Lesson outcome scoring skipped for mission {mission_id}: {e}")


async def _sync_fix_plan_after_mission(mission_id, status: str) -> None:
    """Completion hook for the Admin Fix plan-first workflow.

    Moves the plan queue's plan for this mission to done/failed (or the state
    the mission reached) so running/done are reachable and a queued plan never
    stays queued forever after the mission finished. Best-effort: a plan-sync
    problem must never affect mission completion.
    """
    try:
        from services.gateway import admin_fix_plans

        await admin_fix_plans.on_mission_finished(mission_id, status)
    except Exception as e:
        log.debug(f"[Worker] Fix plan sync skipped for mission {mission_id}: {e}")


async def _clear_kill_flag(mission_id) -> None:
    """Drop a kill flag left from an earlier mission with the same id: SQLite
    reuses ids, and a leftover "KILL" would end a fresh mission at once."""
    import redis.asyncio as redis

    try:
        async with redis.from_url(REDIS_URL, decode_responses=True) as r:
            await r.delete(f"raven:mission:kill:{mission_id}")
    except Exception as e:
        log.warning(f"[Worker] Could not clear the kill flag of mission {mission_id}: {e}")


async def _clear_preempted_seconds(mission_id) -> None:
    """Drop the preempted seconds left over from an earlier mission.

    The count starts again with every run of a mission, and mission ids are
    reused, so a leftover count must not buy this run more time.
    """
    import redis.asyncio as redis

    try:
        async with redis.from_url(REDIS_URL, decode_responses=True) as r:
            await r.delete(mission_preempted_key(mission_id))
    except Exception as e:
        log.warning(f"[Worker] Could not clear the preempted seconds of mission {mission_id}: {e}")


async def reset_stale_mission_state(mission_id, status) -> None:
    """Defence in depth for a reused mission id.

    The delete and create paths already clear live state, but a delete can race
    a worker restart. Only a genuinely fresh mission is reset here: its owner
    claim was just taken, and pause/steer controls may have been issued while
    it was queued, so those keys stay.
    """
    if not mission_id or status not in FRESH_MISSION_STATUSES:
        return
    await clear_mission_live_state(
        mission_id, preserve=("owner", "pause", "steer")
    )


#: Time a mission may run past its own limit before the worker stops it.
MISSION_DEADLINE_GRACE_S = 300

#: How often the worker re-reads a mission's preempted seconds while it waits
#: for the orchestration to finish. Short enough that a preemption is noticed
#: before the deadline passes, long enough not to hammer Redis.
DEADLINE_SLICE_SECONDS = 15.0


async def _mission_deadline() -> float | None:
    """Seconds the worker lets a mission run: its limit plus a grace period."""
    from services.gateway.agent_loop import get_dynamic_llm_settings, mission_time_limit

    try:
        limit = mission_time_limit(await get_dynamic_llm_settings())
    except Exception as e:  # never block a mission on reading settings
        log.warning(f"[Worker] Could not read the mission time limit: {e}")
        return None
    return None if limit == float("inf") else limit + MISSION_DEADLINE_GRACE_S

async def _resolve_talk_speaker_creds(
    actor_id: str,
    display_name: str,
    system_creds: dict[str, Any],
) -> dict[str, Any]:
    """Resolve the actual Talk speaker's Identity credentials so non-admins never inherit default/admin."""
    candidates: list[str] = []
    for raw in (actor_id, display_name, (display_name.split()[0] if display_name else "")):
        cand = (raw or "").strip().lower()
        if cand and cand not in candidates:
            candidates.append(cand)
    if candidates:
        try:
            async with _shared_http_client() as client:
                for cand in candidates:
                    resp = await client.post(
                        f"{IDENTITY_SVC}/api/resolve",
                        json={"rag_user": cand},
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                    )
                    if resp.status == 200:
                        resolved = json.loads(await resp.text())
                        if isinstance(resolved, dict) and resolved.get("user"):
                            return resolved
        except Exception as e:
            log.warning(f"[TalkMonitor] Could not resolve speaker {candidates[0]!r}: {e}")
    # Fail safe: an unmatched speaker in a shared room NEVER inherits admin privileges.
    safe = dict(system_creds)
    safe["user"] = (actor_id or display_name or str(system_creds.get("user") or "family")).strip().lower()
    safe["is_admin"] = False
    return safe


class RavenWorker:
    def __init__(self):
        self.is_running = False
        self._health_task = None
        self._inference_task = None
        self._talk_task = None
        self._chat_notify_task = None
        self._cleanup_task = None
        self._admin_alerts_task = None
        self._songs_task = None
        self._reminders_task = None
        self._beloved_task = None
        self._games_encouragements_task = None
        self._trainer_task = None
        self._teacher_task = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        # Initialize the self-repair cooldown here rather than lazily behind a
        # hasattr() check in trigger_self_repair. Lazy init left the attribute
        # missing until the first dispatch, so any code path that read it first
        # (or a reused instance) could inherit a stale window and silently skip
        # a mission it should have pushed.
        self.__init_self_repair_state()
        self.job_queue = InferenceJobQueue(REDIS_URL)

        # Identifies this process in the per-loop Redis leases below, so a
        # second gateway stands down from the loops that post things.
        self._lease_token = f"worker-{os.getpid()}-{int(time.time())}"
        #: Inference jobs claimed and not finished yet. The loop keeps claiming
        #: while this set has room, so one long Raven mission cannot stop Tier 2
        #: work from starting.
        self._inference_jobs: set[asyncio.Task] = set()
        #: True while background work is held back because the local AI is offline.
        self._llm_paused = False
        self._last_touch = 0.0
        #: True while deferrable work is held back because every model slot is
        #: busy (a benchmark, or a full house). Kept separate from ``_llm_paused``
        #: so the "slots are busy" line is not mistaken for an outage.
        self._capacity_held = False
        self._capacity_next_probe = 0.0

    def _is_deferrable(self, job: dict[str, Any]) -> bool:
        """Work that waits for the local AI instead of being told it is offline:
        missions and other autonomous or background jobs. A person's question is not."""
        payload = job.get("payload") or {}
        return bool(payload.get("background")) or self._is_autonomous_job(payload, str(job.get("user_id") or ""))

    async def _local_ai_paused(self) -> bool:
        """Whether to hold off claiming now, because the local AI is offline.

        Queued missions and background jobs stay where they are (their records are
        kept alive, so a long outage loses nothing) and start on their own once a
        probe finds the machine again. A person's question at the head of the
        queue is still claimed: it fails at once with the plain "offline" reply.
        """
        if not local_ai.LLM.is_down():
            if self._llm_paused:
                self._llm_paused = False
                with suppress(Exception):
                    waiting = await self.job_queue.queued_count()
                    log.warning(f"[Worker] The local AI is back: resuming {waiting} queued job(s).")
            await self._announce_local_ai_back()
            return False
        try:
            from services.gateway.orchestrator import get_all_settings

            if not local_ai.uses_local_llm(await get_all_settings()):
                return False
        except Exception as e:
            log.debug(f"[Worker] Could not read the provider setting ({e}); treating the local AI as in use")
        head = await self.job_queue.peek_job()
        if head is not None and not self._is_deferrable(head):
            return False
        now = time.time()
        if not self._llm_paused:
            self._llm_paused = True
            waiting = await self.job_queue.queued_count()
            log.warning(f"[Worker] The local AI is offline: leaving {waiting} queued job(s) waiting "
                        f"until it is back (error id {local_ai.LLM.error_id}).")
        if now - self._last_touch >= 300:
            self._last_touch = now
            await self.job_queue.touch_queued_jobs()
        await asyncio.sleep(1.0)
        return True

    async def _announce_local_ai_back(self) -> None:
        """Tell the people who were promised "I'll let you know" that it is back."""
        users = local_ai.take_waiting()
        if not users:
            return
        from services.common import notify

        error_id = local_ai.LLM.error_id
        for user in users:
            try:
                await notify.send(local_ai.back_notice(user, error_id))
            except Exception as e:  # a notice must never stop the queue
                log.warning(f"[Worker] Could not tell {user} the local AI is back: {e}")
        log.info(f"[Worker] Told {len(users)} person(s) the local AI is back.")

    async def _park_mission(self, job_id: str, mission_id: Any, offline: BackendUnavailable) -> None:
        """The local AI went offline under a mission: put it back in the queue, not failed.

        The agent loop kept its checkpoint, so it resumes from the step it was on.
        """
        await self.job_queue.requeue_job(job_id, note=local_ai.MISSION_WAITING)
        log.warning(f"[Worker] Mission {mission_id} is waiting for the local AI (error id {offline.error_id}).")
        try:
            async with _shared_http_client() as client:
                await client.patch(
                    f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                    json={"status": "queued", "result": local_ai.MISSION_WAITING},
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                )
        except Exception as patch_e:
            log.error(f"Failed to mark mission {mission_id} as waiting: {patch_e}")

    def _is_autonomous_job(self, payload: dict[str, Any], user_id: str) -> bool:
        """Determine if a job requires Tier-3 (Raven) exclusive lock."""
        # A job carrying a `_mission_id` was submitted through the Raven mission
        # pipeline and is autonomous by definition, regardless of query prose.
        if payload.get("_mission_id"):
            return True
        query = str(payload.get("query", "")).lower()
        if is_raven_intent(query):
            return True
        return user_id.lower() in ("raven_admin", SYSTEM_IDENTITY)

    async def _get_coding_model_from_settings(self) -> str:
        """Resolve coding model from Identity settings. Never hardcode."""
        try:
            from services.gateway.orchestrator import get_all_settings
            settings = await get_all_settings()
            model = settings.get("coding_model")
            if model:
                return model
        except Exception:
            pass
        raise RuntimeError("No coding model configured in Identity settings (coding_model)")

    async def _get_model_from_settings(self) -> str:
        """Resolve assistant/librarian model from Identity settings. Never hardcode."""
        try:
            from services.gateway.orchestrator import get_all_settings
            settings = await get_all_settings()
            model = settings.get("ollama_librarian_model") or settings.get("librarian_model") or settings.get("assistant_model")
            if model:
                return model
        except Exception:
            pass
        raise RuntimeError("No assistant/librarian model configured in Identity settings")

    def start(self):
        """Start the worker on its OWN event loop in a dedicated daemon thread.

        Running the worker loop separately from the FastAPI API event loop is
        what prevents a long-running Raven mission from saturating the API:
        mission orchestration (LLM calls, shell, file I/O) executes on the
        worker loop, so the API loop stays free to serve /api/raven/missions
        and the rest of the gateway while a mission is in flight.
        """
        if self.is_running:
            return
        self.is_running = True
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, name="raven-worker", daemon=True)
        self._thread.start()
        # Bootstrap (connect redis, recover orphans, spawn loops) on the worker loop.
        fut = asyncio.run_coroutine_threadsafe(self._bootstrap(), self._loop)
        try:
            fut.result(timeout=60)
        except Exception as e:  # pragma: no cover - defensive
            log.error(f"[RavenWorker] Bootstrap failed (non-critical): {e}")

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            self._loop.close()

    async def _bootstrap(self):
        await self.job_queue.connect()
        await self._recover_orphaned_missions()
        self._health_task = self._loop.create_task(self._health_loop())
        self._inference_task = self._loop.create_task(self._inference_loop())
        self._talk_task = self._loop.create_task(self._talk_monitor_loop())
        self._chat_notify_task = self._loop.create_task(self._chat_notify_loop())
        self._cleanup_task = self._loop.create_task(self._cleanup_loop())
        self._admin_alerts_task = self._loop.create_task(self._admin_alerts_loop())
        self._songs_task = self._loop.create_task(self._songs_loop())
        self._reminders_task = self._loop.create_task(self._private_chat_reminders_loop())
        self._beloved_task = self._loop.create_task(self._beloved_encouragements_loop())
        self._games_encouragements_task = self._loop.create_task(self._games_encouragements_loop())
        self._trainer_task = self._loop.create_task(self._trainer_loop())
        self._teacher_task = self._loop.create_task(self._teacher_loop())
        log.info(
            "Raven Background Worker (Health + Inference + Talk Monitor + Chat Notify + Cleanup + "
            "Admin Alerts + Trainer) started."
        )

    def stop(self):
        """Signal the worker loops to stop and shut the worker loop down."""
        self.is_running = False
        loop = self._loop
        if loop is not None:
            try:
                asyncio.run_coroutine_threadsafe(self._shutdown(), loop).result(timeout=30)
            except Exception as e:  # pragma: no cover - defensive
                log.warning(f"[RavenWorker] Shutdown error (non-critical): {e}")
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=5)

    async def _shutdown(self):
        for t in (self._health_task, self._inference_task, self._talk_task,
                  self._chat_notify_task, self._cleanup_task, self._admin_alerts_task, self._songs_task,
                  self._reminders_task, self._beloved_task, self._games_encouragements_task, self._trainer_task,
                  self._teacher_task):
            if t is not None:
                t.cancel()
        # The inference loop cancels and awaits its in-flight jobs in its own
        # finally block; wait for that before closing the queue underneath them.
        if self._inference_task is not None:
            with suppress(asyncio.CancelledError):
                await self._inference_task
        await self.job_queue.close()
        # Stop the worker's own event loop so its thread can exit.
        self._loop.stop()

    async def _recover_orphaned_missions(self):
        from services.gateway.main import _build_raven_system_prompt

        """
        On startup, any mission still in 'executing' or 'paused' status is an orphan:
        the gateway was killed or restarted mid-run. Re-enqueue them so they resume
        automatically from their last checkpoint.
        """
        try:
            async with _shared_http_client() as client:
                resp = await client.get(
                    f"{IDENTITY_SVC}/api/raven/missions",
                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                )
                if resp.status != 200:
                    return
                missions = await resp.json()
                orphans = [m for m in missions if m.get("status") in ("executing", "paused")]
                for mission in orphans:
                    mid = mission["id"]
                    # A job for this mission may already exist: the old worker's
                    # job is still in the queue or the processing list (its
                    # lease is what died with it). Enqueuing a second one ran
                    # the mission twice, so let lease recovery resume that job
                    # instead - it is the one holding the checkpoint.
                    existing = await self.job_queue.find_jobs_for_mission(mid)
                    if existing:
                        log.warning(
                            f"[RavenWorker] mission {mid} already has job {existing[0]}; "
                            "letting lease recovery resume it"
                        )
                        continue
                    # Resolve model from Identity settings; never hardcode
                    coding_model = mission.get("coding_model") or await self._get_coding_model_from_settings()
                    payload = {
                        "query": mission["proposed_mission"],
                        "model": coding_model,
                        "system": await _build_raven_system_prompt(mission["proposed_mission"]),
                        "stream": False,
                        "creds": {"user": "default", "is_admin": True},
                        "_mission_id": mid,
                    }
                    await self.job_queue.enqueue_job("raven_resume", payload)
                    await client.patch(
                        f"{IDENTITY_SVC}/api/raven/missions/{mid}",
                        json={"status": "queued"},
                        headers={"X-Internal-Secret": INTERNAL_SECRET}
                    )
                    log.warning(f"[RavenWorker] Recovered orphaned mission #{mid} -> re-enqueued (will resume from checkpoint)")
        except Exception as e:
            log.warning(f"[RavenWorker] Orphan recovery failed (non-critical): {e}")

    async def _health_loop(self):
        while self.is_running:
            try:
                from services.gateway.agent_loop import get_dynamic_llm_settings
                settings = await get_dynamic_llm_settings()

                is_suspended = str(settings.get("raven_suspended") or "false").lower() == "true"
                # The Raven Ops settings first; RAVEN_CHECK_INTERVAL /
                # RAVEN_ERROR_THRESHOLD from config when they are unset.
                scan_interval = int(settings.get("raven_scan_interval") or RAVEN_CHECK_INTERVAL)
                error_threshold = int(settings.get("raven_error_threshold") or RAVEN_ERROR_THRESHOLD)

                if is_suspended:
                    log.info("Raven health checks are suspended. Standing by...")
                    await asyncio.sleep(scan_interval)
                    continue

                # One scan at a time across workers: it can open missions.
                if not await self.job_queue.claim_loop(
                    "health", self._lease_token, max(120, scan_interval * 2)
                ):
                    await asyncio.sleep(scan_interval)
                    continue

                await self.perform_health_check(error_threshold, settings)
                await asyncio.sleep(scan_interval)
            except Exception as e:
                log.error(f"Error in Health loop: {e}")
                await asyncio.sleep(300)

    async def _trainer_loop(self):
        """Trainer cycle: dream, evaluate a small slice, propose improvements.

        Off unless ``trainer_cycle_interval_minutes`` is set in Admin >
        LLM & Settings. The local model is shared with the household, so this is
        a deliberate choice, and each pass is bounded (a few cases, a short
        budget) so a cycle can never monopolise the model. ``raven_suspended``
        also pauses it, because that switch means "leave the model alone".
        """
        log.info("Trainer loop started (idle until trainer_cycle_interval_minutes is set).")

        while self.is_running:
            interval_s = 300
            try:
                from services.gateway.agent_loop import get_dynamic_llm_settings

                settings = await get_dynamic_llm_settings()
                minutes = int(float(settings.get("trainer_cycle_interval_minutes") or 0))
                suspended = str(settings.get("raven_suspended") or "false").lower() == "true"
                interval_s = max(60, minutes * 60) if minutes > 0 else 300

                if minutes > 0 and local_ai.LLM.is_down():
                    # Paused, not failed: the next pass after the local AI is back runs as usual.
                    log.debug("[Trainer] the local AI is offline; skipping this pass.")
                elif minutes > 0 and not suspended and await self.job_queue.claim_loop(
                    "trainer", self._lease_token, max(600, interval_s * 2)
                ):
                    from services.gateway.trainer import facilitator

                    try:
                        summary = await facilitator.cycle(
                            user="default", limit=6, budget_s=240.0, apply_lessons=True
                        )
                    except facilitator.CycleBusy:
                        # A manual cycle (POST /api/trainer/cycle) is running: never two at once.
                        log.info("[Trainer] a cycle is already running; skipping this pass.")
                    else:
                        log.info(
                            "[Trainer] cycle: %s cases, %s passed, %s proposals, %s lessons, errors: %s",
                            (summary.get("eval") or {}).get("totals", {}).get("cases"),
                            (summary.get("eval") or {}).get("totals", {}).get("passed"),
                            len(summary.get("proposals") or []),
                            len(summary.get("lessons") or []),
                            summary.get("errors") or "none",
                        )
            except Exception as e:
                log.warning(f"Trainer loop error: {e}")

            # Sleep in small increments so a stop does not wait out the interval.
            for _ in range(interval_s):
                if not self.is_running:
                    break
                await asyncio.sleep(1)

        log.info("Trainer loop stopped.")

    async def _teacher_loop(self):
        """Teacher traces, hands-off: lessons, evaluation, snapshots, sync health.

        Runs every ``teacher_auto.PASS_SECONDS`` while ``trainer_teacher_auto``
        is true (the default). Writing lessons and checking the Mac's heartbeat
        never touch the model; the evaluation itself waits for an idle card
        (Alpaca's readiness gate). ``raven_suspended`` pauses the whole pass.
        """
        from services.gateway.trainer import teacher_auto

        log.info("Teacher loop started.")
        await asyncio.sleep(teacher_auto.START_DELAY_S)  # let the gateway finish starting first
        while self.is_running:
            try:
                from services.gateway.agent_loop import get_dynamic_llm_settings

                settings = await get_dynamic_llm_settings()
                suspended = str(settings.get("raven_suspended") or "false").lower() == "true"
                if not settings:
                    log.warning("[Teacher] Identity settings could not be read; skipping this pass.")
                elif local_ai.LLM.is_down():
                    log.debug("[Teacher] the local AI is offline; skipping this pass.")
                elif not suspended and await self.job_queue.claim_loop(
                    "trainer-teacher", self._lease_token, teacher_auto.PASS_SECONDS * 2
                ):
                    async def notify(notice: dict) -> bool:
                        from services.gateway.admin_alerts import notify_admins

                        async with _shared_http_client() as client:
                            return await notify_admins(client, notice)

                    done = await teacher_auto.run_pass(settings, notify=notify)
                    log.info("[Teacher] pass: %s", done)
            except Exception as e:
                log.warning(f"Teacher loop error: {e}")
            for _ in range(teacher_auto.PASS_SECONDS):
                if not self.is_running:
                    break
                await asyncio.sleep(1)
        log.info("Teacher loop stopped.")

    async def _local_slots_available(self) -> bool | None:
        """Whether Alpaca reports a free slot, or None when that is unknown."""
        try:
            from services.gateway.orchestrator import get_all_settings

            settings = await get_all_settings()
            if not local_ai.uses_local_llm(settings):
                return None
            base = str(settings.get("llm_local_url") or local_ai.LLM.url or "").rstrip("/")
            if not base:
                return None
            async with _shared_http_client() as client:
                # Alpaca's benchmark-exclusive mode rejects non-benchmark work
                # even between tests when a slot looks free. Check it first so
                # background jobs wait for the run to finish rather than each
                # taking a 30s rejection.
                try:
                    bench_resp = await client.get(
                        f"{base}/admin/benchmark/active",
                        timeout=aiohttp.ClientTimeout(total=3.0),
                    )
                    if bench_resp.status == 200:
                        bench = await bench_resp.json(content_type=None)
                        state = bench.get("benchmark") if isinstance(bench, dict) else None
                        if isinstance(state, dict) and state.get("active"):
                            return False
                except Exception:
                    pass  # an older proxy without the route: use /api/ps below
                resp = await client.get(
                    f"{base}/api/ps",
                    timeout=aiohttp.ClientTimeout(total=3.0),
                )
                if resp.status != 200:
                    return None
                data = await resp.json(content_type=None)
        except Exception as e:
            log.debug("[Worker] Could not read model slots (%s); not holding background work", e)
            return None
        slots = data.get("slots") if isinstance(data, dict) else None
        if not isinstance(slots, dict) or "available" not in slots:
            return None
        try:
            return int(slots["available"]) > 0
        except (TypeError, ValueError):
            return None

    async def _capacity_paused(self) -> bool:
        """Whether deferrable work should stay queued because the model is full.

        The benchmark and a busy household hold the same slots. Claiming a
        background AI assist then makes it raise SlotBusyError and fail its job
        with a traceback; leaving it in the Redis queue instead costs nothing and
        it starts on its own when a slot frees. A person's question at the head
        is still claimed, so it gets an answer or the plain busy sentence.
        """
        head = await self.job_queue.peek_job()
        if head is None or not self._is_deferrable(head):
            if getattr(self, "_capacity_held", False):
                self._capacity_held = False
            return False
        now = time.time()
        # Only back off when we have already confirmed the server is full.
        if getattr(self, "_capacity_held", False) and now < getattr(self, "_capacity_next_probe", 0.0):
            await asyncio.sleep(2.0)
            return True
        available = await self._local_slots_available()
        if available is not False:
            if getattr(self, "_capacity_held", False):
                self._capacity_held = False
                with suppress(Exception):
                    waiting = await self.job_queue.queued_count()
                    log.warning(f"[Worker] A model slot is free: resuming {waiting} queued job(s).")
            return False
        # Confirmed full: hold deferrable work and probe again after a short backoff.
        if not getattr(self, "_capacity_held", False):
            self._capacity_held = True
            waiting = await self.job_queue.queued_count()
            log.warning(
                "[Worker] The model server is at capacity: leaving %s queued job(s) "
                "waiting for a free slot.", waiting,
            )
        self._capacity_next_probe = now + 10.0
        await asyncio.sleep(2.0)
        return True

    async def _inference_loop(self):
        """Claim jobs continuously and run each one in its own task.

        Claiming and processing used to be the same await, so only one job was
        ever in flight and TIER2_SEMAPHORE never had anything to cap: a long
        Raven mission blocked every chat job behind it. Each claimed job now
        runs in a task and acquires TIER3_LOCK or TIER2_SEMAPHORE itself, so
        Tier 3 stays exclusive while Tier 2 fills its pool. Claims remain
        sequential, which is what keeps the queue safe.
        """
        log.info("Inference worker listening for jobs...")
        try:
            while self.is_running:
                try:
                    reclaimed = await self.job_queue.reclaim_expired_jobs()
                    if reclaimed:
                        log.warning("Recovered %s expired Raven job(s) back into the queue.", reclaimed)

                    # Missions and background jobs wait while the local AI is offline.
                    if await self._local_ai_paused():
                        continue
                    # Background AI assists also wait while every model slot is
                    # busy (a benchmark). A person's question is still claimed.
                    if await self._capacity_paused():
                        continue

                    # Periodically reap orphaned queued/executing missions (no backing
                    # Redis job) so they cannot linger forever after a worker crash.
                    now = time.time()
                    if now - getattr(self, "_last_reap", 0) > 60 and not local_ai.LLM.is_down():
                        self._last_reap = now
                        try:
                            await self._reap_orphaned_missions()
                        except Exception as e:
                            log.warning(f"[RavenWorker] Orphan reaper failed (non-critical): {e}")

                    if len(self._inference_jobs) >= MAX_INFLIGHT_INFERENCE_JOBS:
                        await asyncio.wait(
                            self._inference_jobs,
                            timeout=1.0,
                            return_when=asyncio.FIRST_COMPLETED,
                        )
                        continue

                    job = await self.job_queue.claim_job()
                    if job:
                        log.info(f"Processing job {job['job_id']} for {job['user_id']}")
                        task = asyncio.create_task(self._process_inference_job(job))
                        self._inference_jobs.add(task)
                        task.add_done_callback(self._inference_job_done)
                    else:
                        await asyncio.sleep(1.0) # Wait for jobs
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    log.error(f"Error in Inference loop: {e}")
                    await asyncio.sleep(5.0)
        finally:
            await self._cancel_inference_jobs()

    def _inference_job_done(self, task: asyncio.Task) -> None:
        """Forget a finished job and surface exceptions the job could not log."""
        self._inference_jobs.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc:
            log.error(f"[RavenWorker] Inference job task failed: {exc}")

    async def _cancel_inference_jobs(self) -> None:
        """Cancel in-flight jobs and wait for them, leaving leases to expire.

        A cancelled job cannot safely be completed on a queue that is closing.
        Its lease expires and reclaim_expired_jobs requeues it on the next
        start, which is the same recovery path a crashed worker uses.
        """
        jobs = list(self._inference_jobs)
        self._inference_jobs.clear()
        for task in jobs:
            task.cancel()
        if jobs:
            await asyncio.gather(*jobs, return_exceptions=True)

    async def _reap_orphaned_missions(self):
        """Cancel queued/executing Raven missions that have no backing Redis job.

        A mission can be left in ``queued`` (or ``executing``) if the worker died
        before its job was enqueued, or the Redis job was lost on a crash. These
        would otherwise sit forever with no worker to pick them up. After a grace
        period with no backing job, we cancel them so the queue stays clean.
        """
        grace_seconds = 900  # 15 minutes
        try:
            async with _shared_http_client() as client:
                resp = await client.get(
                    f"{IDENTITY_SVC}/api/raven/missions",
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                )
                if resp.status != 200:
                    return
                missions = await resp.json()
        except Exception as e:
            log.warning(f"[RavenWorker] Orphan reaper list failed (non-critical): {e}")
            return

        for m in missions:
            status = m.get("status")
            if status not in ("queued", "executing"):
                continue
            mid = m.get("id")

            # A live mission has a job in the queue/processing list.
            jobs = await self.job_queue.find_jobs_for_mission(mid)
            if jobs:
                continue

            # No job and still queued/executing; only reap if old enough.
            ts_raw = m.get("queued_at") or m.get("created_at") or m.get("updated_at")
            if ts_raw:
                try:
                    ts = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
                    age = (datetime.now(UTC) - ts).total_seconds()
                except Exception:
                    age = grace_seconds + 1
            else:
                age = grace_seconds + 1

            if age < grace_seconds:
                continue

            log.warning(
                f"[RavenWorker] Reaping orphaned {status} mission #{mid} "
                f"(no backing job, age {age:.0f}s)"
            )
            try:
                async with _shared_http_client() as client:
                    await client.patch(
                        f"{IDENTITY_SVC}/api/raven/missions/{mid}",
                        json={
                            "status": "failed",
                            "result": "Cancelled: orphaned mission with no backing job",
                        },
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                    )
            except Exception as e:
                log.warning(f"[RavenWorker] Failed to reap mission #{mid}: {e}")

    async def _talk_monitor_loop(self):
        """Polls Nextcloud Talk for @jarvis mentions."""
        log.info("Talk Monitor worker started.")

        while self.is_running:
            # Create a fresh Redis connection each iteration so stale connections
            # from early startup or Redis restarts are always replaced.
            import redis.asyncio as redis
            r = redis.from_url(REDIS_URL, decode_responses=True)

            # Retry with exponential backoff on startup / Redis restart
            connected = False
            for attempt in range(30):
                try:
                    await r.ping()
                    connected = True
                    break
                except Exception as ping_e:
                    delay = min(2 ** attempt, 30)
                    log.warning(f"Talk Monitor: Redis connection attempt {attempt+1}/30 failed ({REDIS_URL}): {ping_e}. Retrying in {delay}s...")
                    await asyncio.sleep(delay)
                    with suppress(Exception):
                        await r.aclose()
                    import redis.asyncio as redis
                    r = redis.from_url(REDIS_URL, decode_responses=True)

            if not connected:
                log.error(f"Talk Monitor: Redis connection failed after 30 attempts ({REDIS_URL}). Will retry next cycle.")
                with suppress(Exception):
                    await r.aclose()
                await asyncio.sleep(60)
                continue

            try:
                if not await self.job_queue.claim_loop("talk_monitor", self._lease_token, 60):
                    await asyncio.sleep(10)
                    continue
                await self._check_talk_once(r)
                await asyncio.sleep(10) # Poll every 10 seconds
            except (aiohttp.ClientConnectionError, TimeoutError) as e:
                # Execution restarting (every deploy): wait it out quietly.
                log.warning(f"Talk Monitor: execution unreachable ({type(e).__name__}); retrying in 15s")
                await asyncio.sleep(15)
            except Exception as e:
                log.error(f"Error in Talk Monitor loop: {e}")
                await asyncio.sleep(30)
            finally:
                await r.aclose()

    async def _chat_notify_loop(self):
        """Turns new family chat messages into phone notifications."""
        import redis.asyncio as redis

        from services.gateway import chat_notify
        from services.gateway.config import TELEMETRY_SVC

        log.info("Chat Notify worker started.")
        r = None
        failures = 0
        while self.is_running:
            try:
                if r is None:
                    r = redis.from_url(REDIS_URL, decode_responses=True)
                if not await self.job_queue.claim_loop(
                    "chat_notify", self._lease_token, max(60, chat_notify.POLL_SECONDS * 3)
                ):
                    await asyncio.sleep(chat_notify.POLL_SECONDS)
                    continue
                async with _shared_http_client() as client:
                    await chat_notify.check_once(
                        r, client, identity=IDENTITY_SVC, execution=EXECUTION_SVC,
                        telemetry=TELEMETRY_SVC, secret=INTERNAL_SECRET,
                    )
                failures = 0
                await asyncio.sleep(chat_notify.POLL_SECONDS)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                failures += 1
                # A deploy restarts identity/execution/redis under us; back off
                # instead of logging an error every few seconds.
                log.warning(f"Chat Notify: {type(e).__name__}: {e} (retry {failures})")
                if r is not None:
                    with suppress(Exception):
                        await r.aclose()
                    r = None
                await asyncio.sleep(min(5 * failures, 60))

    async def _admin_alerts_loop(self):
        """Tells admins when a service goes down or comes back, and when the
        desktop GPU services stop answering (services/gateway/admin_alerts.py)."""
        import redis.asyncio as redis

        from services.gateway import admin_alerts
        from services.gateway.agent_loop import get_dynamic_llm_settings

        r = None
        while self.is_running:
            # Sleep first: a gateway that just restarted is usually mid-deploy,
            # with other services still coming up.
            await asyncio.sleep(admin_alerts.CHECK_SECONDS)
            try:
                if r is None:
                    r = redis.from_url(REDIS_URL, decode_responses=True)
                if not await self.job_queue.claim_loop(
                    "admin_alerts", self._lease_token, max(120, admin_alerts.CHECK_SECONDS * 3)
                ):
                    continue
                settings = await get_dynamic_llm_settings()
                async with _shared_http_client() as client:
                    await admin_alerts.check_once(r, client, settings, gateway=GATEWAY_SVC)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Admin alerts: {type(e).__name__}: {e}")
                if r is not None:
                    with suppress(Exception):
                        await r.aclose()
                    r = None

    async def _songs_loop(self):
        """Tells people when a song they asked for is written
        (services/gateway/notices.py)."""
        import redis.asyncio as redis

        from services.gateway import notices

        r = None
        while self.is_running:
            await asyncio.sleep(notices.SONG_POLL_SECONDS)
            try:
                if r is None:
                    r = redis.from_url(REDIS_URL, decode_responses=True)
                if not await self.job_queue.claim_loop(
                    "songs", self._lease_token, max(120, notices.SONG_POLL_SECONDS * 3)
                ):
                    continue
                async with _shared_http_client() as client:
                    await notices.check_songs_once(r, client)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Song notices: {type(e).__name__}: {e}")
                if r is not None:
                    with suppress(Exception):
                        await r.aclose()
                    r = None

    async def _private_chat_reminders_loop(self):
        """Gentle reply reminders in the parents' private chat
        (services/gateway/private_chat_reminders.py): metadata only."""
        from services.gateway import private_chat_reminders as reminders
        from services.gateway.config import TELEMETRY_SVC

        if not reminders.ENABLED:
            log.info("Private chat reminders are off (PRIVATE_CHAT_REMINDERS=0).")
            return
        while self.is_running:
            await asyncio.sleep(reminders.CHECK_S)
            try:
                if not await self.job_queue.claim_loop(
                    "private_chat_reminders", self._lease_token, max(120, reminders.CHECK_S * 3)
                ):
                    continue
                async with _shared_http_client() as client:
                    await reminders.check_once(client, identity=IDENTITY_SVC, telemetry=TELEMETRY_SVC,
                                               secret=INTERNAL_SECRET)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Private chat reminders: {type(e).__name__}: {e}")

    async def _beloved_encouragements_loop(self):
        """One gentle encouragement a day inside Beloved, the couple's page
        (services/gateway/beloved_encouragements.py): metadata only."""
        from services.gateway import beloved_encouragements as encourage

        if not encourage.ENABLED:
            log.info("Beloved encouragements are off (BELOVED_ENCOURAGEMENTS=0).")
            return
        while self.is_running:
            await asyncio.sleep(encourage.CHECK_S)
            try:
                if not await self.job_queue.claim_loop(
                    "beloved_encouragements", self._lease_token, max(120, encourage.CHECK_S * 3)
                ):
                    continue
                async with _shared_http_client() as client:
                    await encourage.check_once(client, identity=IDENTITY_SVC, secret=INTERNAL_SECRET)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Beloved encouragements: {type(e).__name__}: {e}")

    async def _games_encouragements_loop(self):
        """One gentle encouragement a day for family game play
        (services/gateway/games_encouragements.py): a favourite or recommended game, or an
        open multiplayer room to join."""
        from services.gateway import games_encouragements as encourage

        if not encourage.ENABLED:
            log.info("Games encouragements are off (GAMES_ENCOURAGEMENTS=0).")
            return
        while self.is_running:
            await asyncio.sleep(encourage.CHECK_S)
            try:
                if not await self.job_queue.claim_loop(
                    "games_encouragements", self._lease_token, max(120, encourage.CHECK_S * 3)
                ):
                    continue
                async with _shared_http_client() as client:
                    await encourage.check_once(client, identity=IDENTITY_SVC, secret=INTERNAL_SECRET)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                log.warning(f"Games encouragements: {type(e).__name__}: {e}")

    async def _check_talk_once(self, r):
        """Perform a single poll of Nextcloud Talk."""
        # 1. Resolve system credentials
        creds = await self._get_system_creds()
        if not creds or not creds.get("nextcloud_user"):
            return

        # 2. List rooms
        url = f"{EXECUTION_SVC}/execute/talk"
        async with _shared_http_client() as client:
            list_resp = await client.post(
                url,
                json={"user_context": creds, "action": "list"},
                headers={"X-Internal-Secret": INTERNAL_SECRET}
            )
            if list_resp.status != 200:
                return

            list_text = await list_resp.text()
            try:
                list_json = json.loads(list_text) if list_text else {}
            except Exception:
                list_json = {}
            if not isinstance(list_json, dict):
                list_json = {}
            rooms = (list_json.get("detail") or {}).get("conversations", [])
            from services.common.sealed import is_sealed
            from services.gateway.private_chat import private_tokens

            # The parents' private chat is end to end encrypted: Jarvis never reads it.
            private = private_tokens()
            for room in rooms:
                token = room["token"]
                if token in private or room.get("can_read") is False:
                    continue

                msg_resp = await client.post(
                    url,
                    json={"user_context": creds, "action": "messages", "token": token, "limit": 20},
                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                )
                if msg_resp.status != 200:
                    continue

                msg_text = await msg_resp.text()
                try:
                    msg_json = json.loads(msg_text) if msg_text else {}
                except Exception:
                    msg_json = {}
                if not isinstance(msg_json, dict):
                    msg_json = {}
                messages = (msg_json.get("detail") or {}).get("messages", [])
                if not messages:
                    continue

                messages.sort(key=lambda m: m.get("id") or 0)

                last_processed = await r.get(f"jarvis:talk:last_msg:{token}")
                new_last = last_processed

                for msg in messages:
                    msg_id = str(msg.get("id"))
                    if last_processed and int(msg_id) <= int(last_processed):
                        continue

                    new_last = msg_id
                    content = msg.get("message", "")
                    actor_id = msg.get("actor_id", "")

                    if actor_id == creds.get("nextcloud_user") or is_sealed(content):
                        continue

                    if "@jarvis" in content.lower():
                        # Asked through the app: execution's send is already answering it.
                        if await r.exists(JARVIS_TALK_CLAIM_KEY.format(token=token, message_id=msg_id)):
                            continue
                        # Everything said in the room before the question, so
                        # the answer follows the conversation (the fields are
                        # execution's messages summary, snake_case).
                        context: list[dict[str, str]] = []
                        for older in messages:
                            try:
                                older_id = int(older.get("id") or 0)
                            except (TypeError, ValueError):
                                continue
                            if older_id >= int(msg_id):
                                break
                            older_text = str(older.get("message") or "").strip()
                            if not older_text or older.get("deleted") or older.get("system_message") or is_sealed(older_text):
                                continue
                            if "```jarvis-envelope" in older_text:
                                answer = older_text.split("```jarvis-envelope")[0].strip()
                                if answer:
                                    context.append({"role": "assistant", "content": answer})
                            else:
                                speaker = older.get("actor_display_name") or older.get("actor_id") or "family"
                                context.append({"role": "user", "content": f"{speaker}: {older_text}"})
                        query = re.sub(r"@jarvis\b[,:]?", "", content, flags=re.I).strip()
                        actor_raw = str(msg.get("actor_id") or "").strip()
                        display_raw = str(msg.get("actor_display_name") or "").strip()
                        speaker_name = actor_raw or display_raw
                        speaker_creds = await _resolve_talk_speaker_creds(actor_raw, display_raw, creds)

                        # Fast path: built-in chat commands (no LLM). "@Jarvis steps"
                        # reports health steps from geo for the caller/target.
                        try:
                            from services.execution.handlers.talk import _assistant_post, handle_steps_command
                            steps_reply = await handle_steps_command(
                                query, actor_user_id=str(speaker_creds.get("user") or "")
                            )
                        except Exception as _steps_err:
                            log.warning(f"[TalkMonitor] steps command failed: {_steps_err}")
                            steps_reply = None
                        if steps_reply is not None:
                            claimed = await r.set(
                                JARVIS_TALK_CLAIM_KEY.format(token=token, message_id=msg_id),
                                "1",
                                ex=86400,
                                nx=True,
                            )
                            if claimed:
                                await client.post(
                                    url,
                                    json={
                                        "user_context": creds,
                                        "action": "send",
                                        "token": token,
                                        "message": _assistant_post(steps_reply),
                                        "reply_to": int(msg_id),
                                    },
                                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                                )
                            continue

                        log.info(
                            f"[TalkMonitor] Detected @jarvis mention in room {token} from "
                            f"{speaker_creds.get('user')} (admin={speaker_creds.get('is_admin')}): {query}"
                        )

                        model = await self._get_model_from_settings()
                        await self.job_queue.enqueue_job(
                            user_id=speaker_creds["user"],
                            payload={
                                "query": query,
                                "history": context[-20:],
                                "model": model,
                                "creds": speaker_creds,
                                "speaker": speaker_creds.get("user") or speaker_name,
                                "surface": "family_group_chat",
                                "_talk_token": token,
                                "_talk_source": "nextcloud",
                            }
                        )

                if new_last != last_processed:
                    await r.set(f"jarvis:talk:last_msg:{token}", new_last)

    async def _get_system_creds(self) -> dict[str, Any] | None:
        try:
            async with _shared_http_client() as client:
                resp = await client.post(
                    f"{IDENTITY_SVC}/api/resolve",
                    json={"rag_user": "default"},
                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                )
                if resp.status == 200:
                    resp_text = await resp.text()
                    return json.loads(resp_text) if resp_text else None
        except Exception as e:
            log.error(f"Failed to resolve system credentials: {e}")
        return None

    @asynccontextmanager
    async def _preemptible_mission(self, mission_id):
        """Register a running mission with its own pause event for the time it
        holds TIER3_LOCK, so an urgent Tier 2 job can pause it (messaging.py)."""
        if not mission_id:
            yield None
            return
        pause_event = asyncio.Event()
        await self.job_queue.register_raven_mission(mission_id, pause_event)
        try:
            yield pause_event
        finally:
            try:
                await self.job_queue.unregister_raven_mission(mission_id)
            except Exception as e:
                log.warning(f"[Worker] Could not unregister mission {mission_id}: {e}")

    @asynccontextmanager
    async def _preempting(self, job_id: str, priority: Any):
        """Pause the running mission while an urgent job runs (HIGH or CRITICAL)."""
        try:
            urgent = int(priority) > PRIORITY_NORMAL
        except (TypeError, ValueError):
            urgent = False
        paused = None
        if urgent:
            try:
                paused = await self.job_queue.request_preemption(job_id, int(priority))
            except Exception as e:
                log.warning(f"[Worker] Preemption request for job {job_id} failed: {e}")
        try:
            yield paused
        finally:
            if paused:
                try:
                    await self.job_queue.release_preemption(job_id)
                except Exception as e:
                    log.warning(f"[Worker] Could not release the preemption of job {job_id}: {e}")

    async def _preempted_seconds(self, mission_id) -> float:
        """The seconds the mission has spent preempted, as the agent loop published them.

        Time a mission was preempted (waiting for the household) is not time it
        spent working, so it must not count against its deadline. Best effort:
        a Redis outage means no extension, not a failed mission.
        """
        if not mission_id:
            return 0.0
        try:
            reader = getattr(self.job_queue, "read_value", None)
            if reader is not None:
                raw = await reader(mission_preempted_key(mission_id))
            else:
                import redis.asyncio as redis

                async with redis.from_url(REDIS_URL, decode_responses=True) as r:
                    raw = await r.get(mission_preempted_key(mission_id))
        except Exception as e:
            log.warning(f"[Worker] Could not read the preempted seconds of mission {mission_id}: {e}")
            return 0.0
        try:
            return max(0.0, float(raw))
        except (TypeError, ValueError):
            return 0.0

    async def _wait_for_orchestration(self, task, *, mission_id, deadline):
        """Wait for the orchestration task, without counting preempted time.

        ``deadline`` is how many seconds the mission may run. The seconds the
        mission spent preempted (waiting for the household) are published by
        the agent loop and added to that allowance, so a mission preempted for
        longer than its remaining time still finishes instead of being killed
        at the wall-clock deadline. With nothing preempted this is the old
        fixed wait.
        """
        if deadline is None:
            return await asyncio.wait_for(task, timeout=None)
        loop = asyncio.get_running_loop()
        started = loop.time()
        preempted = await self._preempted_seconds(mission_id)
        while True:
            remaining = started + deadline + preempted - loop.time()
            if remaining <= 0:
                # The mission ran out of time: stop it, as the old fixed wait did.
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                raise TimeoutError
            try:
                done, _pending = await asyncio.wait({task}, timeout=min(remaining, DEADLINE_SLICE_SECONDS))
            except asyncio.CancelledError:
                # This job is going away (the worker is shutting down): the
                # orchestration must not keep running behind it.
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                raise
            if done:
                return task.result()
            # The slice is over: the mission may have been preempted while we
            # waited, and that time is not the mission's own.
            published = await self._preempted_seconds(mission_id)
            if published > preempted:
                preempted = published

    async def _process_inference_job(self, job: dict[str, Any]):
        job_id = job["job_id"]
        payload = job["payload"]
        from services.gateway.beloved_study_queue import JOB_KIND
        if payload.get("job") == JOB_KIND:
            await self._run_study_job(job)
            return
        user_id = job.get("user_id", "")
        heartbeat_task = None
        #: Whether this job holds the mission's ownership claim (released below
        #: however the job ends, so the next job for the mission may claim).
        owns_mission = False
        # Bound before anything can raise: the finally block below reads it,
        # and a job cancelled while waiting for TIER2_SEMAPHORE used to end
        # in UnboundLocalError instead of its cancellation.
        mission_id = payload.get("_mission_id")

        # A person's request carries its outcome record: resume it here so the
        # tools this job runs are counted with it (voice_outcomes).
        voice_outcomes.resume(payload, user_id)

        # Determine job tier (2 = Librarian, 3 = Raven) for concurrency control
        is_autonomous = self._is_autonomous_job(payload, user_id)

        # The queued chat path in main.py does not pass the request transcript,
        # and it writes no history itself. The Tier 2 branch below attaches the
        # user's recent turns when the job starts executing, so a job waiting
        # for a semaphore slot sees turns completed while it waited. Missions
        # are autonomous and Talk turns have their own identity, so neither
        # uses the chat transcript.
        uses_chat_history = not is_autonomous and not payload.get("_talk_token")

        # Retry configuration for infrastructure failures (alpaca restarts, connection drops)
        INFRA_RETRIES = 3
        INFRA_RETRY_DELAY = 10  # seconds

        try:
            heartbeat_task = asyncio.create_task(self._job_heartbeat(job_id))
            started_ts: float | None = None
            started_iso: str | None = None

            # Acquire appropriate lock based on tier, then run orchestration
            if is_autonomous:
                log.info(f"[Worker] Acquiring TIER3 (Raven) lock for job {job_id}")
                # Registered only once the lock is held: a mission waiting its
                # turn must not take the place of the one running.
                async with TIER3_LOCK, self._preemptible_mission(mission_id):
                    started_ts = time.time()
                    started_iso = datetime.now(UTC).isoformat()
                    mission_id = payload.get("_mission_id")
                    if mission_id:
                        # Exactly one job runs a mission. Claim it before any
                        # mission state is touched: a restart, a lost lease or
                        # orphan recovery can all have put a second job on this
                        # mission, and only the claim decides who may proceed.
                        owner = await self.job_queue.claim_mission(mission_id, job_id)
                        if owner is not None:
                            log.warning(
                                f"[Worker] Job {job_id} is a duplicate for mission {mission_id} "
                                f"(owned by {owner}); the mission is left untouched"
                            )
                            await self.job_queue.cancel_job(
                                job_id, f"duplicate job for mission {mission_id} (owned by {owner})"
                            )
                            return
                        owns_mission = True

                        # A leftover job for a mission that already finished must
                        # not redo it. A deliberate retry (``_retry_count`` from
                        # _retry_with_bigger_model) is exempt: it is new work.
                        status = await self._mission_status(mission_id)
                        if status in TERMINAL_MISSION_STATUSES and not payload.get("_retry_count"):
                            log.warning(
                                f"[Worker] Job {job_id} skipped: mission {mission_id} is already {status}"
                            )
                            await self.job_queue.cancel_job(job_id, f"mission already {status}")
                            return

                        try:
                            async with _shared_http_client() as client:
                                await client.patch(
                                    f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                                    json={"status": "executing", "started_at": started_iso},
                                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                                )
                        except Exception as patch_e:
                            log.error(f"Failed to update mission {mission_id} to executing: {patch_e}")

                        # Clear any stale kill flag for this mission id. Mission ids can be
                        # REUSED by SQLite (INTEGER PRIMARY KEY has no AUTOINCREMENT),
                        # so a kill flag left over from a *previous* run that shared
                        # this id must not abort the fresh one. The agent-loop kill
                        # watcher polls this key, so a lingering "KILL" would otherwise
                        # terminate a brand-new mission the instant it starts.
                        await _clear_kill_flag(mission_id)
                        # The preempted seconds are counted from this run: a
                        # leftover from an earlier mission with the same id
                        # must not buy this one more time.
                        await _clear_preempted_seconds(mission_id)
                        await reset_stale_mission_state(mission_id, status)

                    async def chunk_callback(chunk: Any):
                        if isinstance(chunk, dict):
                            chunk = json.dumps(chunk)
                        await self.job_queue.push_chunk(job_id, chunk)
                    payload["_job_id"] = job_id  # traceability

                    # Retry orchestration on infrastructure failures
                    ans = None
                    for attempt in range(INFRA_RETRIES):
                        try:
                            # --- CANCELLABLE ORCHESTRATION ---
                            orchestration_task = asyncio.create_task(process_full_orchestration(payload, chunk_callback=chunk_callback))

                            # Monitor for kill signal
                            kill_monitor = None
                            if mission_id:
                                async def _monitor_kill(mid, task_to_cancel):
                                    import redis.asyncio as redis
                                    async with redis.from_url(REDIS_URL, decode_responses=True) as r_kill:
                                        pubsub = r_kill.pubsub()
                                        try:
                                            await pubsub.subscribe(f"raven:mission:kill:{mid}")
                                            async for message in pubsub.listen():
                                                if message["type"] == "message" and message["data"] == "KILL":
                                                    log.warning(f"[Worker] KILL SIGNAL RECEIVED for mission {mid}. Cancelling task.")
                                                    task_to_cancel.cancel()
                                                    break
                                        finally:
                                            with suppress(Exception):
                                                await pubsub.unsubscribe()
                                            with suppress(Exception):
                                                await pubsub.aclose()
                                kill_monitor = asyncio.create_task(_monitor_kill(mission_id, orchestration_task))

                            # The loop checks its time limit only between steps, and
                            # one step (model retries, a long tool) can run for most
                            # of an hour while every chat reply waits behind this
                            # worker. The limit plus a grace period is enforced here.
                            deadline = await _mission_deadline() if mission_id else None
                            try:
                                ans = await self._wait_for_orchestration(
                                    orchestration_task, mission_id=mission_id, deadline=deadline
                                )
                            except TimeoutError:
                                log.error(f"[Worker] Mission {mission_id} passed its time limit; stopped.")
                                ans = "Mission stopped: it ran past its time limit."
                            except asyncio.CancelledError:
                                # A mission kill cancels the inner orchestration
                                # task, not this job task. If this task is the
                                # one being cancelled the worker is shutting
                                # down, so let the cancellation end the job
                                # instead of completing it during shutdown.
                                task = asyncio.current_task()
                                if task is not None and task.cancelling():
                                    raise
                                log.warning(f"[Worker] Orchestration for mission {mission_id} was CANCELLED.")
                                ans = "Mission aborted by user."
                            finally:
                                if kill_monitor:
                                    kill_monitor.cancel()
                            break  # Success, exit retry loop
                        except (aiohttp.ClientConnectorError, aiohttp.ClientConnectionError, ConnectionResetError, BrokenPipeError) as e:
                            log.warning(f"[Worker] Infrastructure error on attempt {attempt + 1}/{INFRA_RETRIES}: {e}")
                            if attempt < INFRA_RETRIES - 1:
                                log.info(f"[Worker] Retrying orchestration in {INFRA_RETRY_DELAY}s...")
                                await asyncio.sleep(INFRA_RETRY_DELAY)
                            else:
                                log.error(f"[Worker] All {INFRA_RETRIES} infrastructure retries failed: {e}")
                                raise
            else:
                log.info(f"[Worker] Acquiring TIER2 (Librarian) semaphore for job {job_id}")
                # An urgent job pauses the running mission before it even waits
                # for a slot, and lets it go on when it is done. Only Tier 2 may
                # preempt: a Tier 3 job would wait for the lock the paused
                # mission holds, and neither would ever move.
                async with self._preempting(job_id, job.get("priority")), TIER2_SEMAPHORE:
                    if "history" not in payload:
                        if uses_chat_history:
                            try:
                                payload["history"] = await get_history(user_id)
                            except Exception as e:
                                log.warning(f"[Worker] Could not read chat history for {user_id}: {e}")
                                payload["history"] = []
                        elif payload.get("_talk_token"):
                            try:
                                payload["history"] = await get_room_history(payload["_talk_token"])
                            except Exception as e:
                                log.warning(f"[Worker] Could not read room history for {payload['_talk_token']}: {e}")
                                payload["history"] = []

                    started_ts = time.time()
                    started_iso = datetime.now(UTC).isoformat()
                    mission_id = payload.get("_mission_id")
                    if mission_id:
                        status = await self._mission_status(mission_id)
                        try:
                            async with _shared_http_client() as client:
                                await client.patch(
                                    f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                                    json={"status": "executing", "started_at": started_iso},
                                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                                )
                        except Exception as patch_e:
                            log.error(f"Failed to update mission {mission_id} to executing: {patch_e}")

                        # Clear any stale kill flag for this mission id (see TIER3
                        # path): SQLite reuses ids, so a leftover "KILL" from a
                        # prior run must not abort this fresh one.
                        await _clear_kill_flag(mission_id)
                        await reset_stale_mission_state(mission_id, status)

                    async def chunk_callback(chunk: Any):
                        if isinstance(chunk, dict):
                            chunk = json.dumps(chunk)
                        await self.job_queue.push_chunk(job_id, chunk)
                    payload["_job_id"] = job_id

                    # Retry orchestration on infrastructure failures
                    ans = None
                    for attempt in range(INFRA_RETRIES):
                        try:
                            ans = await process_full_orchestration(payload, chunk_callback=chunk_callback)
                            break  # Success, exit retry loop
                        except (aiohttp.ClientConnectorError, aiohttp.ClientConnectionError, ConnectionResetError, BrokenPipeError) as e:
                            log.warning(f"[Worker] Infrastructure error on attempt {attempt + 1}/{INFRA_RETRIES}: {e}")
                            if attempt < INFRA_RETRIES - 1:
                                log.info(f"[Worker] Retrying orchestration in {INFRA_RETRY_DELAY}s...")
                                await asyncio.sleep(INFRA_RETRY_DELAY)
                            else:
                                log.error(f"[Worker] All {INFRA_RETRIES} infrastructure retries failed: {e}")
                                raise

            await self.job_queue.complete_job(job_id, ans)

            # Persist the turn for the next queued request. Only chat jobs and
            # Talk rooms keep a transcript: Raven missions are autonomous,
            # personal chat stores per-user history, and a Talk turn belongs to
            # its room, which keeps its own recent window for the next @Jarvis
            # question asked there.
            if uses_chat_history:
                try:
                    query = str(payload.get("query") or "")
                    await update_history(user_id, "user", query)
                    await update_history(user_id, "assistant", str(ans))
                except Exception as e:
                    log.warning(f"[Worker] Could not store chat history for {user_id}: {e}")
            elif payload.get("_talk_token"):
                try:
                    query = str(payload.get("query") or "")
                    await update_room_history(payload["_talk_token"], "user", query)
                    await update_room_history(payload["_talk_token"], "assistant", str(ans))
                except Exception as e:
                    log.warning(f"[Worker] Could not store room history for {payload['_talk_token']}: {e}")

            # --- TALK CALLBACK ---
            talk_token = payload.get("_talk_token")
            if talk_token:
                from services.gateway.orchestrator import strip_json_from_response
                await self._trigger_talk_callback(payload, strip_json_from_response(str(ans)))

            # --- TTS CALLBACK (for voice clients with device_id) ---
            device_id = payload.get("device_id")
            if device_id:
                from services.gateway.orchestrator import strip_json_from_response
                await self._trigger_tts_callback(payload, strip_json_from_response(str(ans)))

            mission_id = payload.get("_mission_id")
            if mission_id:
                try:
                    result_str = str(ans)
                    if mission_paused(result_str):
                        status = "paused"
                        log.info(f"[Worker] Mission {mission_id} paused cleanly: {result_str[:200]}")
                    elif mission_stopped_early(result_str):
                        # Killed, cancelled, out of time or the model never
                        # answered: a failure, with the reason kept as written.
                        status = "failed"
                        log.warning(f"[Worker] Mission {mission_id} stopped early: {result_str[:200]}")
                    elif should_persist_learning(result_str):
                        status = "completed"
                        log.info(f"[Worker] Mission {mission_id} completed with meaningful result")
                    else:
                        # Check if this looks like a schema/tool format error; retry with bigger model
                        needs_upgrade = self._should_upgrade_model(result_str, payload)
                        if needs_upgrade:
                            await self._retry_with_bigger_model(mission_id, payload, result_str)
                            return  # Don't update status yet; retry will handle it
                        status = "failed"
                        # Preserve the actual result so the user can see what went wrong
                        if result_str and result_str.strip() not in ("None", "", "null"):
                            result_str = f"The mission did not produce a meaningful result. Output: {result_str[:1000]}"
                        else:
                            result_str = "The mission did not produce a meaningful result. The LLM returned an empty or invalid response."
                        log.warning(f"[Worker] Mission {mission_id} marked failed: no meaningful work accomplished")
                    async with _shared_http_client() as client:
                        completed_iso = datetime.now(UTC).isoformat()
                        duration = int(time.time() - started_ts) if started_ts else None
                        workspace_id = payload.get("workspace_id")
                        if not workspace_id:
                            try:
                                mission_resp = await client.get(
                                    f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                                    timeout=5,
                                )
                                if mission_resp.status == 200:
                                    workspace_id = (await mission_resp.json()).get("workspace_id")
                            except Exception as ws_e:
                                log.warning(f"[Worker] Could not fetch workspace_id for mission {mission_id}: {ws_e}")
                        artifacts = await _capture_mission_artifacts(mission_id, workspace_id, payload=payload)
                        await client.patch(
                            f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                            json={"status": status, "result": result_str, "completed_at": completed_iso, "duration": duration, "artifacts": artifacts},
                            headers={"X-Internal-Secret": INTERNAL_SECRET}
                        )
                        await notices.mission_finished(_mission_owner(payload), mission_id, status, result_str, workspace_id)
                        # Completion hook: move the Admin Fix plan queue's plan
                        # for this mission to its final state (done/failed).
                        _spawn(_sync_fix_plan_after_mission(mission_id, status))
                        # Outcome scoring for the evidence gate: the lessons
                        # injected into this mission now know whether it ended
                        # completed or failed, so a lesson repeatedly present in
                        # failed missions can be flagged for review. Only a
                        # final completed/failed status counts (a retry that
                        # upgrades the model returns early above and never
                        # reaches here). Best-effort: never block the mission.
                        if status in ("completed", "failed"):
                            _spawn(_report_lesson_outcome(mission_id, payload, status))
                        # Best-effort: persist a mission post-mortem into RAG for
                        # self-repair recall (Section 6: mission_history).
                        task_desc = str(payload.get("query") or payload.get("prompt") or "")
                        _spawn(
                            push_mission(
                                mission_id,
                                task_desc,
                                status,
                                error_summary=result_str if status == "failed" else "",
                                user_id=str(payload.get("user_id") or "default"),
                            )
                        )
                        if status == "completed":
                            await self._dispatch_chained_missions(client, mission_id, payload)
                            # Auto-dream RSI trigger: after a meaningful
                            # mission, check if it involved benchmark or
                            # curriculum learning and trigger dreaming so
                            # newly applied lessons get consolidated and
                            # validated. Creates a verify->learn->re-verify
                            # self-improvement loop.
                            try:
                                _q = str(payload.get("query") or "").lower()
                                _r = str(result_str or "").lower()
                                _learn_signals = [
                                    "benchmark", "curriculum", "learn",
                                    "study", "self-test", "validate",
                                    "lesson", "training", "practice",
                                ]
                                _is_learning_mission = any(
                                    _s in _q or _s in _r for _s in _learn_signals
                                )
                                if _is_learning_mission:
                                    _dc = aiohttp.ClientTimeout(total=30.0)
                                    _spawn(
                                        self._trigger_dream_after_learning(
                                            client, mission_id, payload, user_id=str(payload.get("user_id") or "default"),
                                        )
                                    )
                            except Exception:
                                pass  # best-effort, never block mission completion
                except Exception as patch_e:
                    log.error(f"Failed to update mission {mission_id} status: {patch_e}")

        except Exception as e:
            offline = offline_cause(e)
            mission_id = payload.get("_mission_id")
            if offline is not None and (mission_id or self._is_deferrable(job)):
                # Not the job's failure: the local AI is offline. It waits, and resumes.
                if mission_id:
                    await self._park_mission(job_id, mission_id, offline)
                else:
                    await self.job_queue.requeue_job(job_id, note=local_ai.BACKGROUND_PAUSED)
                return
            from services.gateway.orchestrator import _is_capacity_refusal

            if not mission_id and self._is_deferrable(job) and _is_capacity_refusal(e):
                # A benchmark or a full house owned the slots for this turn. The
                # job is not broken: put it back, where _capacity_paused() holds
                # it until a slot frees. One line, not a traceback.
                await asyncio.sleep(2.0)
                await self.job_queue.requeue_job(job_id, note="Waiting for a free model slot.")
                log.warning(
                    "[Worker] Job %s is waiting for a free model slot; it was not failed: %s",
                    job_id, e,
                )
                return
            public, detail = describe_failure(e, payload)
            if offline is None:
                import traceback
                log.error(f"Failed to process job {job_id} (error id {detail['error_id']}): {e}\n"
                          f"{traceback.format_exc()}")
            await self.job_queue.fail_job(job_id, public, detail)
            if offline is not None:
                # Promised "I'll let you know when it's back" (typed chat, not a satellite).
                if not payload.get("voice_context") and not payload.get("_talk_token"):
                    local_ai.remember_waiting(user_id)
                if payload.get("device_id"):
                    await self._trigger_tts_callback(payload, public)
            if payload.get("_talk_token"):
                # The room asked; say so in the room instead of leaving it waiting.
                await self._trigger_talk_callback(payload, public)

            if mission_id:
                try:
                    async with _shared_http_client() as client:
                        completed_iso = datetime.now(UTC).isoformat()
                        duration = int(time.time() - started_ts) if started_ts else None
                        fail_workspace_id = payload.get("workspace_id")
                        fail_artifacts = await _capture_mission_artifacts(mission_id, fail_workspace_id, payload=payload)
                        await client.patch(
                            f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                            json={"status": "failed", "result": str(e), "completed_at": completed_iso, "duration": duration, "artifacts": fail_artifacts},
                            headers={"X-Internal-Secret": INTERNAL_SECRET}
                        )
                        await notices.mission_finished(_mission_owner(payload), mission_id, "failed", str(e), fail_workspace_id)
                        # Completion hook: see the success path above.
                        _spawn(_sync_fix_plan_after_mission(mission_id, "failed"))
                except Exception as patch_e:
                    log.error(f"Failed to update mission {mission_id} to failed: {patch_e}")
        finally:
            if heartbeat_task:
                heartbeat_task.cancel()
                with suppress(asyncio.CancelledError):
                    await heartbeat_task
            # The claim goes only after the heartbeat that refreshes it has
            # stopped, and only while it is still ours (compare-and-delete), so
            # a successor job can take the mission over as soon as this one ends.
            if owns_mission:
                try:
                    await self.job_queue.release_mission(payload.get("_mission_id"), job_id)
                except Exception as e:
                    log.warning(f"[Worker] Could not release the claim of mission {mission_id}: {e}")

    async def _run_study_job(self, job: dict[str, Any]) -> None:
        """Run one queued Beloved study job.

        The job carries the (token, day) from the route that queued it. The
        study is cached by ``beloved_studies.generate`` itself, so the job
        result is just the study for the queue record.
        """
        payload = job.get("payload") or {}
        token = str(payload.get("token") or "")
        day = str(payload.get("day") or "")
        job_id = job["job_id"]
        from services.gateway import beloved_studies

        try:
            study = await beloved_studies.generate(
                token, day,
                advance=bool(payload.get("advance", False)),
                force=bool(payload.get("force", False)),
            )
        except Exception as exc:
            if isinstance(exc, beloved_studies.StudyModelUnavailable):
                # The model went down again: put the job back where the
                # deferrable checks hold it until the model is back. The
                # (token, day) slot stays claimed, so no duplicate is added.
                await self.job_queue.requeue_job(job_id, note="Waiting for the Librarian model.")
                return
            message = str(exc) or type(exc).__name__
            await self.job_queue.fail_job(job_id, message)
            from services.gateway import beloved_study_queue
            await beloved_study_queue.release(token, day)
            return
        # The study was cached by generate; finish the job record.
        await self.job_queue.complete_job(job_id, {"study": study})
        # The (token, day) slot is spent once the job ended.
        from services.gateway import beloved_study_queue
        await beloved_study_queue.release(token, day)

    async def _mission_status(self, mission_id: Any) -> str | None:
        """The mission's status in Identity, or None when it cannot be read.

        Unknown means "go ahead": a hiccup talking to Identity must never stop
        a mission that is really still running.
        """
        try:
            async with _shared_http_client() as client:
                resp = await client.get(
                    f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=5,
                )
                if resp.status != 200:
                    return None
                mission = await resp.json()
                return mission.get("status") if isinstance(mission, dict) else None
        except Exception as e:
            log.warning(f"[Worker] Could not read mission {mission_id}'s status: {e}")
            return None

    def _should_upgrade_model(self, result: str, payload: dict[str, Any]) -> bool:
        """
        Detect if a mission failed due to schema/tool format errors that suggest
        the model was too small to understand the tool calling format.
        """
        retry_count = payload.get("_retry_count", 0)
        if retry_count >= 1:
            return False  # Only one retry allowed

        result_lower = result.lower()
        # Bare substrings such as "loc" or "missing" also match ordinary prose
        # ("clock", "local", "blocked", "missing section"), so only match real
        # tool/schema validation errors.
        schema_error_patterns = (
            r"\b422\b",
            r"schema error",
            r"field required",
            r"validation error",
            r"no valid tool call",
            r"failed to produce valid tool",
            r"agent failed to produce",
            r"'loc':",
            r"\bloc\b.*\bmsg\b",
        )
        if any(re.search(pattern, result_lower) for pattern in schema_error_patterns):
            log.warning("[Worker] Schema error detected; candidate for model upgrade")
            return True

        # An idle stall is a tool-call symptom only when it is not already a
        # stopped/failed-deliverable result; mission_stopped_early handles those.
        if "produced no tool calls" in result_lower and not mission_stopped_early(result):
            log.warning("[Worker] No tool calls produced; candidate for model upgrade")
            return True

        # Also detect when model just writes garbage instead of using tools
        if "successfully wrote" in result_lower and len(result) < 200:
            log.warning("[Worker] Suspicious short 'success'; candidate for model upgrade")
            return True

        return False

    async def _dispatch_chained_missions(
        self,
        client: aiohttp.ClientSession,
        completed_mission_id: int,
        payload: dict[str, Any],
    ) -> None:
        """Fire any missions waiting on a completed mission (mission chaining).

        Two mechanisms:
        1. Any mission with ``depends_on_mission_id == completed_mission_id`` that
           is still ``pending`` gets enqueued now (status -> queued).
        2. If the completed mission itself declared a ``next_mission_query``, a
           brand-new follow-up mission is created and enqueued.

        Both run through the same enqueue path as the HTTP endpoint so chained
        missions get full system prompts and worker treatment.
        """
        try:
            from services.gateway.main import (
                _build_raven_system_prompt,
                _enqueue_user_mission,
                resolve_first_user,
                resolve_identity,
            )

            async def _enqueue_existing(mission_data: dict, user_id: int | None) -> dict:
                """Enqueue a job for an ALREADY-EXISTING pending mission record.

                The mission was created (with status pending) when its dependency
                was declared; here we only build the job payload and mark it
                queued; never create a second mission record.
                """
                query = mission_data.get("proposed_mission", "")
                coding_model = mission_data.get("coding_model") or payload.get("model")
                system_prompt = await _build_raven_system_prompt(query)
                if user_id:
                    creds = await resolve_identity({"user_id": user_id})
                else:
                    creds = await resolve_first_user()
                mission_id = mission_data["id"]
                ws_id = mission_data.get("workspace_id") or payload.get("workspace_id")
                await self.job_queue.enqueue_job(
                    creds.get("user") or "raven_user",
                    {
                        "query": query,
                        "model": coding_model,
                        "system": system_prompt,
                        "stream": False,
                        "creds": creds,
                        "_mission_id": mission_id,
                        "workspace_id": ws_id,
                        "next_mission_query": mission_data.get("next_mission_query"),
                    },
                )
                patch_body = {"status": "queued"}
                if ws_id:
                    patch_body["workspace_id"] = ws_id
                await client.patch(
                    f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                    json=patch_body,
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                )
                return {"id": mission_id}

            async def _query_pending() -> list[dict]:
                async with _shared_http_client() as search_client:
                    resp = await search_client.get(
                        f"{IDENTITY_SVC}/api/raven/missions",
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                        timeout=10,
                    )
                    if resp.status != 200:
                        return []
                    all_missions = await resp.json()
                    return [
                        m for m in all_missions
                        if m.get("depends_on_mission_id") == completed_mission_id
                        and m.get("status") == "pending"
                    ]

            parent_workspace_id = payload.get("workspace_id")
            try:
                async with _shared_http_client() as fetch_client:
                    parent_resp = await fetch_client.get(
                        f"{IDENTITY_SVC}/api/raven/missions/{completed_mission_id}",
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                        timeout=10,
                    )
                    if parent_resp.status == 200:
                        parent_record = await parent_resp.json()
                        parent_workspace_id = parent_record.get("workspace_id") or parent_workspace_id
            except Exception as parent_e:
                log.warning(f"[Worker] Could not fetch parent mission {completed_mission_id} workspace: {parent_e}")

            pending = await _query_pending()
            for m in pending:
                try:
                    m["workspace_id"] = m.get("workspace_id") or parent_workspace_id
                    enqueued = await _enqueue_existing(m, m.get("user_id"))
                    log.info(f"[Worker] Chained mission {enqueued.get('id')} dispatched after mission {completed_mission_id}")
                except Exception as chain_e:
                    log.error(f"[Worker] Failed to dispatch chained mission {m.get('id')}: {chain_e}")

            if payload.get("next_mission_query"):
                try:
                    followup_user_id = payload.get("user_id") or payload.get("creds", {}).get("user_id")
                    system_prompt = await _build_raven_system_prompt(payload["next_mission_query"])
                    if followup_user_id:
                        followup_creds = await resolve_identity({"user_id": followup_user_id})
                    else:
                        followup_creds = await resolve_first_user()
                    enqueued = await _enqueue_user_mission(
                        query=payload["next_mission_query"],
                        system=system_prompt,
                        creds=followup_creds,
                        coding_model=payload.get("model"),
                        workspace_id=parent_workspace_id,
                        next_mission_query=None,
                        job_queue_override=self.job_queue,
                    )
                    log.info(f"[Worker] next_mission_query follow-up {enqueued.get('id')} launched after mission {completed_mission_id}")
                except Exception as chain_e:
                    log.error(f"[Worker] Failed to launch next_mission_query follow-up after mission {completed_mission_id}: {chain_e}")
        except Exception as dispatch_e:
            log.error(f"[Worker] Chained mission dispatch failed after mission {completed_mission_id}: {dispatch_e}")

    async def _trigger_dream_after_learning(
        self,
        client: aiohttp.ClientSession,
        mission_id: int,
        payload: dict[str, Any],
        user_id: str,
    ) -> None:
        """RSI self-improvement: trigger dreaming after a learning mission.

        Called asynchronously after mission completion when the mission
        involved benchmark/curriculum/learning material. Triggers
        /rag/dream to consolidate and validate newly applied lessons,
        then submits any validation failures as follow-up missions so
        Raven tests what it learned before the next mission.
        """
        try:
            log.info(f"[Worker] Auto-dream triggered after learning mission {mission_id}")
            _dp = await client.get(
                f"{RAG_SVC}/rag/dream/pending",
                params={"user_id": user_id},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=10.0),
            )
            _pending = []
            if _dp.status == 200:
                _pending = (await _dp.json()).get("validations_pending") or []

            _dr = await client.post(
                f"{RAG_SVC}/rag/dream",
                json={},
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=60.0),
            )
            _report = await _dr.json() if _dr.status == 200 else {}
            _degraded = _report.get("degraded") or []
            _compacted = _report.get("compacted") or 0
            _merged = _report.get("merged") or {}
            _validated = _report.get("validation_checklist") or []

            dream_summary = (
                f"Post-learning dream: compacted={_compacted}, "
                f"merged={len(_merged)}, degraded={len(_degraded)}, "
                f"validations={len(_validated)}"
            )
            log.info(f"[Worker] Dream after mission {mission_id}: {dream_summary}")

            if _degraded or _pending:
                try:
                    from services.gateway.main import (
                        _enqueue_user_mission,
                        resolve_first_user,
                    )
                    _q = str(payload.get("query") or "").lower()
                    _workspace_id = str(payload.get("workspace_id") or "")
                    followup = (
                        f"Review your benchmark learning from mission {mission_id}. "
                        f"These lessons need re-validation: {', '.join(_degraded[:5])}. "
                        f"Complete self-tests on each and report results via POST /rag/dream/validate. "
                        f"Workspace: {_workspace_id or 'use assigned'}. "
                        f"Focus on applying: {', '.join(p.get('rule', p['id']) for p in _pending[:3])}."
                    )
                    _system = (
                        "You are Raven. Your teacher flagged gaps in your benchmark "
                        "learning. Re-validate each item by running it as a concrete "
                        "test in the workspace and report PASS/FAIL."
                    )
                    followup_creds = await resolve_first_user()
                    _spawn(
                        _enqueue_user_mission(
                            query=followup,
                            system=_system,
                            creds=followup_creds,
                            coding_model=None,
                            workspace_id=_workspace_id or None,
                        )
                    )
                    log.info(f"[Worker] Follow-up validation mission queued after mission {mission_id}")
                except Exception as _qe:
                    log.warning(f"[Worker] Could not queue validation follow-up for mission {mission_id}: {_qe}")
        except Exception as _de:
            log.debug(f"[Worker] Auto-dream after mission {mission_id} skipped: {_de}")

    async def _get_upgrade_model(self, current_model: str) -> str:
        """
        Find the largest available model within the SAME family as the current one.
        Queries Ollama's /api/tags, filters to the same model family (prefix before
        the first ':' or '--'), and picks the largest by size. Returns the current
        model unchanged if no same-family upgrade exists, so the UI-configured
        default model is always respected and cross-family jumps (e.g. qwen -> ornith)
        never happen.
        """
        def _family(name: str) -> str:
            return name.split(":", 1)[0].split("--", 1)[0]

        from services.gateway.orchestrator import _get, get_all_settings
        try:
            settings = await get_all_settings()
            ollama_url = _get(settings, "llm_local_url")
            if not ollama_url:
                raise RuntimeError("Ollama URL not configured in Identity settings. Set llm_local_url in Identity settings.")
            async with _shared_http_client() as client:
                resp = await client.get(f"{ollama_url}/api/tags")
                if resp.status != 200:
                    log.warning(f"[Worker] Failed to fetch Ollama models: {resp.status}")
                    return current_model
                models = (await resp.json()).get("models", [])
                if not models:
                    log.warning("[Worker] No models available from Ollama")
                    return current_model
                current_family = _family(current_model)
                candidates = [
                    m for m in models
                    if m["name"] != current_model and _family(m["name"]) == current_family
                ]
                if not candidates:
                    log.warning(f"[Worker] No same-family upgrade available for '{current_model}' (family '{current_family}'); keeping current model")
                    return current_model
                best = max(candidates, key=lambda m: m.get("size", 0))
                log.info(f"[Worker] Selected upgrade model: {best['name']} ({best.get('size', 0) / 1e9:.1f}GB)")
                return best["name"]
        except Exception as e:
            log.warning(f"[Worker] Failed to discover upgrade model: {e}")
            return current_model

    async def _retry_with_bigger_model(self, mission_id: int, payload: dict[str, Any], result_str: str):
        """Re-enqueue mission with a larger model after schema failure."""
        original_model = payload.get("model", "unknown")
        upgrade_model = await self._get_upgrade_model(original_model)

        payload["_retry_count"] = payload.get("_retry_count", 0) + 1
        payload["model"] = upgrade_model

        retry_count = payload["_retry_count"]
        log.warning(f"[Worker] Upgrading mission {mission_id} from {original_model} -> {upgrade_model} (retry {retry_count})")

        async with _shared_http_client() as client:
            await client.patch(
                f"{IDENTITY_SVC}/api/raven/missions/{mission_id}",
                json={"status": "executing", "result": f"Retrying with larger model ({upgrade_model}). Previous attempt: {result_str[:200]}"},
                headers={"X-Internal-Secret": INTERNAL_SECRET}
            )

        # Hand the mission over before the retry job exists: this job is ending,
        # so its claim would otherwise cancel the retry it just enqueued.
        job_id = payload.get("_job_id")
        if job_id:
            await self.job_queue.release_mission(mission_id, job_id)

        await self.job_queue.enqueue_job("raven_resume", payload)
        log.info(f"[Worker] Mission {mission_id} re-enqueued with {upgrade_model} as retry {retry_count}")

    async def _trigger_tts_callback(self, payload: dict[str, Any], message: str):
        """Proactively broadcast result via TTS."""
        try:
            creds = payload.get("creds", {})
            user_id = payload.get("user_id")

            device_id = payload.get("device_id")
            if not device_id:
                log.warning("Announcement requested without device_id; skipping")
                return

            # Use execution service's announce endpoint
            announce_payload = {
                "user_context": creds,
                "message": message,
                "entity_id": device_id,
                "volume": 0.6
            }

            async with _shared_http_client() as client:
                await client.post(
                    f"{EXECUTION_SVC}/execute/announce",
                    json=announce_payload,
                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                )
            log.info(f"Proactive TTS callback triggered for {user_id}")
        except Exception as e:
            log.error(f"TTS Callback failed: {e}")

    async def _trigger_talk_callback(self, payload: dict[str, Any], message: str):
        """Send response back to Nextcloud Talk."""
        try:
            creds = payload.get("creds", {})
            token = payload.get("_talk_token")
            if not token:
                return

            talk_payload = {
                "user_context": creds,
                "action": "send",
                "token": token,
                "message": message
            }

            async with _shared_http_client() as client:
                await client.post(
                    f"{EXECUTION_SVC}/execute/talk",
                    json=talk_payload,
                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                )
            log.info(f"Talk callback sent to room {token}")
        except Exception as e:
            log.error(f"Talk Callback failed: {e}")

    async def perform_health_check(self, error_threshold: int, settings: dict[str, Any]):
        log.info("Performing Raven health check...")
        containers = await self._get_containers()
        if not containers:
            return
        problematic = []
        for c in containers:
            if not isinstance(c, dict) or "name" not in c:
                continue
            errs = await self._get_errors(c["name"])
            if errs and len(errs) >= error_threshold:
                problematic.append({"name": c["name"], "count": len(errs), "sample": errs[:3]})
        if problematic:
            await self.trigger_self_repair(problematic, settings)

    async def _get_containers(self):
        try:
            async with _shared_http_client() as client:
                resp = await client.get(f"{EXECUTION_SVC}/execute/docker_containers", headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=5.0))
                if resp.status == 200:
                    resp_text = await resp.text()
                    resp_json = json.loads(resp_text) if resp_text else {}
                    return resp_json.get("detail", {}).get("containers", [])
        except Exception:
            return []

    async def _get_errors(self, name):
        try:
            payload = {"user_context": {"user": SYSTEM_IDENTITY, "is_admin": True}, "container_name": name, "tail": 100, "filter_level": "ERROR"}
            async with _shared_http_client() as client:
                resp = await client.post(f"{EXECUTION_SVC}/execute/docker_logs", json=payload, headers={"X-Internal-Secret": INTERNAL_SECRET}, timeout=aiohttp.ClientTimeout(total=5.0))
                if resp.status == 200:
                    resp_text = await resp.text()
                    resp_json = json.loads(resp_text) if resp_text else {}
                    return resp_json.get("detail", {}).get("lines", [])
        except Exception:
            return []

    def __init_self_repair_state(self):
        # Guard state for the self-repair loop: per-container cooldown so a
        # service that keeps failing does NOT spawn a new admin_fix mission on
        # every health-check cycle (which stacks coder missions in the queue).
        self._self_repair_cooldown: dict[str, float] = {}
        self._self_repair_cooldown_seconds = int(
            os.getenv("SELF_REPAIR_COOLDOWN_SECONDS", "1800")
        )

    async def _has_pending_self_repair(self, container: str) -> bool:
        """True if an admin_fix mission for this container is already pending
        approval, queued, executing or paused; pushing another is redundant."""
        try:
            async with _shared_http_client() as client:
                resp = await client.get(
                    f"{IDENTITY_SVC}/api/raven/missions?limit=50",
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=5.0),
                )
                if resp.status != 200:
                    return False
                missions = json.loads(await resp.text())
            for m in missions:
                if m.get("mission_type") != "admin_fix":
                    continue
                if m.get("target_container") != container:
                    continue
                status = (m.get("status") or "").lower()
                # "pending" is a proposed fix still waiting for an admin in
                # Raven Ops; filing another for the same container only
                # stacks duplicates in that queue.
                if status in ("pending", "queued", "executing", "paused"):
                    log.info(
                        f"[SelfRepair] Skipping {container}: admin_fix mission "
                        f"#{m.get('id')} already {status}"
                    )
                    return True
        except Exception as e:
            log.warning(f"[SelfRepair] Pending-mission check failed (proceeding): {e}")
        return False

    async def trigger_self_repair(self, problematic, settings):
        coding_model = settings.get("coding_model")
        if not coding_model:
            log.error(
                "[SelfRepair] No coding_model configured in Identity settings. "
                "Set coding_model in Settings (AI & Compute); self-repair missions "
                "cannot be dispatched without it. Skipping."
            )
            return

        for c in problematic:
            if not hasattr(self, "_self_repair_cooldown"):
                self.__init_self_repair_state()
            now = time.monotonic()
            # `None` means "never triggered". Defaulting to 0.0 is wrong:
            # time.monotonic() starts near 0 on a freshly booted container, so
            # a missing entry read as "just triggered" and suppressed the very
            # first mission after any restart.
            last = self._self_repair_cooldown.get(c["name"])
            if last is not None and last + self._self_repair_cooldown_seconds > now:
                remain = int(last + self._self_repair_cooldown_seconds - now)
                log.info(
                    f"[SelfRepair] Skipping {c['name']}: within cooldown "
                    f"({remain}s remaining, {c['count']} errors)"
                )
                continue
            if await self._has_pending_self_repair(c["name"]):
                continue
            summary = f"Detected {c['count']} errors."
            query = f"SYSTEM ALERT: Health check detected errors.\n\nServices:\n- {c['name']}: {c['count']} errors\n\nFix them."

            mission_payload = {
                "mission_type": "admin_fix",
                "target_container": c["name"],
                "error_summary": summary,
                "proposed_mission": query,
                "coding_model": coding_model
            }

            try:
                # Push to Identity Triage Queue instead of executing immediately
                async with _shared_http_client() as client:
                    resp = await client.post(
                        f"{IDENTITY_SVC}/api/raven/missions",
                        json=mission_payload,
                        headers={"X-Internal-Secret": INTERNAL_SECRET}
                    )
                    if resp.status == 200:
                        log.info(f"Mission for {c['name']} successfully pushed to Triage Queue.")
                        self._self_repair_cooldown[c["name"]] = now
                        created = await resp.json(content_type=None)
                        await notices.mission_needs_approval({**mission_payload, **(created if isinstance(created, dict) else {})})
                    else:
                        log.error(f"Failed to push mission to Triage Queue: {await resp.text()}")
            except Exception as e:
                log.error(f"Error pushing to Triage Queue: {e}")

    async def _job_heartbeat(self, job_id: str):
        while self.is_running:
            for _ in range(30):
                if not self.is_running:
                    return
                await asyncio.sleep(1)
            if self.is_running:
                await self.job_queue.heartbeat_job(job_id)

    async def _cleanup_loop(self):
        """Periodic cleanup: HA entity sync, orphaned RAG entries, stale Redis cache keys."""
        CLEANUP_INTERVAL = int(os.getenv("CLEANUP_INTERVAL_SECONDS", "300"))  # Default 5 min
        log.info(f"Cleanup loop started (interval={CLEANUP_INTERVAL}s).")

        while self.is_running:
            try:
                # Cleanup prunes shared Redis keys and RAG rows: one worker only.
                if await self.job_queue.claim_loop(
                    "cleanup", self._lease_token, max(300, CLEANUP_INTERVAL * 2)
                ):
                    await self._run_cleanup()
            except Exception as e:
                log.error(f"Cleanup loop error: {e}")

            # Sleep in small increments to allow signal handling
            for _ in range(CLEANUP_INTERVAL):
                if not self.is_running:
                    break
                await asyncio.sleep(1)

        log.info("Cleanup loop stopped.")

    async def _run_cleanup(self):
        """Single cleanup pass: sync each user's home devices, prune orphans, clean Redis cache."""
        from services import config

        if not config.any_home_hub():
            # Neither HomeHub nor Home Assistant is set up: there are no entities to sync.
            return

        # 1. Fetch all users from Identity to sync their home devices
        try:
            async with _shared_http_client() as client:
                resp = await client.get(
                    f"{IDENTITY_SVC}/api/users",
                    headers={"X-Internal-Secret": INTERNAL_SECRET}
                )
                if resp.status != 200:
                    return
                users = await resp.json()
        except Exception as e:
            log.error(f"Cleanup: failed to fetch users: {e}")
            return

        total_orphaned = 0

        for user in users:
            username = user.get("username", "")
            if not username:
                continue

            # Resolve decrypted HA credentials for this user. UserRead (returned
            # by /api/users) intentionally omits encrypted tokens, so we use
            # /api/resolve, the system's source of truth for credentials,
            # including any Config DB overrides. This is how the default system
            # user (ID 1) picks up the HA account configured in the UI.
            try:
                async with _shared_http_client() as client:
                    cred_resp = await client.post(
                        f"{IDENTITY_SVC}/api/resolve",
                        json={"rag_user": username},
                        headers={"X-Internal-Secret": INTERNAL_SECRET},
                    )
                    if cred_resp.status != 200:
                        continue
                    creds = await cred_resp.json()
            except Exception as e:
                log.warning(f"Cleanup: failed to resolve creds for {username}: {e}")
                continue

            # Each home hub the person can read is synced into their device index on its own
            # (hub_access.py): their own Home Assistant login when they have one, and HomeHub
            # with the hub's login, trimmed to what they may view. RAG keeps each hub's rows
            # apart, so a sync from one never removes the other's.
            from services.gateway.hub_access import discovery_params, has_own_login

            passes: list[tuple[dict, dict]] = []
            if has_own_login(creds):
                passes.append((discovery_params(creds), creds))
            if config.homehub_enabled():
                passes.append(({}, {**creds, "ha_url": "", "ha_token": ""}))
            no_hub = False
            for params, filter_creds in passes:
                result = await self._sync_user_devices(username, params, filter_creds)
                if result is None:
                    no_hub = True
                    break
                total_orphaned += result
            if no_hub:
                break

        if total_orphaned > 0:
            log.info(f"Cleanup pass complete: removed {total_orphaned} orphaned entity entries across all users")

    async def _sync_user_devices(self, username: str, params: dict, creds: dict) -> int | None:
        """Read one hub's entities for one person and index them in RAG ``home_devices``.

        Returns how many entity ids the hub no longer has (their Redis state is
        cleared), or None when execution has no hub to read at all.
        """
        from services.gateway.ha_state_cache import cache_all_states, get_redis
        from services.gateway.hub_access import visible_entities

        try:
            async with _shared_http_client() as client:
                resp = await client.get(
                    f"{EXECUTION_SVC}/discovery/entities",
                    params=params,
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                )
                if resp.status != 200:
                    if resp.status == 503:
                        log.warning("Cleanup: execution has no home hub to read; device sync skipped.")
                        return None
                    return 0
                resp_text = await resp.text()
                data = json.loads(resp_text) if resp_text else {}
            entities = data.get("entities", []) if isinstance(data, dict) else []
            source = data.get("source") if isinstance(data, dict) else None
            entities = await visible_entities(creds, entities)
            if not entities:
                # Nothing to index: rows already there age out in RAG's staleness sweep.
                return 0

            orphaned: list[str] = []
            async with _shared_http_client() as client:
                # RAG keeps embedding after a client gives up, so a short
                # timeout made the next pass send the same work again while
                # the first was still running (seen after deploys, when the
                # whole entity list is new). Wait for it instead.
                body: dict = {"entities": entities, "user_id": username}
                if source:
                    body["source"] = source
                sync_resp = await client.post(
                    f"{RAG_SVC}/rag/sync/devices",
                    json=body,
                    headers={"X-Internal-Secret": INTERNAL_SECRET},
                    timeout=aiohttp.ClientTimeout(total=HA_SYNC_TIMEOUT_SECONDS),
                )
                if sync_resp.status == 200:
                    sync_text = await sync_resp.text()
                    result = json.loads(sync_text) if sync_text else {}
                    orphaned = result.get("orphaned_entity_ids", [])

            r = get_redis()
            for eid in orphaned:
                with suppress(Exception):
                    r.delete(f"ha:state:{eid}")
            # Update Redis cache with fresh states
            cache_all_states(entities)
            return len(orphaned)
        except Exception as e:
            # str(TimeoutError()) is empty, which logged "failed for user X: "
            # with no cause; always name the exception type.
            msg = f"{type(e).__name__}: {e}"
            transient = isinstance(e, TimeoutError) or any(
                s in msg
                for s in (
                    "Server disconnected",
                    "Cannot connect to host",
                    "Connection refused",
                    "Cannot perform SSL",
                    "ClientConnectionError",
                )
            )
            if transient:
                # Dependants (rag/execution) may still be starting after a
                # deploy, or busy (a slow RAG sync); retry next interval.
                log.warning(f"Cleanup: deferred for user {username}: {msg}")
            else:
                log.error(f"Cleanup: failed for user {username}: {msg}")
            return 0

# Global instance
worker = RavenWorker()
